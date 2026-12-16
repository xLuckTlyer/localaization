#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""audit_ink_spaces.py -- ink 译文「碎片边界残留英文空格」审计 / 修订行生成 / 重组验证。

背景（S4.5 P13）：ink 把一句话切成「片段 + 变量 + 片段」拼变量（如
`"You've still got " + {duty_description} + " outstanding. "`）。机翻逐片转写时
保留了片段首/尾的英文空格，中文成品句里就多出 `你还有 舰长… 没办。 医疗舱。` 这类
可见空隙。本工具按 ink 运行时 JSON 的**邻接关系**判定边界，而不是按字符串形状猜。

判定口径：
  * 文本节点 = 数组里的 `"^…"` 字符串（只取 `narrative_en.jsonl` 里 kind 为
    `narrative|choice` 的节点，其余 `other`（空白分隔符 / 标签）不动）。
  * 左边界空格 = 片段以空格开头 **且** 同数组前一项是 `"/ev"`（即该片段紧跟一次
    变量插值输出）。
  * 右边界空格 = 片段以空格结尾 **且** 同数组后一项是 `"ev"`（即紧随一次变量插值）。
  * 只有上述两种边界算「残留」；邻接物不是 ev 的边界一律单列 `manual`，人工裁决，
    本工具不改。

用法：
    # 审计（只读，出报告）
    python tools/audit_ink_spaces.py --ink local/build_zh/Advaris_Main.ink.json \
        --en local/corpus/narrative_en.jsonl --report local/build_zh/s45/_ink_space_audit.json

    # 生成 apply_revise.py --step ink 的修订行（id / old_zh / new_zh，裸制表符）
    python tools/audit_ink_spaces.py --ink local/build_zh/Advaris_Main.ink.json \
        --en local/corpus/narrative_en.jsonl --emit-revise local/build_zh/s45/revise_ink_zh.tsv

    # 重组验证：按 path 邻接把容器内每个分支拼成成品句
    python tools/audit_ink_spaces.py --ink local/build_zh/Advaris_Main.ink.json \
        --reassemble 'root[2].halloway_banter[40]/1/b/1/24' --report ...json

可复跑：纯读 ink JSON + en jsonl；`--emit-revise` 只写指定文件。
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from apply_ink_zh import parse_path, get_at  # noqa: E402

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)

CJK = re.compile(r"[\u3000-\u303f\u4e00-\u9fff\uff00-\uffef\u2014\u2026]")
SKIP_CMDS = {"pop", "out", "/ev", "du", "done", "nop", "str", "/str", "/str", "void",
             "turn", "/#"}


# --------------------------------------------------------------------- 邻接判定

def prev_kind(node, i):
    """数组 node 中下标 i 之前的「输出物」形状。"""
    if i <= 0:
        return "none", None
    item = node[i - 1]
    if isinstance(item, str):
        if item == "/ev":
            k = i - 2
            while k >= 0:
                it = node[k]
                if isinstance(it, dict) and ("VAR?" in it or "f()" in it):
                    return "var", it
                if isinstance(it, str) and it == "ev":
                    break
                k -= 1
            return "ev", None
        return "str", item
    if isinstance(item, dict):
        return "dict", item
    return "list", None


def next_kind(node, i):
    if i + 1 >= len(node):
        return "none", None
    item = node[i + 1]
    if isinstance(item, str):
        if item == "ev":
            k = i + 2
            while k < len(node):
                it = node[k]
                if isinstance(it, dict) and ("VAR?" in it or "f()" in it):
                    return "var", it
                if isinstance(it, str) and it == "out":
                    break
                k += 1
            return "ev", None
        return "str", item
    if isinstance(item, dict):
        return "dict", item
    return "list", None


def path_to_str(segs) -> str:
    out = ""
    for s in segs:
        if isinstance(s, int):
            out += f"[{s}]"
        elif re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", str(s)):
            out += ("." if out else "") + str(s)
        else:
            out += "[" + json.dumps(str(s), ensure_ascii=False) + "]"
    return out


# ------------------------------------------------------------------------ 扫描

def scan(ink_path, en_path):
    doc = json.load(open(ink_path, encoding="utf-8"))
    path2entry = {}
    if en_path and os.path.exists(en_path):
        with open(en_path, encoding="utf-8") as fh:
            for line in fh:
                if line.strip():
                    r = json.loads(line)
                    path2entry[r["path"]] = r

    hits, others = [], []

    def walk(node, segs):
        if isinstance(node, list):
            for i, item in enumerate(node):
                if isinstance(item, str) and item.startswith("^"):
                    handle(node, i, segs)
                else:
                    walk(item, segs + [i])
        elif isinstance(node, dict):
            for k, v in node.items():
                walk(v, segs + [k])

    def handle(node, i, segs):
        txt = node[i][1:]
        if txt[:1] != " " and txt[-1:] != " ":
            return
        p = path_to_str(segs + [i])
        ent = path2entry.get(p)
        kind = ent["kind"] if ent else None
        rec = {"path": p, "id": ent["id"] if ent else None, "kind": kind,
               "fragment": txt, "left": None, "right": None}
        fixed = txt
        manual = False
        if txt[:1] == " ":
            k, v = prev_kind(node, i)
            rec["left"] = {"neighbor": k,
                           "expr": (v.get("VAR?") or v.get("f()")) if isinstance(v, dict) else v}
            if txt == " ":
                manual = True
            elif k == "var":
                fixed = fixed[1:]
            else:
                manual = True
        if txt[-1:] == " ":
            k, v = next_kind(node, i)
            rec["right"] = {"neighbor": k,
                            "expr": (v.get("VAR?") or v.get("f()")) if isinstance(v, dict) else v}
            if txt == " ":
                manual = True
            elif k == "var" and fixed[-1:] == " ":
                fixed = fixed[:-1]
            else:
                manual = True
        rec["new"] = fixed
        rec["changed"] = fixed != txt
        rec["revise_eligible"] = bool(ent) and kind in ("narrative", "choice")
        (others if manual else hits).append(rec)

    walk(doc, [])
    return doc, hits, others


# ------------------------------------------------------------------ 重组（拼接）

def render_sequence(node, depth=0):
    """把 ink 运行时数组按输出顺序拼成一串（变量渲染为 {名字}）。"""
    if depth > 12:
        return ""
    out = []
    if isinstance(node, list):
        for item in node:
            out.append(render_sequence(item, depth + 1))
        return "".join(out)
    if isinstance(node, str):
        if node.startswith("^"):
            return node[1:]
        if node == "\n":
            return "\n"
        if node in SKIP_CMDS:
            return ""
        return ""
    if isinstance(node, dict):
        if "VAR?" in node:
            return "{%s}" % node["VAR?"]
        if "f()" in node:
            return "{%s}" % node["f()"]
        if "->" in node or "->t->" in node:
            return "\n"
        return ""
    return ""


def reassemble(doc, prefix):
    """prefix = 容器 path（形如 `root[2].halloway_banter[40]/1/b/1/24`）。"""
    segs = []
    for part in prefix.split("/"):
        segs.extend(parse_path(part) if part else [])
    node = doc
    for s in segs:
        node = node[s]
    res = {}
    if isinstance(node, dict):
        for k, v in node.items():
            if isinstance(v, list):
                res[k] = render_sequence(v)
    elif isinstance(node, list):
        res["<list>"] = render_sequence(node)
    return path_to_str(segs), res


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--ink", default=os.path.join("local", "build_zh",
                                                  "Advaris_Main.ink.json"))
    ap.add_argument("--en", default=os.path.join("local", "corpus",
                                                 "narrative_en.jsonl"))
    ap.add_argument("--report", default="")
    ap.add_argument("--emit-revise", default="")
    ap.add_argument("--reassemble", action="append", default=[],
                    help="容器 path（可重复）")
    a = ap.parse_args(argv)

    doc, hits, others = scan(a.ink, a.en)
    out = {"ink": os.path.relpath(a.ink, ROOT).replace("\\", "/"),
           "hits": hits, "manual_review": others,
           "changed": sum(1 for h in hits if h["changed"]),
           "revise_rows": sum(1 for h in hits if h["changed"] and h["revise_eligible"])}

    if a.emit_revise:
        rows = []
        for h in hits:
            if h["changed"] and h["revise_eligible"]:
                rows.append((h["id"], h["fragment"], h["new"], h["path"]))
        rows.sort(key=lambda r: r[0])
        os.makedirs(os.path.dirname(os.path.abspath(a.emit_revise)), exist_ok=True)
        with open(a.emit_revise, "w", encoding="utf-8", newline="\n") as fh:
            fh.write("id\told_zh\tnew_zh\n")
            for rid, old, new, _p in rows:
                fh.write(f"{rid}\t{old}\t{new}\n")
        out["emit_revise"] = os.path.relpath(a.emit_revise, ROOT).replace("\\", "/")
        out["emit_revise_rows"] = len(rows)
        # 自检：id 唯一
        dup = len(rows) - len({r[0] for r in rows})
        out["emit_revise_duplicate_ids"] = dup
        if dup:
            raise SystemExit("duplicate ids in revise rows")

    if a.reassemble:
        out["reassembly"] = {}
        for pref in a.reassemble:
            key, res = reassemble(doc, pref)
            out["reassembly"][key] = res

    if a.report:
        os.makedirs(os.path.dirname(os.path.abspath(a.report)), exist_ok=True)
        with open(a.report, "w", encoding="utf-8", newline="\n") as fh:
            json.dump(out, fh, ensure_ascii=False, indent=2)
    print(json.dumps({k: out[k] for k in out if k not in ("hits", "manual_review",
                                                          "reassembly")},
                     ensure_ascii=False, indent=2))
    print("hits=%d changed=%d manual=%d" % (len(hits), out["changed"],
                                            len(others)), flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())