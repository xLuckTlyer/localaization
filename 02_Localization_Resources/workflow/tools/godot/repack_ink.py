#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""repack_ink.py -- ink JSON 明文 -> Godot 二进制资源（`.res`）的写回/往返工具。

`tools/extract_ink.py` 是单向的（`.res` -> JSON 明文）。本脚本是其逆过程：把
明文的 ink JSON 重新封装成引擎可加载的 `.res`。

格式（Godot 4.7.2；来源见 `tools/godot_res.py` 头部引用的源码位置）：
  * 资源逻辑流 = `[文件头][字符串表][外部资源][内部资源]` + 资源体
    （`ustring` 类型名 + 属性数 + 每个属性 `u32 名字 sid` + 变体），
    逻辑流末尾是 `ResourceFormatSaverBinary` 写下的 `RSRC` 收尾魔数。
  * `.res` 文件 = `FileAccessCompressed` 容器：`RSCC` + `u32 cmode(=2 Zstd)` +
    `u32 block_size(=4096)` + `u32 total` + `u32 blocks[total/4096+1]` + 各块
    zstd 数据 + 文件末尾的 `RSCC` 收尾魔数。
  * ink 资源 = `InkResource`（`res://addons/inkgd/editor/import_plugins/ink_resource.gd`），
    唯一负载属性是 `json`（`STRING`，`u32 长度含尾部 NUL` + UTF-8 字节 + `0x00`）。

写回策略「模板补丁」：以原 `.res` 为模板，仅替换 `json` 属性字符串的字节区间
（长度前缀 + 数据 + NUL），其余字节原样保留，再按 `cmode=2 / block_size=4096 /
zstd level 3` 重新压缩（与引擎写出的块字节一致，见下）。因为负载是逻辑流最后
一段，改长度不会影响任何既有偏移（字符串表/内部资源偏移都在其之前）。

实测：未修改的 JSON 重新封装后与原始 `.res` **逐字节相等**（125244 B），
即写回路径无损。

用法：
    python tools/repack_ink.py build  --template T.res --json J.json --out O.res
    python tools/repack_ink.py verify --template T.res --json J.json [--res O.res]
    python tools/repack_ink.py roundtrip --template T.res --json J.json
"""

from __future__ import annotations

import argparse
import os
import struct
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import godot_res as G  # noqa: E402

BLOCK_SIZE = 4096
ZSTD_LEVEL = 3  # 引擎 FileAccessCompressed 写块用的等级；3 可逐块复现原文件
STRING_RV = (G.RV["STRING"], G.RV["STRING_NAME"])


def load_logical(path: str) -> bytes:
    """读 `.res`（RSCC）并解出逻辑流。"""
    with open(path, "rb") as fh:
        data = fh.read()
    if data[:4] != b"RSCC":
        raise ValueError(f"not an RSCC container: {path}")
    if data[-4:] != b"RSCC":
        raise ValueError(f"missing trailing RSCC magic: {path}")
    return G.decompress_rscc(data)


def compress_rscc(raw: bytes, level: int = ZSTD_LEVEL, block_size: int = BLOCK_SIZE) -> bytes:
    """按 FileAccessCompressed 布局封装逻辑流（含尾部 RSCC 魔数）。"""
    import zstandard
    blocks = [raw[i:i + block_size] for i in range(0, len(raw), block_size)]
    if not blocks:
        blocks = [b""]
    count = len(raw) // block_size + 1
    while len(blocks) < count:  # 整除时引擎会多写一个空块
        blocks.append(b"")
    c = zstandard.ZstdCompressor(level=level)
    comp = [c.compress(b) for b in blocks]
    head = b"RSCC" + struct.pack("<III", 2, block_size, len(raw))
    head += struct.pack("<%dI" % len(comp), *[len(b) for b in comp])
    return head + b"".join(comp) + b"RSCC"


def find_prop_span(raw: bytes, prop_name: str) -> tuple:
    """定位属性 `prop_name`（STRING）的 `(长度字段偏移, 数据偏移, 长度)`。"""
    b = G.Buf(raw, 0)
    b.u32()  # big_endian
    use_real64 = bool(b.u32())
    b.u32(); b.u32(); b.u32()  # version major/minor/format
    b.ustring()  # type name
    b.u64()      # importmd_ofs
    flags = b.u32()
    if flags & 8:
        b.u64()          # uid
        b.ustring()      # script class
    else:
        b.u64()
    for _ in range(11):  # RESERVED_FIELDS
        b.u32()
    string_table = [b.ustring() for _ in range(b.u32())]
    for _ in range(b.u32()):  # externals
        b.ustring(); b.ustring()
        if flags & 2:
            b.u64()
    internals = []
    for _ in range(b.u32()):
        ipath = b.ustring()
        internals.append((ipath, b.u64()))
    if len(internals) != 1:
        raise ValueError(f"expected exactly 1 internal resource, got {len(internals)}")
    b.p = internals[0][1]
    b.ustring()  # 资源类型名
    for _ in range(b.u32()):  # 属性个数
        sid = b.u32()
        pname = (b.take(sid & 0x7FFFFFFF).decode("utf-8", "replace")
                 if sid & 0x80000000 else string_table[sid])
        tpos = b.p
        t = b.u32()
        if t in STRING_RV:
            len_pos = b.p
            n = b.u32()
            data_pos = b.p
            if pname == prop_name:
                return len_pos, data_pos, n
            b.p = data_pos + n
        else:
            b.p = tpos
            G.decode_variant_resource(b, use_real64, string_table, 6)
    raise KeyError(f"property {prop_name!r} not found")


def build(template: str, json_path: str, out_path: str, level: int = ZSTD_LEVEL) -> dict:
    raw = load_logical(template)
    len_pos, data_pos, length = find_prop_span(raw, "json")
    payload = raw[data_pos:data_pos + length]
    if payload[-1:] != b"\x00":
        raise ValueError("json property is not NUL-terminated as expected")
    with open(json_path, "rb") as fh:
        text = fh.read()
    enc = text + b"\x00"
    raw2 = raw[:len_pos] + struct.pack("<I", len(enc)) + enc + raw[data_pos + length:]
    blob = compress_rscc(raw2, level=level)
    with open(out_path, "wb") as fh:
        fh.write(blob)
    return {"template": template, "json": os.path.basename(json_path),
            "template_bytes": os.path.getsize(template), "out_bytes": len(blob),
            "logical_bytes_old": len(raw), "logical_bytes_new": len(raw2),
            "payload_bytes": len(text), "identical_to_template": blob == open(template, "rb").read()}


def verify(template: str, json_path: str, res_path: str | None = None, log=print) -> dict:
    """解回 `.res` 里的 json 负载，与明文逐字节比对。"""
    res_path = res_path or template
    info = G.parse_resource_file(res_path)
    props = info["resources"][0]["props"]
    if "json" not in props:
        raise KeyError("no `json` property in rebuilt resource")
    kind, value = props["json"]
    if kind != "STRING":
        raise ValueError(f"`json` property is {kind}, expected STRING")
    got = value.encode("utf-8")
    with open(json_path, "rb") as fh:
        want = fh.read()
    ok = got == want
    if not ok:
        for i, (x, y) in enumerate(zip(got, want)):
            if x != y:
                log(f"first diff at byte {i}: got {x:#04x} want {y:#04x}")
                break
        else:
            log(f"length mismatch got={len(got)} want={len(want)}")
    return {"res": res_path, "script_class": info.get("script_class"),
            "container": info["container"], "payload_bytes": len(got),
            "expected_bytes": len(want), "roundtrip_ok": ok,
            "resource_type": info["type"]}


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("build")
    p.add_argument("--template", required=True)
    p.add_argument("--json", required=True)
    p.add_argument("--out", required=True)
    p.add_argument("--level", type=int, default=ZSTD_LEVEL)
    p = sub.add_parser("verify")
    p.add_argument("--template", required=True)
    p.add_argument("--json", required=True)
    p.add_argument("--res")
    p = sub.add_parser("roundtrip")
    p.add_argument("--template", required=True)
    p.add_argument("--json", required=True)
    p.add_argument("--out", default=os.path.join("local", "test_build", "_ink_roundtrip.res"))
    p.add_argument("--report", help="把结果 JSON 写到该路径（便于留证）")
    a = ap.parse_args(argv)

    if a.cmd == "build":
        import json
        print(json.dumps(build(a.template, a.json, a.out, a.level), ensure_ascii=False, indent=2))
        return 0
    if a.cmd == "verify":
        import json
        r = verify(a.template, a.json, a.res)
        print(json.dumps(r, ensure_ascii=False, indent=2))
        return 0 if r["roundtrip_ok"] else 1

    # roundtrip：build -> verify -> 与模板逐字节比对
    import json
    os.makedirs(os.path.dirname(a.out) or ".", exist_ok=True)
    b = build(a.template, a.json, a.out)
    v = verify(a.template, a.json, a.out)
    with open(a.template, "rb") as fh:
        same_as_template = fh.read() == open(a.out, "rb").read()
    result = {"built": b, "verified": v, "rebuilt_equals_template_bytes": same_as_template}
    if a.report:
        with open(a.report, "w", encoding="utf-8", newline="\n") as fh:
            json.dump(result, fh, ensure_ascii=False, indent=2)
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0 if v["roundtrip_ok"] else 1


if __name__ == "__main__":
    sys.exit(main())