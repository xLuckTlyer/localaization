#!/usr/bin/env python3
"""扫描 Ren'Py 源码中的嵌入式文案，并为每处文案建立全树逻辑引用表。"""
from __future__ import annotations

import argparse
from collections import Counter, defaultdict
from fnmatch import fnmatchcase
import hashlib
import json
import os
from pathlib import Path
import re
import sys
from typing import NamedTuple


class Token(NamedTuple):
    kind: str
    text: str
    line: int
    col: int
    start: int
    end: int
    value: str = ''
    quote: str = ''
    prefix: str = ''


_EOL = re.compile(r'\r\r\n|\r\n?|\n')
_QUOTES = ('"""', "'''", '"', "'")
_OPEN = re.compile(r'[rufb]*(?:"""|\'\'\'|"|\')', re.I)
_CLOSE = {q: re.compile(r'\\(?:\r\r\n|\r\n|[\s\S])|' + q) for q in _QUOTES}
_WORD = re.compile(r'(?P<space>[^\S\r\n]+)|(?P<comment>#[^\r\n]*)|'
                   r'(?P<newline>\r\r\n|\r\n?|\n)|(?P<join>\\(?:\r\r\n|\r\n?|\n))|'
                   r'(?P<name>[^\W\d]\w*)|(?P<number>\d\w*)|'
                   r'(?P<op>==|!=|<=|>=|:=|[-+*/%&|^]=|.)')
_ESCAPE = re.compile(r'\\(x[\da-fA-F]{2}|u[\da-fA-F]{4}|U[\da-fA-F]{8}|[0-7]{1,3}|[\s\S])')
_ESCAPES = {'n': '\n', 't': '\t', 'r': '\r', 'a': '\a', 'b': '\b', 'f': '\f', 'v': '\v',
            ' ': ' ', '\n': '', '"': '"', "'": "'", '\\': '\\'}


def _unescape(m):
    code = m[1]
    if code[0] in 'xuU' and len(code) > 1:
        return chr(int(code[1:], 16))
    if code[0] in '01234567':
        return chr(int(code, 8))
    return _ESCAPES.get(code, m[0])


def lex(data: bytes) -> list[Token]:
    """字符列从 1 起；跨度是原始 UTF-8 字节区间，含前缀、定界符，不含 BOM。"""
    source = data.decode('utf-8')
    pos, offset = (1, 3) if source.startswith('\ufeff') else (0, 0)
    line = col = 1
    tokens = []
    while pos < len(source):
        prefix = quote = value = ''
        opening = _OPEN.match(source, pos)
        if opening:
            kind = 'string'
            quote = next(q for q in _QUOTES if opening[0].endswith(q))
            prefix = opening[0][:-len(quote)]
            # 定界符匹配器先消费转义对；正文内的换行和 # 都不会返回外层词法器。
            for close in _CLOSE[quote].finditer(source, opening.end()):
                if close[0] == quote:
                    break
            else:
                raise ValueError(f'{line}:{col}: 字符串未闭合 ({quote})')
            end = close.end()
            value = _EOL.sub('\n', source[opening.end():close.start()])
            if 'r' not in prefix.lower():
                value = _ESCAPE.sub(_unescape, value)
        else:
            match = _WORD.match(source, pos)
            kind = match.lastgroup
            end = match.end()
        text = source[pos:end]
        stop = offset + (len(text) if text.isascii() else len(text.encode('utf-8')))
        if kind not in ('space', 'comment', 'join'):
            tokens.append(Token(kind, text, line, col, offset, stop, value, quote, prefix))
        if kind in ('newline', 'join'):
            line, col = line + 1, 1
        elif kind == 'string' and ('\n' in text or '\r' in text):
            for newline in _EOL.finditer(text):
                line += 1
                col = len(text) - newline.end() + 1
        else:
            col += end - pos
        pos, offset = end, stop
    return tokens


class _Group(NamedTuple):
    """只在语法层折叠括号。组的 text 为左括号；保留开、闭位置供定位。"""
    text: str
    line: int
    col: int
    start: int
    end: int
    children: list
    kind: str = 'group'


_CLOSE_FOR = {'(': ')', '[': ']', '{': '}'}


def _statements(tokens):
    row, stack = [], []
    for t in tokens:
        if t.kind == 'newline' or t.text == ';':
            if not stack and row:
                yield row
                row = []
        elif t.text in _CLOSE_FOR:
            stack.append((row, t))
            row = []
        elif t.text in (')', ']', '}'):
            if not stack or _CLOSE_FOR[stack[-1][1].text] != t.text:
                raise ValueError(f'{t.line}:{t.col}: 括号不配对')
            parent, left = stack.pop()
            parent.append(_Group(left.text, left.line, left.col, left.start, t.end, row))
            row = parent
        else:
            row.append(t)
    if stack:
        left = stack[-1][1]
        raise ValueError(f'{left.line}:{left.col}: 括号未闭合')
    if row:
        yield row


def _split(row, sep=','):
    first = 0
    for i, t in enumerate(row):
        if t.text == sep:
            yield row[first:i]
            first = i + 1
    if first < len(row):
        yield row[first:]


def _name(row):
    if row and all(t.kind == 'name' if i % 2 == 0 else t.text == '.'
                   for i, t in enumerate(row)):
        return ''.join(t.text for t in row)
    return ''


def _assignment(row, python):
    first = row[0].text
    if first in ('$', 'define', 'default'):
        start, construct = 1, first
    elif python:
        start, construct = 0, 'python'
    else:
        return '', '', []
    for i in range(start, len(row)):
        if row[i].text == '=':
            target = row[start:i]
            # 类型注解和下标不属于左值变量名。
            target = next(_split(target, ':'), [])
            while target and target[-1].text == '[':
                target.pop()
            var = _name(target)
            if var:
                return construct, var, row[i + 1:]
            break
    return '', '', []


def _values(expr, construct):
    """仅走值分支：不把字典键、调用参数名、条件或索引当作赋值文案。"""
    if not expr:
        return
    if any(t.text == ',' for t in expr):
        for part in _split(expr):
            yield from _values(part, 'tuple')
        return
    for i, t in enumerate(expr):
        if t.text == 'if':
            yield from _values(expr[:i], construct)
            for j in range(i + 1, len(expr)):
                if expr[j].text == 'else':
                    yield from _values(expr[j + 1:], construct)
                    break
            return
        if t.text in ('==', '!=', 'in', 'is', 'for'):
            return
    first = expr[0]
    if first.kind == 'string':
        yield first, construct
    elif first.text == '{':
        for entry in _split(first.children):
            for i, t in enumerate(entry):
                if t.text == ':':
                    yield from _values(entry[i + 1:], 'dict')
                    break
    elif first.text in ('[', '('):
        nested = first.children
        if first.text == '[':
            construct = 'list'
        elif any(t.text == ',' for t in nested):
            construct = 'tuple'
        for part in _split(nested):
            yield from _values(part, construct)
    elif first.text in ('_', '__', '_p') and len(expr) > 1 and expr[1].text == '(':
        yield from _values(next(_split(expr[1].children), []), construct)


def _calls(row, containers):
    # 同时处理 return 和一般函数参数内的容器；比较操作数与下标不作为文案。
    containers = containers and not any(t.text in _COMPARE for t in row)
    for i, t in enumerate(row):
        if t.kind != 'group':
            continue
        nested = containers and not _lookup(row, i)
        if t.text == '(':
            for size, name in ((3, 'renpy.notify'), (5, 'renpy.random.choice')):
                if i >= size and _name(row[i - size:i]) == name:
                    arg = next(_split(t.children), [])
                    for token, _ in _values(arg, name):
                        yield token, name
                    nested = False
                    break
            if i and row[i - 1].text in _METHODS:
                nested = False
        if nested and (t.text in ('[', '{') or t.text == '(' and
                       (not i or row[i - 1].text in _BOUNDARY) and any(e.text == ',' for e in t.children)):
            yield from _values([t], 'tuple')
            nested = False
        yield from _calls(t.children, nested)


def _extract(row, python, screen):
    construct, var, expr = _assignment(row, python)
    found = {}
    if expr:
        for t, kind in _values(expr, construct):
            found[t.start] = (t, kind, var)
    if screen and not python:
        for i, token in enumerate(row):
            if token.text in ('text', 'textbutton', 'tooltip') and (not i or token.text == 'tooltip'):
                for t, kind in _values(row[i + 1:i + 3], 'screen.' + token.text):
                    found[t.start] = (t, kind, '')
    for t, kind in _calls(row, (python or bool(construct) or row[0].text == '$') and not expr):
        found[t.start] = (t, kind, var if expr and t.start >= expr[0].start else '')
    for offset in sorted(found):
        yield found[offset]


_COMPARE = {'==', '!=', 'in', 'is'}
_BOUNDARY = _COMPARE | {'if', 'elif', 'while', 'unless', 'else', 'and', 'or', 'not', 'for',
                        'return', 'assert', 'case', 'match', 'lambda', 'yield', 'as',
                        ':', ',', '=', ':=', '<', '>', '<=', '>=', '$'}
_METHODS = {'startswith', 'endswith', 'get', 'match'}


def _lookup(row, i):
    if not i or row[i].text != '[':
        return False
    prev = row[i - 1]
    return prev.kind in ('name', 'string', 'group') and prev.text not in _BOUNDARY


def _refs(expr):
    """比较操作数中的变量与字面量。嵌套查表的键归查表自身，不串到外层。"""
    i = 0
    while i < len(expr):
        t = expr[i]
        if t.kind == 'string':
            yield t
        elif t.kind == 'name':
            start = i
            while i + 2 < len(expr) and expr[i + 1].text == '.' and expr[i + 2].kind == 'name':
                i += 2
            method = i + 1 < len(expr) and expr[i + 1].text == '('
            if not method or i > start:
                yield _name(expr[start:i - 1 if method else i + 1])
        elif t.kind == 'group' and not _lookup(expr, i):
            if t.text == '{':
                for entry in _split(t.children):
                    yield from _refs(next(_split(entry, ':'), []))
            elif not (t.text == '(' and i and expr[i - 1].text in _METHODS):
                yield from _refs(t.children)
        i += 1


def _left(row, i):
    start = i
    while start and row[start - 1].text not in _BOUNDARY:
        start -= 1
    return row[start:i]


def _operations(row):
    for i, t in enumerate(row):
        op = t.text
        if op in _COMPARE:
            start, end = i, i + 1
            if op == 'in' and i and row[i - 1].text == 'not':
                op, start = 'not in', i - 1
            if op == 'is' and end < len(row) and row[end].text == 'not':
                op, end = 'is not', end + 1
            left = _left(row, start)
            # for x in ... 是迭代而不是成员判断。
            before = start - len(left) - 1
            if op == 'in' and before >= 0 and row[before].text == 'for':
                continue
            stop = end
            while stop < len(row) and row[stop].text not in _BOUNDARY:
                stop += 1
            yield row[start], op, (left, row[end:stop])
        elif _lookup(row, i):
            yield t, '[]', (t.children,)
        elif op == '(' and i >= 2 and row[i - 2].text == '.' and row[i - 1].text in _METHODS:
            method = row[i - 1]
            first = next(_split(t.children), [])
            if method.text == 'get':
                # 第二个参数是默认返回值，不是键。
                yield method, '.get', (first,)
            elif method.text == 'match':
                yield method, '.match', (t.children,)
            else:
                yield method, '.' + method.text, (_left(row, i - 2), first)
        elif op == '{':
            for entry in _split(t.children):
                if entry and any(e.text == ':' for e in entry):
                    yield entry[0], 'dict_key', (next(_split(entry, ':')),)
        if t.kind == 'group':
            yield from _operations(t.children)


def _literal(t):
    return dict(original=t.value, start_offset=t.start, end_offset=t.end,
                quote=t.quote, prefix=t.prefix, line=t.line, col=t.col)


class _Index:
    def __init__(self, operations):
        self.operations = operations
        self.sites = []
        self.by_name = defaultdict(set)
        self.by_value = defaultdict(set)

    def add(self, file, anchor, op, operands, snippet, counts):
        number = len(self.sites)
        literals = []
        has_name = False
        for expr in operands:
            for ref in _refs(expr):
                if isinstance(ref, str):
                    has_name = True
                    self.by_name[ref].add(number)
                else:
                    self.by_value[ref.value].add(number)
                    literals.append(_literal(ref))
        ordinal = counts[op]
        counts[op] += 1
        site = dict(file=file, line=anchor.line, snippet=snippet, op=op,
                    ordinal=ordinal, literals=literals)
        self.sites.append(site)
        if self.operations is not None:
            via = 'both' if has_name and literals else 'literal' if literals else 'variable'
            self.operations[file, op, ordinal] = dict(site, via=via)

    def hits(self, item):
        names = self.by_name.get(item['var_name'], set())
        values = self.by_value.get(item['original'], set())
        for n in sorted(names | values):
            via = 'both' if n in names and n in values else 'variable' if n in names else 'literal'
            yield dict(self.sites[n], via=via)


def _scan_file(file, data, index):
    blocks = []
    item_counts, op_counts = Counter(), Counter()
    for row in _statements(lex(data)):
        first = row[0]
        indent = first.col
        while blocks and blocks[-1][0] >= indent:
            blocks.pop()
        python = any(kind == 'python' for _, kind, _ in blocks)
        screen = any(kind == 'screen' for _, kind, _ in blocks)
        for t, construct, var in _extract(row, python, screen):
            ordinal = item_counts[construct, var]
            item_counts[construct, var] += 1
            key = json.dumps([file, construct, var, ordinal, t.value], ensure_ascii=False)
            item_id = 'rpy-' + hashlib.sha256(key.encode('utf-8')).hexdigest()[:24]
            yield dict(_literal(t), id=item_id, file=file, construct=construct,
                       var_name=var, ordinal=ordinal)

        operations = list(_operations(row))
        if first.text == 'case':
            subject = next((s for _, kind, s in reversed(blocks) if kind == 'match'), None)
            pattern = next(_split(row[1:], ':'), [])
            pattern = next(_split(pattern, 'if'), [])
            if subject and pattern and pattern[0].text != '_':
                operations.insert(0, (first, 'match', (subject, pattern)))
        if operations:
            snippet = data[first.start:row[-1].end].decode('utf-8')
            for anchor, op, operands in operations:
                index.add(file, anchor, op, operands, snippet, op_counts)

        if row[-1].text == ':':
            if first.text == 'match':
                blocks.append((indent, 'match', row[1:-1]))
            elif first.text == 'screen':
                blocks.append((indent, 'screen', None))
            elif first.text == 'python' or (first.text == 'init' and any(t.text == 'python' for t in row)):
                blocks.append((indent, 'python', None))


_RESOURCE = re.compile(r'\.(?:png|jpe?g|webp|gif|bmp|svg|avif|ogg|opus|mp3|wav|flac|m4a|'
                       r'webm|mp4|ogv|avi|ttf|otf|ttc|woff2?|rpyc?|rpa|pyc?|json|xml|txt|zip)$', re.I)
_MARKUP = re.compile(r'\[\[|\{\{|\[(?:[^\[\]]|\[[^\]]*\])+\]|\{[^{}]*\}|%(?:\(\w+\))?[sdif]')


def _skip(value):
    s = value.strip()
    if (_RESOURCE.search(s) or re.fullmatch(r'(?:https?://|[\w.:-]*[/\\])\S+', s, re.I)
            or re.fullmatch(r'[A-Za-z_]\w*', s) and '_' in s
            or re.fullmatch(r'#[\da-fA-F]{3,8}', s)):
        return True
    visible = _MARKUP.sub('', s)
    return not any(c.isalpha() for c in visible)


def _matches(parts, pattern):
    """以 game 为根；** 可跨零个或多个目录，普通 * 不跨目录。"""
    if not pattern:
        return not parts
    if pattern[0] == '**':
        return any(_matches(parts[i:], pattern[1:]) for i in range(len(parts) + 1))
    return bool(parts and fnmatchcase(parts[0], pattern[0]) and _matches(parts[1:], pattern[1:]))


def _sources(root, patterns=(), skip_tl=False):
    if not root.is_dir():
        raise NotADirectoryError(str(root))

    def fail(exc):
        raise exc

    for folder, dirs, names in os.walk(root, onerror=fail):
        parent = Path(folder)
        if skip_tl and parent == root:
            dirs[:] = [d for d in dirs if d.lower() != 'tl']
        dirs.sort()
        for name in sorted(names):
            if not name.lower().endswith('.rpy'):
                continue
            path = parent / name
            relative = path.relative_to(root)
            if not any(_matches(relative.parts, pattern) for pattern in patterns):
                yield relative.as_posix(), path


def _old_strings(root):
    for _, path in _sources(root):
        for row in _statements(lex(path.read_bytes())):
            if len(row) >= 2 and row[0].text == 'old' and row[1].kind == 'string':
                yield row[1].value


def scan_tree(root: Path, excludes=(), tl_dir=None, *, operations=None) -> dict:
    """先收集全树引用，再按变量与解码值分别关联；operations 保留未命中项。"""
    root = Path(root)
    globs = list(dict.fromkeys(('**/sample.rpy', *excludes)))
    patterns = [tuple(re.split(r'[/\\]', g)) for g in globs]
    covered = set(_old_strings(Path(tl_dir))) if tl_dir is not None else set()
    index = _Index(operations)
    items = []
    for file, path in _sources(root, patterns, skip_tl=True):
        try:
            items.extend(_scan_file(file, path.read_bytes(), index))
        except ValueError as exc:
            raise ValueError(f'{file}: {exc}') from exc
    summary = dict(total=len(items), SAFE_DISPLAY=0, RISK_LOGIC_KEY=0, SKIP_CODE=0, covered_by_tl=0)
    for item in items:
        item['covered_by_tl'] = item['original'] in covered
        summary['covered_by_tl'] += int(item['covered_by_tl'])
        sites = item['compare_sites'] = list(index.hits(item))
        risk = 'RISK_LOGIC_KEY' if sites else 'SAFE_DISPLAY'
        item['risk'] = 'SKIP_CODE' if _skip(item['original']) else risk
        summary[item['risk']] += 1
    return dict(schema_version=1, game_dir=str(root), summary=summary, items=items, exclude_globs=globs)


def _pz(items, include_risky):
    for item in items:
        risk = item['risk']
        if item['covered_by_tl'] or risk == 'SKIP_CODE' or (risk == 'RISK_LOGIC_KEY' and not include_risky):
            continue
        context = '{file}:{line} | {construct} | var={var_name} | risk={risk}'.format(**item)
        if risk == 'RISK_LOGIC_KEY':
            context += ' | compare_sites=' + str(len(item['compare_sites']))
        yield dict(key=item['id'], original=item['original'], translation='', context=context)


def write_json(path: Path, obj):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open('w', encoding='utf-8', newline='\n') as stream:
        json.dump(obj, stream, ensure_ascii=False, indent=2)
        stream.write('\n')


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--game-dir', type=Path, required=True)
    parser.add_argument('--tl-dir', type=Path, help='已有译文语言目录，读取 old 排除已覆盖文案')
    parser.add_argument('--exclude-glob', action='append', nargs='+', default=[],
                        help='以 game 为根的排除模式，可重复；始终排除 **/sample.rpy')
    parser.add_argument('--out-positions', type=Path, required=True)
    parser.add_argument('--out-pz', type=Path)
    parser.add_argument('--include-risky-in-pz', action='store_true')
    parser.add_argument('--report', type=Path)
    args = parser.parse_args(argv)
    try:
        outputs = [p.resolve() for p in (args.out_positions, args.out_pz, args.report) if p]
        if len(set(outputs)) != len(outputs) or any(p.suffix.lower() in ('.rpy', '.rpyc') for p in outputs):
            raise ValueError('输出文件不得重名或覆盖脚本')
        excludes = [g for group in args.exclude_glob for g in group]
        positions = scan_tree(args.game_dir, excludes, args.tl_dir)
        write_json(args.out_positions, positions)
        if args.out_pz:
            write_json(args.out_pz, list(_pz(positions['items'], args.include_risky_in_pz)))
        if args.report:
            write_json(args.report, positions['summary'])
        print(json.dumps(positions['summary']))
        return 0
    except (OSError, ValueError) as exc:
        print(f'扫描失败: {exc}', file=sys.stderr)
        return 1


if __name__ == '__main__':
    sys.stdout.reconfigure(encoding='utf-8')
    sys.stderr.reconfigure(encoding='utf-8')
    sys.exit(main())
