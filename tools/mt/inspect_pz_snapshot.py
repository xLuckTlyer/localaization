#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""ParaTranz 本地只读快照盘点器（AI/人通用第 0 步，纯 Python 3 标准库）。

用途：
  - 一条命令直接汇总分页导出的 s*.json + files.json + terms*.json，无需手写探索脚本；
  - 按文件 × stage 展示条数、词数，以及“换行全丢率 / 半角直引号率 / 英文照搬率”，
    一眼分辨早期机翻底稿与汉化组人工在审稿，避免误伤人工稿；
  - 自动按事件/模块逻辑前缀聚类，列出适合定点试校的完整事件候选清单（直接给出 --key-filter 参数）。
"""

from __future__ import annotations

import argparse
import glob
import json
import re
import sys
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any

WORD_RE = re.compile(r"[A-Za-z0-9]+(?:['’-][A-Za-z0-9]+)*")
DEFAULT_GROUP_RE = re.compile(
    r"^(?:([A-Za-z0-9]+_[A-Za-z0-9-]{4,})_|([^:\s]+:[^:\s]+:[^:\s]+):)|\|\|([^|\s]+)\|\|"
)
CJK_RE = re.compile(r"[\u4e00-\u9fff]")
CJK_SCRIPT_RE = re.compile(r"[\u3040-\u30ff\u3400-\u4dbf\u4e00-\u9fff\uac00-\ud7af]")
FULLWIDTH_PUNCT_RE = re.compile(r"[，。；：！？、“”‘’（）【】《》]")
TECH_FILE_EXT_RE = re.compile(
    r"^[A-Za-z0-9_.-]+\.(?:png|jpg|jpeg|webp|gif|bmp|tga|dds|wav|ogg|mp3|flac|json|csv|tsv|xml|yaml|yml|txt|prefab|asset|mat|shader|ttf|otf)$",
    re.IGNORECASE,
)
GUID_RE = re.compile(r"^[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}$", re.IGNORECASE)
TECH_CAMEL_OR_DIGIT_RE = re.compile(r"[a-z][A-Z]|[A-Za-z]\d|\d[A-Za-z]")
ASCII_LETTER_RE = re.compile(r"[A-Za-z]")


def is_suspected_tech_id(text: str) -> bool:
    """识别明显属于非翻译内部技术 ID/资源路径/纯数字串的照搬内容，避免虚高“照搬英文”。"""
    s = (text or "").strip()
    if not s or any(ch.isspace() for ch in s):
        return False
    if not ASCII_LETTER_RE.search(s):
        return True
    if any(sep in s for sep in ("_", "/", "\\", "::", "||")):
        return True
    if TECH_FILE_EXT_RE.fullmatch(s) or GUID_RE.fullmatch(s):
        return True
    if TECH_CAMEL_OR_DIGIT_RE.search(s):
        return True
    return False


def natural_sort_key(path: Path) -> list[Any]:
    return [int(tok) if tok.isdigit() else tok.lower() for tok in re.split(r"(\d+)", path.name)]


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


def expand_input_paths(raw_paths: list[str], skip_meta_in_dir: bool = True) -> list[Path]:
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


def load_strings_multi(paths: list[Path]) -> tuple[list[dict[str, Any]], int]:
    merged: list[dict[str, Any]] = []
    seen_ids: set[str] = set()
    seen_fb: set[tuple[str, str]] = set()
    raw_total = 0
    for p in paths:
        for row in unwrap_items(load_json(p)):
            raw_total += 1
            rid = row.get("id")
            if rid is not None:
                sid = str(rid)
                if sid in seen_ids:
                    continue
                seen_ids.add(sid)
            else:
                fb = (str(row.get("key") or ""), str(row.get("original") or ""))
                if fb in seen_fb:
                    continue
                seen_fb.add(fb)
            merged.append(row)
    return merged, raw_total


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


def stage_health_stats(rows: list[dict[str, Any]]) -> dict[str, Any]:
    total = len(rows)
    words = 0
    empty = 0
    same_as_orig = 0
    same_as_orig_text = 0
    same_as_orig_tech_id = 0
    orig_has_nl = 0
    lost_all_nl = 0
    orig_has_escaped_nl = 0
    lost_all_escaped_nl = 0
    real_nl_leak = 0
    mixed_nl = 0
    straight_quote_zh = 0

    for r in rows:
        orig = str(r.get("original") or "")
        trans = str(r.get("translation") or "")
        words += word_count(orig)
        if not trans.strip():
            empty += 1
        elif trans.strip() == orig.strip():
            same_as_orig += 1
            if is_suspected_tech_id(orig):
                same_as_orig_tech_id += 1
            else:
                same_as_orig_text += 1
        has_raw_orig = "\n" in orig
        has_esc_orig = "\\n" in orig
        has_raw_tr = "\n" in trans
        has_esc_tr = "\\n" in trans
        if has_raw_orig:
            orig_has_nl += 1
            if trans.strip() and not has_raw_tr:
                lost_all_nl += 1
        if has_esc_orig:
            orig_has_escaped_nl += 1
            if trans.strip() and not has_esc_tr:
                lost_all_escaped_nl += 1
        if trans.strip() and not has_raw_orig and has_raw_tr:
            real_nl_leak += 1
        if (has_raw_orig and has_esc_orig) or (has_raw_tr and has_esc_tr):
            mixed_nl += 1
        if CJK_RE.search(trans) and '"' in trans:
            straight_quote_zh += 1

    return {
        "count": total,
        "words": words,
        "empty": empty,
        "same_as_orig": same_as_orig,
        "same_as_orig_text": same_as_orig_text,
        "same_as_orig_tech_id": same_as_orig_tech_id,
        "orig_has_nl": orig_has_nl,
        "lost_all_nl": lost_all_nl,
        "orig_has_escaped_nl": orig_has_escaped_nl,
        "lost_all_escaped_nl": lost_all_escaped_nl,
        "real_nl_leak": real_nl_leak,
        "mixed_nl": mixed_nl,
        "straight_quote_zh": straight_quote_zh,
    }


def _term_variants(term_row: dict[str, Any]) -> list[str]:
    vals: list[str] = []
    main_term = str(term_row.get("term") or "").strip()
    if main_term:
        vals.append(main_term)
    raw_vars = term_row.get("variants") or term_row.get("aliases") or []
    if isinstance(raw_vars, str):
        raw_vars = [x.strip() for x in raw_vars.split(",") if x.strip()]
    if isinstance(raw_vars, list):
        for v in raw_vars:
            sv = str(v).strip()
            if sv:
                vals.append(sv)
    return list(dict.fromkeys(vals))


def check_terms_health(term_rows: list[dict[str, Any]], string_rows: list[dict[str, Any]]) -> dict[str, Any]:
    """术语表自检：英文 term/变体混入中文全角标点，以及全库原文零命中术语。"""
    fullwidth_hits: list[dict[str, Any]] = []
    zero_hits: list[dict[str, Any]] = []
    orig_blob = "\n".join(str(r.get("original") or "") for r in string_rows)
    orig_blob_lower = orig_blob.lower()

    for tr in term_rows:
        term = str(tr.get("term") or "").strip()
        translation = str(tr.get("translation") or "").strip()
        if not term:
            continue
        variants = _term_variants(tr)
        bad_punct: list[str] = []
        for v in variants:
            if ASCII_LETTER_RE.search(v) and not CJK_SCRIPT_RE.search(v):
                bad_punct.extend(FULLWIDTH_PUNCT_RE.findall(v))
        if bad_punct:
            fullwidth_hits.append({
                "term": term,
                "translation": translation,
                "punct": list(dict.fromkeys(bad_punct)),
            })
        matched = False
        for v in variants:
            v_low = v.lower()
            if v_low not in orig_blob_lower:
                continue
            if re.fullmatch(r"[A-Za-z0-9' -]+", v):
                pat = re.compile(rf"(?<![A-Za-z0-9_]){re.escape(v_low)}(?![A-Za-z0-9_])")
                if pat.search(orig_blob_lower):
                    matched = True
                    break
            else:
                matched = True
                break
        if not matched:
            zero_hits.append({"term": term, "translation": translation})

    return {
        "total_terms": len(term_rows),
        "fullwidth_punct_count": len(fullwidth_hits),
        "fullwidth_punct_terms": fullwidth_hits,
        "zero_hit_count": len(zero_hits),
        "zero_hit_terms": zero_hits,
    }


def find_candidate_groups(
    rows: list[dict[str, Any]],
    file_map: dict[int, str],
    target_stages: set[int],
    file_re: re.Pattern[str] | None,
    group_re: re.Pattern[str],
    min_items: int,
    max_items: int,
    limit: int,
) -> list[dict[str, Any]]:
    groups: dict[tuple[str, str], list[dict[str, Any]]] = defaultdict(list)
    for r in rows:
        fname = resolve_file_name(r, file_map)
        if file_re and not file_re.search(fname):
            continue
        key = str(r.get("key") or "")
        m = group_re.search(key)
        if not m:
            continue
        gid = next((g for g in m.groups() if g), m.group(0)) if m.lastindex else m.group(0)
        groups[(fname, gid)].append(r)

    cands: list[dict[str, Any]] = []
    for (fname, gid), grp in groups.items():
        if not (min_items <= len(grp) <= max_items):
            continue
        stages = {int(r.get("stage", 0) or 0) for r in grp}
        if not stages.issubset(target_stages):
            continue
        words = sum(word_count(str(r.get("original") or "")) for r in grp)
        has_trans = sum(1 for r in grp if str(r.get("translation") or "").strip())
        preview = str(grp[0].get("original") or "").replace("\n", " ").strip()[:64]
        cands.append(
            {
                "file": fname,
                "group_id": gid,
                "item_count": len(grp),
                "word_count": words,
                "stages": sorted(stages),
                "translated_count": has_trans,
                "first_original": preview,
            }
        )
    cands.sort(key=lambda x: (x["file"], x["item_count"], x["group_id"]))
    return cands[:limit]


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
    parser = argparse.ArgumentParser(description="只读盘点 ParaTranz 本地快照：文件×阶段健康度与完整事件试校候选。")
    parser.add_argument("--strings", required=True, nargs="+", help="一个或多个 ParaTranz 词条 JSON（支持 s*.json 通配符或目录）")
    parser.add_argument("--files", type=Path, default=None, help="可选：ParaTranz files.json")
    parser.add_argument("--terms", nargs="*", default=[], help="可选：一个或多个 ParaTranz 术语分页 JSON")
    parser.add_argument("--target-stages", default="1", help="候选完整事件的目标 stage（逗号分隔，默认 1）")
    parser.add_argument("--file-filter", default="", help="可选：限定候选事件所属文件（子串/正则）")
    parser.add_argument("--group-key-regex", default="", help="可选：自定义分组正则（默认支持 prefix_id_、三段冒号与 ||<id>||）")
    parser.add_argument("--min-group-items", type=int, default=8, help="候选完整事件最小条数（默认 8）")
    parser.add_argument("--max-group-items", type=int, default=35, help="候选完整事件最大条数（默认 35）")
    parser.add_argument("--top-groups", type=int, default=15, help="最多列出多少个候选完整事件（默认 15）")
    parser.add_argument("--json-out", type=Path, default=None, help="可选：将盘点摘要写入 JSON 文件")
    args = parser.parse_args()

    string_paths = expand_input_paths(args.strings, skip_meta_in_dir=True)
    rows, raw_total = load_strings_multi(string_paths)
    file_map = build_file_map(args.files)

    term_count = 0
    unique_term_rows: list[dict[str, Any]] = []
    term_health: dict[str, Any] | None = None
    if args.terms:
        tpaths = expand_input_paths(args.terms, skip_meta_in_dir=False)
        seen_t: set[tuple[str, str]] = set()
        for tp in tpaths:
            for tr in unwrap_items(load_json(tp)):
                k = (str(tr.get("term") or "").strip(), str(tr.get("translation") or "").strip())
                if k[0] and k[1] and k not in seen_t:
                    seen_t.add(k)
                    unique_term_rows.append(tr)
        term_count = len(unique_term_rows)
        term_health = check_terms_health(unique_term_rows, rows)

    by_stage: dict[int, list[dict[str, Any]]] = defaultdict(list)
    by_file_stage: dict[str, dict[int, list[dict[str, Any]]]] = defaultdict(lambda: defaultdict(list))
    for r in rows:
        st = int(r.get("stage", 0) or 0)
        fn = resolve_file_name(r, file_map)
        by_stage[st].append(r)
        by_file_stage[fn][st].append(r)

    global_stage_health = {str(st): stage_health_stats(rs) for st, rs in sorted(by_stage.items())}
    file_summary: dict[str, dict[str, Any]] = {}
    for fn in sorted(by_file_stage):
        file_summary[fn] = {str(st): stage_health_stats(rs) for st, rs in sorted(by_file_stage[fn].items())}

    target_stages = {int(x.strip()) for x in args.target_stages.split(",") if x.strip() != ""}
    file_re = re.compile(args.file_filter, re.IGNORECASE) if args.file_filter else None
    group_re = re.compile(args.group_key_regex) if args.group_key_regex else DEFAULT_GROUP_RE
    candidates = find_candidate_groups(
        rows=rows,
        file_map=file_map,
        target_stages=target_stages,
        file_re=file_re,
        group_re=group_re,
        min_items=args.min_group_items,
        max_items=args.max_group_items,
        limit=args.top_groups,
    )

    summary = {
        "schema_version": 1,
        "input_files": len(string_paths),
        "raw_rows": raw_total,
        "unique_strings": len(rows),
        "unique_terms": term_count,
        "global_stages": global_stage_health,
        "files": file_summary,
        "candidate_groups": candidates,
    }
    if term_health is not None:
        summary["term_health"] = term_health

    if args.json_out:
        args.json_out.parent.mkdir(parents=True, exist_ok=True)
        args.json_out.write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")

    print(f"ParaTranz 快照盘点（输入 {len(string_paths)} 文件 | 原始 {raw_total} 行 | 去重 {len(rows)} 条 | 术语 {term_count} 条）")
    print("\n[全局阶段健康度]")
    for st_s, st_info in global_stage_health.items():
        nl_note = f"{st_info['lost_all_nl']}/{st_info['orig_has_nl']}" if st_info["orig_has_nl"] else "0/0"
        same_note = str(st_info["same_as_orig"])
        if st_info["same_as_orig_tech_id"]:
            same_note += f"(正文={st_info['same_as_orig_text']}, 疑似ID={st_info['same_as_orig_tech_id']})"
        extra_nl = ""
        if st_info["orig_has_escaped_nl"] or st_info["real_nl_leak"] or st_info["mixed_nl"]:
            extra_nl = (
                f" 转义\\n全丢={st_info['lost_all_escaped_nl']}/{st_info['orig_has_escaped_nl']}"
                f" 真实回车泄漏={st_info['real_nl_leak']} 换行混用={st_info['mixed_nl']}"
            )
        print(
            f"  stage={st_s}: {st_info['count']:>6} 条 ({st_info['words']:>7} 词) | "
            f"空译={st_info['empty']} 照搬英文={same_note} 换行全丢={nl_note}{extra_nl} 中文含直引号={st_info['straight_quote_zh']}"
        )

    if term_health is not None and (term_health["fullwidth_punct_count"] or term_health["zero_hit_count"]):
        print("\n[术语表自检]")
        if term_health["fullwidth_punct_count"]:
            sample = "、".join(f"{x['term']}({''.join(x['punct'])})" for x in term_health["fullwidth_punct_terms"][:10])
            print(f"  英文术语含中文全角标点：{term_health['fullwidth_punct_count']} 条（示例：{sample}）")
        if term_health["zero_hit_count"]:
            sample = "、".join(x["term"] for x in term_health["zero_hit_terms"][:10])
            print(f"  全库零命中术语：{term_health['zero_hit_count']} 条（示例：{sample}）")

    print("\n[按文件阶段分布]")
    for fn, st_map in file_summary.items():
        parts = [f"s{st}={info['count']}" for st, info in st_map.items()]
        print(f"  {fn}: {', '.join(parts)}")

    print(f"\n[定点试校完整事件候选]（target_stages={sorted(target_stages)}, {args.min_group_items}-{args.max_group_items} 条，共显示 {len(candidates)} 个）")
    if not candidates:
        print("  （未找到符合条件的完整分组，可放宽 --min-group-items / --max-group-items 或调整 --group-key-regex）")
    else:
        for c in candidates:
            print(
                f"  --key-filter \"{c['group_id']}\" | {c['file']} | {c['item_count']} 条 / {c['word_count']} 词 "
                f"| 已填译文 {c['translated_count']}/{c['item_count']} | {c['first_original']}"
            )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
