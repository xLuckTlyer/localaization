#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""extract_ink.py -- 从解包产物中还原 ink 叙事 JSON（产线 b）。

输入：`local/unpacked/.godot/imported/*.ink.json-*.res` 等 Godot 二进制资源
（容器 `RSCC` + zstd 块，见 `tools/godot_res.py` 头部注释中引用的 4.7.2 源码位置）。
输出：`local/extracted/ink/<名字>.json`（解码后的 ink JSON 明文）+ `_ink_report.json`。

用法：
    python tools/extract_ink.py [--unpacked DIR] [--out DIR]

依赖：标准库 + `zstandard`（RSCC 的 cmode=2 压缩块）。
"""

from __future__ import annotations

import argparse
import glob
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import godot_res as G  # noqa: E402


def stem(rel: str) -> str:
    """`x.ink.json-bebc....res` -> `x.ink.json`；`x.ink-6812....res` -> `x.ink`。"""
    base = os.path.basename(rel)
    if base.endswith(".res"):
        base = base[:-4]
    head, sep, tail = base.rpartition("-")
    if sep and len(tail) == 32:
        return head
    return base


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--unpacked", default=os.path.join("local", "unpacked"))
    ap.add_argument("--out", default=os.path.join("local", "extracted", "ink"))
    a = ap.parse_args(argv)

    pattern = os.path.join(a.unpacked, ".godot", "imported", "*.res")
    files = sorted(glob.glob(pattern))
    if not files:
        print(f"no imported resources found under {pattern}", file=sys.stderr)
        return 1
    os.makedirs(a.out, exist_ok=True)

    report = {"inputs": len(files), "outputs": [], "failures": []}
    for path in files:
        rel = os.path.relpath(path, a.unpacked).replace("\\", "/")
        try:
            info = G.parse_resource_file(path)
        except Exception as exc:  # noqa: BLE001
            report["failures"].append({"file": rel, "error": repr(exc)})
            continue
        entry = {"file": rel, "container": info["container"], "script_class": info["script_class"],
                 "resources": len(info["resources"]), "props": [], "written": None}
        payload = None
        for res in info["resources"]:
            for pname, (kind, value) in res["props"].items():
                entry["props"].append({"name": pname, "kind": kind,
                                       "size": len(value) if isinstance(value, (str, bytes, list)) else None})
                if kind == "STRING" and isinstance(value, str) and value.lstrip().startswith("{"):
                    payload = value
                elif kind == "PACKED_BYTE_ARRAY" and payload is None and len(value) > 1000:
                    payload = value.decode("utf-8", "replace")
        if payload is None:
            report["outputs"].append(entry)
            continue
        text = payload
        stats = None
        try:
            parsed = json.loads(text)
            # ink JSON：文本节点 = 以 '^' 开头的字符串字面量（可出现在任意嵌套层）
            stats_acc = [0, 0]

            def walk(node):
                if isinstance(node, list):
                    for item in node:
                        if isinstance(item, str) and item.startswith("^"):
                            stats_acc[0] += 1
                            stats_acc[1] += len(item) - 1
                        else:
                            walk(item)
                elif isinstance(node, dict):
                    for v in node.values():
                        walk(v)

            walk(parsed)
            all_strings = [0, 0]

            def walk_all(node):
                if isinstance(node, str):
                    all_strings[0] += 1
                    all_strings[1] += len(node)
                elif isinstance(node, list):
                    for item in node:
                        walk_all(item)
                elif isinstance(node, dict):
                    for k, v in node.items():
                        walk_all(k)
                        walk_all(v)

            walk_all(parsed)
            stats = {"inkVersion": parsed.get("inkVersion"),
                     "text_nodes": stats_acc[0], "text_chars": stats_acc[1],
                     "json_strings": all_strings[0], "json_string_chars": all_strings[1],
                     "listDefs": len(parsed.get("listDefs", {}))}
        except Exception as exc:  # noqa: BLE001
            report["failures"].append({"file": rel, "error": f"json.load failed: {exc!r}"})
            continue
        dest = os.path.join(a.out, stem(rel))
        with open(dest, "w", encoding="utf-8", newline="\n") as fh:
            fh.write(text)
        entry["written"] = os.path.relpath(dest, a.out).replace("\\", "/")
        entry["json"] = stats
        entry["chars"] = len(text)
        entry["bytes"] = len(text.encode("utf-8"))
        report["outputs"].append(entry)

    with open(os.path.join(a.out, "_ink_report.json"), "w", encoding="utf-8") as fh:
        json.dump(report, fh, ensure_ascii=False, indent=2)

    for e in report["outputs"]:
        print(f"{e['file']}: container={e['container']} type={e['script_class']} "
              f"props={[p['name'] for p in e['props']]} written={e['written']} json={e.get('json')}")
    for f in report["failures"]:
        print("FAIL", f, file=sys.stderr)
    return 1 if report["failures"] else 0


if __name__ == "__main__":
    sys.exit(main())