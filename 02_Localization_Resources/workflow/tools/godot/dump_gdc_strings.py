#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""dump_gdc_strings.py -- 导出全部 .gdc 的字符串常量池明文（产线 c）。

格式依据：`modules/gdscript/gdscript_tokenizer_buffer.cpp::set_code_buffer()`
    `GDSC` + u32 TOKENIZER_VERSION + u32 decompressed_size(0=未压缩) + zstd 数据；
    解压后 = u32 identifier_count / u32 constant_count / u32 token_line_count / u32 token_count，
    随后 identifier[]（字符数 + 每字符 4 字节、字节 XOR 0xb6 的 UTF-32），
    再 constant[]（`core/io/marshalls.cpp::decode_variant()` 编码）。

输出：
    local/extracted/gdc/<相对路径>.txt     每个脚本一段「常量池明文」（头部注释 + 逐条列出）
    local/extracted/gdc/_gdc_report.json   每文件统计（identifiers/constants/KEY 计数）
    local/extracted/gdc/_gdc_key_candidates.txt  全量 KEY 形式字符串（供产线 a 回收 msgid）

用法：
    python tools/dump_gdc_strings.py [--unpacked DIR] [--out DIR]
"""

from __future__ import annotations

import argparse
import glob
import json
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import godot_res as G  # noqa: E402

KEY_RE = re.compile(r"^[A-Z][A-Z0-9_]*$")
KEY_MIN = 3  # 与「KEY 形式条目」定义一致：全大写+下划线/数字，长度 >= 3


def is_key(s: str) -> bool:
    return len(s) >= KEY_MIN and bool(KEY_RE.match(s))


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--unpacked", default=os.path.join("local", "unpacked"))
    ap.add_argument("--out", default=os.path.join("local", "extracted", "gdc"))
    a = ap.parse_args(argv)

    files = sorted(glob.glob(os.path.join(a.unpacked, "**", "*.gdc"), recursive=True))
    if not files:
        print("no .gdc found", file=sys.stderr)
        return 1
    os.makedirs(a.out, exist_ok=True)

    report = {"files": [], "total_strings": 0, "total_keys": 0, "total_constants": 0,
              "total_identifiers": 0, "failures": []}
    all_keys = set()
    for path in files:
        rel = os.path.relpath(path, a.unpacked).replace("\\", "/")
        try:
            d = G.decode_gdc(open(path, "rb").read())
        except Exception as exc:  # noqa: BLE001
            report["failures"].append({"file": rel, "error": repr(exc)})
            continue
        strings = [v for k, v in d["constants"] if k == "STRING"]
        keys = [s for s in strings if is_key(s)]
        all_keys.update(keys)

        dest = os.path.join(a.out, *rel.split("/")) + ".txt"
        os.makedirs(os.path.dirname(dest), exist_ok=True)
        with open(dest, "w", encoding="utf-8", newline="\n") as fh:
            fh.write(f"# gdc: {rel}\n")
            fh.write(f"# tokenizer_version={d['version']} decompressed={d['decompressed_size']} "
                     f"tokens={d['token_count']} identifiers={d['identifier_count']} "
                     f"constants={d['constant_count']} strings={len(strings)} keys={len(keys)}\n")
            fh.write("# --- identifiers ---\n")
            for s in d["identifiers"]:
                fh.write(s + "\n")
            fh.write("# --- string constants (\\r / \\n escaped so one literal per line) ---\n")
            for s in strings:
                fh.write(s.replace("\r", "\\r").replace("\n", "\\n"))
                fh.write("\n")

        report["files"].append({
            "file": rel, "written": os.path.relpath(dest, a.out).replace("\\", "/"),
            "identifiers": d["identifier_count"], "constants": d["constant_count"],
            "strings": len(strings), "keys": len(keys),
            "text_chars": sum(len(s) for s in strings),
        })
        report["total_strings"] += len(strings)
        report["total_keys"] += len(keys)
        report["total_constants"] += d["constant_count"]
        report["total_identifiers"] += d["identifier_count"]

    with open(os.path.join(a.out, "_gdc_report.json"), "w", encoding="utf-8") as fh:
        json.dump(report, fh, ensure_ascii=False, indent=2)
    with open(os.path.join(a.out, "_gdc_key_candidates.txt"), "w", encoding="utf-8", newline="\n") as fh:
        for s in sorted(all_keys):
            fh.write(s + "\n")

    print(f"files={len(report['files'])}/{len(files)} constants={report['total_constants']} "
          f"string_literals={report['total_strings']} key_form={report['total_keys']} "
          f"unique_keys={len(all_keys)} failures={len(report['failures'])}")
    for f in report["failures"]:
        print("FAIL", f, file=sys.stderr)
    return 1 if report["failures"] else 0


if __name__ == "__main__":
    sys.exit(main())