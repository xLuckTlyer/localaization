#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Ren'Py 补丁全树静态闸门。仅 --report 写文件；--fail-on-error 用于打包前拦截。"""
from __future__ import annotations

import argparse
import json
import re
import sys
import unicodedata
from collections import Counter, defaultdict
from pathlib import Path

if __package__:
    from .rpy_embedded_scan import _name, _operations, _split, _statements, lex, scan_tree, write_json
else:
    from rpy_embedded_scan import _name, _operations, _split, _statements, lex, scan_tree, write_json


# {{、[[、%% 必须先于单字符起始符消费。百分号后的普通空格（如 50% off）不是占位符。
_MARKER = re.compile(
    r"\[\[|\{\{|%%|\[|\{|%(?:\([^)]+\))?[-+0#]*(?:\d+|\*)?(?:\.(?:\d+|\*))?[hlL]?[diouxXeEfFgGcrsa]"
)
_CONTROLS = {"w", "p", "nw", "fast", "clear", "space", "vspace", "image", "done"}
_HAN = re.compile(r"[\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff\U00020000-\U000323af]")
_APOSTROPHE = re.compile("['’]")
_CONTRACTION_STEM = re.compile(r"\b(?:aren|can|couldn|didn|doesn|don|hadn|hasn|haven|isn|mustn|shouldn|wasn|weren|wouldn)$", re.I)


def _interpolation_end(text, pos):
    """从开括号之后定位对应的 ]；索引表达式可有嵌套括号和引号。"""
    depth = 1
    quote = None
    while pos < len(text):
        ch = text[pos]
        pos += 1
        if quote:
            if ch == "\\":
                pos += 1
            elif ch == quote:
                quote = None
        elif ch in "'\"":
            quote = ch
        elif ch == "[":
            depth += 1
        elif ch == "]":
            depth -= 1
            if not depth:
                return pos
    return -1


def _markup(text):
    """保留完整标记（含插值转换、格式、标签参数）及重数；另取可见文本供预警。"""
    marks = Counter()
    stack = []
    errors = []
    visible = []
    pos = 0
    while True:
        match = _MARKER.search(text, pos)
        if not match:
            visible.append(text[pos:])
            break
        start = match.start()
        visible.append(text[pos:start])
        pos = match.end()
        token = match.group()
        if token in ("[[", "{{", "%%"):
            visible.append(token[0])
            continue
        if token == "[":
            pos = _interpolation_end(text, pos)
            if pos < 0:
                errors.append("插值缺少 ]")
                break
            token = text[start:pos]
            if not token[1:-1].strip():
                errors.append("空插值 []")
        elif token == "{":
            end = text.find("}", pos)
            if end < 0:
                errors.append("标签缺少 }")
                break
            body = text[pos:end]
            pos = end + 1
            token = text[start:pos]
            name = body.partition("=")[0]
            if not body or "{" in body:
                errors.append(f"标签损坏：{token}")
            elif body.startswith("/"):
                if not stack or stack.pop() != body[1:]:
                    errors.append(f"闭合顺序错误：{token}")
            elif name not in _CONTROLS and not name.startswith("#"):
                stack.append(name)
        marks[token] += 1
    if stack:
        errors.append("标签未闭合：" + ", ".join("{" + name + "}" for name in stack))
    return marks, errors, "".join(visible)


def _compare_format(old, new):
    before, old_errors, _ = _markup(old)
    after, errors, plain = _markup(new)
    errors.extend("原文：" + issue for issue in old_errors)
    if before != after:
        for label, diff in (("缺少", before - after), ("新增", after - before)):
            if diff:
                errors.append(label + "标记：" + ", ".join(f"{key} × {n}" for key, n in diff.items()))
    return errors, plain


def format_errors(old: str, new: str) -> list[str]:
    """与源文件回填器共用的插值、标签、百分号占位符检查。"""
    return _compare_format(old, new)[0]


def _issue(code, file, line, message):
    return {"code": code, "file": file, "line": line, "message": message}


def _source_index(root):
    # 不把原版 tl 下的 old 自身当作源码存在的证据。
    values = set()
    prefixes = set()
    for path in root.rglob("*"):
        if path.suffix.lower() != ".rpy" or path.relative_to(root).parts[0].lower() == "tl" or not path.is_file():
            continue
        for token in lex(path.read_bytes()):
            if token.kind == "string":
                values.add(token.value)
                apostrophe = _APOSTROPHE.search(token.value)
                if apostrophe:
                    prefixes.add(token.value[:apostrophe.start()])
    return values, prefixes


def _check_old(file, token, source, warnings):
    old = token.value
    missing = source is not None and old not in source[0]
    if missing:
        warnings.append(_issue("missing_source", file, token.line, f"源码未找到 old：{old[:80]!r}"))
    if ((missing and old and old in source[1]) or old.rstrip().endswith(("'", "’"))
            or (source is None and _CONTRACTION_STEM.search(old.rstrip()))):
        warnings.append(_issue("truncated", file, token.line, f"old 疑似在首个撇号处截断：{old[:80]!r}"))


def _check_new(file, old, token, errors, warnings):
    problems, text = _compare_format(old, token.value)
    if problems:
        errors.append(_issue("format", file, token.line, "；".join(problems)))
    letters = latin = 0
    for ch in text:
        if ch.isalpha():
            letters += 1
            if ch.isascii() or unicodedata.name(ch, "").startswith("LATIN "):
                latin += 1
    if latin >= 5 and latin * 2 >= letters:
        warnings.append(_issue("half_translated", file, token.line, f"译文疑似半译：拉丁字母 {latin}/{letters}"))
    if len(old) >= 80 and len(_HAN.findall(text)) < 10:
        warnings.append(_issue("truncated", file, token.line, f"原文 {len(old)} 字符，译文不足 10 个汉字"))


def _lines(tokens):
    # 仅按词法换行切分，三引号及字符串内的换行、# 都已经由 lex 处理。
    line = []
    for token in tokens:
        if token.kind == "newline":
            if line:
                yield line
                line = []
        else:
            line.append(token)
    if line:
        yield line


def _check_script(file, tokens, source, locations, errors, warnings):
    language = None
    old = None
    for row in _lines(tokens):
        first = row[0]
        for index, token in enumerate(row):
            if token.text != "substitute":
                continue
            value = index + 1
            if value < len(row) and row[value].text == "=":
                value += 1
            if value < len(row) and row[value].text == "False":
                warnings.append(_issue("substitute_false", file, token.line, "substitute False：请核查屏幕和历史记录插值"))
        if language is not None and first.col <= indent:
            if old is not None:
                errors.append(_issue("format", file, old.line, "old 缺少对应的 new"))
                old = None
            language = None
        if first.text == "translate" and len(row) >= 4 and row[2].text == "strings" and row[3].text == ":":
            # 引擎按声明语言建表；同一语言也可能散布在 tl 以外的脚本中。
            language = row[1].text
            indent = first.col
            continue
        if language is None or first.text not in ("old", "new"):
            continue
        if len(row) != 2 or row[1].kind != "string":
            errors.append(_issue("format", file, first.line, f"{first.text} 不是完整字符串"))
            continue
        if first.text == "old":
            if old is not None:
                errors.append(_issue("format", file, old.line, "old 缺少对应的 new"))
            old = row[1]
            locations[language, old.value].append((file, old.line))
            _check_old(file, old, source, warnings)
        elif old is None:
            errors.append(_issue("format", file, first.line, "new 缺少对应的 old"))
        else:
            _check_new(file, old.value, row[1], errors, warnings)
            old = None
    if old is not None:
        errors.append(_issue("format", file, old.line, "old 缺少对应的 new"))


def _plain_name(tokens):
    while len(tokens) == 1 and tokens[0].text == "(":
        tokens = tokens[0].children
    return _name(tokens) if len(tokens) % 2 else ""


def _enum_literals(tokens, op):
    """只接受静态字符串和扁平枚举；拒绝调用、下标、混合变量及动态 f 串。"""
    if op == "match":
        parts = _split(tokens, "|")
    elif op in ("in", "not in") and len(tokens) == 1 and tokens[0].text in ("[", "(", "{"):
        parts = _split(tokens[0].children)
    else:
        parts = (tokens,)
    offsets = []
    for part in parts:
        if len(part) != 1 or part[0].kind != "string" or "f" in part[0].prefix.lower():
            return ()
        offsets.append(part[0].start)
    return tuple(offsets)


def _enum_sites(path):
    # 扫描结果只列出字符串，不能从中推断表达式中没有其他变量。
    # 用原词法器恢复操作数；case 的主语来自上层 match，不在 case 片段里。
    subjects = []
    for row in _statements(lex(path.read_bytes())):
        first = row[0]
        while subjects and first.col <= subjects[-1][0]:
            subjects.pop()
        if first.text == "match" and row[-1].text == ":":
            subjects.append((first.col, _plain_name(row[1:-1])))
        elif first.text == "case" and subjects:
            pattern = next(_split(row[1:], ":"), [])
            offsets = _enum_literals(pattern, "match")
            if offsets:
                yield first.line, "match", subjects[-1][1], offsets
        for anchor, op, operands in _operations(row):
            if op not in ("==", "!=", "in", "not in"):
                continue
            left, right = operands
            name = _plain_name(left)
            if not name:
                name, right = _plain_name(right), left
            offsets = _enum_literals(right, op)
            if name and offsets:
                yield anchor.line, op, name, offsets


class EnumBranches:
    """回填和闸门共用；仅在需要跳过他值分支时按文件加载一次。"""
    def __init__(self, root):
        self.root = root
        self.sites = {}

    def other(self, item, site, current):
        literals = site["literals"]
        if (site["via"] != "variable" or not item["var_name"] or not literals
                or site["op"] not in ("==", "!=", "in", "not in", "match")
                or any(a["original"] == item["original"] or a["original"] != b["original"]
                       for a, b in zip(literals, current["literals"]))):
            return False
        file = current["file"]
        if file not in self.sites:
            self.sites[file] = set(_enum_sites(self.root / file))
        offsets = tuple(lit["start_offset"] for lit in current["literals"])
        return (current["line"], current["op"], item["var_name"], offsets) in self.sites[file]


def _assignment(item):
    return item["file"], item["construct"], item["var_name"], item["ordinal"]


def _operation(site):
    return site["file"], site["op"], site["ordinal"]


def _check_pair(item, target, operations, branches, errors):
    def reject(where, reason):
        errors.append(_issue("must_pair", where["file"], where["line"], f"MUST_PAIR {item['id']}：{reason}"))

    if target is None:
        reject(item, "赋值点缺失")
        return
    if not item["compare_sites"]:
        reject(item, "未记录比较点")
        return
    expected = target["original"]
    original = item["original"]
    linked = {_operation(s) for s in target["compare_sites"] if s["via"] in ("variable", "both")}
    recorded = {_operation(s) for s in item["compare_sites"]}
    if original != expected:
        for key in sorted(linked - recorded):
            site = operations[key]
            if any(value["original"] == original for value in site["literals"]):
                reject(site, "目标树新增的比较点仍引用原值")
    paired = False
    for site in item["compare_sites"]:
        key = _operation(site)
        current = operations.get(key)
        if current is None or (site["via"] in ("variable", "both") and key not in linked):
            reject(site, f"比较点 {site['op']} 缺失或不再关联原变量")
            continue
        # 用原比较式内的序号对应多值列表，不能用“存在某个同值”掩盖漏改。
        indices = [i for i, value in enumerate(site["literals"]) if value["original"] == original]
        literals = current["literals"]
        if len(literals) != len(site["literals"]):
            reject(current, "比较字面量缺失、数量改变或无法配对")
            continue
        if not indices:
            if not branches.other(item, site, current):
                reject(current, "比较点无法确认为其他静态枚举分支")
            continue
        paired = True
        for i in indices:
            actual = literals[i]["original"]
            if actual != expected:
                reject(current, f"赋值 {expected!r} 与比较值 {actual!r} 不一致")
    if not paired:
        reject(item, "没有与原值配对的比较点")


def _check_pairs(stage, positions, decisions, errors):
    required = {key for key, decision in decisions.items() if decision == "MUST_PAIR"}
    if not required:
        return
    if positions["schema_version"] != 1:
        raise ValueError("positions.schema_version 必须为 1")
    items = positions["items"]
    groups = {(item["var_name"], item["original"]) for item in items
              if item["id"] in required and item["var_name"]}
    operations = {}
    staged = scan_tree(stage, excludes=positions.get("exclude_globs", ()), operations=operations)
    branches = EnumBranches(stage)
    assignments = {_assignment(item): item for item in staged["items"]}
    for item in items:
        if item["id"] in required:
            required.remove(item["id"])
        elif (item["var_name"], item["original"]) not in groups:
            continue
        _check_pair(item, assignments.get(_assignment(item)), operations, branches, errors)
    for key in sorted(required):
        errors.append(_issue("must_pair", "positions.json", 0, f"MUST_PAIR {key}：原位点缺失"))


def _audit(stage, orig, positions, decisions):
    errors = []
    warnings = []
    locations = defaultdict(list)
    source = _source_index(orig) if orig else None
    files = 0
    for path in sorted(stage.rglob("*")):
        suffix = path.suffix.lower()
        if suffix not in (".rpy", ".rpyc") or not path.is_file():
            continue
        file = path.relative_to(stage).as_posix()
        if suffix == ".rpyc":
            errors.append(_issue("rpyc", file, 0, "存在编译缓存 .rpyc"))
            continue
        files += 1
        _check_script(file, lex(path.read_bytes()), source, locations, errors, warnings)
    for (language, old), sites in locations.items():
        if len(sites) > 1:
            detail = ", ".join(f"{file}:{line}" for file, line in sites)
            errors.append(_issue("duplicate_old", *sites[0], f"{language} 重复 old {old!r}：{detail}"))
    if positions:
        try:
            _check_pairs(stage, json.loads(positions.read_text(encoding="utf-8-sig")), decisions, errors)
        except (KeyError, TypeError, ValueError) as exc:
            errors.append(_issue("must_pair", positions.name, 0, f"无法核对 MUST_PAIR：{exc}"))
    return {"rpy_files": files, "error_count": len(errors), "errors": errors,
            "warning_count": len(warnings), "warnings": warnings}


def main(argv=None) -> int:
    if __package__:
        from .rpy_source_patcher import load_decisions
    else:
        from rpy_source_patcher import load_decisions

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--stage", type=Path, required=True, help="待打包的 game 目录")
    parser.add_argument("--orig-game-dir", type=Path, help="只读原版 game 目录，核对 old")
    parser.add_argument("--positions", type=Path, help="扫描器生成的位点 JSON")
    parser.add_argument("--decisions", type=Path, help="配合 --positions 核对 MUST_PAIR")
    parser.add_argument("--report", type=Path, help="输出完整 JSON 报告")
    parser.add_argument("--fail-on-error", action="store_true", help="发现错误返回 1")
    args = parser.parse_args(argv)
    if bool(args.positions) != bool(args.decisions):
        parser.error("--positions 与 --decisions 需要同时指定")
    for root in (args.stage, args.orig_game_dir):
        if root and not root.is_dir():
            parser.error(f"不是目录：{root}")
    try:
        decisions = load_decisions(args.decisions)
        report = _audit(args.stage, args.orig_game_dir, args.positions, decisions)
        if args.report:
            out = args.report.resolve()
            if out.suffix.lower() in (".rpy", ".rpyc") or any(
                path and path.resolve() == out for path in (args.positions, args.decisions)
            ):
                parser.error("--report 不能覆盖脚本或输入 JSON")
            write_json(args.report, report)
    except (OSError, ValueError, SyntaxError) as exc:
        print(f"[gate] 读取或写入失败：{exc}", file=sys.stderr)
        return 2
    print(f"[gate] 扫描 {report['rpy_files']} 个脚本，错误 {report['error_count']}，警告 {report['warning_count']}")
    for label, issues in (("ERROR", report["errors"]), ("WARN", report["warnings"])):
        for issue in issues[:8]:
            print(f"[{label}] {issue['code']} {issue['file']}:{issue['line']} {issue['message']}")
    return int(args.fail_on_error and report["error_count"] > 0)


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    sys.stderr.reconfigure(encoding="utf-8")
    raise SystemExit(main())
