#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""纯中文剧本导出（export）、补丁双语核真富化（enrich-patch）与幂等旧值断言回写（apply）工具（v2 / MT v1.8）。

纯 Python 3 标准库，零外部依赖。

适用场景：
  - 导出（export）：将已翻译的 pack_*_out.json 目录、ParaTranz/扁平 JSON 或叙事语料 JSON
    （支持 results/items/data/value/strings/units/entries/terms 容器键及 --json-key）
    导出为默认干净无噪音的纯中文剧本（clean v2，连续选项自动合并单菜单头）或兼容旧版格式（legacy v1），
    支持可选角色/情绪映射、锁定前缀剥离保护、Ink AST 分支与句中拼接标注、分章与双语对照；
  - 富化核真（enrich-patch）：将稀疏修订补丁 JSON 与 manifest/源语料、可选多语种原稿（--extra-lang）
    及同文件前后上下文（--context-window）合并为结构化核真 JSON，并可选渲染双语核真 Markdown；
  - 回写（apply）：支持人工编辑后的 `.md` 剧本（`--script`）或 AI 稀疏修订 JSON 补丁
    （`--patch`），通过 manifest 旧值断言、锁定前缀防篡改守卫与 `dup_of` 冲突防护
    （fail-closed）安全幂等回写，并可输出轻量双语复核卡（`--render-review`）与
    `revisions_applied.json` 审计日志。
"""

from __future__ import annotations

import argparse
import datetime
import hashlib
import json
import re
import shutil
import sys
from pathlib import Path
from typing import Any

if __package__:
    from . import build_web_packs as packs, qa_check
else:
    import build_web_packs as packs
    import qa_check


Row = dict[str, Any]


class ScriptGuardError(Exception):
    """fail-closed 安全守卫异常（对应 CLI 退出码 2）。"""


# v1 legacy 锚点与结构正则
UID_START_RE = re.compile(r"^<!--\s*uid:(.+?)\s*-->$")
UID_END_RE = re.compile(r"^<!--\s*end:(.+?)\s*-->$")
ENTRY_HEADER_RE = re.compile(r"^#{3,6}\s+\[")
SOURCE_LINE_RE = re.compile(r"^>\s*EN:(?: |$)")

# v2 clean 格式正则
RAW_START_RE = re.compile(r"^<!--\s*raw:(\d{3,6})\s*-->$")
RAW_END_RE = re.compile(r"^<!--\s*/raw:(\d{3,6})\s*-->$")
CLEAN_ENTRY_RE = re.compile(r"^\[(\d{3,6})\]((?:\[[^\]]+\])*)(?: (.*))?$")
CLEAN_ID_LEAD_RE = re.compile(r"^\[(\d{3,6})\]")
CLEAN_STRUCT_RE = re.compile(r"^(?:## |### |--- |=== )")
CLEAN_OUTSIDE_ALLOWED_RE = re.compile(r"^(?:#{1,3} |>|--- |=== )")
CLEAN_COLLISION_RE = re.compile(
    r"^(?:\[\d{3,6}\]|#{1,3} |--- |=== |>\s*EN:(?: |$)|<!--)"
)

# 默认省略的通用中性情绪值（忽略大小写）
DEFAULT_NEUTRAL_TONES = frozenset({"", "neutral", "neutre", "none", "default"})

# Ink AST 通用路径模式（不含任何具体游戏/剧情硬编码名称）
INK_INLINE_B0_RE = re.compile(r"^(?P<parent>.+?)\[\d+\]\[\d+\]\.b\[0\]$")
INK_PARENT_LEAF_RE = re.compile(r"^(?P<parent>.+?)\[\d+\]$")
INK_CHOICE_BRANCH_RE = re.compile(r"^(?P<choice_scope>.*\.c-(?P<cid>\d+))(?P<rest>.*)$")
INK_COND_BRANCH_RE = re.compile(r"\[(\d+)\]\[\d+\]\.b\b")
INK_TRAILING_INLINE_TAG_RE = re.compile(
    r"(?:\s*(?:\([A-Z0-9_]+\)|\[/?[a-zA-Z0-9_=-]+\]|</?[a-zA-Z0-9_=\"' -]+>))+\s*$"
)
INK_SENTENCE_END_PUNCT = frozenset("。！？!?.…\"”’》）」』")
INK_CONTINUATION_START_PUNCT = frozenset("，、；：,;:—–-）》」』”’。！？!?")

CODE_FENCE_RE = re.compile(r"^```(?:[a-zA-Z0-9_-]+)?\s*\n(.*?)\n```\s*$", re.DOTALL)
DEFAULT_CONTAINER_KEYS = ("results", "items", "data", "value", "strings", "units", "entries", "terms")
TSV_HEADER_FIRST_COLS = frozenset({"uid", "id", "key"})
TSV_HEADER_SECOND_COLS = frozenset({"text", "orig", "original", "source", "translation", "target", "value"})


def _sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _normalize_newlines(text: str) -> str:
    return text.replace("\r\n", "\n").replace("\r", "\n")


def _write_text_lf(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="\n") as fh:
        fh.write(text)


def _write_json_atomic(path: Path, payload: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    with tmp.open("w", encoding="utf-8", newline="\n") as fh:
        fh.write(json.dumps(payload, ensure_ascii=False, indent=2) + "\n")
    tmp.replace(path)


def _first_present(row: Row, keys: tuple[str, ...], default: str = "") -> str:
    for key in keys:
        val = row.get(key)
        if val is not None and str(val) != "":
            return str(val)
    for key in keys:
        val = row.get(key)
        if val is not None:
            return str(val)
    return default


PARATRANZ_ROW_HINT_KEYS = ("fileId", "project", "stage", "createdAt", "updatedAt", "version", "file")


def _row_uid(row: Row, fallback_index: int) -> str:
    # ParaTranz 原生导出的 `uid` 是译员用户 ID，`id` 才是词条主键；
    # 若直接优先取 `uid`，会把同一译员的多条词条静默塌缩为 1 条。
    if row.get("id") is not None:
        raw_uid = row.get("uid")
        if (
            raw_uid is None
            or any(k in row for k in PARATRANZ_ROW_HINT_KEYS)
            or (isinstance(raw_uid, int) and not isinstance(raw_uid, bool))
        ):
            return str(row["id"])
    if row.get("uid") is not None:
        return str(row["uid"])
    if row.get("id") is not None:
        return str(row["id"])
    return f"row_{fallback_index:05d}"


def _resolve_entry_file(row: Row, file_map: dict[int, str], fallback: str) -> str:
    resolved = packs.resolve_file_name(row, file_map)
    if resolved != "unknown_file":
        return resolved
    chapter_group = str(row.get("chapter_group") or "").strip()
    knot = str(row.get("knot") or "").strip()
    if chapter_group and knot:
        return f"{chapter_group}/{knot}"
    if knot:
        return knot
    if chapter_group:
        return chapter_group
    return fallback


def _extract_common_metadata(row: Row, uid: str, file_map: dict[int, str], fallback_file: str) -> Row:
    raw_dup = row.get("dup_of")
    dup_of = str(raw_dup).strip() if raw_dup not in (None, "") else None
    raw_path = str(row.get("path") or "").strip()
    key = _first_present(row, ("key", "path"), uid) or uid
    return {
        "uid": uid,
        "key": key,
        "path": raw_path,
        "file": _resolve_entry_file(row, file_map, fallback_file),
        "original": _normalize_newlines(_first_present(row, ("original", "source", "en", "term"), "")),
        "speaker": _first_present(row, ("speaker", "locutor"), "").strip(),
        "tone": str(row.get("tone") or "").strip(),
        "is_choice": bool(row.get("is_choice")),
        "locked_prefix": _first_present(row, ("locked_prefix", "choice_prefix"), ""),
        "dup_of": dup_of,
        "is_splice": bool(row.get("is_splice")),
    }


def _extract_json_container(
    data: Any,
    *,
    json_key: str | None = None,
    path: Path | None = None,
    allow_fallback_if_missing: bool = False,
) -> tuple[str, Any]:
    """解析 JSON 顶层结构，返回 ('rows', list[Row]) 或 ('trans_map', dict[str, str|None])。"""
    label = str(path) if path is not None else "<json>"
    if json_key:
        if not isinstance(data, dict):
            if allow_fallback_if_missing and isinstance(data, list):
                return "rows", [x for x in data if isinstance(x, dict)]
            raise ValueError(f"指定了 --json-key {json_key!r}，但顶层不是 JSON 对象：{label}")
        if json_key in data:
            container = data[json_key]
            if isinstance(container, list):
                return "rows", [x for x in container if isinstance(x, dict)]
            if isinstance(container, dict):
                if all(isinstance(v, dict) for v in container.values()):
                    rows: list[Row] = []
                    for k, v in container.items():
                        row_copy = dict(v)
                        if row_copy.get("uid") is None and row_copy.get("id") is None:
                            row_copy["uid"] = str(k)
                        rows.append(row_copy)
                    return "rows", rows
                if all(isinstance(v, (str, type(None))) for v in container.values()):
                    return "trans_map", container
            raise ValueError(f"文件 {label} 中 --json-key {json_key!r} 对应的值不是对象数组或映射")
        if not allow_fallback_if_missing:
            raise ValueError(f"文件 {label} 中不存在指定的 --json-key {json_key!r}")

    if isinstance(data, list):
        return "rows", [x for x in data if isinstance(x, dict)]

    if isinstance(data, dict):
        for k in DEFAULT_CONTAINER_KEYS:
            if isinstance(data.get(k), list):
                return "rows", [x for x in data[k] if isinstance(x, dict)]
        if isinstance(data.get("translations"), dict):
            return "trans_map", data["translations"]
        for k in ("entries", "units", "strings", "terms"):
            v = data.get(k)
            if isinstance(v, dict) and v and all(isinstance(item, dict) for item in v.values()):
                rows = []
                for item_k, item_v in v.items():
                    row_copy = dict(item_v)
                    if row_copy.get("uid") is None and row_copy.get("id") is None:
                        row_copy["uid"] = str(item_k)
                    rows.append(row_copy)
                return "rows", rows
        if all(isinstance(v, (str, type(None))) for v in data.values()):
            return "trans_map", data

    raise ValueError(f"无法识别的 JSON 结构：{label}")


def _load_entries_from_packs(packs_dir: Path, trans_dir: Path, allow_partial: bool = False) -> list[Row]:
    index_path = packs_dir / "index.json"
    index = packs.load_json(index_path) if index_path.exists() else {}
    pack_files = qa_check.pack_paths(packs_dir, index)
    if not pack_files:
        raise FileNotFoundError(f"目录中未找到 pack_*.json：{packs_dir}")

    entries: list[Row] = []
    missing_packs: list[str] = []
    for pf in pack_files:
        pack = packs.load_json(pf)
        pack_id = str(pack.get("pack_id") or pf.stem)
        tf = qa_check.find_trans_file(trans_dir, pack_id)
        if tf is None:
            missing_packs.append(pack_id)
            continue
        trans_map = qa_check.parse_translation_payload(tf)
        for item in pack.get("items") or []:
            uid = str(item["uid"])
            if uid not in trans_map:
                continue
            entry = _extract_common_metadata(item, uid, {}, "unknown_file")
            entry["translation"] = _normalize_newlines(str(trans_map[uid] or ""))
            entries.append(entry)
    if missing_packs and not allow_partial:
        raise FileNotFoundError(f"缺少译文包：{', '.join(missing_packs)}（如只导出已完成包请加 --allow-partial）")
    return entries


def _load_entries_from_strings(
    raw_paths: list[str],
    source_paths: list[str] | None = None,
    files_path: Path | None = None,
    json_key: str | None = None,
) -> list[Row]:
    file_map = packs.build_file_map(files_path)
    source_by_uid: dict[str, tuple[Row, str]] = {}
    if source_paths:
        idx = 0
        for sf in packs.expand_input_paths(source_paths):
            kind, payload = _extract_json_container(
                packs.load_json(sf),
                json_key=json_key,
                path=sf,
                allow_fallback_if_missing=True,
            )
            if kind != "rows":
                raise ValueError(f"--source-strings 需要对象数组结构：{sf}")
            for row in payload:
                idx += 1
                source_by_uid.setdefault(_row_uid(row, idx), (row, sf.name))

    entries: list[Row] = []
    seen_uids: set[str] = set()
    seen_fallback: set[tuple[str, str]] = set()
    seq = 0
    for path in packs.expand_input_paths(raw_paths):
        data = packs.load_json(path)
        kind, payload = _extract_json_container(data, json_key=json_key, path=path)
        if kind == "trans_map":
            for raw_uid, raw_zh in payload.items():
                uid = str(raw_uid)
                if uid in seen_uids:
                    continue
                seen_uids.add(uid)
                src_row, src_fname = source_by_uid.get(uid, ({}, path.name))
                entry = _extract_common_metadata(src_row, uid, file_map, src_fname)
                entry["translation"] = _normalize_newlines("" if raw_zh is None else str(raw_zh))
                entries.append(entry)
            continue

        for row in payload:
            seq += 1
            has_id = row.get("uid") is not None or row.get("id") is not None
            uid = _row_uid(row, seq)
            if has_id:
                if uid in seen_uids:
                    continue
                seen_uids.add(uid)
            else:
                fb = (
                    _first_present(row, ("key", "path"), ""),
                    _first_present(row, ("original", "source", "en", "term"), ""),
                )
                if fb in seen_fallback:
                    continue
                seen_fallback.add(fb)
            entry = _extract_common_metadata(row, uid, file_map, path.name)
            entry["translation"] = _normalize_newlines(_first_present(row, ("translation", "target", "zh"), ""))
            entries.append(entry)
    return entries


# ---------------------------------------------------------------------------
# 角色/情绪映射与锁定前缀护栏
# ---------------------------------------------------------------------------

def load_speaker_maps(paths: list[Path] | None) -> tuple[dict[str, str], dict[str, str]]:
    """加载一个或多个通用角色映射 JSON，返回 (speakers, choice_speakers)。

    支持三类结构：
      1. 简单字典 `{"NPC.Captain": "队长"}`（可含可选嵌套 `"choice_speakers": {...}`）；
      2. `character_voices.json` 风格列表 `[{"name": ..., "zh": ..., "aliases": [...]}]`；
      3. `{"speakers": {...}, "choice_speakers": {...}}`。
    """
    speakers: dict[str, str] = {}
    choice_speakers: dict[str, str] = {}
    if not paths:
        return speakers, choice_speakers

    for path in paths:
        data = packs.load_json(path)
        if isinstance(data, list):
            for item in data:
                if not isinstance(item, dict):
                    continue
                zh = str(item.get("zh") or "").strip()
                if not zh:
                    continue
                keys_to_add: list[str] = []
                name = str(item.get("name") or "").strip()
                if name:
                    keys_to_add.append(name)
                aliases = item.get("aliases")
                if isinstance(aliases, list):
                    for alias in aliases:
                        alias_s = str(alias or "").strip()
                        if alias_s:
                            keys_to_add.append(alias_s)
                for k in keys_to_add:
                    speakers[k] = zh
        elif isinstance(data, dict):
            has_structured = isinstance(data.get("speakers"), dict) or isinstance(data.get("choice_speakers"), dict)
            if isinstance(data.get("speakers"), dict):
                for k, v in data["speakers"].items():
                    if not isinstance(v, str):
                        raise ValueError(f"无效的 speaker-map 条目（期望字符串）：{path} -> speakers.{k}")
                    speakers[str(k)] = v
            if isinstance(data.get("choice_speakers"), dict):
                for k, v in data["choice_speakers"].items():
                    if not isinstance(v, str):
                        raise ValueError(f"无效的 speaker-map 条目（期望字符串）：{path} -> choice_speakers.{k}")
                    choice_speakers[str(k)] = v
            if not isinstance(data.get("speakers"), dict):
                for k, v in data.items():
                    if k == "choice_speakers" and isinstance(v, dict):
                        continue
                    if not isinstance(v, str):
                        raise ValueError(f"无效的 speaker-map 条目（期望字符串）：{path} -> {k}")
                    speakers[str(k)] = v
            elif not has_structured:
                raise ValueError(f"无法识别的 speaker-map JSON 结构：{path}")
        else:
            raise ValueError(f"无法识别的 speaker-map JSON 结构（期望 dict 或 list）：{path}")
    return speakers, choice_speakers


def load_tone_map(path: Path | None) -> dict[str, str]:
    if path is None:
        return {}
    data = packs.load_json(path)
    if not isinstance(data, dict):
        raise ValueError(f"无效的 tone-map JSON（期望字典）：{path}")
    result: dict[str, str] = {}
    for k, v in data.items():
        if not isinstance(v, str):
            raise ValueError(f"无效的 tone-map 条目（期望字符串）：{path} -> {k}")
        result[str(k)] = v
    return result


def _lookup_ci(mapping: dict[str, str], key: str) -> str | None:
    if key in mapping:
        return mapping[key]
    lowered = key.casefold()
    for mk, mv in mapping.items():
        if mk.casefold() == lowered:
            return mv
    return None


def resolve_speaker_display(
    raw_speaker: str,
    *,
    is_choice: bool,
    speakers: dict[str, str],
    choice_speakers: dict[str, str],
) -> str:
    if not raw_speaker:
        return ""
    if is_choice:
        hit = _lookup_ci(choice_speakers, raw_speaker)
        if hit is not None:
            return hit.strip()
    hit = _lookup_ci(speakers, raw_speaker)
    if hit is not None:
        return hit.strip()
    return raw_speaker


def resolve_tone_display(raw_tone: str, *, tone_map: dict[str, str], no_tone: bool) -> str:
    if no_tone or not raw_tone:
        return ""
    hit = _lookup_ci(tone_map, raw_tone)
    if hit is not None:
        return hit.strip()
    if raw_tone.casefold() in DEFAULT_NEUTRAL_TONES:
        return ""
    return raw_tone


def extract_locked_prefix(
    zh: str,
    row_locked_prefix: str,
    lock_prefix_re: re.Pattern[str] | None,
) -> tuple[str, str]:
    """返回 (effective_locked_prefix, visible_zh)。"""
    if row_locked_prefix and zh.startswith(row_locked_prefix):
        return row_locked_prefix, zh[len(row_locked_prefix):]
    if lock_prefix_re is not None:
        m = lock_prefix_re.match(zh)
        if m and m.group(0):
            pref = m.group(0)
            return pref, zh[len(pref):]
    return "", zh


def is_tampered_locked_prefix(raw_new: str, locked_prefix: str) -> bool:
    """检测 raw_new 开头是否包含疑似被篡改的锁定前缀变体（如空格/冒号/大小写漂移）。"""
    if not locked_prefix or raw_new.startswith(locked_prefix):
        return False
    core = locked_prefix.strip()
    if not core:
        return False
    tokens = re.findall(r"[:：]|[^\s:：]+", core)
    if not tokens:
        return False
    parts = [r"[:：]" if tok in (":", "：") else re.escape(tok) for tok in tokens]
    pattern = r"^\s*" + r"\s*".join(parts) + r"\s*"
    return re.match(pattern, raw_new, flags=re.IGNORECASE) is not None


def resolve_patch_new_text(raw_new: str, locked_prefix: str, label: str) -> str:
    """在 --patch 模式下安全拼回 locked_prefix，若检测到变体篡改则 fail-closed。"""
    if not locked_prefix:
        return raw_new
    if raw_new.startswith(locked_prefix):
        return raw_new
    if is_tampered_locked_prefix(raw_new, locked_prefix):
        raise ScriptGuardError(
            f"{label}：检测到疑似篡改的锁定前缀（期望精确前缀 {locked_prefix!r}，实际新值开头为 {raw_new[:len(locked_prefix) + 8]!r}），"
            f"已拒绝回写（请去掉前缀仅提供正文，或严格保留精确前缀）。"
        )
    return locked_prefix + raw_new


# ---------------------------------------------------------------------------
# Ink AST 通用分支结构与句中拼接检测（--profile ink）
# ---------------------------------------------------------------------------

def _ends_with_sentence_punct(text: str) -> bool:
    cleaned = INK_TRAILING_INLINE_TAG_RE.sub("", text).rstrip()
    if not cleaned:
        return False
    return cleaned[-1] in INK_SENTENCE_END_PUNCT


def _starts_with_continuation_punct(text: str) -> bool:
    stripped = text.lstrip()
    if not stripped:
        return False
    return stripped[0] in INK_CONTINUATION_START_PUNCT


def detect_ink_splices(entries: list[Row], visible_texts: list[str]) -> list[bool]:
    """通用的 Ink 句中条件拼接检测（同发言人同父容器下的 `.b[0]` 条件残句与续接标点残句）。"""
    n = len(entries)
    flags = [bool(e.get("is_splice")) for e in entries]
    paths = [e.get("path") or e.get("key") or "" for e in entries]

    i = 0
    while i < n:
        e_i = entries[i]
        if e_i.get("is_choice"):
            i += 1
            continue
        p_i = paths[i]
        m_leaf = INK_PARENT_LEAF_RE.match(p_i)
        if m_leaf and not _ends_with_sentence_punct(visible_texts[i]):
            parent_i = m_leaf.group("parent")
            j = i + 1
            while j < n:
                e_j = entries[j]
                if (
                    e_j["file"] != e_i["file"]
                    or e_j.get("is_choice")
                    or e_j.get("speaker") != e_i.get("speaker")
                ):
                    break
                m_b0 = INK_INLINE_B0_RE.match(paths[j])
                if not m_b0 or m_b0.group("parent") != parent_i:
                    break
                j += 1
            if j > i + 1:
                for k in range(i, j):
                    flags[k] = True
                if j < n:
                    e_tail = entries[j]
                    m_tail = INK_PARENT_LEAF_RE.match(paths[j])
                    if (
                        e_tail["file"] == e_i["file"]
                        and not e_tail.get("is_choice")
                        and e_tail.get("speaker") == e_i.get("speaker")
                        and m_tail
                        and m_tail.group("parent") == parent_i
                        and _starts_with_continuation_punct(visible_texts[j])
                    ):
                        flags[j] = True
                i = j
                continue

        # 句首条件拼接场景（`.b[0]` 开头，紧随同发言人同父容器的续接标点尾句）
        m_b0_i = INK_INLINE_B0_RE.match(p_i)
        if m_b0_i and not flags[i]:
            parent_b0 = m_b0_i.group("parent")
            j = i + 1
            while j < n:
                e_j = entries[j]
                if (
                    e_j["file"] != e_i["file"]
                    or e_j.get("is_choice")
                    or e_j.get("speaker") != e_i.get("speaker")
                ):
                    break
                m_b0_j = INK_INLINE_B0_RE.match(paths[j])
                if not m_b0_j or m_b0_j.group("parent") != parent_b0:
                    break
                j += 1
            if j < n:
                e_tail = entries[j]
                m_tail = INK_PARENT_LEAF_RE.match(paths[j])
                if (
                    e_tail["file"] == e_i["file"]
                    and not e_tail.get("is_choice")
                    and e_tail.get("speaker") == e_i.get("speaker")
                    and m_tail
                    and m_tail.group("parent") == parent_b0
                    and _starts_with_continuation_punct(visible_texts[j])
                ):
                    for k in range(i, j + 1):
                        flags[k] = True
                    i = j + 1
                    continue
        i += 1
    return flags


def _ink_scope(path: str, is_choice: bool, is_splice: bool) -> tuple[Any, ...]:
    """提取通用 Ink AST 结构作用域元组，用于判断分支切换与汇合。"""
    effective_path = path
    if is_splice:
        m_b0 = INK_INLINE_B0_RE.match(path)
        if m_b0:
            effective_path = m_b0.group("parent") + "[0]"

    if is_choice:
        m_leaf = INK_PARENT_LEAF_RE.match(effective_path)
        menu_container = m_leaf.group("parent") if m_leaf else effective_path
        return ("choice_menu", menu_container)

    m_choice = INK_CHOICE_BRANCH_RE.match(effective_path)
    if m_choice:
        choice_scope = m_choice.group("choice_scope")
        choice_label = f"c-{m_choice.group('cid')}"
        cond_ids = tuple(INK_COND_BRANCH_RE.findall(m_choice.group("rest")))
        return ("choice_branch", choice_scope, choice_label, cond_ids)

    cond_matches = list(INK_COND_BRANCH_RE.finditer(effective_path))
    if cond_matches:
        top_prefix = effective_path[: cond_matches[0].end()]
        top_id = cond_matches[0].group(1)
        sub_conds = tuple(m.group(1) for m in cond_matches[1:])
        return ("top_branch", top_prefix, top_id, sub_conds)

    return ("linear", "")


def _ink_transition_divider(
    prev_scope: tuple[Any, ...] | None,
    curr_scope: tuple[Any, ...],
) -> str | None:
    if prev_scope == curr_scope:
        return None
    kind = curr_scope[0]
    if kind == "choice_menu":
        if prev_scope is not None and prev_scope[0] == "choice_menu":
            return None
        return "=== 选项菜单 ==="
    if kind == "choice_branch":
        _, choice_scope, choice_label, cond_ids = curr_scope
        if prev_scope is None or prev_scope[0] != "choice_branch" or prev_scope[1] != choice_scope:
            return f"--- 选项分支 {choice_label} ---"
        if cond_ids:
            return f"--- 条件分支 [{cond_ids[-1]}] ---"
        return "--- 汇合 ---"
    if kind == "top_branch":
        _, top_prefix, top_id, sub_conds = curr_scope
        if prev_scope is None or prev_scope[0] != "top_branch" or prev_scope[1] != top_prefix:
            return f"--- 分支 [{top_id}] ---"
        if sub_conds:
            return f"--- 条件分支 [{sub_conds[-1]}] ---"
        return "--- 汇合 ---"
    if kind == "linear":
        if prev_scope is not None and prev_scope[0] in ("top_branch", "choice_branch", "choice_menu"):
            return "--- 汇合 ---"
        return None
    return None


# ---------------------------------------------------------------------------
# v1 legacy 导出与解析（100% 向下兼容）
# ---------------------------------------------------------------------------

def format_chapter_markdown(
    entries: list[Row],
    *,
    include_source: bool,
    group_re: re.Pattern[str] | None,
    chapter_title: str = "中文剧本审读稿",
) -> str:
    lines: list[str] = [
        f"# {chapter_title}",
        "",
        "> 审读说明：请仅修改每条标题下方的中文正文；不要改动或删除 `<!-- uid:... -->` 与 `<!-- end:... -->` 锚点。",
        "",
    ]
    cur_file: str | None = None
    cur_group: str | None = None

    for entry in entries:
        fname = entry["file"]
        if fname != cur_file:
            lines.append(f"## 文件：`{fname}`")
            lines.append("")
            cur_file = fname
            cur_group = None

        gid = packs.extract_group_id(entry, group_re)
        if gid != cur_group:
            if gid:
                lines.append(f"### 分组：`{gid}`")
                lines.append("")
            cur_group = gid

        uid = entry["uid"]
        if "\n" in uid or "-->" in uid:
            raise ValueError(f"不合法的 uid（不可含换行或 HTML 注释结束符）：{uid!r}")
        zh = _normalize_newlines(entry["translation"])
        if any(UID_START_RE.match(ln) or UID_END_RE.match(ln) for ln in zh.split("\n")):
            raise ValueError(f"条目 {uid} 译文包含与脚本锚点冲突的 HTML 注释行。")

        speaker_hint = f" ({entry['speaker']})" if entry.get("speaker") else ""
        key_hint = f" `{entry['key']}`" if entry.get("key") and entry["key"] != uid else ""
        lines.append(f"<!-- uid:{uid} -->")
        lines.append(f"#### [{uid}]{speaker_hint}{key_hint}")
        if include_source:
            orig_norm = _normalize_newlines(entry.get("original") or "")
            for src_line in orig_norm.split("\n"):
                lines.append(f"> EN: {src_line}" if src_line else "> EN:")
        # 严格单空行分隔正文与标题/参考块；空字符串仍保留该单空行以保证全字符集双射无损
        lines.append("")
        if zh != "":
            lines.extend(zh.split("\n"))
        lines.append(f"<!-- end:{uid} -->")
        lines.append("")

    return "\n".join(lines)


def parse_script_markdown(text: str, source_label: str = "<script>") -> dict[str, str]:
    """无损解析 legacy v1 导出的中文剧本 Markdown，遇到截断/未闭合/重复 uid 时直接失败。"""
    norm = _normalize_newlines(text.lstrip("\ufeff"))
    raw_lines = norm.split("\n")

    parsed: dict[str, str] = {}
    duplicates: list[str] = []
    open_uid: str | None = None
    open_line_no = 0
    buf: list[str] = []

    for line_no, line in enumerate(raw_lines, 1):
        m_start = UID_START_RE.match(line)
        if m_start:
            if open_uid is not None:
                raise ValueError(
                    f"{source_label}:{line_no}：条目 `{open_uid}`（始于第 {open_line_no} 行）未闭合即遇到新条目 `{m_start.group(1).strip()}`。"
                )
            open_uid = m_start.group(1).strip()
            open_line_no = line_no
            buf = []
            continue

        m_end = UID_END_RE.match(line)
        if m_end:
            end_uid = m_end.group(1).strip()
            if open_uid is None:
                raise ValueError(f"{source_label}:{line_no}：孤立的结束锚点 `<!-- end:{end_uid} -->`。")
            if end_uid != open_uid:
                raise ValueError(
                    f"{source_label}:{line_no}：结束锚点 `{end_uid}` 与当前打开条目 `{open_uid}` 不匹配。"
                )
            body_lines = _decode_block_lines(buf)
            if open_uid in parsed:
                duplicates.append(open_uid)
            else:
                parsed[open_uid] = "\n".join(body_lines)
            open_uid = None
            buf = []
            continue

        if open_uid is not None:
            buf.append(line)

    if open_uid is not None:
        raise ValueError(f"{source_label}:{open_line_no}：条目 `{open_uid}` 缺少闭合锚点 `<!-- end:{open_uid} -->`。")
    if duplicates:
        raise ValueError(f"{source_label}：检测到重复 uid：{sorted(set(duplicates))}")
    return parsed


def _decode_block_lines(block_lines: list[str]) -> list[str]:
    idx = 0
    n = len(block_lines)
    if idx < n and ENTRY_HEADER_RE.match(block_lines[idx]):
        idx += 1
    saw_source = False
    while idx < n:
        if SOURCE_LINE_RE.match(block_lines[idx]):
            saw_source = True
            idx += 1
            continue
        if not saw_source and block_lines[idx] == "" and idx + 1 < n and SOURCE_LINE_RE.match(block_lines[idx + 1]):
            idx += 1
            continue
        break
    if idx < n and block_lines[idx] == "":
        idx += 1
    return block_lines[idx:]


def parse_script_path(script_path: Path) -> dict[str, str]:
    md_files = _collect_script_md_files(script_path)
    merged: dict[str, str] = {}
    cross_dups: list[str] = []
    for path in md_files:
        part = parse_script_markdown(path.read_text(encoding="utf-8-sig"), source_label=path.name)
        for uid, zh in part.items():
            if uid in merged:
                cross_dups.append(uid)
            else:
                merged[uid] = zh
    if cross_dups:
        raise ValueError(f"跨章节剧本存在重复 uid：{sorted(set(cross_dups))}")
    return merged


def _collect_script_md_files(script_path: Path) -> list[Path]:
    if script_path.is_dir():
        md_files = sorted((p for p in script_path.glob("*.md") if p.is_file()), key=packs.natural_sort_key)
        if not md_files:
            raise FileNotFoundError(f"目录中未找到 .md 剧本文件：{script_path}")
        return md_files
    if script_path.is_file():
        return [script_path]
    raise FileNotFoundError(f"未找到剧本文件或目录：{script_path}")


# ---------------------------------------------------------------------------
# v2 clean 干净剧本导出与无损解析
# ---------------------------------------------------------------------------

def _build_display_prefix(is_choice: bool, speaker_display: str, tone_display: str) -> str:
    if is_choice:
        if speaker_display:
            return f"▸ [选项·{speaker_display}] "
        return "▸ [选项] "
    if speaker_display:
        if tone_display:
            return f"{speaker_display}（{tone_display}）："
        return f"{speaker_display}："
    return ""


def _build_clean_badges(entry: Row, uid_to_script_id: dict[str, str]) -> str:
    parts: list[str] = []
    dup_of = entry.get("dup_of")
    if dup_of:
        master_sid = uid_to_script_id.get(dup_of)
        if master_sid:
            parts.append(f"[复用←{master_sid}]")
        else:
            parts.append("[跨章复用]")
    if entry.get("is_splice"):
        parts.append("[拼接]")
    return "".join(parts)


def _needs_raw_block(visible_zh: str) -> bool:
    """判断单条可见正文是否需要启用受保护 `<!-- raw:NNN -->` 块兜底。"""
    if visible_zh == "" or visible_zh.strip() == "":
        return True
    if visible_zh.startswith("\n") or visible_zh.endswith("\n"):
        return True
    split_lines = visible_zh.split("\n")
    if split_lines[-1].strip() == "":
        return True
    for ln in split_lines:
        if CLEAN_COLLISION_RE.match(ln):
            return True
    return False


def _append_structural_line(lines: list[str], heading: str) -> None:
    if lines and lines[-1] != "":
        lines.append("")
    lines.append(heading)
    lines.append("")


def format_clean_chapter_markdown(
    prepared_items: list[Row],
    *,
    uid_to_script_id: dict[str, str],
    include_source: bool,
    group_re: re.Pattern[str] | None,
    profile: str,
    chapter_title: str = "中文剧本审读稿",
) -> str:
    """导出 v2 干净剧本 Markdown，并在返回前内置自检，确保 100% 字节级无损可解析。"""
    lines: list[str] = [
        f"# {chapter_title}",
        "",
        "> 1. 仅修改 `[NNN]` 编号及角色/选项前缀后的中文正文；请保留编号、角色前缀与 `<!-- raw:... -->` 受保护块。",
        "> 2. 严禁删改游戏内联标签、占位符与演出标记（如 `{0}`、`%var%`、`[code]...[/code]`、`(BREAK_3)` 等）。",
        "> 3. `=== 选项菜单 ===` / `--- 分支 ... ---` / `--- 汇合 ---` 为路线或分支分隔；`[拼接]` 为句中条件片段（勿补句号），`[复用←NNN]`/`[跨章复用]` 为共享译文。",
        "",
    ]

    cur_file: str | None = None
    cur_group: str | None = None
    cur_ink_scope: tuple[Any, ...] | None = None
    in_choice_group = False

    id_to_meta: dict[str, Row] = {}
    expected_by_uid: dict[str, str] = {}

    for item in prepared_items:
        sid = item["script_id"]
        uid = item["uid"]
        visible_zh = item["expected_visible_zh"]
        display_prefix = item["display_prefix"]
        badges = _build_clean_badges(item, uid_to_script_id)

        id_to_meta[sid] = item
        expected_by_uid[uid] = visible_zh

        fname = item["file"]
        if fname != cur_file:
            _append_structural_line(lines, f"## 文件：`{fname}`")
            cur_file = fname
            cur_group = None
            cur_ink_scope = None
            in_choice_group = False

        if group_re is not None:
            gid = packs.extract_group_id(item, group_re)
            if gid != cur_group:
                if gid:
                    _append_structural_line(lines, f"### 分组：`{gid}`")
                cur_group = gid
                cur_ink_scope = None
                in_choice_group = False

        if profile == "ink":
            scope = _ink_scope(
                item.get("path") or item.get("key") or "",
                bool(item.get("is_choice")),
                bool(item.get("is_splice")),
            )
            divider = _ink_transition_divider(cur_ink_scope, scope)
            if divider:
                _append_structural_line(lines, divider)
            cur_ink_scope = scope
        else:
            if item.get("is_choice"):
                if not in_choice_group:
                    _append_structural_line(lines, "=== 选项菜单 ===")
                    in_choice_group = True
            else:
                in_choice_group = False

        if _needs_raw_block(visible_zh):
            if any(RAW_START_RE.match(ln) or RAW_END_RE.match(ln) for ln in visible_zh.split("\n")):
                raise ValueError(f"条目 [{sid}]（uid={uid}）译文包含与受保护块冲突的 raw 注释行。")
            lines.append(f"<!-- raw:{sid} -->")
            header_tail = display_prefix.rstrip()
            if header_tail:
                lines.append(f"[{sid}]{badges} {header_tail}")
            else:
                lines.append(f"[{sid}]{badges}")
            if include_source:
                orig_norm = _normalize_newlines(item.get("original") or "")
                for src_line in orig_norm.split("\n"):
                    lines.append(f"> EN: {src_line}" if src_line else "> EN:")
            lines.append("")
            if visible_zh != "":
                lines.extend(visible_zh.split("\n"))
            lines.append(f"<!-- /raw:{sid} -->")
        else:
            body_lines = visible_zh.split("\n")
            if include_source:
                header_tail = display_prefix.rstrip()
                if header_tail:
                    lines.append(f"[{sid}]{badges} {header_tail}")
                else:
                    lines.append(f"[{sid}]{badges}")
                orig_norm = _normalize_newlines(item.get("original") or "")
                for src_line in orig_norm.split("\n"):
                    lines.append(f"> EN: {src_line}" if src_line else "> EN:")
                lines.extend(body_lines)
            else:
                lines.append(f"[{sid}]{badges} {display_prefix}{body_lines[0]}")
                if len(body_lines) > 1:
                    lines.extend(body_lines[1:])

    md_text = "\n".join(lines).rstrip("\n") + "\n"

    # 导出前内置无损往返自检
    parsed_back = parse_clean_script_markdown(
        md_text,
        id_to_meta,
        include_source=include_source,
        source_label="<export-self-check>",
    )
    if parsed_back != expected_by_uid:
        diffs = [
            uid
            for uid in expected_by_uid
            if parsed_back.get(uid) != expected_by_uid[uid]
        ]
        raise RuntimeError(f"导出自检失败：以下 uid 未能无损往返：{diffs[:5]}")

    return md_text


def _decode_raw_block_lines(block_lines: list[str], script_id: str, source_label: str, line_no: int) -> str:
    idx = 0
    n = len(block_lines)
    if idx < n and CLEAN_ID_LEAD_RE.match(block_lines[idx]):
        m_id = CLEAN_ID_LEAD_RE.match(block_lines[idx])
        assert m_id is not None
        if m_id.group(1) != script_id:
            raise ValueError(
                f"{source_label}:{line_no}：受保护块 `<!-- raw:{script_id} -->` 内首行编号为 [{m_id.group(1)}]，与块标识不匹配。"
            )
        idx += 1
    while idx < n and SOURCE_LINE_RE.match(block_lines[idx]):
        idx += 1
    if idx < n and block_lines[idx] == "":
        idx += 1
    return "\n".join(block_lines[idx:])


def parse_clean_script_markdown(
    text: str,
    id_to_meta: dict[str, Row],
    *,
    include_source: bool,
    source_label: str = "<script>",
) -> dict[str, str]:
    """解析 v2 clean 剧本 Markdown，返回 {uid: visible_zh}。"""
    norm = _normalize_newlines(text.lstrip("\ufeff"))
    raw_lines = norm.split("\n")

    parsed_by_uid: dict[str, str] = {}
    seen_sids: set[str] = set()
    duplicates: list[str] = []
    unknown_sids: list[str] = []

    open_raw_id: str | None = None
    open_raw_line = 0
    raw_buf: list[str] = []

    open_clean: tuple[str, str | None, list[str], int] | None = None

    def _record_entry(sid: str, visible_zh: str, line_no: int) -> None:
        if sid in seen_sids:
            duplicates.append(sid)
            return
        seen_sids.add(sid)
        meta = id_to_meta.get(sid)
        if meta is None:
            unknown_sids.append(sid)
            return
        parsed_by_uid[str(meta["uid"])] = visible_zh

    def _flush_open_clean() -> None:
        nonlocal open_clean
        if open_clean is None:
            return
        sid, first_rest, cont_lines, start_line = open_clean
        open_clean = None

        if sid in seen_sids:
            duplicates.append(sid)
            return
        meta = id_to_meta.get(sid)
        if meta is None:
            seen_sids.add(sid)
            unknown_sids.append(sid)
            return

        uid = str(meta["uid"])
        display_prefix = str(meta.get("display_prefix") or "")

        if include_source:
            expected_header = display_prefix.rstrip()
            actual_header = (first_rest or "").rstrip()
            if expected_header and actual_header != expected_header:
                raise ScriptGuardError(
                    f"{source_label}:{start_line}：条目 [{sid}]（uid={uid}）行首角色/选项前缀被破坏："
                    f"期望 {expected_header!r}，实际 {actual_header!r}。"
                )
            if not expected_header and actual_header != "":
                raise ScriptGuardError(
                    f"{source_label}:{start_line}：条目 [{sid}]（uid={uid}）在 --include-source 模式下首行不应包含正文 {actual_header!r}。"
                )
            c_idx = 0
            while c_idx < len(cont_lines) and SOURCE_LINE_RE.match(cont_lines[c_idx]):
                c_idx += 1
            body_lines = list(cont_lines[c_idx:])
            while body_lines and body_lines[-1] == "":
                body_lines.pop()
            visible_zh = "\n".join(body_lines)
        else:
            first_line = "" if first_rest is None else first_rest
            if display_prefix:
                if not first_line.startswith(display_prefix):
                    raise ScriptGuardError(
                        f"{source_label}:{start_line}：条目 [{sid}]（uid={uid}）行首前缀被破坏："
                        f"期望以 {display_prefix!r} 开头，实际为 {first_line!r}。"
                    )
                body_first = first_line[len(display_prefix):]
            else:
                body_first = first_line
            body_lines = [body_first] + list(cont_lines)
            while body_lines and body_lines[-1] == "":
                body_lines.pop()
            visible_zh = "\n".join(body_lines)

        _record_entry(sid, visible_zh, start_line)

    for line_no, line in enumerate(raw_lines, 1):
        # 1. 受保护 raw 块内部原样收集，直到闭合标签
        if open_raw_id is not None:
            m_raw_end = RAW_END_RE.match(line)
            if m_raw_end:
                end_sid = m_raw_end.group(1)
                if end_sid != open_raw_id:
                    raise ValueError(
                        f"{source_label}:{line_no}：结束标签 `<!-- /raw:{end_sid} -->` 与打开块 `<!-- raw:{open_raw_id} -->` 不匹配。"
                    )
                visible_zh = _decode_raw_block_lines(raw_buf, open_raw_id, source_label, open_raw_line)
                _record_entry(open_raw_id, visible_zh, open_raw_line)
                open_raw_id = None
                raw_buf = []
                continue
            if RAW_START_RE.match(line):
                raise ValueError(
                    f"{source_label}:{line_no}：受保护块 `<!-- raw:{open_raw_id} -->`（始于第 {open_raw_line} 行）未闭合即遇到新块。"
                )
            raw_buf.append(line)
            continue

        # 2. 受保护 raw 块开始/孤立结束
        m_raw_start = RAW_START_RE.match(line)
        if m_raw_start:
            _flush_open_clean()
            open_raw_id = m_raw_start.group(1)
            open_raw_line = line_no
            raw_buf = []
            continue

        m_raw_end = RAW_END_RE.match(line)
        if m_raw_end:
            raise ValueError(f"{source_label}:{line_no}：孤立的结束标签 `<!-- /raw:{m_raw_end.group(1)} -->`。")

        # 3. 结构标题或分支分隔线
        if CLEAN_STRUCT_RE.match(line):
            _flush_open_clean()
            continue

        # 4. clean 条目起始行
        m_clean = CLEAN_ENTRY_RE.match(line)
        if m_clean:
            _flush_open_clean()
            open_clean = (m_clean.group(1), m_clean.group(3), [], line_no)
            continue

        # 5. 捕获缺少空格的疑似损坏编号行（如 `[001]正文`）
        m_bad_id = CLEAN_ID_LEAD_RE.match(line)
        if m_bad_id:
            raise ValueError(
                f"{source_label}:{line_no}：编号 [{m_bad_id.group(1)}] 后缺少空格或徽章格式无效：{line!r}"
            )

        # 6. 正文续行或块外头部/空行
        if open_clean is not None:
            open_clean[2].append(line)
        else:
            if line == "" or CLEAN_OUTSIDE_ALLOWED_RE.match(line):
                continue
            raise ValueError(f"{source_label}:{line_no}：在条目外检测到无法归属的正文行：{line!r}")

    if open_raw_id is not None:
        raise ValueError(
            f"{source_label}:{open_raw_line}：受保护块 `<!-- raw:{open_raw_id} -->` 缺少闭合标签 `<!-- /raw:{open_raw_id} -->`。"
        )
    _flush_open_clean()

    if duplicates:
        raise ValueError(f"{source_label}：检测到重复条目编号：{sorted(set(duplicates))}")
    if unknown_sids:
        raise ScriptGuardError(
            f"{source_label}：剧本中存在 manifest 未登记的未知编号（{len(unknown_sids)} 条）：{sorted(set(unknown_sids))[:10]}"
        )
    return parsed_by_uid


def parse_clean_script_path(script_path: Path, manifest: Row) -> dict[str, str]:
    md_files = _collect_script_md_files(script_path)
    manifest_entries: dict[str, Row] = manifest["entries"]
    id_to_meta: dict[str, Row] = {}
    for uid, meta in manifest_entries.items():
        sid = str(meta.get("script_id") or "")
        if sid:
            entry_copy = dict(meta)
            entry_copy["uid"] = uid
            id_to_meta[sid] = entry_copy
    for sid, uid in (manifest.get("id_to_uid") or {}).items():
        if sid not in id_to_meta and uid in manifest_entries:
            entry_copy = dict(manifest_entries[uid])
            entry_copy["uid"] = uid
            id_to_meta[str(sid)] = entry_copy

    include_source = bool((manifest.get("options") or {}).get("include_source"))

    merged: dict[str, str] = {}
    cross_dups: list[str] = []
    for path in md_files:
        part = parse_clean_script_markdown(
            path.read_text(encoding="utf-8-sig"),
            id_to_meta,
            include_source=include_source,
            source_label=path.name,
        )
        for uid, visible_zh in part.items():
            if uid in merged:
                cross_dups.append(uid)
            else:
                merged[uid] = visible_zh
    if cross_dups:
        raise ValueError(f"跨章节剧本存在重复条目：{sorted(set(cross_dups))}")
    return merged


# ---------------------------------------------------------------------------
# AI 稀疏补丁解析（--patch）
# ---------------------------------------------------------------------------

def _strip_json_code_fence(raw_text: str) -> str:
    stripped = raw_text.lstrip("\ufeff").strip()
    m = CODE_FENCE_RE.match(stripped)
    if m:
        return m.group(1).strip()
    return stripped


def _build_id_to_uid_map(manifest: Row) -> tuple[dict[str, str], int]:
    id_to_uid: dict[str, str] = {}
    for sid, uid in (manifest.get("id_to_uid") or {}).items():
        id_to_uid[str(sid)] = str(uid)
    for uid, meta in (manifest.get("entries") or {}).items():
        sid = meta.get("script_id")
        if sid is not None and str(sid) != "":
            id_to_uid.setdefault(str(sid), str(uid))
    widths = [len(sid) for sid in id_to_uid if sid.isdigit()]
    id_width = max(widths) if widths else 3
    return id_to_uid, id_width


def _resolve_patch_item_uid(
    item: Row,
    idx: int,
    manifest_entries: dict[str, Row],
    id_to_uid: dict[str, str],
    id_width: int,
) -> str:
    raw_uid = item.get("uid")
    raw_id = item.get("id") if item.get("id") is not None else item.get("line_id")

    resolved_from_uid: str | None = None
    if raw_uid is not None and str(raw_uid).strip() != "":
        uid_s = str(raw_uid).strip()
        if uid_s not in manifest_entries:
            raise ScriptGuardError(f"补丁第 {idx} 项包含 manifest 未登记的未知 uid：{uid_s!r}")
        resolved_from_uid = uid_s

    resolved_from_id: str | None = None
    if raw_id is not None and str(raw_id).strip() != "":
        ref = str(raw_id).strip()
        if ref.startswith("[") and ref.endswith("]"):
            ref = ref[1:-1].strip()
        if ref in id_to_uid:
            resolved_from_id = id_to_uid[ref]
        elif ref.isdigit() and ref.zfill(id_width) in id_to_uid:
            resolved_from_id = id_to_uid[ref.zfill(id_width)]
        elif ref in manifest_entries:
            resolved_from_id = ref
        else:
            raise ScriptGuardError(f"补丁第 {idx} 项包含 manifest 未登记的未知编号：{raw_id!r}")

    if resolved_from_uid is None and resolved_from_id is None:
        raise ScriptGuardError(f"补丁第 {idx} 项缺少 `id`/`line_id` 或 `uid` 字段。")
    if resolved_from_uid is not None and resolved_from_id is not None and resolved_from_uid != resolved_from_id:
        raise ScriptGuardError(
            f"补丁第 {idx} 项的 `uid`（{resolved_from_uid!r}）与 `id`（{raw_id!r} -> {resolved_from_id!r}）指向不同条目。"
        )
    return resolved_from_uid or resolved_from_id  # type: ignore[return-value]


def parse_patch_file(patch_path: Path, manifest: Row) -> tuple[list[Row], dict[str, str]]:
    """解析 AI 稀疏补丁 JSON，返回 (resolved_items, explicit_new_by_uid)。

    每项 resolved_item 含: uid, expected_zh, new_zh, meta, reason。
    """
    raw_text = patch_path.read_text(encoding="utf-8-sig")
    cleaned = _strip_json_code_fence(raw_text)
    try:
        payload = json.loads(cleaned)
    except json.JSONDecodeError as exc:
        raise ValueError(f"补丁 JSON 解析失败（{patch_path}）：{exc}") from exc

    top_is_blind = False
    top_bilingual_verified = False
    if isinstance(payload, list):
        items = payload
    elif isinstance(payload, dict):
        top_origin = payload.get("origin")
        top_is_blind = (
            payload.get("blind_zh") is True
            or (isinstance(top_origin, str) and top_origin.strip().lower() == "blind_zh")
        )
        top_bilingual_verified = payload.get("bilingual_verified") is True
        items = None
        for key in ("revisions", "patches", "findings"):
            if isinstance(payload.get(key), list):
                items = payload[key]
                break
        if items is None:
            raise ValueError(
                f"无法识别的补丁 JSON 对象（期望数组，或含 revisions/patches/findings 数组）：{patch_path}"
            )
    else:
        raise ValueError(f"无法识别的补丁 JSON 顶层类型：{patch_path}")

    manifest_entries: dict[str, Row] = manifest["entries"]
    id_to_uid, id_width = _build_id_to_uid_map(manifest)

    seen_uids: set[str] = set()
    resolved_items: list[Row] = []
    explicit_new_by_uid: dict[str, str] = {}
    unverified_blind: list[str] = []

    for idx, item in enumerate(items, 1):
        if not isinstance(item, dict):
            raise ScriptGuardError(f"补丁第 {idx} 项必须为 JSON 对象。")
        uid = _resolve_patch_item_uid(item, idx, manifest_entries, id_to_uid, id_width)
        if uid in seen_uids:
            raise ScriptGuardError(f"补丁中存在重复条目（uid={uid}），已拒绝回写。")
        seen_uids.add(uid)

        item_origin = item.get("origin")
        is_blind = (
            top_is_blind
            or item.get("blind_zh") is True
            or (isinstance(item_origin, str) and item_origin.strip().lower() == "blind_zh")
        )
        is_verified = (
            item.get("bilingual_verified") is True
            or (top_bilingual_verified and item.get("bilingual_verified") is not False)
        )
        if is_blind and not is_verified:
            unverified_blind.append(uid)

        if "new" not in item or not isinstance(item["new"], str):
            raise ScriptGuardError(f"补丁第 {idx} 项（uid={uid}）缺少字符串字段 `new`。")

        meta = manifest_entries[uid]
        sid = str(meta.get("script_id") or "")
        label = f"[{sid}] (uid={uid})" if sid else f"uid={uid}"

        expected_zh = _normalize_newlines(str(meta.get("expected_zh") or ""))
        expected_sha = meta.get("sha256")
        if expected_sha and _sha256_text(expected_zh) != expected_sha:
            raise ScriptGuardError(f"manifest 条目 `{uid}` 的 expected_zh 与 sha256 不一致，已中止回写。")
        expected_visible_zh = _normalize_newlines(
            str(meta["expected_visible_zh"]) if "expected_visible_zh" in meta else expected_zh
        )

        # 双重旧值断言之一：补丁提供的 old 必须匹配 manifest
        if "old" in item and item["old"] is not None:
            if not isinstance(item["old"], str):
                raise ScriptGuardError(f"补丁第 {idx} 项（{label}）的 `old` 必须为字符串。")
            patch_old = _normalize_newlines(item["old"])
            if patch_old != expected_visible_zh and patch_old != expected_zh:
                raise ScriptGuardError(
                    f"补丁旧值断言失败（{label}）：补丁 `old`={patch_old!r} "
                    f"与 manifest 旧值（visible={expected_visible_zh!r} / full={expected_zh!r}）不匹配。"
                )

        locked_prefix = str(meta.get("locked_prefix") or "")
        raw_new = _normalize_newlines(item["new"])
        resolved_new = resolve_patch_new_text(raw_new, locked_prefix, label)
        reason = str(item.get("reason") or "").strip()

        explicit_new_by_uid[uid] = resolved_new
        if resolved_new != expected_zh:
            resolved_items.append({
                "uid": uid,
                "expected_zh": expected_zh,
                "new_zh": resolved_new,
                "meta": meta,
                "reason": reason,
            })

    if unverified_blind:
        raise ScriptGuardError(
            f"检测到 {len(unverified_blind)} 条未完成双语核真的纯中文盲读补丁条目"
            f"（{', '.join(unverified_blind[:10])}），已拒绝落盘（fail-closed）。"
            f"请先运行 `render_script.py enrich-patch` 结合原文完成双语核真（二道英译另传 --extra-lang），"
            f"确认后在顶层或逐条显式标记 `\"bilingual_verified\": true` 再回写。"
        )

    return resolved_items, explicit_new_by_uid


# ---------------------------------------------------------------------------
# dup_of 复用冲突防护与主→子同步传播
# ---------------------------------------------------------------------------

def _canonical_dup_root(uid: str, manifest_entries: dict[str, Row]) -> str:
    cur = uid
    visited: set[str] = {cur}
    while True:
        meta = manifest_entries.get(cur)
        parent = meta.get("dup_of") if meta else None
        if not parent:
            return cur
        parent_s = str(parent)
        if parent_s in visited:
            return min(visited)
        cur = parent_s
        visited.add(cur)


def _format_uid_label(uid: str, manifest_entries: dict[str, Row]) -> str:
    meta = manifest_entries.get(uid)
    sid = str(meta.get("script_id") or "") if meta else ""
    return f"[{sid}]({uid})" if sid else uid


def _check_conflicts_and_propagate_dups(
    candidates: list[Row],
    explicit_values_by_uid: dict[str, str],
    manifest_entries: dict[str, Row],
    current_map: dict[str, str],
    *,
    allow_dup_fork: bool,
    propagate_dups: bool,
) -> list[Row]:
    """检查同主单元冲突并按需从主条目同步传播至同 manifest 内存在于目标中的未改子条目。"""
    # 1. 按 canonical master 分组检查显式修订冲突
    by_root: dict[str, list[tuple[str, str]]] = {}
    for uid, val in explicit_values_by_uid.items():
        root = _canonical_dup_root(uid, manifest_entries)
        by_root.setdefault(root, []).append((uid, val))

    conflicts: list[str] = []
    for root, pairs in by_root.items():
        if len(pairs) < 2:
            continue
        distinct_vals = {val for _, val in pairs}
        if len(distinct_vals) > 1:
            members = " vs ".join(
                f"{_format_uid_label(u, manifest_entries)}={v!r}" for u, v in pairs
            )
            conflicts.append(f"主单元 {_format_uid_label(root, manifest_entries)}：{members}")

    if conflicts and not allow_dup_fork:
        detail = "\n  - ".join(conflicts[:10])
        raise ScriptGuardError(
            f"检测到复用节点（dup_of）译文冲突（{len(conflicts)} 组），已中止回写（fail-closed）：\n"
            f"  - {detail}\n"
            f"  如确需允许同主单元分叉，请显式传入 --allow-dup-fork。"
        )

    if not propagate_dups:
        return candidates

    # 2. 主条目改动 -> 同步传播给同 manifest 内且存在于目标中的未改动子条目
    cand_by_uid = {c["uid"]: c for c in candidates}
    children_by_master: dict[str, list[str]] = {}
    for uid, meta in manifest_entries.items():
        dup_of = meta.get("dup_of")
        if dup_of:
            root = _canonical_dup_root(uid, manifest_entries)
            if root != uid:
                children_by_master.setdefault(root, []).append(uid)

    result = list(candidates)
    for cand in candidates:
        master_uid = cand["uid"]
        if manifest_entries[master_uid].get("dup_of"):
            continue
        for child_uid in children_by_master.get(master_uid, ()):
            if child_uid in cand_by_uid or child_uid in explicit_values_by_uid:
                continue
            if child_uid not in current_map:
                continue
            child_meta = manifest_entries[child_uid]
            child_expected = _normalize_newlines(str(child_meta.get("expected_zh") or ""))
            child_sha = child_meta.get("sha256")
            if child_sha and _sha256_text(child_expected) != child_sha:
                raise ScriptGuardError(
                    f"manifest 子条目 `{child_uid}` 的 expected_zh 与 sha256 不一致，已中止回写。"
                )
            if cand["new_zh"] == child_expected:
                continue
            prop_item = {
                "uid": child_uid,
                "expected_zh": child_expected,
                "new_zh": cand["new_zh"],
                "meta": child_meta,
                "reason": cand.get("reason") or "",
                "propagated_from": master_uid,
            }
            result.append(prop_item)
            cand_by_uid[child_uid] = prop_item

    return result


# ---------------------------------------------------------------------------
# 双语复核卡渲染（--render-review）
# ---------------------------------------------------------------------------

def _quote_md_block(text: str) -> list[str]:
    norm = _normalize_newlines(text)
    if norm == "":
        return ["> （空）"]
    return [f"> {ln}" if ln != "" else ">" for ln in norm.split("\n")]


def render_review_markdown(
    revisions: list[Row],
    manifest_entries: dict[str, Row],
    *,
    dry_run: bool,
    source_desc: str,
) -> str:
    mode_tag = "DRY-RUN 预演，未写入" if dry_run else "已写入，已回读核对"
    lines: list[str] = [
        f"# 剧本修订双语复核卡（{mode_tag}）",
        "",
        f"- 修订来源：`{source_desc}`",
        f"- {'拟' if dry_run else '实际'}改动条数：{len(revisions)}",
        "",
    ]
    if not revisions:
        lines.append("本次无差异。")
        return "\n".join(lines) + "\n"

    for rev in revisions:
        uid = rev["uid"]
        meta = manifest_entries.get(uid, {})
        sid = rev.get("script_id") or str(meta.get("script_id") or "")
        heading = f"## [{sid}] `{uid}`" if sid else f"## `{uid}`"
        lines.append(heading)
        lines.append("")
        lines.append(f"- **位置**：`{rev.get('file') or meta.get('file') or ''}` / `{rev.get('key') or meta.get('key') or ''}`")

        speaker_raw = str(meta.get("speaker") or "")
        speaker_disp = str(meta.get("speaker_display") or "")
        if speaker_disp and speaker_raw and speaker_disp != speaker_raw:
            lines.append(f"- **发言人**：{speaker_disp} (`{speaker_raw}`)")
        elif speaker_disp or speaker_raw:
            lines.append(f"- **发言人**：{speaker_disp or speaker_raw}")

        hints: list[str] = []
        locked_prefix = str(meta.get("locked_prefix") or "")
        if locked_prefix:
            hints.append(f"锁定前缀 `{locked_prefix}`")
        dup_of = meta.get("dup_of")
        if dup_of:
            hints.append(f"dup_of `{dup_of}`")
        if rev.get("propagated_from"):
            hints.append(f"同步传播自 `{rev['propagated_from']}`")
        if rev.get("forced"):
            hints.append("强制覆盖漂移目标（`--force`）")
        if hints:
            lines.append(f"- **提示**：{' | '.join(hints)}")

        if rev.get("reason"):
            lines.append(f"- **说明**：{rev['reason']}")

        lines.append("- **原文（EN）**：")
        lines.extend(_quote_md_block(str(meta.get("original") or "")))
        lines.append("- **旧译**：")
        lines.extend(_quote_md_block(str(rev.get("old") or "")))
        lines.append("- **拟改译文**：" if dry_run else "- **新译**：")
        lines.extend(_quote_md_block(str(rev.get("new") or "")))
        lines.append("")

    return "\n".join(lines).rstrip("\n") + "\n"


# ---------------------------------------------------------------------------
# 目标读写
# ---------------------------------------------------------------------------

def _locate_pack_out_files(target_dir: Path) -> list[Path]:
    files = sorted(
        (p for p in target_dir.glob("pack_*_out.json") if p.is_file()),
        key=packs.natural_sort_key,
    )
    if not files:
        files = sorted(
            (p for p in target_dir.glob("pack_*.json") if p.is_file() and re.fullmatch(r"pack_\d+(?:_out)?", p.stem)),
            key=packs.natural_sort_key,
        )
    if not files:
        raise FileNotFoundError(f"目标目录中未找到 pack_*_out.json：{target_dir}")
    return files


def _read_target_dir(target_dir: Path) -> tuple[dict[str, str], dict[str, tuple[Path, str, Any]], list[Path]]:
    """读取 pack_*_out.json 目录。返回 (uid->zh, uid->(file, mode, data), all_pack_files)。"""
    pack_files = _locate_pack_out_files(target_dir)
    current: dict[str, str] = {}
    locations: dict[str, tuple[Path, str, Any]] = {}
    for pf in pack_files:
        data = packs.load_json(pf)
        if isinstance(data, dict) and isinstance(data.get("translations"), dict):
            container = data["translations"]
            mode = "extended"
        elif isinstance(data, dict):
            container = data
            mode = "flat"
        else:
            raise ValueError(f"无法识别的译文包 JSON 结构：{pf}")
        for raw_uid, raw_zh in container.items():
            uid = str(raw_uid)
            current[uid] = _normalize_newlines("" if raw_zh is None else str(raw_zh))
            locations[uid] = (pf, mode, data)
    return current, locations, pack_files


def _row_translation_field(row: Row) -> str:
    for key in ("translation", "target", "zh"):
        if key in row:
            return key
    return "translation"


def _read_target_file(target_file: Path, json_key: str | None = None) -> tuple[dict[str, str], dict[str, Any], Any, str]:
    """读取单个目标 JSON 文件，保留完整外层结构和全部字段。"""
    data = packs.load_json(target_file)
    current: dict[str, str] = {}
    refs: dict[str, Any] = {}

    if json_key:
        if not isinstance(data, dict) or json_key not in data:
            raise ValueError(f"目标文件 {target_file} 中不存在指定的 --json-key {json_key!r}")
        container = data[json_key]
        if isinstance(container, list):
            for idx, row in enumerate(container, 1):
                if not isinstance(row, dict):
                    continue
                uid = _row_uid(row, idx)
                field = _row_translation_field(row)
                current[uid] = _normalize_newlines("" if row.get(field) is None else str(row.get(field)))
                refs[uid] = (row, field)
            return current, refs, data, f"wrapped:{json_key}"
        if isinstance(container, dict):
            if all(isinstance(v, dict) for v in container.values()):
                for idx, (raw_k, row) in enumerate(container.items(), 1):
                    uid = _row_uid(row, idx) if (row.get("uid") is not None or row.get("id") is not None) else str(raw_k)
                    field = _row_translation_field(row)
                    current[uid] = _normalize_newlines("" if row.get(field) is None else str(row.get(field)))
                    refs[uid] = (row, field)
                return current, refs, data, f"wrapped_dict:{json_key}"
            if all(isinstance(v, (str, type(None))) for v in container.values()):
                for raw_uid, raw_zh in container.items():
                    uid = str(raw_uid)
                    current[uid] = _normalize_newlines("" if raw_zh is None else str(raw_zh))
                    refs[uid] = raw_uid
                return current, refs, data, f"wrapped_map:{json_key}"
        raise ValueError(f"目标文件 {target_file} 中 --json-key {json_key!r} 对应结构不可回写")

    if isinstance(data, list):
        for idx, row in enumerate(data, 1):
            if not isinstance(row, dict):
                continue
            uid = _row_uid(row, idx)
            field = _row_translation_field(row)
            current[uid] = _normalize_newlines("" if row.get(field) is None else str(row.get(field)))
            refs[uid] = (row, field)
        return current, refs, data, "list"

    if isinstance(data, dict):
        for key in DEFAULT_CONTAINER_KEYS:
            if isinstance(data.get(key), list):
                for idx, row in enumerate(data[key], 1):
                    if not isinstance(row, dict):
                        continue
                    uid = _row_uid(row, idx)
                    field = _row_translation_field(row)
                    current[uid] = _normalize_newlines("" if row.get(field) is None else str(row.get(field)))
                    refs[uid] = (row, field)
                return current, refs, data, f"wrapped:{key}"
        if isinstance(data.get("translations"), dict):
            for raw_uid, raw_zh in data["translations"].items():
                uid = str(raw_uid)
                current[uid] = _normalize_newlines("" if raw_zh is None else str(raw_zh))
                refs[uid] = raw_uid
            return current, refs, data, "extended"
        for key in ("entries", "units", "strings", "terms"):
            container = data.get(key)
            if isinstance(container, dict) and container and all(isinstance(v, dict) for v in container.values()):
                for idx, (raw_k, row) in enumerate(container.items(), 1):
                    uid = _row_uid(row, idx) if (row.get("uid") is not None or row.get("id") is not None) else str(raw_k)
                    field = _row_translation_field(row)
                    current[uid] = _normalize_newlines("" if row.get(field) is None else str(row.get(field)))
                    refs[uid] = (row, field)
                return current, refs, data, f"wrapped_dict:{key}"
        if all(isinstance(v, (str, type(None))) for v in data.values()):
            for raw_uid, raw_zh in data.items():
                uid = str(raw_uid)
                current[uid] = _normalize_newlines("" if raw_zh is None else str(raw_zh))
                refs[uid] = raw_uid
            return current, refs, data, "flat"

    raise ValueError(f"无法识别的目标 JSON 结构：{target_file}")


# ---------------------------------------------------------------------------
# 子命令实现：export / apply
# ---------------------------------------------------------------------------

def cmd_export(args: argparse.Namespace) -> int:
    mode_a = args.packs_dir is not None or args.trans_dir is not None
    mode_b = args.strings is not None
    if mode_a and mode_b:
        print("错误：--packs-dir/--trans-dir 与 --strings 互斥。", file=sys.stderr)
        return 1
    if not mode_a and not mode_b:
        print("错误：必须提供 --packs-dir + --trans-dir 或 --strings。", file=sys.stderr)
        return 1
    if mode_a and (args.packs_dir is None or args.trans_dir is None):
        print("错误：模式 A 必须同时提供 --packs-dir 和 --trans-dir。", file=sys.stderr)
        return 1
    if args.max_items_per_file < 0:
        print("错误：--max-items-per-file 不能为负数。", file=sys.stderr)
        return 1

    try:
        if mode_a:
            entries = _load_entries_from_packs(args.packs_dir, args.trans_dir, allow_partial=args.allow_partial)
            source_mode = "packs"
        else:
            entries = _load_entries_from_strings(
                args.strings,
                source_paths=args.source_strings,
                files_path=args.files,
                json_key=args.json_key,
            )
            source_mode = "strings"

        file_re = re.compile(args.file_filter, re.IGNORECASE) if args.file_filter else None
        key_re = re.compile(args.key_filter, re.IGNORECASE) if args.key_filter else None
        if args.group_key_regex.lower() == "none":
            group_re: re.Pattern[str] | None = None
        elif args.group_key_regex:
            group_re = re.compile(args.group_key_regex)
        elif args.profile == "ink":
            group_re = None
        else:
            group_re = packs.DEFAULT_GROUP_RE

        lock_prefix_re = re.compile(args.lock_prefix_regex) if args.lock_prefix_regex else None
        speaker_map, choice_speaker_map = load_speaker_maps(args.speaker_map)
        tone_map = load_tone_map(args.tone_map)
    except (OSError, ValueError, re.error) as exc:
        print(f"错误：{exc}", file=sys.stderr)
        return 1

    filtered = [
        e for e in entries
        if (not file_re or file_re.search(e["file"]))
        and (not key_re or key_re.search(e["key"]))
    ]
    if not filtered:
        print("错误：未筛选出任何可导出条目。", file=sys.stderr)
        return 1

    out_path: Path = args.out
    script_files: list[str] = []

    if args.format == "legacy":
        try:
            if args.max_items_per_file > 0:
                out_dir = out_path.with_suffix("") if out_path.suffix.lower() == ".md" else out_path
                out_dir.mkdir(parents=True, exist_ok=True)
                step = args.max_items_per_file
                chapters = [filtered[i : i + step] for i in range(0, len(filtered), step)]
                for idx, chap in enumerate(chapters, 1):
                    chap_file = out_dir / f"chapter_{idx:03d}.md"
                    md_text = format_chapter_markdown(
                        chap,
                        include_source=args.include_source,
                        group_re=group_re,
                        chapter_title=f"中文剧本审读稿 · 第 {idx} 章（共 {len(chap)} 条）",
                    )
                    _write_text_lf(chap_file, md_text)
                    script_files.append(chap_file.name)
                manifest_path = args.manifest or out_dir.parent / f"{out_dir.name}.manifest.json"
                display_out = out_dir
            else:
                md_path = out_path if out_path.suffix.lower() == ".md" else out_path.with_suffix(".md")
                md_text = format_chapter_markdown(
                    filtered,
                    include_source=args.include_source,
                    group_re=group_re,
                )
                _write_text_lf(md_path, md_text)
                script_files.append(md_path.name)
                manifest_path = args.manifest or md_path.with_suffix(".manifest.json")
                display_out = md_path
        except (OSError, ValueError) as exc:
            print(f"错误：{exc}", file=sys.stderr)
            return 1

        manifest_entries: dict[str, Row] = {}
        for e in filtered:
            zh = e["translation"]
            manifest_entries[e["uid"]] = {
                "file": e["file"],
                "key": e["key"],
                "speaker": e["speaker"],
                "original": e["original"],
                "expected_zh": zh,
                "sha256": _sha256_text(zh),
                "dup_of": e["dup_of"],
            }

        manifest = {
            "schema_version": 1,
            "format": "legacy",
            "exported_at_utc": datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "options": {
                "source_mode": source_mode,
                "format": "legacy",
                "include_source": args.include_source,
                "file_filter": args.file_filter,
                "key_filter": args.key_filter,
                "group_key_regex": args.group_key_regex or (group_re.pattern if group_re else "none"),
                "max_items_per_file": args.max_items_per_file,
                "script_files": script_files,
            },
            "entries": manifest_entries,
        }
        _write_json_atomic(manifest_path, manifest)
        print(
            f"剧本导出完成（legacy v1）：共 {len(filtered)} 条（{len(script_files)} 个 Markdown 文件）\n"
            f"  剧本路径：{display_out}\n"
            f"  清单文件：{manifest_path}"
        )
        return 0

    # clean v2 导出流程
    id_width = max(3, len(str(len(filtered))))
    visible_texts: list[str] = []
    locked_prefixes: list[str] = []
    for e in filtered:
        lp, vis = extract_locked_prefix(e["translation"], e["locked_prefix"], lock_prefix_re)
        locked_prefixes.append(lp)
        visible_texts.append(vis)

    splice_flags = (
        detect_ink_splices(filtered, visible_texts)
        if args.profile == "ink"
        else [bool(e.get("is_splice")) for e in filtered]
    )

    prepared: list[Row] = []
    uid_to_script_id: dict[str, str] = {}
    id_to_uid: dict[str, str] = {}
    for idx, e in enumerate(filtered, 1):
        sid = f"{idx:0{id_width}d}"
        uid = e["uid"]
        uid_to_script_id[uid] = sid
        id_to_uid[sid] = uid

        speaker_disp = resolve_speaker_display(
            e["speaker"],
            is_choice=bool(e["is_choice"]),
            speakers=speaker_map,
            choice_speakers=choice_speaker_map,
        )
        tone_disp = resolve_tone_display(e["tone"], tone_map=tone_map, no_tone=args.no_tone)
        display_prefix = _build_display_prefix(bool(e["is_choice"]), speaker_disp, tone_disp)

        prepared.append({
            "script_id": sid,
            "uid": uid,
            "key": e["key"],
            "path": e["path"],
            "file": e["file"],
            "speaker": e["speaker"],
            "speaker_display": speaker_disp,
            "tone": e["tone"],
            "tone_display": tone_disp,
            "original": e["original"],
            "expected_zh": e["translation"],
            "expected_visible_zh": visible_texts[idx - 1],
            "sha256": _sha256_text(e["translation"]),
            "display_prefix": display_prefix,
            "locked_prefix": locked_prefixes[idx - 1],
            "dup_of": e["dup_of"],
            "is_choice": bool(e["is_choice"]),
            "is_splice": splice_flags[idx - 1],
        })

    try:
        if args.max_items_per_file > 0:
            out_dir = out_path.with_suffix("") if out_path.suffix.lower() == ".md" else out_path
            out_dir.mkdir(parents=True, exist_ok=True)
            step = args.max_items_per_file
            chapters = [prepared[i : i + step] for i in range(0, len(prepared), step)]
            for idx, chap in enumerate(chapters, 1):
                chap_file = out_dir / f"chapter_{idx:03d}.md"
                md_text = format_clean_chapter_markdown(
                    chap,
                    uid_to_script_id=uid_to_script_id,
                    include_source=args.include_source,
                    group_re=group_re,
                    profile=args.profile,
                    chapter_title=f"中文剧本审读稿 · 第 {idx} 章（共 {len(chap)} 条）",
                )
                _write_text_lf(chap_file, md_text)
                script_files.append(chap_file.name)
            manifest_path = args.manifest or out_dir.parent / f"{out_dir.name}.manifest.json"
            display_out = out_dir
        else:
            md_path = out_path if out_path.suffix.lower() == ".md" else out_path.with_suffix(".md")
            md_text = format_clean_chapter_markdown(
                prepared,
                uid_to_script_id=uid_to_script_id,
                include_source=args.include_source,
                group_re=group_re,
                profile=args.profile,
            )
            _write_text_lf(md_path, md_text)
            script_files.append(md_path.name)
            manifest_path = args.manifest or md_path.with_suffix(".manifest.json")
            display_out = md_path
    except (OSError, ValueError, RuntimeError, ScriptGuardError) as exc:
        print(f"错误：{exc}", file=sys.stderr)
        return 1

    manifest_entries = {}
    for item in prepared:
        manifest_entries[item["uid"]] = {
            "script_id": item["script_id"],
            "uid": item["uid"],
            "key": item["key"],
            "file": item["file"],
            "speaker": item["speaker"],
            "speaker_display": item["speaker_display"],
            "tone": item["tone"],
            "tone_display": item["tone_display"],
            "original": item["original"],
            "expected_zh": item["expected_zh"],
            "expected_visible_zh": item["expected_visible_zh"],
            "sha256": item["sha256"],
            "display_prefix": item["display_prefix"],
            "locked_prefix": item["locked_prefix"],
            "dup_of": item["dup_of"],
            "is_choice": item["is_choice"],
            "is_splice": item["is_splice"],
        }

    manifest = {
        "schema_version": 2,
        "format": "clean",
        "exported_at_utc": datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "options": {
            "source_mode": source_mode,
            "format": "clean",
            "profile": args.profile,
            "include_source": args.include_source,
            "file_filter": args.file_filter,
            "key_filter": args.key_filter,
            "group_key_regex": args.group_key_regex or (group_re.pattern if group_re else "none"),
            "max_items_per_file": args.max_items_per_file,
            "lock_prefix_regex": args.lock_prefix_regex,
            "no_tone": args.no_tone,
            "script_files": script_files,
        },
        "id_to_uid": id_to_uid,
        "entries": manifest_entries,
    }
    _write_json_atomic(manifest_path, manifest)

    print(
        f"剧本导出完成（clean v2 / profile={args.profile}）：共 {len(prepared)} 条（{len(script_files)} 个 Markdown 文件）\n"
        f"  剧本路径：{display_out}\n"
        f"  清单文件：{manifest_path}"
    )
    return 0


def _detect_manifest_format(manifest: Row) -> str:
    fmt = str(manifest.get("format") or "").strip().lower()
    if fmt in ("clean", "legacy"):
        return fmt
    ver = int(manifest.get("schema_version") or 1)
    return "clean" if ver >= 2 else "legacy"


def cmd_apply(args: argparse.Namespace) -> int:
    if (args.script is None and args.patch is None) or (args.script is not None and args.patch is not None):
        print("错误：--script 与 --patch 互斥，且必须二选一。", file=sys.stderr)
        return 1

    target: Path = args.target
    if not target.exists():
        print(f"错误：未找到目标路径：{target}", file=sys.stderr)
        return 1
    if args.in_place and args.out is not None:
        print("错误：--in-place 与 --out 互斥。", file=sys.stderr)
        return 1
    if not args.dry_run and not args.in_place and args.out is None:
        print("错误：非 --dry-run 时必须指定 --out（或显式指定 --in-place）。", file=sys.stderr)
        return 1
    if args.out is not None and not args.in_place:
        try:
            if args.out.resolve() == target.resolve():
                print("错误：--out 与 --target 指向同一路径；如确需原地覆写，请改用 --in-place。", file=sys.stderr)
                return 1
        except OSError:
            pass

    try:
        manifest = packs.load_json(args.manifest)
        if not isinstance(manifest, dict) or not isinstance(manifest.get("entries"), dict):
            raise ValueError(f"无效的 manifest 格式：{args.manifest}")
    except (OSError, ValueError) as exc:
        print(f"错误：{exc}", file=sys.stderr)
        return 1

    manifest_entries: dict[str, Row] = manifest["entries"]
    manifest_format = _detect_manifest_format(manifest)

    # 1. 解析输入（--script 或 --patch）并产出候选改动
    candidates: list[Row] = []
    explicit_values_by_uid: dict[str, str] = {}
    parsed_total = 0
    input_desc = ""

    try:
        if args.patch is not None:
            input_desc = f"patch:{args.patch.name}"
            candidates, explicit_values_by_uid = parse_patch_file(args.patch, manifest)
            parsed_total = len(explicit_values_by_uid)
        else:
            assert args.script is not None
            input_desc = f"script:{args.script.name}"
            if manifest_format == "clean":
                parsed_visible = parse_clean_script_path(args.script, manifest)
                parsed_total = len(parsed_visible)
                if parsed_total == 0 and manifest_entries:
                    raise ScriptGuardError(
                        f"剧本 `{args.script.name}` 中未解析到任何有效条目"
                        f"（当前 manifest 格式为 {manifest_format}，请检查剧本格式是否与 manifest 匹配或文件是否为空）。"
                    )
                for uid, vis_new in parsed_visible.items():
                    meta = manifest_entries[uid]
                    expected_zh = _normalize_newlines(str(meta.get("expected_zh") or ""))
                    expected_sha = meta.get("sha256")
                    if expected_sha and _sha256_text(expected_zh) != expected_sha:
                        raise ScriptGuardError(
                            f"manifest 条目 `{uid}` 的 expected_zh 与 sha256 不一致，已中止回写。"
                        )
                    locked_prefix = str(meta.get("locked_prefix") or "")
                    expected_visible = _normalize_newlines(
                        str(meta["expected_visible_zh"]) if "expected_visible_zh" in meta else expected_zh
                    )
                    if vis_new == expected_visible:
                        continue
                    if locked_prefix and not expected_visible.startswith(locked_prefix):
                        sid = str(meta.get("script_id") or "")
                        lbl = f"[{sid}] (uid={uid})" if sid else f"uid={uid}"
                        if vis_new.startswith(locked_prefix):
                            raise ScriptGuardError(
                                f"{lbl}：正文中重复书写了锁定前缀 {locked_prefix!r}（清单会在回写时自动拼回，请勿手写前缀以免重复拼接）。"
                            )
                        if is_tampered_locked_prefix(vis_new, locked_prefix):
                            raise ScriptGuardError(
                                f"{lbl}：正文中检测到疑似篡改的锁定前缀（期望由清单自动拼回 {locked_prefix!r}，请勿手写变体前缀）。"
                            )
                    full_new = locked_prefix + vis_new
                    if full_new != expected_zh:
                        explicit_values_by_uid[uid] = full_new
                        candidates.append({
                            "uid": uid,
                            "expected_zh": expected_zh,
                            "new_zh": full_new,
                            "meta": meta,
                            "reason": "",
                        })
            else:
                parsed_script = parse_script_path(args.script)
                parsed_total = len(parsed_script)
                if parsed_total == 0 and manifest_entries:
                    raise ScriptGuardError(
                        f"剧本 `{args.script.name}` 中未解析到任何有效条目"
                        f"（当前 manifest 格式为 {manifest_format}，请检查剧本格式是否与 manifest 匹配或文件是否为空）。"
                    )
                unknown_uids = sorted(uid for uid in parsed_script if uid not in manifest_entries)
                if unknown_uids:
                    raise ScriptGuardError(
                        f"剧本中存在 manifest 未登记的未知 uid（{len(unknown_uids)} 条）：{unknown_uids[:10]}"
                    )
                for uid, new_zh in parsed_script.items():
                    meta = manifest_entries[uid]
                    expected_zh = _normalize_newlines(str(meta.get("expected_zh") or ""))
                    expected_sha = meta.get("sha256")
                    if expected_sha and _sha256_text(expected_zh) != expected_sha:
                        raise ScriptGuardError(
                            f"manifest 条目 `{uid}` 的 expected_zh 与 sha256 不一致，已中止回写。"
                        )
                    if new_zh != expected_zh:
                        explicit_values_by_uid[uid] = new_zh
                        candidates.append({
                            "uid": uid,
                            "expected_zh": expected_zh,
                            "new_zh": new_zh,
                            "meta": meta,
                            "reason": "",
                        })
    except ScriptGuardError as exc:
        print(f"错误：{exc}", file=sys.stderr)
        return 2
    except (OSError, ValueError) as exc:
        print(f"错误：{exc}", file=sys.stderr)
        return 1

    # 2. 读取目标当前值
    try:
        if target.is_dir():
            current_map, dir_locs, all_pack_files = _read_target_dir(target)
            file_refs = file_data = file_kind = None
        else:
            current_map, file_refs, file_data, file_kind = _read_target_file(target, json_key=args.json_key)
            dir_locs = all_pack_files = None
    except (OSError, ValueError) as exc:
        print(f"错误：{exc}", file=sys.stderr)
        return 1

    # 3. dup_of 冲突检查与可选主→子传播
    try:
        candidates = _check_conflicts_and_propagate_dups(
            candidates,
            explicit_values_by_uid,
            manifest_entries,
            current_map,
            allow_dup_fork=args.allow_dup_fork,
            propagate_dups=args.propagate_dups,
        )
    except ScriptGuardError as exc:
        print(f"错误：{exc}", file=sys.stderr)
        return 2

    # 4. 目标存在性与旧值漂移断言（含去重目标缺失子条的友好提示）
    missing_details: list[str] = []
    drifted: list[Row] = []
    for cand in candidates:
        uid = cand["uid"]
        expected_zh = cand["expected_zh"]
        new_zh = cand["new_zh"]
        meta = cand["meta"]
        if uid not in current_map:
            dup_of = meta.get("dup_of")
            if dup_of:
                master_label = _format_uid_label(str(dup_of), manifest_entries)
                missing_details.append(
                    f"{_format_uid_label(uid, manifest_entries)} 是复用子条目，其主单元为 {master_label}（目标文件可能已去重，请改为修订主单元 {master_label}）"
                )
            else:
                missing_details.append(_format_uid_label(uid, manifest_entries))
            continue
        cur_zh = current_map[uid]
        if cur_zh != expected_zh:
            drifted.append({
                "uid": uid,
                "expected_zh": expected_zh,
                "current_zh": cur_zh,
                "new_zh": new_zh,
            })

    if missing_details:
        print(
            f"错误：以下待修订条目在目标中不存在（{len(missing_details)} 条）：\n  - "
            + "\n  - ".join(missing_details[:10]),
            file=sys.stderr,
        )
        return 2

    if drifted and not args.force:
        drifted_uids = [d["uid"] for d in drifted]
        print(
            f"错误：目标内容已发生漂移（{len(drifted)} 条与 manifest 旧值不一致），已中止回写（fail-closed）：{drifted_uids[:10]}\n"
            f"  如确认强行覆盖，请显式传入 --force。",
            file=sys.stderr,
        )
        return 2

    drifted_by_uid = {d["uid"]: d for d in drifted}
    revisions: list[Row] = []
    for cand in candidates:
        uid = cand["uid"]
        expected_zh = cand["expected_zh"]
        new_zh = cand["new_zh"]
        meta = cand["meta"]
        cur_zh = current_map[uid]
        if cur_zh == new_zh:
            continue
        rev: Row = {
            "uid": uid,
            "key": str(meta.get("key") or ""),
            "file": str(meta.get("file") or ""),
            "old": cur_zh,
            "new": new_zh,
        }
        if meta.get("script_id"):
            rev["script_id"] = str(meta["script_id"])
        if cand.get("reason"):
            rev["reason"] = cand["reason"]
        if cand.get("propagated_from"):
            rev["propagated_from"] = cand["propagated_from"]
        if uid in drifted_by_uid:
            rev["forced"] = True
            rev["manifest_expected"] = expected_zh
            print(f"[FORCE OVERRIDE] uid={uid} 目标已偏离 manifest 旧值，指定了 --force。", file=sys.stderr)
        revisions.append(rev)

    # 5. 预演只列候选；正式复核卡等写入并回读后再生成。
    forced_count = sum(bool(rev.get("forced")) for rev in revisions)
    if args.dry_run:
        if args.render_review:
            _write_text_lf(args.render_review, render_review_markdown(
                revisions, manifest_entries, dry_run=True, source_desc=input_desc))
        print(
            f"[DRY-RUN] 解析输入 {parsed_total} 条，检出改动 {len(revisions)} 条"
            f"（拟强制覆盖 {forced_count} 条）；未修改目标文件。"
        )
        for rev in revisions[:10]:
            sid_tag = f"[{rev['script_id']}] " if rev.get("script_id") else ""
            print(f"  - {sid_tag}uid={rev['uid']} ({rev['file']} / {rev['key']}): {rev['old']!r} -> {rev['new']!r}")
        if args.revisions_out:
            _write_json_atomic(args.revisions_out, revisions)
            print(f"  预演修订日志：{args.revisions_out}")
        if args.render_review:
            print(f"  双语复核卡：{args.render_review}")
        return 0

    # 6. 执行写入（未改动文件原样字节拷贝，已改动文件保留全部无关字段）
    dest: Path = target if args.in_place else args.out
    if target.is_dir():
        assert dir_locs is not None and all_pack_files is not None
        modified_files: dict[Path, Any] = {}
        for rev in revisions:
            uid = rev["uid"]
            pf, mode, data = dir_locs[uid]
            if mode == "extended":
                data["translations"][uid] = rev["new"]
            else:
                data[uid] = rev["new"]
            modified_files[pf] = data

        dest.mkdir(parents=True, exist_ok=True)
        if not args.in_place:
            for src_file in sorted(target.iterdir(), key=packs.natural_sort_key):
                if not src_file.is_file() or src_file.name == "revisions_applied.json":
                    continue
                if src_file not in modified_files:
                    shutil.copy2(src_file, dest / src_file.name)
        for pf, data in modified_files.items():
            _write_json_atomic(dest / pf.name, data)
        rev_path = args.revisions_out or (dest / "revisions_applied.json")
    else:
        assert file_refs is not None and file_kind is not None
        if not revisions:
            if not args.in_place:
                dest.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(target, dest)
        else:
            for rev in revisions:
                uid = rev["uid"]
                if file_kind == "list" or file_kind.startswith("wrapped:") or file_kind.startswith("wrapped_dict:"):
                    row_obj, field_name = file_refs[uid]
                    row_obj[field_name] = rev["new"]
                elif file_kind.startswith("wrapped_map:"):
                    map_key = file_kind.split(":", 1)[1]
                    file_data[map_key][file_refs[uid]] = rev["new"]
                elif file_kind == "extended":
                    file_data["translations"][file_refs[uid]] = rev["new"]
                else:
                    file_data[file_refs[uid]] = rev["new"]
            _write_json_atomic(dest, file_data)
        rev_path = args.revisions_out or (dest.parent / "revisions_applied.json")

    if args.render_review:
        written = _read_target_dir(dest)[0] if target.is_dir() else _read_target_file(dest, args.json_key)[0]
        current_map.update((rev["uid"], rev["new"]) for rev in revisions)
        if written != current_map:
            print(f"错误：回读 {dest} 的条目或译文与预期不一致，未生成成功复核卡。", file=sys.stderr)
            return 2
    _write_json_atomic(rev_path, revisions)
    if args.render_review:
        _write_text_lf(args.render_review, render_review_markdown(
            revisions, manifest_entries, dry_run=False, source_desc=input_desc))
    extra_review = f"\n  双语复核卡：{args.render_review}" if args.render_review else ""
    print(
        f"剧本回写完成：解析 {parsed_total} 条，应用修订 {len(revisions)} 条（强制覆盖 {forced_count} 条）\n"
        f"  输出路径：{dest}\n"
        f"  审计日志：{rev_path}{extra_review}"
    )
    return 0


# ---------------------------------------------------------------------------
# 子命令实现：enrich-patch（补丁双语核真富化）
# ---------------------------------------------------------------------------

PATCH_PROVENANCE_FIELDS = ("origin", "blind_zh", "bilingual_verified")


def _load_patch_raw_with_meta(patch_path: Path) -> tuple[list[Row], Row]:
    raw_text = patch_path.read_text(encoding="utf-8-sig")
    cleaned = _strip_json_code_fence(raw_text)
    try:
        payload = json.loads(cleaned)
    except json.JSONDecodeError as exc:
        raise ValueError(f"补丁 JSON 解析失败（{patch_path}）：{exc}") from exc

    source_meta: Row = {}
    if isinstance(payload, list):
        items = payload
    elif isinstance(payload, dict):
        for meta_key in PATCH_PROVENANCE_FIELDS:
            if meta_key in payload:
                source_meta[meta_key] = payload[meta_key]
        items = None
        for key in ("revisions", "patches", "findings", "items"):
            if isinstance(payload.get(key), list):
                items = payload[key]
                break
        if items is None:
            raise ValueError(
                f"无法识别的补丁 JSON 对象（期望数组，或含 revisions/patches/findings/items 数组）：{patch_path}"
            )
    else:
        raise ValueError(f"无法识别的补丁 JSON 顶层类型：{patch_path}")

    out: list[Row] = []
    for idx, item in enumerate(items, 1):
        if not isinstance(item, dict):
            raise ValueError(f"补丁第 {idx} 项必须为 JSON 对象：{patch_path}")
        out.append(item)
    return out, source_meta


def _load_patch_raw_items(patch_path: Path) -> list[Row]:
    items, _ = _load_patch_raw_with_meta(patch_path)
    return items


def _parse_extra_lang_specs(specs: list[str] | None) -> list[tuple[str, Path]]:
    parsed: list[tuple[str, Path]] = []
    seen_labels: set[str] = set()
    for spec in specs or []:
        label, sep, raw_path = spec.partition("=")
        label = label.strip()
        raw_path = raw_path.strip()
        if not sep or not label or not raw_path:
            raise ValueError(f"无效的 --extra-lang 参数（期望 label=path）：{spec!r}")
        if label in seen_labels:
            raise ValueError(f"--extra-lang 标签重复：{label!r}")
        seen_labels.add(label)
        p = Path(raw_path)
        if not p.is_file():
            raise FileNotFoundError(f"--extra-lang '{label}' 指向的文件不存在：{p}")
        parsed.append((label, p))
    return parsed


def _load_extra_lang_map(
    label: str,
    path: Path,
    json_key: str | None = None,
) -> tuple[dict[str, str], dict[str, str]]:
    """读取额外语种原稿（支持 JSON 列表/字典/容器键或 TSV uid\\ttext），返回 (by_uid, by_key)。"""
    by_uid: dict[str, str] = {}
    by_key: dict[str, str] = {}

    if path.suffix.lower() != ".json":
        text = _normalize_newlines(path.read_text(encoding="utf-8-sig"))
        for line_no, raw_line in enumerate(text.split("\n"), 1):
            if not raw_line.strip():
                continue
            if "\t" not in raw_line:
                raise ValueError(f"TSV 文件 {path}:{line_no} 缺少制表符分隔（期望 uid\\ttext）")
            col0, col1 = raw_line.split("\t", 1)
            k = col0.strip()
            if line_no == 1 and k.lower() in TSV_HEADER_FIRST_COLS and col1.strip().lower() in TSV_HEADER_SECOND_COLS:
                continue
            if k:
                by_uid.setdefault(k, col1)
                by_key.setdefault(k, col1)
        return by_uid, by_key

    data = packs.load_json(path)
    kind, payload = _extract_json_container(
        data,
        json_key=json_key,
        path=path,
        allow_fallback_if_missing=True,
    )
    if kind == "trans_map":
        for raw_k, raw_v in payload.items():
            k = str(raw_k).strip()
            val = _normalize_newlines("" if raw_v is None else str(raw_v))
            if k:
                by_uid[k] = val
                by_key[k] = val
        return by_uid, by_key

    text_keys = (label, "text", "original", "source", "value", "translation", "target", "term")
    for idx, row in enumerate(payload, 1):
        val = _normalize_newlines(_first_present(row, text_keys, ""))
        if row.get("uid") is not None or row.get("id") is not None:
            uid = _row_uid(row, idx)
            by_uid[uid] = val
        raw_key = _first_present(row, ("key", "path"), "")
        if raw_key:
            by_key.setdefault(raw_key, val)
    return by_uid, by_key


def _context_row_summary(row: Row) -> Row:
    return {
        "uid": str(row.get("uid") or ""),
        "key": str(row.get("key") or ""),
        "speaker": str(row.get("speaker") or ""),
        "orig": str(row.get("original") or ""),
        "zh": str(row.get("translation") or ""),
    }


def enrich_patch_items(
    patch_items: list[Row],
    *,
    manifest: Row | None = None,
    input_entries: list[Row] | None = None,
    extra_lang_maps: list[tuple[str, tuple[dict[str, str], dict[str, str]]]] | None = None,
    context_window: int = 2,
    source_meta: Row | None = None,
) -> dict[str, Any]:
    """合并补丁与 manifest/语料上下文及额外语种原稿，返回结构化核真包 JSON 对象。"""
    manifest_entries: dict[str, Row] = dict((manifest or {}).get("entries") or {})
    id_to_uid, id_width = _build_id_to_uid_map(manifest) if manifest else ({}, 3)
    input_by_uid: dict[str, Row] = {}
    for entry in input_entries or []:
        input_by_uid[entry["uid"]] = entry

    # 构建同文件顺序上下文索引（优先采用 --input 的完整序列，并补齐仅在 manifest 中的条目）
    file_sequences: dict[str, list[Row]] = {}
    uid_location: dict[str, tuple[str, int]] = {}
    seen_ctx_uids: set[str] = set()

    def _append_ctx_entry(row: Row) -> None:
        uid = str(row["uid"])
        if uid in seen_ctx_uids:
            return
        seen_ctx_uids.add(uid)
        fname = str(row.get("file") or "")
        seq = file_sequences.setdefault(fname, [])
        uid_location[uid] = (fname, len(seq))
        seq.append(row)

    for entry in input_entries or []:
        uid = entry["uid"]
        m_meta = manifest_entries.get(uid) or {}
        merged_ctx = {
            "uid": uid,
            "key": entry.get("key") or str(m_meta.get("key") or uid),
            "file": entry.get("file") or str(m_meta.get("file") or ""),
            "speaker": str(m_meta.get("speaker_display") or m_meta.get("speaker") or entry.get("speaker") or ""),
            "original": entry.get("original") or _normalize_newlines(str(m_meta.get("original") or "")),
            "translation": entry.get("translation") if entry.get("translation") != "" else _normalize_newlines(str(m_meta.get("expected_zh") or "")),
        }
        _append_ctx_entry(merged_ctx)

    for uid, m_meta in manifest_entries.items():
        if uid in seen_ctx_uids:
            continue
        _append_ctx_entry({
            "uid": uid,
            "key": str(m_meta.get("key") or uid),
            "file": str(m_meta.get("file") or ""),
            "speaker": str(m_meta.get("speaker_display") or m_meta.get("speaker") or ""),
            "original": _normalize_newlines(str(m_meta.get("original") or "")),
            "translation": _normalize_newlines(str(m_meta.get("expected_zh") or "")),
        })

    extra_lang_maps = extra_lang_maps or []
    extra_langs = [label for label, _ in extra_lang_maps]
    enriched_items: list[Row] = []

    for idx, item in enumerate(patch_items, 1):
        warnings: list[str] = []

        raw_uid = item.get("uid")
        raw_id = item.get("id") if item.get("id") is not None else item.get("line_id")
        uid_from_uid = str(raw_uid).strip() if raw_uid is not None and str(raw_uid).strip() != "" else None
        uid_from_id: str | None = None
        if raw_id is not None and str(raw_id).strip() != "":
            ref = str(raw_id).strip()
            if ref.startswith("[") and ref.endswith("]"):
                ref = ref[1:-1].strip()
            if ref in id_to_uid:
                uid_from_id = id_to_uid[ref]
            elif ref.isdigit() and ref.zfill(id_width) in id_to_uid:
                uid_from_id = id_to_uid[ref.zfill(id_width)]
            elif ref in manifest_entries or ref in input_by_uid:
                uid_from_id = ref
            else:
                uid_from_id = ref

        if uid_from_uid and uid_from_id and uid_from_uid != uid_from_id:
            warnings.append(f"补丁第 {idx} 项的 uid ({uid_from_uid}) 与 id ({raw_id} -> {uid_from_id}) 不一致")
        uid = uid_from_uid or uid_from_id or ""
        if not uid:
            warnings.append(f"补丁第 {idx} 项缺少 uid/id 字段")

        m_meta = manifest_entries.get(uid)
        i_meta = input_by_uid.get(uid)
        if m_meta is None and i_meta is None:
            warnings.append(f"uid `{uid}` 未在 manifest 或 input 中找到")

        file_name = str((m_meta or {}).get("file") or (i_meta or {}).get("file") or "")
        key_name = str((m_meta or {}).get("key") or (i_meta or {}).get("key") or "")
        speaker = str(
            (m_meta or {}).get("speaker_display")
            or (m_meta or {}).get("speaker")
            or (i_meta or {}).get("speaker")
            or ""
        )
        locked_prefix = str((m_meta or {}).get("locked_prefix") or (i_meta or {}).get("locked_prefix") or "")
        orig = _normalize_newlines(
            str((m_meta or {}).get("original") or "") or str((i_meta or {}).get("original") or "")
        )

        ref_old: str | None = None
        ref_visible_old: str | None = None
        if m_meta is not None:
            ref_old = _normalize_newlines(str(m_meta.get("expected_zh") or ""))
            ref_visible_old = _normalize_newlines(
                str(m_meta["expected_visible_zh"]) if "expected_visible_zh" in m_meta else ref_old
            )
            if i_meta is not None:
                input_zh = _normalize_newlines(str(i_meta.get("translation") or ""))
                if input_zh != ref_old:
                    warnings.append(f"input 当前译文与 manifest expected_zh 不一致（input={input_zh!r} vs manifest={ref_old!r}）")
        elif i_meta is not None:
            ref_old = _normalize_newlines(str(i_meta.get("translation") or ""))
            ref_visible_old = ref_old

        patch_old = _normalize_newlines(item["old"]) if isinstance(item.get("old"), str) else None
        if patch_old is not None and ref_old is not None:
            if patch_old != ref_old and patch_old != ref_visible_old:
                warnings.append(
                    f"old 漂移：补丁 old={patch_old!r} 与源旧值（full={ref_old!r} / visible={ref_visible_old!r}）不一致"
                )
        old_val = ref_old if ref_old is not None else (patch_old or "")

        if "new" not in item or not isinstance(item.get("new"), str):
            warnings.append("补丁条目缺少字符串字段 new")
            new_val = ""
        else:
            raw_new = _normalize_newlines(item["new"])
            if locked_prefix and is_tampered_locked_prefix(raw_new, locked_prefix):
                warnings.append(f"new 开头疑似篡改锁定前缀（期望 {locked_prefix!r}）")
            new_val = raw_new

        reason = str(item.get("reason") or "").strip()

        extra_orig: dict[str, str] = {}
        for label, (by_uid, by_key) in extra_lang_maps:
            if uid and uid in by_uid:
                extra_orig[label] = by_uid[uid]
            elif key_name and key_name in by_key:
                extra_orig[label] = by_key[key_name]
            else:
                warnings.append(f"extra-lang `{label}` 中未找到 uid={uid}")

        ctx_before: list[Row] = []
        ctx_after: list[Row] = []
        if context_window > 0 and uid in uid_location:
            ctx_file, pos = uid_location[uid]
            seq = file_sequences[ctx_file]
            start = max(0, pos - context_window)
            end = min(len(seq), pos + 1 + context_window)
            ctx_before = [_context_row_summary(r) for r in seq[start:pos]]
            ctx_after = [_context_row_summary(r) for r in seq[pos + 1 : end]]

        enriched_entry: Row = {
            "uid": uid,
            "file": file_name,
            "key": key_name,
            "speaker": speaker,
            "locked_prefix": locked_prefix,
            "orig": orig,
            "extra_orig": extra_orig,
            "old": old_val,
            "new": new_val,
            "reason": reason,
            "context_before": ctx_before,
            "context_after": ctx_after,
            "warnings": warnings,
        }
        for meta_key in PATCH_PROVENANCE_FIELDS:
            if meta_key in item:
                enriched_entry[meta_key] = item[meta_key]
        enriched_items.append(enriched_entry)

    result: dict[str, Any] = {
        "schema_version": 1,
        "patch_count": len(enriched_items),
        "extra_langs": extra_langs,
    }
    if source_meta:
        for meta_key in PATCH_PROVENANCE_FIELDS:
            if meta_key in source_meta:
                result[meta_key] = source_meta[meta_key]
    result["items"] = enriched_items
    return result


def _is_blind_zh_source(obj: Row) -> bool:
    origin = obj.get("origin")
    return obj.get("blind_zh") is True or (isinstance(origin, str) and origin.strip().lower() == "blind_zh")


def render_enriched_patch_markdown(payload: dict[str, Any]) -> str:
    items = payload.get("items") or []
    extra_langs = payload.get("extra_langs") or []
    warn_total = sum(len(it.get("warnings") or []) for it in items)
    top_blind = _is_blind_zh_source(payload)
    any_blind = top_blind or any(_is_blind_zh_source(it) for it in items)
    lines: list[str] = [
        "# 补丁双语核真包",
        "",
        f"- 补丁条数：{len(items)}",
        f"- 附加原生语种：{', '.join(extra_langs) if extra_langs else '无'}",
        f"- 风险提示总数：{warn_total}",
    ]
    if any_blind:
        lines.append(
            "- 来源溯源：含纯中文盲读候选（`blind_zh`）；完成双语/原语核真裁决后，"
            "须在最终补丁显式标注 `\"bilingual_verified\": true` 再执行 `render_script.py apply --patch`"
        )
    lines.append("")
    if not items:
        lines.append("本次补丁为空，无待核真条目。")
        return "\n".join(lines) + "\n"

    for idx, it in enumerate(items, 1):
        uid = it.get("uid") or ""
        loc = f"`{it.get('file') or ''}` / `{it.get('key') or ''}`"
        lines.append(f"## {idx}. uid=`{uid}` · {loc}")
        lines.append("")
        meta_bits: list[str] = []
        if it.get("speaker"):
            meta_bits.append(f"发言人：{it['speaker']}")
        if it.get("locked_prefix"):
            meta_bits.append(f"锁定前缀：`{it['locked_prefix']}`")
        if meta_bits:
            lines.append("- " + " | ".join(meta_bits))
        for w in it.get("warnings") or []:
            lines.append(f"- **警告**：{w}")

        ctx_before = it.get("context_before") or []
        if ctx_before:
            lines.append("- **上文**：")
            for ctx in ctx_before:
                sp = f"{ctx['speaker']}：" if ctx.get("speaker") else ""
                lines.append(f"  - `[{ctx['uid']}]` {sp}{ctx['orig']} => {ctx['zh']}")

        lines.append("- **原文（主源）**：")
        lines.extend(_quote_md_block(str(it.get("orig") or "")))
        for lang, text in (it.get("extra_orig") or {}).items():
            lines.append(f"- **原文（{lang}）**：")
            lines.extend(_quote_md_block(str(text)))
        lines.append("- **旧译**：")
        lines.extend(_quote_md_block(str(it.get("old") or "")))
        lines.append("- **建议新译**：")
        lines.extend(_quote_md_block(str(it.get("new") or "")))
        if it.get("reason"):
            lines.append(f"- **修改理由**：{it['reason']}")

        ctx_after = it.get("context_after") or []
        if ctx_after:
            lines.append("- **下文**：")
            for ctx in ctx_after:
                sp = f"{ctx['speaker']}：" if ctx.get("speaker") else ""
                lines.append(f"  - `[{ctx['uid']}]` {sp}{ctx['orig']} => {ctx['zh']}")
        lines.append("")

    return "\n".join(lines).rstrip("\n") + "\n"


def cmd_enrich_patch(args: argparse.Namespace) -> int:
    if args.context_window < 0:
        print("错误：--context-window 不能为负数。", file=sys.stderr)
        return 1

    try:
        patch_items, source_meta = _load_patch_raw_with_meta(args.patch)
        manifest: Row | None = None
        if args.manifest is not None:
            manifest = packs.load_json(args.manifest)
            if not isinstance(manifest, dict) or not isinstance(manifest.get("entries"), dict):
                raise ValueError(f"无效的 manifest 格式：{args.manifest}")
        input_entries: list[Row] = []
        if args.input:
            input_entries = _load_entries_from_strings(
                args.input,
                files_path=args.files,
                json_key=args.json_key,
            )
        extra_specs = _parse_extra_lang_specs(args.extra_lang)
        extra_lang_maps = [
            (label, _load_extra_lang_map(label, path, json_key=args.json_key))
            for label, path in extra_specs
        ]
    except (OSError, ValueError) as exc:
        print(f"错误：{exc}", file=sys.stderr)
        return 1

    enriched = enrich_patch_items(
        patch_items,
        manifest=manifest,
        input_entries=input_entries,
        extra_lang_maps=extra_lang_maps,
        context_window=args.context_window,
        source_meta=source_meta,
    )
    _write_json_atomic(args.out, enriched)
    if args.render_md is not None:
        _write_text_lf(args.render_md, render_enriched_patch_markdown(enriched))

    warn_count = sum(len(it["warnings"]) for it in enriched["items"])
    extra_md = f"\n  核真 Markdown：{args.render_md}" if args.render_md else ""
    print(
        f"补丁核真富化完成：共 {enriched['patch_count']} 条，附加语种 {len(enriched['extra_langs'])} 个，风险提示 {warn_count} 条\n"
        f"  输出 JSON：{args.out}{extra_md}"
    )
    return 0


def _ensure_utf8_stdio() -> None:
    for stream in (sys.stdout, sys.stderr):
        reconf = getattr(stream, "reconfigure", None)
        if callable(reconf):
            try:
                reconf(encoding="utf-8", errors="replace")
            except Exception:
                pass


def main(argv: list[str] | None = None) -> int:
    _ensure_utf8_stdio()
    parser = argparse.ArgumentParser(description="纯中文剧本导出（clean/legacy）、补丁核真富化（enrich-patch）与旧值断言回写（script/patch）工具。")
    sub = parser.add_subparsers(dest="command", required=True)

    p_exp = sub.add_parser("export", help="将译文导出为纯中文剧本 Markdown 与旧值 manifest。")
    p_exp.add_argument("--packs-dir", type=Path, default=None, help="模式 A：切包目录")
    p_exp.add_argument("--trans-dir", type=Path, default=None, help="模式 A：译文输出目录")
    p_exp.add_argument("--allow-partial", action="store_true", help="模式 A 允许只导出已完成包")
    p_exp.add_argument("--strings", nargs="+", default=None, help="模式 B：ParaTranz JSON、扁平列表、容器对象（results/items/strings/units/entries/terms）或 {uid: zh} 字典")
    p_exp.add_argument("--source-strings", nargs="+", default=None, help="模式 B 可选：配合 {uid: zh} 补充原文与元数据")
    p_exp.add_argument("--json-key", default=None, help="模式 B 可选：显式指定 JSON 顶层容器键名（如 units / entries / terms / custom）")
    p_exp.add_argument("--files", type=Path, default=None, help="模式 B 可选：ParaTranz files.json")
    p_exp.add_argument("--file-filter", default="", help="可选：只导出文件名匹配的条目")
    p_exp.add_argument("--key-filter", default="", help="可选：只导出 key 匹配的条目")
    p_exp.add_argument("--group-key-regex", default="", help="可选：逻辑分组正则（传 'none' 关闭分组标题）")
    p_exp.add_argument("--include-source", action="store_true", help="在每条中文上方附带 `> EN:` 原文参考行（默认关闭，纯中文顺读）")
    p_exp.add_argument("--max-items-per-file", type=int, default=0, help="按条数拆分章节文件（0 表示单文件）")
    p_exp.add_argument("--format", choices=["clean", "legacy"], default="clean", help="导出格式：clean（默认 v2 干净剧本）或 legacy（v1 兼容格式）")
    p_exp.add_argument("--profile", choices=["general", "ink"], default="general", help="结构分析档位：general（默认通用）或 ink（Ink AST 分支与拼接）")
    p_exp.add_argument("--speaker-map", action="append", type=Path, default=None, help="可选：角色名映射 JSON（可重复传入；支持简单字典、voices 列表及 speakers/choice_speakers 对象）")
    p_exp.add_argument("--tone-map", type=Path, default=None, help="可选：情绪映射 JSON（映射为空串 '' 表示隐藏该情绪）")
    p_exp.add_argument("--no-tone", action="store_true", help="一键隐藏全部情绪标注")
    p_exp.add_argument("--lock-prefix-regex", default="", help="可选：匹配开头需剥离保护的路由/选项前缀正则")
    p_exp.add_argument("--out", required=True, type=Path, help="输出 .md 文件路径（分章模式下为输出目录）")
    p_exp.add_argument("--manifest", type=Path, default=None, help="可选：自定义 manifest.json 输出路径")

    p_app = sub.add_parser("apply", help="依据 manifest 旧值断言，将编辑后的中文剧本或 AI 稀疏补丁回写到目标译文。")
    p_app.add_argument("--script", type=Path, default=None, help="编辑后的剧本 .md 文件或章节目录（与 --patch 互斥）")
    p_app.add_argument("--patch", type=Path, default=None, help="AI 稀疏修订补丁 JSON 文件（与 --script 互斥）")
    p_app.add_argument("--manifest", required=True, type=Path, help="export 生成的 manifest.json")
    p_app.add_argument("--target", required=True, type=Path, help="目标译文文件（strings.json）或 pack_*_out.json 目录")
    p_app.add_argument("--json-key", default=None, help="可选：当 --target 为单文件自定义容器 JSON 时显式指定顶层容器键名")
    p_app.add_argument("--out", type=Path, default=None, help="安全输出路径/目录（默认不覆盖 --target）")
    p_app.add_argument("--in-place", action="store_true", help="显式允许原地覆写 --target")
    p_app.add_argument("--dry-run", action="store_true", help="仅预演统计与差异，不修改目标")
    p_app.add_argument("--force", action="store_true", help="目标值已偏离 manifest 时强制覆盖并记录告警")
    p_app.add_argument("--allow-dup-fork", action="store_true", help="允许同一 dup_of 主单元在本次回写中被改成不同译文")
    p_app.add_argument("--propagate-dups", action="store_true", help="主条目改动时自动同步传播至同 manifest 内存在于目标中的未改 dup_of 子条目")
    p_app.add_argument("--render-review", type=Path, default=None, help="可选：导出本次实际改动条目的轻量双语复核 Markdown 卡片")
    p_app.add_argument("--revisions-out", type=Path, default=None, help="可选：自定义 revisions_applied.json 路径")

    p_enr = sub.add_parser("enrich-patch", help="将稀疏补丁与 manifest/源语料、额外原生语种及同文件前后上下文合并为核真包。")
    p_enr.add_argument("--patch", required=True, type=Path, help="AI/人工稀疏修订补丁 JSON 文件")
    p_enr.add_argument("--manifest", type=Path, default=None, help="可选：export 生成的 manifest.json（补齐 orig/old/file/key/speaker/locked_prefix 与顺序）")
    p_enr.add_argument("--input", nargs="+", default=None, help="可选：源语料 JSON（可配合 --manifest 或单独提供以补齐 orig 与前后上下文）")
    p_enr.add_argument("--files", type=Path, default=None, help="可选：ParaTranz files.json（配合 --input 解析文件名）")
    p_enr.add_argument("--json-key", default=None, help="可选：显式指定 --input 或 --extra-lang JSON 的顶层容器键名")
    p_enr.add_argument("--extra-lang", action="append", default=None, help="可选（可重复）：额外原生语种原稿映射，格式 label=path（如 fr=fr.json 或 ru=ru.tsv）")
    p_enr.add_argument("--context-window", type=int, default=2, help="取同文件前后各 N 条原文+译文作上下文（默认 2，0 关闭）")
    p_enr.add_argument("--out", required=True, type=Path, help="结构化核真包 JSON 输出路径")
    p_enr.add_argument("--render-md", type=Path, default=None, help="可选：同步输出便于人工/模型双语核真的 Markdown 核真包")

    args = parser.parse_args(argv)
    if args.command == "export":
        return cmd_export(args)
    if args.command == "enrich-patch":
        return cmd_enrich_patch(args)
    return cmd_apply(args)


if __name__ == "__main__":
    raise SystemExit(main())
