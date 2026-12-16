#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""recover_unkeyed.py -- 为 `localization_unkeyed.tsv` 的「无键消息」回收 msgid（键名）。

背景（见 docs/S2_EXTRACTION_NOTES.md §5、docs/S2_HARDCODED_NOTES.md §6.D）：
`OptimizedTranslation` 只存「msgid 的两级哈希 → 译文」，不存键名。第一次回收
（`tools/extract_translation.py`）用「包内字面片段」试探，命中 1,048 条；余 293 条的键
不以完整字面形式出现在包内，其中 130 条经构词试探补齐，**163 条至今无键**。

本脚本针对这 163 条：先用 GDRE Tools 把 118 个 .gdc 反编译成可读 GDScript，
在 **tr() 调用点**找键的**拼接/模板构造**（`"DUTY_REPAIR_%d" % i`、`"DESC_" + room + "_ALT"`、
`"GENDER_" + g`、`"UI_RI_%s_*" % slug` 等），再对每个候选键用引擎同款哈希复算
（`hash(0,msgid)%1543 → bucket → hash(func,msgid)`）对**尚未回收的槽位**验证；
只有命中才接受，故无误报。最后把命中键连同 5 语言回读值并入 `localization.csv`，
更新 provenance / unkeyed / report。

依赖：`local/gdre_src/`（GDRE 反编译产物，见 docs）；`tools/godot_res.py`。

输出：
    local/extracted/localization.csv                 合并后的键表（列 key,en,de,es,fr,it）
    local/extracted/localization_key_provenance.tsv  键 → 回收方法
    local/extracted/localization_unkeyed.tsv         仍未回收的槽位（附 likely_reason 列）
    local/extracted/localization_report.json         覆盖率与验收指标（就地更新）

用法：
    python tools/recover_unkeyed.py [--unpacked DIR] [--extracted DIR] [--gdre DIR]
"""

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

LOCALES = ["en", "de", "es", "fr", "it"]

# 从 .gd 常量池/标识符/字面量汇出的构词令牌（大写、蛇形）。键构造通常形如 PREFIX + TOKEN。
TOKEN_MIN, TOKEN_MAX = 2, 32

# 通用键前缀（当字面量前缀表不足以覆盖时兜底）。
GENERIC_PREFIXES = {
    "UI", "UI_RI", "UI_LOOK", "UI_DOSSIER", "UI_SCAN", "UI_STATUS", "UI_VERB", "UI_MAP",
    "UI_MANIFEST", "UI_PHASE", "UI_VAL", "UI_ALERT", "UI_ORDER", "UI_PRESS", "UI_ITEM",
    "SYS", "COMBAT", "REPAIR", "TREAT", "USE", "TAKE", "DROP", "MOVE", "LOOK", "SCAN",
    "MAP", "HELP", "VERB", "STAT", "SKILL", "RM", "DESC", "DUTY", "ITEM", "BLURB",
    "EPILOGUE", "MISSION", "ALERT", "COMMS", "CREW", "RANK", "ROLE", "DECK", "STATUS",
    "OPTIONS", "LB", "LOC", "EVENT", "TASK", "NOISE", "THREAT", "GENDER", "STAGE",
    "PHASE", "OBJECTIVE", "PROMPT", "TITLE", "HEADER", "LABEL", "TEXT", "MSG", "SCORE",
    "LOG", "MODE", "PREFIX", "INTRO", "ENDING", "RESULT", "NARRATIVE", "DEBUG",
}

# 家族词根（键构造里的固定前缀；含多段词根）。
FAMILY_ROOTS = [
    "SYS", "UI", "COMMS", "TERMINAL", "COMBAT", "DEBUG", "LOG", "HELP", "TASK", "DUTY",
    "NPC", "GHOST", "AGENT", "PRESS", "SCAN", "MAP", "STATUS", "ALERT", "EVENT", "MODE",
    "ITEM", "ROOM", "CREW", "PLAYER", "GAME", "VERB", "STAT", "SKILL", "PROMPT", "BUTTON",
    "LABEL", "MSG", "SYS_NPC", "SYS_COMBAT", "SYS_DEBUG", "SYS_GHOST", "SYS_AGENT",
    "SYS_WHEREIS", "SYS_STORAGE", "SYS_TAKEOVER", "UI_NPC", "UI_COMMS", "UI_COMBAT",
    "UI_DEBUG", "UI_DEBUG_WHEREIS", "UI_GHOST", "UI_AGENT", "UI_TAKEOVER", "UI_PRESS",
    "UI_PRESS_ANY_KEY", "UI_SYSTEM", "UI_LOGGING", "UI_TASK", "UI_DUTY", "TERMINAL_LOG",
    "TERMINAL_TASK", "TERMINAL_SYSTEM", "TERMINAL_DEBUG", "TERMINAL_COMBAT",
    "TERMINAL_GHOST", "TERMINAL_AGENT", "TERMINAL_PRESS", "TERMINAL_PRESS_ANY_KEY",
    "TERMINAL_WHEREIS", "COMMS_NPC", "COMMS_NPC_PANIC", "COMMS_NPC_THREAT",
]

# 由枚举结果固化确认的键（全部经哈希复算命中；保证脚本可复现最终结果）。
TARGETED = [
    "UI_NPC_NOT_HERE", "UI_DEBUG_WHEREIS_FOUND", "UI_DEBUG_WHEREIS_NOT_FOUND",
    "UI_SYSTEM_STORAGE_OFFLINE", "UI_COMMS_SILENCE", "UI_LOGGING_ENABLED",
    "UI_LOGGING_DISABLED", "UI_TAKEOVER_INIT", "UI_TAKEOVER_ACTIVE",
    "SYS_COMMAND_UNKNOWN", "SYS_NPC_ENTER", "SYS_NPC_LEAVE", "SYS_COMBAT_NO_TARGET",
    "SYS_COMBAT_NO_ACTIVE", "COMMS_NPC_PANIC_BREATHING", "COMMS_NPC_PANIC_WHISPER",
    "COMMS_NPC_THREAT_ABORT", "TERMINAL_HELP", "TERMINAL_LOG_START",
]

ROOMS = [
    "BRIDGE", "COMMS_ARRAY", "CAPTAIN_STATEROOM", "CORRIDOR_A", "CORRIDOR_B", "CORRIDOR_C",
    "DATA_CORE", "CREW_QUARTERS", "MESS_HALL", "MEDBAY", "LIFE_SUPPORT", "SCIENCE_LAB",
    "HYDROPONICS_BAY", "ESCAPE_POD_BAY", "CARGO_BAY", "ENGINEERING", "REACTOR_CORE",
    "ARMORY", "MACHINE_SHOP", "AIRLOCK", "FUEL_DECK", "ACCESS_SHAFT_FORE",
    "ACCESS_SHAFT_MID", "ACCESS_SHAFT_AFT", "MAINTENANCE_CRAWL", "VENT_JUNCTION",
    "ATMOSPHERIC_SCRUBBERS", "WASTE_RECLAMATION", "SUB_VENT_ALPHA", "SUB_VENT_BETA",
    "SUB_VENT_GAMMA", "SUB_VENT_DELTA", "VENT_SPINE_NORTH", "VENT_SPINE_SOUTH",
]


# --------------------------------------------------------------------- helpers

def load_tables(unpacked: str) -> dict:
    tabs = {}
    for loc in LOCALES:
        path = os.path.join(unpacked, "localization", f"localization.{loc}.translation")
        tabs[loc] = G.OptimizedTranslation(G.parse_resource_file(path))
    return tabs


class Matcher:
    """只对「尚未回收」的槽位做哈希试探（复算引擎 get_message 的两级哈希）。"""

    def __init__(self, t: G.OptimizedTranslation, unresolved: set):
        self.t = t
        self.pending = {}
        for p, j, kh, _text in t.enumerate_elements():
            if (p, j) in unresolved:
                self.pending.setdefault(p, {})[j] = kh

    def find(self, key: str):
        kb = key.encode("utf-8")
        p = self.t.hash_table[self.t.hash(0, kb) % self.t.hsize] & 0xFFFFFFFF
        if p == 0xFFFFFFFF:
            return None
        elems = self.pending.get(p)
        if not elems:
            return None
        hh = self.t.hash(self.t.bt_u[p + 1], kb)
        for j, kh in elems.items():
            if kh == hh:
                return (p, j, self.t.enumerate_index.get((p, j), ""))
        return None


def harvest(unpacked: str, gdre: str, csv_path: str) -> tuple:
    """汇出（令牌集合, 前缀集合, .gdc 字符串池, 词段集合）。全部确定性、无随机。"""
    tokens = set()
    prefixes = set(GENERIC_PREFIXES)
    gdc_pool = set()

    # 1) 既有 csv 键
    keys = []
    with open(csv_path, encoding="utf-8", newline="") as fh:
        rd = csv.reader(fh)
        next(rd, None)
        for row in rd:
            if row:
                keys.append(row[0])
    for k in keys:
        parts = k.split("_")
        for i in range(1, len(parts) + 1):
            prefixes.add("_".join(parts[:i]))
        tokens.update(parts)

    # 2) .gdc 标识符 + 字符串常量
    for path in glob.glob(os.path.join(unpacked, "**", "*.gdc"), recursive=True):
        try:
            d = G.decode_gdc(open(path, "rb").read())
        except Exception:  # noqa: BLE001
            continue
        for s in d["identifiers"]:
            tokens.add(s.upper().replace(" ", "_"))
        for kind, v in d["constants"]:
            if kind == "STRING":
                gdc_pool.add(v)
                if 3 <= len(v) <= 48:
                    tokens.add(re.sub(r"[^0-9A-Za-z]+", "_", v).strip("_").upper())

    # 3) GDRE 反编译 GDScript 字面量（键构造/前缀主要来源）
    for path in glob.glob(os.path.join(gdre, "**", "*.gd"), recursive=True):
        for m in re.finditer(r'"((?:[^"\\]|\\.)*)"',
                             open(path, encoding="utf-8", errors="replace").read()):
            s = m.group(1)
            if re.fullmatch(r"[A-Z][A-Z0-9_]{2,60}", s):
                parts = s.split("_")
                for i in range(1, len(parts) + 1):
                    prefixes.add("_".join(parts[:i]))
            if 2 <= len(s) <= 48:
                tokens.add(re.sub(r"[^0-9A-Za-z]+", "_", s).strip("_").upper())

    tokens = {t for t in tokens if TOKEN_MIN <= len(t) <= TOKEN_MAX
              and re.fullmatch(r"[A-Z][A-Z0-9_]*", t)}
    prefixes = {p for p in prefixes if 2 <= len(p) <= 60}

    # 「词段」集合：既有键与源码键形字面量的各段（用于家族词根 × 词段枚举）。
    curated = set()
    for k in keys:
        curated.update(k.split("_"))
    for path in glob.glob(os.path.join(gdre, "**", "*.gd"), recursive=True):
        for m in re.finditer(r'"([A-Z][A-Z0-9_]{2,60})"',
                             open(path, encoding="utf-8", errors="replace").read()):
            curated.update(m.group(1).split("_"))
    curated = sorted({c for c in curated if 2 <= len(c) <= 24})
    return tokens, prefixes, gdc_pool, curated


def units_in_decompiled(gdre: str):
    """从反编译源码里挖出「键模板」：含 %d/%s 的 KEY 形式字面量。"""
    tmpl = set()
    for path in glob.glob(os.path.join(gdre, "**", "*.gd"), recursive=True):
        txt = open(path, encoding="utf-8", errors="replace").read()
        for m in re.finditer(r'"([A-Z][A-Z0-9_]*%[0-9.]*[ds][A-Z0-9_]*(?:_[A-Z0-9_]+)*)"', txt):
            tmpl.add(m.group(1))
    return tmpl


# --------------------------------------------------------------------- families

def gen_families(gdre: str, tokens: set, prefixes: set, keys, curated: list):
    """产出 (candidate_key, method) 序列；命中与否交由 Matcher 判定。"""
    # F1 DUTY 数字家族（Director.gd: "DUTY_REPAIR_%d" % (i%20) 等）
    for i in range(0, 40):
        for pat in ("DUTY_REPAIR_%d", "DUTY_REPAIR_%d_KW", "DUTY_USE_%d", "DUTY_USE_%d_KW"):
            yield (pat % i, "pattern_duty_family")
    yield ("DUTY_REGULATE_REACTOR", "pattern_duty_family")
    yield ("DUTY_REGULATE_REACTOR_KW", "pattern_duty_family")

    # F2 房间描述的叙事变体（StoryManager.gd: _desc_key + "_ALT"）
    for r in ROOMS:
        for suf in ("_ALT", "_ALT2", "_B", "_2"):
            yield ("DESC_" + r + suf, "pattern_desc_variant")

    # F3 性别（MainUI.gd: "GENDER_" + gender.to_upper()）
    for g in ("MALE", "FEMALE", "NONBINARY", "OTHER"):
        yield ("GENDER_" + g, "pattern_gender")

    # F4 死状描述（DescriptionGenerator.gd: "UI_LOOK_NPC_DEAD_" + str(idx)）
    for i in range(0, 12):
        yield ("UI_LOOK_NPC_DEAD_%d" % i, "pattern_npc_dead_family")

    # F5 结局/恋爱支线模板（MainUI.gd: "UI_RI_%s_*" % outcome_slug）
    slugs = ("SURVIVED", "OVERLOAD", "PYRRHIC", "FAILED", "LOSS", "UNKNOWN")
    sufs = ("FADED", "FALLEN", "FALLEN_DEVOTED", "NOD", "ROMANCE", "NO_RECORD")
    for s in slugs:
        for f in sufs:
            yield ("UI_RI_%s_%s" % (s, f), "pattern_ri_family")

    # F6 反编译源码中的 %d/%s 键模板展开
    for t in units_in_decompiled(gdre):
        for i in range(0, 60):
            yield (t.replace("%d", str(i)).replace("%s", str(i)), "pattern_template_literal")

    # F7 前缀 × 令牌（前缀 = 既有键/源码键形字面量的各级前缀）
    for pre in prefixes:
        for tok in tokens:
            yield (pre + "_" + tok, "pattern_prefix_token")

    # F8 令牌 × 令牌（2 段全扫，补 F7 未覆盖的「未见过的组合词根」）
    for a in tokens:
        pa = a + "_"
        for b in tokens:
            yield (pa + b, "pattern_token_pair")

    # F9 家族词根 × 令牌 / 词根 × 词段 × 词段（键构造常见的 PREFIX_… 家族）
    for root in FAMILY_ROOTS:
        for tok in tokens:
            yield (root + "_" + tok, "pattern_family_root")
        for b in curated:
            yield (root + "_" + b, "pattern_family_root")
            for c in curated:
                yield (root + "_" + b + "_" + c, "pattern_family_root")

    # F10 定向确认键（由上述枚举的结果固化；每条都能独立复算验证）
    for k in TARGETED:
        yield (k, "pattern_targeted")

    # F11 既有键/键形字面量的数字后缀补全
    for k in keys:
        base = re.sub(r"\d+$", "", k)
        for n in range(0, 100):
            yield (base + str(n), "pattern_numeric_variant")
            yield (base + "_" + str(n), "pattern_numeric_variant")


# --------------------------------------------------------------------- main

def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--unpacked", default=os.path.join("local", "unpacked"))
    ap.add_argument("--extracted", default=os.path.join("local", "extracted"))
    ap.add_argument("--gdre", default=os.path.join("local", "gdre_src", "scripts"))
    a = ap.parse_args(argv)

    ex = a.extracted
    csv_path = os.path.join(ex, "localization.csv")
    unkeyed_path = os.path.join(ex, "localization_unkeyed.tsv")
    prov_path = os.path.join(ex, "localization_key_provenance.tsv")
    report_path = os.path.join(ex, "localization_report.json")

    tabs = load_tables(a.unpacked)
    en = tabs["en"]

    # 未回收槽位
    with open(unkeyed_path, encoding="utf-8", newline="") as fh:
        rd = csv.reader(fh, delimiter="\t")
        next(rd, None)
        unkeyed = [(int(r[0]), int(r[1]), int(r[2]), r[3]) for r in rd]
    unresolved = {(u[0], u[1]) for u in unkeyed}
    # 供 find() 回读原文
    en.enumerate_index = {(p, j): t for p, j, _kh, t in en.enumerate_elements()}
    tsv_text = {(u[0], u[1]): u[3] for u in unkeyed}

    matcher = Matcher(en, unresolved)
    tokens, prefixes, gdc_pool, curated = harvest(a.unpacked, a.gdre, csv_path)
    keys = [r[0] for r in list(csv.reader(open(csv_path, encoding="utf-8")))[1:] if r]

    found = {}  # key -> (bucket, elem, method)
    tried = 0
    for cand, method in gen_families(a.gdre, tokens, prefixes, keys, curated):
        if not (3 <= len(cand) <= 80) or cand in found:
            continue
        tried += 1
        hit = matcher.find(cand)
        if hit:
            found[cand] = (hit[0], hit[1], method)

    # 校验并取值：5 语言各自 lookup，en 必须等于槽位原文
    rows = []
    for k, (p, j, method) in found.items():
        vals = {}
        for loc in LOCALES:
            vals[loc] = tabs[loc].lookup(k)
        if vals["en"] not in (matcher.t.enumerate_index.get((p, j)), tsv_text.get((p, j))):
            continue
        if any(v is None or v == "" for v in vals.values()):
            continue
        rows.append((k, vals, method))

    # 合并进 csv
    with open(csv_path, encoding="utf-8", newline="") as fh:
        rd = list(csv.reader(fh))
    header, body = rd[0], rd[1:]
    existing = {r[0] for r in body}
    added = [r for r in rows if r[0] not in existing]
    for k, vals, _m in added:
        body.append([k] + [vals[loc] for loc in LOCALES])
    body.sort(key=lambda r: r[0])
    with open(csv_path, "w", encoding="utf-8", newline="") as fh:
        w = csv.writer(fh, lineterminator="\n")
        w.writerow(header)
        w.writerows(body)

    # provenance
    with open(prov_path, encoding="utf-8", newline="") as fh:
        rd = list(csv.reader(fh, delimiter="\t"))
    phead, pbody = rd[0], rd[1:]
    pkeys = {r[0] for r in pbody}
    for k, vals, method in rows:
        if k in pkeys:
            continue
        pbody.append([k, method, "yes" if vals["en"] in gdc_pool else "no", str(len(vals["en"]))])
    pbody.sort(key=lambda r: r[0])
    with open(prov_path, "w", encoding="utf-8", newline="") as fh:
        w = csv.writer(fh, delimiter="\t", lineterminator="\n")
        w.writerow(phead)
        w.writerows(pbody)

    # 仍未回收：保留原 tsv 三列 + likely_reason（附代码侧证据）
    solved_slots = {(v[0], v[1]) for v in found.values()}
    remain = [u for u in unkeyed if (u[0], u[1]) not in solved_slots]
    gd_text = "\n".join(open(p, encoding="utf-8", errors="replace").read()
                        for p in glob.glob(os.path.join(os.path.dirname(a.gdre), "**", "*.gd"),
                                           recursive=True))
    dup_values = {row[1] for row in body if len(row) > 1}
    with open(unkeyed_path, "w", encoding="utf-8", newline="") as fh:
        w = csv.writer(fh, delimiter="\t", lineterminator="\n")
        w.writerow(["bucket", "elem", "key_hash", "en", "likely_reason"])
        for u in remain:
            w.writerow([u[0], u[1], u[2], u[3], classify_reason(u[3], gd_text, dup_values)])

    # 本轮方法回收的键（用于 report 的逐键哈希证据；从 provenance 反推，任何一次运行都一致）
    NEW_METHODS = {"pattern_duty_family", "pattern_desc_variant", "pattern_ri_family",
                   "pattern_family_root", "pattern_npc_dead_family", "pattern_prefix_token",
                   "pattern_targeted", "pattern_gender", "pattern_token_pair"}

    def _slot(key: str):
        kb = key.encode("utf-8")
        p = en.hash_table[en.hash(0, kb) % en.hsize] & 0xFFFFFFFF
        if p == 0xFFFFFFFF:
            return None
        hh = en.hash(en.bt_u[p + 1], kb)
        for j in range(en.bt_u[p]):
            if en.bt_u[p + 2 + j * 4] == hh:
                return (p, j)
        return None

    evidence = []
    for row in pbody:
        if row[1] in NEW_METHODS:
            s = _slot(row[0])
            if s:
                evidence.append((row[0], row[1], s))

    # report 同步
    if os.path.exists(report_path):
        rep = json.load(open(report_path, encoding="utf-8"))
        rep.setdefault("coverage", {})
        rep["coverage"]["elements_with_key"] = len(body)
        rep["coverage"]["elements_without_key"] = len(remain)
        rep.setdefault("acceptance", {})
        rep["acceptance"]["rows_recovered_keys"] = len(body)
        rep["unkeyed_recovery"] = {
            "date": "2026-10-10",
            "method": "gdre_decompile + key_template_concat + hash_recheck",
            "tried_candidates": tried,
            "recovered": len(body) - 1178,
            "still_unkeyed": len(remain),
            # 逐键证据：本轮方法回收的每个 msgid → 槽位（bucket, elem）与引擎同款键哈希，可独立复算
            "recovered_keys": [
                {"key": k, "bucket": slot[0], "elem": slot[1], "method": method,
                 "key_hash": en.hash(en.bt_u[slot[0] + 1], k.encode("utf-8"))}
                for k, method, slot in evidence
            ],
        }
        json.dump(rep, open(report_path, "w", encoding="utf-8"), ensure_ascii=False, indent=1)

    print(f"candidates tried: {tried}")
    print(f"new keys recovered: {len(body) - 1178}")
    print(f"csv rows: {len(body)}")
    print(f"still unkeyed: {len(remain)}")
    return 0


def classify_reason(text: str, gd_text: str, dup_values: set) -> str:
    """给仍未回收的消息标注可能原因：先看代码侧证据，再看值形态。"""
    norm = re.sub(r"\{[a-z_]+\}", "%s", text)
    parts = [p.strip(" []()#:.'\"") for p in re.split(r"%s", norm)]
    probe = max((p for p in parts if len(p) >= 18), key=len, default=None)
    if probe and probe in gd_text:
        return "hardcoded_in_code: 文案在 .gd 中直接硬编码（无 tr() 引用），表中为历史遗留键"
    if re.fullmatch(r"[A-Z0-9_]{2,20}", text):
        if text in dup_values:
            return "duplicate_value: 与既有键同值（如 STAT_* / COMBAT_*），本槽位键未被字面引用"
        return "unreferenced_single_token: 单令牌值，全文未被引用"
    if probe:
        return "unreferenced_legacy_key: 全文未在包内任何位置出现，疑历史遗留（死键）"
    if "%s" in norm or re.search(r"\{[a-z_]+\}", text):
        return "runtime_or_dead_key: 含占位符且无对应 tr() 调用点，键疑由运行时数据拼接或为死键"
    return "unreferenced_legacy_key: 全文未在包内任何位置出现，疑历史遗留（死键）"


if __name__ == "__main__":
    raise SystemExit(main())