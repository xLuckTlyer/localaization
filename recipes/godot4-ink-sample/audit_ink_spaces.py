#!/usr/bin/env python3
# -*- coding: utf-8 -*-
r"""按 Ink 数组中的 ev 和 /ev 边界检查中文片段的首尾空格。

--emit-revise 生成供 apply_revise.py 使用的三列 TSV；无法判断的边界需人工复核。
--reassemble 接受容器路径，便于检查片段与插值拼接后的显示效果。"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from apply_ink_zh import parse_path, get_at  # noqa: E402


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
    """prefix = 容器 path（形如 `root[2].intro[1]`）。"""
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
    ap.add_argument("--ink", default=os.path.join("work", "build_zh",
                                                  "Main.ink.json"))
    ap.add_argument("--en", default=os.path.join("work", "corpus",
                                                 "narrative_en.jsonl"))
    ap.add_argument("--report", default="")
    ap.add_argument("--emit-revise", default="")
    ap.add_argument("--reassemble", action="append", default=[],
                    help="容器 path（可重复）")
    a = ap.parse_args(argv)

    doc, hits, others = scan(a.ink, a.en)
    out = {"ink": os.path.relpath(a.ink).replace("\\", "/"),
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
        out["emit_revise"] = os.path.relpath(a.emit_revise).replace("\\", "/")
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
