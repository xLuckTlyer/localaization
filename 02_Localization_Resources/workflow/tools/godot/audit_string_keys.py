#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""audit_string_keys.py — 「展示文本当钥匙」（display-text-as-key）静态审计。

背景（S4.4 / P12）：游戏把 NPC 显示名（`character_name`）当内部标识用。
汉化后显示名变成中文，凡把显示名「再加工成标识」的代码路径全部静默失效
（对话路由、好感度、talk 履历、闲聊话题、舱室归属、身份判据）。

本脚本把该类问题固化成可重跑的模式扫描：输入反编译 GDScript 目录，
输出命中清单 + 判定（fix / benign / watch）+ 总表；给 `--ink` 时做
gd 侧派生标识名与 ink 侧真实节点名/变量名的闭合核对（C5）。

模式
  C1  由显示名动态拼出标识（ink 变量名 / 节点名 / 字典键 / 标志名）。
  C2  `== != has() contains() in` 一侧是硬编码字面量，另一侧是
      character_name / role / 名字片段 / 用户输入 —— 显示文本当身份判据。
  C3  对 `tr()` 或名字结果做 replace/substr 手术（非展示用途；展示层
      `replace("{name}", ...)` 占位符填充不算）。
  C4  `split(" ")` 取名字片段后当字典键 / 查表入参（仅展示不算）。
  C5  gd 派生标识 与 ink 真实标识 不闭合（需 --ink）。

判定
  fix     标识用途且汉化后必坏（或与显示名强耦合）→ 必须修。
  benign  纯展示用途 / 双方同命名空间一致（registry 键 == character_name）/
          内部 id 常量（ITEM_*/SKILL_*/ROLE_*/舱室名/话题常量）。
  watch   当前可跑但属同族风险（片段仅用于展示、输入别名缺口等），登记观察。

用法
  python tools/audit_string_keys.py --root "<...>/local/decompiled_out"
  python tools/audit_string_keys.py --root "<...>/local/build_zh/p12/dec_tree" \
      --ink "<...>/local/build_zh/Advaris_Main.ink.json" \
      --report "<...>/local/build_zh/p12/_audit_string_keys.json"
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys

# --------------------------------------------------------------------------
# 船员显示名 <-> 英文内部 id（与 CharacterResource.NPC_ENGLISH_NAMES 对齐）
# --------------------------------------------------------------------------
CREW = [
    ("亚瑟·哈洛威", "Arthur Halloway"),
    ("迈克尔·米勒", "Michael Miller"),
    ("莎拉·本顿", "Sarah Benton"),
    ("朱大卫", "David Zhu"),
    ("詹森·阿里斯顿", "Jensen Ariston"),
    ("马库斯·丹斯", "Marcus Dance"),
    ("阿斯特丽德·卡伦", "Astrid Kahlen"),
    ("陈薇", "Wei Chen"),
]
ZH_NAMES = {zh for zh, _ in CREW}
EN_NAMES = {en for _, en in CREW}

# 跨 gd/ink 边界的人名契约登记（供 C5 检查；改动 gd 侧接收实现时同步更新）
#   fn -> (gd 文件, gd 侧具备映射的标记, 说明)
EXTERNAL_NAME_ARGS = {
    "modify_affinity": ("CrewManager.gd", "npc_display_name",
                        "ink 以英文全名调外部函数，gd registry 以中文显示名为键"),
}
# gd 会写入人名（显示名）的 ink 变量
GD_NAME_VARS = {"last_victim_name", "ri_first_name", "player_name", "player_first_name"}

NAMEISH = (r"(?:character_name|npc_name|first_name|full_name|ri_name|"
           r"speaker\.character_name|performer\.character_name|patient\.character_name|"
           r"npc\.character_name|target_name|target)")

# 标识前缀：拼接它们就是在「造钥匙」
IDENT_PREFIXES = ("talk_", "flirt_", "affinity_", "talked_to_", "romance_",
                  "order_", "VERB_")
# 内部 id 前缀：拼出来的是良性钥匙（物品/技能/角色/舱室）
INTERNAL_PREFIXES = ("ITEM_", "SKILL_", "ROLE_", "RANK_", "STAT_", "BANTER_",
                     "UI_", "RANK_", "PRONOUN_")
# 这些变量名一出现，说明它在缓存一个标识
IDENT_VAR = re.compile(r"(knot_name|.*_var|.*_id|.*_key|.*_slug|flag|speaker_slug|surname|id)")

C1_IDENT = re.compile(r'"(?:' + "|".join(IDENT_PREFIXES) + r')[^"]*"\s*\+')
C1B_ASSIGN = re.compile(
    r'\bvar\s+(\w+)\s*[:=][^\n]*' + NAMEISH + r'[^\n]*(?:replace\(|split\(|to_lower\(|to_upper\()')
C2_CMP = re.compile(
    r'(?:' + NAMEISH + r'|\.role)\s*(?:==|!=)\s*"([^"]*)"'   # name == "lit"
    r'|"([^"]*)"\s*(?:==|!=)\s*(?:' + NAMEISH + r'|\.role)')
C2_HAS = re.compile(
    r'\.(?:has|contains|find)\(\s*' + NAMEISH + r'\s*[\),]'          # .has(name_like)
    r'|(?:' + NAMEISH + r')\s+(?:in|not in)\s+\['                    # name in [..]
    r'|\.(?:has|contains)\(\s*"([^"]+)"\s*\)')                       # literal arg (复核用)
C2_MATCH = re.compile(r'^\s*match\s+([\w.]*(?:character_name|npc_name|full_name)[\w.]*)\s*:')
LOOKUP_CALL = re.compile(r'(?:get_member|get_npc_home_room|get_member_by_name)\(|'
                         r'[A-Z_]{4,}\.get\(\s*\w+')
C3_SURGERY = re.compile(r'(?:tr\([^\n]*?\)|' + NAMEISH + r')\s*\.\s*(?:replace|substr|trim_prefix)\(')
PLACEHOLDER = re.compile(r'\.replace\(\s*"\{')
C4_SPLIT = re.compile(r'split\(\s*" "\s*[,)]')
C1R_REVERSE = re.compile(r'trim_prefix\(\s*"affinity_"')
C4_FRAG_VAR = re.compile(r'\bvar\s+(\w+)\s*[:=][^\n]*split\(\s*" "\s*[,)]')

BENIGN_RULES = [
    ("skill 名是内部 id 常量（\"Gun Combat\"），非展示文本",
     re.compile(r'tr\(\s*"SKILL_"')),
    ("舱室内部键的规范化，非人名",
     re.compile(r"_normalize_room_text|text\.to_lower\(\)\.replace")),
    ("操作数已是内部 id（*_id），非显示名",
     re.compile(r'"(?:talked_to_|talk_|flirt_|affinity_)"\s*\+\s*\w*_id\b')),
    ("CharacterResource 映射表内的意图构造（操作数已是英文内部名 _en）",
     re.compile(r'"(?:talk_|flirt_|affinity_|talked_to_)"\s*\+\s*_en\b')),
    ("统一映射表自身的按键判定（显示名 <-> 英文名），非业务判定",
     re.compile(r'NPC_ENGLISH_NAMES')),
]


def _benign(line: str):
    for reason, pat in BENIGN_RULES:
        if pat.search(line):
            return reason
    return None


def _read_if_exists(root: str, name: str) -> str:
    """按文件名在 root 下（含子目录）查找首个匹配文件并读取（供 C5 交叉检查）。"""
    if os.path.isfile(root):
        root = os.path.dirname(os.path.abspath(root))
    for dirpath, _dirs, files in os.walk(root):
        if name in files:
            with open(os.path.join(dirpath, name), "r", encoding="utf-8",
                      errors="replace") as fh:
                return fh.read()
    return ""


def iter_gd(root: str):
    if os.path.isfile(root):
        yield root
        return
    for dirpath, _dirs, files in os.walk(root):
        for fn in sorted(files):
            if fn.endswith(".gd"):
                yield os.path.join(dirpath, fn)


def collect_internal_keys(root: str) -> set:
    """收集语料中作为字典键出现的 ASCII 字面量（room / event / verb / id 等内部键）。

    纯 ASCII（无空格、无 CJK）且带下划线或以大写开头者，视为内部 id 而非展示文本。
    """
    keys = set()
    for path in iter_gd(root):
        try:
            with open(path, "r", encoding="utf-8", errors="replace") as fh:
                txt = fh.read()
        except OSError:
            continue
        for m in re.finditer(r'"([A-Za-z][A-Za-z0-9_]*)"\s*:', txt):
            keys.add(m.group(1))
    return keys


def scan(root: str):
    hits = []
    internal_keys = collect_internal_keys(root)
    base = root if os.path.isdir(root) else os.path.dirname(os.path.abspath(root))

    def add(path, lineno, cat, line, verdict, reason):
        hits.append({
            "file": os.path.relpath(path, base).replace("\\", "/"),
            "line": lineno,
            "category": cat,
            "snippet": line.strip()[:180],
            "verdict": verdict,
            "reason": reason,
        })

    for path in iter_gd(root):
        try:
            with open(path, "r", encoding="utf-8", errors="replace") as fh:
                lines = fh.readlines()
        except OSError:
            continue
        for i, raw in enumerate(lines, 1):
            line = raw.rstrip("\n")
            if not line.strip() or line.strip().startswith("#"):
                continue
            ben = _benign(line)
            window = "\n".join(lines[i - 1:i + 4])

            # ---- C1: 造标识 ----
            if C1_IDENT.search(line) and (re.search(NAMEISH, line) or 'replace(" "' in line or ben):
                verdict, reason = "fix", "由显示名动态拼出 ink 标识（变量名/节点名/标志名）"
                if ben:
                    verdict, reason = "benign", ben
                add(path, i, "C1", line, verdict, reason)
                continue
            m = C1B_ASSIGN.search(line)
            if m and IDENT_VAR.fullmatch(m.group(1) or ""):
                add(path, i, "C1", line, "fix",
                    f"`{m.group(1)}` 由显示名派生标识，汉化后必坏")
                continue

            # ---- C1R: 由 ink 标识反查显示名（反向映射）----
            if C1R_REVERSE.search(line) and "npc_display_name(" not in line:
                add(path, i, "C1", line, "fix",
                    "由 ink 标识反查船员显示名（反向映射缺失）")
                continue

            # ---- C2m: match 显示名分派 ----
            mm = C2_MATCH.search(line)
            if mm:
                body = "".join(lines[i - 1:i + 12])
                if any(f'"{n}"' in body for n in list(ZH_NAMES) + list(EN_NAMES)):
                    add(path, i, "C2", line, "fix",
                        f"match {mm.group(1)} 用显示名做分派，应改经统一映射取内部 id")
                    continue

            # ---- C4: split 片段当键（先于 C3，避免被手术规则吞掉）----
            if C4_SPLIT.search(line):
                mv = C4_FRAG_VAR.search(line)
                vname = mv.group(1) if mv else ""
                inline_lookup = bool(re.search(
                    r'(?:get_npc_home_room|get_member)\([^\n]*split\(\s*" "', line))
                used_key = inline_lookup or (bool(vname) and re.search(
                    r'(?:get_member|get_npc_home_room|\w+\.get|\.has)\(\s*' + re.escape(vname) + r'\b|'
                    r'\[\s*' + re.escape(vname) + r'\s*\]', window))
                if used_key and re.search(NAMEISH, line):
                    add(path, i, "C4", line, "fix",
                        "split(\" \") 名字片段被当字典键 / 查表入参")
                else:
                    add(path, i, "C4", line, "benign",
                        "split(\" \") 仅用于展示或装填空参")
                continue

            # ---- C2: 显示文本当身份判据 ----
            mc = C2_CMP.search(line)
            if mc:
                lit = mc.group(1) or mc.group(2) or ""
                if lit == "":
                    add(path, i, "C2", line, "benign", "空串判空（非展示文本）")
                elif lit in ZH_NAMES or lit in EN_NAMES:
                    add(path, i, "C2", line, "fix",
                        f"把船员显示名 `{lit}` 当身份判据，应经统一映射取内部 id")
                elif lit.upper().startswith(INTERNAL_PREFIXES) or lit in internal_keys:
                    add(path, i, "C2", line, "benign",
                        f"字面量 `{lit}` 为内部 id / 字典键（非展示文本）")
                else:
                    add(path, i, "C2", line, "watch",
                        f"字面量 `{lit}` 与名字/输入比较，需人工确认是否可翻译串")
                continue
            if C2_HAS.search(line) and re.search(NAMEISH, line):
                lit = (C2_HAS.search(line).group(1) or "")
                if lit and lit not in ZH_NAMES and lit not in EN_NAMES:
                    add(path, i, "C2", line, "benign",
                        f"has/contains 的字面量 `{lit}` 非人名（多为字典键/内部串）")
                else:
                    add(path, i, "C2", line, "watch",
                        "名字参与 has/contains/in 判定，需人工确认（多为良性模糊匹配）")
                continue

            # ---- C3: 对显示文本做手术 ----
            if C3_SURGERY.search(line):
                if PLACEHOLDER.search(line):
                    add(path, i, "C3", line, "benign", "展示层占位符填充（replace(\"{...}\")）")
                elif ben:
                    add(path, i, "C3", line, "benign", ben)
                else:
                    add(path, i, "C3", line, "watch", "对名字/译文做字符串手术，需人工确认用途")
                continue

            # ---- 查表入参直接用名字片段 ----
            if LOOKUP_CALL.search(line) and C4_SPLIT.search(line) is None and re.search(NAMEISH, line):
                if ".split(\" \")" in line or "first_name" in line:
                    add(path, i, "C4", line, "fix", "名字片段直接进查表函数")
    return hits


# --------------------------------------------------------------------------
# C5: gd 派生标识 vs ink 真实标识名
# --------------------------------------------------------------------------
def ink_crosscheck(root: str, ink_path: str):
    with open(ink_path, "r", encoding="utf-8", errors="replace") as fh:
        blob = fh.read()
    knots = set(re.findall(r'"(talk_[a-z_]+|flirt_[a-z_]+|romance_[a-z_]+_[a-z_]+|[a-z_]+_urgent)"', blob))
    aff_vars = set(re.findall(r'affinity_[A-Za-z_]+', blob))
    talk_flags = set(re.findall(r'talked_to_[A-Za-z]+', blob))

    out = []
    for zh, en in CREW:
        slug = en.replace(" ", "_").lower()
        surname = en.split(" ")[-1]
        expect_knots = {f"talk_{slug}", f"flirt_{slug}", f"{surname.lower()}_urgent"}
        found = sorted(k for k in expect_knots if k in knots)
        missing = sorted(expect_knots - set(found))
        if not found:
            continue
        if missing and missing != sorted(expect_knots):
            # 部分存在 -> 说明命名基对得上，缺的是该角色本无的节点（如无 urgent）
            pass
        for k in found:
            out.append({
                "file": "ink", "line": 0, "category": "C5",
                "snippet": f"{zh} ({en}) -> {k}",
                "verdict": "benign",
                "reason": "ink 节点存在，与映射派生名闭合",
            })
        exp_flag = f"talked_to_{surname}"
        out.append({
            "file": "ink", "line": 0, "category": "C5",
            "snippet": f"{zh} ({en}) -> {exp_flag}",
            "verdict": "benign" if exp_flag in talk_flags else "watch",
            "reason": ("ink 声明了该 talk 标志" if exp_flag in talk_flags
                       else "ink 未声明该 talk 标志（gd 侧仅在存在时写入）"),
        })
# --- C5b: ink 声明的好感度变量必须能被 gd 映射派生（命名闭合）---
    for v in sorted(aff_vars):
        tail = v[len("affinity_"):]
        ok = tail.replace("_", " ") in EN_NAMES
        out.append({
            "file": "ink", "line": 0, "category": "C5",
            "snippet": v,
            "verdict": "benign" if ok else "fix",
            "reason": ("ink 好感度变量与映射派生名闭合" if ok
                       else "ink 声明的好感度变量名不在映射表内，gd 侧永远拼不出来"),
        })

    # --- C5c: ink -> gd 外部函数的人名实参（gd 侧 registry 以中文为键）---
    for m in re.finditer(r'"\^([^"]*)","/str",[^,]*,\{"x\(\)":"([a-z_]+)"', blob):
        lit, fn = m.group(1), m.group(2)
        if lit not in EN_NAMES:
            continue
        gd_side = EXTERNAL_NAME_ARGS.get(fn)
        if gd_side is None:
            out.append({"file": "ink", "line": 0, "category": "C5",
                        "snippet": f'{fn}("{lit}")',
                        "verdict": "watch",
                        "reason": "ink 以英文人名调外部函数，接收侧契约未登记"})
            continue
        _gd_file, _map_marker, why = gd_side
        gd_txt = _read_if_exists(root, _gd_file)
        ok = _map_marker in gd_txt
        out.append({"file": "ink", "line": 0, "category": "C5",
                    "snippet": f'{fn}("{lit}")',
                    "verdict": "benign" if ok else "fix",
                    "reason": (why + "：gd 侧已映射" if ok else why)})

    # --- C5d: ink 用字面量比较 gd 传入的（显示名）变量 ---
    for m in re.finditer(r'"VAR\?":"(\w+)"\},"str","\^([^"]*)","/str","=="', blob):
        var, lit = m.group(1), m.group(2)
        if lit in EN_NAMES:
            out.append({"file": "ink", "line": 0, "category": "C5",
                        "snippet": f'{var} == "{lit}"',
                        "verdict": "fix",
                        "reason": "ink 用英文人名比较 gd 传入的显示名（中文）→ 分支永假"})
        elif lit in ZH_NAMES:
            out.append({"file": "ink", "line": 0, "category": "C5",
                        "snippet": f'{var} == "{lit}"',
                        "verdict": "benign",
                        "reason": "ink 比较字面量已对齐中文显示名"})
        elif var in GD_NAME_VARS:
            out.append({"file": "ink", "line": 0, "category": "C5",
                        "snippet": f'{var} == "{lit}"',
                        "verdict": "watch",
                        "reason": "gd 会写入显示名/内部 id 的变量被字面量比较，需人工确认"})
    return out, sorted(knots), sorted(aff_vars), sorted(talk_flags)


def main(argv=None):
    ap = argparse.ArgumentParser(description="展示文本当钥匙 静态审计")
    ap.add_argument("--root", required=True, help="反编译 GDScript 目录/文件")
    ap.add_argument("--ink", default="", help="可选：Advaris_Main.ink.json（启用 C5）")
    ap.add_argument("--report", default="", help="可选：JSON 报告输出路径")
    args = ap.parse_args(argv)

    hits = scan(args.root)
    ink_info = {}
    if args.ink and os.path.isfile(args.ink):
        c5, knots, aff_vars, talk_flags = ink_crosscheck(args.root, args.ink)
        hits.extend(c5)
        ink_info = {"knots": knots, "affinity_vars": aff_vars, "talk_flags": talk_flags}

    counts = {"fix": 0, "benign": 0, "watch": 0}
    for h in hits:
        counts[h["verdict"]] = counts.get(h["verdict"], 0) + 1

    report = {
        "root": args.root,
        "ink": args.ink or None,
        "crew": {zh: en for zh, en in CREW},
        "counts": counts,
        "hits": hits,
        "ink_info": ink_info,
    }

    print(f"# 展示文本当钥匙 审计  root={args.root}")
    print(f"# 命中 {len(hits)}  fix={counts['fix']} benign={counts['benign']} watch={counts['watch']}")
    print()
    print(f"{'判定':<7}{'类别':<5}{'位置':<46}说明")
    for h in sorted(hits, key=lambda x: (x["verdict"], x["category"], x["file"], x["line"])):
        loc = f"{h['file']}:{h['line']}" if h["line"] else h["file"]
        print(f"{h['verdict']:<7}{h['category']:<5}{loc:<46}{h['reason']}")

    if args.report:
        os.makedirs(os.path.dirname(os.path.abspath(args.report)), exist_ok=True)
        with open(args.report, "w", encoding="utf-8") as fh:
            json.dump(report, fh, ensure_ascii=False, indent=2)
        print(f"\n[report] {args.report}")
    return 0


if __name__ == "__main__":
    sys.exit(main())