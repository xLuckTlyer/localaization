#!/usr/bin/env python3
# -*- coding: utf-8 -*-
r"""处理 Godot 4 导出的 PCK（支持 PE 内嵌 v3/v4 与独立 .pck v2/v3/v4）。

自动按文件头 GDPC 识别独立 .pck 与 PE 内嵌形态；check 检查目录和内容，
unpack 导出文件及清单，repack 从独立工作树打包到新文件。
清单决定路径和顺序，缺清单时警告并按原始目录回退；默认阻止未列文件（可用 --allow-extra 放行）。
独立 .pck 走流式读写与原子写盘，默认继承原包头版本、对齐值与物理排布顺序。
PE 内嵌仅 --grow 允许在容量不足时扩展末尾的 pck 段；--update-checksum 可重算 PE 校验和。"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import struct
import sys

PCK_MAGIC = b"GDPC"
PCK_HEADER_SIZE_V2 = 96        # standalone v2: magic..reserved (count starts at 96)
PCK_HEADER_SIZE = 104          # fixed part; file_base adds the alignment padding
PACK_FORMAT_VERSION_V2 = 2
PACK_FORMAT_VERSION_V3 = 3
PACK_FORMAT_VERSION_V4 = 4
PACK_DIR_ENCRYPTED = 1 << 0
PACK_REL_FILEBASE = 1 << 1
PACK_FILE_ENCRYPTED = 1 << 0
PACK_FILE_REMOVAL = 1 << 1
DEFAULT_ALIGNMENT = 16         # 按导出模板选择对齐值
STREAM_CHUNK_SIZE = 1 << 20    # 1 MiB streaming I/O buffer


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


# ------------------------------------------------------- standalone PCK (v2/v3/v4)

def is_standalone_pck(path: str) -> bool:
    """Return True if file begins with GDPC magic (standalone .pck rather than PE)."""
    with open(path, "rb") as fh:
        return fh.read(4) == PCK_MAGIC


def _hash_file_stream(path: str, algo: str) -> tuple[int, bytes]:
    """Stream-hash a file without loading it all into RAM; returns (size, digest)."""
    h = hashlib.new(algo)
    size = 0
    with open(path, "rb") as fh:
        while True:
            chunk = fh.read(STREAM_CHUNK_SIZE)
            if not chunk:
                break
            size += len(chunk)
            h.update(chunk)
    return size, h.digest()


def _md5_slice_stream(fh, offset: int, size: int) -> str:
    """Compute MD5 of [offset, offset+size) from an open binary stream."""
    fh.seek(offset)
    h = hashlib.md5()
    rem = size
    while rem > 0:
        chunk = fh.read(min(rem, STREAM_CHUNK_SIZE))
        if not chunk:
            raise PckError(f"truncated PCK payload at offset {offset} (remaining {rem})")
        h.update(chunk)
        rem -= len(chunk)
    return h.hexdigest()


def parse_standalone_header(fh, file_size: int) -> dict:
    fh.seek(0)
    prefix = fh.read(24)
    if len(prefix) < 24 or prefix[:4] != PCK_MAGIC:
        raise PckError("bad standalone pck header magic")
    fmt, vmaj, vmin, vpat, flags = struct.unpack_from("<IIIII", prefix, 4)
    if fmt == PACK_FORMAT_VERSION_V2:
        if file_size < PCK_HEADER_SIZE_V2 + 4:
            raise PckError("standalone v2 pck truncated in header")
        rest = fh.read(PCK_HEADER_SIZE_V2 - 24)
        file_base = struct.unpack_from("<Q", rest, 0)[0]
        reserved = struct.unpack_from("<16I", rest, 8)
        dir_offset = PCK_HEADER_SIZE_V2
        header_bytes = PCK_HEADER_SIZE_V2
    elif fmt in (PACK_FORMAT_VERSION_V3, PACK_FORMAT_VERSION_V4):
        if file_size < PCK_HEADER_SIZE:
            raise PckError(f"standalone v{fmt} pck truncated in header")
        rest = fh.read(PCK_HEADER_SIZE - 24)
        file_base, dir_offset = struct.unpack_from("<QQ", rest, 0)
        reserved = struct.unpack_from("<16I", rest, 16)
        header_bytes = PCK_HEADER_SIZE
    else:
        raise PckError(f"unsupported standalone pack_format_version {fmt}")
    return {
        "mode": "standalone",
        "pack_format_version": fmt,
        "engine_version": f"{vmaj}.{vmin}.{vpat}",
        "pack_flags": flags,
        "dir_encrypted": bool(flags & PACK_DIR_ENCRYPTED),
        "rel_filebase": bool(flags & PACK_REL_FILEBASE),
        "file_base": file_base,
        "dir_offset": dir_offset,
        "reserved": list(reserved),
        "pck_size": file_size,
        "pck_offset": 0,
        "header_bytes": header_bytes,
    }


def parse_standalone_directory(fh, header: dict, file_size: int) -> list:
    if header["dir_encrypted"]:
        raise PckError("directory is encrypted (PACK_DIR_ENCRYPTED); unsupported")
    fh.seek(header["dir_offset"])
    raw_cnt = fh.read(4)
    if len(raw_cnt) != 4:
        raise PckError("truncated standalone pck directory count")
    (count,) = struct.unpack("<I", raw_cnt)
    entries = []
    for i in range(count):
        raw_plen = fh.read(4)
        if len(raw_plen) != 4:
            raise PckError(f"truncated directory entry {i} path length")
        (plen,) = struct.unpack("<I", raw_plen)
        raw_path = fh.read(plen)
        meta = fh.read(36)
        if len(raw_path) != plen or len(meta) != 36:
            raise PckError(f"truncated directory entry {i}")
        path = raw_path.split(b"\0", 1)[0].decode("utf-8", errors="surrogateescape")
        ofs, size = struct.unpack_from("<QQ", meta, 0)
        md5 = meta[16:32]
        (eflags,) = struct.unpack_from("<I", meta, 32)
        removal = bool(eflags & PACK_FILE_REMOVAL)
        encrypted = bool(eflags & PACK_FILE_ENCRYPTED)
        if not removal:
            end_pos = header["file_base"] + ofs + size
            if end_pos > file_size:
                raise PckError(
                    f"entry {path!r} exceeds file size ({end_pos} > {file_size})")
        entries.append({
            "index": i, "path": path, "ofs": ofs, "size": size,
            "md5": md5.hex(), "flags": eflags,
            "encrypted": encrypted, "removal": removal,
            "raw_path_len": plen,
        })
    dir_end = fh.tell()
    if header["pack_format_version"] == PACK_FORMAT_VERSION_V2 and dir_end > header["file_base"]:
        raise PckError(f"v2 directory end {dir_end} exceeds file_base {header['file_base']}")
    header["dir_end"] = dir_end
    return entries


def detect_standalone_alignment(header: dict, entries: list, file_size: int) -> int:
    """Infer the payload alignment used when packing a standalone PCK."""
    active = sorted((e for e in entries if not e["removal"]), key=lambda x: x["ofs"])
    candidates = (1, 4, 8, 16, 32, 64)
    if len(active) >= 2:
        exact = []
        for a in candidates:
            if header["file_base"] % a != 0:
                continue
            if all(align_up(active[i]["ofs"] + active[i]["size"], a) == active[i + 1]["ofs"]
                   for i in range(len(active) - 1)):
                exact.append(a)
        if len(exact) == 1:
            return exact[0]
        if exact:
            return DEFAULT_ALIGNMENT if DEFAULT_ALIGNMENT in exact else max(exact)
    for a in (32, 16, 8, 4, 1):
        if header["file_base"] % a == 0 and all(e["ofs"] % a == 0 for e in active):
            if a == 32 and DEFAULT_ALIGNMENT == 16 and len(active) < 2:
                return DEFAULT_ALIGNMENT
            return a
    return DEFAULT_ALIGNMENT


def _unpack_standalone(pck_path: str, outdir: str, manifest_name: str = "_manifest.json") -> dict:
    file_size, sha256_bytes = _hash_file_stream(pck_path, "sha256")
    with open(pck_path, "rb") as fh:
        header = parse_standalone_header(fh, file_size)
        entries = parse_standalone_directory(fh, header, file_size)
        alignment = detect_standalone_alignment(header, entries, file_size)

        manifest = {
            "mode": "standalone",
            "source_pck": os.path.basename(pck_path),
            "source_pck_size": file_size,
            "source_pck_sha256": sha256_bytes.hex(),
            "alignment": alignment,
            "pck_offset": 0,
            "header": header,
            "file_count": len(entries),
            "files": [],
        }

        os.makedirs(outdir, exist_ok=True)
        mismatches = 0
        seen = set()
        for e in entries:
            if e["encrypted"]:
                raise PckError(f"encrypted file entry unsupported: {e['path']!r}")
            rel = stored_to_relative(e["path"])
            if rel in seen:
                raise PckError(f"duplicate path after normalisation: {rel}")
            seen.add(rel)
            if e["removal"]:
                manifest["files"].append({
                    "path": e["path"], "rel_path": rel, "index": e["index"],
                    "offset_abs": header["file_base"] + e["ofs"],
                    "offset_rel_filebase": e["ofs"], "size": 0,
                    "md5_declared": e["md5"], "md5_actual": e["md5"],
                    "md5_match": True, "flags": e["flags"], "removal": True,
                })
                continue
            off = abs_offset(header, e["ofs"])
            dest = os.path.join(outdir, *rel.split("/"))
            os.makedirs(os.path.dirname(dest), exist_ok=True)
            fh.seek(off)
            h = hashlib.md5()
            rem = e["size"]
            with open(dest, "wb") as out_fh:
                while rem > 0:
                    chunk = fh.read(min(rem, STREAM_CHUNK_SIZE))
                    if not chunk:
                        raise PckError(f"truncated data for {e['path']}")
                    h.update(chunk)
                    out_fh.write(chunk)
                    rem -= len(chunk)
            got = h.hexdigest()
            ok = got == e["md5"]
            if not ok:
                mismatches += 1
            manifest["files"].append({
                "path": e["path"], "rel_path": rel, "index": e["index"],
                "offset_abs": off, "offset_rel_filebase": e["ofs"],
                "size": e["size"], "md5_declared": e["md5"],
                "md5_actual": got, "md5_match": ok, "flags": e["flags"],
                "removal": False,
            })

    manifest["md5_mismatches"] = mismatches
    with open(os.path.join(outdir, manifest_name), "w", encoding="utf-8", newline="\n") as fh:
        json.dump(manifest, fh, ensure_ascii=False, indent=2)
    return manifest


def _check_standalone(pck_path: str) -> dict:
    file_size = os.path.getsize(pck_path)
    with open(pck_path, "rb") as fh:
        header = parse_standalone_header(fh, file_size)
        entries = parse_standalone_directory(fh, header, file_size)
        alignment = detect_standalone_alignment(header, entries, file_size)
        bad = []
        for e in entries:
            if e["encrypted"]:
                raise PckError(f"encrypted file entry unsupported: {e['path']!r}")
            if e["removal"]:
                continue
            got = _md5_slice_stream(fh, abs_offset(header, e["ofs"]), e["size"])
            if got != e["md5"]:
                bad.append(e["path"])
    return {
        "mode": "standalone", "file_count": len(entries),
        "md5_mismatches": len(bad), "bad": bad[:20],
        "pck_offset": 0, "alignment": alignment, "header": header,
    }


def _repack_standalone(orig_pck: str, indir: str, out_pck: str,
                       manifest_name: str = "_manifest.json",
                       alignment: int | None = None,
                       allow_extra: bool = False) -> dict:
    orig_size, orig_sha256_bytes = _hash_file_stream(orig_pck, "sha256")
    with open(orig_pck, "rb") as fh:
        header = parse_standalone_header(fh, orig_size)
        orig_entries = parse_standalone_directory(fh, header, orig_size)
        detected_align = detect_standalone_alignment(header, orig_entries, orig_size)

    orig_by_rel = {}
    for e in orig_entries:
        if e["encrypted"]:
            raise PckError(f"encrypted file entry unsupported: {e['path']!r}")
        orig_by_rel[stored_to_relative(e["path"])] = e

    man_path = os.path.join(indir, manifest_name)
    man_align = None
    ordered = []  # [(stored_path, rel_path, flags, removal, orig_ofs_or_None)]
    if os.path.isfile(man_path):
        with open(man_path, encoding="utf-8") as fh:
            man = json.load(fh)
        if isinstance(man.get("alignment"), int) and man["alignment"] > 0:
            man_align = man["alignment"]
        for f in sorted(man["files"], key=lambda x: x["index"]):
            stored = f["path"]
            rel = f.get("rel_path") or stored_to_relative(stored)
            flags = int(f.get("flags", 0))
            removal = bool(f.get("removal", bool(flags & PACK_FILE_REMOVAL)))
            if flags & PACK_FILE_ENCRYPTED:
                raise PckError(f"encrypted file entry unsupported: {stored!r}")
            orig_e = orig_by_rel.get(rel)
            orig_ofs = f.get("offset_rel_filebase",
                             f.get("ofs", orig_e["ofs"] if orig_e else None))
            ordered.append((stored, rel, flags, removal, orig_ofs))
    else:
        print(f"warning: manifest not found at {man_path}; falling back to the "
              f"original pck file order ({len(orig_entries)} files)", file=sys.stderr)
        for e in orig_entries:
            rel = stored_to_relative(e["path"])
            ordered.append((e["path"], rel, e["flags"], e["removal"], e["ofs"]))

    use_align = alignment or man_align or detected_align
    if use_align <= 0:
        raise PckError(f"invalid alignment: {use_align}")

    # 防静默漏打包：indir 内不在打包清单中的文件默认硬报错
    covered = {rel for _st, rel, _fl, rem, _oo in ordered if not rem}
    if not allow_extra:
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
                f"silently dropped ({shown}); align the manifest, remove the extra files, or "
                f"pass --allow-extra")

    # 扫描源文件大小与 MD5（流式，不缓存字节体）
    items = []
    changed = []
    for dir_idx, (stored, rel, flags, removal, orig_ofs) in enumerate(ordered):
        if removal:
            items.append({
                "dir_idx": dir_idx, "path": stored, "rel": rel, "src": None,
                "size": 0, "md5": bytes(16), "flags": flags | PACK_FILE_REMOVAL,
                "removal": True, "orig_ofs": orig_ofs,
            })
            if rel in orig_by_rel and not orig_by_rel[rel]["removal"]:
                changed.append({"path": stored, "old_size": orig_by_rel[rel]["size"],
                                "new_size": 0, "status": "removed"})
            continue
        src = os.path.join(indir, *rel.split("/"))
        if not os.path.isfile(src):
            raise PckError(f"input file missing for {stored!r}: {src}")
        fsize, md5_bytes = _hash_file_stream(src, "md5")
        items.append({
            "dir_idx": dir_idx, "path": stored, "rel": rel, "src": src,
            "size": fsize, "md5": md5_bytes, "flags": flags & ~PACK_FILE_REMOVAL,
            "removal": False, "orig_ofs": orig_ofs,
        })
        orig_e = orig_by_rel.get(rel)
        if orig_e is None:
            changed.append({"path": stored, "old_size": None, "new_size": fsize, "status": "added"})
        elif orig_e["md5"] != md5_bytes.hex() or orig_e["size"] != fsize:
            changed.append({"path": stored, "old_size": orig_e["size"], "new_size": fsize})

    # 数据区物理排布：沿用原包物理顺序（新增条目按目录序追加），确保无改动重建逐字节复现原包
    active_items = [it for it in items if not it["removal"]]
    phys_order = sorted(
        active_items,
        key=lambda it: (0, it["orig_ofs"], it["dir_idx"])
        if it["orig_ofs"] is not None else (1, 0, it["dir_idx"]),
    )

    fmt = header["pack_format_version"]
    vmaj, vmin, vpat = [int(x) for x in header["engine_version"].split(".")]
    pack_flags = header["pack_flags"]
    reserved = header["reserved"]
    if len(reserved) != 16:
        reserved = [0] * 16

    payload_ofs = 0
    for it in phys_order:
        it["new_ofs"] = payload_ofs
        payload_ofs = align_up(payload_ofs + it["size"], use_align)
    for it in items:
        if it["removal"]:
            it["new_ofs"] = payload_ofs

    recs = [(it["path"], it["new_ofs"], it["size"], it["md5"], it["flags"]) for it in items]
    dir_blob = _dir_blob(recs)

    out_abs = os.path.abspath(out_pck)
    os.makedirs(os.path.dirname(out_abs), exist_ok=True)
    tmp_out = f"{out_abs}.tmp.{os.getpid()}"
    try:
        with open(tmp_out, "wb") as out_fh:
            if fmt == PACK_FORMAT_VERSION_V2:
                file_base = align_up(PCK_HEADER_SIZE_V2 + len(dir_blob), use_align)
                hdr = bytearray()
                hdr += PCK_MAGIC
                hdr += struct.pack("<IIIII", fmt, vmaj, vmin, vpat, pack_flags)
                hdr += struct.pack("<Q", file_base)
                hdr += struct.pack("<16I", *reserved)
                assert len(hdr) == PCK_HEADER_SIZE_V2
                out_fh.write(hdr)
                out_fh.write(dir_blob)
                pad_hdr = file_base - (PCK_HEADER_SIZE_V2 + len(dir_blob))
                if pad_hdr:
                    out_fh.write(b"\0" * pad_hdr)
                for it in phys_order:
                    with open(it["src"], "rb") as src_fh:
                        while True:
                            chunk = src_fh.read(STREAM_CHUNK_SIZE)
                            if not chunk:
                                break
                            out_fh.write(chunk)
                    pad = align_up(it["size"], use_align) - it["size"]
                    if pad:
                        out_fh.write(b"\0" * pad)
            else:  # standalone v3/v4: header(104) | pad | data | directory
                file_base = align_up(PCK_HEADER_SIZE, use_align)
                dir_offset = file_base + payload_ofs
                hdr = bytearray()
                hdr += PCK_MAGIC
                hdr += struct.pack("<IIIII", fmt, vmaj, vmin, vpat, pack_flags)
                hdr += struct.pack("<QQ", file_base, dir_offset)
                hdr += struct.pack("<16I", *reserved)
                assert len(hdr) == PCK_HEADER_SIZE
                out_fh.write(hdr)
                pad_hdr = file_base - PCK_HEADER_SIZE
                if pad_hdr:
                    out_fh.write(b"\0" * pad_hdr)
                for it in phys_order:
                    with open(it["src"], "rb") as src_fh:
                        while True:
                            chunk = src_fh.read(STREAM_CHUNK_SIZE)
                            if not chunk:
                                break
                            out_fh.write(chunk)
                    pad = align_up(it["size"], use_align) - it["size"]
                    if pad:
                        out_fh.write(b"\0" * pad)
                out_fh.write(dir_blob)

        # 落盘前完整流式自检
        chk = _check_standalone(tmp_out)
        if chk["file_count"] != len(items) or chk["md5_mismatches"] != 0:
            raise PckError(
                f"self-verification failed: count={chk['file_count']}/{len(items)}, "
                f"md5_mismatches={chk['md5_mismatches']}")
        new_size, new_sha256_bytes = _hash_file_stream(tmp_out, "sha256")
        os.replace(tmp_out, out_abs)
    except Exception:
        if os.path.exists(tmp_out):
            try:
                os.remove(tmp_out)
            except OSError:
                pass
        raise

    return {
        "mode": "standalone",
        "orig": orig_pck,
        "orig_size": orig_size,
        "orig_sha256": orig_sha256_bytes.hex(),
        "out": out_pck,
        "new_size": new_size,
        "new_sha256": new_sha256_bytes.hex(),
        "alignment": use_align,
        "file_base": file_base,
        "file_count": chk["file_count"],
        "md5_mismatches_after_repack": chk["md5_mismatches"],
        "changed_files": changed,
        "changed_sum": len(changed),
    }


# ------------------------------------------------------------------- unpack

def unpack(exe_path: str, outdir: str, manifest_name: str = "_manifest.json") -> dict:
    if is_standalone_pck(exe_path):
        return _unpack_standalone(exe_path, outdir, manifest_name)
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
    if is_standalone_pck(exe_path):
        return _check_standalone(exe_path)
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
           grow: bool = False, update_checksum: bool = False,
           alignment: int | None = None, allow_extra: bool = False) -> dict:
    if is_standalone_pck(orig_exe):
        return _repack_standalone(orig_exe, indir, out_exe, manifest_name,
                                  alignment=alignment, allow_extra=allow_extra)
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

    # 防静默丢失：indir 里任何不在打包清单的文件默认硬报错（新增字体曾因此险被漏打包）。
    covered = {rel for _stored, rel in ordered}
    if not allow_extra:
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
                f"silently dropped ({shown}); align the manifest (rebuild it), remove the "
                f"extra files, or pass --allow-extra")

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
        description="Godot 4 PCK (embedded PE v3/v4 + standalone .pck v2/v3/v4) "
                    "unpack/check/repack tool.")
    sub = ap.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("unpack", help="extract all files + _manifest.json")
    p.add_argument("exe", help="embedded .exe or standalone .pck")
    p.add_argument("outdir")
    p.add_argument("--manifest", default="_manifest.json")

    p = sub.add_parser("check", help="parse directory and verify every MD5")
    p.add_argument("exe", help="embedded .exe or standalone .pck")

    p = sub.add_parser("repack", help="rebuild standalone .pck or PE-embedded 'pck' section")
    p.add_argument("orig_exe", help="original .exe or standalone .pck")
    p.add_argument("indir")
    p.add_argument("out_exe", help="output .exe or standalone .pck")
    p.add_argument("--manifest", default="_manifest.json")
    p.add_argument("--grow", action="store_true",
                   help="extend the 'pck' PE section (FileAlignment-aligned bytes appended "
                        "at EOF, section table + SizeOfImage synced) when the new pck does "
                        "not fit; without it an over-capacity repack fails")
    p.add_argument("--update-checksum", action="store_true",
                   help="recompute OptionalHeader CheckSum after growing (the OS loader "
                        "ignores it for ordinary applications)")
    p.add_argument("--alignment", type=int, default=None,
                   help="standalone .pck only: override detected payload alignment (bytes)")
    p.add_argument("--allow-extra", action="store_true",
                   help="allow files in indir that are absent from the packing list")

    a = ap.parse_args(argv)
    if a.cmd == "unpack":
        m = unpack(a.exe, a.outdir, a.manifest)
        extra = f" alignment={m['alignment']}" if m.get("mode") == "standalone" else ""
        print(f"mode={m.get('mode', 'embedded')} pck_offset=0x{m['pck_offset']:X} "
              f"files={m['file_count']} md5_mismatches={m['md5_mismatches']} "
              f"engine={m['header']['engine_version']}{extra}")
        return 1 if m["md5_mismatches"] else 0
    if a.cmd == "check":
        r = check(a.exe)
        extra = f" alignment={r['alignment']}" if r.get("mode") == "standalone" else ""
        print(f"mode={r.get('mode', 'embedded')} files={r['file_count']} "
              f"md5_mismatches={r['md5_mismatches']} pck_offset=0x{r['pck_offset']:X} "
              f"flags=0x{r['header']['pack_flags']:X}{extra}")
        return 1 if r["md5_mismatches"] else 0
    if a.cmd == "repack":
        r = repack(a.orig_exe, a.indir, a.out_exe, a.manifest,
                   grow=a.grow, update_checksum=a.update_checksum,
                   alignment=a.alignment, allow_extra=a.allow_extra)
        summary = {k: v for k, v in r.items() if k != "changed_files"}
        print(json.dumps(summary, ensure_ascii=False, indent=2))
        return 1 if r["md5_mismatches_after_repack"] else 0
    return 2


if __name__ == "__main__":
    sys.exit(main())
