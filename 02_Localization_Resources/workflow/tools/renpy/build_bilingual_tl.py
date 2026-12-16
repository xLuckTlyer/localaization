#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""SampleRenPy 双语对照（bilingual）tl 树生成器。

做什么
    输入一个发布 stage 的 `game/` 目录（内含 `tl/chinese/` 与 `screens.rpy`），输出：
      1. 镜像的 `tl/bilingual/` 树：`translate chinese …` → `translate bilingual …`，
         每条译文的 new 字面量末尾追加「弱化小字英文原文」；
      2. 打过语言开关补丁的 `screens.rpy` 副本（仅多一行「双语对照」按钮）；
      3. 自检报告（README_ZH.md / selfcheck_ZH.md / selfcheck.json / screens.rpy.diff）。

为什么这样写
    * `tl/chinese/` 是机翻流水线的产物，块型混杂（strings 块 / say 块 / python 块）：
      解析器按实测块型逐行处理，不做「单一格式」假设。
    * 全部 56650 个字符串字面量都是单行双引号字面量（实测），因此按行处理即可，
      且**不做转义解码/再编码**：英文原文直接复用 `old` 字面量的原始内文（已经
      是合法 rpy 转义），中文部分原样保留。实测全量 round-trip 有 1 条字面量会失真
      （`areas/whitemarshes02helvius.rpy` 里一个笔误的 `\\你` 转义），所以复用原文
      比「unescape 再 escape」严格更安全。
    * 生成进游戏的 .rpy 只含 translate 块与注释，无任何可执行逻辑，py2.7 / Ren'Py 7.5.2
      语法兼容。

用法
    python tools/build_bilingual_tl.py \\
        --stage-game <stage>/game \\
        --out <输出根> \\
        [--src-lang chinese] [--lang bilingual] \\
        [--samples 10] [--seed 20261023] [--escape-english] \\
        [--extra-strings <stage 内 .rpy> ...]

参数
    --stage-game      只读输入：某个 stage 的 game/ 目录（必需）
    --out             可写输出根（必需，会自动创建 tree/ 子目录）
    --src-lang        源语言标识，默认 chinese（对应 tl/chinese/）
    --lang            目标语言标识，默认 bilingual（对应 tl/bilingual/，
                      引擎里是合法的 Language("bilingual")）
    --samples         抽样打印条数，默认 10
    --seed            抽样随机种子，默认 20261023（可复现）
    --escape-english  把英文原文 unescape 后再规范转义（`"` / `\\` / 换行 / `[`→`[[`）。
                      默认关闭：复用原文原始转义，保住原文里 `[var]` 插值的语义。
    --extra-strings   额外输入（可重复）：stage 内某个 .rpy（如 00_zh_default_language.rpy）。
                      只抽取其中 `translate <src-lang> strings:` 块并按同一规则双语化，
                      输出到 `tree/tl/<lang>/<basename>`；块外内容（init python 等）不复制。

退出码
    0 全部自检通过；1 有断言失败（报告照写，详见 stdout 与 selfcheck_ZH.md）。

注意
    只读 stage，不 git 操作，不联网。除 --out 目录外不写任何文件。
"""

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
    """
    text, has_bom = read_source(src_path)
    lines = split_lines(text)

    out = [
        "# 双语对照补充块：源自 game/%s 的 `translate %s strings:`（由 build_bilingual_tl.py "
        "--extra-strings 生成，勿手改）" % (src_rel, src_lang),
    ]
    in_block = False
    pending_old = None

    for idx, (body, eol) in enumerate(lines):
        lineno = idx + 1

        m = HDR_RE.match(body)
        if m:
            if m.group(1) == src_lang and m.group(2) == "strings":
                in_block = True
                result.blocks["strings"] += 1
                out.append("translate %s strings:%s" % (lang, eol))
            else:
                in_block = False
            pending_old = None
            continue

        if not in_block:
            continue

        # 顶格的非空行 = 块结束（后面的内容不复制）
        if body.strip() and not body[:1].isspace():
            in_block = False
            pending_old = None
            continue

        lm = LIT_RE.match(body)
        if lm:
            indent, kind, gap, inner = lm.group(1), lm.group(2), lm.group(3), lm.group(4)
            if kind == "old":
                pending_old = inner
                out.append("%sold%s\"%s\"%s" % (indent, gap, inner, eol))
                continue
            result.entries += 1
            zh_raw = inner
            en_raw = pending_old
            pending_old = None
            if en_raw is None:
                result.errors.append("L%d: new 之前没有 old，原样保留" % lineno)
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
            if brace_delta(zh_raw) != 0:
                result.brace_pre.append((lineno, zh_raw))
            if brace_delta(new_inner) != brace_delta(zh_raw):
                result.errors.append(
                    "L%d: 追加后花括号计数变化（%d → %d）"
                    % (lineno, brace_delta(zh_raw), brace_delta(new_inner))
                )
            out.append("%snew%s\"%s\"%s" % (indent, gap, new_inner, eol))
            continue

        # 块内注释/空行原样保留
        out.append(body + eol)

    result.lines_in = len(lines)
    result.lines_out = len(out)
    if not result.blocks["strings"]:
        result.errors.append("未找到 `translate %s strings:` 块" % src_lang)
    return "\n".join(out), has_bom


# ---------------------------------------------------------------- 目录级构建

def scan_blocks(paths):
    """块型普查：按实测形态统计块类型与条目数（只统计源语言块）。"""
    stats = collections.Counter()
    for p in paths:
        for line in open(p, "rb").read().decode("utf-8-sig").split("\n"):
            line = line.rstrip("\r")
            m = HDR_RE.match(line)
            if not m:
                continue
            stats["header:%s:%s" % (m.group(1), m.group(2))] += 1
    return stats


def _count_strings_block_pairs(text, src_lang):
    """只统计 `translate <src_lang> strings:` 块内的 old/new 对数（补充块的同口径校验）。"""
    old = new = 0
    in_block = False
    for body in text.replace("\r\n", "\n").split("\n"):
        m = HDR_RE.match(body)
        if m:
            in_block = (m.group(1) == src_lang and m.group(2) == "strings")
            continue
        if not in_block:
            continue
        if body.strip() and not body[:1].isspace():
            in_block = False
            continue
        lm = LIT_RE.match(body)
        if lm:
            if lm.group(2) == "old":
                old += 1
            else:
                new += 1
    return old, new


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
    # 分两遍：先转换拿全部样本池，再抽 10 条（保证抽样覆盖全树而非前几个文件）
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
        write_output(os.path.join(tree_out, rel), text_out, has_bom)
        results.append(res)
        extra_results.append(res)
        extra_files.append({
            "src": src_rel,
            "out": rel,
            "entries": res.entries,
            "appended": res.appended,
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
            # 补充块只取 strings 块：源侧同口径计数（仅 strings 块内的 old/new）
            s_old, s_new = _count_strings_block_pairs(src_txt, src_lang)
            s_hdr = 1 if s_old or s_new else 0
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
    """量化「codex 源码替换路线在双语模式下仍纯中文」的规模（估计值，方法见 README）。

    方法：
      * codex 侧 = stage 里非 tl 的 .rpy 中「含中文字符的字符串字面量」条数——这些
        文本直接写在源码里，没有 old/new 对，双语模式拿不到英文原文。
      * tl 侧 = tl 树的 old/new 对数；其中 old（英文）仍出现在 stage 同名源码文件里的
        条目，说明该处源码已被 codex 直接写成中文，tl 映射在运行时不再命中（死条目），
        单列出来。
    """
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
        "codex_inline_literals": src_cjk,
        "codex_files": len(src_files),
        "tl_pairs": total_pairs,
        "tl_dead_old_in_stage_source": dead_old,
        "tl_dead_files_all": dead_files,
        "tl_live_pairs": live,
        "codex_share_estimate": round(share, 4),
    }


# ---------------------------------------------------------------- screens.rpy

CN_BTN_RE = re.compile(
    r'^(?P<indent>[ \t]*)textbutton\s+"简体中文"\s+action\s+'
    r"\[\s*Function\(_zh_mark_lang_chosen\)\s*,\s*Language\(\"chinese\"\)\s*\]\s*$"
)
BILINGUAL_BTN = 'textbutton "双语对照" action [Function(_zh_mark_lang_chosen), Language("bilingual")]'


def patch_screens(stage_game, out_root, lang):
    src = os.path.join(stage_game, "screens.rpy")
    if not os.path.isfile(src):
        return None
    text, has_bom = read_source(src)
    lines = text.split("\n")
    already = any("双语对照" in ln for ln in lines)
    idx = None
    for i, ln in enumerate(lines):
        if CN_BTN_RE.match(ln.rstrip("\r")):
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
    body = anchor[:-1] if eol else anchor
    indent = CN_BTN_RE.match(body).group("indent")
    new_line = indent + BILINGUAL_BTN + eol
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
    w("生成器：`SampleRenPy/tools/build_bilingual_tl.py`　|　源 stage：`%s`" % stage_game)
    w("")
    w("## 1. 结论")
    w("")
    w("- 自检总判定：**%s**" % ("通过" if ok else "**有失败项**"))
    w("- 输出文件数：%d（镜像 %d + `--extra-strings` 补充 %d）"
      % (len(results), len(rpy_rel), len(extra_results)))
    for _e in extra_files:
        w("- 补充块：`%s` → `%s`（%d 条 old/new）"
          % (_e["src"], _e["out"], _e["entries"]))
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
            return "（%d 个 python 块：字体链）" % r.blocks["python"]
        if r.blocks["say"]:
            return "（%d 个 say 块，仅 `nvl clear`）" % r.blocks["say"]
        return "（空占位，无任何块）"

    w("- 有 strings 块的文件：%d / %d；无 strings 块的文件：%s"
      % (n_strings, len(results),
         "、".join("`%s`%s" % (r.rel, _blocknote(r))
                  for r in results if not r.blocks["strings"]) or "无"))
    say_total = block_totals["say"]
    say_lines = sum(r.says for r in results)
    w("- `%s <id>:` 块共 %d 个，块内说话行（say 语句）**%d** 条 —— 本 stage 的 id 块全部只含 "
      "`# nvl clear` 注释 + `nvl clear` 代码行，真正对白全部走 strings 块；生成器仍实现了说话行路径"
      "（英文取自该行上方的 `# <原文>` 注释），供后续 stage 出现说话行时直接可用。"
      % (src_lang, say_total, say_lines))
    w("")
    w("## 3. 生成规则（实现即此）")
    w("")
    w("| 源 | 目标 | 处理 |")
    w("|---|---|---|")
    w("| `translate %s strings:` | `translate %s strings:` | `old` 原样；`new` = 中文 + `\\n{size=-6}{color=#9c8f81}` + 英文 + `{/color}{/size}` |" % (src_lang, lang))
    w("| `translate %s <id>:` | `translate %s <id>:` | 注释/代码行原样；说话行同样追加英文（英文取自上方 `# <原文>` 注释） |" % (src_lang, lang))
    w("| `translate %s python:` / style 等 | `translate %s python:` | 整块原样镜像（字体链在双语态同样生效） |" % (src_lang, lang))
    w("")
    w("- 多行译文：源字面量用 `\\n` 表达换行，追加点在字面量最末尾 = 最后一行之后。")
    w("- 转义：**直接复用源字面量的原始内文**（中文与英文都是），因此输出字面量与原文件同一套转义规则，"
      "`\\` / `\"` / `\\n` / `[var]` 插值语义全部保持不变；`{...}` 标签原样保留。"
      "（为什么要复用而不是重新转义：全量 56,650 条字面量里有 1 条带笔误转义 `\\你`，"
      "unescape→escape 往返会改动它，复用原文零失真。需要强制规范化时用 `--escape-english`。）")
    w("- 跳过追加英文（块仍生成，`new` = 中文原样）：")
    w("")
    w("| 跳过类别 | 条数 |")
    w("|---|---|")
    for k in (SKIP_EMPTY, SKIP_SAME, SKIP_NO_CJK):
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
    w("## 7. 已知边界量化（codex 源码替换路线）")
    w("")
    bd = build_res["boundary"]
    w("- 源码内联中文（非 tl 的 .rpy 含中文字面量）：**%d** 条 / %d 个文件"
      % (bd["codex_inline_literals"], bd["codex_files"]))
    w("- tl 条目：%d；其中英文 `old` 仍出现在 stage 同名源码里的死条目 %d（整文件全死 %d 个）；"
      "**有效 %d**" % (bd["tl_pairs"], bd["tl_dead_old_in_stage_source"],
                      bd["tl_dead_files_all"], bd["tl_live_pairs"]))
    w("- 双语模式下仍纯中文的文本单元占比估计：**%.1f%%**" % (bd["codex_share_estimate"] * 100))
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
    a("# 双语对照（bilingual）模式 — 生成物说明")
    a("")
    a("由 `SampleRenPy/tools/build_bilingual_tl.py` 从 r10 stage **只读**生成；"
      "本目录全部为 local-only 产物，不进版本库、不提交。")
    a("")
    a("## 用法")
    a("")
    a("```bash")
    a("python SampleRenPy/tools/build_bilingual_tl.py \\")
    a("    --stage-game \"<stage>/game\" \\")
    a("    --out \"<输出根>\" \\")
    a("    --extra-strings \"00_zh_default_language.rpy\"")
    a("```")
    a("")
    a("可选：`--src-lang chinese`（默认）、`--lang bilingual`（默认）、`--samples 10`、"
      "`--seed 20261023`、`--escape-english`；`--no-append`（可重复，默认已含 "
      "`screens.rpy` / `common.rpy` / `options.rpy`）指定「UI 文件：块照常生成但 new 保持纯中文」；"
      "`--extra-strings`（可重复）额外把 stage 内"
      "指定文件的 `translate chinese strings:` 块双语化（路径相对 `--stage-game` 或绝对路径；"
      "输出到 `tree/tl/<lang>/` 下同名文件）。退出码 0 = 自检全通过。")
    a("")
    a("## 产物布局")
    a("")
    a("```")
    a("<输出根>/")
    a("├── tree/tl/bilingual/…       # 镜像 tl/chinese/ 的 .rpy（%d 个文件 = 镜像 %d + 补充 %d）"
      % (len(results), len(rpy_rel), len(extra_results)))
    a("├── screens.rpy               # 只多一行「双语对照」按钮")
    a("├── screens.rpy.diff          # 该副本相对 stage 的 unified diff")
    a("├── README_ZH.md              # 本文件")
    a("├── selfcheck_ZH.md           # 自检证据（块型普查/逐文件条目/抽样/错误清单）")
    a("└── selfcheck.json            # 同上，机器可读")
    a("```")
    a("")
    a("## 块型普查（r10 `tl/chinese/` 实测）")
    a("")
    a("| 块类型 | 数量 | 说明 |")
    a("|---|---|---|")
    a("| `translate %s strings:` | %d | `old`/`new` 对，全部 %d 条译文的载体 |"
      % (src_lang, block_totals["strings"], total_entries))
    a("| `translate %s <id>:` | %d | 语句块；本版**全部只含 `# nvl clear` + `nvl clear`**，"
      "块内说话行 0 条（对白全部走 strings 块）；生成器仍实现说话行路径 |"
      % (src_lang, block_totals["say"]))
    a("| `translate %s python:` | %d | 字体链块（`gui.*_font`），原样镜像 |"
      % (src_lang, block_totals["python"]))
    a("")
    a("文件：%d 个 `.rpy`（镜像 %d + `--extra-strings` 补充 %d；有 strings 块 %d 个；"
      "`style.rpy` 仅 python 块；`Remaining_Dictionary.rpy` 为空占位）"
      "+ `SourceHanSansLite.ttf` 1 个（不复制，见边界 3）。"
      "字面量形态实测：%d 条 `old` + %d 条 `new` 全部是**单行双引号字面量**，无三引号/多行字面量，"
      "因此按行处理即完备。"
      % (len(results), len(rpy_rel), len(extra_results), n_strings,
         build_res["total_old"], build_res["total_new"]))
    a("")
    a("## 生成规则")
    a("")
    a("- `translate %s strings:` → `translate %s strings:`：`old` 原样；"
      "`new` = 中文 + `\\n{size=-6}{color=#9c8f81}` + 英文 + `{/color}{/size}`。"
      % (src_lang, lang))
    a("- `translate %s <id>:`（语句块）→ `translate %s <id>:`：注释与代码行原样；"
      "说话行按同一规则追加英文，英文取自该行上方的 `# <原文>` 注释。"
      % (src_lang, lang))
    a("- `translate %s python:` / style 等非 strings 块 → 原样镜像成 `translate %s …:`，"
      "字体链（`gui.*_font = SourceHanSansLite.ttf`）在双语态同样生效，与中文态等价。" % (src_lang, lang))
    a("- 布局：`tl/bilingual/` 镜像 `tl/chinese/` 的相对路径与文件名，逐文件条目数相等（自检断言）。")
    a("- **UI 文件不追加英文**（`--no-append`，默认 `%s`）：这些文件仍生成 "
      "`translate %s …` 块（否则双语态会回落到英文原文），但 `new` 保持纯中文、"
      "不加 `\\n{size=-6}{color=#9c8f81}…` 尾行——双语只挂游戏内容，设置页/主菜单/引擎界面保持中文。"
      % ("` / `".join(build_res.get("no_append", [])) or "无", lang))
    a("- `--extra-strings <stage 内 .rpy>`：只取该文件的 `translate %s strings:` 块，"
      "按同一规则追加英文，输出到 `tree/tl/%s/<basename>`；块外内容（`init python` 等）不复制，"
      "因此不会把可执行逻辑带进 tl 树。" % (src_lang, lang))
    a("")
    a("### 跳过追加英文（块仍生成，`new` = 中文原样）")
    a("")
    a("| 类别 | 判定 | 条数 |")
    a("|---|---|---|")
    a("| 空译文 | `new \"\"` | %d |" % stats["skipped:" + SKIP_EMPTY])
    a("| 译文=原文 | 中文与英文字面量逐字符相同 | %d |" % stats["skipped:" + SKIP_SAME])
    a("| 译文无中文 | 不含汉字/假名/CJK 标点/全角字符（纯 `{i}` 标签、`[var]`、数字、符号） | %d |"
      % stats["skipped:" + SKIP_NO_CJK])
    a("| UI 文件不追加英文 | 文件名命中 `--no-append` 清单，`new` 保持纯中文 | %d |"
      % stats["skipped:" + SKIP_UI])
    a("")
    a("合计跳过 **%d** 条；追加 **%d** 条 / 全部 %d 条 = 追加率 **%.2f%%**。"
      % (skipped_total, appended, total_entries, covered * 100))
    a("")
    a("### 转义")
    a("")
    a("英文与中文都**直接复用源字面量的原始内文**：输出字面量与源文件同一套转义规则，"
      "`\\\\`、`\"`、`\\n`、`[var]` 插值的语义完全不变（`[var]` 不做 `[[` 二次转义——它本来就是"
      "引擎插值，双语行应与原文渲染一致）。`{...}` 文本标签原样保留，样式与中文态一致。"
      "需要强制规范化重转义的场景用 `--escape-english`。")
    a("")
    a("## 语法安全性")
    a("")
    a("生成物与源文件**逐行同构**：行数不变、行尾符不变、未改动的行逐字节相同"
      "（自检逐行断言），唯一变化是块头的语言标识（`chinese` → `bilingual`）与 `new`/"
      "说话行字面量末尾追加的尾巴；生成内容只含 translate 块与注释，无任何可执行逻辑，"
      "py2.7 / Ren'Py 7.5.2 语法兼容。源树（r10）已在引擎内验证可加载，故生成树语法等价。"
      "本机无 Ren'Py SDK，未跑引擎内 `lint`；如需最终确认，在装好游戏的机器上把"
      "`tree/tl/bilingual/` 与 `screens.rpy` 拷入后启动一次即可（设置页应出现第三个语言按钮）。")
    a("")
    a("## 自检")
    a("")
    a("见 `selfcheck_ZH.md` / `selfcheck.json`，覆盖：块型普查、逐文件条目数比对（= 源树；"
      "`--extra-strings` 补充块按「仅 strings 块」同口径比对）、"
      "行级保真（行数不变、未改动行逐字节相同、行尾符不变）、追加尾巴花括号配平、"
      "随机 10 条 before/after 抽样、跳过分类计数、screens.rpy diff。")
    a("")
    a("## 已知边界（v1 明确接受）")
    a("")
    bd = build_res["boundary"]
    a("1. **codex 源码替换路线的文本不经 tl 机制**：本补丁直接改写源码里的字符串字面量"
      "（`$ custom1 = \"…\"` 这类变量、结局/食谱等内联串），这类文本没有 `old/new` 对，"
      "双语模式拿不到英文原文，**仍显示纯中文**。v1 明确接受，规模用实测估计：")
    a("   - 源码内联中文：stage 内 **非 tl** 的 `.rpy` 里含中文字面量 **%d** 条（%d 个文件）；"
      % (bd["codex_inline_literals"], bd["codex_files"]))
    a("   - tl 侧有效条目：%d 条 `old/new` 对中，%d 条的英文 `old` 仍出现在 stage 同名源码里"
      "（源码已被直接改成中文，tl 映射运行时不再命中，计为死条目），**有效 %d 条**；"
      % (bd["tl_pairs"], bd["tl_dead_old_in_stage_source"], bd["tl_live_pairs"]))
    a("   - 占比估计（文本单元口径）：`%d / (%d + %d)` ≈ **%.1f%%** 的文本在双语模式下仍纯中文。"
      % (bd["codex_inline_literals"], bd["codex_inline_literals"],
         bd["tl_live_pairs"], bd["codex_share_estimate"] * 100))
    a("   - 口径说明：按「字符串字面量条数」计（非字符数），源码侧含 `$ var = \"…\"` 变量串与"
      "少量界面/时间串；不含被打包规则排除的资源。这是估计值，用于给测试群一个量级认知。")
    a("2. **`game/00_zh_default_language.rpy` 里的 chinese strings 需显式纳入**："
      "文件里有 `Language:` / `Basic` / `Pixel` 三条映射，不在 `tl/chinese/` 树内，"
      "默认镜像流程覆盖不到。用 `--extra-strings 00_zh_default_language.rpy` 时由生成器把"
      "该文件的 `translate chinese strings:` 块双语化，输出 `tree/tl/bilingual/00_zh_default_language.rpy`"
      "（3 条 old/new，规则与其它条目完全一致；块外的 `init python` 逻辑不复制）。不传该参数时"
      "不生成此文件，双语态设置页这几个标签回落英文原文。")
    a("3. **`tl/chinese/SourceHanSansLite.ttf` 不复制到 `tl/bilingual/`**：实测该字体只是"
      "冗余资源——中文态真正的字体链是根级 `munro.ttf` / `philosopher.ttf`（已被替换成 CJK 版，"
      "style 语句在 translate 块之前就捕获了它们），`tl/chinese/style.rpy` 的 `gui.*` 赋值仅作"
      "对齐。双语态沿用同一根级字体，故不需要字体文件副本。")
    a("4. **紧凑按钮里的英文可能挤出原有版式**（如角色页 `textbutton _(\"Pneuma: 0/5\")` 这类"
      "固定尺寸小按钮）：双语行会让控件变高/变宽，属视觉边界，不影响流程。")
    a("5. **TTS/自动朗读会把中英念两遍**（双语行是一整串文本）：测试群用不到自动朗读，"
      "v1 不处理。")
    a("6. **`screens.rpy` 副本只加一行**：`textbutton \"双语对照\"`，缩进与「简体中文」行对齐；"
      "其余字节不动（diff 见 `screens.rpy.diff`）。该按钮标签是语言自名，不做翻译。")
    a("")
    a("## 安装到游戏（人工步骤，本工具不执行）")
    a("")
    a("1. 把 `tree/tl/bilingual/` 拷到游戏 `game/tl/bilingual/`；")
    a("2. 用 `screens.rpy` 覆盖游戏 `game/screens.rpy`（或按 diff 手工加那一行）；")
    a("3. 设置页语言行出现三项：English / 简体中文 / 双语对照。")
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
    ap.add_argument("--seed", type=int, default=20261023)
    ap.add_argument("--escape-english", action="store_true",
                    help="英文原文走 unescape→规范化转义（默认复用原文转义）")
    ap.add_argument("--extra-strings", action="append", default=[], metavar="RPY",
                    help="额外输入（可重复）：stage 内某个 .rpy（相对 --stage-game 或绝对路径），"
                         "只抽取其中的 `translate <src-lang> strings:` 块并双语化，"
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
    screens_info = patch_screens(stage_game, out_root, ns.lang)
    ok, _ = write_reports(stage_game, out_root, ns.src_lang, ns.lang, res, screens_info)

    stats = res["stats"]
    print("")
    print("输出文件: %d 个 .rpy（镜像 %d + 补充 %d；未复制非 rpy 资源: %s）"
          % (len(res["results"]), len(res["rpy_rel"]), len(res.get("extra_results", [])),
             res["asset_rel"] or "无"))
    for _e in res.get("extra_files", []):
        print("补充块  : %s → %s（%d 条）"
              % (_e["src"], _e["out"], _e["entries"]))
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
