#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""gdc_replace_strings.py -- 把硬编码机翻（`local/corpus/mt/hardcoded_batch_1_zh.tsv`）
应用到 `local/build_zh/tree/**/*.gdc` 的字符串常量池（同索引位替换）。

`.gdc` 布局（`modules/gdscript/gdscript_tokenizer_buffer.cpp::set_code_buffer()`）：
    `GDSC` + u32 TOKENIZER_VERSION + u32 decompressed_size（0=未压缩）+ zstd 数据；
    解压后：[u32 ident_count][u32 const_count][u32 token_line_count][u32 token_count]
    + identifier[] + constant[]（marshalls `decode_variant`）+ 行/列表 + token[]。

常量池里的 STRING 条目编码 = `u32 字节长度` + UTF-8 字节 + 0 填充至 4B 对齐
（`marshalls.cpp::_decode_string`/`_encode_string`）。本脚本做「同索引位替换」：
按常量顺序定位每个 STRING 条目的字节区间（不依赖偏移表），用译文重新编码该条目
（长度可变），其余字节（identifiers / 其它常量 / 行列表 / token 流）原样顺移保留，
更新文件头 `decompressed_size` 后整体重压缩。因为 token 通过 **常量下标** 引用常量，
位移不影响引用；identifiers 段在所有常量之前，亦不受影响。

匹配前把 TSV 的转义写法（`\\r`/`\\n`/`\\t`，与 `local/extracted/gdc/*.txt`、
`hardcoded_strings.tsv` 同一口径）反转义；同一字符串在所有 `.gdc` 中的**全部出现**
都会被替换。

TSV 第 4 列 `file`（可选）把该行限制到命中的文件（相对 tree 的路径 glob，如
`scripts/commands/SocialCommand.gdc`；留空 = 全树）。用于「同一字面量在别的文件里另有语义」
时必须只改一个文件的场合（如 `follow`/`hide`/`signal booster`）；此时报告里的
`targets_still_present_out_of_scope` 会列出范围外仍保留该英文的文件（预期行为）。

用法：
    python tools/gdc_replace_strings.py [--tree local/build_zh/tree] [--tsv PATH]
                                       [--report PATH]

可复跑：始终以 tree 现值重解；替换后再次运行不再改动（幂等——除 en==zh 的 no-op 外，
所有目标 en 都已不存在于 tree）。
"""

from __future__ import annotations

import argparse
import collections
import fnmatch
import glob
import json
import os
import struct
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import godot_res as G  # noqa: E402

TOKEN_BYTE_MASK = 0x80  # 实测 118/118：首字节 & 0x80 -> 8 字节 token，否则 5 字节


def unescape(s: str) -> str:
    """反转义 `\\r`/`\\n`/`\\t`（与 classify_gdc_strings.esc 互逆）。"""
    return s.replace("\\r", "\r").replace("\\n", "\n").replace("\\t", "\t")


def load_mapping(tsv: str):
    """TSV -> ([(en, zh, note, scope, line_no)], header)。无引号解析：制表符即分隔符。

    可选第 4 列 `file`：相对 `--tree` 的路径 glob（正斜杠，如 `scripts/commands/SocialCommand.gdc`），
    该行只对命中的文件生效；留空 = 全树生效（与旧 3 列 TSV 行为完全一致）。
    """
    rows = []
    with open(tsv, encoding="utf-8-sig", newline="") as fh:
        header = fh.readline().rstrip("\r\n").split("\t")
        if header[:2] != ["string", "zh"]:
            raise SystemExit(f"unexpected header {header}")
        for n, line in enumerate(fh, 2):
            line = line.rstrip("\r\n")
            if not line:
                continue
            cols = line.split("\t")
            if len(cols) < 2:
                raise SystemExit(f"line {n}: expected >=2 tab fields, got {len(cols)}")
            rows.append((unescape(cols[0]), unescape(cols[1]),
                         cols[2] if len(cols) > 2 else "",
                         cols[3].strip() if len(cols) > 3 else "", n))
    return rows, header


def scope_match(scope: str, rel: str) -> bool:
    """scope 为空 = 全树；否则按 glob 匹配 tree 相对路径（同时接受 basename 简写）。"""
    if not scope:
        return True
    return fnmatch.fnmatch(rel, scope) or fnmatch.fnmatch(os.path.basename(rel), scope)


def encode_string(value: str) -> bytes:
    raw = value.encode("utf-8")
    return struct.pack("<I", len(raw)) + raw + b"\x00" * ((-len(raw)) % 4)


def load_contents(data: bytes):
    if data[:4] != b"GDSC":
        raise ValueError("not a GDSC buffer")
    version, dsz = struct.unpack_from("<II", data, 4)
    if dsz == 0:
        return version, 0, data[12:]
    import zstandard
    return version, dsz, zstandard.ZstdDecompressor().decompress(
        data[12:], max_output_size=dsz)


def validate(contents: bytes) -> None:
    """按 set_code_buffer 读侧走完整个逻辑流，断言恰好消费完（total_len == 0）。"""
    b = G.Buf(contents, 0)
    ident_count, const_count, line_count, token_count = b.u32(), b.u32(), b.u32(), b.u32()
    for _ in range(ident_count):
        n = b.u32()
        for _ in range(n):
            b.take(4)
    for _ in range(const_count):
        G.decode_variant_marshalls(b)
    for _ in range(2 * line_count):  # token_lines[] + token_columns[]：(index, value) 各 u32
        b.take(8)
    for _ in range(token_count):
        b.take(8 if (contents[b.p] & TOKEN_BYTE_MASK) else 5)
    if b.p != len(contents):
        raise ValueError(f"structural mismatch: consumed {b.p} of {len(contents)}")


def patch(data: bytes, mapping: dict) -> tuple:
    """返回 (new_data, applied)；applied = [{"index","old","new"}]（按常量下标）。"""
    version, dsz, contents = load_contents(data)
    b = G.Buf(contents, 0)
    ident_count, const_count = b.u32(), b.u32()
    b.u32()
    b.u32()  # token_line_count / token_count 不改动，跳过
    for _ in range(ident_count):
        n = b.u32()
        for _ in range(n):
            b.take(4)
    spans = []
    for ci in range(const_count):
        hdr = b.p
        kind, value = G.decode_variant_marshalls(b)
        if kind == "STRING" and value in mapping and mapping[value] != value:
            # 只替换字符串体（u32 长度 + 字节 + 4B 填充），保留 4 字节 variant 头
            spans.append((ci, value, mapping[value], hdr + 4, b.p))

    out, prev, applied = bytearray(), 0, []
    for ci, old, new, start, end in spans:
        out += contents[prev:start]
        out += encode_string(new)
        prev = end
        applied.append({"index": ci, "old": old, "new": new})
    out += contents[prev:]
    new_contents = bytes(out)
    validate(new_contents)
    header = b"GDSC" + struct.pack("<II", version, len(new_contents) if dsz else 0)
    if dsz:
        import zstandard
        blob = zstandard.ZstdCompressor(level=3).compress(new_contents)
    else:
        blob = new_contents
    return header + blob, applied


def read_constants(data: bytes) -> dict:
    version, dsz, contents = load_contents(data)
    validate(contents)
    b = G.Buf(contents, 0)
    ident_count, const_count = b.u32(), b.u32()
    line_count, token_count = b.u32(), b.u32()
    for _ in range(ident_count):
        n = b.u32()
        for _ in range(n):
            b.take(4)
    consts = [G.decode_variant_marshalls(b) for _ in range(const_count)]
    return {"version": version, "decompressed_size": dsz,
            "identifiers": ident_count, "constant_count": const_count,
            "token_line_count": line_count, "token_count": token_count,
            "constants": consts, "contents_len": len(contents)}


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--tree", default=os.path.join("local", "build_zh", "tree"))
    ap.add_argument("--source", default=os.path.join("local", "unpacked"),
                    help="只读源树，仅用于核对 TSV 每个 en 是否真实存在（可复跑幂等）")
    ap.add_argument("--tsv", default=os.path.join("local", "corpus", "mt",
                                                  "hardcoded_batch_1_zh.tsv"))
    ap.add_argument("--report", default=os.path.join("local", "build_zh",
                                                     "_gdc_replace_report.json"))
    a = ap.parse_args(argv)

    rows, _header = load_mapping(a.tsv)
    mapping = {}
    scopes = {}
    for en, zh, note, scope, n in rows:
        if en in mapping and (mapping[en] != zh or scopes.get(en, "") != scope):
            raise SystemExit(f"conflicting zh/scope for {en!r} (line {n})")
        mapping[en] = zh
        if scope:
            scopes[en] = scope
    changed_pairs = {en for en, zh in mapping.items() if en != zh}

    files = sorted(glob.glob(os.path.join(a.tree, "**", "*.gdc"), recursive=True))
    if not files:
        raise SystemExit(f"no .gdc found under {a.tree}")

    # 源树（只读）字符串普查：核对该批每个 en 是否存在（不受重跑影响）
    en_occ = collections.Counter()
    en_occ_files = collections.defaultdict(set)   # en -> {tree 相对路径}
    src_files = sorted(glob.glob(os.path.join(a.source, "**", "*.gdc"), recursive=True))
    if not src_files:
        raise SystemExit(f"no .gdc found under source {a.source}")
    for path in src_files:
        srel = os.path.relpath(path, a.source).replace("\\", "/")
        for k, v in read_constants(open(path, "rb").read())["constants"]:
            if k == "STRING":
                en_occ[v] += 1
                en_occ_files[v].add(srel)

    post_occ = collections.Counter()             # tree patch 后（全局）
    post_occ_by_file = collections.defaultdict(collections.Counter)
    per_file, replaced_total = [], 0
    for path in files:
        rel = os.path.relpath(path, a.tree).replace("\\", "/")
        fm = {en: zh for en, zh in mapping.items() if scope_match(scopes.get(en, ""), rel)}
        data = open(path, "rb").read()
        before = read_constants(data)
        new_data, applied = patch(data, fm)
        if applied:
            with open(path, "wb") as fh:
                fh.write(new_data)
        after = read_constants(open(path, "rb").read())

        cb, ca = before["constants"], after["constants"]
        for k, v in ca:
            if k == "STRING":
                post_occ[v] += 1
                post_occ_by_file[v][rel] += 1

        # 逐条 diff：常量数不变；非 STRING 常量逐条相等；STRING 只应按（该文件有效的）映射改写
        diff_ok = len(cb) == len(ca)
        per_index = []
        for i, (kb, va) in enumerate(cb):
            ka, vb = ca[i]
            if (kb, va) == (ka, vb):
                continue
            per_index.append({"index": i, "kind": kb, "before": va, "after": vb})
            if kb != "STRING" or ka != "STRING" or fm.get(va) != vb:
                diff_ok = False
        replaced_total += len(applied)
        per_file.append({
            "file": rel,
            "replaced": len(applied),
            "constant_count_before": before["constant_count"],
            "constant_count_after": after["constant_count"],
            "identifiers": after["identifiers"],
            "tokens": after["token_count"],
            "version": after["version"],
            "decompressed_size": after["decompressed_size"],
            "contents_len": after["contents_len"],
            "diff_ok": diff_ok,
            "changed": per_index,
        })

    missing = sorted({en for en in mapping
                      if en_occ[en] == 0
                      or (scopes.get(en, "") and not any(scope_match(scopes[en], f)
                                                         for f in en_occ_files[en]))})
    residual = sorted({en for en in changed_pairs
                       if any(scope_match(scopes.get(en, ""), f) and n > 0
                              for f, n in post_occ_by_file[en].items())
                       or (not scopes.get(en, "") and post_occ[en] > 0)})
    pairs_applied = [{"en": en, "zh": mapping[en], "occurrences": en_occ[en],
                      "files": sorted(en_occ_files[en]),
                      "scope": scopes.get(en, ""),
                      "zh_after": post_occ[mapping[en]]} for en in sorted(changed_pairs)]

    out_of_scope = {en: sorted(f for f, n in post_occ_by_file[en].items() if n > 0)
                    for en in sorted(changed_pairs)
                    if scopes.get(en, "")
                    and any(n > 0 for f, n in post_occ_by_file[en].items()
                            if not scope_match(scopes[en], f))}

    report = {
        "tsv": a.tsv,
        "source": a.source,
        "tree": a.tree,
        "rows": len(rows),
        "scoped_rows": sum(1 for en in mapping if scopes.get(en, "")),
        "distinct_en": len(mapping),
        "noop_en_equals_zh": len(mapping) - len(changed_pairs),
        "files_scanned": len(files),
        "source_files_scanned": len(src_files),
        "files_patched": sum(1 for f in per_file if f["replaced"]),
        "entries_replaced_total": replaced_total,
        "targets_missing_from_tree": missing,
        "targets_still_present": residual,
        "targets_still_present_out_of_scope": out_of_scope,
        "all_diffs_ok": all(f["diff_ok"] for f in per_file),
        "pairs_applied": pairs_applied,
        "per_file": per_file,
    }
    os.makedirs(os.path.dirname(a.report) or ".", exist_ok=True)
    with open(a.report, "w", encoding="utf-8", newline="\n") as fh:
        json.dump(report, fh, ensure_ascii=False, indent=2)

    print(json.dumps({k: v for k, v in report.items()
                      if k not in ("per_file", "pairs_applied")},
                     ensure_ascii=False, indent=2))
    print("per-file replaced:",
          {f["file"]: f["replaced"] for f in per_file if f["replaced"]})
    return 0 if (report["all_diffs_ok"] and not missing and not residual) else 1


if __name__ == "__main__":
    sys.exit(main())