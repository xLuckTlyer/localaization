#!/usr/bin/env python3
# -*- coding: utf-8 -*-
r"""把 .gdc 字符串按用途分类，输出含来源、置信度和频次的 TSV。

先对照 CSV 键，再区分逻辑风险、日志和界面候选。规则只用于筛选，不能代替人工审阅。"""

from __future__ import annotations

import argparse
import csv
import glob
import json
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import godot_res as G  # noqa: E402

# ---------------------------------------------------------------- 规则定义

# BBCode / 类 BBCode 标签（[color] [b] [i] [center] [font_size] [pulse] [img] ...）
BB = re.compile(
    r"\[/?(?:color|bg|fg|b|i|u|s|center|left|right|fill|font|font_size|pulse|wave|shake|"
    r"tornado|rainbow|fade|img|url|code|kbd|table|cell|bgcolor|fgcolor|outline_size|"
    r"outline|dropcap|opentype|hint)\b",
    re.I,
)
# 终端装饰：制表符横线、====、----、<< >>、[ ON ] / [ OFF ]
DECO = re.compile(r"[─]{1,}|={4,}|-{4,}|<<|>>|\[\s?(?:ON|OFF)\s?\]")

# KEY 形式（翻译键 / 逻辑枚举值）——允许内嵌 %s/%d 的键模板
KEY_RE = re.compile(r"^[A-Z][A-Z0-9_]*(?:%[sd][A-Z0-9_]*)*$")

# 格式说明符
FMT = re.compile(r"%[-+ #0-9.]*[sdfxX]|%%")
# 服务前缀日志："ExampleService: ..." / "Settings: ..."（前缀不含空格）
LOG_PREFIX = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*(?:\.[A-Za-z0-9_]+)*:\s")
# 小写短语前缀日志："following you: %s" / "no such option: %s"
LOWER_PREFIX = re.compile(r"^[a-z][a-z0-9_ ]{2,40}:\s")
# 方括号标签前缀："[AudioManager] ..." / "[cli] ..."（BBCode 标签排除在外）
BRACKET_PREFIX = re.compile(
    r"^\[(?!(?:color|bg|fg|b|i|u|s|center|font|pulse|img|url|code|kbd)\b)[A-Za-z][A-Za-z_]{2,}\]"
)
# 面向玩家/叙事文本的标记（第二人称、感叹句）
NARRATIVE = re.compile(r"\b(?:you|your|yours|yourself|my|me|I'm|I've|I'll|I'd)\b", re.I)

# 命名空间/点分标识符、CLI 参数
DOTTED_IDENT = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*(?:\.[A-Za-z_][A-Za-z0-9_]*)+$")
NAMESPACED = re.compile(r"^[a-z][a-z0-9_]*:[A-Za-z0-9_]+$")
# debug/test/print 语境
DEBUG_HINT = re.compile(
    r"debug|print|\btests?\b|\btesting\b|ERROR|WARNING|INSTRUCTION|FAILED|\bAssert|deprecated|"
    r"===|\[SYSTEM|\[DEBUG|\[TEST|PROBE|DIAGNOSTIC|VALIDATION:",
    re.I,
)
# dev 句子关键词（无 BBCode 的长句里命中即视为开发日志）
DEV_SENTENCE = re.compile(
    r"\b(?:runtime|json|compil|initialis|initializ|sync|overrid|inventory|"
    r"state reset|deprecated|assert|profil|logging|not found|attempting)",
    re.I,
)
# 日志/开发语境词汇（用于无前缀的格式串）
DEV_WORD = re.compile(
    r"\b(stage|phase|cmd|command|seed|invariant|watchdog|reserved|quota|probe|"
    r"profile|runtime|save|load|initialis|initializ|registered|register|syncing|loading|loaded|found)\b",
    re.I,
)
# 按实际目录重定调试文件规则，插件也可能含界面文字。
DEV_ONLY_FILE = re.compile(r"^(?:addons/|scripts/debug/|scripts/tests/)")

PATHISH = re.compile(
    r"://|^/|\.(?:gd|tscn|tres|res|ink|json|png|jpg|wav|ogg|mp3|ttf|otf|cfg|log|txt|shader|"
    r"gdshader|dll|csproj|xml|bat|exe|godot|bin)$",
    re.I,
)
HEXCOLOR = re.compile(r"#[0-9A-Fa-f]{3,8}$")
TITLECASE = re.compile(r"^(?:[A-Z][a-z'’\-\.]*[.,!?]?)(?:\s+[A-Z][a-z'’\-\.]*[.,!?]?)+$")
ALLCAPS_PHRASE = re.compile(r"^(?:[A-Z][A-Z0-9'’\-\.]*)(?:\s+[A-Z][A-Z0-9'’\-\.]*)+$")
LOWER_IDENT = re.compile(r"^_?[a-z][a-z0-9_]*$")
WORD = re.compile(r"[A-Za-z]")
# 角色名 / 显示名（Title Case，被口径归 ui_visible），此处不再细分
# 技能名 / 物品名短串（口径归 logic_risk，即使 Title Case）
SKILL_ITEM = {"Example Skill", "Example Item"}
LOCALE_CODE = {"en", "de", "es", "fr", "it", "jp", "ru", "zh", "pt", "pl"}

CONF = {
    "via_translation_table": "1.00",
    "logic_risk": "0.95",
    "ui_visible": "0.90",
    "debug": "0.85",
    "other": "0.70",
}


def _words(s: str):
    return [w for w in re.split(r"\s+", s.strip()) if w]


def classify(s: str, files, csv_keys):
    """返回 (category, confidence, note)。files 为该串出现过的文件（去重）。"""
    cat, conf, note = _classify(s, files, csv_keys)
    # 示例默认把仅出现在插件目录中的文本标为调试信息。
    if cat == "ui_visible" and all(f.startswith("addons/") for f in files):
        return "debug", "0.70", "addon library message"
    return cat, conf, note


def _classify(s: str, files, csv_keys):
    # 0) 走翻译表（仅对账）
    if s in csv_keys:
        return "via_translation_table", "1.00", "exact csv key"

    t = s.strip()

    # 1) KEY 形式值 / 键模板（翻译键家族、枚举值）——逻辑风险
    if len(s) >= 3 and KEY_RE.match(s):
        return "logic_risk", "0.95", "KEY-form token (not in csv)"

    # 2) 文件路径 / URI：日志文件算 debug，其余算逻辑风险
    if PATHISH.search(s):
        if s.lower().endswith((".log", ".txt")):
            return "debug", "0.85", "log file path"
        return "logic_risk", "0.90", "path/uri"

    # 3) debug：语境 / 日志格式 / 服务前缀
    if DEBUG_HINT.search(s):
        return "debug", "0.90", "debug/log context"
    if BRACKET_PREFIX.match(t):
        return "debug", "0.85", "log tag prefix"
    if LOG_PREFIX.match(t) or LOWER_PREFIX.match(t):
        return "debug", "0.85", "service log prefix"
    if FMT.search(s) and not BB.search(s):
        if NARRATIVE.search(s) or t.endswith("!"):
            return "ui_visible", "0.75", "player text template"
        if DEV_WORD.search(s) or re.search(r"\s{2,}|^\[|^===|%-\d", s):
            return "debug", "0.85", "log format"
        if all(DEV_ONLY_FILE.search(f) for f in files):
            return "debug", "0.80", "log format (dev file)"
        return "debug", "0.70", "format template"

    # 4) ui_visible：BBCode / 装饰 / 句式
    if BB.search(s) or DECO.search(s):
        if not re.search(r"[A-Za-z]", re.sub(BB, "", s)):
            return "ui_visible", "0.95", "bbcode markup fragment"
        return "ui_visible", "0.95", "bbcode/decoration"
    if t in SKILL_ITEM:
        return "logic_risk", "0.75", "skill/item token"
    if TITLECASE.match(t) and len(t) >= 6:
        return "ui_visible", "0.90", "display name"
    if ALLCAPS_PHRASE.match(t) and len(t) >= 6:
        if DEV_SENTENCE.search(s):
            return "debug", "0.75", "dev log phrase"
        return "ui_visible", "0.85", "label phrase"
    ws = _words(s)
    is_sentence = " " in t and len(t) >= 18 and len(ws) >= 3 and WORD.search(t)
    if is_sentence or (len(t) >= 8 and t[-1] in ".!?…" and WORD.search(t) and " " in t):
        if DEV_SENTENCE.search(s) or all(DEV_ONLY_FILE.search(f) for f in files):
            return "debug", "0.75", "dev log sentence"
        if NARRATIVE.search(s):
            return "ui_visible", "0.80", "narrative sentence"
        return "ui_visible", "0.85", "sentence"

    # 5) logic_risk：标识符 / 枚举值 / 命令
    if ("/" in s and " " not in t) or t.startswith("--"):
        return "logic_risk", "0.90", "path/uri"
    if DOTTED_IDENT.match(s) or NAMESPACED.match(s) or re.fullmatch(r"\{[^}]*\}", s):
        return "logic_risk", "0.85", "namespaced/placeholder token"
    if LOWER_IDENT.match(s) and not FMT.search(s):
        note = "locale code" if s in LOCALE_CODE else "identifier"
        return "logic_risk", "0.90", note
    if re.fullmatch(r"[A-Za-z][A-Za-z0-9_]*", s):
        return "logic_risk", "0.85", "identifier"
    if re.fullmatch(r"[A-Za-z]", s):
        return "logic_risk", "0.80", "single-letter token"
    if len(s) <= 3 and WORD.search(s) and not FMT.search(s):
        return "logic_risk", "0.70", "short token"

    # 5) other
    if HEXCOLOR.match(s):
        return "other", "0.80", "colour value"
    if not WORD.search(s):
        return "other", "0.85", "symbol/format/whitespace"
    return "other", "0.60", "unclassified"


def esc(s: str) -> str:
    return s.replace("\r", "\\r").replace("\n", "\\n").replace("\t", "\\t")


def load_strings(unpacked: str):
    """直接解码 work/unpacked 下所有 .gdc，返回 [(file, string), ...]（与 gdc.txt 一致）。"""
    out = []
    for path in sorted(glob.glob(os.path.join(unpacked, "**", "*.gdc"), recursive=True)):
        rel = os.path.relpath(path, unpacked).replace("\\", "/")
        d = G.decode_gdc(open(path, "rb").read())
        for k, v in d["constants"]:
            if k == "STRING":
                out.append((rel, v))
    return out


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--unpacked", default=os.path.join("work", "unpacked"))
    ap.add_argument("--csv", default=os.path.join("work", "extracted", "localization.csv"))
    ap.add_argument("--out", default=os.path.join("work", "corpus", "hardcoded_strings.tsv"))
    a = ap.parse_args(argv)

    recs = load_strings(a.unpacked)
    csv_keys = set()
    with open(a.csv, encoding="utf-8", newline="") as fh:
        for row in csv.reader(fh):
            if row and row[0] and row[0] != "key":
                csv_keys.add(row[0])

    # 合并同一字符串
    agg: dict[str, dict] = {}
    for f, s in recs:
        e = agg.setdefault(s, {"files": [], "count": 0})
        e["count"] += 1
        if f not in e["files"]:
            e["files"].append(f)

    os.makedirs(os.path.dirname(a.out), exist_ok=True)
    stats = {}
    with open(a.out, "w", encoding="utf-8", newline="") as fh:
        w = csv.writer(fh, delimiter="\t", quoting=csv.QUOTE_MINIMAL, lineterminator="\n")
        w.writerow(["file", "string", "category", "confidence", "note", "count"])
        for s in sorted(agg, key=lambda x: (-agg[x]["count"], x)):
            e = agg[s]
            cat, conf, note = classify(s, e["files"], csv_keys)
            stats[cat] = stats.get(cat, 0) + 1
            files = e["files"]
            flist = ";".join(files[:4]) + (";+%d more" % (len(files) - 4) if len(files) > 4 else "")
            if any(f.startswith("addons/") for f in files):
                note += " | addon"
            w.writerow([flist, esc(s), cat, conf, note, str(e["count"])])

    with open(a.out, encoding="utf-8", newline="") as fh:
        rows = sum(1 for _ in csv.reader(fh, delimiter="\t")) - 1
    total = sum(e["count"] for e in agg.values())
    print(f"rows(unique strings)={rows} total_occurrences={total} distinct={len(agg)}")
    print("categories:", json.dumps(stats, ensure_ascii=False))
    assert total == len(recs), (total, len(recs))
    return 0


if __name__ == "__main__":
    sys.exit(main())
