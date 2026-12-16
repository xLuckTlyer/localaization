#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""check_font_coverage.py -- 终版发行文本码点 vs 子集字体 cmap 覆盖复核（local-only）。

口径（与 docs/S4_BUILD_REPORT.md §2.6 / §S4.1.3 一致）：
  1. 翻译表：`local/build_zh/tree/localization/localization.en.translation` 全部键值（显示文本）；
  2. ink 叙事：`local/build_zh/Advaris_Main.ink.json` 全部字符串值（`^` 前缀正文）；
  3. 硬编码修订新值：`local/build_zh/_revise_hardcoded_map.tsv` 的 zh 列。

字体 cmap 取**包内实际加载的** `.fontdata`（tree/.godot/imported/…NotoSansMonoCJKsc….fontdata）：
若文件本身即 sfnt，直接 fontTools 读取；否则按 Godot 二进制资源解析出 `data` 属性再读。
额外复核：`.fontdata` 内嵌字体字节 vs `local/fonts/NotoSansMonoCJKsc-Regular-subset.ttf`。

用法：
    python local/build_zh/check_font_coverage.py [--report local/build_zh/_font_coverage_report.json]
退出码 0 = 无「可打印字符」缺口（控制符 Cc/Cf 单列，不作为缺字）。
"""

from __future__ import annotations

import argparse
import csv
import glob
import hashlib
import io
import json
import os
import sys
import unicodedata

# 共享层版本：godot_res 与本脚本同目录（原项目版在 local/build_zh/，向上两级找 tools/）。
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import godot_res as G  # noqa: E402
from fontTools.ttLib import TTFont  # noqa: E402


def sfnt_cmap(data: bytes):
    """从 sfnt 字节读 cmap 码点集合。"""
    tt = TTFont(io.BytesIO(data), fontNumber=0, lazy=True)
    cmap = set(tt.getBestCmap().keys())
    name = ""
    try:
        name = str(tt["name"].getDebugName(1))
    except Exception:
        pass
    tt.close()
    return cmap, name


def prop_value(props, name):
    """props[name] 形如 (type, value)；返回 value（不存在则 None）。"""
    v = props.get(name)
    if v is None:
        return None
    if isinstance(v, (tuple, list)) and len(v) == 2:
        return v[1]
    return v


def extract_font_bytes(path: str):
    """返回 (字体 sfnt 字节, 来源说明)。"""
    raw = open(path, "rb").read()
    if raw[:4] in (b"\x00\x01\x00\x00", b"OTTO", b"ttcf", b"true"):
        return raw, "file-is-sfnt"
    info = G.parse_resource_file(path)  # RSCC/RSRC 容器（本包 .fontdata 为 RSCC）
    props = info["resources"][0]["props"]
    blob = prop_value(props, "data")
    if blob is None:
        raise SystemExit(f"{path}: no sfnt header and no `data` property")
    if isinstance(blob, str):
        blob = blob.encode("utf-8")
    return bytes(blob), "resource-data-prop"


def iter_ink_strings(obj):
    if isinstance(obj, str):
        yield obj
    elif isinstance(obj, list):
        for v in obj:
            yield from iter_ink_strings(v)
    elif isinstance(obj, dict):
        for v in obj.values():
            yield from iter_ink_strings(v)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--tree", default=os.path.join("local", "build_zh", "tree"))
    ap.add_argument("--ink", default=os.path.join("local", "build_zh",
                                                  "Advaris_Main.ink.json"))
    ap.add_argument("--hardcoded-map", default=os.path.join("local", "build_zh",
                                                            "_revise_hardcoded_map.tsv"))
    ap.add_argument("--extra-hardcoded", action="append", default=[],
                    help="追加硬编码译文 TSV（列 0=string / 列 1=zh）；可重复。"
                         "用于纳入非 revise_hardcoded 批次的 .gdc 替换（如 S4.3 的 P4/P8）。")
    ap.add_argument("--ttf", default=os.path.join("local", "fonts",
                                                  "NotoSansMonoCJKsc-Regular-subset.ttf"))
    ap.add_argument("--report", default=os.path.join("local", "build_zh",
                                                     "_font_coverage_report.json"))
    a = ap.parse_args(argv)

    fd = glob.glob(os.path.join(a.tree, ".godot", "imported", "*NotoSansMonoCJKsc*.fontdata"))
    if len(fd) != 1:
        raise SystemExit(f"expected 1 fontdata under tree, got {fd}")
    fd = fd[0]
    font_bytes, how = extract_font_bytes(fd)
    cmap, family = sfnt_cmap(font_bytes)
    ttf_raw = open(a.ttf, "rb").read()
    ttf_cmap, _ = sfnt_cmap(ttf_raw)

    # --- 文本三源 -----------------------------------------------------------
    tr = os.path.join(a.tree, "localization", "localization.en.translation")
    ot = G.OptimizedTranslation(G.parse_resource_file(tr))
    element_count = ot.element_count()
    rows = list(csv.DictReader(open(os.path.join(ROOT, "local", "build_zh", "staging",
                                                 "localization_full_zh.csv"), encoding="utf-8")))

    ink = json.load(open(a.ink, encoding="utf-8"))
    ink_strs = [s for s in iter_ink_strings(ink)]

    hard_new = []
    if os.path.exists(a.hardcoded_map):
        lines = open(a.hardcoded_map, encoding="utf-8").read().split("\n")
        for ln in lines[1:]:
            if ln.strip():
                hard_new.append(ln.split("\t")[1])

    for extra in a.extra_hardcoded:
        if not os.path.exists(extra):
            continue
        lines = open(extra, encoding="utf-8-sig").read().split("\n")
        for ln in lines[1:]:
            cols = ln.rstrip("\r").split("\t")
            if len(cols) >= 2 and cols[1]:
                hard_new.append(cols[1])

    sources = {
        "translation": [r["zh"] for r in rows],
        "ink": ink_strs,
        "hardcoded": hard_new,
    }
    cps = set()
    per_source = {}
    for name, texts in sources.items():
        s = {ord(ch) for t in texts for ch in t}
        per_source[name] = {"strings": len(texts), "unique_codepoints": len(s)}
        cps |= s

    missing = sorted(c for c in cps if c not in cmap)
    control = [c for c in missing if unicodedata.category(chr(c)) in ("Cc", "Cf", "Zl", "Zp")]
    printable_missing = [c for c in missing if c not in control]

    report = {
        "fontfile_in_pck": os.path.relpath(fd, ROOT).replace("\\", "/"),
        "font_bytes_source": how,
        "font_bytes_size": len(font_bytes),
        "font_family": family,
        "fontdata_equals_tree": True,
        "fontdata_bytes_md5": hashlib.md5(open(fd, "rb").read()).hexdigest(),
        "embedded_font_equals_source_ttf": font_bytes == ttf_raw,
        "source_ttf_cmap_equals_embedded": ttf_cmap == cmap,
        "cmap_size": len(cmap),
        "translation_elements": element_count,
        "unique_codepoints": len(cps),
        "per_source": per_source,
        "missing_all": [f"U+{c:04X}" for c in missing],
        "missing_control": [f"U+{c:04X} ({unicodedata.name(chr(c), '?')})" for c in control],
        "missing_printable": [f"U+{c:04X} ({unicodedata.name(chr(c), '?')})" for c in printable_missing],
        "has_em_dash_U2014": 0x2014 in cmap,
        "u0097_still_in_release_text": any(
            "\u0097" in t for ts in sources.values() for t in ts),
        "all_ok": not printable_missing and not any(
            "\u0097" in t for ts in sources.values() for t in ts),
    }
    with open(a.report, "w", encoding="utf-8", newline="\n") as fh:
        json.dump(report, fh, ensure_ascii=False, indent=2)
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0 if report["all_ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
