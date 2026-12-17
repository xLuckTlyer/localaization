#!/usr/bin/env python3
# -*- coding: utf-8 -*-
r"""据 GDScript 和常量池构造候选键，回读各语种后更新提取目录的 CSV、TSV 和报告。
只处理未识别的槽位。下方词表和编号模板均为示例，需与目标工程一致。"""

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

LOCALES = ["en"]

# 从 .gd 常量池/标识符/字面量汇出的构词令牌（大写、蛇形）。键构造通常形如 PREFIX + TOKEN。
TOKEN_MIN, TOKEN_MAX = 2, 32

# 示例词表：请按本地脚本里实际构造翻译键的方式改写。
GENERIC_PREFIXES = {"UI", "MENU", "ITEM", "LABEL", "TASK", "DESC", "EVENT"}
FAMILY_ROOTS = ["SYS", "UI", "UI_MENU", "MAP", "ITEM", "TASK", "BUTTON"]
TARGETED = ["UI_MENU_OPEN", "UI_MENU_CLOSE", "SYS_SAVE_COMPLETE"]
ROOMS = ["GARDEN", "LIBRARY", "SQUARE"]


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
    # F1 带数字的任务键和固定任务键
    for i in range(40):
        for pat in ("TASK_%d", "TASK_%d_NAME", "TASK_%d_DESC", "TASK_%d_HINT"):
            yield (pat % i, "pattern_task_family")
    yield ("TASK_START", "pattern_task_family")
    yield ("TASK_END", "pattern_task_family")

    # F2 场景描述变体
    for r in ROOMS:
        for suf in ("_ALT", "_ALT2", "_B", "_2"):
            yield ("DESC_" + r + suf, "pattern_desc_variant")

    # F3 枚举值
    for g in ("MALE", "FEMALE", "NONBINARY", "OTHER"):
        yield ("GENDER_" + g, "pattern_gender")

    # F4 带序号的提示
    for i in range(12):
        yield ("UI_HINT_%d" % i, "pattern_hint_family")

    # F5 两个枚举组合的模板
    for action in ("SAVE", "LOAD", "OPEN", "CLOSE"):
        for state in ("READY", "BUSY", "DONE", "FAILED"):
            yield ("UI_%s_%s" % (action, state), "pattern_action_family")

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

    # F10 已知的完整候选键仍需回读确认。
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
    ap.add_argument("--unpacked", default=os.path.join("work", "unpacked"))
    ap.add_argument("--extracted", default=os.path.join("work", "extracted"))
    ap.add_argument("--gdre", default=os.path.join("work", "gdre_src", "scripts"))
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

    # 各语言分别回读，en 必须等于槽位原文。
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
    if header != ["key", *LOCALES]:
        raise SystemExit("CSV 列与 LOCALES 不一致，请检查语言和列序")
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
    solved_slots = {found[k][:2] for k, _, _ in rows}
    remain = [u for u in unkeyed if (u[0], u[1]) not in solved_slots]
    gd_text = "\n".join(open(p, encoding="utf-8", errors="replace").read()
                        for p in glob.glob(os.path.join(a.gdre, "**", "*.gd"),
                                           recursive=True))
    dup_values = {row[1] for row in body if len(row) > 1}
    with open(unkeyed_path, "w", encoding="utf-8", newline="") as fh:
        w = csv.writer(fh, delimiter="\t", lineterminator="\n")
        w.writerow(["bucket", "elem", "key_hash", "en", "likely_reason"])
        for u in remain:
            w.writerow([u[0], u[1], u[2], u[3], classify_reason(u[3], gd_text, dup_values)])

    # 本轮方法回收的键（用于 report 的逐键哈希证据；从 provenance 反推，任何一次运行都一致）
    NEW_METHODS = {"pattern_task_family", "pattern_desc_variant", "pattern_action_family",
                   "pattern_family_root", "pattern_hint_family", "pattern_prefix_token",
                   "pattern_targeted", "pattern_gender", "pattern_token_pair",
                   "pattern_template_literal", "pattern_numeric_variant"}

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
            "method": "gdre_decompile + key_template_concat + hash_recheck",
            "tried_candidates": tried,
            "recovered": len(evidence),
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
    print(f"new keys recovered: {len(added)}")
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
