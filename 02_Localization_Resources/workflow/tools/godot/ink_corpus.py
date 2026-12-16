#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""ink_corpus.py -- 把 ink 编译产物（inkVersion 21 JSON）拆成可翻译语料。

输入：`local/extracted/ink/<名字>.ink.json`（由 `tools/extract_ink.py` 从
      `local/unpacked/.godot/imported/*.ink.json-*.res` 还原的明文）。
输出（默认 `local/corpus/`）：
  * `narrative_en.jsonl`            可翻译文本节点，每行
                                    `{"id":N,"path":"root[2].knot[3]","text":"...","kind":"narrative|choice|other"}`
  * `narrative_control_strings.txt` 全部非文本串（控制/变量/结构名），每行
                                    `"<json 转义串>"\t# <path>[ (key)]`
  * `_corpus_stats.json`            统计（口径见 `docs/S2_CORPUS_NOTES.md`）

口径（与 `extract_ink.py` 的统计一致）：ink JSON 里文本节点 = 内容数组内以 `^`
开头的字符串字面量；`text` 字段去掉该 `^` 前缀。文本节点在编译产物里只作为
数组元素出现（不会作为 dict 的 key/value），故遍历时按下标定位即可。

kind 判定（编译模式，见 docs/S2_CORPUS_NOTES.md 第 2 节）：
  * `choice`    选择项标签：`str ... /str` 串块，其后仅隔控制串/条件 dict 即为
                选择标记 `{"*": path}`。
  * `other`     非展示文本：标签载荷（`#` 后）、条件比较操作数（`==`/`!=` 前）、
                函数参数字符串、标识符式默认值、纯空白串。
  * `narrative` 其余（内容数组里的裸文本 + 承载展示文本的默认值赋值）。

用法：
    python tools/ink_corpus.py [--ink PATH] [--out-dir DIR]
"""

from __future__ import annotations

import argparse
import collections
import json
import os
import re
import sys

# 条件比较里出现的字符串 = 引擎内部标识符（房间 id、事件枚举、角色 id 等）。
# 先扫一遍收集，用于判定 `str` 串块里的默认值到底是不是展示文本。
SIMPLE_KEY = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")


def render_path(segs) -> str:
    out = []
    for i, seg in enumerate(segs):
        if isinstance(seg, int):
            out.append(f"[{seg}]")
        else:
            if SIMPLE_KEY.match(seg):
                out.append(("." if i else "") + seg)
            else:
                out.append(("" if i else "") + "[" + json.dumps(seg, ensure_ascii=False) + "]")
    return "".join(out) if out else "root"


def walk(node, path=(), is_key=False):
    """按文档顺序产出 (path_tuple, node, is_key)；is_key=True 表示该串是 dict 的 key。"""
    yield path, node, is_key
    if isinstance(node, list):
        for i, item in enumerate(node):
            yield from walk(item, path + (i,))
    elif isinstance(node, dict):
        for k, v in node.items():
            yield from walk(k, path + (k,), True)
            yield from walk(v, path + (k,))


def is_text_node(node) -> bool:
    return isinstance(node, str) and node.startswith("^")


def find_text_nodes(doc):
    """按文档顺序返回 [(path, arr, idx, text)]，只收录数组元素里的 `^` 串。"""
    found = []

    def rec(node, path):
        if isinstance(node, list):
            for i, item in enumerate(node):
                if is_text_node(item):
                    found.append((path + (i,), node, i, item))
                else:
                    rec(item, path + (i,))
        elif isinstance(node, dict):
            for k, v in node.items():
                rec(v, path + (k,))

    rec(doc, ())
    return found


def collect_identifier_strings(text_nodes) -> set:
    """`str ... /str` 后紧跟 `==`/`!=` 的字面量 = 内部标识符集合。"""
    ids = set()
    for path, arr, i, s in text_nodes:
        if i > 0 and arr[i - 1] == "str" and i + 2 < len(arr) and arr[i + 1] == "/str":
            if arr[i + 2] in ("==", "!="):
                ids.add(s[1:])
    return ids


def feeds_choice(arr, i) -> bool:
    """从 i 向后只跨控制串/条件 dict，能否抵达选择标记 `{"*": ...}`。"""
    j = i + 1
    while j < len(arr):
        e = arr[j]
        if isinstance(e, str):
            if e == "\n":  # 换行后就不可能还是选择标签
                return False
            j += 1
            continue
        if isinstance(e, dict):
            if "*" in e:
                return True
            if set(e) & {"->", "->t->"}:
                return False
            j += 1
            continue
        return False
    return False


def classify(path, arr, i, s, identifiers) -> str:
    text = s[1:]
    prev = arr[i - 1] if i > 0 else None

    # 1) ink 标签载荷（`# ^tag /#`）：非展示文本
    if prev == "#":
        return "other"

    # 2) 字符串求值块 `ev str <X> /str ...`
    if prev == "str" and i + 1 < len(arr) and arr[i + 1] == "/str":
        nxt = arr[i + 2] if i + 2 < len(arr) else None
        if nxt in ("==", "!="):          # 条件比较操作数 = 内部标识符
            return "other"
        if isinstance(nxt, int) and not isinstance(nxt, bool):
            return "other"                # 函数参数字符串（如 x() 的 exArgs）
        if isinstance(nxt, dict) and "VAR=" in nxt:   # 变量默认值
            val = text.strip()
            if val == "" or val in identifiers:
                return "other"
            return "narrative"            # 形如 "Unknown"/"the Mess Hall" 的展示文本
        if feeds_choice(arr, i):
            return "choice"
        return "narrative"

    # 3) 内容数组里的裸文本
    if text.strip() == "":
        return "other"                    # 纯空白（排版/占位）
    return "narrative"


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--ink", default=os.path.join("local", "extracted", "ink",
                                                  "Advaris_Main.ink.json"))
    ap.add_argument("--out-dir", default=os.path.join("local", "corpus"))
    a = ap.parse_args(argv)

    with open(a.ink, "r", encoding="utf-8", newline="") as fh:
        raw_text = fh.read()
    doc = json.loads(raw_text)
    os.makedirs(a.out_dir, exist_ok=True)

    text_nodes = find_text_nodes(doc)
    identifiers = collect_identifier_strings(text_nodes)

    jsonl_path = os.path.join(a.out_dir, "narrative_en.jsonl")
    ctrl_path = os.path.join(a.out_dir, "narrative_control_strings.txt")

    kind_order = ["narrative", "choice", "other"]
    kind_chars = collections.Counter()
    kind_count = collections.Counter()
    uniq = {k: set() for k in kind_order}
    uniq_chars = {k: 0 for k in kind_order}
    seen_all = set()

    with open(jsonl_path, "w", encoding="utf-8", newline="\n") as out:
        for n, (path, arr, i, s) in enumerate(text_nodes, 1):
            text = s[1:]
            kind = classify(path, arr, i, s, identifiers)
            kind_count[kind] += 1
            kind_chars[kind] += len(text)
            if text not in uniq[kind]:
                uniq[kind].add(text)
                uniq_chars[kind] += len(text)
            seen_all.add(text)
            out.write(json.dumps({"id": n, "path": render_path(path), "text": text,
                                  "kind": kind}, ensure_ascii=False) + "\n")

    # 控制/变量/结构串：除文本节点以外的全部字符串（含 dict 的 key 与 value）
    ctrl_count = 0
    ctrl_keys = 0
    ctrl_distinct = collections.Counter()
    with open(ctrl_path, "w", encoding="utf-8", newline="\n") as out:
        out.write("# ink 控制/变量/结构串（非文本节点），每行 `<json 转义串>\\t# <JSON 路径>`，\n")
        out.write("# 路径后缀 ` (key)` 表示该串是 dict 的键；来源：%s\n" % os.path.basename(a.ink))
        for path, node, is_key in walk(doc):
            if isinstance(node, str) and not is_text_node(node):
                out.write(json.dumps(node, ensure_ascii=False) + "\t# " + render_path(path)
                          + (" (key)" if is_key else "") + "\n")
                ctrl_count += 1
                ctrl_keys += is_key
                ctrl_distinct[node] += 1

    total_chars = sum(kind_chars.values())
    stats = {
        "source": a.ink,
        "ink_version": doc.get("inkVersion"),
        "json_bytes": len(raw_text.encode("utf-8")),
        "text_nodes": len(text_nodes),
        "text_chars": total_chars,
        "kinds": {k: {"nodes": kind_count[k], "chars": kind_chars[k],
                      "unique_nodes": len(uniq[k]), "unique_chars": uniq_chars[k]}
                  for k in kind_order},
        "unique_all_nodes": len(seen_all),
        "unique_all_chars": sum(len(t) for t in seen_all),
        "control_strings": ctrl_count,
        "control_strings_dict_keys": ctrl_keys,
        "control_strings_distinct": len(ctrl_distinct),
        "control_strings_top": ctrl_distinct.most_common(20),
        "identifier_values": len(identifiers),
        "outputs": {"jsonl": os.path.relpath(jsonl_path).replace("\\", "/"),
                    "control": os.path.relpath(ctrl_path).replace("\\", "/")},
    }
    stats_path = os.path.join(a.out_dir, "_corpus_stats.json")
    with open(stats_path, "w", encoding="utf-8", newline="\n") as fh:
        json.dump(stats, fh, ensure_ascii=False, indent=2)

    print(json.dumps({k: v for k, v in stats.items() if k != "control_strings_top"},
                     ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())