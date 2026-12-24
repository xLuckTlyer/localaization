#!/usr/bin/env python3
# -*- coding: utf-8 -*-
r"""为 Ren'Py 的翻译目录生成双语镜像、语言按钮副本和自检报告。

--stage-game 指向只读 game 目录；--out 指向独立的空输出目录。
默认从 tl/chinese 生成 tree/tl/bilingual。仅处理单行双引号内文，默认复用源转义。
用 --no-append 补充保持纯中文的 UI 文件，用 --extra-strings 传入树外翻译块。
使用前检查语言按钮锚点、装饰标签与字体路径，输出仍需在引擎内检查。"""

from __future__ import print_function

import argparse
import collections
import difflib
import json
import os
import random
import re
import sys

# ---------------------------------------------------------------- 常量

# 追加尾巴：换行 + 缩小 6 号 + 暖灰弱化色
DECOR_OPEN = r"\n{size=-6}{color=#9c8f81}"
DECOR_CLOSE = r"{/color}{/size}"

# 块头：translate <lang> <name>:
HDR_RE = re.compile(r"^translate\s+([A-Za-z_][A-Za-z0-9_.]*)\s+([^\s:#]+)\s*:(.*)$")
# strings 块的 old/new 对
LIT_RE = re.compile(r'^(\s*)(old|new)(\s+)"((?:[^"\\]|\\.)*)"\s*$')
# 兼容双引号与单引号的 old 行（预扫同文件已有 translate <lang> strings: 键用）
OLD_ANY_QUOTE_RE = re.compile(
    r'^\s*old\s+(?:"((?:[^"\\]|\\.)*)"|\'((?:[^\'\\]|\\.)*)\')\s*$'
)
# 任意「语句 = 可选说话人 + 一个字符串字面量」的行（say 块内用）
SAY_RE = re.compile(
    r'^(?P<indent>[ \t]*)(?P<speaker>(?:[A-Za-z_]\w*)(?:[ \t]+[A-Za-z_]\w*)*[ \t]+)?"'
    r'(?P<text>(?:[^"\\]|\\.)*)"[ \t]*$'
)
# 注释里的原语句：`# e "Hello"` / `# "Hello"` / `# nvl clear`
COMMENT_RE = re.compile(r"^(?P<indent>[ \t]*)#(?P<rest>.*)$")

# 任意双引号字面量 / 任意 old|new 对（边界测量用）
LIT_ANY_RE = re.compile(r'"((?:[^"\\]|\\.)*)"')
PAIR_ANY_RE = re.compile(r'^\s*(old|new)\s+"((?:[^"\\]|\\.)*)"\s*$', re.M)

# 「含中文」判定：汉字（含扩展 A/兼容）、假名、CJK 标点、全角字符
CJK_RE = re.compile(
    u"[\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff"
    u"\u3040-\u30ff\u3000-\u303f\uff00-\uffef]"
)

SKIP_EMPTY = "empty"      # 译文为空串
SKIP_SAME = "same"        # 译文与原文逐字符相同
SKIP_NO_CJK = "no-cjk"    # 译文无中文（纯标签/变量/数字/符号）
SKIP_UI = "ui-no-append"  # UI 文件（--no-append）：块照常生成，new 保持纯中文

# --no-append 默认清单：设置页 / 主菜单 / 引擎界面串所在文件
DEFAULT_NO_APPEND = ("screens.rpy", "common.rpy", "options.rpy")

SKIP_LABEL = {
    SKIP_EMPTY: "空译文",
    SKIP_SAME: "译文=原文",
    SKIP_NO_CJK: "译文无中文（纯标签/变量/数字/符号）",
    SKIP_UI: "UI 文件不追加英文（--no-append）",
}


# ---------------------------------------------------------------- 工具函数

def unescape_literal(s):
    """仅供比较/可选再转义：把 rpy 双引号字面量内文解成普通文本（未知转义原样保留）。"""
    out = []
    i = 0
    table = {"n": "\n", "t": "\t", r'"': '"', "\\": "\\", "r": "\r"}
    while i < len(s):
        c = s[i]
        if c == "\\" and i + 1 < len(s):
            n = s[i + 1]
            out.append(table.get(n, "\\" + n))
            i += 2
        else:
            out.append(c)
            i += 1
    return "".join(out)


def _decode_old_key(inner):
    """把 old 字面量内文解码成逻辑键（兼容双引号与单引号转义，仅供同文件去重比较）。"""
    out = []
    i = 0
    table = {"n": "\n", "t": "\t", '"': '"', "'": "'", "\\": "\\", "r": "\r"}
    while i < len(inner):
        c = inner[i]
        if c == "\\" and i + 1 < len(inner):
            n = inner[i + 1]
            out.append(table.get(n, "\\" + n))
            i += 2
        else:
            out.append(c)
            i += 1
    return "".join(out)


def _collect_strings_block_olds(text, target_lang):
    """预扫同一源文件，收集该文件已定义的 `translate <target_lang> strings:` 块内所有 old 键集合。"""
    olds = set()
    in_block = False
    for body in text.replace("\r\n", "\n").split("\n"):
        m = HDR_RE.match(body)
        if m:
            in_block = (m.group(1) == target_lang and m.group(2) == "strings")
            continue
        if not in_block:
            continue
        if body.strip() and not body[:1].isspace():
            in_block = False
            continue
        om = OLD_ANY_QUOTE_RE.match(body)
        if om:
            inner = om.group(1) if om.group(1) is not None else om.group(2)
            olds.add(_decode_old_key(inner))
    return olds


def escape_literal(text, escape_interp=False):
    """把普通文本重新编码成 rpy 双引号字面量内文。

    只有显式要求（--escape-english / 需要凭空合成文本）时才走这条路；
    常规路径直接复用源字面量的原始内文，语义严格等价且零失真。
    `{...}` 文本标签一律原样保留（双语的样式与中文态一致）。
    """
    s = text.replace("\\", "\\\\").replace('"', '\\"')
    s = s.replace("\n", "\\n").replace("\t", "\\t")
    if escape_interp:
        s = s.replace("[", "[[")
    return s


def skip_reason(zh_raw, en_raw):
    """返回跳过类别；None 表示需要追加英文。"""
    if zh_raw == "":
        return SKIP_EMPTY
    if zh_raw == en_raw:
        return SKIP_SAME
    zh_txt = unescape_literal(zh_raw)
    if zh_txt == unescape_literal(en_raw) and zh_txt != "":
        return SKIP_SAME
    if not CJK_RE.search(zh_raw):
        return SKIP_NO_CJK
    return None


def brace_delta(s):
    return s.count("{") - s.count("}")


def read_source(path):
    """读文件 → (text_without_bom, has_bom)。"""
    raw = open(path, "rb").read()
    has_bom = raw.startswith(b"\xef\xbb\xbf")
    text = raw.decode("utf-8-sig")
    return text, has_bom


def write_output(path, text, has_bom):
    d = os.path.dirname(path)
    if d and not os.path.isdir(d):
        os.makedirs(d)
    data = ("\ufeff" + text) if has_bom else text
    with open(path, "wb") as f:
        f.write(data.encode("utf-8"))


def split_lines(text):
    """按 \\n 切行并保留每行的 \\r 尾巴（tl 树里少数文件是 CRLF）。"""
    lines = []
    for line in text.split("\n"):
        if line.endswith("\r"):
            lines.append((line[:-1], "\r"))
        else:
            lines.append((line, ""))
    return lines


# ---------------------------------------------------------------- 单文件转换

class FileResult(object):
    def __init__(self, rel):
        self.rel = rel
        self.blocks = collections.Counter()   # strings / python / say / other
        self.entries = 0                      # old/new 对数
        self.says = 0                         # say 块内的说话行数
        self.appended = 0                     # 追加了英文的条数
        self.skipped = collections.Counter()  # 跳过类别
        self.skipped_existing_target = 0      # --extra-strings 跳过同文件已有目标语言键的条数
        self.samples = []                     # (before, after, kind, lineno)
        self.brace_pre = []                   # 源字面量本身不配平的条目
        self.errors = []
        self.lines_in = 0
        self.lines_out = 0


def transform_file(src_path, src_lang, lang, want_samples, result,
                   escape_english=False, no_append=False):
    """把单个 tl 文件转成目标语言版本，返回输出文本与 BOM 标记。"""
    text, has_bom = read_source(src_path)
    lines = split_lines(text)
    result.lines_in = len(lines)

    out = []
    mode = None            # None / 'strings' / 'other'（python、style、未知块）
    pending_old = None     # strings 块里最近一条 old 的内文
    pending_orig = None    # say 块里最近一条注释给出的原语句内文
    say_ctx = False        # 当前块是否为「非 strings/python 的 id 块」

    for idx, (body, eol) in enumerate(lines):
        lineno = idx + 1

        m = HDR_RE.match(body)
        if m and m.group(1) == src_lang:
            name = m.group(2)
            new_body = "translate %s %s:%s" % (lang, name, m.group(3))
            out.append(new_body + eol)
            if name == "strings":
                mode = "strings"
                say_ctx = False
                result.blocks["strings"] += 1
            elif name == "python":
                mode = "other"
                say_ctx = False
                result.blocks["python"] += 1
            else:
                mode = "other"
                say_ctx = True
                result.blocks["say"] += 1
            pending_old = None
            pending_orig = None
            continue

        # 别的语言的 translate 块：整块原样，不介入
        m2 = HDR_RE.match(body)
        if m2 and m2.group(1) != src_lang:
            mode = None
            say_ctx = False
            pending_old = None
            pending_orig = None
            result.blocks["other-lang"] += 1
            out.append(body + eol)
            continue

        # 顶格的非空行：块外内容（注释、init python、label 等）
        if body.strip() and not body[:1].isspace():
            mode = None
            say_ctx = False
            pending_old = None
            pending_orig = None
            out.append(body + eol)
            continue

        if mode == "strings":
            lm = LIT_RE.match(body)
            if lm:
                indent, kind, gap, inner = lm.group(1), lm.group(2), lm.group(3), lm.group(4)
                if kind == "old":
                    pending_old = inner
                    out.append(body + eol)
                    continue
                # kind == 'new'
                result.entries += 1
                zh_raw = inner
                en_raw = pending_old
                pending_old = None
                if en_raw is None:
                    result.errors.append(
                        "L%d: new 之前没有 old，原样保留" % lineno
                    )
                    out.append(body + eol)
                    continue
                if no_append:
                    # UI 文件：块照常生成，new 保持纯中文（双语态不回落到英文）
                    result.skipped[SKIP_UI] += 1
                    out.append(body + eol)
                    continue
                reason = skip_reason(zh_raw, en_raw)
                if reason is not None:
                    result.skipped[reason] += 1
                    out.append(body + eol)
                    continue
                if escape_english:
                    en_out = escape_literal(unescape_literal(en_raw), escape_interp=True)
                else:
                    en_out = en_raw
                new_inner = zh_raw + DECOR_OPEN + en_out + DECOR_CLOSE
                result.appended += 1
                if len(result.samples) < want_samples:
                    result.samples.append(
                        ("new", lineno, zh_raw, new_inner)
                    )
                if brace_delta(zh_raw) != 0:
                    result.brace_pre.append((lineno, zh_raw))
                if brace_delta(new_inner) != brace_delta(zh_raw):
                    result.errors.append(
                        "L%d: 追加后花括号计数变化（%d → %d）"
                        % (lineno, brace_delta(zh_raw), brace_delta(new_inner))
                    )
                out.append("%snew%s\"%s\"%s" % (indent, gap, new_inner, eol))
                continue
            out.append(body + eol)
            continue

        if say_ctx:
            cm = COMMENT_RE.match(body)
            if cm:
                rest = cm.group("rest").strip()
                sm = SAY_RE.match(rest)
                pending_orig = sm.group("text") if sm else None
                out.append(body + eol)
                continue
            sm = SAY_RE.match(body)
            if sm:
                result.says += 1
                zh_raw = sm.group("text")
                en_raw = pending_orig
                pending_orig = None
                if en_raw is None:
                    result.errors.append(
                        "L%d: 说话行找不到原语句注释，原样保留" % lineno
                    )
                    out.append(body + eol)
                    continue
                if no_append:
                    result.skipped[SKIP_UI] += 1
                    out.append(body + eol)
                    continue
                reason = skip_reason(zh_raw, en_raw)
                if reason is not None:
                    result.skipped[reason] += 1
                    out.append(body + eol)
                    continue
                if escape_english:
                    en_out = escape_literal(unescape_literal(en_raw), escape_interp=True)
                else:
                    en_out = en_raw
                new_inner = zh_raw + DECOR_OPEN + en_out + DECOR_CLOSE
                result.appended += 1
                if len(result.samples) < want_samples:
                    result.samples.append(("say", lineno, zh_raw, new_inner))
                if brace_delta(zh_raw) != 0:
                    result.brace_pre.append((lineno, zh_raw))
                if brace_delta(new_inner) != brace_delta(zh_raw):
                    result.errors.append(
                        "L%d: 追加后花括号计数变化（%d → %d）"
                        % (lineno, brace_delta(zh_raw), brace_delta(new_inner))
                    )
                speaker = sm.group("speaker") or ""
                out.append(
                    "%s%s\"%s\"%s" % (sm.group("indent"), speaker, new_inner, eol)
                )
                continue
            out.append(body + eol)
            continue

        out.append(body + eol)

    result.lines_out = len(out)
    return "\n".join(out), has_bom, lines, out


def transform_extra_strings(src_path, src_rel, src_lang, lang, result,
                            escape_english=False, no_append=False):
    """从 stage 内的非 tl 文件里抽取 `translate <src_lang> strings:` 块，按同一规则双语化。

    只输出 strings 块（块外内容 —— init python / 注释 / 其它语言块 —— 一律丢弃），
    因此不会把源码里的可执行逻辑复制进 tl 树。输出文件名 = 源文件 basename。
    若同一源文件已内嵌 `translate <lang> strings:` 块，预扫其中已定义的 old 键并跳过，
    避免与源文件自身双语定义产生重键；若跳过后 0 条新增词条则返回空串（由调用侧跳过写出）。
    """
    text, has_bom = read_source(src_path)
    lines = split_lines(text)
    existing_target_olds = (
        _collect_strings_block_olds(text, lang) if lang != src_lang else set()
    )

    out = [
        "# 双语对照补充块：源自 game/%s 的 `translate %s strings:`（由 build_bilingual_tl.py "
        "--extra-strings 生成，勿手改）" % (src_rel, src_lang),
    ]
    in_block = False
    src_strings_blocks = 0
    pending_old = None
    skip_pending_new = False
    block_hdr = None
    block_lines = []
    block_entries = 0

    def _flush_block():
        if block_hdr is not None and block_entries > 0:
            result.blocks["strings"] += 1
            out.append(block_hdr)
            out.extend(block_lines)

    for idx, (body, eol) in enumerate(lines):
        lineno = idx + 1

        m = HDR_RE.match(body)
        if m:
            if in_block:
                _flush_block()
            if m.group(1) == src_lang and m.group(2) == "strings":
                in_block = True
                src_strings_blocks += 1
                block_hdr = "translate %s strings:%s" % (lang, eol)
                block_lines = []
                block_entries = 0
            else:
                in_block = False
                block_hdr = None
                block_lines = []
                block_entries = 0
            pending_old = None
            skip_pending_new = False
            continue

        if not in_block:
            continue

        # 顶格的非空行 = 块结束（后面的内容不复制）
        if body.strip() and not body[:1].isspace():
            _flush_block()
            in_block = False
            block_hdr = None
            block_lines = []
            block_entries = 0
            pending_old = None
            skip_pending_new = False
            continue

        lm = LIT_RE.match(body)
        if lm:
            indent, kind, gap, inner = lm.group(1), lm.group(2), lm.group(3), lm.group(4)
            if kind == "old":
                if _decode_old_key(inner) in existing_target_olds:
                    pending_old = None
                    skip_pending_new = True
                    result.skipped_existing_target += 1
                    continue
                skip_pending_new = False
                pending_old = inner
                block_lines.append("%sold%s\"%s\"%s" % (indent, gap, inner, eol))
                continue
            if skip_pending_new:
                skip_pending_new = False
                continue
            result.entries += 1
            block_entries += 1
            zh_raw = inner
            en_raw = pending_old
            pending_old = None
            if en_raw is None:
                result.errors.append("L%d: new 之前没有 old，原样保留" % lineno)
                block_lines.append(body + eol)
                continue
            if no_append:
                result.skipped[SKIP_UI] += 1
                block_lines.append(body + eol)
                continue
            reason = skip_reason(zh_raw, en_raw)
            if reason is not None:
                result.skipped[reason] += 1
                block_lines.append(body + eol)
                continue
            if escape_english:
                en_out = escape_literal(unescape_literal(en_raw), escape_interp=True)
            else:
                en_out = en_raw
            new_inner = zh_raw + DECOR_OPEN + en_out + DECOR_CLOSE
            result.appended += 1
            if brace_delta(zh_raw) != 0:
                result.brace_pre.append((lineno, zh_raw))
            if brace_delta(new_inner) != brace_delta(zh_raw):
                result.errors.append(
                    "L%d: 追加后花括号计数变化（%d → %d）"
                    % (lineno, brace_delta(zh_raw), brace_delta(new_inner))
                )
            block_lines.append("%snew%s\"%s\"%s" % (indent, gap, new_inner, eol))
            continue

        # 块内注释/空行原样保留（跳过态不留孤立空行）
        if not skip_pending_new:
            block_lines.append(body + eol)

    if in_block:
        _flush_block()

    result.lines_in = len(lines)
    if not src_strings_blocks:
        result.errors.append("未找到 `translate %s strings:` 块" % src_lang)
    if result.entries == 0 and not result.errors:
        result.lines_out = 0
        return "", has_bom
    result.lines_out = len(out)
    return "\n".join(out), has_bom


# ---------------------------------------------------------------- 目录级构建

def scan_blocks(paths):
    """块型普查：按输入形态统计块类型与条目数（只统计源语言块）。"""
    stats = collections.Counter()
    for p in paths:
        for line in open(p, "rb").read().decode("utf-8-sig").split("\n"):
            line = line.rstrip("\r")
            m = HDR_RE.match(line)
            if not m:
                continue
            stats["header:%s:%s" % (m.group(1), m.group(2))] += 1
    return stats


def _count_strings_block_pairs(text, src_lang, exclude_olds=None):
    """只统计 `translate <src_lang> strings:` 块内未排除的 old/new 对数（补充块的同口径校验）。"""
    old, new, _blocks = _count_strings_blocks_and_pairs(text, src_lang, exclude_olds)
    return old, new


def _count_strings_blocks_and_pairs(text, src_lang, exclude_olds=None):
    """统计 `translate <src_lang> strings:` 块内未排除的 (old, new, active_blocks)。"""
    exclude = exclude_olds or set()
    old = new = active_blocks = 0
    in_block = False
    block_has_entry = False
    skip_pending_new = False

    def _close_block():
        nonlocal active_blocks, block_has_entry
        if block_has_entry:
            active_blocks += 1
        block_has_entry = False

    for body in text.replace("\r\n", "\n").split("\n"):
        m = HDR_RE.match(body)
        if m:
            if in_block:
                _close_block()
            in_block = (m.group(1) == src_lang and m.group(2) == "strings")
            skip_pending_new = False
            continue
        if not in_block:
            continue
        if body.strip() and not body[:1].isspace():
            _close_block()
            in_block = False
            skip_pending_new = False
            continue
        lm = LIT_RE.match(body)
        if lm:
            if lm.group(2) == "old":
                if _decode_old_key(lm.group(4)) in exclude:
                    skip_pending_new = True
                else:
                    skip_pending_new = False
                    old += 1
                    block_has_entry = True
            else:
                if skip_pending_new:
                    skip_pending_new = False
                else:
                    new += 1
                    block_has_entry = True
    if in_block:
        _close_block()
    return old, new, active_blocks


def build(stage_game, out_root, src_lang, lang, samples_n, seed, escape_english,
          extra_strings=(), no_append=()):
    tl_src = os.path.join(stage_game, "tl", src_lang)
    if not os.path.isdir(tl_src):
        raise SystemExit("找不到源 tl 树: %s" % tl_src)

    tree_out = os.path.join(out_root, "tree", "tl", lang)

    rpy_rel = []
    asset_rel = []
    for root, _dirs, files in os.walk(tl_src):
        for f in files:
            rel = os.path.relpath(os.path.join(root, f), tl_src).replace("\\", "/")
            (rpy_rel if f.endswith(".rpy") else asset_rel).append(rel)
    rpy_rel.sort()
    asset_rel.sort()

    block_stats = scan_blocks([os.path.join(tl_src, r) for r in rpy_rel])

    no_append_set = set(os.path.basename(x) for x in no_append)

    results = []
    rand = random.Random(seed)
    cand_pool = []
    # 分两遍：先转换拿全部样本池，再按参数抽样（保证抽样覆盖全树而非前几个文件）
    total_entries = total_old = total_new = 0
    stats = collections.Counter()

    for rel in rpy_rel:
        src_path = os.path.join(tl_src, rel)
        res = FileResult(rel)
        res.ui_no_append = rel in no_append_set
        text_out, has_bom, lines_in, lines_out = transform_file(
            src_path, src_lang, lang, 3, res, escape_english,
            no_append=res.ui_no_append
        )
        # 逐行保真断言：行数不变、未改动的行逐字节相同
        if res.lines_in != res.lines_out:
            res.errors.append(
                "行数变化 %d → %d" % (res.lines_in, res.lines_out)
            )
        changed = 0
        for i, ((bi, ei), so) in enumerate(zip(lines_in, lines_out)):
            eo = "\r" if so.endswith("\r") else ""
            bo = so[:-1] if eo else so
            if bi != bo:
                changed += 1
                if ei != eo:
                    res.errors.append("L%d: 行尾符被改动" % (i + 1))
                # 只允许两类改动：块头换语言、new/说话行追加尾巴
                ok = False
                m = HDR_RE.match(bi)
                if m and bo.startswith("translate %s %s:" % (lang, m.group(2))):
                    ok = True
                if not ok and DECOR_OPEN in bo:
                    # 只允许「原行去掉尾引号后是输出的前缀」——中文原样，仅追加尾巴
                    core = bi[:-1] if bi.endswith('"') else bi
                    if bo.startswith(core) and bo.endswith('"'):
                        ok = True
                if not ok:
                    res.errors.append(
                        "L%d: 非预期改动 %r → %r" % (i + 1, bi[:60], bo[:60])
                    )
        res.changed_lines = changed
        results.append(res)

        dst = os.path.join(tree_out, rel)
        write_output(dst, text_out, has_bom)

        total_entries += res.entries
        stats["appended"] += res.appended
        for k, v in res.skipped.items():
            stats["skipped:" + k] += v
        for kind, lineno, before, after in res.samples:
            cand_pool.append((rel, kind, lineno, before, after))

    # --extra-strings：从 stage 内的非 tl 文件抽取 strings 块（默认不启用）
    extra_results = []
    extra_files = []
    mirrored = set(rpy_rel)
    for p in extra_strings:
        src_abs = p if os.path.isabs(p) else os.path.join(stage_game, p)
        if not os.path.isfile(src_abs):
            raise SystemExit("找不到 --extra-strings 输入: %s" % src_abs)
        rel = os.path.basename(src_abs)
        if rel in mirrored:
            raise SystemExit("--extra-strings 输出名与镜像文件冲突: %s" % rel)
        if any(e["out"] == rel for e in extra_files):
            raise SystemExit("--extra-strings 输出名重复: %s" % rel)
        src_rel = os.path.relpath(src_abs, stage_game).replace("\\", "/")
        res = FileResult(rel)
        res.is_extra = True
        res.src_path = src_abs
        res.src_rel = src_rel
        res.ui_no_append = rel in no_append_set
        text_out, has_bom = transform_extra_strings(
            src_abs, src_rel, src_lang, lang, res, escape_english,
            no_append=res.ui_no_append
        )
        res.changed_lines = 0
        dst_path = os.path.join(tree_out, rel)
        if res.entries == 0 and not res.errors:
            res.written = False
            if os.path.isfile(dst_path):
                os.remove(dst_path)
            extra_files.append({
                "src": src_rel,
                "out": rel,
                "entries": 0,
                "appended": 0,
                "skipped_existing_target": res.skipped_existing_target,
                "written": False,
            })
            continue
        res.written = True
        write_output(dst_path, text_out, has_bom)
        results.append(res)
        extra_results.append(res)
        extra_files.append({
            "src": src_rel,
            "out": rel,
            "entries": res.entries,
            "appended": res.appended,
            "skipped_existing_target": res.skipped_existing_target,
            "written": True,
        })
        total_entries += res.entries
        stats["appended"] += res.appended
        for k, v in res.skipped.items():
            stats["skipped:" + k] += v

    # 目标树条目数断言（逐文件；补充块与其源文件比对）
    mismatch = []
    for res in results:
        dst = os.path.join(tree_out, res.rel)
        txt = open(dst, "rb").read().decode("utf-8-sig")
        n_old = len(re.findall(r"^\s*old\s+\"", txt, re.M))
        n_new = len(re.findall(r"^\s*new\s+\"", txt, re.M))
        n_hdr = len(re.findall(r"^translate\s+%s\s+" % re.escape(lang), txt, re.M))
        src_path = getattr(res, "src_path", os.path.join(tl_src, res.rel))
        src_txt = open(src_path, "rb").read().decode("utf-8-sig")
        s_old = len(re.findall(r"^\s*old\s+\"", src_txt, re.M))
        s_new = len(re.findall(r"^\s*new\s+\"", src_txt, re.M))
        s_hdr = len(re.findall(r"^translate\s+%s\s+" % re.escape(src_lang), src_txt, re.M))
        if getattr(res, "is_extra", False):
            # 补充块只取 strings 块，并扣除同文件已有 target 语言块覆盖的 old 键
            existing_olds = (
                _collect_strings_block_olds(src_txt, lang) if lang != src_lang else set()
            )
            s_old, s_new, s_hdr = _count_strings_blocks_and_pairs(
                src_txt, src_lang, exclude_olds=existing_olds
            )
        if (n_old, n_new, n_hdr) != (s_old, s_new, s_hdr):
            mismatch.append((res.rel, (s_old, s_new, s_hdr), (n_old, n_new, n_hdr)))
        total_old += n_old
        total_new += n_new

    block_totals = collections.Counter()
    for r in results:
        if getattr(r, "is_extra", False):
            continue
        for k, v in r.blocks.items():
            block_totals[k] += v

    # 抽样：从候选池随机抽 N 条
    picks = rand.sample(cand_pool, min(samples_n, len(cand_pool)))
    picks.sort()

    return {
        "tl_src": tl_src,
        "tree_out": tree_out,
        "rpy_rel": rpy_rel,
        "asset_rel": asset_rel,
        "block_stats": block_stats,
        "results": results,
        "picks": picks,
        "total_entries": total_entries,
        "total_old": total_old,
        "total_new": total_new,
        "stats": stats,
        "mismatch": mismatch,
        "block_totals": block_totals,
        "extra_results": extra_results,
        "extra_files": extra_files,
        "no_append": sorted(no_append_set),
        "boundary": measure_boundary(stage_game, tl_src, rpy_rel),
    }


def measure_boundary(stage_game, tl_src, rpy_rel):
    """粗略估算直接写入源码的中文占比；同名文件匹配不能证明运行时覆盖。"""
    src_cjk = 0
    src_files = set()
    for root, _d, fs in os.walk(stage_game):
        if os.sep + "tl" in root + os.sep:
            continue
        for f in fs:
            if not f.endswith(".rpy"):
                continue
            p = os.path.join(root, f)
            txt = open(p, "rb").read().decode("utf-8-sig")
            n = sum(1 for m in LIT_ANY_RE.finditer(txt) if CJK_RE.search(m.group(1)))
            if n:
                src_files.add(os.path.relpath(p, stage_game).replace("\\", "/"))
                src_cjk += n

    dead_old = 0
    total_pairs = 0
    dead_files = 0
    for rel in rpy_rel:
        txt = open(os.path.join(tl_src, rel), "rb").read().decode("utf-8-sig")
        olds = [v for k, v in PAIR_ANY_RE.findall(txt) if k == "old"]
        total_pairs += len(olds)
        sp = os.path.join(stage_game, rel)
        if not os.path.isfile(sp):
            continue
        sset = set(LIT_ANY_RE.findall(open(sp, "rb").read().decode("utf-8-sig")))
        d = sum(1 for o in olds if o in sset)
        dead_old += d
        if olds and d == len(olds):
            dead_files += 1
    live = total_pairs - dead_old
    share = float(src_cjk) / (src_cjk + live) if (src_cjk + live) else 0.0
    return {
        "source_inline_literals": src_cjk,
        "source_files": len(src_files),
        "tl_pairs": total_pairs,
        "tl_dead_old_in_stage_source": dead_old,
        "tl_dead_files_all": dead_files,
        "tl_live_pairs": live,
        "source_share_estimate": round(share, 4),
    }


# ---------------------------------------------------------------- screens.rpy

# 示例匹配单个 Language 动作；动作列表会沿用锚点已有的前置回调。
CN_BTN_RE = re.compile(
    r'^(?P<indent>[ \t]*)textbutton\s+"简体中文"\s+action\s+'
    r'(?P<before>\[\s*(?:Function\(\w+\)\s*,\s*)?)?'
    r'Language\("(?P<language>[^"\n]+)"\)(?P<after>\s*\])?\s*$'
)
BILINGUAL_BTN = 'textbutton "双语对照" action {before}Language("{lang}"){after}'


def patch_screens(stage_game, out_root, lang, src_lang="chinese"):
    src = os.path.join(stage_game, "screens.rpy")
    if not os.path.isfile(src):
        return None
    text, has_bom = read_source(src)
    lines = text.split("\n")
    already = any("双语对照" in ln for ln in lines)
    idx = None
    for i, ln in enumerate(lines):
        anchor_match = CN_BTN_RE.match(ln.rstrip("\r"))
        if anchor_match and anchor_match.group("language") == src_lang:
            idx = i
            break
    info = {
        "src": src,
        "dst": os.path.join(out_root, "screens.rpy"),
        "inserted": False,
        "anchor_line": None,
        "already_patched": already,
        "eol": "CRLF" if "\r\n" in text else "LF",
    }
    if idx is None:
        info["error"] = "找不到「简体中文」语言按钮行，未打补丁"
        write_output(info["dst"], text, has_bom)
        return info
    info["anchor_line"] = idx + 1
    if already:
        info["note"] = "已存在「双语对照」按钮，跳过插入（幂等）"
        write_output(info["dst"], text, has_bom)
        return info

    anchor = lines[idx]
    eol = "\r" if anchor.endswith("\r") else ""
    indent = anchor_match.group("indent")
    new_line = indent + BILINGUAL_BTN.format(
        before=anchor_match.group("before") or "", lang=lang,
        after=anchor_match.group("after") or "",
    ) + eol
    out_lines = lines[: idx + 1] + [new_line] + lines[idx + 1 :]
    info["inserted"] = True
    info["indent"] = len(indent)

    out_text = "\n".join(out_lines)
    write_output(info["dst"], out_text, has_bom)

    diff = list(
        difflib.unified_diff(
            text.split("\n"),
            out_text.split("\n"),
            fromfile="stage/game/screens.rpy",
            tofile="screens.rpy",
            n=3,
            lineterm="",
        )
    )
    info["diff"] = "\n".join(diff) + "\n"
    with open(os.path.join(out_root, "screens.rpy.diff"), "wb") as f:
        f.write(info["diff"].encode("utf-8"))
    info["added_lines"] = len(out_lines) - len(lines)
    return info


# ---------------------------------------------------------------- 报告

def clip(s, n=150):
    return s if len(s) <= n else s[:n] + "…（截断）"


def clip_tail(s, n=150, tail=60):
    """截断时保留尾部，便于肉眼确认「英文弱化行」确实追加在末尾。"""
    if len(s) <= n:
        return s
    return s[:n] + " …（中略）… " + s[-tail:]


def write_reports(stage_game, out_root, src_lang, lang, build_res, screens_info):
    results = build_res["results"]
    stats = build_res["stats"]
    block_stats = build_res["block_stats"]
    rpy_rel = build_res["rpy_rel"]

    n_strings = sum(1 for r in results if r.blocks["strings"])
    block_totals = build_res["block_totals"]

    total_entries = build_res["total_entries"]
    appended = stats["appended"]
    skipped_total = sum(v for k, v in stats.items() if k.startswith("skipped:"))
    # 覆盖率 = 追加条数 / 全部条目（跳过类别按条计）
    covered = float(appended) / total_entries if total_entries else 0.0

    errors = []
    for r in results:
        for e in r.errors:
            errors.append("%s: %s" % (r.rel, e))
    brace_pre_total = sum(len(r.brace_pre) for r in results)

    extra_results = build_res.get("extra_results", [])
    extra_files = build_res.get("extra_files", [])
    expected_files = len(rpy_rel) + len(extra_results)
    ok = (not errors) and (not build_res["mismatch"]) and (
        len(results) == expected_files
    )

    # ---------------- selfcheck.json
    payload = {
        "stage_game": stage_game,
        "src_lang": src_lang,
        "lang": lang,
        "tree_out": build_res["tree_out"],
        "files": {
            "rpy": len(results),
            "mirrored_rpy": len(rpy_rel),
            "extra_strings_rpy": len(extra_results),
            "assets_not_copied": build_res["asset_rel"],
        },
        "extra_strings": extra_files,
        "no_append": build_res.get("no_append", []),
        "blocks": dict(block_totals),
        "entries": {
            "total": total_entries,
            "appended": appended,
            "skipped_total": skipped_total,
            "skipped": {
                k.split(":", 1)[1]: v for k, v in stats.items() if k.startswith("skipped:")
            },
            "coverage": round(covered, 6),
        },
        "boundary": build_res["boundary"],
        "brace": {
            "literals_with_preexisting_imbalance": brace_pre_total,
            "detail": [
                {"file": r.rel, "line": ln, "text": txt}
                for r in results
                for ln, txt in r.brace_pre
            ],
        },
        "assertions": {
            "ok": ok,
            "file_count_equal": len(results) == expected_files,
            "entries_mismatch": build_res["mismatch"],
            "errors": errors,
        },
        "per_file": [
            {
                "file": r.rel,
                "lines": r.lines_in,
                "changed_lines": getattr(r, "changed_lines", 0),
                "blocks": dict(r.blocks),
                "entries": r.entries,
                "says": r.says,
                "appended": r.appended,
                "skipped": dict(r.skipped),
            }
            for r in results
        ],
        "samples": [
            {"file": f, "kind": k, "line": ln, "before": b, "after": a}
            for f, k, ln, b, a in build_res["picks"]
        ],
        "screens": {
            "inserted": screens_info["inserted"] if screens_info else None,
            "anchor_line": screens_info["anchor_line"] if screens_info else None,
            "added_lines": screens_info.get("added_lines") if screens_info else None,
            "already_patched": screens_info["already_patched"] if screens_info else None,
        },
    }
    with open(os.path.join(out_root, "selfcheck.json"), "wb") as f:
        f.write(json.dumps(payload, ensure_ascii=False, indent=2).encode("utf-8"))

    # ---------------- selfcheck_ZH.md
    L = []
    w = L.append
    w("# 自检报告 — %s tl 树（源：%s）" % (lang, src_lang))
    w("")
    w("生成器：`build_bilingual_tl.py`；源目录：`game/tl/%s/`" % src_lang)
    w("")
    w("## 1. 结论")
    w("")
    w("- 自检总判定：**%s**" % ("通过" if ok else "**有失败项**"))
    w("- 输出文件数：%d（镜像 %d + `--extra-strings` 补充 %d）"
      % (len(results), len(rpy_rel), len(extra_results)))
    for _e in extra_files:
        if _e.get("written", True):
            _skip_note = (
                "（跳过同文件已有 %s 键 %d 条）" % (lang, _e["skipped_existing_target"])
                if _e.get("skipped_existing_target")
                else ""
            )
            w("- 补充块：`%s` → `%s`（%d 条 old/new）%s"
              % (_e["src"], _e["out"], _e["entries"], _skip_note))
        else:
            w("- 补充块：`%s` → 跳过写出（同文件已有 `translate %s strings:` 覆盖全部 %d 条，0 条新增）"
              % (_e["src"], lang, _e.get("skipped_existing_target", 0)))
    w("- 条目总数（old/new 对）：%d；其中追加英文 **%d**，跳过 %d（追加率 %.2f%% = 追加/全部条目）"
      % (total_entries, appended, skipped_total, covered * 100))
    w("- 逐文件条目数比对：%s" % ("全部相等" if not build_res["mismatch"] else "**不一致 %d 个文件**" % len(build_res["mismatch"])))
    w("- 行级保真（行数不变 / 未改动行逐字节相同 / 行尾符不变）：%s"
      % ("通过" if not [e for e in errors if "L" in e] else "见错误清单"))
    w("- 转义/标签配平：追加尾巴自身恒配平；源文本自带 %d 处不配平条目**原样保留**（不擅自修复）" % brace_pre_total)
    w("")
    w("## 2. 块型普查（源 tl 树实测）")
    w("")
    w("| 块类型 | 数量 |")
    w("|---|---|")
    w("| `translate %s strings:` | %d |" % (src_lang, block_totals["strings"]))
    w("| `translate %s <id>:`（非 strings/python 语句块） | %d |" % (src_lang, block_totals["say"]))
    w("| `translate %s python:` | %d |" % (src_lang, block_totals["python"]))
    if block_totals["other-lang"]:
        w("| 其它语言块（原样） | %d |" % block_totals["other-lang"])
    w("")
    w("细节：")
    w("")
    def _blocknote(r):
        if r.blocks["python"]:
            return "（%d 个 python 块）" % r.blocks["python"]
        if r.blocks["say"]:
            return "（%d 个 say 块）" % r.blocks["say"]
        return "（空占位，无任何块）"

    w("- 有 strings 块的文件：%d / %d；无 strings 块的文件：%s"
      % (n_strings, len(results),
         "、".join("`%s`%s" % (r.rel, _blocknote(r))
                  for r in results if not r.blocks["strings"]) or "无"))
    say_total = block_totals["say"]
    say_lines = sum(r.says for r in results)
    w("- `%s <id>:` 块共 %d 个，识别到 %d 条说话行。原文取自上方注释。"
      % (src_lang, say_total, say_lines))
    w("")
    w("## 3. 生成规则（实现即此）")
    w("")
    w("| 源 | 目标 | 处理 |")
    w("|---|---|---|")
    w("| `translate %s strings:` | `translate %s strings:` | `old` 原样；`new` = 中文 + `\\n{size=-6}{color=#9c8f81}` + 英文 + `{/color}{/size}` |" % (src_lang, lang))
    w("| `translate %s <id>:` | `translate %s <id>:` | 注释/代码行原样；说话行同样追加英文（英文取自上方 `# <原文>` 注释） |" % (src_lang, lang))
    w("| `translate %s python:` / style 等 | `translate %s python:` | 整块原样镜像 |" % (src_lang, lang))
    w("")
    w("- 多行译文：源字面量用 `\\n` 表达换行，追加点在字面量最末尾 = 最后一行之后。")
    w("- 转义：**直接复用源字面量的原始内文**（中文与英文都是），因此输出字面量与原文件同一套转义规则，"
      "`\\` / `\"` / `\\n` / `[var]` 插值语义全部保持不变；`{...}` 标签原样保留。"
      "需要规范化英文转义时用 `--escape-english`，并在引擎里复查插值。")
    w("- 跳过追加英文（块仍生成，`new` = 中文原样）：")
    w("")
    w("| 跳过类别 | 条数 |")
    w("|---|---|")
    for k in (SKIP_EMPTY, SKIP_SAME, SKIP_NO_CJK, SKIP_UI):
        w("| %s | %d |" % (SKIP_LABEL[k], stats["skipped:" + k]))
    w("| **合计** | **%d** |" % skipped_total)
    w("")
    w("## 4. 抽样（随机 %d 条，before → after）" % len(build_res["picks"]))
    w("")
    for i, (f, kind, ln, before, after) in enumerate(build_res["picks"], 1):
        w("**%d. `%s:%d`（%s）**" % (i, f, ln, "strings new" if kind == "new" else "say 行"))
        w("")
        w("- before：`%s`" % clip(before))
        w("- after ：`%s`" % clip_tail(after))
        w("")
    w("## 5. 逐文件条目数（目标 = 源）")
    w("")
    w("| 文件 | 行数 | 改动行 | 块（strings/say/python） | 条目 | 追加 | 跳过 |")
    w("|---|---|---|---|---|---|---|")
    for r in results:
        w("| `%s` | %d | %d | %d/%d/%d | %d | %d | %d |"
          % (r.rel, r.lines_in, getattr(r, "changed_lines", 0),
             r.blocks["strings"], r.blocks["say"], r.blocks["python"],
             r.entries, r.appended, sum(r.skipped.values())))
    w("")
    w("## 6. 源文本自带的花括号不配平（原样保留）")
    w("")
    if brace_pre_total:
        for r in results:
            for ln, txt in r.brace_pre:
                w("- `%s:%d`（Δ=%d）：`%s`" % (r.rel, ln, brace_delta(txt), clip(txt, 120)))
    else:
        w("- 无")
    w("")
    w("## 7. 直接写入源码的中文与翻译目录的覆盖范围（估算）")
    w("")
    bd = build_res["boundary"]
    w("- 源码内联中文（非 tl 的 .rpy 含中文字面量）：**%d** 条 / %d 个文件"
      % (bd["source_inline_literals"], bd["source_files"]))
    w("- tl 条目：%d；其中 `old` 仍在同名源码出现的条目 %d（全部命中的文件 %d 个）；"
      "其它条目 %d。该估算不代表引擎实际命中情况。" % (bd["tl_pairs"], bd["tl_dead_old_in_stage_source"],
                      bd["tl_dead_files_all"], bd["tl_live_pairs"]))
    w("- 双语模式下仍纯中文的文本单元占比估计：**%.1f%%**" % (bd["source_share_estimate"] * 100))
    w("")
    w("## 8. 错误清单")
    w("")
    if errors:
        for e in errors[:80]:
            w("- %s" % e)
        if len(errors) > 80:
            w("- …… 另有 %d 条（见 selfcheck.json）" % (len(errors) - 80))
    else:
        w("- 无")
    w("")
    with open(os.path.join(out_root, "selfcheck_ZH.md"), "wb") as f:
        f.write("\n".join(L).encode("utf-8"))

    # ---------------- README_ZH.md
    R = []
    a = R.append
    a("# 双语对照生成结果")
    a("")
    a("从 `game/tl/%s/` 生成 `tree/tl/%s/`，镜像 %d 个脚本，另有 %d 个补充文件。"
      % (src_lang, lang, len(rpy_rel), len(extra_results)))
    a("识别 %d 条，追加原文 %d 条，跳过 %d 条。自检：%s。"
      % (total_entries, appended, skipped_total, "通过" if ok else "失败"))
    a("逐文件计数、保留项和抽样见 `selfcheck_ZH.md`，完整诊断见 `selfcheck.json`。")
    a("")
    a("## 合并到测试副本前")
    a("")
    a("1. 核查条目数、转义、插值与标签。源码内直接写入的中文没有对应原文时仍显示中文。")
    a("2. 不追加原文的文件名：%s。另行核对树外翻译块与字体等未复制资源。"
      % ("、".join(build_res.get("no_append", [])) or "无"))
    if not screens_info:
        a("3. 未找到 screens.rpy，请自行在语言设置中添加目标语言。")
    elif screens_info["inserted"]:
        a("3. 对照 `screens.rpy.diff` 审核按钮和回调，再合并 `screens.rpy`。")
    else:
        a("3. %s。请核对实际的语言设置页。" % (screens_info.get("error") or screens_info.get("note")))
    a("4. 在隔离游戏副本中合并翻译目录，用匹配的 SDK 检查脚本，再切换语言查看对白、菜单和窄按钮。")
    a("")
    with open(os.path.join(out_root, "README_ZH.md"), "wb") as f:
        f.write("\n".join(R).encode("utf-8"))

    return ok, L


# ---------------------------------------------------------------- main

def main(argv=None):
    ap = argparse.ArgumentParser(
        description="把 tl/<src>/ 镜像成 tl/<lang>/ 双语对照树，并生成打过语言开关补丁的 screens.rpy 副本。"
    )
    ap.add_argument("--stage-game", required=True, help="只读输入：stage 的 game/ 目录")
    ap.add_argument("--out", required=True, help="可写输出根目录")
    ap.add_argument("--src-lang", default="chinese")
    ap.add_argument("--lang", default="bilingual")
    ap.add_argument("--samples", type=int, default=10)
    ap.add_argument("--seed", type=int, default=42)
    ap.add_argument("--escape-english", action="store_true",
                    help="英文原文走 unescape→规范化转义（默认复用原文转义）")
    ap.add_argument("--extra-strings", action="append", default=[], metavar="RPY",
                    help="额外输入（可重复）：stage 内某个 .rpy（相对 --stage-game 或绝对路径），"
                         "只抽取其中的 `translate <src-lang> strings:` 块并双语化"
                         "（自动跳过同文件已有 `translate <lang> strings:` 覆盖的 old 键），"
                         "输出到 tree/tl/<lang>/<basename>")
    ap.add_argument("--no-append", action="append", default=[], metavar="NAME",
                    help="在默认清单（%s）之外追加「不追加英文」的文件名（可重复）："
                         "命中文件仍生成 translate %s 块，但 new 保持纯中文"
                         % (", ".join(DEFAULT_NO_APPEND), "bilingual"))
    ns = ap.parse_args(argv)

    stage_game = os.path.abspath(ns.stage_game)
    out_root = os.path.abspath(ns.out)
    if not os.path.isdir(stage_game):
        raise SystemExit("stage game 目录不存在: %s" % stage_game)
    if not os.path.isdir(out_root):
        os.makedirs(out_root)

    print("源 tl 树: %s" % os.path.join(stage_game, "tl", ns.src_lang))
    print("输出根  : %s" % out_root)

    no_append = list(DEFAULT_NO_APPEND) + list(ns.no_append)
    res = build(stage_game, out_root, ns.src_lang, ns.lang,
                ns.samples, ns.seed, ns.escape_english,
                extra_strings=ns.extra_strings, no_append=no_append)
    screens_info = patch_screens(stage_game, out_root, ns.lang, ns.src_lang)
    ok, _ = write_reports(stage_game, out_root, ns.src_lang, ns.lang, res, screens_info)

    stats = res["stats"]
    print("")
    print("输出文件: %d 个 .rpy（镜像 %d + 补充 %d；未复制非 rpy 资源: %s）"
          % (len(res["results"]), len(res["rpy_rel"]), len(res.get("extra_results", [])),
             res["asset_rel"] or "无"))
    for _e in res.get("extra_files", []):
        if _e.get("written", True):
            _skip_note = (
                "，跳过同文件已有 %s 键 %d 条" % (ns.lang, _e["skipped_existing_target"])
                if _e.get("skipped_existing_target")
                else ""
            )
            print("补充块  : %s → %s（%d 条%s）"
                  % (_e["src"], _e["out"], _e["entries"], _skip_note))
        else:
            print("补充块  : %s → 跳过写出（同文件已有 %s 键 %d 条，0 条新增）"
                  % (_e["src"], ns.lang, _e.get("skipped_existing_target", 0)))
    print("不追加英文（UI）: %s" % (", ".join(res.get("no_append", [])) or "无"))
    bt = res["block_totals"]
    print("块型: strings=%d, 语句块=%d, python=%d, 其它语言块=%d"
          % (bt["strings"], bt["say"], bt["python"], bt["other-lang"]))
    print("条目: %d；追加英文 %d；跳过 %d %s"
          % (res["total_entries"], stats["appended"],
             sum(v for k, v in stats.items() if k.startswith("skipped:")),
             {k.split(':', 1)[1]: v for k, v in stats.items() if k.startswith("skipped:")}))
    print("逐文件条目数比对: %s"
          % ("全部相等" if not res["mismatch"] else res["mismatch"][:5]))
    if screens_info:
        print("screens.rpy: inserted=%s anchor_line=%s added_lines=%s"
              % (screens_info["inserted"], screens_info["anchor_line"],
                 screens_info.get("added_lines")))
    print("自检: %s" % ("通过" if ok else "有失败项"))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
