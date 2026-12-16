#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""待译/未校对词条切批 + 分级动态术语切片 + 格式标记扫描 + Token 估算器。

支持双模式：
  - --mode translate（默认）：面向无译文或弃用旧占位稿的纯翻译任务；
  - --mode review：面向已有初稿/现译的“试校模式”，附带现译并要求克制审校、
    重点排查隐蔽语义错误并避免无谓改写。

核心能力（基于真实高文本量项目复盘固化）：
  - 支持直接读取单文件、多分页文件（如 s*.json）或目录并按 ID 去重；
  - 保留词条 `key` 给模型识别标题/正文/选项等文体结构（可用 --omit-key 隐藏）；
  - 支持 --key-filter 精准截取单个事件/模块，切包时默认保护连续同事件/同前缀分组不腰斩；
  - 尊重 ParaTranz 术语表显式 caseSensitive 字段，剥离括号注释防假别名；
  - 自动区分 A 档硬术语与 B 档语境参考术语，并豁免斜杠包裹专名（如 /旅驿/）不被短词规则误降级；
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

WORD_RE = re.compile(r"[A-Za-z0-9]+(?:['’-][A-Za-z0-9]+)*")
MARK_RE = re.compile(
    r"<<[^>\r\n]{1,120}>>"
    r"|%[A-Za-z_][A-Za-z0-9_]{1,48}%"
    r"|\{[^{}\r\n]{1,64}\}"
    r"|(?<!\d)%(?:\d+\$)?[-+#0]*\d*(?:\.\d+)?[hlL]?[diuoxXfFeEgGcsp](?![A-Za-z0-9_%])"
    r"|</?[A-Za-z][A-Za-z0-9_=-]*(?:[^>\r\n]{0,80})?/?>"
    r"|\[/?[A-Za-z][A-Za-z0-9_=-]*(?:[^\]\r\n]{0,64})?/?\]"
    r"|\\[nrt]"
)
PAREN_NOTE_RE = re.compile(r"\s*[\(（][^\)）]*[\)）]")
UI_NOTE_RE = re.compile(r"(?i)(?:^|[\s,;/、，；])(?:ui|hud|menu|button|ui用|界面|菜单|按钮|按键|控件)(?:$|[\s,;/、，；])")
UI_FILE_RE = re.compile(r"(?i)(?:^|[/_-])(ui|hud|menu|tooltip|tooltips|tutorial|tutorials|achievement|achievements|dictionary|airlocalization|interface|strings_ui)")
DEFAULT_GROUP_RE = re.compile(r"^([A-Za-z0-9]+_[A-Za-z0-9-]{4,})_")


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
                    child.name.lower() in ("files.json", "project.json")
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
    en_words = word_count(text)
    other = max(0, len(text) - zh_chars - en_words * 5)
    return int(round(zh_chars * 1.5 + en_words * 1.35 + other * 0.35))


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


def normalize_term_aliases(raw_term: dict[str, Any]) -> list[str]:
    """提取术语可匹配别名：严格剥离括号注释与首尾斜杠包裹，防假别名或斜杠漏匹配。"""
    candidates: list[str] = []

    def add_alias(text: str) -> None:
        cleaned = PAREN_NOTE_RE.sub("", text or "").strip()
        if len(cleaned) >= 3 and cleaned.startswith("/") and cleaned.endswith("/"):
            cleaned = cleaned[1:-1].strip()
        if cleaned and len(cleaned) >= 2 and cleaned not in candidates:
            candidates.append(cleaned)

    add_alias(str(raw_term.get("term") or ""))
    variants = raw_term.get("variants") or []
    if isinstance(variants, str):
        variants = [v.strip() for v in variants.split(",") if v.strip()]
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
    note = str(raw_term.get("note") or "").strip()
    pos = str(raw_term.get("pos") or "").strip().lower()
    primary = aliases[0] if aliases else ""

    if UI_NOTE_RE.search(note):
        return "context", "ui"

    # 斜杠包裹专名（如 /旅驿/、/领队/、/斥候/）属于高辨识度世界观专词，豁免短小写词降级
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


def compile_terms(raw_paths: list[str]) -> list[dict[str, Any]]:
    if not raw_paths:
        return []
    paths = expand_input_paths(raw_paths, skip_meta_in_dir=False)
    compiled: list[dict[str, Any]] = []
    seen_keys: set[tuple[str, str]] = set()
    for p in paths:
        for row in unwrap_items(load_json(p)):
            term_en = str(row.get("term") or "").strip()
            term_zh = str(row.get("translation") or "").strip()
            if not term_en or not term_zh:
                continue
            dedup = (term_en, term_zh)
            if dedup in seen_keys:
                continue
            seen_keys.add(dedup)
            aliases = normalize_term_aliases(row)
            if not aliases:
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
                    pat_cap = re.compile(r"(?<![A-Za-z0-9_])" + re.escape(alias) + r"(?![A-Za-z0-9_])")
                    patterns.extend([pat_slash, pat_cap])
                else:
                    flags = 0 if effective_cs else re.IGNORECASE
                    pat_str = r"(?<![A-Za-z0-9_])" + re.escape(alias) + r"(?![A-Za-z0-9_])"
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
                }
            )
    matched.sort(key=lambda x: (0 if x["tier"] == "strict" else 1, x["term"].lower()))
    return matched


def build_prompt_texts(
    pack_id: str,
    items: list[dict[str, Any]],
    matched_terms: list[dict[str, Any]],
    style_guide: str,
    mode: str,
    include_draft_hint: bool,
    include_key: bool = True,
) -> tuple[str, str]:
    strict_terms = [t for t in matched_terms if t.get("tier") == "strict"]
    context_terms = [t for t in matched_terms if t.get("tier") != "strict"]

    if mode == "review":
        header = f"## 试校批次：`{pack_id}`（共 {len(items)} 条，审校模式）"
        protocol = [
            "### 审校输出协议（硬规则，务必严格遵守）",
            "1. **仅输出一个合法的 JSON 对象**（用 ```json ... ``` 包裹），键为下方的 `uid` 字符串，值为对应的最终建议简体中文译文（如需直接通过机器 QA，顶层值为纯译文字符串；若另需逐条审校报告，请附在第二个 ```json 代码块之外，并把“必改错项”与“可选润色”明确分开）。",
            "2. 必须包含下方全部 `uid`，**不可遗漏、不可合并、不可改写 `uid`**。",
            "3. 逐条对照 `original`（原文）、`key`（条目角色/事件归属，如有）与 `existing_draft`（现译）：",
            "   - **重点排查硬伤与隐蔽语义错误**：术语不一致、人物关系/物主归属译反、动作方向/主被动/否定词弄反、漏译、同条内多次出现的专名漏统一、原文疑似截断、段落空行丢失或残余英文直引号。",
            "   - **克制改写**：现译已准确自然、符合风格指南与项目既有译名习惯时，**直接原样保留**，严禁为改而改；未进术语表的机构、地名或称号（如当局、教会、行会等），若现译已是通顺准确的常见译法，严禁凭个人偏好擅自替换。",
            "4. 原文中的所有占位符与富文本标签（如 `{0}`、`%var%`、`%s`、`<<Image:...>>`、`<color=...>`、`<i>`、`<br>`、`[tag]`、`\\n` 换行空行，以及成对 `/斜体/`、`*强调*` 格式）**必须原样保留且数量完全一致**。",
            "5. 数字（金额、次数、属性、天数等）必须忠于原文，不可增删。",
        ]
    else:
        header = f"## 翻译批次：`{pack_id}`（共 {len(items)} 条）"
        protocol = [
            "### 输出协议（硬规则，务必严格遵守）",
            "1. **仅输出一个合法的 JSON 对象**（用 ```json ... ``` 包裹），键为下方的 `uid` 字符串，值为对应的简体中文译文。",
            "2. 必须包含下方全部 `uid`，**不可遗漏、不可合并、不可改写 `uid`**，也不要在 JSON 之外写长篇解释。",
            "3. 结合 `key`（如有，可用于分辨标题/正文/选项/同事件上下文）与 `file` 把握文体和选项衔接。",
            "4. 原文中的所有占位符与富文本标签（如 `{0}`、`%var%`、`%s`、`<<Image:...>>`、`<color=...>`、`<i>`、`<br>`、`[tag]`、`\\n` 换行空行，以及成对 `/斜体/`、`*强调*` 格式）**必须原样保留且数量完全一致**。",
            "5. 数字（金额、次数、属性、天数等）必须忠于原文，不可增删；同一条中多次出现同一专名时必须前后统一。",
        ]

    body_lines: list[str] = [header, "", *protocol, ""]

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

    payload_items: list[dict[str, Any]] = []
    for it in items:
        entry: dict[str, Any] = {
            "uid": it["uid"],
            "file": it["file"],
        }
        if include_key and it.get("key") and it["key"] != it["uid"]:
            entry["key"] = it["key"]
        entry["original"] = it["original"]
        if it.get("context"):
            entry["context"] = it["context"]
        if it.get("marks"):
            entry["preserve_marks"] = it["marks"]
        if (mode == "review" or include_draft_hint) and it.get("existing_translation"):
            entry["existing_draft"] = it["existing_translation"]
        payload_items.append(entry)

    body_lines.append("### 待处理条目（JSON）")
    body_lines.append("```json")
    body_lines.append(json.dumps(payload_items, ensure_ascii=False, indent=2))
    body_lines.append("```")
    body_lines.append("")
    body_lines.append("请严格按 `{\"<uid>\": \"<简体中文译文>\"}` 输出结果 JSON：")

    gem_body = "\n".join(body_lines)
    role_desc = (
        "你是一名资深游戏本地化主校，请严格遵循以下《本地化风格指南》逐条审校本批英译简中稿。"
        if mode == "review"
        else "你是一名专业游戏本地化译者，请严格遵循以下《本地化风格指南》完成本批英译简中任务。"
    )

    if style_guide.strip():
        full_prompt = role_desc + "\n\n---\n\n" + style_guide.strip() + "\n\n---\n\n" + gem_body
    else:
        full_prompt = role_desc + "请确保语义准确、术语一致且保留全部格式标记。\n\n" + gem_body

    return full_prompt, gem_body


def extract_group_id(item: dict[str, Any], group_re: re.Pattern[str] | None) -> str | None:
    if group_re is None:
        return None
    key = str(item.get("key") or "")
    if not key:
        return None
    m = group_re.search(key)
    if not m:
        return None
    return m.group(1) if m.lastindex else m.group(0)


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
    parser.add_argument("--mode", choices=("translate", "review"), default="translate", help="工作模式：translate=全新翻译（默认），review=附带现译进行试校/纠错")
    parser.add_argument("--target-stages", default="0,1,2", help="纳入处理范围的 stage 列表，逗号分隔（默认 0,1,2，跳过已校对 stage>=5）")
    parser.add_argument("--file-filter", default="", help="可选：只处理文件名匹配此子串/正则的词条")
    parser.add_argument("--key-filter", default="", help="可选：只处理 key 匹配此子串/正则的词条（如按事件 ID 精准抽取整组事件）")
    parser.add_argument("--limit-items", type=int, default=0, help="可选：限制总条数（如设为 60 做小批量试点；0 表示全部）")
    parser.add_argument("--sample-mode", choices=("sequential", "stratified"), default="sequential", help="配合 --limit-items 的取样方式（默认 sequential，stratified 均匀抽样）")
    parser.add_argument("--max-items", type=int, default=25, help="每批最大条数（默认 25）")
    parser.add_argument("--max-words", type=int, default=2500, help="每批最大英文词数（默认 2500）")
    parser.add_argument("--group-key-regex", default="", help="可选：自定义逻辑分组正则（捕获第 1 组作为组 ID，默认自动识别 prefix_id_ 形式避免切碎事件；传 'none' 关闭）")
    parser.add_argument("--omit-key", action="store_true", help="不在发给 AI 的条目中附带 key 字段（默认保留，帮助模型识别标题/选项/事件归属）")
    parser.add_argument("--include-draft-hint", action="store_true", help="translate 模式下也附带现有未校对译文作参考（review 模式默认自动附带）")
    parser.add_argument("--include-ui-terms-in-narrative", action="store_true", help="即使在非 UI 叙事文件中也把 note 标为 UI 的术语放入 B 档参考（默认过滤防误伤）")
    parser.add_argument("--out-dir", required=True, type=Path, help="输出目录")
    args = parser.parse_args()

    target_stages = {int(x.strip()) for x in args.target_stages.split(",") if x.strip() != ""}
    string_paths = expand_input_paths(args.strings)
    raw_items = load_strings_multi(string_paths)
    file_map = build_file_map(args.files)
    compiled_terms = compile_terms(args.terms) if args.terms else []
    style_guide = ""
    guide_meta: dict[str, Any] = {}
    if args.style_guide:
        guide_bytes = args.style_guide.read_bytes()
        style_guide = guide_bytes.decode("utf-8-sig")
        guide_mtime = datetime.datetime.fromtimestamp(
            args.style_guide.stat().st_mtime, tz=datetime.timezone.utc
        ).strftime("%Y-%m-%dT%H:%M:%SZ")
        guide_meta = {
            "style_guide_file": args.style_guide.name,
            "style_guide_sha256": hashlib.sha256(guide_bytes).hexdigest(),
            "style_guide_mtime_utc": guide_mtime,
        }
    pack_created_at_utc = datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    file_re = re.compile(args.file_filter, re.IGNORECASE) if args.file_filter else None
    key_re = re.compile(args.key_filter, re.IGNORECASE) if args.key_filter else None

    if args.group_key_regex.lower() == "none":
        group_re: re.Pattern[str] | None = None
    elif args.group_key_regex:
        group_re = re.compile(args.group_key_regex)
    else:
        group_re = DEFAULT_GROUP_RE

    filtered: list[dict[str, Any]] = []
    for idx, row in enumerate(raw_items, 1):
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
        uid = str(row.get("id")) if row.get("id") is not None else f"row_{idx:05d}"
        key_str = str(row.get("key") or uid)
        if key_re and not key_re.search(key_str):
            continue
        existing_trans = str(row.get("translation") or "")
        if existing_trans.strip() == orig.strip():
            existing_trans = ""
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

    if not filtered:
        print(f"错误：未筛选出满足 target-stages={sorted(target_stages)} 的待处理条目。", file=sys.stderr)
        return 1

    total_eligible = len(filtered)
    total_eligible_words = sum(x["words"] for x in filtered)
    chosen = select_pilot_subset(filtered, args.limit_items, args.sample_mode)
    chunks = chunk_items(chosen, max_items=args.max_items, max_words=args.max_words, group_re=group_re)

    args.out_dir.mkdir(parents=True, exist_ok=True)
    index_entries: list[dict[str, Any]] = []
    total_in_full = 0
    total_in_gem = 0
    total_out_est = 0

    for i, chunk in enumerate(chunks, 1):
        pack_id = f"pack_{i:03d}"
        matched_terms = match_terms_for_chunk(
            chunk,
            compiled_terms,
            include_ui_in_narrative=args.include_ui_terms_in_narrative,
        )
        prompt_full, prompt_gem = build_prompt_texts(
            pack_id=pack_id,
            items=chunk,
            matched_terms=matched_terms,
            style_guide=style_guide,
            mode=args.mode,
            include_draft_hint=args.include_draft_hint,
            include_key=not args.omit_key,
        )
        words_sum = sum(x["words"] for x in chunk)
        est_in_full = estimate_tokens(prompt_full)
        est_in_gem = estimate_tokens(prompt_gem)
        est_out = int(round(words_sum * 1.7 + len(chunk) * 12))
        total_in_full += est_in_full
        total_in_gem += est_in_gem
        total_out_est += est_out

        strict_cnt = sum(1 for t in matched_terms if t["tier"] == "strict")
        context_cnt = len(matched_terms) - strict_cnt

        pack_obj = {
            "schema_version": 2,
            "mode": args.mode,
            "pack_id": pack_id,
            "meta": {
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
                **guide_meta,
            },
            "matched_terms": matched_terms,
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
    index_payload = {
        "schema_version": 2,
        "mode": args.mode,
        "pack_created_at_utc": pack_created_at_utc,
        **guide_meta,
        "summary": {
            "input_files": len(string_paths),
            "eligible_items": total_eligible,
            "eligible_words": total_eligible_words,
            "selected_items": len(chosen),
            "selected_words": chosen_words,
            "pack_count": len(chunks),
            "total_terms_loaded": len(compiled_terms),
            "est_input_tokens_full_total": total_in_full,
            "est_input_tokens_gem_total": total_in_gem,
            "est_output_tokens_total": total_out_est,
            "projected_full_scope_scale": round(scale_factor, 2),
            "projected_full_input_tokens_gem": int(round(total_in_gem * scale_factor)),
            "projected_full_output_tokens": int(round(total_out_est * scale_factor)),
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
        f"  本轮切包范围：{len(chosen)} 条 / {chosen_words:,} 英文词 → 共 {len(chunks)} 包\n"
        f"  本轮估算 Token：完整提示词输入 ~{total_in_full:,} | Gem 模式输入 ~{total_in_gem:,} | 预期输出 ~{total_out_est:,}\n"
        f"  按当前切包口径外推全量（×{scale_factor:.2f}）：输入 ~{int(round(total_in_gem * scale_factor)):,} / 输出 ~{int(round(total_out_est * scale_factor)):,}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
