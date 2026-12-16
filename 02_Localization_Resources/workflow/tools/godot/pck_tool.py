#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""pck_tool.py -- Godot 4 PCK（内嵌于 PE 段）解包 / 回填工具。

格式依据（全部对照官方源码，tag = 4.7.2-stable）：

* 内嵌定位：`core/io/file_access_pack.cpp` 的 `PackedSourcePCK::try_open_pack()` 分支——
  自文件末尾读取：末 4 字节为 magic `GDPC`，其前 8 字节为 u64 `pck_size`；
  `pck_offset = filesize - 12 - pck_size`。文件末不得再追加任何字节。
* PCK 头 104 字节（`core/io/pck_packer.cpp::PCKPacker::pck_start()` 的写入顺序）：
      u32 magic                       = "GDPC" (0x43504447)
      u32 pack_format_version         = 4（本包）
      u32 ver_major, u32 ver_minor, u32 ver_patch     （导出引擎版本：4 / 7 / 2）
      u32 pack_flags                  （bit0 PACK_DIR_ENCRYPTED, bit1 PACK_REL_FILEBASE）
      u64 file_base                   （数据区起点，pck 内相对偏移；= 头+对齐填充后的位置）
      u64 dir_offset                  （目录起点，pck 内相对偏移；format v3/v4 才有此字段）
      u32 reserved[16]                （64 字节）
  合计 24 + 8 + 8 + 64 = 104 B；随后按 alignment 填零对齐 → file_base（本包 = 112）。
* 目录（`PCKPacker::flush()`）：u32 file_count，随后每项
      u32 path_len（含 NUL/填充，4 对齐后的字节数）
      char path[path_len]             （UTF-8，尾部填充为 0）
      u64 ofs                         （相对 file_base 的数据偏移）
      u64 size
      u8  md5[16]
      u32 flags                       （bit0 PACK_FILE_ENCRYPTED, bit1 PACK_FILE_REMOVAL）
  读取端 `PackedData::add_path(..., file_base + ofs, ...)` → 绝对偏移 = pck_offset + file_base + ofs。
* 段回填：PE 段表中名为 `pck` 的段，其 PointerToRawData 即 pck_offset，
  SizeOfRawData = pck_size + 12（末 12 B 尾部在段内）。默认回填保持段 rawsize 不变、
  新增/缩小内容以零填充吸收，文件末仍为 u64 pck_size + `GDPC`。

* 扩段（`repack --grow`，仅在内容超出段容量时生效）：本包 `pck` 段是文件最后一个段、
  `rawoff + rawsize == 文件大小`（overlay = 0），因此直接**把超出量按 FileAlignment
  对齐后追加到文件尾**即可（段起始 rawoff 不变、pck_offset 不变）：
    - 新 rawsize = 原 rawsize + align_up(needed - (rawsize - 12), FileAlignment)
    - 同步段表 SizeOfRawData；`VirtualSize` 保持不变（原包该段 vsize 仅 8 B 而 rawsize
      26 MB，Windows 只按 SizeOfImage 映射映像，Godot 又是纯文件 I/O 读取 pck，
      故无需放大 vsize——放大反而平白多占虚拟地址空间）
    - 同步 OptionalHeader.SizeOfImage = align_up(max(vaddr+vsize), SectionAlignment)（本包不变）
    - SizeOfCode / SizeOfInitializedData 不变：`pck` 段 characteristics = 0x40000000
      （仅 IMAGE_SCN_MEM_READ，无 CNT_CODE/CNT_INITIALIZED_DATA）
    - CheckSum 不改（Windows 用户态加载器不校验；实测原件校验和本就与文件内容不符——
      见 docs/S2_EXTRACTION_NOTES.md 末节）。可加 `--update-checksum` 顺手重算
    - 文件末 12 B 仍为 u64 pck_size(=新 rawsize-12) + `GDPC`
  Windows 上引擎用 `OS_Windows::get_embedded_pck_offset()`（读 PE 段表找 `pck` 段的
  PointerToRawData）→ 逐字节试探 magic，找不到再退回「文件末 12 B」定位；两条路径都不看
  rawsize，但 rawsize 是 Windows 加载器映射该段所必需的，必须同步。

用法：
    python pck_tool.py unpack <exe> <outdir> [--manifest NAME]
    python pck_tool.py check  <exe>
    python pck_tool.py repack <orig_exe> <indir> <out_exe> [--manifest NAME]
                             [--grow] [--update-checksum]

unpack 会写出 `<outdir>/<相对路径>` 与 `<outdir>/_manifest.json`（路径/偏移/大小/MD5/校验结果）。
repack 以 `<indir>/_manifest.json`（若存在）决定文件顺序与包内路径，内容取自 `<indir>` 下的文件；
否则退回使用 `<orig_exe>` 目录中的顺序（打印 stderr 警告）。两种模式下 `<indir>` 里任何不在
打包清单的文件都会硬报错——防止新增文件（如注入字体）被静默漏打包；遇此报错先对齐 manifest
（重算 size/md5、新增文件按 index 追加）或移走多余文件。默认要求新 pck ≤ 原段 rawsize - 12，超出会明确报错；
显式 `--grow` 才会扩段（内容装得下时 `--grow` 不产生任何改动）。
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import struct
import sys

PCK_MAGIC = b"GDPC"
PCK_HEADER_SIZE = 104          # fixed part; file_base adds the alignment padding
PACK_FORMAT_VERSION_V2 = 2
PACK_FORMAT_VERSION_V3 = 3
PACK_FORMAT_VERSION_V4 = 4
PACK_DIR_ENCRYPTED = 1 << 0
PACK_REL_FILEBASE = 1 << 1
PACK_FILE_ENCRYPTED = 1 << 0
PACK_FILE_REMOVAL = 1 << 1
DEFAULT_ALIGNMENT = 16         # value that reproduces file_base = 112 for this build


class PckError(RuntimeError):
    pass


# ---------------------------------------------------------------- PE helpers

def pe_sections(data: bytes):
    """Return [(name, vsize, vaddr, rawsize, rawoff), ...] from a PE image."""
    if data[:2] != b"MZ":
        raise PckError("not a PE file (missing MZ)")
    e_lfanew = struct.unpack_from("<I", data, 0x3C)[0]
    if data[e_lfanew:e_lfanew + 4] != b"PE\0\0":
        raise PckError("not a PE file (missing PE signature)")
    coff = e_lfanew + 4
    nsec = struct.unpack_from("<H", data, coff + 2)[0]
    opt_size = struct.unpack_from("<H", data, coff + 16)[0]
    sec_off = coff + 20 + opt_size
    out = []
    for i in range(nsec):
        base = sec_off + i * 40
        name = data[base:base + 8].rstrip(b"\0").decode("latin-1")
        vsize, vaddr, rawsize, rawoff = struct.unpack_from("<IIII", data, base + 8)
        out.append((name, vsize, vaddr, rawsize, rawoff))
    return out


def find_pck_section(data: bytes):
    for name, vsize, vaddr, rawsize, rawoff in pe_sections(data):
        if name == "pck":
            return {"name": name, "rawsize": rawsize, "rawoff": rawoff,
                    "vsize": vsize, "vaddr": vaddr}
    return None


def align_up(value: int, alignment: int) -> int:
    if alignment <= 1:
        return value
    return (value + alignment - 1) // alignment * alignment


def pe_optional_header(data: bytes) -> dict:
    """Return the OptionalHeader fields needed to grow a section (PE32 / PE32+).

    Offsets used are identical for PE32 and PE32+:
    0x20 SectionAlignment, 0x24 FileAlignment, 0x38 SizeOfImage, 0x40 CheckSum.
    """
    if data[:2] != b"MZ":
        raise PckError("not a PE file (missing MZ)")
    e_lfanew = struct.unpack_from("<I", data, 0x3C)[0]
    if data[e_lfanew:e_lfanew + 4] != b"PE\0\0":
        raise PckError("not a PE file (missing PE signature)")
    coff = e_lfanew + 4
    opt = coff + 20
    magic = struct.unpack_from("<H", data, opt)[0]
    if magic not in (0x10B, 0x20B):
        raise PckError(f"unsupported OptionalHeader magic {magic:#x} (PE32/PE32+ only)")
    return {
        "offset": opt,
        "magic": magic,
        "size_of_code": struct.unpack_from("<I", data, opt + 4)[0],
        "size_of_initialized_data": struct.unpack_from("<I", data, opt + 8)[0],
        "section_alignment": struct.unpack_from("<I", data, opt + 32)[0],
        "file_alignment": struct.unpack_from("<I", data, opt + 36)[0],
        "size_of_image": struct.unpack_from("<I", data, opt + 56)[0],
        "size_of_image_offset": opt + 56,
        "checksum": struct.unpack_from("<I", data, opt + 64)[0],
        "checksum_offset": opt + 64,
    }


def pck_section_header_offset(data: bytes) -> int:
    """Byte offset of the 40-byte section header of the section named 'pck'."""
    if data[:2] != b"MZ":
        raise PckError("not a PE file (missing MZ)")
    e_lfanew = struct.unpack_from("<I", data, 0x3C)[0]
    coff = e_lfanew + 4
    nsec = struct.unpack_from("<H", data, coff + 2)[0]
    opt_size = struct.unpack_from("<H", data, coff + 16)[0]
    sec_off = coff + 20 + opt_size
    for i in range(nsec):
        base = sec_off + i * 40
        if data[base:base + 8].rstrip(b"\0") == b"pck":
            return base
    raise PckError("orig exe has no PE section named 'pck'")


def pe_min_size_of_image(data: bytes) -> int:
    """align_up(max(VirtualAddress + VirtualSize), SectionAlignment) over all sections."""
    sec_align = pe_optional_header(data)["section_alignment"]
    if sec_align <= 0:
        raise PckError("invalid PE SectionAlignment")
    end = 0
    for _name, vsize, vaddr, _rawsize, _rawoff in pe_sections(data):
        end = max(end, vaddr + vsize)
    return align_up(end, sec_align)


def pe_checksum(data, checksum_offset: int) -> int:
    """PE OptionalHeader CheckSum (imagehlp CheckSumMappedFile algorithm).

    Sums all 16-bit LE words with the 4 checksum bytes taken as zero, folds carries
    down to 16 bits, then adds the file length. Validated against System32 binaries.
    """
    buf = memoryview(data)
    length = len(buf)
    even = length & ~1
    if even < checksum_offset + 4:
        raise PckError("file too small for a PE checksum")
    if checksum_offset % 2:
        raise PckError("PE CheckSum field is not 16-bit aligned")
    try:
        import numpy as np
    except ImportError:
        np = None
    if np is not None:
        words = np.frombuffer(buf[:even], dtype="<u2").astype(np.uint64)
        total = int(words.sum())
        total -= int(words[checksum_offset // 2:checksum_offset // 2 + 2].sum())
    else:  # pure-python fallback
        total = 0
        for i in range(0, even, 2):
            if checksum_offset <= i < checksum_offset + 4:
                continue
            total += buf[i] | (buf[i + 1] << 8)
    if length & 1:
        total += buf[length - 1]
    while total > 0xFFFF:
        total = (total & 0xFFFF) + (total >> 16)
    return (total + length) & 0xFFFFFFFF


def locate_pck(data: bytes) -> int:
    """Return pck_offset using the engine's trailing 'u64 size + GDPC' convention."""
    if len(data) < 16:
        raise PckError("file too small")
    magic = data[-4:]
    if magic != PCK_MAGIC:
        raise PckError(f"no trailing GDPC magic (got {magic!r})")
    pck_size = struct.unpack_from("<Q", data, len(data) - 12)[0]
    pck_offset = len(data) - 12 - pck_size
    if pck_offset < 0 or pck_offset + pck_size + 12 != len(data):
        raise PckError("pck offsets inconsistent with file size")
    if data[pck_offset:pck_offset + 4] != PCK_MAGIC:
        raise PckError("GDPC header not found at computed pck offset")
    return pck_offset


def parse_header(data: bytes, pck_offset: int) -> dict:
    magic = data[pck_offset:pck_offset + 4]
    if magic != PCK_MAGIC:
        raise PckError("bad pck header magic")
    fmt, vmaj, vmin, vpat, flags = struct.unpack_from("<IIIII", data, pck_offset + 4)
    file_base = struct.unpack_from("<Q", data, pck_offset + 24)[0]
    dir_offset = struct.unpack_from("<Q", data, pck_offset + 32)[0]
    reserved = struct.unpack_from("<16I", data, pck_offset + 40)
    pck_size = struct.unpack_from("<Q", data, len(data) - 12)[0]
    return {
        "pack_format_version": fmt,
        "engine_version": f"{vmaj}.{vmin}.{vpat}",
        "pack_flags": flags,
        "dir_encrypted": bool(flags & PACK_DIR_ENCRYPTED),
        "rel_filebase": bool(flags & PACK_REL_FILEBASE),
        "file_base": file_base,
        "dir_offset": dir_offset,
        "reserved": list(reserved),
        "pck_size": pck_size,
        "pck_offset": pck_offset,
        "header_bytes": PCK_HEADER_SIZE,
    }


def parse_directory(data: bytes, header: dict) -> list:
    if header["dir_encrypted"]:
        raise PckError("directory is encrypted (PACK_DIR_ENCRYPTED); unsupported")
    fmt = header["pack_format_version"]
    if fmt not in (PACK_FORMAT_VERSION_V3, PACK_FORMAT_VERSION_V4):
        raise PckError(f"pack_format_version {fmt} unsupported by this tool (v3/v4 only)")
    base = header["pck_offset"] + header["dir_offset"]
    count = struct.unpack_from("<I", data, base)[0]
    pos = base + 4
    entries = []
    for i in range(count):
        (plen,) = struct.unpack_from("<I", data, pos)
        pos += 4
        raw_path = data[pos:pos + plen]
        pos += plen
        path = raw_path.split(b"\0", 1)[0].decode("utf-8", errors="surrogateescape")
        ofs, size = struct.unpack_from("<QQ", data, pos)
        pos += 16
        md5 = data[pos:pos + 16]
        pos += 16
        (flags,) = struct.unpack_from("<I", data, pos)
        pos += 4
        entries.append({"index": i, "path": path, "ofs": ofs, "size": size,
                        "md5": md5.hex(), "flags": flags,
                        "encrypted": bool(flags & PACK_FILE_ENCRYPTED),
                        "removal": bool(flags & PACK_FILE_REMOVAL)})
    return entries


def stored_to_relative(path: str) -> str:
    """'res://a/b.txt' -> 'a/b.txt' ; keep other schemes intact but sanitised."""
    p = path
    for scheme in ("res://", "user://"):
        if p.startswith(scheme):
            p = p[len(scheme):]
            break
    p = p.replace("\\", "/").lstrip("/")
    parts = [x for x in p.split("/") if x not in ("", ".")]
    if any(x == ".." for x in parts):
        raise PckError(f"unsafe path in pck directory: {path!r}")
    return "/".join(parts)


def abs_offset(header: dict, ofs: int) -> int:
    return header["pck_offset"] + header["file_base"] + ofs


# ------------------------------------------------------------------- unpack

def unpack(exe_path: str, outdir: str, manifest_name: str = "_manifest.json") -> dict:
    with open(exe_path, "rb") as fh:
        data = fh.read()
    pck_offset = locate_pck(data)
    header = parse_header(data, pck_offset)
    entries = parse_directory(data, header)

    manifest = {
        "source_exe": os.path.basename(exe_path),
        "source_exe_size": len(data),
        "source_exe_sha256": hashlib.sha256(data).hexdigest(),
        "pck_offset": pck_offset,
        "header": header,
        "pe_pck_section": find_pck_section(data),
        "file_count": len(entries),
        "files": [],
    }

    mismatches = 0
    seen = set()
    for e in entries:
        rel = stored_to_relative(e["path"])
        if rel in seen:
            raise PckError(f"duplicate path after normalisation: {rel}")
        seen.add(rel)
        off = abs_offset(header, e["ofs"])
        blob = data[off:off + e["size"]]
        if len(blob) != e["size"]:
            raise PckError(f"truncated data for {e['path']}")
        got = hashlib.md5(blob).hexdigest()
        ok = got == e["md5"]
        if not ok:
            mismatches += 1
        dest = os.path.join(outdir, *rel.split("/"))
        os.makedirs(os.path.dirname(dest), exist_ok=True)
        with open(dest, "wb") as fh:
            fh.write(blob)
        manifest["files"].append({
            "path": e["path"],
            "rel_path": rel,
            "index": e["index"],
            "offset_abs": off,
            "offset_rel_filebase": e["ofs"],
            "size": e["size"],
            "md5_declared": e["md5"],
            "md5_actual": got,
            "md5_match": ok,
            "flags": e["flags"],
        })

    manifest["md5_mismatches"] = mismatches
    os.makedirs(outdir, exist_ok=True)
    with open(os.path.join(outdir, manifest_name), "w", encoding="utf-8") as fh:
        json.dump(manifest, fh, ensure_ascii=False, indent=2)
    return manifest


# -------------------------------------------------------------------- check

def check(exe_path: str) -> dict:
    with open(exe_path, "rb") as fh:
        data = fh.read()
    pck_offset = locate_pck(data)
    header = parse_header(data, pck_offset)
    entries = parse_directory(data, header)
    bad = []
    for e in entries:
        off = abs_offset(header, e["ofs"])
        got = hashlib.md5(data[off:off + e["size"]]).hexdigest()
        if got != e["md5"]:
            bad.append(e["path"])
    return {"file_count": len(entries), "md5_mismatches": len(bad), "bad": bad[:20],
            "pck_offset": pck_offset, "header": header}


# ------------------------------------------------------------------- repack

def _dir_blob(recs: list) -> bytes:
    """Serialise a v3/v4 directory: u32 count + per-file records."""
    out = bytearray()
    out += struct.pack("<I", len(recs))
    for path, ofs, size, md5, flags in recs:
        raw = path.encode("utf-8")
        pad = (-len(raw)) % 4
        out += struct.pack("<I", len(raw) + pad)
        out += raw + b"\0" * pad
        out += struct.pack("<QQ", ofs, size)
        out += md5
        out += struct.pack("<I", flags)
    return bytes(out)


def plan_pck(header_src: dict, files: list, alignment: int) -> dict:
    """Compute the pck layout without materialising it.

    Files are laid out compactly (each aligned to `alignment`) starting at `file_base`;
    the directory is written immediately after the last file, so `needed` is the pck
    length the packer would produce with zero slack (excluding the trailing 12 B).
    """
    file_base = align_up(PCK_HEADER_SIZE, alignment)
    pos = file_base
    recs = []
    for path, blob in files:
        pos = align_up(pos, alignment)
        ofs = pos - file_base
        pos += len(blob)
        recs.append((path, ofs, len(blob), hashlib.md5(blob).digest(), 0))
    dir_blob = _dir_blob(recs)
    return {"file_base": file_base, "recs": recs, "dir_blob": dir_blob,
            "needed": pos + len(dir_blob)}


def build_pck(header_src: dict, files: list, region_len: int, alignment: int) -> bytes:
    """Build a pck of exactly `region_len` bytes (excluding the trailing 12 B).

    files = [(stored_path, blob), ...] in directory order.
    Layout: header(104) | pad | data... | zero pad | directory（与官方导出一致：目录收在 pck 末尾）。
    """
    plan = plan_pck(header_src, files, alignment)
    if plan["needed"] > region_len:
        raise PckError(
            f"repacked pck needs {plan['needed']} bytes but the section only allows "
            f"{region_len}; shrink content or re-run repack with --grow to extend the PE "
            f"'pck' section")
    out = bytearray()
    out += PCK_MAGIC
    out += struct.pack("<IIIII",
                       header_src["pack_format_version"],
                       *[int(x) for x in header_src["engine_version"].split(".")],
                       header_src["pack_flags"])
    # placeholders for file_base / dir_offset
    out += struct.pack("<Q", 0)
    out += struct.pack("<Q", 0)
    out += struct.pack("<16I", *([0] * 16))
    assert len(out) == PCK_HEADER_SIZE
    out += b"\0" * (plan["file_base"] - len(out))
    data_end = 0
    for (_path, blob), rec in zip(files, plan["recs"]):
        out += b"\0" * (rec[1] - data_end)    # 与前一个文件的对齐填充
        data_end = rec[1] + len(blob)
        out += blob
    assert len(out) == plan["file_base"] + data_end
    out += b"\0" * (region_len - len(plan["dir_blob"]) - len(out))  # 目录前的对齐/填充（官方同样如此）
    dir_offset = len(out)
    out += plan["dir_blob"]
    if len(out) != region_len:
        raise PckError("internal layout error: directory must end at the pck end")

    struct.pack_into("<Q", out, 24, plan["file_base"])
    struct.pack_into("<Q", out, 32, dir_offset)
    return bytes(out)


def repack(orig_exe: str, indir: str, out_exe: str,
           manifest_name: str = "_manifest.json",
           grow: bool = False, update_checksum: bool = False) -> dict:
    with open(orig_exe, "rb") as fh:
        orig = fh.read()
    pck_offset = locate_pck(orig)
    header = parse_header(orig, pck_offset)
    orig_entries = parse_directory(orig, header)
    sec = find_pck_section(orig)
    if sec is None:
        raise PckError("orig exe has no PE section named 'pck'")
    if sec["rawoff"] != pck_offset:
        raise PckError(f"PE 'pck' section rawoff {sec['rawoff']:#x} != pck_offset {pck_offset:#x}")
    rawsize_in = sec["rawsize"]
    if rawsize_in != header["pck_size"] + 12:
        raise PckError("unexpected section size vs pck size")
    region_len = rawsize_in - 12

    man_path = os.path.join(indir, manifest_name)
    ordered = []           # (stored_path, rel_path)
    if os.path.isfile(man_path):
        with open(man_path, encoding="utf-8") as fh:
            man = json.load(fh)
        for f in sorted(man["files"], key=lambda x: x["index"]):
            ordered.append((f["path"], f["rel_path"]))
    else:
        print(f"warning: manifest not found at {man_path}; falling back to the "
              f"original exe file order ({len(orig_entries)} files)", file=sys.stderr)
        for e in orig_entries:
            ordered.append((e["path"], stored_to_relative(e["path"])))

    # 防静默丢失：indir 里任何不在打包清单的文件都硬报错（新增字体曾因此险被漏打包）。
    covered = {rel for _stored, rel in ordered}
    extras = []
    for dirpath, _dirs, fnames in os.walk(indir):
        for fn in fnames:
            full = os.path.join(dirpath, fn)
            if os.path.abspath(full) == os.path.abspath(man_path):
                continue
            rel_disk = os.path.relpath(full, indir).replace(os.sep, "/")
            if rel_disk not in covered:
                extras.append(rel_disk)
    if extras:
        shown = ", ".join(sorted(extras)[:10])
        raise PckError(
            f"{len(extras)} file(s) under indir are not in the packing list and would be "
            f"silently dropped ({shown}); align the manifest (rebuild it) or remove the "
            f"extra files")

    files = []
    for stored, rel in ordered:
        src = os.path.join(indir, *rel.split("/"))
        if not os.path.isfile(src):
            raise PckError(f"input file missing for {stored!r}: {src}")
        with open(src, "rb") as fh:
            files.append((stored, fh.read()))

    plan = plan_pck(header, files, DEFAULT_ALIGNMENT)
    rawsize_out = rawsize_in
    grow_report = None
    if plan["needed"] > region_len:
        if not grow:
            raise PckError(
                f"repacked pck needs {plan['needed']} bytes but the PE 'pck' section only "
                f"allows {region_len} (slack {region_len - plan['needed']}); re-run repack "
                f"with --grow to extend the section")
        if pck_offset + rawsize_in != len(orig):
            raise PckError(
                f"PE 'pck' section is not the last section of the file (section ends at "
                f"{pck_offset + rawsize_in:#x}, file ends at {len(orig):#x}); cannot grow "
                f"(appending would desync the trailing pck locator)")
        oph = pe_optional_header(orig)
        file_align = oph["file_alignment"]
        sec_hdr = pck_section_header_offset(orig)
        if file_align <= 0:
            raise PckError("invalid PE FileAlignment")
        grow_bytes = align_up(plan["needed"] - region_len, file_align)
        rawsize_out = rawsize_in + grow_bytes
        size_of_image_out = pe_min_size_of_image(orig)
        grow_report = {
            "needed_pck_len": plan["needed"],
            "region_len_in": region_len,
            "grow_bytes": grow_bytes,
            "file_alignment": file_align,
            "section_alignment": oph["section_alignment"],
            "section_rawsize_in": rawsize_in,
            "section_rawsize_out": rawsize_out,
            "vsize_unchanged": sec["vsize"],
            "size_of_image_in": oph["size_of_image"],
            "size_of_image_out": size_of_image_out,
        }
        region_len = rawsize_out - 12

    pck = build_pck(header, files, region_len, DEFAULT_ALIGNMENT)
    tail = struct.pack("<Q", region_len) + PCK_MAGIC
    assert len(pck) + len(tail) == rawsize_out

    out = bytearray(orig)
    out[pck_offset:pck_offset + rawsize_in] = pck + tail
    if grow_report is not None:
        struct.pack_into("<I", out, sec_hdr + 16, rawsize_out)          # 段表 SizeOfRawData
        struct.pack_into("<I", out, oph["size_of_image_offset"], size_of_image_out)
        if update_checksum:
            struct.pack_into("<I", out, oph["checksum_offset"], 0)
            struct.pack_into("<I", out, oph["checksum_offset"],
                             pe_checksum(out, oph["checksum_offset"]))
            grow_report["checksum_out"] = struct.unpack_from(
                "<I", out, oph["checksum_offset"])[0]
        else:
            grow_report["checksum_out"] = oph["checksum"]
            grow_report["checksum_kept"] = True
    os.makedirs(os.path.dirname(os.path.abspath(out_exe)), exist_ok=True)
    with open(out_exe, "wb") as fh:
        fh.write(out)

    # self-verification: re-parse the produced exe
    with open(out_exe, "rb") as fh:
        newdata = fh.read()
    off2 = locate_pck(newdata)
    h2 = parse_header(newdata, off2)
    e2 = parse_directory(newdata, h2)
    bad = []
    for e in e2:
        blob = newdata[abs_offset(h2, e["ofs"]):abs_offset(h2, e["ofs"]) + e["size"]]
        if hashlib.md5(blob).hexdigest() != e["md5"]:
            bad.append(e["path"])
    sizes_differ = [p for p, b in files
                    if any(x["path"] == p and x["size"] != len(b) for x in e2)]
    sec_out = find_pck_section(newdata)
    trailing_size = struct.unpack_from("<Q", newdata, len(newdata) - 12)[0]
    return {"out_exe": out_exe, "out_exe_size": len(newdata),
            "pck_offset_in": pck_offset, "pck_offset_out": off2,
            "section_rawsize": sec_out["rawsize"], "pck_region_len": region_len,
            "file_count": len(e2), "md5_mismatches_after_repack": len(bad),
            "size_mismatch": sizes_differ, "trailing_magic_ok": newdata[-4:] == PCK_MAGIC,
            "trailing_size": trailing_size,
            "trailing_size_consistent": trailing_size == sec_out["rawsize"] - 12,
            "section_at_eof": sec_out["rawoff"] + sec_out["rawsize"] == len(newdata),
            "grow": grow_report}


# ---------------------------------------------------------------------- CLI

def main(argv=None):
    ap = argparse.ArgumentParser(
        description="Godot 4 PCK (embedded in PE section) unpack/check/repack tool. "
                    "Format per godotengine/godot 4.7.2-stable core/io/pck_packer.cpp.")
    sub = ap.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("unpack", help="extract all files + _manifest.json")
    p.add_argument("exe")
    p.add_argument("outdir")
    p.add_argument("--manifest", default="_manifest.json")

    p = sub.add_parser("check", help="parse directory and verify every MD5")
    p.add_argument("exe")

    p = sub.add_parser("repack", help="rebuild pck into the PE 'pck' section")
    p.add_argument("orig_exe")
    p.add_argument("indir")
    p.add_argument("out_exe")
    p.add_argument("--manifest", default="_manifest.json")
    p.add_argument("--grow", action="store_true",
                   help="extend the 'pck' PE section (FileAlignment-aligned bytes appended "
                        "at EOF, section table + SizeOfImage synced) when the new pck does "
                        "not fit; without it an over-capacity repack fails")
    p.add_argument("--update-checksum", action="store_true",
                   help="recompute OptionalHeader CheckSum after growing (the OS loader "
                        "ignores it; the original exe's value is already stale)")

    a = ap.parse_args(argv)
    if a.cmd == "unpack":
        m = unpack(a.exe, a.outdir, a.manifest)
        print(f"pck_offset=0x{m['pck_offset']:X} files={m['file_count']} "
              f"md5_mismatches={m['md5_mismatches']} engine={m['header']['engine_version']}")
        return 1 if m["md5_mismatches"] else 0
    if a.cmd == "check":
        r = check(a.exe)
        print(f"files={r['file_count']} md5_mismatches={r['md5_mismatches']} "
              f"pck_offset=0x{r['pck_offset']:X} flags=0x{r['header']['pack_flags']:X}")
        return 1 if r["md5_mismatches"] else 0
    if a.cmd == "repack":
        r = repack(a.orig_exe, a.indir, a.out_exe, a.manifest,
                   grow=a.grow, update_checksum=a.update_checksum)
        print(json.dumps(r, ensure_ascii=False, indent=2))
        return 1 if r["md5_mismatches_after_repack"] else 0
    return 2


if __name__ == "__main__":
    sys.exit(main())