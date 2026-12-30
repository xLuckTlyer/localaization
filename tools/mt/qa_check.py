#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""本地确定性 QA 硬门禁 + 合并导出 ParaTranz 格式初稿 JSON。

纯 Python 3 标准库，零外部依赖。
硬错误（FAIL）：
  - E_MISSING_ID         缺译条目
  - E_EXTRA_ID           计划外未知 ID
  - E_EMPTY              译文为空或全空白
  - E_MARK_MISMATCH      占位符或非 <br> 富文本/XML 转义标签（含 <<...>> / %var% / {...} / %s / <tag> / &lt;tag&gt; / [tag] / \\n）的多重集合计数与原文不一致（--ignore-bracket-labels 可豁免非 BBCode 的可译方括号文本标签）
警告（WARN）：
  - W_BR_DIFF            <br> / &lt;br&gt; 数量与原文不一致（--strict-newline 升级为 FAIL）
  - W_NEWLINE_DIFF       通用换行符数量（兼容 \\r\\n / \\r\\r\\n，容忍无配对孤立 \\r 差异）与原文不一致（--strict-newline 升级为 FAIL）
  - W_NUM_MISSING        原文数字在译文中缺失（先剥离标签与 URL 并解转义 HTML 实体，避免 &#8217; 等实体误报）
  - W_NUM_WORD_DROPPED   仅在 --compare-baseline 配对差分模式触发：原文含独立英文基数词 two..ten（排除 one），旧稿含对应数字/中文数字而新稿全部丢失
  - W_EN_RESIDUAL        去标签后仍有连续 3 个及以上英文词残留
  - W_NON_LATIN_RESIDUAL 译文含非拉丁外文漏译残留（西里尔无条件检测；日文假名/韩文谚文仅当原文含同语种字符时检测）
  - W_ZERO_CJK_TRANSLATION 去标签/URL/纯数字后含拉丁或西里尔字母且完全不含汉字（未被 W_EN_RESIDUAL/W_NON_LATIN_RESIDUAL 覆盖，跳过短全大写缩写、代码/路径/camelCase 及已知术语；--no-zero-cjk-check 可关闭）
  - W_IME_PINYIN_LEAK    两汉字间紧贴 2–8 位小写合法汉语拼音音节（R4：1–2 音节或 zh/ch/sh），且不在原文独立词与极小拼音碰撞白名单内（疑似输入法拼音漏键残留）
  - W_SLASH_EN_RESIDUAL  去标签后仍有斜杠包裹英文未译残留（如 `/beacon/`）
  - W_STYLE_DELIM_DIFF   成对 `/斜体/` 或 `*强调*` 片段数量与原文不一致
  - W_PUNCT_STYLE        去标签后中文正文残留英文半角直双引号 `"`
  - W_ELLIPSIS_STYLE     中文正文使用三个句号、半省略号或汉字紧邻英文三点省略号
  - W_DASH_HALF          中文正文使用半截破折号或汉字紧邻双连字符
  - W_ASCII_PUNCT_IN_ZH  汉字紧邻半角逗号、叹号或问号
  - W_CJK_EXTRA_SPACE    两个汉字之间的半角空格（--ignore-cjk-space 可关闭）
  - W_INVISIBLE_CHAR     译文含零宽/隐形控制字符（如 \\u200b/\\u200c/\\u200d/\\ufeff 等）
  - E_BYTE_LIMIT_EXCEEDED 启用 --context-byte-limit 时，译文编码长度超过 context 声明的字节上限
  - W_TERM_MISSING       A 档硬术语命中原文但译文未出现任一候选译名
  - W_TERM_COUNT_LOW     A 档硬术语在同一条原文中出现 ≥2 次，但译文主译出现次数少于原文（抓同条一对一错）
  - W_TERM_SLASH_FMT     原文以 `/term/` 斜杠形式出现 N 次且术语主译带斜杠，但译文带斜杠译名不足 N 次
"""

from __future__ import annotations

import argparse
import csv
import datetime
import hashlib
import html
import json
import re
import sys
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any

MARK_RE = re.compile(
    r"<<[^>\r\n]{1,120}>>"
    r"|%[A-Za-z_][A-Za-z0-9_]{1,48}%"
    r"|\{[^{}\r\n]{1,64}\}"
    r"|(?<!\d)%(?:\d+\$)?[-+#0]*\d*(?:\.\d+)?[hlL]?[diuoxXfFeEgGcsp](?![A-Za-z0-9_%])"
    r"|</?[A-Za-z][A-Za-z0-9_=-]*(?:[^>\r\n]{0,80})?/?>"
    r"|&lt;/?[A-Za-z][A-Za-z0-9_=-]*(?:(?!(?:&lt;|&gt;))[^\r\n]){0,80}/?&gt;"
    r"|\[/?[A-Za-z][A-Za-z0-9_=-]*(?:[^\]\r\n]{0,64})?/?\]"
    r"|\\[nrt]"
)
RAW_BR_TOKENS = frozenset({"<br>", "<br/>", "<br />"})
XML_BR_TOKENS = frozenset({"&lt;br&gt;", "&lt;br/&gt;", "&lt;br /&gt;"})
BR_TOKENS = RAW_BR_TOKENS | XML_BR_TOKENS
URL_RE = re.compile(r"https?://\S+", re.IGNORECASE)
NUMBER_RE = re.compile(r"(?<![A-Za-z0-9_])\d+(?:[.,]\d+)?(?![A-Za-z0-9_])")
EN_RUN_RE = re.compile(r"\b[A-Za-z]{2,}(?:\s+[A-Za-z]{2,}){2,}\b")
CYR_RUN_RE = re.compile(r"[\u0400-\u04FF]{2,}")
LETTER_LATIN_CYR_RE = re.compile(r"[A-Za-z\u0400-\u04FF]")
CR_LF_RUN_RE = re.compile(r"\r+\n")
BRACKET_CLOSE_TAG_RE = re.compile(r"^\[/([A-Za-z][A-Za-z0-9_-]*)\]$")
BRACKET_OPEN_TAG_RE = re.compile(r"^\[([A-Za-z][A-Za-z0-9_-]*)(?:[^\]\r\n]*)\]$")
DEFAULT_PROTECT_BRACKET_RE = re.compile(r"^\[[A-Za-z][A-Za-z0-9_-]{0,11}:(?=\S)[^\]\r\n]*\]$")
INVISIBLE_CHAR_RE = re.compile(r"[\u200b\u200c\u200d\u200e\u200f\u2060\ufeff]")
CONTEXT_UTF16_RE = re.compile(r"utf-?16(?:\s*le)?", re.IGNORECASE)
CONTEXT_UTF8_RE = re.compile(r"utf-?8", re.IGNORECASE)
CONTEXT_BYTE_LIMIT_RES: tuple[re.Pattern[str], ...] = (
    # 1) 前置上限词 + 字节/bytes（如：最大字节数: 146、限制字节数：146、UTF-8 最大字节数: 146、max_bytes=146、max_bytes <= 146）
    re.compile(
        r"(?:utf-?(?:8|16(?:\s*le)?)\s*)?(?:最大|上限|限制|不超过|最多|(?<![A-Za-z_])max(?:imum)?)[_\s-]*"
        r"(?:字节数?|bytes?)(?:[_\s-]*(?:长度|上限|限制|length|limit))?(?![A-Za-z_])\s*(?:<=|[:：=≤])?\s*(?<![A-Za-z0-9_])(\d{1,6})(?!\d)",
        re.IGNORECASE,
    ),
    # 2) 字节/bytes + 上限/限制/limit/max（如：字节数上限: 146、字节上限 <= 10、UTF-16LE byte limit: 8）
    re.compile(
        r"(?:utf-?(?:8|16(?:\s*le)?)\s*)?(?:字节数?|(?<![A-Za-z_])bytes?)[_\s-]*"
        r"(?:上限|限制|最大(?:长度)?|(?<![A-Za-z_])(?:limit|max(?:imum)?))(?![A-Za-z_])\s*(?:<=|[:：=≤])?\s*(?<![A-Za-z0-9_])(\d{1,6})(?!\d)",
        re.IGNORECASE,
    ),
    # 3) 上限词 + 数字 + [编码] + 字节/bytes（如：最大 146 UTF-8 字节、上限 8 字节）
    re.compile(
        r"(?:最大|上限|限制|不超过|最多|(?<![A-Za-z_])(?:max(?:imum)?|byte[_\s-]*limit|limit)(?![A-Za-z_]))"
        r"\s*(?:<=|[:：=≤])?\s*(?<![A-Za-z0-9_])(\d{1,6})(?!\d)\s*(?:个?\s*)?(?:utf-?(?:8|16(?:\s*le)?)\s*)?(?:字节数?|bytes?)(?![A-Za-z_])",
        re.IGNORECASE,
    ),
    # 4) 编码 + [字节] + 上限/限制/limit/max + 数字（如：UTF-16LE上限: 8、UTF-16LE limit <= 8）
    re.compile(
        r"(?<![A-Za-z_])utf-?(?:8|16(?:\s*le)?)\s*(?:字节数?|bytes?)?\s*"
        r"(?:上限|限制|(?<![A-Za-z_])(?:limit|max(?:imum)?))(?![A-Za-z_])\s*(?:<=|[:：=≤])?\s*(?<![A-Za-z0-9_])(\d{1,6})(?!\d)",
        re.IGNORECASE,
    ),
    # 5) 数字 + [编码] + 字节/bytes + 以内/上限/限制/max/limit（如：146 字节以内、8 bytes max）
    re.compile(
        r"(?<![A-Za-z0-9_])(\d{1,6})(?!\d)\s*(?:个?\s*)?(?:utf-?(?:8|16(?:\s*le)?)\s*)?(?:字节数?|bytes?)\s*"
        r"(?:以内|上限|限制|(?<![A-Za-z_])(?:max(?:imum)?|limit)(?![A-Za-z_]))",
        re.IGNORECASE,
    ),
    # 6) 显式不等号上限（<= / ≤）
    re.compile(
        r"(?:(?:utf-?(?:8|16(?:\s*le)?)\s*)?(?:字节数?|(?<![A-Za-z_])bytes?)|(?<![A-Za-z_])utf-?(?:8|16(?:\s*le)?))"
        r"\s*(?:<=|≤)\s*(?<![A-Za-z0-9_])(\d{1,6})(?!\d)",
        re.IGNORECASE,
    ),
    re.compile(
        r"(?:<=|≤)\s*(?<![A-Za-z0-9_])(\d{1,6})(?!\d)\s*(?:个?\s*)?(?:utf-?(?:8|16(?:\s*le)?)\s*)?(?:字节数?|bytes?)(?![A-Za-z_])",
        re.IGNORECASE,
    ),
)
RICH_TAG_TOKEN_RE = re.compile(
    r"<<[^>\r\n]{1,120}>>"
    r"|<(?P<rclose>/)?(?P<rname>[A-Za-z][A-Za-z0-9_-]*)(?P<rrest>(?:(?=[=\s/])[^>\r\n]{0,80})?)>"
    r"|&lt;(?P<xclose>/)?(?P<xname>[A-Za-z][A-Za-z0-9_-]*)(?P<xrest>(?:(?=[=\s/])(?:(?!(?:&lt;|&gt;))[^\r\n]){0,80})?)&gt;"
)
ZERO_CJK_CAMEL_RE = re.compile(r"[a-z][A-Z]")
ZERO_CJK_PATH_SLASH_RE = re.compile(r"[A-Za-z0-9_]/[A-Za-z0-9_]")
ZERO_CJK_FILE_EXT_RE = re.compile(r"[A-Za-z0-9_-]\.[A-Za-z][A-Za-z0-9]{0,7}$")
ZERO_CJK_DOTTED_RE = re.compile(r"[A-Za-z0-9_-]\.[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+")
ZERO_CJK_VERSION_RE = re.compile(r"^[vV]\d+(?:\.\d+)*[A-Za-z]?(?:(?:\.\.\.|-|~)[vV]\d+(?:\.\d+)*[A-Za-z]?)?$")
ZERO_CJK_ABBR_NUM_RE = re.compile(r"^[A-Za-z]{1,4}\.\d+$")
ZERO_CJK_HEX_RE = re.compile(r"^(?:0x[0-9A-Fa-f]+|#[0-9A-Fa-f]{3,8})$")
ZERO_CJK_SHORT_UPPER_RE = re.compile(r"^[A-Z]{1,4}(?:[+-]\d+)?$")
ZERO_CJK_UNIT_COMBO_RE = re.compile(r"^(?:\d+[A-Za-z]{1,4}|[A-Za-z]{1,2}\d+)$")
ZERO_CJK_KEYBIND_RE = re.compile(
    r"^(?:Ctrl|Alt|Shift|Esc|Tab|Cmd|Del|Ins|End|Home|PgUp|PgDn|Space|Enter|F\d{1,2}|[A-Z0-9])"
    r"(?:\+(?:Ctrl|Alt|Shift|Esc|Tab|Cmd|Del|Ins|End|Home|PgUp|PgDn|Space|Enter|F\d{1,2}|[A-Z0-9]))+$",
    re.IGNORECASE,
)
KANA_CHAR_RE = re.compile(r"[\u3040-\u309F\u30A0-\u30FF]")
KANA_RUN_RE = re.compile(r"[\u3040-\u309F\u30A0-\u30FF]{2,}")
HANGUL_CHAR_RE = re.compile(r"[\uAC00-\uD7AF]")
HANGUL_RUN_RE = re.compile(r"[\uAC00-\uD7AF]{2,}")
IME_PINYIN_RE = re.compile(r"(?<=[\u4e00-\u9fff])([a-z]{2,8})(?=[\u4e00-\u9fff])")
STANDALONE_LATIN_WORD_RE = re.compile(r"(?<![A-Za-z0-9_])[A-Za-z]+(?![A-Za-z0-9_])")
PINYIN_INITIAL_FRAGMENTS = frozenset({"zh", "ch", "sh"})
# 标准汉语拼音合法音节表（~410 音节，支持 1–2 音节精确切分；天然排除绝大多数英文缩写与罗马数字）
PINYIN_SYLLABLES_2PLUS = frozenset({
    "ai", "an", "ang", "ao",
    "ba", "bai", "ban", "bang", "bao", "bei", "ben", "beng", "bi", "bian", "biao", "bie", "bin", "bing", "bo", "bu",
    "ca", "cai", "can", "cang", "cao", "ce", "cen", "ceng", "cha", "chai", "chan", "chang", "chao", "che", "chen",
    "cheng", "chi", "chong", "chou", "chu", "chua", "chuai", "chuan", "chuang", "chui", "chun", "chuo", "ci", "cong",
    "cou", "cu", "cuan", "cui", "cun", "cuo",
    "da", "dai", "dan", "dang", "dao", "de", "dei", "den", "deng", "di", "dia", "dian", "diao", "die", "ding", "diu",
    "dong", "dou", "du", "duan", "dui", "dun", "duo",
    "ei", "en", "eng", "er",
    "fa", "fan", "fang", "fei", "fen", "feng", "fiao", "fo", "fou", "fu",
    "ga", "gai", "gan", "gang", "gao", "ge", "gei", "gen", "geng", "gong", "gou", "gu", "gua", "guai", "guan",
    "guang", "gui", "gun", "guo",
    "ha", "hai", "han", "hang", "hao", "he", "hei", "hen", "heng", "hm", "hng", "hong", "hou", "hu", "hua", "huai",
    "huan", "huang", "hui", "hun", "huo",
    "ji", "jia", "jian", "jiang", "jiao", "jie", "jin", "jing", "jiong", "jiu", "ju", "juan", "jue", "jun",
    "ka", "kai", "kan", "kang", "kao", "ke", "kei", "ken", "keng", "kong", "kou", "ku", "kua", "kuai", "kuan",
    "kuang", "kui", "kun", "kuo",
    "la", "lai", "lan", "lang", "lao", "le", "lei", "leng", "li", "lia", "lian", "liang", "liao", "lie", "lin",
    "ling", "liu", "lo", "long", "lou", "lu", "luan", "lue", "lun", "luo", "lv", "lve",
    "ma", "mai", "man", "mang", "mao", "me", "mei", "men", "meng", "mi", "mian", "miao", "mie", "min", "ming", "miu",
    "mo", "mou", "mu",
    "na", "nai", "nan", "nang", "nao", "ne", "nei", "nen", "neng", "ng", "ni", "nian", "niang", "niao", "nie", "nin",
    "ning", "niu", "nong", "nou", "nu", "nuan", "nue", "nun", "nuo", "nv", "nve",
    "ou",
    "pa", "pai", "pan", "pang", "pao", "pei", "pen", "peng", "pi", "pian", "piao", "pie", "pin", "ping", "po", "pou", "pu",
    "qi", "qia", "qian", "qiang", "qiao", "qie", "qin", "qing", "qiong", "qiu", "qu", "quan", "que", "qun",
    "ran", "rang", "rao", "re", "ren", "reng", "ri", "rong", "rou", "ru", "rua", "ruan", "rui", "run", "ruo",
    "sa", "sai", "san", "sang", "sao", "se", "sen", "seng", "sha", "shai", "shan", "shang", "shao", "she", "shei",
    "shen", "sheng", "shi", "shou", "shu", "shua", "shuai", "shuan", "shuang", "shui", "shun", "shuo", "si", "song",
    "sou", "su", "suan", "sui", "sun", "suo",
    "ta", "tai", "tan", "tang", "tao", "te", "tei", "teng", "ti", "tian", "tiao", "tie", "ting", "tong", "tou", "tu",
    "tuan", "tui", "tun", "tuo",
    "wa", "wai", "wan", "wang", "wei", "wen", "weng", "wo", "wu",
    "xi", "xia", "xian", "xiang", "xiao", "xie", "xin", "xing", "xiong", "xiu", "xu", "xuan", "xue", "xun",
    "ya", "yan", "yang", "yao", "ye", "yi", "yin", "ying", "yo", "yong", "you", "yu", "yuan", "yue", "yun",
    "za", "zai", "zan", "zang", "zao", "ze", "zei", "zen", "zeng", "zha", "zhai", "zhan", "zhang", "zhao", "zhe",
    "zhei", "zhen", "zheng", "zhi", "zhong", "zhou", "zhu", "zhua", "zhuai", "zhuan", "zhuang", "zhui", "zhun",
    "zhuo", "zi", "zong", "zou", "zu", "zuan", "zui", "zun", "zuo",
})
# 极小拼音碰撞白名单（本身恰好也是合法拼音音节的常见游戏/罗马数字/通用缩写）
IME_ALLOWLIST = frozenset({
    "ai", "lv", "aoe", "xi", "bo", "ui", "ok", "id",
    "demo", "mini", "menu", "mana", "meta",
})
WORD_BOUNDARY_CHARS = r"A-Za-zÀ-ÖØ-öø-ÿ\u0400-\u04FF0-9_"
EN_CARDINAL_WORDS_2_10: dict[str, tuple[str, ...]] = {
    "two": ("2", "二", "两", "俩", "双"),
    "three": ("3", "三"),
    "four": ("4", "四"),
    "five": ("5", "五"),
    "six": ("6", "六"),
    "seven": ("7", "七"),
    "eight": ("8", "八"),
    "nine": ("9", "九"),
    "ten": ("10", "十"),
}
EN_CARDINAL_WORD_RES: dict[str, re.Pattern[str]] = {
    word: re.compile(rf"(?<![A-Za-z0-9_-]){word}(?![A-Za-z0-9_-])", re.IGNORECASE)
    for word in EN_CARDINAL_WORDS_2_10
}
SLASH_EN_RE = re.compile(r"(?<![A-Za-z0-9_:/])/([A-Za-z][A-Za-z0-9' -]{1,32})/(?![A-Za-z0-9_/])")
SLASH_SPAN_RE = re.compile(r"(?<![A-Za-z0-9_:/])/(?!\s)[^/\r\n]{1,64}(?<!\s)/(?![A-Za-z0-9_/])")
STAR_SPAN_RE = re.compile(r"(?<!\*)\*(?!\s)[^*\r\n]{1,64}(?<!\s)\*(?!\*)")
CJK_RE = re.compile(r"[\u4e00-\u9fff]")
ELLIPSIS_RE = re.compile(rf"。。。|(?<!…)…(?!…)|{CJK_RE.pattern}\.\.\.|\.\.\.{CJK_RE.pattern}")
DASH_RE = re.compile(rf"(?<!—)—(?!—)|{CJK_RE.pattern}--|--{CJK_RE.pattern}")
ASCII_PUNCT_RE = re.compile(rf"{CJK_RE.pattern}[,!?]|[,!?]{CJK_RE.pattern}")
CJK_SPACE_RE = re.compile(rf"{CJK_RE.pattern} {CJK_RE.pattern}")
CODE_FENCE_RE = re.compile(r"```([A-Za-z0-9_-]*)\s*([\s\S]*?)```")


AUDIT_CATEGORIES = ("mistranslation", "omission", "term", "tone", "punctuation", "format", "truncation")
AUDIT_SECTIONS = {"must_fix": "必改项", "consistency": "术语与前后一致", "polish": "可选润色"}
AUDIT_FINDING_FIELDS = ("uid", "severity", "category", "issue", "suggestion")
AUDIT_CSV_HEADERS = ("级别", "文件", "UID", "Key", "包号", "分类", "原文", "现译", "建议改法", "理由", "硬门禁提醒")
PENDING_SUGGESTION_LABEL = "待人裁（未提供替换译文）"
AUDIT_HARD_ANOMALIES = frozenset({
    "noop_suggestion",
    "mark_mismatch",
    "newline_diff",
    "byte_limit_exceeded",
    "invisible_char",
})
AUDIT_SEVERITY_ORDER = {"must_fix": 0, "consistency": 1, "polish": 2}
PATCH_SEVERITY_SETS: dict[str, frozenset[str]] = {
    "all": frozenset(AUDIT_SECTIONS),
    "must_fix": frozenset({"must_fix"}),
    "must_fix_and_consistency": frozenset({"must_fix", "consistency"}),
}
ZH_QUOTE_RE = re.compile(r'[“”「」『』"]')


def _ensure_utf8_stdio() -> None:
    """在 Windows 默认 cp936/cp1252 控制台与子进程管道下强制 UTF-8 输出，防止日志乱码。"""
    for stream in (sys.stdout, sys.stderr):
        reconf = getattr(stream, "reconfigure", None)
        if callable(reconf):
            try:
                reconf(encoding="utf-8", errors="replace")
            except Exception:
                pass


def sanitize_audit_findings(findings: list[dict[str, Any]]) -> list[dict[str, str]]:
    """按标准五字段白名单裁剪 findings，落盘前剔除模型附带的无害多余字段。"""
    return [{field: finding[field] for field in AUDIT_FINDING_FIELDS} for finding in findings]


def pack_paths(packs_dir: Path, index: dict[str, Any]) -> list[Path]:
    """以本轮清单为准，避免把旧包或回传结果当成输入。"""
    if "packs" in index:
        ids = [p["pack_id"] for p in index["packs"]]
        if any(not isinstance(pid, str) or not re.fullmatch(r"pack_[0-9]+", pid) for pid in ids) or len(set(ids)) != len(ids):
            raise ValueError("无效的切包清单")
        return [packs_dir / f"{pid}.json" for pid in ids]
    return sorted((p for p in packs_dir.glob("pack_*.json") if re.fullmatch(r"pack_[0-9]+", p.stem)),
                  key=lambda p: int(p.stem[5:]))


def _load_json_payload(raw: str, empty_msg: str) -> Any:
    raw = raw.lstrip("\ufeff").strip()
    if not raw:
        raise ValueError(empty_msg)
    fences = [
        body.strip()
        for lang, body in CODE_FENCE_RE.findall(raw)
        if lang.lower() == "json" or (lang == "" and body.strip().startswith("{"))
    ]
    if fences:
        last_err: ValueError | None = None
        for candidate in fences:
            try:
                return json.loads(candidate)
            except ValueError as exc:
                last_err = exc
        raise last_err  # type: ignore[misc]
    if not raw.startswith("["):
        first = raw.find("{")
        last = raw.rfind("}")
        if first != -1 and last > first:
            raw = raw[first : last + 1]
    return json.loads(raw)


def parse_audit_response(raw: str) -> Any:
    return _load_json_payload(raw, "二审回复为空")


def validate_audit_pack(
    pack: dict[str, Any],
    obj: Any,
    *,
    check_suggestions: bool = False,
    ignore_bracket_labels: bool = False,
    protect_bracket_re: re.Pattern[str] | None = DEFAULT_PROTECT_BRACKET_RE,
    allow_extra_paired_tags: frozenset[str] = frozenset(),
    context_byte_limit: str = "off",
) -> list[dict[str, str]]:
    """二审只回报问题，不要求每个 uid 都有 finding；可选拦截空改、标记破坏、零宽字符与字节超限。"""
    if (not isinstance(obj, dict) or type(obj.get("checked_count")) is not int
            or not isinstance(obj.get("findings"), list)):
        return [{"code": "E_AUDIT_SCHEMA", "uid": "*", "detail": "须返回含整数 checked_count 和数组 findings 的对象"}]
    if "pack_id" in obj and obj["pack_id"] != pack.get("pack_id"):
        return [{"code": "E_AUDIT_SCHEMA", "uid": "*", "detail": "pack_id 与当前包不符"}]

    errors = []
    count = len(pack["items"])
    if obj["checked_count"] != count:
        errors.append({"code": "E_AUDIT_COUNT", "uid": "*", "detail": f"请检查全部 {count} 条，checked_count 应为 {count}"})
    items_by_uid = {str(item["uid"]): item for item in pack["items"]}
    expected = set(items_by_uid)
    for i, finding in enumerate(obj["findings"]):
        if not isinstance(finding, dict):
            errors.append({"code": "E_AUDIT_FIELD", "uid": "*", "detail": f"findings[{i}] 必须是对象"})
            continue
        uid = finding.get("uid")
        if not isinstance(uid, str) or uid not in expected:
            errors.append({"code": "E_AUDIT_UID", "uid": str(uid), "detail": f"findings[{i}] 的 uid 不属于本包"})
            continue
        if (not isinstance(finding.get("severity"), str) or finding["severity"] not in AUDIT_SECTIONS
                or finding.get("category") not in AUDIT_CATEGORIES
                or not isinstance(finding.get("issue"), str) or not finding["issue"].strip()
                or not isinstance(finding.get("suggestion"), str)):
            errors.append({"code": "E_AUDIT_FIELD", "uid": uid,
                           "detail": f"findings[{i}] 须使用规定的 severity 和 category，填写非空 issue 与字符串 suggestion"})
            continue
        if check_suggestions and finding["suggestion"].strip():
            item = items_by_uid[uid]
            anoms = _compute_audit_suggestion_anomalies(
                str(item.get("original") or ""),
                str(item.get("existing_translation") or ""),
                finding["suggestion"],
                context=str(item.get("context") or ""),
                ignore_bracket_labels=ignore_bracket_labels,
                protect_bracket_re=protect_bracket_re,
                allow_extra_paired_tags=allow_extra_paired_tags,
                context_byte_limit=context_byte_limit,
            )
            if "noop_suggestion" in anoms:
                errors.append({"code": "E_AUDIT_NOOP", "uid": uid,
                               "detail": f"findings[{i}] 的 suggestion 与现译完全相同（空改敷衍）；无须改动请删除该条，拿不准请将 suggestion 留空"})
            if "mark_mismatch" in anoms:
                errors.append({"code": "E_AUDIT_MARK_MISMATCH", "uid": uid,
                               "detail": f"findings[{i}] 的 suggestion 破坏了原文占位符或标签计数，请保留全部标记"})
            if "invisible_char" in anoms:
                errors.append({"code": "E_AUDIT_INVISIBLE_CHAR", "uid": uid,
                               "detail": f"findings[{i}] 的 suggestion 含零宽或隐形控制字符，请清理后重新输出"})
            if "byte_limit_exceeded" in anoms:
                errors.append({"code": "E_AUDIT_BYTE_LIMIT", "uid": uid,
                               "detail": f"findings[{i}] 的 suggestion 超出 context 声明的字节上限，请精简译文长度"})
    return errors


def _md_cell(text: str, *, escape_pipe: bool = True) -> str:
    """转义 Markdown 表格单元格中的管道符、尖括号与换行，保留字面标记且不破表。"""
    s = (text or "").replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
    if escape_pipe:
        s = s.replace("|", "\\|")
    return s.replace("\r\n", "<br>").replace("\n", "<br>").replace("\r", "<br>")


def _md_table_inline(text: str) -> str:
    """保留行内 Markdown 样式（如反引号、链接），同时转义表格中的管道符与换行避免破表。"""
    return (text or "").replace("|", "\\|").replace("\r\n", " ").replace("\n", " ").replace("\r", " ")


def _is_long_audit_entry(orig: str, old_zh: str, new_zh: str) -> bool:
    return (
        len(orig) > 120
        or len(old_zh) > 100
        or len(new_zh) > 120
        or orig.count("\n") > 3
        or old_zh.count("\n") > 3
        or new_zh.count("\n") > 3
    )


def _pz_string_url(pz_project_id: int, uid: str) -> str:
    return f"https://paratranz.cn/projects/{pz_project_id}/strings?id={uid}"


def _format_audit_loc(rec: dict[str, Any], pz_project_id: int | None = None, *, include_link: bool = True) -> str:
    if pz_project_id is not None:
        parts: list[str] = []
        if rec["key"]:
            parts.append(f"`{rec['key']}`")
        if rec["file"]:
            parts.append(f"`{rec['file']}`")
        parts.append(f"`{rec['uid']}`")
        if include_link and rec["uid"]:
            parts.append(f"[PZ直达]({_pz_string_url(pz_project_id, rec['uid'])})")
        return " · ".join(parts) + f" ({rec['pack_id']} · {rec['category']})"
    parts = [f"`{rec['uid']}`"]
    if rec["file"]:
        parts.append(f"`{rec['file']}`")
    if rec["key"]:
        parts.append(f"`{rec['key']}`")
    return " · ".join(parts) + f" ({rec['pack_id']} · {rec['category']})"


def _format_audit_suggestion(raw_suggestion: str) -> str:
    return raw_suggestion if (raw_suggestion or "").strip() else PENDING_SUGGESTION_LABEL


def _render_audit_section_lines(records: list[dict[str, Any]], pz_project_id: int | None = None) -> list[str]:
    if not records:
        return ["无。"]
    short_rows = [
        r for r in records
        if not _is_long_audit_entry(r["original"], r["existing_translation"], r["suggestion"] if r["suggestion"].strip() else "")
    ]
    long_rows = [
        r for r in records
        if _is_long_audit_entry(r["original"], r["existing_translation"], r["suggestion"] if r["suggestion"].strip() else "")
    ]
    out: list[str] = []
    if short_rows:
        table = [
            "| 定位 | 原文 | 现译 | 建议改法 | 理由 |",
            "|---|---|---|---|---|",
        ]
        for r in short_rows:
            sug = _format_audit_suggestion(r["suggestion"])
            hard = r.get("hard_anomalies") or []
            sug_cell = f"**[硬门禁：{', '.join(hard)}]** {_md_cell(sug)}" if hard else _md_cell(sug)
            table.append(
                f"| {_md_table_inline(_format_audit_loc(r, pz_project_id))} | {_md_cell(r['original'])} | {_md_cell(r['existing_translation'])} "
                f"| {sug_cell} | {_md_cell(r['issue'])} |"
            )
        out.append("\n".join(table))
    for r in long_rows:
        sug = _format_audit_suggestion(r["suggestion"])
        hard = r.get("hard_anomalies") or []
        issue_flat = " ".join(r["issue"].split())
        preview = issue_flat if len(issue_flat) <= 48 else issue_flat[:48] + "…"
        loc = _format_audit_loc(r, pz_project_id, include_link=False).replace("`", "")
        if hard:
            preview = f"[硬门禁：{','.join(hard)}] {preview}"
        detail_lines = [f"<details><summary>{_md_cell(loc, escape_pipe=False)}｜{_md_cell(preview, escape_pipe=False)}</summary>\n"]
        if pz_project_id is not None and r["uid"]:
            detail_lines.append(f"- **直达**：[PZ直达]({_pz_string_url(pz_project_id, r['uid'])})")
        if hard:
            detail_lines.append(f"- **硬门禁提醒**：`{', '.join(hard)}`")
        detail_lines.extend([
            f"- **原文**：{_md_cell(r['original'], escape_pipe=False)}",
            f"- **现译**：{_md_cell(r['existing_translation'], escape_pipe=False)}",
            f"- **建议**：{_md_cell(sug, escape_pipe=False)}",
            f"- **理由**：{_md_cell(r['issue'], escape_pipe=False)}\n",
            "</details>",
        ])
        out.append("\n".join(detail_lines))
    return out


def _safe_card_stem(filename: str, used: set[str]) -> str:
    base = re.sub(r'[<>:"/\\|?*\s]+', "_", (filename or "unknown_file").strip()).strip("._") or "unknown_file"
    candidate = base
    idx = 2
    while candidate.lower() in used:
        candidate = f"{base}_{idx}"
        idx += 1
    used.add(candidate.lower())
    return candidate


def audit_status(summary: dict[str, Any]) -> str:
    cons_part = f"术语与前后一致 {summary['consistency']} 项，" if summary.get("consistency", 0) > 0 else ""
    status = (
        f"二审格式通过 {summary['passed_packs']}/{summary['total_packs']} 包，共审 {summary['checked_count']} 条。"
        f"必改 {summary['must_fix']} 项，{cons_part}可选润色 {summary['polish']} 项。建议未自动应用。"
    )
    if summary.get("suggestion_hard_anomaly_count", 0) > 0:
        by_code = summary.get("suggestion_hard_anomaly_by_code") or {}
        code_desc = "、".join(f"`{k}`×{v}" for k, v in sorted(by_code.items()))
        suffix = f"（{code_desc}）" if code_desc else ""
        status += (
            f"\n\n> **硬门禁告警**：检测到 {summary['suggestion_hard_anomaly_count']} 条审校建议命中硬异常"
            f"{suffix}，请先人工核查或返修后再采纳（可加 `--strict-audit-suggestions` 退出码 2 阻断）。"
        )
    if summary.get("pending_adjudication", 0) > 0:
        status += (
            f"\n\n> 存在 {summary['pending_adjudication']} 项待人裁建议（未提供替换译文，"
            f"其中 must_fix {summary.get('pending_must_fix', 0)} 项），严禁静默跳过，请先人工裁决后再合稿。"
        )
    if summary["spot_check"]:
        status += f"\n\n> {summary['spot_check']}零发现，请抽查原文和现译后再决定是否放行。"
    return status


def _compute_audit_suggestion_anomalies(
    orig: str,
    old_zh: str,
    new_zh: str,
    *,
    context: str = "",
    ignore_bracket_labels: bool = False,
    protect_bracket_re: re.Pattern[str] | None = DEFAULT_PROTECT_BRACKET_RE,
    allow_extra_paired_tags: frozenset[str] = frozenset(),
    context_byte_limit: str = "off",
) -> list[str]:
    """为二审建议标注硬异常（noop/标记/换行/字节上限/零宽字符）与软风险信号。"""
    flags: list[str] = []
    if new_zh == old_zh:
        flags.append("noop_suggestion")
    old_s = old_zh.strip()
    new_s = new_zh.strip()
    if len(old_s) >= 20:
        if len(new_s) < len(old_s) * 0.65:
            flags.append("shrink_ratio_low")
        elif len(new_s) > len(old_s) * 1.8:
            flags.append("expand_ratio_high")
    orig_marks = scan_marks_counter(orig)
    new_marks = scan_marks_counter(new_zh)
    orig_nb = non_br_counter(orig_marks)
    new_nb = non_br_counter(new_marks)
    if ignore_bracket_labels:
        closing_tags = {
            m.group(1).lower()
            for tok in (*orig_nb.keys(), *new_nb.keys())
            if (m := BRACKET_CLOSE_TAG_RE.match(tok)) is not None
        }
        orig_nb = filter_bracket_labels(orig_nb, closing_tags, protect_bracket_re=protect_bracket_re)
        new_nb = filter_bracket_labels(new_nb, closing_tags, protect_bracket_re=protect_bracket_re)
    if allow_extra_paired_tags:
        orig_nb, new_nb = relax_extra_paired_tags(orig_nb, new_nb, orig, new_zh, allow_extra_paired_tags)
    orig_raw_br = sum(n for tok, n in orig_marks.items() if tok.lower() in RAW_BR_TOKENS)
    new_raw_br = sum(n for tok, n in new_marks.items() if tok.lower() in RAW_BR_TOKENS)
    orig_xml_br = sum(n for tok, n in orig_marks.items() if tok.lower() in XML_BR_TOKENS)
    new_xml_br = sum(n for tok, n in new_marks.items() if tok.lower() in XML_BR_TOKENS)
    br_mixed = orig_raw_br != new_raw_br and orig_xml_br != new_xml_br
    if orig_nb != new_nb or br_mixed:
        flags.append("mark_mismatch")
    if INVISIBLE_CHAR_RE.search(new_zh):
        flags.append("invisible_char")
    if context_byte_limit != "off" and context:
        byte_spec = parse_context_byte_limit(context, context_byte_limit)
        if byte_spec is not None:
            limit, enc = byte_spec
            if encoded_byte_len(new_zh, enc) > limit:
                flags.append("byte_limit_exceeded")
    orig_nl_min, orig_nl_max = newline_count_range(orig)
    new_nl_min, new_nl_max = newline_count_range(new_zh)
    if (
        max(orig_nl_min, new_nl_min) > min(orig_nl_max, new_nl_max)
        or (not br_mixed and (orig_raw_br != new_raw_br or orig_xml_br != new_xml_br))
    ):
        flags.append("newline_diff")
    orig_nums = Counter(NUMBER_RE.findall(strip_marks_and_urls(orig)))
    old_nums = Counter(NUMBER_RE.findall(strip_marks_and_urls(old_zh)))
    new_nums = Counter(NUMBER_RE.findall(strip_marks_and_urls(new_zh)))
    if any(orig_nums[n] > new_nums[n] and old_nums[n] >= orig_nums[n] for n in orig_nums):
        flags.append("numeral_dropped")
    if not any(q in orig for q in ('"', "“", "”")) and ZH_QUOTE_RE.search(new_zh) and not ZH_QUOTE_RE.search(old_zh):
        flags.append("non_dialogue_quote_added")
    return flags


def aggregate_audit(
    pack_files: list[Path],
    audit_dir: Path,
    records: dict | None = None,
    *,
    export_patch: Path | None = None,
    patch_severity: str = "all",
    split_by_file: bool = False,
    export_csv: Path | None = None,
    split_punctuation_csv: bool = False,
    pz_project_id: int | None = None,
    ignore_bracket_labels: bool = False,
    protect_bracket_re: re.Pattern[str] | None = DEFAULT_PROTECT_BRACKET_RE,
    allow_extra_paired_tags: frozenset[str] = frozenset(),
    context_byte_limit: str = "off",
) -> dict[str, Any]:
    """网页端与 API 共用；缺失、未通过或协议不符的包不计入审条数。"""
    allowed_patch_severities = PATCH_SEVERITY_SETS.get(patch_severity, frozenset({patch_severity}))
    section_records: dict[str, list[dict[str, Any]]] = {severity: [] for severity in AUDIT_SECTIONS}
    all_records: list[dict[str, Any]] = []
    by_category: Counter[str] = Counter()
    by_file: Counter[str] = Counter()
    hard_anomaly_by_code: Counter[str] = Counter()
    hard_anomaly_count = 0
    errors = []
    total = passed = checked = 0
    pending_total = pending_must_fix = 0
    large_empty = []
    raw_candidates: list[dict[str, Any]] = []
    pending_items: list[dict[str, Any]] = []
    for path in pack_files:
        pid = path.stem
        pack = json.loads(path.read_text(encoding="utf-8-sig"))
        if (pack.get("mode") or pack.get("meta", {}).get("mode")) != "audit":
            continue
        total += 1
        if pack.setdefault("pack_id", pid) != pid:
            raise ValueError(f"{pid} 切包 ID 与文件名不符")
        if records is not None:
            status = (records.get(pid) or {}).get("status")
            if status != "passed":
                errors.append({"pack_id": pid, "code": "E_AUDIT_STATUS", "detail": str(status or "missing")})
                continue
        try:
            result = parse_audit_response((audit_dir / f"{pid}_audit.json").read_text(encoding="utf-8-sig"))
        except FileNotFoundError:
            errors.append({"pack_id": pid, "code": "E_AUDIT_MISSING", "detail": "缺少二审结果"})
            continue
        except ValueError:
            errors.append({"pack_id": pid, "code": "E_AUDIT_SCHEMA", "detail": "无法解析二审 JSON"})
            continue
        issues = validate_audit_pack(pack, result)
        if issues:
            errors.extend({"pack_id": pid, **issue} for issue in issues)
            continue
        passed += 1
        checked += result["checked_count"]
        if result["checked_count"] >= 50 and not result["findings"]:
            large_empty.append(pid)
        items = {str(item["uid"]): item for item in pack["items"]}
        for finding in result["findings"]:
            item = items[finding["uid"]]
            fname = str(item.get("file") or "")
            by_category[finding["category"]] += 1
            by_file[fname] += 1
            raw_sug = str(finding.get("suggestion") or "")
            orig_text = str(item.get("original") or "")
            old_text = str(item.get("existing_translation") or "")
            anomalies: list[str] = []
            hard_anomalies: list[str] = []
            if raw_sug.strip():
                anomalies = _compute_audit_suggestion_anomalies(
                    orig_text,
                    old_text,
                    raw_sug,
                    context=str(item.get("context") or ""),
                    ignore_bracket_labels=ignore_bracket_labels,
                    protect_bracket_re=protect_bracket_re,
                    allow_extra_paired_tags=allow_extra_paired_tags,
                    context_byte_limit=context_byte_limit,
                )
                hard_anomalies = [code for code in anomalies if code in AUDIT_HARD_ANOMALIES]
                if hard_anomalies:
                    hard_anomaly_count += 1
                    for code in hard_anomalies:
                        hard_anomaly_by_code[code] += 1
            rec: dict[str, Any] = {
                "severity": finding["severity"],
                "file": fname,
                "uid": finding["uid"],
                "key": str(item.get("key") or ""),
                "pack_id": pid,
                "category": finding["category"],
                "original": orig_text,
                "existing_translation": old_text,
                "suggestion": raw_sug,
                "issue": finding["issue"],
                "anomalies": anomalies,
                "hard_anomalies": hard_anomalies,
            }
            section_records[finding["severity"]].append(rec)
            all_records.append(rec)
            if not raw_sug.strip():
                pending_total += 1
                if finding["severity"] == "must_fix":
                    pending_must_fix += 1
                if export_patch is not None:
                    pending_items.append({
                        "uid": finding["uid"],
                        "key": rec["key"],
                        "file": fname,
                        "pack_id": pid,
                        "severity": finding["severity"],
                        "category": finding["category"],
                        "original": rec["original"],
                        "old": rec["existing_translation"],
                        "issue": finding["issue"],
                        "pending_reason": "empty_suggestion",
                    })
            elif export_patch is not None and finding["severity"] in allowed_patch_severities:
                raw_candidates.append({
                    "uid": finding["uid"],
                    "key": rec["key"],
                    "file": fname,
                    "pack_id": pid,
                    "severity": finding["severity"],
                    "category": finding["category"],
                    "original": rec["original"],
                    "old": rec["existing_translation"],
                    "new": raw_sug,
                    "reason": finding["issue"],
                    "anomalies": anomalies,
                })

    if not total:
        raise ValueError("未找到独立二审包")
    summary: dict[str, Any] = {
        "total_packs": total, "passed_packs": passed, "checked_count": checked,
        "spot_check": f"累计 {checked} 条" if checked >= 50 and not by_category else "、".join(large_empty),
        "must_fix": len(section_records["must_fix"]),
        "consistency": len(section_records["consistency"]),
        "polish": len(section_records["polish"]),
        "pending_adjudication": pending_total, "pending_must_fix": pending_must_fix,
        "suggestion_hard_anomaly_count": hard_anomaly_count,
        "suggestion_hard_anomaly_by_code": dict(sorted(hard_anomaly_by_code.items())),
        "by_category": dict(by_category), "by_file": dict(by_file), "errors": errors,
    }
    if export_patch is not None:
        uid_counts = Counter(c["uid"] for c in raw_candidates)
        pending_uids = {p["uid"] for p in pending_items}
        patch_candidates: list[dict[str, Any]] = []
        dup_conflict_count = 0
        for c in raw_candidates:
            if uid_counts[c["uid"]] > 1 or c["uid"] in pending_uids:
                dup_conflict_count += 1
                reason_code = "duplicate_uid_conflict" if uid_counts[c["uid"]] > 1 else "conflict_with_pending"
                pending_items.append({
                    "uid": c["uid"],
                    "key": c["key"],
                    "file": c["file"],
                    "pack_id": c["pack_id"],
                    "severity": c["severity"],
                    "category": c["category"],
                    "original": c["original"],
                    "old": c["old"],
                    "new": c["new"],
                    "issue": c["reason"],
                    "pending_reason": reason_code,
                })
            else:
                patch_candidates.append(c)
        flagged_count = sum(1 for c in patch_candidates if c["anomalies"])
        export_patch.parent.mkdir(parents=True, exist_ok=True)
        pending_path = export_patch.with_name(f"{export_patch.stem}_pending.json")
        export_payload = {
            "schema_version": 1,
            "severity_filter": patch_severity,
            "candidate_count": len(patch_candidates),
            "flagged_anomaly_count": flagged_count,
            "pending_adjudication_count": len(pending_items),
            "pending_must_fix_count": sum(1 for p in pending_items if p["severity"] == "must_fix"),
            "duplicate_uid_conflicts": dup_conflict_count,
            "patches": patch_candidates,
        }
        pending_payload = {
            "schema_version": 1,
            "pending_count": len(pending_items),
            "pending_must_fix_count": sum(1 for p in pending_items if p["severity"] == "must_fix"),
            "pending": pending_items,
        }
        export_patch.write_text(json.dumps(export_payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        pending_path.write_text(json.dumps(pending_payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        summary["exported_patch"] = {
            "patch_file": str(export_patch),
            "pending_file": str(pending_path),
            "severity_filter": patch_severity,
            "candidate_count": len(patch_candidates),
            "flagged_anomaly_count": flagged_count,
            "pending_count": len(pending_items),
            "pending_must_fix_count": pending_payload["pending_must_fix_count"],
        }
    if export_csv is not None:
        export_csv.parent.mkdir(parents=True, exist_ok=True)
        sorted_recs = sorted(
            all_records,
            key=lambda r: (AUDIT_SEVERITY_ORDER.get(r["severity"], 9), r["file"], r["uid"], r["pack_id"]),
        )
        csv_headers = list(AUDIT_CSV_HEADERS)
        if pz_project_id is not None:
            csv_headers.append("PZ直达链接")

        def _write_audit_csv(target_path: Path, rows_to_write: list[dict[str, Any]]) -> None:
            with target_path.open("w", encoding="utf-8-sig", newline="") as fh:
                writer = csv.writer(fh)
                writer.writerow(csv_headers)
                for r in rows_to_write:
                    row_vals = [
                        r["severity"], r["file"], r["uid"], r["key"], r["pack_id"], r["category"],
                        r["original"], r["existing_translation"], _format_audit_suggestion(r["suggestion"]), r["issue"],
                        ",".join(r["hard_anomalies"]),
                    ]
                    if pz_project_id is not None:
                        row_vals.append(_pz_string_url(pz_project_id, r["uid"]) if r["uid"] else "")
                    writer.writerow(row_vals)

        if split_punctuation_csv:
            main_recs = [r for r in sorted_recs if r["category"] != "punctuation"]
            punct_recs = [r for r in sorted_recs if r["category"] == "punctuation"]
            punct_csv = export_csv.with_name(f"{export_csv.stem}_punctuation.csv")
            _write_audit_csv(export_csv, main_recs)
            _write_audit_csv(punct_csv, punct_recs)
            summary["exported_punctuation_csv"] = str(punct_csv)
            summary["main_csv_count"] = len(main_recs)
            summary["punctuation_csv_count"] = len(punct_recs)
        else:
            _write_audit_csv(export_csv, sorted_recs)
        summary["exported_csv"] = str(export_csv)

    lines = ["# 独立二审报告", audit_status(summary)]
    if errors:
        lines.append("> 未通过的包不计入下列结果，详见 audit_summary.json 的 errors。")

    if split_by_file:
        cards_dir = audit_dir / "cards"
        cards_dir.mkdir(parents=True, exist_ok=True)
        grouped: dict[str, list[dict[str, Any]]] = defaultdict(list)
        for r in all_records:
            grouped[r["file"] or "unknown_file"].append(r)
        used_names: set[str] = set()
        planned_cards: list[tuple[str, list[dict[str, Any]], Counter[str], Counter[str], int, str, Path, str]] = []
        for fname in sorted(grouped):
            frecs = grouped[fname]
            counts = Counter(r["severity"] for r in frecs)
            card_hard_counts: Counter[str] = Counter()
            card_hard_rows = 0
            for r in frecs:
                if r["hard_anomalies"]:
                    card_hard_rows += 1
                    for code in r["hard_anomalies"]:
                        card_hard_counts[code] += 1
            stem = _safe_card_stem(fname, used_names)
            card_path = cards_dir / f"{stem}.md"
            rel_card = f"cards/{stem}.md"
            planned_cards.append((fname, frecs, counts, card_hard_counts, card_hard_rows, stem, card_path, rel_card))
        planned_names = {card_path.name.lower() for _, _, _, _, _, _, card_path, _ in planned_cards}
        for stale in cards_dir.glob("*.md"):
            if stale.is_file() and stale.name.lower() not in planned_names:
                stale.unlink()
        split_meta: list[dict[str, Any]] = []
        index_table = ["| 文件 | 必改 | 一致 | 润色 | 硬异常 | 合计 | 卡片 |", "|---|---:|---:|---:|---:|---:|---|"]
        for fname, frecs, counts, card_hard_counts, card_hard_rows, stem, card_path, rel_card in planned_cards:
            card_lines = [
                f"# {fname}",
                f"必改 {counts['must_fix']} · 一致 {counts['consistency']} · 润色 {counts['polish']}",
            ]
            if card_hard_rows > 0:
                code_desc = "、".join(f"`{k}`×{v}" for k, v in sorted(card_hard_counts.items()))
                card_lines.append(
                    f"> **硬门禁告警**：本文件含 {card_hard_rows} 条命中硬异常的审校建议（{code_desc}），请勿直接照抄落盘。"
                )
            for severity, title in AUDIT_SECTIONS.items():
                sev_recs = [r for r in frecs if r["severity"] == severity]
                if not sev_recs:
                    continue
                card_lines.append(f"## {title}（{severity}） · {len(sev_recs)} 条")
                card_lines.extend(_render_audit_section_lines(sev_recs, pz_project_id=pz_project_id))
            card_path.write_text("\n\n".join(card_lines) + "\n", encoding="utf-8")
            index_table.append(
                f"| `{_md_table_inline(fname)}` | {counts['must_fix']} | {counts['consistency']} | {counts['polish']} | {card_hard_rows} | {len(frecs)} | [{stem}.md]({rel_card}) |"
            )
            split_meta.append({
                "file": fname,
                "card": rel_card,
                "must_fix": counts["must_fix"],
                "consistency": counts["consistency"],
                "polish": counts["polish"],
                "hard_anomalies": card_hard_rows,
                "total": len(frecs),
            })
        summary["split_files"] = split_meta
        if split_meta:
            lines.append("## 分文件审阅卡片")
            lines.append("\n".join(index_table))
        else:
            lines.append("无发现条目，未生成分文件卡片。")
    else:
        for severity, title in AUDIT_SECTIONS.items():
            # 无 consistency 条目时省略该段，保持传统两档报告极简且向下兼容
            if severity == "consistency" and not section_records[severity]:
                continue
            lines.append(f"## {title}（{severity}） · {summary[severity]} 条")
            lines.extend(_render_audit_section_lines(section_records[severity], pz_project_id=pz_project_id))

    (audit_dir / "audit_summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    (audit_dir / "audit_report.md").write_text("\n\n".join(lines) + "\n", encoding="utf-8")
    return summary


def parse_response(raw: str) -> tuple[dict[str, str], list]:
    """解析扁平译文或附带可选术语发现的响应；术语不参与译文 QA。"""
    obj = _load_json_payload(raw, "译文文件为空")
    if not isinstance(obj, dict):
        raise ValueError('译文 JSON 顶层必须是对象 {"uid": "译文"}')
    if "translations" not in obj and "discovered_terms" not in obj:
        return {k: ("" if v is None else str(v)) for k, v in obj.items()}, []

    translations = obj.get("translations")
    if not isinstance(translations, dict) or not all(isinstance(v, str) for v in translations.values()):
        raise ValueError('translations 必须是 {"uid": "译文"} 对象，译文必须为字符串')
    terms = obj.get("discovered_terms")
    return translations, terms if isinstance(terms, list) else []


def parse_translation_payload(path: Path) -> dict[str, str]:
    try:
        translations, _ = parse_response(path.read_text(encoding="utf-8-sig"))
    except ValueError as exc:
        raise ValueError(f"{exc}：{path}") from exc
    return translations


def scan_marks_counter(text: str) -> Counter[str]:
    return Counter(MARK_RE.findall(text or ""))


def non_br_counter(cnt: Counter[str]) -> Counter[str]:
    return Counter({tok: n for tok, n in cnt.items() if tok.lower() not in BR_TOKENS})


def filter_bracket_labels(
    cnt: Counter[str],
    closing_tags: set[str],
    protect_bracket_re: re.Pattern[str] | None = DEFAULT_PROTECT_BRACKET_RE,
) -> Counter[str]:
    """过滤非 BBCode 的可译方括号文本标签（无对应闭合 [/...]、不含 '=' 且未命中变量保护正则）。"""
    out: Counter[str] = Counter()
    for tok, n in cnt.items():
        if (
            tok.startswith("[")
            and tok.endswith("]")
            and not tok.startswith("[/")
            and not tok.endswith("/]")
            and "=" not in tok
        ):
            if protect_bracket_re is not None and protect_bracket_re.search(tok):
                out[tok] = n
                continue
            m = BRACKET_OPEN_TAG_RE.match(tok)
            if m and m.group(1).lower() not in closing_tags:
                continue
        out[tok] = n
    return out


def _tag_min_depth(text: str, open_re: re.Pattern[str], close_re: re.Pattern[str]) -> int:
    events: list[tuple[int, int]] = []
    for m in open_re.finditer(text or ""):
        events.append((m.start(), 1))
    for m in close_re.finditer(text or ""):
        events.append((m.start(), -1))
    events.sort()
    depth = min_depth = 0
    for _, delta in events:
        depth += delta
        if depth < min_depth:
            min_depth = depth
    return min_depth


def _iter_rich_tag_events(text: str) -> list[tuple[bool, tuple[str, str]]]:
    """提取文本中非自闭合的尖括号富文本标签事件：(is_close, ('raw'|'xml', tag_lower))。"""
    events: list[tuple[bool, tuple[str, str]]] = []
    for m in RICH_TAG_TOKEN_RE.finditer(text or ""):
        rname = m.group("rname")
        if rname is not None:
            rrest = m.group("rrest") or ""
            if not m.group("rclose") and rrest.rstrip().endswith("/"):
                continue
            events.append((bool(m.group("rclose")), ("raw", rname.lower())))
            continue
        xname = m.group("xname")
        if xname is not None:
            xrest = m.group("xrest") or ""
            if not m.group("xclose") and xrest.rstrip().endswith("/"):
                continue
            events.append((bool(m.group("xclose")), ("xml", xname.lower())))
    return events


def _rich_tag_nesting_stats(text: str, paired_tags: set[tuple[str, str]]) -> tuple[int, int]:
    """跨标签栈嵌套校验，返回 (交叉/错配闭合次数, 末尾未闭合标签数)。"""
    stack: list[tuple[str, str]] = []
    violations = 0
    for is_close, key in _iter_rich_tag_events(text):
        if key not in paired_tags:
            continue
        if not is_close:
            stack.append(key)
        elif stack and stack[-1] == key:
            stack.pop()
        else:
            violations += 1
            for i in range(len(stack) - 1, -1, -1):
                if stack[i] == key:
                    del stack[i]
                    break
    return violations, len(stack)


def relax_extra_paired_tags(
    orig_nb: Counter[str],
    zh_nb: Counter[str],
    orig_text: str,
    zh_text: str,
    allowed_tags: frozenset[str],
) -> tuple[Counter[str], Counter[str]]:
    """允许译文在原文基础上新增严格成对且未破坏跨标签嵌套的指定标签（如社区约定的 <b>...</b>）。"""
    if not allowed_tags:
        return orig_nb, zh_nb
    orig_out = Counter(orig_nb)
    zh_out = Counter(zh_nb)
    extra = zh_nb - orig_nb
    missing = orig_nb - zh_nb
    orig_events = _iter_rich_tag_events(orig_text)
    zh_events = _iter_rich_tag_events(zh_text)
    paired_tags: set[tuple[str, str]] = {
        key for is_close, key in (*orig_events, *zh_events) if is_close
    }
    for tag in allowed_tags:
        paired_tags.add(("raw", tag))
        paired_tags.add(("xml", tag))
    orig_viol, orig_unclosed = _rich_tag_nesting_stats(orig_text, paired_tags)
    zh_viol, zh_unclosed = _rich_tag_nesting_stats(zh_text, paired_tags)
    if zh_viol > orig_viol or zh_unclosed > orig_unclosed:
        return orig_out, zh_out
    for tag in sorted(allowed_tags):
        esc_tag = re.escape(tag)
        for open_pat, close_pat in (
            (re.compile(rf"<{esc_tag}>", re.IGNORECASE), re.compile(rf"</{esc_tag}>", re.IGNORECASE)),
            (re.compile(rf"&lt;{esc_tag}&gt;", re.IGNORECASE), re.compile(rf"&lt;/{esc_tag}&gt;", re.IGNORECASE)),
        ):
            if any(open_pat.fullmatch(tok) or close_pat.fullmatch(tok) for tok in missing):
                continue
            extra_opens = {tok: n for tok, n in extra.items() if open_pat.fullmatch(tok)}
            extra_closes = {tok: n for tok, n in extra.items() if close_pat.fullmatch(tok)}
            open_sum = sum(extra_opens.values())
            close_sum = sum(extra_closes.values())
            if open_sum > 0 and open_sum == close_sum:
                if _tag_min_depth(zh_text, open_pat, close_pat) >= _tag_min_depth(orig_text, open_pat, close_pat):
                    for tok, n in extra_opens.items():
                        zh_out[tok] -= n
                        if zh_out[tok] <= 0:
                            del zh_out[tok]
                    for tok, n in extra_closes.items():
                        zh_out[tok] -= n
                        if zh_out[tok] <= 0:
                            del zh_out[tok]
    return orig_out, zh_out


def parse_context_byte_limit(context: str, mode: str = "auto") -> tuple[int, str] | None:
    """从 context 文本解析字节上限与编码，返回 (limit, 'utf8'|'utf16le') 或 None。"""
    if mode == "off" or not context:
        return None
    for rx in CONTEXT_BYTE_LIMIT_RES:
        m = rx.search(context)
        if not m:
            continue
        limit = int(m.group(1))
        if limit <= 0:
            continue
        if mode in ("utf8", "utf16le"):
            enc = mode
        elif CONTEXT_UTF16_RE.search(m.group(0)):
            enc = "utf16le"
        elif CONTEXT_UTF8_RE.search(m.group(0)):
            enc = "utf8"
        elif CONTEXT_UTF16_RE.search(context):
            enc = "utf16le"
        else:
            enc = "utf8"
        return limit, enc
    return None


def encoded_byte_len(text: str, enc: str) -> int:
    return len((text or "").encode("utf-16-le" if enc == "utf16le" else "utf-8"))


def parse_tag_list(raw: str | None) -> frozenset[str]:
    if not raw:
        return frozenset()
    tags = {tok.strip().lower().strip("<>") for tok in raw.split(",") if tok.strip()}
    return frozenset(t for t in tags if re.fullmatch(r"[a-z][a-z0-9_-]*", t))


def count_newlines(text: str) -> int:
    return (text or "").replace("\r\n", "\n").replace("\r", "\n").count("\n")


def newline_count_range(text: str) -> tuple[int, int]:
    """返回 (不含孤立 \\r 的真实换行数, 含孤立 \\r 的总换行数)。

    \\r\\n 计 1、\\r\\r\\n 计 2（保持与历史换行规则兼容）；
    无配对 \\n 的孤立 \\r 视为可容忍差异区间 [real_nl, real_nl + lone_cr]。
    """
    s = CR_LF_RUN_RE.sub(lambda m: "\n" * (len(m.group(0)) - 1), text or "")
    real_nl = s.count("\n")
    lone_cr = s.count("\r")
    return real_nl, real_nl + lone_cr


def _is_exempt_non_cjk_token(raw_tok: str, allowed_terms: set[str], allowed_en_slash: set[str]) -> bool:
    core = raw_tok.strip("()[]{}<>\"'“”‘’`,;:!?—–…·")
    if not core:
        return True
    low_core = core.lower()
    if low_core in allowed_terms:
        return True
    if (
        len(core) >= 3
        and core.startswith("/")
        and core.endswith("/")
        and core[1:-1].strip().lower() in allowed_en_slash
    ):
        return True
    if "_" in core or "\\" in core or "::" in core or "->" in core or "=" in core or "@" in core:
        return True
    if ZERO_CJK_PATH_SLASH_RE.search(core):
        return True
    trimmed = core.rstrip(".!?,;:")
    if not trimmed:
        return True
    if trimmed.lower() in allowed_terms:
        return True
    if (
        ZERO_CJK_FILE_EXT_RE.search(trimmed)
        or ZERO_CJK_DOTTED_RE.search(trimmed)
        or ZERO_CJK_VERSION_RE.fullmatch(trimmed)
        or ZERO_CJK_ABBR_NUM_RE.fullmatch(trimmed)
        or ZERO_CJK_HEX_RE.fullmatch(trimmed)
        or ZERO_CJK_CAMEL_RE.search(trimmed)
        or ZERO_CJK_KEYBIND_RE.fullmatch(trimmed)
    ):
        return True
    word = trimmed.strip("+-*/")
    if not word:
        return True
    if ZERO_CJK_SHORT_UPPER_RE.fullmatch(word) or ZERO_CJK_UNIT_COMBO_RE.fullmatch(word):
        return True
    return False


def _is_zero_cjk_exempt(
    zh_clean: str,
    allowed_non_cjk_terms: set[str],
    allowed_en_slash: set[str],
) -> bool:
    whole = zh_clean.strip()
    if not whole:
        return True
    whole_stripped = whole.strip("()[]{}<>\"'“”‘’`,;:!?—–…·.")
    if whole.lower() in allowed_non_cjk_terms or whole_stripped.lower() in allowed_non_cjk_terms:
        return True
    if (
        len(whole_stripped) >= 3
        and whole_stripped.startswith("/")
        and whole_stripped.endswith("/")
        and whole_stripped[1:-1].strip().lower() in allowed_en_slash
    ):
        return True
    letter_tokens = [tok for tok in whole.split() if LETTER_LATIN_CYR_RE.search(tok)]
    if not letter_tokens:
        return True
    return all(_is_exempt_non_cjk_token(tok, allowed_non_cjk_terms, allowed_en_slash) for tok in letter_tokens)


def strip_marks(text: str) -> str:
    # 用制表符保留分词边界，避免把标签两边的汉字误判为夹有半角空格。
    return MARK_RE.sub("\t", text or "")


def strip_marks_and_urls(text: str) -> str:
    return html.unescape(URL_RE.sub("\t", strip_marks(text)))


def is_pinyin_segmentation(token: str) -> bool:
    """判断 2–8 位纯小写串是否可精确切分为 1–2 个标准汉语拼音音节。"""
    if token in PINYIN_SYLLABLES_2PLUS:
        return True
    for cut in range(1, len(token)):
        left, right = token[:cut], token[cut:]
        left_ok = left in PINYIN_SYLLABLES_2PLUS or left in ("a", "e", "o")
        right_ok = right in PINYIN_SYLLABLES_2PLUS or right in ("a", "e", "o")
        if left_ok and right_ok:
            return True
    return False


def _has_zh_or_arabic_num(text: str, tokens: tuple[str, ...]) -> bool:
    for tok in tokens:
        if tok.isascii() and tok.isdigit():
            if re.search(rf"(?<!\d){re.escape(tok)}(?!\d)", text):
                return True
        elif tok in text:
            return True
    return False


def find_dropped_num_words(orig: str, baseline_zh: str, revised_zh: str) -> list[str]:
    """仅用于 --compare-baseline 配对差分模式：原文含独立英文基数词 two..ten（排除 one），
    旧稿含对应阿拉伯/中文数字但新稿全部丢失时，返回丢失的英文数词列表。
    """
    if not orig or not baseline_zh or not revised_zh or baseline_zh == revised_zh:
        return []
    orig_clean = strip_marks_and_urls(orig)
    base_clean = strip_marks_and_urls(baseline_zh)
    rev_clean = strip_marks_and_urls(revised_zh)
    if not CJK_RE.search(rev_clean):
        return []
    dropped: list[str] = []
    for word, zh_tokens in EN_CARDINAL_WORDS_2_10.items():
        if not EN_CARDINAL_WORD_RES[word].search(orig_clean):
            continue
        if _has_zh_or_arabic_num(base_clean, zh_tokens) and not _has_zh_or_arabic_num(rev_clean, zh_tokens):
            dropped.append(word)
    return dropped


def get_translation_options(term_entry: dict[str, Any]) -> tuple[list[str], bool]:
    """返回 (候选译文列表, 是否斜杠包裹型术语)。兼容 schema v1/v2。"""
    if isinstance(term_entry.get("translation_options"), list) and term_entry["translation_options"]:
        opts = [str(x).strip() for x in term_entry["translation_options"] if str(x).strip()]
        return opts, bool(term_entry.get("slash_wrapped"))

    raw = str(term_entry.get("translation") or "").strip()
    slash_wrapped = len(raw) >= 3 and raw.startswith("/") and raw.endswith("/") and " / " not in raw
    core = raw[1:-1].strip() if slash_wrapped else raw
    parts = [p.strip() for p in re.split(r"\s+/\s+|[｜|；;／]", core) if p.strip()]
    expanded: list[str] = []
    for p in parts:
        if "/" in p and not (p.startswith("/") and p.endswith("/")):
            sub = [s.strip() for s in p.split("/") if s.strip()]
            expanded.extend(sub if len(sub) > 1 else [p])
        else:
            expanded.append(p)
    opts = list(dict.fromkeys(x for x in expanded if x))
    if slash_wrapped and raw not in opts:
        opts = [raw] + opts
    return opts, slash_wrapped


def _compile_source_term_matcher(term_entry: dict[str, Any]) -> dict[str, Any] | None:
    aliases = [str(a).strip() for a in (term_entry.get("aliases") or [term_entry.get("term", "")]) if str(a).strip()]
    if not aliases:
        return None
    aliases_sorted = sorted(set(aliases), key=len, reverse=True)
    slash_wrapped = bool(term_entry.get("slash_wrapped"))
    joined = "|".join(re.escape(a) for a in aliases_sorted)
    if slash_wrapped and aliases_sorted[0][0].isupper() and any(c.islower() for c in aliases_sorted[0]):
        return {
            "term": term_entry,
            "mode": "slash_split",
            "slash_pat": re.compile(r"/(?:" + joined + r")/", re.IGNORECASE),
            "cap_pat": re.compile(rf"(?<![{WORD_BOUNDARY_CHARS}])(?:" + joined + rf")(?![{WORD_BOUNDARY_CHARS}])"),
        }
    if "caseSensitive" in term_entry and isinstance(term_entry["caseSensitive"], bool):
        is_cs = term_entry["caseSensitive"]
    else:
        is_cs = aliases_sorted[0][0].isupper() and any(c.islower() for c in aliases_sorted[0])
    flags = 0 if is_cs else re.IGNORECASE
    return {
        "term": term_entry,
        "mode": "normal",
        "pat": re.compile(rf"(?<![{WORD_BOUNDARY_CHARS}])(?:" + joined + rf")(?![{WORD_BOUNDARY_CHARS}])", flags),
    }


def match_source_terms_longest_span(
    orig: str,
    compiled_terms: list[dict[str, Any]],
) -> list[tuple[dict[str, Any], int, int]]:
    """跨术语全局最长非重叠 span 匹配：避免短别名抢先掩码更长复合术语（或长术语误触发短子术语）。"""
    if not orig or not compiled_terms:
        return []
    candidates: list[tuple[int, int, int, int, int, bool]] = []
    n = len(orig)
    for idx, ct in enumerate(compiled_terms):
        if ct["mode"] == "slash_split":
            for m in ct["slash_pat"].finditer(orig):
                s, e = m.start(), m.end()
                candidates.append((-(e - s), -1, s, idx, e, True))
            for m in ct["cap_pat"].finditer(orig):
                s, e = m.start(), m.end()
                candidates.append((-(e - s), 0, s, idx, e, False))
        else:
            for m in ct["pat"].finditer(orig):
                s, e = m.start(), m.end()
                is_slash = s > 0 and e < n and orig[s - 1] == "/" and orig[e] == "/"
                candidates.append((-(e - s), -int(is_slash), s, idx, e, is_slash))
    if not candidates:
        return []
    candidates.sort()
    occupied: list[tuple[int, int]] = []
    total_counts: Counter[int] = Counter()
    slash_counts: Counter[int] = Counter()
    for _neg_len, _neg_slash, s, idx, e, is_slash in candidates:
        if any(s < oe and e > os_ for os_, oe in occupied):
            continue
        occupied.append((s, e))
        total_counts[idx] += 1
        if is_slash:
            slash_counts[idx] += 1
    return [
        (compiled_terms[idx]["term"], total_counts[idx], slash_counts[idx])
        for idx in sorted(total_counts)
    ]


def count_source_term_hits(orig: str, term_entry: dict[str, Any]) -> tuple[int, int]:
    """统计单个术语（含所有别名）在原文中的非重叠命中总次数，以及其中以 /alias/ 斜杠形式出现的次数。"""
    compiled = _compile_source_term_matcher(term_entry)
    if compiled is None:
        return 0, 0
    hits = match_source_terms_longest_span(orig, [compiled])
    if not hits:
        return 0, 0
    return hits[0][1], hits[0][2]


def extract_core_options(options: list[str]) -> list[str]:
    core_opts: list[str] = []
    for o in options:
        c = o[1:-1].strip() if (len(o) >= 3 and o.startswith("/") and o.endswith("/") and " / " not in o) else o
        if c and c not in core_opts:
            core_opts.append(c)
    return core_opts


def count_zh_option_hits(zh: str, options: list[str]) -> tuple[int, int, int]:
    """返回 (候选译文非重叠命中总次数, 多选共同词干宽松命中次数, 带成对斜杠译名命中次数)。"""
    core_opts = extract_core_options(options)
    if not core_opts:
        return 0, 0, 0
    core_sorted = sorted(core_opts, key=len, reverse=True)
    pat = re.compile("|".join(re.escape(o) for o in core_sorted))
    exact_hits = len(pat.findall(zh))

    slash_pat = re.compile("|".join(re.escape(f"/{o}/") for o in core_sorted))
    slash_zh_hits = len(slash_pat.findall(zh))

    if exact_hits > 0:
        return exact_hits, exact_hits, slash_zh_hits

    if len(core_opts) >= 2:
        prefix = core_opts[0]
        for o in core_opts[1:]:
            i = 0
            while i < len(prefix) and i < len(o) and prefix[i] == o[i]:
                i += 1
            prefix = prefix[:i]
        if len(prefix) >= 2:
            stem_hits = zh.count(prefix)
            return 0, stem_hits, slash_zh_hits
    return 0, 0, slash_zh_hits


def check_pack(
    pack: dict[str, Any],
    trans_map: dict[str, str],
    strict_newline: bool = False,
    check_context_terms: bool = False,
    ignore_cjk_space: bool = False,
    no_zero_cjk_check: bool = False,
    ignore_bracket_labels: bool = False,
    protect_bracket_re: re.Pattern[str] | None = DEFAULT_PROTECT_BRACKET_RE,
    allow_extra_paired_tags: frozenset[str] = frozenset(),
    context_byte_limit: str = "off",
) -> dict[str, Any]:
    items = pack.get("items") or []
    matched_terms = pack.get("matched_terms") or []
    expected_ids = [str(it["uid"]) for it in items]
    expected_set = set(expected_ids)
    actual_set = set(trans_map.keys())

    # 预编译本包激活术语的全局最长 span 匹配器（避免长术语误触发短子术语，也避免短别名遮蔽另一术语的更长复合名）
    compiled_active_terms: list[dict[str, Any]] = []
    for t in matched_terms:
        if t.get("tier", "strict") == "strict" or check_context_terms:
            cm = _compile_source_term_matcher(t)
            if cm is not None:
                compiled_active_terms.append(cm)

    # 收集术语表中明确允许保留的英文斜杠形态及非中文已知术语译名，防止误报
    allowed_en_slash: set[str] = set()
    allowed_non_cjk_terms: set[str] = set()
    for t in matched_terms:
        opts, _ = get_translation_options(t)
        for o in opts:
            if o.startswith("/") and o.endswith("/") and len(o) >= 3:
                allowed_en_slash.add(o[1:-1].strip().lower())
            if o and not CJK_RE.search(o) and LETTER_LATIN_CYR_RE.search(o):
                allowed_non_cjk_terms.add(o.strip().lower())
        for core_opt in extract_core_options(opts):
            if core_opt and not CJK_RE.search(core_opt) and LETTER_LATIN_CYR_RE.search(core_opt):
                allowed_non_cjk_terms.add(core_opt.strip().lower())

    errors: list[dict[str, Any]] = []
    warnings: list[dict[str, Any]] = []

    missing_ids = [uid for uid in expected_ids if uid not in actual_set]
    extra_ids = sorted(actual_set - expected_set)
    for uid in missing_ids:
        errors.append({"code": "E_MISSING_ID", "uid": uid, "detail": "译文结果中缺少该 uid"})
    for uid in extra_ids:
        errors.append({"code": "E_EXTRA_ID", "uid": uid, "detail": "译文结果中多出计划外 uid"})

    for it in items:
        uid = str(it["uid"])
        if uid not in trans_map:
            continue
        orig = str(it.get("original") or "")
        zh = trans_map[uid]

        if not zh.strip():
            errors.append({"code": "E_EMPTY", "uid": uid, "detail": "译文为空或全空白"})
            continue

        orig_marks = scan_marks_counter(orig)
        zh_marks = scan_marks_counter(zh)
        orig_nb = non_br_counter(orig_marks)
        zh_nb = non_br_counter(zh_marks)
        if ignore_bracket_labels:
            closing_tags = {
                m.group(1).lower()
                for tok in (*orig_nb.keys(), *zh_nb.keys())
                if (m := BRACKET_CLOSE_TAG_RE.match(tok)) is not None
            }
            orig_nb = filter_bracket_labels(orig_nb, closing_tags, protect_bracket_re=protect_bracket_re)
            zh_nb = filter_bracket_labels(zh_nb, closing_tags, protect_bracket_re=protect_bracket_re)
        if allow_extra_paired_tags:
            orig_nb, zh_nb = relax_extra_paired_tags(orig_nb, zh_nb, orig, zh, allow_extra_paired_tags)
        if orig_nb != zh_nb:
            errors.append(
                {
                    "code": "E_MARK_MISMATCH",
                    "uid": uid,
                    "detail": f"占位符/标签计数不一致：原文 {dict(orig_nb)} vs 译文 {dict(zh_nb)}",
                }
            )

        inv_hits = INVISIBLE_CHAR_RE.findall(zh)
        if inv_hits:
            inv_cnt = Counter(f"U+{ord(ch):04X}" for ch in inv_hits)
            inv_desc = "、".join(f"{k}×{v}" for k, v in sorted(inv_cnt.items()))
            warnings.append(
                {
                    "code": "W_INVISIBLE_CHAR",
                    "uid": uid,
                    "detail": f"译文含零宽/隐形字符：{inv_desc}（易撑爆字节上限或破坏匹配）",
                }
            )

        if context_byte_limit != "off":
            byte_spec = parse_context_byte_limit(str(it.get("context") or ""), context_byte_limit)
            if byte_spec is not None:
                byte_limit, byte_enc = byte_spec
                actual_bytes = encoded_byte_len(zh, byte_enc)
                if actual_bytes > byte_limit:
                    errors.append(
                        {
                            "code": "E_BYTE_LIMIT_EXCEEDED",
                            "uid": uid,
                            "detail": f"超出 context 字节上限（{byte_enc}）：{actual_bytes}/{byte_limit} 字节",
                        }
                    )

        orig_raw_br = sum(n for tok, n in orig_marks.items() if tok.lower() in RAW_BR_TOKENS)
        zh_raw_br = sum(n for tok, n in zh_marks.items() if tok.lower() in RAW_BR_TOKENS)
        orig_xml_br = sum(n for tok, n in orig_marks.items() if tok.lower() in XML_BR_TOKENS)
        zh_xml_br = sum(n for tok, n in zh_marks.items() if tok.lower() in XML_BR_TOKENS)
        if orig_raw_br != zh_raw_br and orig_xml_br != zh_xml_br:
            errors.append(
                {
                    "code": "E_MARK_MISMATCH",
                    "uid": uid,
                    "detail": (
                        f"<br> 与 XML 转义 &lt;br&gt; 混用/误反转义："
                        f"原文 (<br>={orig_raw_br}, &lt;br&gt;={orig_xml_br}) vs "
                        f"译文 (<br>={zh_raw_br}, &lt;br&gt;={zh_xml_br})"
                    ),
                }
            )
        elif orig_raw_br != zh_raw_br:
            target = errors if strict_newline else warnings
            target.append(
                {
                    "code": "W_BR_DIFF",
                    "uid": uid,
                    "detail": f"<br> 数量不一致：原文 {orig_raw_br} vs 译文 {zh_raw_br}",
                }
            )
        elif orig_xml_br != zh_xml_br:
            target = errors if strict_newline else warnings
            target.append(
                {
                    "code": "W_BR_DIFF",
                    "uid": uid,
                    "detail": f"&lt;br&gt; 数量不一致：原文 {orig_xml_br} vs 译文 {zh_xml_br}",
                }
            )

        orig_nl_min, orig_nl_max = newline_count_range(orig)
        zh_nl_min, zh_nl_max = newline_count_range(zh)
        if max(orig_nl_min, zh_nl_min) > min(orig_nl_max, zh_nl_max):
            target = errors if strict_newline else warnings
            extra = "（原文分段/空行已全部丢失）" if (orig_nl_min > 0 and zh_nl_max == 0) else ""
            orig_nl_str = str(orig_nl_min) if orig_nl_min == orig_nl_max else f"{orig_nl_min}..{orig_nl_max}"
            zh_nl_str = str(zh_nl_min) if zh_nl_min == zh_nl_max else f"{zh_nl_min}..{zh_nl_max}"
            target.append(
                {
                    "code": "W_NEWLINE_DIFF",
                    "uid": uid,
                    "detail": f"换行符数量不一致：原文 {orig_nl_str} vs 译文 {zh_nl_str}{extra}",
                }
            )

        orig_clean = strip_marks_and_urls(orig)
        zh_clean = strip_marks_and_urls(zh)

        orig_nums = Counter(NUMBER_RE.findall(orig_clean))
        zh_nums = Counter(NUMBER_RE.findall(zh_clean))
        missing_nums = {k: v - zh_nums[k] for k, v in orig_nums.items() if v > zh_nums[k]}
        if missing_nums:
            warnings.append(
                {
                    "code": "W_NUM_MISSING",
                    "uid": uid,
                    "detail": f"原文数值疑似缺失或改动：{missing_nums}",
                }
            )

        en_runs = EN_RUN_RE.findall(zh_clean)
        if en_runs:
            warnings.append(
                {
                    "code": "W_EN_RESIDUAL",
                    "uid": uid,
                    "detail": f"疑似连续英文残留：{en_runs[:3]}",
                }
            )

        non_latin_notes: list[str] = []
        cyr_hits = CYR_RUN_RE.findall(zh_clean)
        if cyr_hits:
            non_latin_notes.append(f"西里尔 {cyr_hits[:3]}")
        if KANA_CHAR_RE.search(orig_clean):
            kana_hits = KANA_RUN_RE.findall(zh_clean)
            if kana_hits:
                non_latin_notes.append(f"日文假名 {kana_hits[:3]}")
        if HANGUL_CHAR_RE.search(orig_clean):
            hangul_hits = HANGUL_RUN_RE.findall(zh_clean)
            if hangul_hits:
                non_latin_notes.append(f"韩文 {hangul_hits[:3]}")
        if non_latin_notes:
            warnings.append(
                {
                    "code": "W_NON_LATIN_RESIDUAL",
                    "uid": uid,
                    "detail": "疑似非拉丁外文漏译残留：" + "；".join(non_latin_notes),
                }
            )

        if (
            not no_zero_cjk_check
            and not en_runs
            and not non_latin_notes
            and not CJK_RE.search(zh_clean)
            and LETTER_LATIN_CYR_RE.search(zh_clean)
            and not _is_zero_cjk_exempt(zh_clean, allowed_non_cjk_terms, allowed_en_slash)
        ):
            warnings.append(
                {
                    "code": "W_ZERO_CJK_TRANSLATION",
                    "uid": uid,
                    "detail": f"译文不含汉字且含拉丁/西里尔字母（疑似短词未译或英文占位）：{zh_clean.strip()[:40]!r}",
                }
            )

        # 抓取单词级斜杠英文未译残留（如 `返回/beacon/`），排除术语表显式允许保留英文的情形
        slash_en_hits = [
            f"/{m}/"
            for m in SLASH_EN_RE.findall(zh_clean)
            if m.strip().lower() not in allowed_en_slash
        ]
        if slash_en_hits:
            warnings.append(
                {
                    "code": "W_SLASH_EN_RESIDUAL",
                    "uid": uid,
                    "detail": f"疑似斜杠包裹英文未译残留：{slash_en_hits[:3]}",
                }
            )

        # 成对斜体 `/.../` 与星号 `*...*` 片段数量校验（防漏译或丢格式定界符）
        orig_slash_cnt = len(SLASH_SPAN_RE.findall(orig_clean))
        zh_slash_cnt = len(SLASH_SPAN_RE.findall(zh_clean))
        if orig_slash_cnt != zh_slash_cnt:
            warnings.append(
                {
                    "code": "W_STYLE_DELIM_DIFF",
                    "uid": uid,
                    "detail": f"成对斜杠 `/.../` 片段数量不一致：原文 {orig_slash_cnt} vs 译文 {zh_slash_cnt}",
                }
            )

        orig_star_cnt = len(STAR_SPAN_RE.findall(orig_clean))
        zh_star_cnt = len(STAR_SPAN_RE.findall(zh_clean))
        if orig_star_cnt != zh_star_cnt:
            warnings.append(
                {
                    "code": "W_STYLE_DELIM_DIFF",
                    "uid": uid,
                    "detail": f"成对星号 `*...*` 强调片段数量不一致：原文 {orig_star_cnt} vs 译文 {zh_star_cnt}",
                }
            )

        if CJK_RE.search(zh_clean):
            orig_latin_words = {w.lower() for w in STANDALONE_LATIN_WORD_RE.findall(orig_clean)}
            ime_hits: list[str] = []
            for m in IME_PINYIN_RE.finditer(zh_clean):
                tok = m.group(1)
                if tok in IME_ALLOWLIST or tok in orig_latin_words:
                    continue
                if is_pinyin_segmentation(tok) or tok in PINYIN_INITIAL_FRAGMENTS:
                    ime_hits.append(zh_clean[m.start() - 1 : m.end() + 1])
            if ime_hits:
                warnings.append(
                    {
                        "code": "W_IME_PINYIN_LEAK",
                        "uid": uid,
                        "detail": f"疑似输入法拼音漏键残留：{ime_hits[:3]}",
                    }
                )
            if '"' in zh_clean:
                warnings.append({"code": "W_PUNCT_STYLE", "uid": uid,
                                 "detail": '中文译文去标签后残留英文半角直双引号 `"`，建议统一为中文全角引号“”'})
            if ELLIPSIS_RE.search(zh_clean):
                warnings.append({"code": "W_ELLIPSIS_STYLE", "uid": uid, "detail": "中文省略号建议使用完整的……"})
            if DASH_RE.search(zh_clean):
                warnings.append({"code": "W_DASH_HALF", "uid": uid, "detail": "请核对半截破折号或双连字符，中文破折号为——"})
            if ASCII_PUNCT_RE.search(zh_clean):
                warnings.append({"code": "W_ASCII_PUNCT_IN_ZH", "uid": uid, "detail": "汉字紧邻半角逗号、叹号或问号"})
            if not ignore_cjk_space and CJK_SPACE_RE.search(zh_clean):
                warnings.append({"code": "W_CJK_EXTRA_SPACE", "uid": uid, "detail": "汉字之间疑似多余的半角空格"})

        # 全局最长非重叠 span 术语匹配（如 `Royal Straight of 3` 优先于 `Straight of 3`，`Vance Manor` 优先于短别名 `Vance`）
        for t, src_hits, slash_src_hits in match_source_terms_longest_span(orig, compiled_active_terms):
            options, slash_wrapped = get_translation_options(t)
            exact_hits, loose_hits, slash_zh_hits = count_zh_option_hits(zh, options)
            if exact_hits == 0 and loose_hits == 0:
                warnings.append(
                    {
                        "code": "W_TERM_MISSING",
                        "uid": uid,
                        "detail": f"命中硬术语 `{t.get('term')}`（原文 {src_hits} 次），译文未出现建议译名「{t.get('translation')}」",
                    }
                )
            elif src_hits >= 2 and 0 < max(exact_hits, loose_hits) < src_hits:
                warnings.append(
                    {
                        "code": "W_TERM_COUNT_LOW",
                        "uid": uid,
                        "detail": f"同条多次出现一致性提醒：`{t.get('term')}` 在原文出现 {src_hits} 次，但译文主译「{t.get('translation')}」仅出现 {max(exact_hits, loose_hits)} 次（请核对是否漏统一或属合理代词省略）",
                    }
                )
            if slash_src_hits > 0 and slash_wrapped and exact_hits > 0 and slash_zh_hits < slash_src_hits:
                warnings.append(
                    {
                        "code": "W_TERM_SLASH_FMT",
                        "uid": uid,
                        "detail": f"斜杠格式提醒：原文 `/{t.get('term')}/` 出现 {slash_src_hits} 次，但译文带斜杠译名「{t.get('translation')}」仅出现 {slash_zh_hits} 次",
                    }
                )

    gate = "PASS" if not errors else "FAIL"
    return {
        "pack_id": pack.get("pack_id"),
        "gate": gate,
        "item_count": len(items),
        "error_count": len(errors),
        "warning_count": len(warnings),
        "errors": errors,
        "warnings": warnings,
    }


def find_trans_file(trans_dir: Path, pack_id: str) -> Path | None:
    for name in (f"{pack_id}_out.json", f"{pack_id}.json", f"{pack_id}_out.txt", f"{pack_id}.txt"):
        p = trans_dir / name
        if p.is_file():
            return p
    return None


def export_paratranz_files(
    packs: list[dict[str, Any]],
    all_trans: dict[str, str],
    export_dir: Path,
    export_stage: int,
) -> list[dict[str, Any]]:
    by_file: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for pack in packs:
        for it in pack.get("items") or []:
            uid = str(it["uid"])
            if uid not in all_trans:
                continue
            by_file[it["file"]].append(
                {
                    "key": it["key"],
                    "original": it["original"],
                    "translation": all_trans[uid],
                    "stage": export_stage,
                }
            )

    export_dir.mkdir(parents=True, exist_ok=True)
    exported: list[dict[str, Any]] = []
    for fname, rows in sorted(by_file.items()):
        safe_name = re.sub(r'[<>:"/\\|?*]', "_", fname)
        if not safe_name.lower().endswith(".json"):
            safe_name += ".json"
        out_path = export_dir / safe_name
        out_path.write_text(json.dumps(rows, ensure_ascii=False, indent=2), encoding="utf-8")
        exported.append({"source_file": fname, "export_file": out_path.name, "count": len(rows), "stage": export_stage})
    return exported


def audit_guide_integrity(
    guide_path: Path,
    loaded_packs: list[dict[str, Any]],
    samples_meta_path: Path | None = None,
) -> dict[str, Any]:
    """核验盲测隔离纪律：切包后指南是否被修改、指南中是否引用了样本外词条 ID。"""
    findings: list[dict[str, Any]] = []
    guide_bytes = guide_path.read_bytes()
    cur_sha = hashlib.sha256(guide_bytes).hexdigest()
    cur_mtime = datetime.datetime.fromtimestamp(
        guide_path.stat().st_mtime, tz=datetime.timezone.utc
    ).strftime("%Y-%m-%dT%H:%M:%SZ")

    pack_shas = sorted({str((p.get("meta") or {}).get("style_guide_sha256") or "") for p in loaded_packs if (p.get("meta") or {}).get("style_guide_sha256")})
    pack_created = sorted({str((p.get("meta") or {}).get("pack_created_at_utc") or "") for p in loaded_packs if (p.get("meta") or {}).get("pack_created_at_utc")})

    if pack_shas and cur_sha not in pack_shas:
        findings.append(
            {
                "code": "W_GUIDE_MODIFIED_AFTER_PACK",
                "detail": f"当前指南 SHA-256 ({cur_sha[:12]}) 与切包封签 ({pack_shas[0][:12]}) 不一致：切包后曾改动过风格指南",
            }
        )
    if pack_created and cur_mtime > max(pack_created):
        findings.append(
            {
                "code": "W_GUIDE_NEWER_THAN_PACK",
                "detail": f"当前指南修改时间 ({cur_mtime}) 晚于切包时间 ({max(pack_created)})",
            }
        )

    out_of_sample_ids: list[str] = []
    if samples_meta_path is not None:
        meta = json.loads(samples_meta_path.read_text(encoding="utf-8-sig"))
        sample_id_set = {str(x) for x in (meta.get("sample_ids") or [])}
        num_lens = [len(x) for x in sample_id_set if x.isdigit()]
        min_digits = max(6, min(num_lens) - 1) if num_lens else 6
        guide_text = guide_bytes.decode("utf-8-sig")
        # 剔除 ParaTranz 项目号引用（如 ParaTranz 12345 / #12345）
        cleaned_text = re.sub(r"(?i)paratranz\s*#?\d+", " ", guide_text)
        cited_ids = sorted(set(re.findall(rf"(?<!\d)\d{{{min_digits},12}}(?!\d)", cleaned_text)))
        if sample_id_set:
            out_of_sample_ids = [cid for cid in cited_ids if cid not in sample_id_set]
            if out_of_sample_ids:
                findings.append(
                    {
                        "code": "W_GUIDE_OUT_OF_SAMPLE_ID",
                        "detail": f"风格指南引用了 {len(out_of_sample_ids)} 个不在抽样清单 ({samples_meta_path.name}) 中的词条 ID：{out_of_sample_ids[:10]}",
                    }
                )

    return {
        "guide_file": guide_path.name,
        "guide_sha256": cur_sha,
        "guide_mtime_utc": cur_mtime,
        "pack_guide_sha256s": pack_shas,
        "samples_meta_file": samples_meta_path.name if samples_meta_path else None,
        "out_of_sample_ids": out_of_sample_ids,
        "ok": len(findings) == 0,
        "findings": findings,
    }


def build_baseline_comparison(
    loaded_packs: list[dict[str, Any]],
    reviewed_reports: list[dict[str, Any]],
    merged_trans: dict[str, str],
    strict_newline: bool,
    check_context_terms: bool,
    ignore_cjk_space: bool = False,
    no_zero_cjk_check: bool = False,
    ignore_bracket_labels: bool = False,
    protect_bracket_re: re.Pattern[str] | None = DEFAULT_PROTECT_BRACKET_RE,
    allow_extra_paired_tags: frozenset[str] = frozenset(),
    context_byte_limit: str = "off",
) -> dict[str, Any]:
    """用完全相同的 QA 参数评测各包内置原译（existing_translation），与试校结果做同口径对照。"""
    base_reports: list[dict[str, Any]] = []
    base_err_codes: Counter[str] = Counter()
    base_warn_codes: Counter[str] = Counter()
    rev_err_codes: Counter[str] = Counter()
    rev_warn_codes: Counter[str] = Counter()

    total_items = 0
    modified_count = 0
    unchanged_count = 0
    empty_baseline_count = 0
    mod_with_issue = 0
    mod_without_issue = 0
    paired_warnings: list[dict[str, Any]] = []

    for pack, rev_rep in zip(loaded_packs, reviewed_reports):
        items = pack.get("items") or []
        base_map = {str(it["uid"]): str(it.get("existing_translation") or "") for it in items}
        base_rep = check_pack(
            pack,
            base_map,
            strict_newline=strict_newline,
            check_context_terms=check_context_terms,
            ignore_cjk_space=ignore_cjk_space,
            no_zero_cjk_check=no_zero_cjk_check,
            ignore_bracket_labels=ignore_bracket_labels,
            protect_bracket_re=protect_bracket_re,
            allow_extra_paired_tags=allow_extra_paired_tags,
            context_byte_limit=context_byte_limit,
        )
        base_reports.append(base_rep)

        base_issue_uids: set[str] = set()
        for e in base_rep["errors"]:
            base_err_codes[e["code"]] += 1
            base_issue_uids.add(str(e["uid"]))
        for w in base_rep["warnings"]:
            base_warn_codes[w["code"]] += 1
            base_issue_uids.add(str(w["uid"]))
        for e in rev_rep["errors"]:
            rev_err_codes[e["code"]] += 1
        for w in rev_rep["warnings"]:
            rev_warn_codes[w["code"]] += 1

        for it in items:
            uid = str(it["uid"])
            total_items += 1
            btxt = base_map.get(uid, "")
            rtxt = merged_trans.get(uid, "")
            if not btxt.strip():
                empty_baseline_count += 1
            if btxt == rtxt:
                unchanged_count += 1
            else:
                modified_count += 1
                if uid in base_issue_uids:
                    mod_with_issue += 1
                else:
                    mod_without_issue += 1
                if uid in merged_trans:
                    dropped_nums = find_dropped_num_words(str(it.get("original") or ""), btxt, rtxt)
                    if dropped_nums:
                        warn_obj = {
                            "code": "W_NUM_WORD_DROPPED",
                            "uid": uid,
                            "detail": f"配对差分提醒：原文含英文数词 {dropped_nums}，原译已译出对应数字但新稿全部丢失，请核对是否误改数量",
                        }
                        rev_rep["warnings"].append(warn_obj)
                        rev_rep["warning_count"] = len(rev_rep["warnings"])
                        rev_warn_codes["W_NUM_WORD_DROPPED"] += 1
                        paired_warnings.append({"pack_id": pack.get("pack_id"), **warn_obj})

    base_total_err = sum(r["error_count"] for r in base_reports)
    base_total_warn = sum(r["warning_count"] for r in base_reports)
    rev_total_err = sum(r["error_count"] for r in reviewed_reports)
    rev_total_warn = sum(r["warning_count"] for r in reviewed_reports)

    return {
        "baseline": {
            "overall_gate": "PASS" if base_total_err == 0 else "FAIL",
            "total_errors": base_total_err,
            "total_warnings": base_total_warn,
            "error_codes": dict(sorted(base_err_codes.items())),
            "warning_codes": dict(sorted(base_warn_codes.items())),
            "packs": base_reports,
        },
        "reviewed": {
            "overall_gate": "PASS" if rev_total_err == 0 else "FAIL",
            "total_errors": rev_total_err,
            "total_warnings": rev_total_warn,
            "error_codes": dict(sorted(rev_err_codes.items())),
            "warning_codes": dict(sorted(rev_warn_codes.items())),
        },
        "paired_warnings": paired_warnings,
        "changes": {
            "total_items": total_items,
            "modified_count": modified_count,
            "unchanged_count": unchanged_count,
            "empty_baseline_count": empty_baseline_count,
            "modified_rate": round(modified_count / total_items, 4) if total_items else 0.0,
            "modified_with_baseline_qa_issue": mod_with_issue,
            "modified_without_baseline_qa_issue": mod_without_issue,
        },
    }


def render_diff_markdown(
    loaded_packs: list[dict[str, Any]],
    reviewed_reports: list[dict[str, Any]],
    merged_trans: dict[str, str],
    comparison: dict[str, Any],
    options: dict[str, Any],
    guide_audit: dict[str, Any] | None,
) -> str:
    base = comparison["baseline"]
    rev = comparison["reviewed"]
    chg = comparison["changes"]

    lines: list[str] = [
        "# 同口径试校 QA 与逐条对照",
        "",
        f"> 检验参数（原译与试校稿完全一致）：`strict_newline={options['strict_newline']}`、`check_context_terms={options['check_context_terms']}`、"
        f"`ignore_cjk_space={options.get('ignore_cjk_space', False)}`、`no_zero_cjk_check={options.get('no_zero_cjk_check', False)}`、"
        f"`ignore_bracket_labels={options.get('ignore_bracket_labels', False)}`、"
        f"`context_byte_limit={options.get('context_byte_limit', 'off')}`、"
        f"`allow_extra_paired_tags={options.get('allow_extra_paired_tags', [])}`",
        "",
        "## 1. 同口径 QA 总览",
        "",
        "| 检查项 | 原译基线 | 试校建议稿 |",
        "|---|---:|---:|",
        f"| 门禁结论 | **{base['overall_gate']}** | **{rev['overall_gate']}** |",
        f"| 硬错误总数 | {base['total_errors']} | {rev['total_errors']} |",
        f"| 告警总数 | {base['total_warnings']} | {rev['total_warnings']} |",
        "",
        f"- 文本差异：共 **{chg['total_items']}** 条，修改 **{chg['modified_count']}** 条（{chg['modified_rate'] * 100:.1f}%），原样保留 **{chg['unchanged_count']}** 条。此比例不是人工判定的必改率。",
        f"- 改动拆解：其中 **{chg['modified_with_baseline_qa_issue']}** 条原译存在机器 QA 问题，另有 **{chg['modified_without_baseline_qa_issue']}** 条原译无机器 QA 告警（属于语义修正或可选润色，请主校重点核查是否必要）。",
    ]
    if base["error_codes"]:
        lines.append("- 原译硬错误分布：" + "、".join(f"`{k}`×{v}" for k, v in base["error_codes"].items()))
    if base["warning_codes"]:
        lines.append("- 原译告警分布：" + "、".join(f"`{k}`×{v}" for k, v in base["warning_codes"].items()))

    if guide_audit is not None:
        lines.extend(["", "## 2. 盲测与指南完整性核验", ""])
        if guide_audit["ok"]:
            lines.append(f"- 状态：**PASS**（指南 `{guide_audit['guide_file']}` SHA-256 `{guide_audit['guide_sha256'][:12]}` 与切包封签一致，未检出样本外 ID 越界引用）。")
        else:
            lines.append("- 状态：**存在风险提示（请核查）**")
            for fd in guide_audit["findings"]:
                lines.append(f"  - `[{fd['code']}]` {fd['detail']}")

    lines.extend(["", "## 3. 逐条对照", ""])

    for pack, base_rep, rev_rep in zip(loaded_packs, base["packs"], reviewed_reports):
        b_issues: dict[str, list[str]] = defaultdict(list)
        r_issues: dict[str, list[str]] = defaultdict(list)
        for e in base_rep["errors"]:
            b_issues[str(e["uid"])].append(f"[ERR:{e['code']}] {e['detail']}")
        for w in base_rep["warnings"]:
            b_issues[str(w["uid"])].append(f"[WARN:{w['code']}] {w['detail']}")
        for e in rev_rep["errors"]:
            r_issues[str(e["uid"])].append(f"[ERR:{e['code']}] {e['detail']}")
        for w in rev_rep["warnings"]:
            r_issues[str(w["uid"])].append(f"[WARN:{w['code']}] {w['detail']}")

        for it in pack.get("items") or []:
            uid = str(it["uid"])
            orig = str(it.get("original") or "")
            btxt = str(it.get("existing_translation") or "")
            rtxt = merged_trans.get(uid, "")
            bi = b_issues.get(uid, [])
            ri = r_issues.get(uid, [])
            if btxt == rtxt:
                tag = "原样保留"
            elif bi:
                tag = "修改（含QA项）"
            else:
                tag = "修改（语义/润色）"
            lines.append(f"### {uid} · {tag}（`{it.get('key', '')}`）")
            lines.append("")
            lines.append(f"- 原译 QA：{'；'.join(bi) if bi else '无'}")
            lines.append(f"- 试校 QA：{'；'.join(ri) if ri else '无'}")
            lines.append("")
            lines.append("**原文**")
            lines.append("")
            lines.append("```text")
            lines.append(orig)
            lines.append("```")
            lines.append("")
            lines.append("**原译**")
            lines.append("")
            lines.append("```text")
            lines.append(btxt if btxt else "（空）")
            lines.append("```")
            lines.append("")
            lines.append("**建议**")
            lines.append("")
            if btxt == rtxt:
                lines.append("原样保留。")
            else:
                lines.append("```text")
                lines.append(rtxt)
                lines.append("```")
            lines.append("")

    return "\n".join(lines)


def main() -> int:
    _ensure_utf8_stdio()
    parser = argparse.ArgumentParser(description="对 AI 翻译/试校结果执行本地确定性 QA 硬门禁并可选导出 ParaTranz 初稿 JSON。")
    parser.add_argument("--packs-dir", required=True, type=Path, help="build_web_packs.py 输出的包目录")
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--trans-dir", type=Path, help="译文 JSON 目录（命名为 pack_001_out.json 或 pack_001.json）")
    source.add_argument("--audit-dir", type=Path, help="校验 pack_*_audit.json，在同目录写出二审汇总和报告")
    parser.add_argument("--export-patch", type=Path, default=None, help="仅配合 --audit-dir：导出可直接喂给 render_script.py apply --patch 的候选补丁 JSON（并自动分流同目录 *_pending.json 待人裁清单）")
    parser.add_argument(
        "--patch-severity",
        choices=("all", "must_fix", "must_fix_and_consistency"),
        default="all",
        help="仅配合 --export-patch：导出范围（all=必改+术语一致+润色，must_fix_and_consistency=必改+术语一致，must_fix=仅必改；默认 all）",
    )
    parser.add_argument("--split-by-file", action="store_true", help="仅配合 --audit-dir：按文件拆分为 cards/*.md 精简审阅卡片，audit_report.md 输出总览索引")
    parser.add_argument("--export-csv", type=Path, default=None, help="仅配合 --audit-dir：导出 Windows Excel 友好的 UTF-8 BOM（utf-8-sig）审阅 CSV")
    parser.add_argument("--split-punctuation-csv", action="store_true", help="仅配合 --export-csv：将 category=punctuation 项分流至同目录 *_punctuation.csv（UTF-8 BOM）")
    parser.add_argument("--pz-project-id", type=int, default=None, help="仅配合 --audit-dir：传入 ParaTranz 项目 ID 后，定位列 Key 优先并附直达链接，CSV 追加 PZ直达链接列")
    parser.add_argument("--strict-audit-suggestions", action="store_true", help="仅配合 --audit-dir：存在硬异常审校建议（空改/破坏标记/换行差/超字节上限/零宽字符）时返回退出码 2 硬拦截")
    parser.add_argument("--report", type=Path, help="译文 QA 汇总报告 JSON 输出路径（--trans-dir 必填）")
    parser.add_argument("--strict-newline", action="store_true", help="将换行符与 <br> 差异也升级为硬错误 FAIL（做原译 vs 试校对比时务必两端保持同口径）")
    parser.add_argument("--check-context-terms", action="store_true", help="连同 B 档语境参考术语一并做告警检查（默认仅查 A 档硬术语，避免叙事假阳性）")
    parser.add_argument("--ignore-cjk-space", action="store_true", help="不提示汉字之间的半角空格")
    parser.add_argument("--no-zero-cjk-check", action="store_true", help="关闭不含汉字译文的 W_ZERO_CJK_TRANSLATION 告警")
    parser.add_argument("--ignore-bracket-labels", action="store_true", help="对无对应闭合 [/...]、不含 '=' 且未命中保护正则的可译方括号文本标签（如 [Start Task]/[Locked]）不报 E_MARK_MISMATCH")
    parser.add_argument("--protect-bracket-regex", default=None, help="覆盖默认的方括号变量保护正则（默认保护 [q:...]/[var:...] 等冒号命名空间短前缀变量；传空串可关闭）")
    parser.add_argument("--allow-extra-paired-tags", default="", help="允许译文相对原文额外新增严格成对且未破坏嵌套的标签名（逗号分隔，如 b,i）")
    parser.add_argument("--context-byte-limit", choices=("off", "auto", "utf8", "utf16le"), default="off", help="解析 context 中的字节上限并按指定编码校验（默认 off；auto 按 context 关键字识别 utf8/utf16le）")
    parser.add_argument("--compare-baseline", action="store_true", help="使用完全相同的 QA 参数同时评测 pack_*.json 内置原译基线，输出同口径对照与改写统计")
    parser.add_argument("--render-diff", type=Path, default=None, help="可选：自动生成同口径 Markdown 逐条对照报告（会自动启用 --compare-baseline）")
    parser.add_argument("--audit-guide", type=Path, default=None, help="可选：核验风格指南 SHA-256 与切包封签是否一致（防切包后倒灌改指南）")
    parser.add_argument("--strict-guide", action="store_true", help="即使不导出初稿，指南盲测审计失败（guide_audit.ok=false）也将整体门禁判为 FAIL（启用 --export-pz 时指南审计失败始终阻断导出）")
    parser.add_argument("--samples-meta", type=Path, default=None, help="可选：配合 --audit-guide 使用，核验指南引用的词条 ID 是否越界翻查样本外数据")
    parser.add_argument("--allow-partial", action="store_true", help="允许仅校验 trans-dir 中已完成的包")
    parser.add_argument("--propagate-dups", action="store_true", help="按 dup_of 强制使用同包或跨包主条目译文；缺少主译文时即使允许部分校验也报错")
    parser.add_argument("--export-pz", type=Path, default=None, help="可选：所有已检验包 PASS 时，按文件导出 ParaTranz 格式 JSON 目录")
    parser.add_argument("--export-stage", type=int, default=1, choices=(0, 1), help="导出 ParaTranz JSON 的 stage（仅允许 0 或 1，默认 1）")
    args = parser.parse_args()

    allowed_paired_tags = parse_tag_list(args.allow_extra_paired_tags)
    if args.protect_bracket_regex is None:
        protect_bracket_re: re.Pattern[str] | None = DEFAULT_PROTECT_BRACKET_RE
    elif args.protect_bracket_regex == "":
        protect_bracket_re = None
    else:
        try:
            protect_bracket_re = re.compile(args.protect_bracket_regex)
        except re.error as exc:
            parser.error(f"--protect-bracket-regex 无效正则：{exc}")

    if args.audit_dir is not None:
        if (args.export_pz or args.report or args.render_diff or args.compare_baseline
                or args.audit_guide or args.strict_guide or args.samples_meta or args.allow_partial or args.propagate_dups
                or args.strict_newline or args.check_context_terms or args.ignore_cjk_space
                or args.no_zero_cjk_check):
            parser.error("--audit-dir 仅汇总二审结果，不支持译文 QA、对照、指南审计或导出参数")
        if not args.audit_dir.is_dir():
            parser.error("--audit-dir 须指向已有的二审结果目录")
        if args.pz_project_id is not None and args.pz_project_id <= 0:
            parser.error("--pz-project-id 须为正整数")
        if args.split_punctuation_csv and args.export_csv is None:
            parser.error("--split-punctuation-csv 需要配合 --export-csv 使用")
        try:
            index_path = args.packs_dir / "index.json"
            index = json.loads(index_path.read_text(encoding="utf-8-sig")) if index_path.exists() else {}
            summary = aggregate_audit(
                pack_paths(args.packs_dir, index),
                args.audit_dir,
                export_patch=args.export_patch,
                patch_severity=args.patch_severity,
                split_by_file=args.split_by_file,
                export_csv=args.export_csv,
                split_punctuation_csv=args.split_punctuation_csv,
                pz_project_id=args.pz_project_id,
                ignore_bracket_labels=args.ignore_bracket_labels,
                protect_bracket_re=protect_bracket_re,
                allow_extra_paired_tags=allowed_paired_tags,
                context_byte_limit=args.context_byte_limit,
            )
        except (OSError, ValueError, KeyError, TypeError) as exc:
            print(f"二审汇总失败：{exc}", file=sys.stderr)
            return 1
        print(audit_status(summary))
        print(f"详见 {args.audit_dir / 'audit_report.md'}")
        if "split_files" in summary:
            print(f"已按文件拆出 {len(summary['split_files'])} 张审阅卡片 → {args.audit_dir / 'cards'}")
        if "exported_csv" in summary:
            if "exported_punctuation_csv" in summary:
                print(
                    f"已导出分流 UTF-8 BOM CSV：主表 {summary['main_csv_count']} 条 → {summary['exported_csv']}；"
                    f"纯标点 {summary['punctuation_csv_count']} 条 → {summary['exported_punctuation_csv']}"
                )
            else:
                print(f"已导出 UTF-8 BOM CSV → {summary['exported_csv']}")
        if "exported_patch" in summary:
            ep = summary["exported_patch"]
            print(
                f"已导出二审候选补丁（severity={ep['severity_filter']}）：{ep['candidate_count']} 条"
                f"（高风险标红 {ep['flagged_anomaly_count']} 条）→ {ep['patch_file']}"
            )
            print(
                f"待人裁/冲突分流清单：{ep['pending_count']} 条"
                f"（其中 must_fix {ep['pending_must_fix_count']} 条）→ {ep['pending_file']}"
            )
        hard_blocked = args.strict_audit_suggestions and summary.get("suggestion_hard_anomaly_count", 0) > 0
        return 2 if (summary["errors"] or hard_blocked) else 0
    if (args.export_patch is not None or args.split_by_file or args.export_csv is not None
            or args.split_punctuation_csv or args.pz_project_id is not None or args.strict_audit_suggestions):
        parser.error("--export-patch / --split-by-file / --export-csv / --split-punctuation-csv / --pz-project-id / --strict-audit-suggestions 仅支持配合 --audit-dir 使用")
    if not args.report:
        parser.error("--trans-dir 需要同时指定 --report")
    if args.strict_guide and args.audit_guide is None:
        parser.error("--strict-guide 需要配合 --audit-guide 使用")

    qa_options = {
        "strict_newline": args.strict_newline,
        "check_context_terms": args.check_context_terms,
        "ignore_cjk_space": args.ignore_cjk_space,
        "no_zero_cjk_check": args.no_zero_cjk_check,
        "ignore_bracket_labels": args.ignore_bracket_labels,
        "protect_bracket_re": protect_bracket_re,
        "allow_extra_paired_tags": allowed_paired_tags,
        "context_byte_limit": args.context_byte_limit,
    }

    try:
        index_path = args.packs_dir / "index.json"
        index = json.loads(index_path.read_text(encoding="utf-8-sig")) if index_path.exists() else {}
        pack_files = pack_paths(args.packs_dir, index)
    except (OSError, ValueError, KeyError, TypeError) as exc:
        print(f"错误：读取切包清单失败：{exc}", file=sys.stderr)
        return 1
    if not pack_files:
        print(f"错误：目录 {args.packs_dir} 下未找到 pack_*.json。", file=sys.stderr)
        return 1

    pack_reports: list[dict[str, Any]] = []
    all_packs: list[dict[str, Any]] = []
    loaded_packs: list[dict[str, Any]] = []
    merged_trans: dict[str, str] = {}
    missing_packs: list[str] = []
    pending: list[tuple[int, dict[str, str]]] = []
    primary_trans: dict[str, str] = {}

    for pf in pack_files:
        pack = json.loads(pf.read_text(encoding="utf-8-sig"))
        all_packs.append(pack)
        pack_id = str(pack.get("pack_id") or pf.stem)
        tf = find_trans_file(args.trans_dir, pack_id)
        if tf is None:
            missing_packs.append(pack_id)
            continue
        try:
            trans_map = parse_translation_payload(tf)
        except Exception as exc:
            pack_reports.append(
                {
                    "pack_id": pack_id,
                    "gate": "FAIL",
                    "item_count": len(pack.get("items") or []),
                    "error_count": 1,
                    "warning_count": 0,
                    "errors": [{"code": "E_PARSE", "uid": "*", "detail": str(exc)}],
                    "warnings": [],
                }
            )
            continue
        if args.propagate_dups:
            # 只信任主条目所属包的译文，避免其他包多出的 ID 冒充缺失的主条目。
            for item in pack.get("items") or []:
                uid = str(item["uid"])
                if not item.get("dup_of") and uid in trans_map:
                    primary_trans[uid] = trans_map[uid]
        loaded_packs.append(pack)
        pending.append((len(pack_reports), trans_map))
        pack_reports.append({})  # 保留与解析失败包的相对顺序

    if missing_packs and not args.allow_partial:
        print(f"错误：缺少 {len(missing_packs)} 个译文包：{', '.join(missing_packs)}（如只查已完成包，请加 --allow-partial）", file=sys.stderr)
        return 1

    for pack, (report_index, trans_map) in zip(loaded_packs, pending):
        if args.propagate_dups:
            for item in pack.get("items") or []:
                if not item.get("dup_of"):
                    continue
                uid = str(item["uid"])
                primary = str(item["dup_of"])
                if primary in primary_trans:
                    trans_map[uid] = primary_trans[primary]
                else:
                    # 主条目未提交时不能回退到重复项自带的译文，由 QA 报 E_MISSING_ID。
                    trans_map.pop(uid, None)
        pack_reports[report_index] = check_pack(pack, trans_map, **qa_options)
        for item in pack.get("items") or []:
            uid = str(item["uid"])
            if uid in trans_map:
                merged_trans[uid] = trans_map[uid]

    guide_audit: dict[str, Any] | None = None
    if args.audit_guide is not None:
        guide_audit = audit_guide_integrity(args.audit_guide, all_packs, args.samples_meta)

    fail_packs = [r for r in pack_reports if r["gate"] != "PASS"]
    total_errors = sum(r["error_count"] for r in pack_reports)
    total_warnings = sum(r["warning_count"] for r in pack_reports)
    qa_pass = not fail_packs and (args.allow_partial or not missing_packs)
    guide_failed = guide_audit is not None and not guide_audit["ok"]
    partial_export_blocked = bool(args.export_pz and missing_packs)

    export_blocked_reasons: list[str] = []
    if args.export_pz:
        if not qa_pass:
            export_blocked_reasons.append("存在 QA FAIL 包")
        if guide_failed:
            export_blocked_reasons.append("指南盲测审计未通过（guide_audit.ok=false）")
        if partial_export_blocked:
            export_blocked_reasons.append(f"局部检查缺少 {len(missing_packs)} 个译文包，禁止导出残缺初稿")

    overall = "FAIL" if (not qa_pass or export_blocked_reasons or (guide_failed and args.strict_guide)) else "PASS"

    exported_files: list[dict[str, Any]] = []
    if args.export_pz:
        if export_blocked_reasons:
            print(
                "警告：已拒绝导出 ParaTranz 文件（" + "；".join(export_blocked_reasons) + "）。请先修复后再导出。",
                file=sys.stderr,
            )
        else:
            exported_files = export_paratranz_files(loaded_packs, merged_trans, args.export_pz, args.export_stage)

    options_dict = {
        "strict_newline": args.strict_newline,
        "check_context_terms": args.check_context_terms,
        "ignore_cjk_space": args.ignore_cjk_space,
        "no_zero_cjk_check": args.no_zero_cjk_check,
        "ignore_bracket_labels": args.ignore_bracket_labels,
        "protect_bracket_regex": protect_bracket_re.pattern if protect_bracket_re is not None else "",
        "allow_extra_paired_tags": sorted(allowed_paired_tags),
        "context_byte_limit": args.context_byte_limit,
        "allow_partial": args.allow_partial,
        "propagate_dups": args.propagate_dups,
        "strict_guide": args.strict_guide,
    }

    comparison: dict[str, Any] | None = None
    if args.compare_baseline or args.render_diff is not None:
        # 仅对成功解析的包做同口径对照
        valid_reports = [r for r in pack_reports if not any(e["code"] == "E_PARSE" for e in r["errors"])]
        comparison = build_baseline_comparison(
            loaded_packs=loaded_packs,
            reviewed_reports=valid_reports,
            merged_trans=merged_trans,
            **qa_options,
        )
        total_warnings = sum(r["warning_count"] for r in pack_reports)

    summary_report: dict[str, Any] = {
        "schema_version": 2,
        "options": options_dict,
        "overall_gate": overall,
        "checked_packs": len(pack_reports),
        "missing_packs": missing_packs,
        "fail_pack_count": len(fail_packs),
        "total_errors": total_errors,
        "total_warnings": total_warnings,
        "exported_pz_files": exported_files,
        "packs": pack_reports,
    }
    if comparison is not None:
        summary_report["baseline_comparison"] = comparison
    if guide_audit is not None:
        summary_report["guide_audit"] = guide_audit
    if export_blocked_reasons:
        summary_report["export_blocked_reasons"] = export_blocked_reasons

    args.report.parent.mkdir(parents=True, exist_ok=True)
    args.report.write_text(json.dumps(summary_report, ensure_ascii=False, indent=2), encoding="utf-8")

    if args.render_diff is not None and comparison is not None:
        valid_reports = [r for r in pack_reports if not any(e["code"] == "E_PARSE" for e in r["errors"])]
        diff_md = render_diff_markdown(
            loaded_packs=loaded_packs,
            reviewed_reports=valid_reports,
            merged_trans=merged_trans,
            comparison=comparison,
            options=options_dict,
            guide_audit=guide_audit,
        )
        args.render_diff.parent.mkdir(parents=True, exist_ok=True)
        args.render_diff.write_text(diff_md, encoding="utf-8")

    print(
        f"QA 门禁结论：{overall}（strict_newline={args.strict_newline}, check_context_terms={args.check_context_terms}, ignore_cjk_space={args.ignore_cjk_space}）\n"
        f"  已检包数：{len(pack_reports)} | 缺包：{len(missing_packs)} | FAIL 包：{len(fail_packs)}\n"
        f"  硬错误总数：{total_errors} | 警告总数：{total_warnings}\n"
        f"  详细报告：{args.report}"
    )
    if comparison is not None:
        b = comparison["baseline"]
        r = comparison["reviewed"]
        c = comparison["changes"]
        print(
            f"  同口径对照：原译 {b['overall_gate']}（硬错 {b['total_errors']} / 告警 {b['total_warnings']}）"
            f" → 试校 {r['overall_gate']}（硬错 {r['total_errors']} / 告警 {r['total_warnings']}）\n"
            f"  改动统计：修改 {c['modified_count']}/{c['total_items']} 条（{c['modified_rate'] * 100:.1f}%），"
            f"保留 {c['unchanged_count']} 条；其中无原译 QA 告警的修改 {c['modified_without_baseline_qa_issue']} 条"
        )
    if guide_audit is not None:
        if guide_audit["ok"]:
            status = "PASS"
        elif args.export_pz is not None or args.strict_guide:
            status = f"FAIL ({len(guide_audit['findings'])} 项)"
        else:
            status = f"WARN ({len(guide_audit['findings'])} 项)"
        print(f"  指南盲测审计：{status}")
        for fd in guide_audit["findings"]:
            print(f"    - [{fd['code']}] {fd['detail']}")
    if args.render_diff is not None:
        print(f"  同口径逐条对照文档：{args.render_diff}")
    if exported_files:
        print(f"  已导出 ParaTranz 初稿文件（stage={args.export_stage}）：{len(exported_files)} 个 → {args.export_pz}")
    return 0 if overall == "PASS" else 2


if __name__ == "__main__":
    raise SystemExit(main())
