#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""分层抽样已校对成品，生成“喂给 AI 提炼风格指南”的提示词包。

纯 Python 3 标准库，零外部依赖，兼容 ParaTranz 导出的 strings_all.json / 分页 s*.json / files.json / terms.json。
"""

from __future__ import annotations

import argparse
import datetime
import glob
import hashlib
import json
import math
import re
import sys
from collections import defaultdict
from pathlib import Path
from typing import Any

WORD_RE = re.compile(r"[A-Za-z0-9]+(?:['’-][A-Za-z0-9]+)*")
DOUBLE_ANGLE_RE = re.compile(r"<<[^>\r\n]{1,120}>>")
NAMED_PCT_RE = re.compile(r"%[A-Za-z_][A-Za-z0-9_]{1,48}%")
BRACE_VAR_RE = re.compile(r"\{[^{}\r\n]{1,64}\}")
PRINTF_VAR_RE = re.compile(r"(?<!\d)%(?:\d+\$)?[-+#0]*\d*(?:\.\d+)?[hlL]?[diuoxXfFeEgGcsp](?![A-Za-z0-9_%])")
ANGLE_TAG_RE = re.compile(r"</?[A-Za-z][A-Za-z0-9_=-]*(?:[^>\r\n]{0,80})?/?>")
BRACKET_TAG_RE = re.compile(r"\[/?[A-Za-z][A-Za-z0-9_=-]*(?:[^\]\r\n]{0,64})?/?\]")
SLASH_SPAN_RE = re.compile(r"(?<![A-Za-z0-9_:/])/[^/\r\n]{1,48}/(?![A-Za-z0-9_/])")
STAR_SPAN_RE = re.compile(r"(?<!\*)\*[^*\r\n]{1,64}\*(?!\*)")
HASH_LINK_RE = re.compile(r"(?:^|\s)#[A-Za-z\u4e00-\u9fff][A-Za-z0-9_\u4e00-\u9fff]*")

GENRE_PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    ("事件/剧情叙事", re.compile(r"(?i)(event|story|quest|dialog|dialogue|scene|chapter|script|narrative|subtitle)")),
    ("UI/工具提示/教程", re.compile(r"(?i)(ui|hud|menu|tooltip|tutorial|interface|achievement|popup|airlocalization|button)")),
    ("法典/百科/词典", re.compile(r"(?i)(codex|glossary|dictionary|lore|journal|encyclopedia|wiki|texttemplate)")),
]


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
            matches = sorted((Path(m) for m in glob.glob(raw)), key=natural_sort_key)
            for m in matches:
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
                if skip_meta_in_dir and child.name.lower() in ("files.json", "project.json") or (
                    skip_meta_in_dir and child.name.lower().startswith("terms")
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
    """加载一个或多个 ParaTranz 词条 JSON，并按 id（或 key+原文）去重保序。"""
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
    raw = unwrap_items(load_json(files_path))
    mapping: dict[int, str] = {}
    for row in raw:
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


def length_bucket(words: int) -> str:
    if words <= 15:
        return "short"
    if words <= 60:
        return "medium"
    return "long"


def load_terms(raw_paths: list[str]) -> list[dict[str, Any]]:
    if not raw_paths:
        return []
    paths = expand_input_paths(raw_paths, skip_meta_in_dir=False)
    terms: list[dict[str, Any]] = []
    for p in paths:
        terms.extend(unwrap_items(load_json(p)))
    return terms


def allocate_file_quotas(file_counts: dict[str, int], total_quota: int) -> dict[str, int]:
    """按候选条数的平方根加权分配各文件配额，避免体量悬殊的小文件吃掉近半名额。"""
    if not file_counts or total_quota <= 0:
        return {}
    files = sorted(file_counts.keys())
    weights = {fn: math.sqrt(max(1, file_counts[fn])) for fn in files}
    weight_sum = sum(weights.values())

    quotas: dict[str, int] = {}
    remainders: list[tuple[float, str]] = []
    for fn in files:
        exact = (weights[fn] / weight_sum) * total_quota
        base = min(file_counts[fn], int(math.floor(exact)))
        # 只要样本总数够分，每个有候选的文件至少保留 1 条代表样本
        if base == 0 and total_quota >= len(files) and file_counts[fn] > 0:
            base = 1
        quotas[fn] = base
        remainders.append((exact - base, fn))

    # 若因保底导致超额，按权重最小但配额 >1 的回退，否则按权重最小裁剪
    while sum(quotas.values()) > total_quota:
        reducible = [fn for fn in files if quotas[fn] > 1]
        pool = reducible if reducible else [fn for fn in files if quotas[fn] > 0]
        if not pool:
            break
        victim = min(pool, key=lambda fn: (weights[fn], fn))
        quotas[victim] -= 1

    # 将剩余配额分给小数余量最大且尚未达到上限的文件
    remainders.sort(key=lambda x: (-x[0], x[1]))
    while sum(quotas.values()) < total_quota:
        progressed = False
        for _, fn in remainders:
            if sum(quotas.values()) >= total_quota:
                break
            if quotas[fn] < file_counts[fn]:
                quotas[fn] += 1
                progressed = True
        if not progressed:
            break
    return quotas


def spread_rows(rows: list[dict[str, Any]], target_count: int) -> list[dict[str, Any]]:
    """确定性等距展开，确保覆盖文件前/中/后段而非挤在开头。"""
    n = len(rows)
    if n <= 1 or target_count <= 0:
        return list(rows)
    step = max(1, n // min(n, max(1, target_count)))
    spread = rows[::step]
    seen_ids = {id(x) for x in spread}
    for x in rows:
        if id(x) not in seen_ids:
            spread.append(x)
    return spread


def stratified_sample(
    candidates: list[dict[str, Any]],
    max_samples: int,
    max_words: int,
) -> list[dict[str, Any]]:
    """按“长度档 × 文件平方根权重”分层抽样，兼顾不同长度与不同体量文件。"""
    buckets: dict[str, dict[str, list[dict[str, Any]]]] = {
        "short": defaultdict(list),
        "medium": defaultdict(list),
        "long": defaultdict(list),
    }
    for row in candidates:
        b = length_bucket(row["_words"])
        buckets[b][row["_file"]].append(row)

    # 目标长度配额比例：short 25% / medium 45% / long 30%
    short_q = max(1, int(round(max_samples * 0.25))) if max_samples >= 3 else max_samples
    medium_q = max(1, int(round(max_samples * 0.45))) if max_samples >= 3 else 0
    long_q = max(0, max_samples - short_q - medium_q)
    bucket_quotas = {"short": short_q, "medium": medium_q, "long": long_q}

    selected: list[dict[str, Any]] = []
    selected_ids: set[int] = set()
    used_words = 0

    # 为每个长度桶按文件平方根权重构造优先队列 + 备选队列
    bucket_overflow: dict[str, list[dict[str, Any]]] = {"short": [], "medium": [], "long": []}

    for b in ("short", "medium", "long"):
        file_rows = buckets[b]
        if not file_rows:
            continue
        file_counts = {fn: len(rs) for fn, rs in file_rows.items()}
        f_quotas = allocate_file_quotas(file_counts, bucket_quotas[b])
        per_file_spread = {
            fn: spread_rows(file_rows[fn], max(1, f_quotas.get(fn, 1)))
            for fn in sorted(file_rows.keys())
        }

        taken_per_file: dict[str, int] = defaultdict(int)
        # 轮询各文件直到满足各自配额（避免单一文件全部堆在一起）
        bucket_taken = 0
        while bucket_taken < bucket_quotas[b] and len(selected) < max_samples:
            progressed = False
            for fn in sorted(per_file_spread.keys()):
                if bucket_taken >= bucket_quotas[b] or len(selected) >= max_samples:
                    break
                if taken_per_file[fn] >= f_quotas.get(fn, 0):
                    continue
                arr = per_file_spread[fn]
                picked_row = None
                for cand in arr:
                    if id(cand) in selected_ids:
                        continue
                    if used_words + cand["_words"] > max_words and selected:
                        continue
                    picked_row = cand
                    break
                if picked_row is not None:
                    selected.append(picked_row)
                    selected_ids.add(id(picked_row))
                    used_words += picked_row["_words"]
                    taken_per_file[fn] += 1
                    bucket_taken += 1
                    progressed = True
            if not progressed:
                break

        # 收集同桶剩余候选用作兜底补齐
        for fn in sorted(per_file_spread.keys()):
            for cand in per_file_spread[fn]:
                if id(cand) not in selected_ids:
                    bucket_overflow[b].append(cand)

    # 若因某档不足或词数限制未凑满，则从剩余队列补齐
    if len(selected) < max_samples:
        for b in ("medium", "long", "short"):
            for row in bucket_overflow[b]:
                if len(selected) >= max_samples:
                    break
                if id(row) in selected_ids:
                    continue
                if used_words + row["_words"] > max_words and selected:
                    continue
                selected.append(row)
                selected_ids.add(id(row))
                used_words += row["_words"]

    return selected


def detect_sample_profile(samples: list[dict[str, Any]]) -> tuple[list[str], list[str]]:
    """识别实际抽样覆盖的文体与格式标记，避免提示词要求归纳样本中根本不存在的类型。"""
    genres: list[str] = []
    file_names = {s["_file"] for s in samples}
    for label, pat in GENRE_PATTERNS:
        if any(pat.search(fn) for fn in file_names):
            genres.append(label)

    has_dialogue = any(
        re.search(r"(?:^|\s)['\"“][^'\"”\n]{3,}['\"”]", str(s.get("original") or ""))
        for s in samples
    )
    has_choices = any(
        re.search(r"(?i)(choice|option|btn|button)", str(s.get("key") or ""))
        for s in samples
    )
    if has_dialogue and "人物对白" not in genres:
        genres.append("人物对白")
    if has_choices and "分支选项" not in genres:
        genres.append("分支选项")
    if not genres:
        genres.append("通用游戏文本")

    joined = "\n".join(str(s.get("original") or "") for s in samples)
    marks_found: list[str] = []
    if BRACE_VAR_RE.search(joined):
        marks_found.append("`{0}`/`{var}` 花括号变量")
    if NAMED_PCT_RE.search(joined):
        marks_found.append("`%var%` 命名变量")
    if PRINTF_VAR_RE.search(NAMED_PCT_RE.sub(" ", joined)):
        marks_found.append("`%s`/`%d` 格式化占位符")
    if DOUBLE_ANGLE_RE.search(joined):
        marks_found.append("`<<...>>` 双尖括号指令")
    if ANGLE_TAG_RE.search(DOUBLE_ANGLE_RE.sub(" ", joined)):
        marks_found.append("`<tag>`/`<br>` 富文本标签")
    if BRACKET_TAG_RE.search(joined):
        marks_found.append("`[tag]` 方括号标记")
    if SLASH_SPAN_RE.search(joined):
        marks_found.append("`/.../` 斜杠包裹格式")
    if STAR_SPAN_RE.search(joined):
        marks_found.append("`*...*` 星号强调")
    if HASH_LINK_RE.search(joined):
        marks_found.append("`#词条` 链接标记")
    if any("\n" in str(s.get("original") or "") for s in samples):
        marks_found.append("段落换行（`\\n` / 空行）")

    return genres, marks_found


def render_prompt(
    samples: list[dict[str, Any]],
    total_reviewed: int,
    dedup_dropped: int,
    terms: list[dict[str, Any]],
    min_stage: int,
    *,
    is_fallback: bool = False,
    requested_min_stage: int | None = None,
) -> str:
    by_bucket: dict[str, int] = defaultdict(int)
    by_file: dict[str, int] = defaultdict(int)
    total_words = 0
    for s in samples:
        by_bucket[length_bucket(s["_words"])] += 1
        by_file[s["_file"]] += 1
        total_words += s["_words"]

    covered_genres, covered_marks = detect_sample_profile(samples)
    genres_str = "、".join(covered_genres)
    marks_str = "、".join(covered_marks) if covered_marks else "（本批样本未出现明显代码变量/富文本标签，只需明确段落换行与标点保位原则）"

    lines: list[str] = [
        "# 任务：从既有译文样本中反向提炼《本地化风格指南》" if is_fallback else "# 任务：从既有精校中英对照成品中反向提炼《本地化风格指南》",
        "",
    ]
    if is_fallback:
        req = requested_min_stage if requested_min_stage is not None else min_stage
        lines.extend([
            f"> **现状采样（非已核准终稿）**：项目无 `stage >= {req}` 已核准样本，本次按 `--fallback-stage {min_stage}` 采样现役译文，仅用于反推既有定译与漂移，不作绝对正误金标准。",
            "",
            f"你是一名资深游戏本地化总校。下面提供的是本项目现役译文（`stage >= {min_stage}`，**非已核准终稿**）的分层抽样中英对照样本（共 {len(samples)} 条，约 {total_words} 英文词，"
            f"抽取自 {total_reviewed} 条去重后候选条目"
            + (f"，抽样前已自动去重 {dedup_dropped} 条重复原文" if dedup_dropped else "")
            + "）。",
            "",
        ])
    else:
        lines.extend([
            "你是一名资深游戏本地化总校。下面提供的是本项目已人工精校通过（`stage >= "
            f"{min_stage}`）的分层抽样中英对照成品（共 {len(samples)} 条，约 {total_words} 英文词，"
            f"抽取自 {total_reviewed} 条去重后候选已校对条目"
            + (f"，抽样前已自动去重 {dedup_dropped} 条重复原文" if dedup_dropped else "")
            + "）。",
            "",
        ])
    lines.extend([
        "## 你的输出目标",
        "请深度分析这些对照样本，提炼出一份**简练、可直接作为后续 AI 翻译/试校系统指令（System Prompt / Gem）的《本地化风格指南》**（建议总字数控制在 1200–2500 中文字以内），包含以下六个部分：",
        "",
        f"1. **整体文风与已覆盖体裁分层**：仅基于下方样本实际覆盖的文体（本次覆盖：{genres_str}）总结语气、书面度、句式节奏与选词习惯；**本次样本未覆盖的文体请明确标注「本次样本未覆盖，需另行补充」，严禁臆造或越界翻查未提供的外部文件**。",
        "2. **高频避坑与反翻译腔清单**：总结已有精校稿是如何拆解英文长难句、规避“的字链/被动腔/欧化连接词”的，给出 5–10 条具体“不要这样译 → 应该这样译”的对比规则（若左侧反例为示范改写而非项目原译，须显式注明）。",
        "3. **人称、称谓与语气规律**：观察主角/旁白/NPC 的人称保留与省略、常用称谓、敬语和感叹词，归纳使用“您”的门槛。若有可比样本，对照不同情绪下的口吻变化，说明原文的语域差异与方言特征如何保留。",
        "4. **标点、数字与排版规范**：全半角标点习惯、引号/破折号/省略号用法及数字保留习惯；观察按钮和选项是否带句尾“了”及标点。",
        f"5. **格式标签与占位符铁律**：围绕下方样本实际出现的标记（本次检出：{marks_str}），总结必须原样保位或保持成对边界的硬规则；观察占位符、标签与中文之间及相邻变量之间的空格处理；样本未出现的标记类型不要凭空编造。",
        "6. **精选锚点范例（Few-shot）**：仅从下方样本中挑选 **6–8 条最具代表性的“原文 → 精校译文”对照**（附样本编号或 ID），供后续翻译/试校模型直接模仿。",
        "",
        "## 重要边界说明（防泄露与防编造）",
        "- 上述观察只以本批样本为据；证据不足时注明未覆盖或无法判断，不预设项目偏好。",
        f"- 本项目已有独立术语表（本次加载 {len(terms)} 条），后续切批时脚本会自动按每批原文动态注入命中的术语；**因此你在风格指南中无需穷举专有名词表**，只需总结专有名词的衔接、格式包裹与复数/称谓习惯即可。",
        "- **严格盲测隔离**：只根据下方真实样本归纳；指南一旦定稿即锁定，后续试校阶段**不得回看待校目标再去反改指南**，以确保试校结果真实可信。",
        "- 如发现某些样本存在疑似旧稿遗留瑕疵或前后不一致，请在文末单列「待主校确认的疑似不一致点」，切勿将偶发旧稿瑕疵上升为删除规则。",
        "",
        "---",
        "",
        "## 抽样分布摘要",
        f"- 长度分布：短句（≤15词）{by_bucket['short']} 条 / 中段（16–60词）{by_bucket['medium']} 条 / 长段（>60词）{by_bucket['long']} 条",
        f"- 已覆盖文体特征：{genres_str}",
        f"- 已检出格式标记：{marks_str}",
        "- 文件来源：" + "、".join(f"`{k}` ({v}条)" for k, v in sorted(by_file.items())),
        "",
    ])

    if terms:
        lines.append("## 术语表结构样例（仅展示前 8 条，全量由脚本动态注入）")
        for t in terms[:8]:
            term_en = str(t.get("term", "")).strip()
            term_zh = str(t.get("translation", "")).strip()
            note = str(t.get("note", "") or "").strip()
            suffix = f"（注：{note}）" if note else ""
            lines.append(f"- `{term_en}` → {term_zh}{suffix}")
        lines.append("")

    lines.append("---")
    lines.append("")
    lines.append("## 精校对照样本")
    lines.append("")

    for idx, s in enumerate(samples, 1):
        ctx = str(s.get("context") or "").strip()
        ctx_part = f" | context: {ctx}" if ctx else ""
        id_part = f"id: `{s.get('id')}` | " if s.get("id") is not None else ""
        lines.append(f"### 样本 {idx:02d}（`{s['_file']}` | {id_part}key: `{s.get('key', '')}` | {s['_words']} 词{ctx_part}）")
        lines.append("**原文：**")
        lines.append("```text")
        lines.append(str(s.get("original", "")))
        lines.append("```")
        lines.append("**精校译文：**")
        lines.append("```text")
        lines.append(str(s.get("translation", "")))
        lines.append("```")
        lines.append("")

    return "\n".join(lines)


def _ensure_utf8_stdio() -> None:
    for stream in (sys.stdout, sys.stderr):
        reconf = getattr(stream, "reconfigure", None)
        if callable(reconf):
            try:
                reconf(encoding="utf-8", errors="replace")
            except Exception:
                pass


def main() -> int:
    _ensure_utf8_stdio()
    parser = argparse.ArgumentParser(description="从 ParaTranz 已校对成品分层抽样，生成风格指南提炼提示词包。")
    parser.add_argument(
        "--strings",
        required=True,
        nargs="+",
        help="一个或多个 ParaTranz 词条 JSON（支持分页 s*.json 通配符或目录）",
    )
    parser.add_argument("--files", type=Path, default=None, help="可选：ParaTranz 文件列表 JSON（files.json），用于将 fileId 映射为文件名")
    parser.add_argument("--terms", nargs="*", default=[], help="可选：一个或多个 ParaTranz 术语分页 JSON（支持通配符）")
    parser.add_argument("--min-stage", type=int, default=5, help="认定为“人工已校成品”的最低 stage（默认 5）")
    parser.add_argument("--fallback-stage", type=int, default=None, help="可选：当无 stage >= --min-stage 样本时回退至此 stage 做现状采样（会标注非已核准终稿）")
    parser.add_argument("--file-filter", default="", help="可选：只从文件名包含此子串/正则的文件中抽样")
    parser.add_argument("--max-samples", type=int, default=60, help="最多抽样条数（默认 60）")
    parser.add_argument("--max-words", type=int, default=10000, help="抽样总英文词数上限（默认 10000）")
    parser.add_argument("--no-dedup", action="store_true", help="关闭抽样前的重复原文自动去重（默认开启去重）")
    parser.add_argument("--out", required=True, type=Path, help="输出的 Markdown 提示词文件路径")
    args = parser.parse_args()

    string_paths = expand_input_paths(args.strings)
    raw_items = load_strings_multi(string_paths)
    file_map = build_file_map(args.files)
    terms = load_terms(args.terms) if args.terms else []
    file_re = re.compile(args.file_filter, re.IGNORECASE) if args.file_filter else None

    def _collect_candidates(threshold_stage: int) -> tuple[list[dict[str, Any]], int]:
        collected: list[dict[str, Any]] = []
        seen_origs: set[str] = set()
        dropped = 0
        for item in raw_items:
            try:
                stage = int(item.get("stage", 0) or 0)
            except (TypeError, ValueError):
                stage = 0
            if stage < threshold_stage:
                continue
            orig = str(item.get("original") or "").strip()
            trans = str(item.get("translation") or "").strip()
            if not orig or not trans or orig == trans:
                continue
            fname = resolve_file_name(item, file_map)
            if file_re and not file_re.search(fname):
                continue
            w = word_count(orig)
            if w == 0:
                continue
            if not args.no_dedup:
                norm_orig = re.sub(r"\s+", " ", orig)
                if norm_orig in seen_origs:
                    dropped += 1
                    continue
                seen_origs.add(norm_orig)
            row = dict(item)
            row["_file"] = fname
            row["_words"] = w
            collected.append(row)
        return collected, dropped

    effective_stage = args.min_stage
    is_fallback = False
    candidates, dedup_dropped = _collect_candidates(args.min_stage)
    if not candidates and args.fallback_stage is not None and args.fallback_stage < args.min_stage:
        if args.fallback_stage < 0:
            print("错误：--fallback-stage 不能为负数。", file=sys.stderr)
            return 1
        effective_stage = args.fallback_stage
        is_fallback = True
        candidates, dedup_dropped = _collect_candidates(effective_stage)
        print(
            f"提示：未找到 stage >= {args.min_stage} 的已核准样本，已回退至 --fallback-stage {effective_stage} "
            "执行现状采样（非已核准终稿，仅用于反推既有定译与漂移）。",
            file=sys.stderr,
        )

    if not candidates:
        hint = (
            "（提示：低 stage 众包项目可显式加 --fallback-stage 1 进行现状采样，仅用于反推既有定译与漂移）"
            if args.fallback_stage is None
            else ""
        )
        print(f"错误：未找到满足 stage >= {effective_stage} 且中英非空不同的样本。{hint}", file=sys.stderr)
        return 1

    samples = stratified_sample(candidates, max_samples=args.max_samples, max_words=args.max_words)
    prompt_md = render_prompt(
        samples,
        total_reviewed=len(candidates),
        dedup_dropped=dedup_dropped,
        terms=terms,
        min_stage=effective_stage,
        is_fallback=is_fallback,
        requested_min_stage=args.min_stage,
    )

    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(prompt_md, encoding="utf-8")

    # 写出配套只读抽样清单（供 qa_check.py --audit-guide 核验指南是否越界引用样本外 ID）
    covered_genres, covered_marks = detect_sample_profile(samples)
    by_file_counts: dict[str, int] = defaultdict(int)
    for s in samples:
        by_file_counts[s["_file"]] += 1
    meta_path = args.out.with_suffix(".meta.json")
    meta_payload = {
        "schema_version": 1,
        "created_at_utc": datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "samples_file": args.out.name,
        "samples_sha256": hashlib.sha256(prompt_md.encode("utf-8")).hexdigest(),
        "min_stage": effective_stage,
        "requested_min_stage": args.min_stage,
        "is_fallback_sample": is_fallback,
        "file_filter": args.file_filter,
        "sample_count": len(samples),
        "sample_ids": [str(s["id"]) for s in samples if s.get("id") is not None],
        "sample_keys": [str(s.get("key") or "") for s in samples],
        "files": dict(sorted(by_file_counts.items())),
        "covered_genres": covered_genres,
        "covered_marks": covered_marks,
    }
    meta_path.write_text(json.dumps(meta_payload, ensure_ascii=False, indent=2), encoding="utf-8")

    total_words = sum(s["_words"] for s in samples)
    est_tokens = int(total_words * 1.35 + len(prompt_md) * 0.55)
    print(
        f"已生成风格提炼提示词包：{args.out}（抽样清单：{meta_path}）\n"
        f"  输入文件数：{len(string_paths)} | 去重后候选已校对条目：{len(candidates)}（去重跳过 {dedup_dropped} 条）\n"
        f"  实际抽样：{len(samples)} 条 | 样本英文词数：{total_words} | 估算输入 Token：~{est_tokens}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
