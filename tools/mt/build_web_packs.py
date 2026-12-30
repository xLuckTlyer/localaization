#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""待译/未校对词条切批 + 分级动态术语切片 + 格式标记扫描 + Token 估算器。

支持三种模式：
  - --mode translate（默认）：面向无译文或弃用旧占位稿的纯翻译任务；
  - --mode review：面向已有初稿/现译的“试校模式”，附带现译并要求克制审校、
    重点排查隐蔽语义错误并避免无谓改写；
  - --mode audit：独立审读现译，仅列出必改项与可选润色，不交付整批译文。

核心能力：
  - 支持直接读取单文件、多分页文件（如 s*.json）或目录并按 ID 去重；
  - 保留词条 `key` 给模型识别标题/正文/选项等文体结构（可用 --omit-key 隐藏）；
  - 支持 --key-filter 精准截取单个事件/模块，切包时默认保护连续同事件/同前缀分组不腰斩；
  - 尊重 ParaTranz 术语表显式 caseSensitive 字段，剥离括号注释防假别名；
  - 自动区分 A 档硬术语与 B 档语境参考术语，并豁免斜杠包裹专名（如 /灯塔/）不被短词规则误降级；
  - 统一识别 <<...>>、%var%、{...}、printf %s、<tag>、[tag]、\\n 等多引擎占位符与富文本标签。

纯 Python 3 标准库，零外部依赖。
"""

from __future__ import annotations

import argparse
import datetime
import glob
import hashlib
import json
import re
import sys
from collections import Counter
from pathlib import Path
from typing import Any

WORD_BOUNDARY_CHARS = r"A-Za-zÀ-ÖØ-öø-ÿ\u0400-\u04FF0-9_"
WORD_RE = re.compile(r"[A-Za-zÀ-ÖØ-öø-ÿ\u0400-\u04FF0-9]+(?:['’-][A-Za-zÀ-ÖØ-öø-ÿ\u0400-\u04FF0-9]+)*")
CYRILLIC_WORD_RE = re.compile(r"[\u0400-\u04FF]+(?:['’-][\u0400-\u04FF]+)*")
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
PAREN_NOTE_RE = re.compile(r"\s*[\(（][^\)）]*[\)）]")
UI_NOTE_RE = re.compile(r"(?i)(?:^|[\s,;/、，；])(?:ui|hud|menu|button|ui用|界面|菜单|按钮|按键|控件)(?:$|[\s,;/、，；])")
UI_FILE_RE = re.compile(r"(?i)(?:^|[/_-])(ui|hud|menu|tooltip|tooltips|tutorial|tutorials|achievement|achievements|dictionary|airlocalization|interface|strings_ui)")
DEFAULT_GROUP_RE = re.compile(
    r"^(?:([A-Za-z0-9]+_[A-Za-z0-9-]{4,})_|([^:\s]+:[^:\s]+:[^:\s]+):)|\|\|([^|\s]+)\|\|"
)
HTML_CONTEXT_RE = re.compile(r"<(?:div|span|p|br|strong|em|b|i|img|table|tr|td|a|style)\b", re.IGNORECASE)


def _ensure_utf8_stdio() -> None:
    for stream in (sys.stdout, sys.stderr):
        reconf = getattr(stream, "reconfigure", None)
        if callable(reconf):
            try:
                reconf(encoding="utf-8", errors="replace")
            except Exception:
                pass

POLISH_BASELINE = """## 通用中文润色基线（仅作参考）
- 官方公告和项目风格指南始终优先于本基线，例如窄 UI 指定使用半角括号或半角省略号时从其规定。
- 中文正文用全角标点；按 GB/T 15834，引号外双内单、嵌套交替；跨段引文每段开头加前引号，仅末段末尾加后引号。
- 省略号用“……”，破折号用“——”，不用“…”“—”或“。。。”；英文连字符按语义处理，不机械替换为破折号。
- 仅在明确表达敬意时用“您”，普通 you 用“你”或省略。
- 按钮和选项省去句尾的“了”；不影响原意时，省去多余的 my/your、a 对应的“我的/你的”“一个”及“们”“被”。
- 英文长句按意群拆分，多用动词，少用连串的名词和“的”。
- 中文与占位符、富文本标签之间不额外加空格；相邻变量间保留必要的分隔空格。"""


def load_json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8-sig"))


def unwrap_items(data: Any) -> list[dict[str, Any]]:
    if isinstance(data, list):
        return [x for x in data if isinstance(x, dict)]
    if isinstance(data, dict):
        for key in ("results", "items", "data", "value"):
            if isinstance(data.get(key), list):
                return [x for x in data[key] if isinstance(x, dict)]
    raise ValueError("无法识别的 JSON 结构：期望为对象数组或含 results 数组的对象。")


def load_announcements(path: Path) -> str:
    """只取公告正文与标题；封签与固定提示词共用这份文本。"""
    if path.suffix.lower() != ".json":
        return path.read_text(encoding="utf-8-sig").strip()
    sections: list[str] = []
    for row in unwrap_items(load_json(path)):
        title = str(row.get("title") or "").strip()
        content = str(row.get("content") or "").strip()
        if title or content:
            sections.append(f"### {title}\n\n{content}".rstrip() if title else content)
    return "\n\n".join(sections)


def natural_sort_key(path: Path) -> list[Any]:
    return [int(tok) if tok.isdigit() else tok.lower() for tok in re.split(r"(\d+)", path.name)]


def expand_input_paths(raw_paths: list[str], skip_meta_in_dir: bool = True) -> list[Path]:
    """兼容单文件、多文件、通配符（Windows PowerShell 不自动展开 *.json）及目录输入（按自然序排序）。"""
    resolved: list[Path] = []
    seen: set[Path] = set()
    for raw in raw_paths:
        if any(ch in raw for ch in ("*", "?", "[")):
            for m in sorted((Path(x) for x in glob.glob(raw)), key=natural_sort_key):
                if m.is_file():
                    rp = m.resolve()
                    if rp not in seen:
                        seen.add(rp)
                        resolved.append(m)
            continue
        p = Path(raw)
        if p.is_dir():
            for child in sorted(p.glob("*.json"), key=natural_sort_key):
                if not child.is_file():
                    continue
                if skip_meta_in_dir and (
                    child.name.lower() in ("files.json", "project.json", "announcements.json")
                    or child.name.lower().startswith("terms")
                ):
                    continue
                rp = child.resolve()
                if rp not in seen:
                    seen.add(rp)
                    resolved.append(child)
        elif p.is_file():
            rp = p.resolve()
            if rp not in seen:
                seen.add(rp)
                resolved.append(p)
        else:
            raise FileNotFoundError(f"未找到输入文件或目录：{raw}")
    if not resolved:
        raise FileNotFoundError(f"未匹配到任何 JSON 文件：{raw_paths}")
    return resolved


def load_strings_multi(paths: list[Path]) -> list[dict[str, Any]]:
    merged: list[dict[str, Any]] = []
    seen_ids: set[str] = set()
    seen_fallback: set[tuple[str, str]] = set()
    for p in paths:
        for row in unwrap_items(load_json(p)):
            rid = row.get("id")
            if rid is not None:
                sid = str(rid)
                if sid in seen_ids:
                    continue
                seen_ids.add(sid)
            else:
                fb = (str(row.get("key") or ""), str(row.get("original") or ""))
                if fb in seen_fallback:
                    continue
                seen_fallback.add(fb)
            merged.append(row)
    return merged


def load_drafts(directory: Path) -> dict[str, str]:
    if __package__:
        from .qa_check import parse_translation_payload
    else:
        from qa_check import parse_translation_payload

    files = [path for path in sorted(directory.glob("pack_*_out.json"), key=natural_sort_key) if path.is_file()]
    if not files:
        raise ValueError(f"--drafts-dir 目录中未找到 pack_*_out.json：{directory}")
    drafts: dict[str, str] = {}
    for path in files:
        drafts.update(parse_translation_payload(path))
    return drafts


def build_file_map(files_path: Path | None) -> dict[int, str]:
    if not files_path:
        return {}
    mapping: dict[int, str] = {}
    for row in unwrap_items(load_json(files_path)):
        fid = row.get("id")
        name = row.get("name")
        if fid is not None and name:
            try:
                mapping[int(fid)] = str(name)
            except (TypeError, ValueError):
                pass
    return mapping


def resolve_file_name(item: dict[str, Any], file_map: dict[int, str]) -> str:
    fval = item.get("file")
    if isinstance(fval, str) and fval.strip():
        return fval.strip()
    if isinstance(fval, dict):
        name = fval.get("name") or fval.get("path")
        if name:
            return str(name)
        fid = fval.get("id")
        if fid is not None:
            try:
                if int(fid) in file_map:
                    return file_map[int(fid)]
            except (TypeError, ValueError):
                pass
    fid = item.get("fileId")
    if fid is None and isinstance(fval, int):
        fid = fval
    if fid is not None:
        try:
            if int(fid) in file_map:
                return file_map[int(fid)]
        except (TypeError, ValueError):
            pass
        return f"file_{fid}"
    return "unknown_file"


def word_count(text: str) -> int:
    return len(WORD_RE.findall(text or ""))


def scan_marks(text: str) -> dict[str, int]:
    return dict(Counter(MARK_RE.findall(text or "")))


def estimate_tokens(text: str) -> int:
    zh_chars = sum(1 for ch in text if "\u4e00" <= ch <= "\u9fff")
    cyr_chars = sum(1 for ch in text if "\u0400" <= ch <= "\u04FF")
    cyr_words = len(CYRILLIC_WORD_RE.findall(text))
    latin_words = max(0, word_count(text) - cyr_words)
    other = max(0, len(text) - zh_chars - cyr_chars - latin_words * 5)
    return int(round(zh_chars * 1.5 + cyr_chars * 0.55 + latin_words * 1.35 + other * 0.35))


def is_ui_file(filename: str) -> bool:
    return bool(UI_FILE_RE.search(filename or ""))


def parse_translation_options(translation: str) -> dict[str, Any]:
    """解析术语译文中的多选译法与成对斜杠格式包裹（如 `/领队/`）。"""
    raw = (translation or "").strip()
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
    options: list[str] = []
    for opt in expanded:
        if opt and opt not in options:
            options.append(opt)
    if slash_wrapped and raw not in options:
        options = [raw] + options
    return {
        "options": options or ([raw] if raw else []),
        "slash_wrapped": slash_wrapped,
    }


def normalize_term_aliases(raw_term: dict[str, Any], *, min_length: int = 2) -> list[str]:
    """提取术语可匹配别名：严格剥离括号注释与首尾斜杠包裹，防假别名或斜杠漏匹配。"""
    candidates: list[str] = []

    def add_alias(text: str) -> None:
        cleaned = PAREN_NOTE_RE.sub("", text or "").strip()
        if len(cleaned) >= 3 and cleaned.startswith("/") and cleaned.endswith("/"):
            cleaned = cleaned[1:-1].strip()
        if cleaned and len(cleaned) >= min_length and cleaned not in candidates:
            candidates.append(cleaned)

    add_alias(str(raw_term.get("term") or ""))
    for field in ("variants", "aliases"):
        variants = raw_term.get(field) or []
        if isinstance(variants, str):
            variants = variants.split(",")
        for v in variants:
            add_alias(str(v))
    return candidates


def classify_term(
    raw_term: dict[str, Any],
    aliases: list[str],
    case_sensitive: bool,
    slash_wrapped: bool = False,
) -> tuple[str, str]:
    """返回 (tier, scope):
      - tier: 'strict'（硬术语/专名）或 'context'（语境敏感/易误匹配通用词）
      - scope: 'ui'（显式界面/机制标注）或 'all'
    """
    explicit_tier = str(raw_term.get("tier") or "").strip().lower()
    note = str(raw_term.get("note") or "").strip()
    pos = str(raw_term.get("pos") or "").strip().lower()
    primary = aliases[0] if aliases else ""
    scope = "ui" if UI_NOTE_RE.search(note) else "all"

    if explicit_tier in ("strict", "context"):
        return explicit_tier, scope

    if scope == "ui":
        return "context", "ui"

    # 斜杠包裹专名（如 /灯塔/、/领队/、/斥候/）属于高辨识度世界观专词，豁免短小写词降级
    if slash_wrapped:
        return "strict", "all"

    # 动词/形容词等在叙事中极易与日常词汇撞车（如 buy / charge / rest），归入 context 参考档
    if pos in ("verb", "v", "v.", "adj", "adv", "prep"):
        return "context", "all"

    # 非斜杠的全小写单英文短词（如 turn / order / camp）在非大小写敏感时极易撞普通词义
    if (
        not case_sensitive
        and " " not in primary
        and primary.isascii()
        and primary.islower()
        and len(primary) <= 6
    ):
        return "context", "all"

    return "strict", "all"


def load_extra_terms(path: Path) -> list[dict[str, Any]]:
    data = load_json(path)
    if not isinstance(data, dict):
        raise ValueError(f"{path}：补充术语须为 JSON 对象。")
    # 预扫描结果中，只有命中已确认译文的行可用于提示词。
    field = "matched_from_confirmed" if "matched_from_confirmed" in data else "entries"
    rows = data.get(field)
    if not isinstance(rows, list):
        raise ValueError(f"{path}：需要 matched_from_confirmed 或 entries 数组。")
    return [row for row in rows if isinstance(row, dict)]


def compile_terms(
    raw_paths: list[str],
    extra_paths: list[Path] | None = None,
    *,
    official_index: list[dict[str, Any]] | None = None,
) -> list[dict[str, Any]]:
    """先合并官方分页的别名，再按参数顺序补充未占用的词；可选导出无匹配限制的官方清单。"""
    paths = expand_input_paths(raw_paths, skip_meta_in_dir=False) if raw_paths else []
    terms: dict[tuple[str, str], tuple[dict[str, Any], list[str]]] = {}
    for path in paths:
        for row in unwrap_items(load_json(path)):
            term = str(row.get("term") or "").strip()
            translation = str(row.get("translation") or "").strip()
            if not term:
                continue
            aliases = normalize_term_aliases(row, min_length=1)
            pair = (term, translation)
            if pair in terms:
                # 未启用补充术语/发现时保留旧分页的首条去重口径。
                if not extra_paths and official_index is None:
                    continue
                existing = terms[pair][1]
                existing.extend(alias for alias in aliases if alias not in existing)
            else:
                terms[pair] = (row, aliases)

    if official_index is not None:
        official_index.extend(
            {"term": term, "translation": translation, "aliases": aliases}
            for (term, translation), (_, aliases) in terms.items()
        )
    if extra_paths:
        reserved = {s.casefold() for (term, _), (_, aliases) in terms.items() for s in (term, *aliases)}
        for path in extra_paths:
            for extra in load_extra_terms(path):
                term = str(extra.get("en") or "").strip()
                translation = str(extra.get("zh") or "").strip()
                if not term or not translation:
                    continue
                row = {"term": term, "note": extra.get("note"), "_extra_type": extra.get("type") or ""}
                aliases = normalize_term_aliases(row)
                if not aliases or any(s.casefold() in reserved for s in (term, *aliases)):
                    continue
                reserved.update(s.casefold() for s in (term, *aliases))
                terms[term, translation] = (row, aliases)

    compiled: list[dict[str, Any]] = []
    for (term_en, term_zh), (row, all_aliases) in terms.items():
        # 单字符和未定译名仍受官方清单保护，不作为匹配规则注入。
        aliases = [alias for alias in all_aliases if len(alias) >= 2]
        if not aliases or not term_zh:
            continue

        if "caseSensitive" in row and isinstance(row["caseSensitive"], bool):
            effective_cs = row["caseSensitive"]
        else:
            effective_cs = aliases[0][0].isupper() and any(c.islower() for c in aliases[0])

        parsed_zh = parse_translation_options(term_zh)
        tier, scope = classify_term(row, aliases, effective_cs, slash_wrapped=parsed_zh["slash_wrapped"])

        patterns: list[re.Pattern[str]] = []
        for alias in aliases:
            if parsed_zh["slash_wrapped"] and alias[0].isupper() and any(c.islower() for c in alias):
                pat_slash = re.compile(r"/" + re.escape(alias) + r"/", re.IGNORECASE)
                pat_cap = re.compile(rf"(?<![{WORD_BOUNDARY_CHARS}])" + re.escape(alias) + rf"(?![{WORD_BOUNDARY_CHARS}])")
                patterns.extend([pat_slash, pat_cap])
            else:
                flags = 0 if effective_cs else re.IGNORECASE
                pat_str = rf"(?<![{WORD_BOUNDARY_CHARS}])" + re.escape(alias) + rf"(?![{WORD_BOUNDARY_CHARS}])"
                patterns.append(re.compile(pat_str, flags))

        compiled.append(
            {
                "term": term_en,
                "translation": term_zh,
                "translation_options": parsed_zh["options"],
                "slash_wrapped": parsed_zh["slash_wrapped"],
                "aliases": aliases,
                "note": str(row.get("note") or "").strip(),
                "pos": str(row.get("pos") or "").strip(),
                "caseSensitive": effective_cs,
                "tier": tier,
                "scope": scope,
                "_patterns": patterns,
                **({"source": "extra", "type": row["_extra_type"]} if "_extra_type" in row else {}),
            }
        )
    return compiled


def match_terms_for_chunk(
    items: list[dict[str, Any]],
    compiled_terms: list[dict[str, Any]],
    include_ui_in_narrative: bool = False,
) -> list[dict[str, Any]]:
    joined = "\n".join(x["original"] for x in items)
    chunk_has_ui = any(is_ui_file(x["file"]) for x in items)

    matched: list[dict[str, Any]] = []
    for t in compiled_terms:
        if t["scope"] == "ui" and not chunk_has_ui and not include_ui_in_narrative:
            continue
        if any(pat.search(joined) for pat in t["_patterns"]):
            matched.append(
                {
                    "term": t["term"],
                    "translation": t["translation"],
                    "translation_options": t["translation_options"],
                    "slash_wrapped": t["slash_wrapped"],
                    "aliases": t["aliases"],
                    "note": t["note"],
                    "pos": t["pos"],
                    "caseSensitive": t["caseSensitive"],
                    "tier": "strict" if (t["scope"] == "ui" and chunk_has_ui) else t["tier"],
                    "scope": t["scope"],
                    **({"source": "extra", "type": t["type"]} if t.get("source") == "extra" else {}),
                }
            )
    matched.sort(key=lambda x: (x.get("source") == "extra", 0 if x["tier"] == "strict" else 1, x["term"].lower()))
    return matched


def compile_voices(path: Path) -> list[tuple[re.Pattern[str], dict[str, Any]]]:
    cards = load_json(path)
    if not isinstance(cards, list):
        raise ValueError(f"{path}：角色声音卡须为 JSON 数组。")
    compiled = []
    for card in cards:
        aliases = card.get("aliases") or []
        if isinstance(aliases, str):
            aliases = [aliases]
        names = (card.get("name"), card.get("zh"), *aliases)
        # 下划线既可分隔 key 各段，也可替代多词人名中的空格。不要命中较长单词的内部。
        alternatives = [
            r"[ \t_]+".join(re.escape(part) for part in re.split(r"[ \t_]+", name.strip()))
            for name in names if name and name.strip()
        ]
        if alternatives:
            pattern = r"(?<![A-Za-zÀ-ÖØ-öø-ÿ\u0400-\u04FF0-9])(?:" + "|".join(alternatives) + r")(?![A-Za-zÀ-ÖØ-öø-ÿ\u0400-\u04FF0-9])"
            compiled.append((re.compile(pattern, re.IGNORECASE), card))
    return compiled


def match_voices_for_chunk(
    items: list[dict[str, Any]],
    voices: list[tuple[re.Pattern[str], dict[str, Any]]],
) -> list[dict[str, Any]]:
    if not voices:
        return []
    text = "\n".join(item.get(field, "") for item in items for field in ("original", "key", "context"))
    return [card for pattern, card in voices if pattern.search(text)]


def mark_duplicates(items: list[dict[str, Any]]) -> None:
    """只去掉两端的水平空白，不折叠换行、不改动格式标记或大小写。"""
    first: dict[str, str] = {}
    for item in items:
        original = item["original"].strip(" \t")
        uid = first.setdefault(original, item["uid"])
        if uid != item["uid"]:
            item["dup_of"] = uid


def draft_hint(item: dict[str, Any]) -> str:
    # 照抄原文不作为译法提示；切包里的真实现译仍供 QA 比较。
    draft = item.get("existing_translation") or ""
    return "" if draft.strip() == item["original"].strip() else draft


def build_prompt_texts(
    pack_id: str,
    items: list[dict[str, Any]],
    matched_terms: list[dict[str, Any]],
    style_guide: str,
    mode: str,
    include_draft_hint: bool,
    include_key: bool = True,
    announcements: str = "",
    matched_voices: list[dict[str, Any]] | None = None,
    enable_discovery: bool = False,
    polish_baseline: bool | None = None,
    reference_card: str = "",
    include_context: bool = True,
) -> tuple[str, str]:
    strict_terms = [t for t in matched_terms if t.get("tier") == "strict"]
    context_terms = [t for t in matched_terms if t.get("tier") != "strict"]

    if mode == "audit":
        output_rule = (
            f'仅输出一个合法 JSON 对象，顶层仅含 `checked_count`（整数，必须等于本批总条数 {len(items)}）和 `findings`（数组）。'
            f'只列有问题的条目，无问题时输出 `{{"checked_count": {len(items)}, "findings": []}}`。'
        )
    elif enable_discovery:
        output_rule = (
            "1. **仅输出一个合法的 JSON 对象**，顶层仅含 `translations` 和 `discovered_terms`，不要附加解释或报告。"
            "`translations` 以本批每条 `uid` 字符串为键，以最终简体中文译文字符串为值。"
            "`discovered_terms` 为本批新发现的专名或角色口癖数组，已收录的术语不要重复提交；无新发现时填 `[]`。"
            "每项必须含 `en`（原文）、`zh`（本批译法）、`type`（仅限 `proper_noun` 或 `character_quirk`）和 `note`（说明）四个字符串字段。"
        )
    elif mode == "review":
        output_rule = "1. **仅输出一个合法的 JSON 对象**（用 ```json ... ``` 包裹），键为下方的 `uid` 字符串，值为对应的最终建议简体中文译文（如需直接通过机器 QA，顶层值为纯译文字符串；若另需逐条审校报告，请附在第二个 ```json 代码块之外，并把“必改错项”与“可选润色”明确分开）。"
    else:
        output_rule = "1. **仅输出一个合法的 JSON 对象**（用 ```json ... ``` 包裹），键为下方的 `uid` 字符串，值为对应的简体中文译文。"

    if mode == "audit":
        role_desc = "你是一名独立二审校对员，负责核查游戏英译简中稿。只报告有依据的问题，不重译整批文本。"
        header = f"## 独立二审批次：`{pack_id}`（共 {len(items)} 条）"
        protocol = [
            "### 审校要求与输出协议",
            "1. 逐条对照 `original` 与 `existing_translation`（现译），结合 `file`、`key`、`context` 及角色声音判断语境。原文相同的条目也须分别检查。",
            "2. `must_fix`（必改）：错译、漏译、人物关系或归属译反、动作方向或否定颠倒、数字错误、硬术语不符、明确违反项目规范、占位符或标签损坏、换行丢失、文本截断等硬伤。",
            "3. `consistency`（可选，术语与前后一致，专供主校拍板）：未进官方硬术语表但同批/跨条目译名不统一、称谓/语气前后漂移等一致性疑点；若已明确违反硬术语表或项目硬规，仍归 `must_fix`。",
            "4. `polish`（可选润色）：语义正确但有明显翻译腔、语序生硬或无意重复。保留有意的口吻和重复，不因个人偏好改写准确自然的表达。",
            "5. `findings` 每项仅含五个字符串字段：`uid`（本批原样字符串）、`severity`（must_fix、consistency 或 polish，其中 consistency 可选）、`category`（mistranslation、omission、term、tone、punctuation、format、truncation 之一）、`issue`（非空，说明具体问题和依据）、`suggestion`（优先给可直接替换的完整译文，保留标签、占位符和换行；拿不准时填空字符串，在 issue 写明待人裁的疑点）。",
            "6. 不输出完整译文表、额外字段或 JSON 之外的说明。",
        ]
    elif mode == "review":
        role_desc = "你是一名资深游戏本地化主校，请严格遵循以下《本地化风格指南》逐条审校本批英译简中稿。"
        header = f"## 试校批次：`{pack_id}`（共 {len(items)} 条，审校模式）"
        protocol = [
            "### 审校输出协议（硬规则，务必严格遵守）",
            output_rule,
            "2. 必须包含下方全部 `uid`，**不可遗漏、不可合并、不可改写 `uid`**。",
            "3. 逐条对照 `original`（原文）、`key`（条目角色/事件归属，如有）与 `existing_draft`（现译；缺失时据原文翻译）：",
            "   - **重点排查硬伤与隐蔽语义错误**：术语不一致、人物关系/物主归属译反、动作方向/主被动/否定词弄反、漏译、同条内多次出现的专名漏统一、原文疑似截断、段落空行丢失或残余英文直引号。",
            "   - **克制改写**：现译已准确自然、符合风格指南与项目既有译名习惯时，**直接原样保留**，严禁为改而改；未进术语表的机构、地名或称号（如当局、教会、行会等），若现译已是通顺准确的常见译法，严禁凭个人偏好擅自替换。",
            "4. 原文中的所有占位符与富文本标签（如 `{0}`、`%var%`、`%s`、`<<Image:...>>`、`<color=...>`、`<i>`、`<br>`、`[tag]`、`\\n` 换行空行，以及成对 `/斜体/`、`*强调*` 格式）**必须原样保留且数量完全一致**。",
            "5. 数字（金额、次数、属性、天数等）必须忠于原文，不可增删。",
        ]
    else:
        role_desc = "你是一名专业游戏本地化译者，请严格遵循以下《本地化风格指南》完成本批英译简中任务。"
        header = f"## 翻译批次：`{pack_id}`（共 {len(items)} 条）"
        protocol = [
            "### 输出协议（硬规则，务必严格遵守）",
            output_rule,
            "2. 必须包含下方全部 `uid`，**不可遗漏、不可合并、不可改写 `uid`**，也不要在 JSON 之外写长篇解释。",
            "3. 结合 `key`（如有，可用于分辨标题/正文/选项/同事件上下文）与 `file` 把握文体和选项衔接。",
            "4. 原文中的所有占位符与富文本标签（如 `{0}`、`%var%`、`%s`、`<<Image:...>>`、`<color=...>`、`<i>`、`<br>`、`[tag]`、`\\n` 换行空行，以及成对 `/斜体/`、`*强调*` 格式）**必须原样保留且数量完全一致**。",
            "5. 数字（金额、次数、属性、天数等）必须忠于原文，不可增删；同一条中多次出现同一专名时必须前后统一。",
        ]

    body_lines: list[str] = [header, "", *protocol, ""]
    if mode != "audit" and any("dup_of" in item for item in items):
        body_lines.extend([
            "`dup_of` 指向原文首次出现的 `uid`。请复用该条译文；若首条在其他批次且不可见，请按本条原文处理。"
            "本批每个 `uid` 仍须分别输出完整译文，不得以引用代替，不要补写其他批次的 `uid`。",
            "",
        ])

    body_lines.append("### A 档：本批命中硬术语（专名/固定译名，必须严格遵守）")
    if strict_terms:
        for t in strict_terms:
            note_s = f" — {t['note']}" if t["note"] else ""
            body_lines.append(f"- `{t['term']}` => **{t['translation']}**{note_s}")
    else:
        body_lines.append("- （本批未命中硬术语）")
    body_lines.append("")

    if context_terms:
        body_lines.append("### B 档：语境参考术语（仅当语义确指游戏机制/UI 时采用，普通叙事词义切勿生搬硬套）")
        for t in context_terms:
            note_s = f" — {t['note']}" if t["note"] else ""
            body_lines.append(f"- `{t['term']}` => {t['translation']}{note_s}")
        body_lines.append("")

    if matched_voices:
        body_lines.append("### 本批出场角色声音卡")
        body_lines.extend(f"- {json.dumps(card, ensure_ascii=False)}" for card in matched_voices)
        body_lines.append("")

    unique_files = {str(it.get("file") or "") for it in items}
    single_file = next(iter(unique_files)) if len(unique_files) == 1 else ""

    payload_items: list[dict[str, Any]] = []
    for it in items:
        entry: dict[str, Any] = {"uid": it["uid"]}
        if not single_file:
            entry["file"] = it["file"]
        if include_key and it.get("key") and it["key"] != it["uid"]:
            entry["key"] = it["key"]
        entry["original"] = it["original"]
        if "dup_of" in it:
            entry["dup_of"] = it["dup_of"]
        if include_context and it.get("context"):
            entry["context"] = it["context"]
        if it.get("marks"):
            entry["preserve_marks"] = it["marks"]
        if mode == "audit":
            entry["existing_translation"] = it["existing_translation"]
        elif (mode == "review" or include_draft_hint) and (hint := draft_hint(it)):
            entry["existing_draft"] = hint
        payload_items.append(entry)

    if single_file:
        body_lines.append(f"### 待处理条目（JSON，所属文件：`{single_file}`）")
    else:
        body_lines.append("### 待处理条目（JSON）")
    body_lines.append("```json")
    if payload_items:
        compact_rows = ",\n".join(
            "  " + json.dumps(entry, ensure_ascii=False, separators=(", ", ": "))
            for entry in payload_items
        )
        body_lines.append("[\n" + compact_rows + "\n]")
    else:
        body_lines.append("[]")
    body_lines.append("```")
    body_lines.append("")
    if mode == "audit":
        body_lines.append(output_rule)
    elif enable_discovery:
        body_lines.append(
            '请严格按 `{"translations": {"<uid>": "<简体中文译文>"}, "discovered_terms": '
            '[{"en": "<原文>", "zh": "<本批译法>", "type": "proper_noun", "note": "<说明>"}]}` 输出结果 JSON：'
        )
    else:
        body_lines.append("请严格按 `{\"<uid>\": \"<简体中文译文>\"}` 输出结果 JSON：")

    gem_body = "\n".join(body_lines)

    fixed = [role_desc]
    if announcements:
        fixed.append("## 官方公告\n\n官方公告硬规则优先级高于样本归纳。\n\n" + announcements)
    if style_guide.strip():
        fixed.append(style_guide.strip())
    elif mode != "audit":
        fixed[0] += "请确保语义准确、术语一致且保留全部格式标记。"
    if polish_baseline is None:
        polish_baseline = not style_guide.strip()
    if polish_baseline:
        fixed.append(POLISH_BASELINE)
    if reference_card.strip():
        fixed.append(
            "## 个人风格参考卡（次级参考）\n\n"
            "本参考卡仅为次级个人译风与措辞习惯参考，优先级严格低于官方公告与项目已锁定的《风格指南》；"
            "凡与官方公告、项目《风格指南》或本批硬术语存在冲突时，必须无条件以官方公告、风格指南与硬术语为准。\n\n"
            + reference_card.strip()
        )
    separator = "\n\n---\n\n" if len(fixed) > 1 else "\n\n"
    full_prompt = separator.join([*fixed, gem_body])

    return full_prompt, gem_body


def compute_chunk_breakdown(
    chunk: list[dict[str, Any]],
    matched_terms: list[dict[str, Any]],
    matched_voices: list[dict[str, Any]],
    est_in_full: int,
    est_in_gem: int,
    *,
    mode: str,
    include_draft_hint: bool,
    include_context: bool,
) -> dict[str, int]:
    """估算本包提示词各组成块占比，仅用于成本透明与 context 异常膨胀提醒（不阻断切包）。"""
    orig_text = "\n".join(str(it.get("original") or "") for it in chunk)
    ctx_texts = [str(it.get("context") or "") for it in chunk if include_context and it.get("context")]
    ctx_text = "\n".join(ctx_texts)
    if mode == "audit":
        draft_text = "\n".join(str(it.get("existing_translation") or "") for it in chunk)
    elif mode == "review" or include_draft_hint:
        draft_text = "\n".join(hint for it in chunk if (hint := draft_hint(it)))
    else:
        draft_text = ""
    marks_text = "\n".join(json.dumps(it["marks"], ensure_ascii=False) for it in chunk if it.get("marks"))
    terms_text = "\n".join(f"{t.get('term', '')} {t.get('translation', '')} {t.get('note', '')}" for t in matched_terms)
    voices_text = "\n".join(json.dumps(card, ensure_ascii=False) for card in matched_voices)

    orig_tok = estimate_tokens(orig_text) if orig_text else 0
    ctx_tok = estimate_tokens(ctx_text) if ctx_text else 0
    draft_tok = estimate_tokens(draft_text) if draft_text else 0
    marks_tok = estimate_tokens(marks_text) if marks_text else 0
    terms_tok = estimate_tokens(terms_text) if terms_text else 0
    voices_tok = estimate_tokens(voices_text) if voices_text else 0
    fixed_tok = max(0, est_in_full - est_in_gem)
    shell_tok = max(0, est_in_gem - orig_tok - ctx_tok - draft_tok - marks_tok - terms_tok - voices_tok)
    html_ctx_items = sum(1 for c in ctx_texts if HTML_CONTEXT_RE.search(c))
    return {
        "original_chars": sum(len(str(it.get("original") or "")) for it in chunk),
        "context_chars": sum(len(c) for c in ctx_texts),
        "html_context_items": html_ctx_items,
        "original_tokens": orig_tok,
        "context_tokens": ctx_tok,
        "existing_draft_tokens": draft_tok,
        "preserve_marks_tokens": marks_tok,
        "terms_tokens": terms_tok,
        "voices_tokens": voices_tok,
        "fixed_prompt_tokens": fixed_tok,
        "protocol_and_json_shell_tokens": shell_tok,
    }


def extract_group_id(item: dict[str, Any], group_re: re.Pattern[str] | None) -> str | None:
    if group_re is None:
        return None
    key = str(item.get("key") or "")
    if not key:
        return None
    m = group_re.search(key)
    if not m:
        return None
    if m.lastindex:
        return next((g for g in m.groups() if g), m.group(0))
    return m.group(0)


def chunk_items(
    items: list[dict[str, Any]],
    max_items: int,
    max_words: int,
    group_re: re.Pattern[str] | None = DEFAULT_GROUP_RE,
) -> list[list[dict[str, Any]]]:
    """按文件边界、逻辑分组边界（防事件腰斩）、条数和词数切批。"""
    # 先把连续同文件同 group_id 的条目聚成逻辑块；未命中 group_id 的条目各自独立成块
    units: list[list[dict[str, Any]]] = []
    cur_unit: list[dict[str, Any]] = []
    cur_sig: tuple[str, str] | None = None

    for it in items:
        gid = extract_group_id(it, group_re)
        if gid is not None:
            sig = (it["file"], gid)
            if cur_unit and cur_sig == sig:
                cur_unit.append(it)
            else:
                if cur_unit:
                    units.append(cur_unit)
                cur_unit = [it]
                cur_sig = sig
        else:
            if cur_unit:
                units.append(cur_unit)
                cur_unit = []
                cur_sig = None
            units.append([it])
    if cur_unit:
        units.append(cur_unit)

    packs: list[list[dict[str, Any]]] = []
    current: list[dict[str, Any]] = []
    cur_words = 0
    cur_file: str | None = None

    def flush_current() -> None:
        nonlocal current, cur_words
        if current:
            packs.append(current)
            current = []
            cur_words = 0

    for unit in units:
        u_file = unit[0]["file"]
        u_words = sum(x["words"] for x in unit)
        u_len = len(unit)
        same_file = cur_file is None or u_file == cur_file

        # 若整组可以放进新包，但放进当前包会超限，则提前封包以保护完整事件不跨包
        if current and (not same_file or len(current) + u_len > max_items or cur_words + u_words > max_words):
            flush_current()

        if u_len <= max_items and u_words <= max_words:
            current.extend(unit)
            cur_words += u_words
            cur_file = u_file
        else:
            # 单个逻辑组本身超过上限时，按单条回退切分
            for it in unit:
                w = it["words"]
                if current and (len(current) >= max_items or cur_words + w > max_words):
                    flush_current()
                current.append(it)
                cur_words += w
                cur_file = u_file

    flush_current()
    return packs


def select_pilot_subset(items: list[dict[str, Any]], limit: int, mode: str) -> list[dict[str, Any]]:
    if limit <= 0 or len(items) <= limit:
        return items
    if mode == "sequential":
        return items[:limit]
    step = len(items) / limit
    picked: list[dict[str, Any]] = []
    seen: set[int] = set()
    for i in range(limit):
        idx = min(len(items) - 1, int(round(i * step)))
        while idx in seen and idx + 1 < len(items):
            idx += 1
        if idx not in seen:
            seen.add(idx)
            picked.append(items[idx])
    return picked


def main() -> int:
    _ensure_utf8_stdio()
    parser = argparse.ArgumentParser(description="切分待译/待校词条、分级动态匹配术语并生成网页端/API 提示词包。")
    parser.add_argument(
        "--strings",
        required=True,
        nargs="+",
        help="一个或多个 ParaTranz 词条 JSON（支持分页 s*.json 通配符或目录）",
    )
    parser.add_argument("--files", type=Path, default=None, help="可选：ParaTranz 文件列表 JSON（files.json）")
    parser.add_argument("--terms", nargs="*", default=[], help="可选：一个或多个 ParaTranz 术语分页 JSON（支持通配符）")
    parser.add_argument("--style-guide", type=Path, default=None, help="可选：风格指南 Markdown 文件路径")
    parser.add_argument("--reference-card", type=Path, default=None, help="可选：个人风格参考卡 Markdown（次级参考，置于公告与风格指南之后）")
    baseline = parser.add_mutually_exclusive_group()
    baseline.add_argument("--polish-baseline", action="store_true", help="加入通用中文润色基线（未指定 --style-guide 时默认开启）")
    baseline.add_argument("--no-polish-baseline", dest="polish_baseline", action="store_false", help="关闭通用中文润色基线")
    parser.set_defaults(polish_baseline=None)
    parser.add_argument("--announcements", type=Path, help="官方公告（ParaTranz JSON 或 Markdown），优先于风格指南")
    parser.add_argument("--extra-terms", action="append", type=Path, help="补充术语（可重复）：预扫描的 matched_from_confirmed 或发现登记表的 entries")
    parser.add_argument("--voices", type=Path, help="角色声音卡 JSON 数组，按本批原文、key 和上下文匹配")
    parser.add_argument("--dedup", action="store_true", help="标记选中条目中重复的原文，要求复用首条译文并输出所有 uid（audit 模式忽略）")
    parser.add_argument("--enable-discovery", action="store_true", help="要求返回 translations 和 discovered_terms，另在索引中保留官方术语清单（audit 模式忽略）")
    parser.add_argument("--mode", choices=("translate", "review", "audit"), default="translate", help="工作模式：translate=全新翻译（默认），review=附带现译进行试校/纠错，audit=独立二审，仅报告问题")
    parser.add_argument("--drafts-dir", type=Path, help="按自然序读取 pack_*_out.json，按 uid 覆盖快照现译，未命中时沿用快照")
    parser.add_argument("--include-empty-drafts", action="store_true", help="audit 模式也纳入空白现译（默认跳过）")
    parser.add_argument("--target-stages", default="0,1,2", help="纳入处理范围的 stage 列表，逗号分隔（默认 0,1,2，跳过已校对 stage>=5）")
    parser.add_argument("--file-filter", default="", help="可选：只处理文件名匹配此子串/正则的词条")
    parser.add_argument("--key-filter", default="", help="可选：只处理 key 匹配此子串/正则的词条（如按事件 ID 精准抽取整组事件）")
    parser.add_argument("--limit-items", type=int, default=0, help="可选：限制总条数（如设为 60 做小批量试点；0 表示全部）")
    parser.add_argument("--sample-mode", choices=("sequential", "stratified"), default="sequential", help="配合 --limit-items 的取样方式（默认 sequential，stratified 均匀抽样）")
    parser.add_argument("--max-items", type=int, help="每批最大条数（默认 25；启用术语发现时默认 40）")
    parser.add_argument("--max-words", type=int, default=2500, help="每批最大英文词数（默认 2500）")
    parser.add_argument("--group-key-regex", default="", help="可选：自定义逻辑分组正则（取首个非空捕获组作为组 ID，默认自动识别 prefix_id_、三段冒号与 ||<id>|| 避免切碎事件；传 'none' 关闭）")
    parser.add_argument("--omit-key", action="store_true", help="不在发给 AI 的条目中附带 key 字段（默认保留，帮助模型识别标题/选项/事件归属）")
    parser.add_argument("--omit-context", action="store_true", help="不在发给 AI 的条目中附带 context 字段（用于上游 context 误含大段 HTML 样式或重复前后文时剥离重切）")
    parser.add_argument("--include-draft-hint", action="store_true", help="translate 模式下也附带现有未校对译文作参考（review 模式默认自动附带）")
    parser.add_argument("--include-ui-terms-in-narrative", action="store_true", help="即使在非 UI 叙事文件中也把 note 标为 UI 的术语放入 B 档参考（默认过滤防误伤）")
    parser.add_argument("--out-dir", required=True, type=Path, help="输出目录")
    args = parser.parse_args()
    if args.mode == "audit":
        args.enable_discovery = False
        args.dedup = False
    if args.polish_baseline is None:
        args.polish_baseline = args.style_guide is None
    if args.drafts_dir and not args.drafts_dir.is_dir():
        parser.error("--drafts-dir 必须指向现有目录")
    try:
        drafts = load_drafts(args.drafts_dir) if args.drafts_dir else {}
    except ValueError as exc:
        parser.error(str(exc))
    if args.max_items is None:
        args.max_items = 40 if args.enable_discovery else 25

    target_stages = {int(x.strip()) for x in args.target_stages.split(",") if x.strip() != ""}
    string_paths = expand_input_paths(args.strings)
    raw_items = load_strings_multi(string_paths)
    file_map = build_file_map(args.files)
    official_index: list[dict[str, Any]] | None = [] if args.enable_discovery else None
    compiled_terms = compile_terms(args.terms, args.extra_terms, official_index=official_index)
    voices = compile_voices(args.voices) if args.voices else []
    announcements = load_announcements(args.announcements) if args.announcements else ""
    style_guide = ""
    fixed_meta: dict[str, Any] = {}
    if args.style_guide:
        guide_bytes = args.style_guide.read_bytes()
        style_guide = guide_bytes.decode("utf-8-sig")
        guide_mtime = datetime.datetime.fromtimestamp(
            args.style_guide.stat().st_mtime, tz=datetime.timezone.utc
        ).strftime("%Y-%m-%dT%H:%M:%SZ")
        fixed_meta = {
            "style_guide_file": args.style_guide.name,
            "style_guide_sha256": hashlib.sha256(guide_bytes).hexdigest(),
            "style_guide_mtime_utc": guide_mtime,
        }
    fixed_meta["polish_baseline"] = args.polish_baseline
    if args.drafts_dir:
        fixed_meta["drafts_source"] = args.drafts_dir.resolve().name
    if args.announcements:
        fixed_meta["announcements_sha256"] = hashlib.sha256(announcements.encode("utf-8")).hexdigest()
    reference_card = ""
    if args.reference_card:
        ref_bytes = args.reference_card.read_bytes()
        reference_card = ref_bytes.decode("utf-8-sig")
        fixed_meta["reference_card_file"] = args.reference_card.name
        fixed_meta["reference_card_sha256"] = hashlib.sha256(ref_bytes).hexdigest()
    if args.enable_discovery:
        fixed_meta["enable_discovery"] = True
    if args.omit_context:
        fixed_meta["omit_context"] = True
    pack_created_at_utc = datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    file_re = re.compile(args.file_filter, re.IGNORECASE) if args.file_filter else None
    key_re = re.compile(args.key_filter, re.IGNORECASE) if args.key_filter else None

    if args.group_key_regex.lower() == "none":
        group_re: re.Pattern[str] | None = None
    elif args.group_key_regex:
        group_re = re.compile(args.group_key_regex)
    else:
        group_re = DEFAULT_GROUP_RE

    skipped_empty_drafts = 0
    filtered: list[dict[str, Any]] = []
    for idx, row in enumerate(raw_items, 1):
        uid = str(row.get("id")) if row.get("id") is not None else f"row_{idx:05d}"
        if uid in drafts:
            row["translation"] = drafts[uid]
        try:
            stage = int(row.get("stage", 0) or 0)
        except (TypeError, ValueError):
            stage = 0
        if stage not in target_stages:
            continue
        orig = str(row.get("original") or "")
        if not orig.strip():
            continue
        fname = resolve_file_name(row, file_map)
        if file_re and not file_re.search(fname):
            continue
        key_str = str(row.get("key") or uid)
        if key_re and not key_re.search(key_str):
            continue
        existing_trans = str(row.get("translation") or "")
        if args.mode == "audit" and not args.include_empty_drafts and not existing_trans.strip():
            skipped_empty_drafts += 1
            continue
        filtered.append(
            {
                "uid": uid,
                "pz_id": row.get("id"),
                "key": key_str,
                "file": fname,
                "stage": stage,
                "context": str(row.get("context") or "").strip(),
                "original": orig,
                "existing_translation": existing_trans,
                "words": word_count(orig),
                "marks": scan_marks(orig),
            }
        )

    if args.mode == "audit":
        print(f"独立二审模式：跳过空白现译 {skipped_empty_drafts} 条。")
    if not filtered:
        print(f"错误：未筛选出满足 target-stages={sorted(target_stages)} 的待处理条目。", file=sys.stderr)
        return 1

    total_eligible = len(filtered)
    total_eligible_words = sum(x["words"] for x in filtered)
    chosen = select_pilot_subset(filtered, args.limit_items, args.sample_mode)
    if args.drafts_dir:
        draft_hits = sum(1 for item in chosen if item["uid"] in drafts)
        snapshot_fallbacks = len(chosen) - draft_hits
        print(f"初稿覆盖（--drafts-dir）：命中 {draft_hits} 条，沿用快照 {snapshot_fallbacks} 条。")
    if args.dedup:
        mark_duplicates(chosen)
    grouped_items = sum(1 for item in chosen if extract_group_id(item, group_re) is not None)
    chunks = chunk_items(chosen, max_items=args.max_items, max_words=args.max_words, group_re=group_re)

    args.out_dir.mkdir(parents=True, exist_ok=True)
    index_entries: list[dict[str, Any]] = []
    total_in_full = 0
    total_in_gem = 0
    total_out_est = 0
    breakdown_totals: Counter[str] = Counter()

    for i, chunk in enumerate(chunks, 1):
        pack_id = f"pack_{i:03d}"
        matched_terms = match_terms_for_chunk(
            chunk,
            compiled_terms,
            include_ui_in_narrative=args.include_ui_terms_in_narrative,
        )
        matched_voices = match_voices_for_chunk(chunk, voices)
        prompt_full, prompt_gem = build_prompt_texts(
            pack_id=pack_id,
            items=chunk,
            matched_terms=matched_terms,
            style_guide=style_guide,
            mode=args.mode,
            include_draft_hint=args.include_draft_hint,
            include_key=not args.omit_key,
            announcements=announcements,
            matched_voices=matched_voices,
            enable_discovery=args.enable_discovery,
            polish_baseline=args.polish_baseline,
            reference_card=reference_card,
            include_context=not args.omit_context,
        )
        words_sum = sum(x["words"] for x in chunk)
        est_in_full = estimate_tokens(prompt_full)
        est_in_gem = estimate_tokens(prompt_gem)
        if args.mode == "audit":
            # 稀疏报告：固定 JSON 开销，假设约一成条目有问题，每项含短说明和修改建议。
            est_out = 16 + round(len(chunk) * 0.1 * 90)
        else:
            est_out = int(round(words_sum * 1.7 + len(chunk) * 12))
        total_in_full += est_in_full
        total_in_gem += est_in_gem
        total_out_est += est_out
        chunk_bd = compute_chunk_breakdown(
            chunk,
            matched_terms,
            matched_voices,
            est_in_full,
            est_in_gem,
            mode=args.mode,
            include_draft_hint=args.include_draft_hint,
            include_context=not args.omit_context,
        )
        breakdown_totals.update(chunk_bd)

        strict_cnt = sum(1 for t in matched_terms if t["tier"] == "strict")
        context_cnt = len(matched_terms) - strict_cnt

        pack_obj = {
            "schema_version": 2,
            "mode": args.mode,
            "pack_id": pack_id,
            "meta": {
                "mode": args.mode,
                "item_count": len(chunk),
                "word_count": words_sum,
                "files": sorted({x["file"] for x in chunk}),
                "matched_term_count": len(matched_terms),
                "strict_term_count": strict_cnt,
                "context_term_count": context_cnt,
                "est_input_tokens_full": est_in_full,
                "est_input_tokens_gem": est_in_gem,
                "est_output_tokens": est_out,
                "pack_created_at_utc": pack_created_at_utc,
                **fixed_meta,
                **({"voice_count": len(matched_voices)} if args.voices else {}),
            },
            "matched_terms": matched_terms,
            **({"matched_voices": matched_voices} if args.voices else {}),
            "items": chunk,
            "prompt_full": prompt_full,
            "prompt_gem_body": prompt_gem,
        }

        pack_json_path = args.out_dir / f"{pack_id}.json"
        pack_txt_path = args.out_dir / f"{pack_id}_prompt.txt"
        pack_json_path.write_text(json.dumps(pack_obj, ensure_ascii=False, indent=2), encoding="utf-8")
        pack_txt_path.write_text(prompt_full, encoding="utf-8")

        index_entries.append(
            {
                "pack_id": pack_id,
                "json_file": pack_json_path.name,
                "prompt_file": pack_txt_path.name,
                **pack_obj["meta"],
            }
        )

    chosen_words = sum(x["words"] for x in chosen)
    scale_factor = (total_eligible_words / chosen_words) if chosen_words > 0 else 1.0
    orig_chars = breakdown_totals["original_chars"]
    ctx_chars = breakdown_totals["context_chars"]
    ctx_ratio = round(ctx_chars / orig_chars, 2) if orig_chars > 0 else 0.0
    html_ctx_items = breakdown_totals["html_context_items"]
    input_breakdown = {
        "original_chars": orig_chars,
        "context_chars": ctx_chars,
        "context_to_original_ratio": ctx_ratio,
        "html_context_items": html_ctx_items,
        "original_tokens": breakdown_totals["original_tokens"],
        "context_tokens": breakdown_totals["context_tokens"],
        "existing_draft_tokens": breakdown_totals["existing_draft_tokens"],
        "preserve_marks_tokens": breakdown_totals["preserve_marks_tokens"],
        "terms_tokens": breakdown_totals["terms_tokens"],
        "voices_tokens": breakdown_totals["voices_tokens"],
        "fixed_prompt_tokens": breakdown_totals["fixed_prompt_tokens"],
        "protocol_and_json_shell_tokens": breakdown_totals["protocol_and_json_shell_tokens"],
    }
    pack_warnings: list[dict[str, str]] = []
    if orig_chars > 0 and ctx_chars > orig_chars * 1.5 and ctx_chars >= 500:
        pack_warnings.append(
            {
                "code": "W_CONTEXT_BLOAT",
                "detail": (
                    f"context 总字符数 ({ctx_chars:,}) 为原文 ({orig_chars:,}) 的 {ctx_ratio:.2f} 倍（>1.5x）；"
                    "请先核查是否误打包了重复前后文、HTML 排版代码或开发元数据——"
                    "若属误打包，请先清洗或加 --omit-context 重切；若确属必要语境，提醒流程成本后可继续。"
                ),
            }
        )
    if html_ctx_items > 0:
        pack_warnings.append(
            {
                "code": "W_CONTEXT_HTML",
                "detail": (
                    f"检测到 {html_ctx_items} 条 context 含 HTML 标签（如 <div>/<img>/样式代码）；"
                    "原样发送会额外消耗字数并可能干扰模型，若非刻意提供给 AI，建议先剥离 HTML 或加 --omit-context 重切。"
                ),
            }
        )

    index_payload = {
        "schema_version": 2,
        "mode": args.mode,
        "pack_created_at_utc": pack_created_at_utc,
        **fixed_meta,
        **({"official_terms": official_index} if official_index is not None else {}),
        "summary": {
            "input_files": len(string_paths),
            **({"skipped_empty_drafts": skipped_empty_drafts} if args.mode == "audit" else {}),
            "eligible_items": total_eligible,
            "eligible_words": total_eligible_words,
            "selected_items": len(chosen),
            "selected_words": chosen_words,
            "grouped_items": grouped_items,
            "pack_count": len(chunks),
            "total_terms_loaded": len(compiled_terms),
            "est_input_tokens_full_total": total_in_full,
            "est_input_tokens_gem_total": total_in_gem,
            "est_output_tokens_total": total_out_est,
            "projected_full_scope_scale": round(scale_factor, 2),
            "projected_full_input_tokens_gem": int(round(total_in_gem * scale_factor)),
            "projected_full_output_tokens": int(round(total_out_est * scale_factor)),
            "input_breakdown": input_breakdown,
            "warnings": pack_warnings,
        },
        "packs": index_entries,
    }
    (args.out_dir / "index.json").write_text(
        json.dumps(index_payload, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )

    print(
        f"切批完成（mode={args.mode}）：{args.out_dir}\n"
        f"  输入文件数：{len(string_paths)} | 符合条件全量：{total_eligible} 条 / {total_eligible_words:,} 英文词\n"
        f"  本轮切包范围：{len(chosen)} 条 / {chosen_words:,} 英文词 → 共 {len(chunks)} 包（事件分组命中 {grouped_items}/{len(chosen)} 条）\n"
        f"  本轮估算 Token：完整提示词输入 ~{total_in_full:,} | Gem 模式输入 ~{total_in_gem:,} | 预期输出 ~{total_out_est:,}\n"
        f"  输入构成估算：原文 ~{input_breakdown['original_tokens']:,} | context ~{input_breakdown['context_tokens']:,}（{ctx_ratio:.2f}x 原文）"
        f" | 现译 ~{input_breakdown['existing_draft_tokens']:,} | 标记提示 ~{input_breakdown['preserve_marks_tokens']:,}"
        f" | 术语 ~{input_breakdown['terms_tokens']:,} | 声音卡 ~{input_breakdown['voices_tokens']:,}"
        f" | 固定前缀 ~{input_breakdown['fixed_prompt_tokens']:,} | 协议与JSON壳 ~{input_breakdown['protocol_and_json_shell_tokens']:,}\n"
        f"  按当前切包口径外推全量（×{scale_factor:.2f}）：输入 ~{int(round(total_in_gem * scale_factor)):,} / 输出 ~{int(round(total_out_est * scale_factor)):,}"
    )
    for w in pack_warnings:
        print(f"  [WARN:{w['code']}] {w['detail']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
