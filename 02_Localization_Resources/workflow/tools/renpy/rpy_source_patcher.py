#!/usr/bin/env python3
"""由位置清单生成隔离的 Ren'Py 源码补丁；默认仅预演。"""
from __future__ import annotations

import argparse
import ast
from collections import defaultdict
from contextlib import ExitStack
import glob
import json
from pathlib import Path
import re
import sys
import tempfile

if __package__:
    from .rpy_embedded_scan import lex, scan_tree, write_json
    from .rpy_patch_gate import EnumBranches, format_errors
else:
    from rpy_embedded_scan import lex, scan_tree, write_json
    from rpy_patch_gate import EnumBranches, format_errors


def _unique_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"JSON 键重复: {key}")
        result[key] = value
    return result


def _load(path):
    text = path.read_text(encoding="utf-8")
    return json.loads(text.lstrip("\ufeff"), object_pairs_hook=_unique_object)


def load_decisions(path: Path | None) -> dict[str, str]:
    decisions = {} if path is None else _load(path)
    if not isinstance(decisions, dict):
        raise ValueError("裁决表应为 {id: decision} 对象")
    for key, entry in decisions.items():
        decision = entry.get("decision") if isinstance(entry, dict) else entry
        if decision not in ("KEEP_EN", "SAFE_DISPLAY", "MUST_PAIR"):
            raise ValueError(f"{key}: 无效裁决 {decision!r}")
        decisions[key] = decision
    return decisions


def _translation_paths(groups):
    paths = {}
    for group in groups:
        for pattern in group:
            matches = sorted(glob.glob(pattern, recursive=True)) if glob.has_magic(pattern) else [pattern]
            if not matches:
                raise ValueError(f"未匹配到翻译文件: {pattern}")
            for name in matches:
                paths[Path(name).resolve()] = None
    return paths


def _translations(paths):
    result = {}
    for path in paths:
        data = _load(path)
        if isinstance(data, dict):
            rows = ({"key": k, "translation": v} for k, v in data.items())
        elif isinstance(data, list):
            rows = data
        else:
            raise ValueError(f"{path}: 需要 ParaTranz 数组或翻译字典")
        for row in rows:
            key = row["key"]
            value = row["translation"]
            original = row["original"] if isinstance(data, list) else None
            if not isinstance(key, str) or not key or not isinstance(value, str):
                raise ValueError(f"{path}: key 和 translation 必须是字符串")
            if isinstance(data, list) and not isinstance(original, str):
                raise ValueError(f"{path}: {key} 缺少有效 original")
            if key in result:
                raise ValueError(f"译文重复认领: {key}")
            result[key] = (original, value)
    return result


def _source_path(root, name):
    part = Path(name)
    if (part.anchor or ':' in name or '\\' in name or '..' in part.parts
            or part.as_posix() != name or part.suffix.lower() != '.rpy'
            or part.parts[0].lower() == 'tl'):
        raise ValueError(f"非法源码相对路径: {name}")
    path = root / part
    if path.resolve() != path:
        raise ValueError(f"源码或补丁路径重定向: {name}")
    return path


def _identity(item):
    return item["file"], item["construct"], item["var_name"], item["original"]


def _span(item):
    return item["start_offset"], item["end_offset"]


def _locate(item, by_span, by_line):
    identity = _identity(item)
    hit = by_span.get((item["file"], *_span(item)))
    if hit is not None and _identity(hit) == identity:
        return hit
    line = item["line"]
    hits = [candidate for n in range(line - 2, line + 3)
            for candidate in by_line.get((identity, n), ())]
    if len(hits) != 1:
        raise ValueError(f"原偏移失效，±2 行同构造、变量及原文命中 {len(hits)} 处")
    return hits[0]


def _site_key(site):
    return site["file"], site["op"], site["ordinal"]


def _targets(old, current, decision, operations, branches):
    risk = current["risk"]
    if old["risk"] != risk:
        raise ValueError("源码风险已变化，请重新扫描并裁决")
    if risk == "SKIP_CODE" or old["covered_by_tl"]:
        raise ValueError("不可回填代码或已由 tl 覆盖的条目")
    if risk == "RISK_LOGIC_KEY" and decision not in ("SAFE_DISPLAY", "MUST_PAIR"):
        raise ValueError("RISK_LOGIC_KEY 未裁决")
    yield current["file"], current
    previous = old["compare_sites"]
    live = {_site_key(s): s for s in current["compare_sites"]}
    if (len(previous) != len(live) or {_site_key(s) for s in previous} != live.keys()
            or bool(live) != (risk == "RISK_LOGIC_KEY")):
        raise ValueError("比较点增删或顺序变化，请重新扫描并裁决")
    if decision == "MUST_PAIR" and not previous:
        raise ValueError("MUST_PAIR 缺少比较点")
    paired = False
    for site in previous:
        key = _site_key(site)
        op = operations[key]
        where = f"{site['file']}:{site['line']} ({site['op']})"
        literals = op["literals"]
        if (live[key]["via"] != site["via"] or site["snippet"] != op["snippet"]
                or abs(site["line"] - op["line"]) > 2
                or len(site["literals"]) != len(literals)):
            raise ValueError(f"比较点有变动: {where}")
        matched = False
        for before, now in zip(site["literals"], literals):
            if (before["original"] != now["original"] or
                    (_span(before) != _span(now) and abs(before["line"] - now["line"]) > 2)):
                raise ValueError(f"比较字面量已变化: {where}")
            if decision == "MUST_PAIR" and now["original"] == old["original"]:
                matched = paired = True
                yield op["file"], now
        if decision == "MUST_PAIR" and not matched and not branches.other(old, site, op):
            raise ValueError(f"MUST_PAIR 无相同字面量可配对: {where}")
    if decision == "MUST_PAIR" and not paired:
        raise ValueError("MUST_PAIR 没有与原值配对的比较点")


_EOL = re.compile(r"\r\r\n|\r\n|\n|\r")
_BYTE_EOL = re.compile(_EOL.pattern.encode("ascii"))
_ESCAPES = {"\\": "\\\\", "\n": "\\n", "\r": "\\r", "\t": "\\t", "\0": "\\x00"}


def _expressions(text):
    try:
        tree = ast.parse(_EOL.sub("\n", text), mode="eval")
    except SyntaxError as exc:
        raise ValueError(f"无法安全解析 f 字符串: {exc.msg}") from exc
    return [ast.dump(node) for node in ast.walk(tree) if isinstance(node, ast.FormattedValue)]


def _check_literal(data, expected, message):
    tokens = lex(data)
    if (len(tokens) != 1 or tokens[0].kind != 'string' or tokens[0].end != len(data)
            or tokens[0].value != expected):
        raise ValueError(message)
    return tokens[0].text


def _encode(source, literal, value):
    start, end = _span(literal)
    old = _check_literal(source[start:end], literal["original"], "当前源码偏移与扫描值不一致")
    quote = literal["quote"]
    prefix = literal["prefix"]
    raw = 'r' in prefix.lower()
    if 'b' in prefix.lower() and not value.isascii():
        raise ValueError("字节串不能直接写入非 ASCII 译文")
    if raw and len(quote) == 1 and ('\n' in value or '\r' in value):
        raise ValueError("单行原始字符串无法容纳换行")
    if len(quote) == 3 and '\n' in value:
        endings = _EOL.findall(old)
        if not endings:
            match = _BYTE_EOL.search(source, end) or _BYTE_EOL.search(source)
            endings = [match.group().decode('ascii') if match else '\n']
        breaks = iter(endings)
    parts = []
    for c in value:
        if c == '\n' and len(quote) == 3:
            parts.append(next(breaks, endings[-1]))
        elif raw:
            parts.append(c)
        elif c == quote[0]:
            parts.append('\\' + c)
        else:
            parts.append(_ESCAPES.get(c, c))
    text = prefix + quote + ''.join(parts) + quote
    if 'f' in prefix.lower() and _expressions(old) != _expressions(text):
        raise ValueError("f 字符串表达式发生变化")
    encoded = text.encode("utf-8")
    _check_literal(encoded, value, "无法保留原引号及前缀无损表示译文")
    return encoded


def _error(report, message, key='', item=None):
    item = item or {}
    report["errors"].append({"id": key, "file": item.get("file", ""),
                             "line": item.get("line", 0), "message": str(message)})
    report["error_count"] += 1


def _plan(args, root, paths, report):
    positions = _load(args.positions)
    if positions["schema_version"] != 1:
        raise ValueError("不支持的 positions schema_version")
    items = {}
    for item in positions["items"]:
        key = item["id"]
        if not isinstance(key, str) or not key:
            raise ValueError("无效的位置 id")
        if key in items:
            raise ValueError(f"位置 id 重复: {key}")
        items[key] = item
    decisions = load_decisions(args.decisions)
    for key in decisions.keys() - items.keys():
        _error(report, "裁决 id 不在位置清单中", key)
    translations = _translations(paths)
    operations = {}
    scanned = scan_tree(root, excludes=positions.get("exclude_globs", ()), operations=operations)
    paired = {(items[key]["var_name"], items[key]["original"]) for key, choice in decisions.items()
              if choice == "MUST_PAIR" and key in items and items[key]["var_name"]}
    assignment_counts = defaultdict(int)
    by_span = {}
    by_line = defaultdict(list)
    for candidate in scanned["items"]:
        pair = candidate["var_name"], candidate["original"]
        if pair in paired:
            assignment_counts[pair] += 1
        by_span[(candidate["file"], *_span(candidate))] = candidate
        by_line[_identity(candidate), candidate["line"]].append(candidate)

    # 即使 KEEP_EN 未出现在译文文件中，也不能通过另一条的配对操作间接改写它。
    kept = set()
    for key, decision in decisions.items():
        if decision == "KEEP_EN" and key in items:
            item = items[key]
            kept.add((item["file"], *_span(item)))
            for site in item["compare_sites"]:
                for literal in site["literals"]:
                    if literal["original"] == item["original"]:
                        kept.add((site["file"], *_span(literal)))
    branches = EnumBranches(root)
    sources = {}
    claims = defaultdict(list)
    for key, (expected, value) in translations.items():
        item = items.get(key)
        try:
            if item is None:
                raise ValueError("译文 id 不在位置清单中")
            if expected is not None and expected != item["original"]:
                raise ValueError("ParaTranz original 与位置清单不一致")
            decision = decisions.get(key)
            if decision == "KEEP_EN" or not value or value == item["original"]:
                report["skipped"] += 1
                continue
            hit = _locate(item, by_span, by_line)
            # 相同变量有多个同值赋值点时，逐条同步会只改一侧或争用同一比较点。
            if decision == "MUST_PAIR" and assignment_counts.get((item["var_name"], item["original"]), 0) > 1:
                raise ValueError("MUST_PAIR 同一变量存在多个同值赋值点，不能单独回填")
            issues = format_errors(item["original"], value)
            if issues:
                raise ValueError("；".join(issues))
            # 到所有站点都通过后才登记该条，部分模式也不能拆开 MUST_PAIR。
            changes = {}
            if (item["file"], *_span(item)) in kept:
                raise ValueError("位置与 KEEP_EN 冲突")
            if decision == 'MUST_PAIR' and any(
                (site["file"], *_span(lit)) in kept for site in item["compare_sites"]
                for lit in site["literals"] if lit["original"] == item["original"]
            ):
                raise ValueError("配对位置与 KEEP_EN 冲突")
            for name, token in _targets(item, hit, decision, operations, branches):
                if name not in sources:
                    sources[name] = _source_path(root, name).read_bytes()
                span = (name, *_span(token))
                if span not in changes:
                    changes[span] = _encode(sources[name], token, value)
            for (name, start, end), replacement in changes.items():
                claims[name].append((start, end, key, replacement))
        except (ValueError, OSError, KeyError, TypeError) as exc:
            _error(report, exc, key, item)

    rejected = set()
    for name, changes in claims.items():
        changes.sort()
        farthest = -1
        owner = None
        for start, end, key, _ in changes:
            if start < farthest:
                rejected.update((key, owner))
            if end > farthest:
                farthest, owner = end, key
    for key in sorted(rejected):
        _error(report, "字节区间重叠或跨条冲突认领", key, items[key])
    files = {}
    for name, changes in claims.items():
        accepted = [edit for edit in changes if edit[2] not in rejected]
        if accepted:
            files[name] = (sources[name], accepted)
            report["replacements"] += len(accepted)
    report["files"] = sorted(files)
    return files


def _publish(out, files, report_path, report):
    # 在同一文件系统预写，全部就绪后才逐个发布；发布失败时还原先前版本。
    pending = []
    with ExitStack() as cleanup, ExitStack() as rollback:
        folders = {}

        def stage(path):
            if path.exists() and not path.is_file():
                raise ValueError(f"输出不是普通文件: {path}")
            parent = path.parent
            if parent not in folders:
                parent.mkdir(parents=True, exist_ok=True)
                folders[parent] = Path(cleanup.enter_context(tempfile.TemporaryDirectory(dir=parent)))
            temp = folders[parent] / str(len(pending))
            pending.append((temp, path))
            return temp

        for name, (source, edits) in files.items():
            dest = _source_path(out, name)
            with stage(dest).open('wb') as stream:
                offset = 0
                data = memoryview(source)
                for start, end, _, replacement in edits:
                    stream.write(data[offset:start])
                    stream.write(replacement)
                    offset = end
                stream.write(data[offset:])
        if report_path is not None:
            write_json(stage(report_path), report)
        for temp, dest in pending:
            if dest.exists():
                backup = temp.with_suffix('.bak')
                dest.replace(backup)
                rollback.callback(backup.replace, dest)
            else:
                rollback.callback(dest.unlink, missing_ok=True)
            temp.replace(dest)
        rollback.pop_all()


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--game-dir', type=Path, required=True)
    parser.add_argument('--positions', type=Path, required=True)
    parser.add_argument('--translations', nargs='+', action='append', required=True)
    parser.add_argument('--decisions', type=Path)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument('--dry-run', action='store_true', help='预演，不输出补丁（默认）')
    mode.add_argument('--apply', action='store_true')
    parser.add_argument('--out-dir', type=Path)
    parser.add_argument('--allow-partial', action='store_true')
    parser.add_argument('--report', type=Path)
    args = parser.parse_args(argv)
    report = {"dry_run": not args.apply, "error_count": 0, "errors": [],
              "skipped": 0, "replacements": 0, "files": [], "written": []}
    report_path = None
    try:
        root = args.game_dir.resolve()
        paths = _translation_paths(args.translations)
        if args.report is not None:
            path = args.report.resolve()
            inputs = {args.positions.resolve(), *paths}
            if args.decisions:
                inputs.add(args.decisions.resolve())
            if (path == root or root in path.parents or path in inputs
                    or path.suffix.lower() in ('.rpy', '.rpyc') or args.report.is_symlink()):
                raise ValueError("报告不能指向源码、输入文件或重定向文件")
            report_path = path
        if not root.is_dir():
            raise ValueError("--game-dir 必须是源码目录")
        if args.apply and not args.out_dir:
            raise ValueError("--apply 必须指定 --out-dir")
        out = args.out_dir.resolve() if args.out_dir else None
        if out and (out == root or root in out.parents or out in root.parents
                    or (out.exists() and not out.is_dir())):
            raise ValueError("输出目录必须与源码树隔离")
        planned = _plan(args, root, paths, report)
        files = planned if args.apply and (not report["errors"] or args.allow_partial) else {}
        report["written"] = sorted(files)
        _publish(out, files, report_path, report)
    except (ValueError, KeyError, TypeError, OSError, RuntimeError) as exc:
        _error(report, exc)
        report["written"] = []
        if report_path is not None:
            try:
                _publish(None, {}, report_path, report)
            except (OSError, ValueError) as report_error:
                _error(report, report_error)
    print(f"{'回填' if args.apply else '预演'}：计划替换 {report['replacements']} 处，"
          f"写入 {len(report['written'])} 个文件，跳过 {report['skipped']} 条，错误 {report['error_count']} 项")
    for issue in report["errors"][:10]:
        print(f"{issue['file']}:{issue['line']} {issue['id']} {issue['message']}")
    return int(bool(report["errors"]))


if __name__ == '__main__':
    sys.stdout.reconfigure(encoding='utf-8')
    sys.stderr.reconfigure(encoding='utf-8')
    raise SystemExit(main())
