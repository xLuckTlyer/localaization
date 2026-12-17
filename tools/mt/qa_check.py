#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""本地确定性 QA 硬门禁 + 合并导出 ParaTranz 格式初稿 JSON。

纯 Python 3 标准库，零外部依赖。
硬错误（FAIL）：
  - E_MISSING_ID         缺译条目
  - E_EXTRA_ID           计划外未知 ID
  - E_EMPTY              译文为空或全空白
  - E_MARK_MISMATCH      占位符或非 <br> 富文本标签（含 <<...>> / %var% / {...} / %s / <tag> / [tag] / \\n）的多重集合计数与原文不一致
警告（WARN）：
  - W_BR_DIFF            <br> 数量与原文不一致（--strict-newline 升级为 FAIL）
  - W_NEWLINE_DIFF       真实换行符数量与原文不一致（--strict-newline 升级为 FAIL）
  - W_NUM_MISSING        原文数字在译文中缺失
  - W_EN_RESIDUAL        去标签后仍有连续 3 个及以上英文词残留
  - W_SLASH_EN_RESIDUAL  去标签后仍有斜杠包裹英文未译残留（如 `/beacon/`）
  - W_STYLE_DELIM_DIFF   成对 `/斜体/` 或 `*强调*` 片段数量与原文不一致
  - W_PUNCT_STYLE        去标签后中文正文残留英文半角直双引号 `"`
  - W_ELLIPSIS_STYLE     中文正文使用三个句号、半省略号或汉字紧邻英文三点省略号
  - W_DASH_HALF          中文正文使用半截破折号或汉字紧邻双连字符
  - W_ASCII_PUNCT_IN_ZH  汉字紧邻半角逗号、叹号或问号
  - W_CJK_EXTRA_SPACE    两个汉字之间的半角空格（--ignore-cjk-space 可关闭）
  - W_TERM_MISSING       A 档硬术语命中原文但译文未出现任一候选译名
  - W_TERM_COUNT_LOW     A 档硬术语在同一条原文中出现 ≥2 次，但译文主译出现次数少于原文（抓同条一对一错）
  - W_TERM_SLASH_FMT     原文以 `/term/` 斜杠形式出现 N 次且术语主译带斜杠，但译文带斜杠译名不足 N 次
"""

from __future__ import annotations

import argparse
import datetime
import hashlib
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
    r"|\[/?[A-Za-z][A-Za-z0-9_=-]*(?:[^\]\r\n]{0,64})?/?\]"
    r"|\\[nrt]"
)
URL_RE = re.compile(r"https?://\S+", re.IGNORECASE)
NUMBER_RE = re.compile(r"(?<![A-Za-z0-9_])\d+(?:[.,]\d+)?(?![A-Za-z0-9_])")
EN_RUN_RE = re.compile(r"\b[A-Za-z]{2,}(?:\s+[A-Za-z]{2,}){2,}\b")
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
AUDIT_SECTIONS = {"must_fix": "必改项", "polish": "可选润色"}
AUDIT_FINDING_FIELDS = ("uid", "severity", "category", "issue", "suggestion")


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


def validate_audit_pack(pack: dict[str, Any], obj: Any) -> list[dict[str, str]]:
    """二审只回报问题，不要求每个 uid 都有 finding。"""
    if (not isinstance(obj, dict) or type(obj.get("checked_count")) is not int
            or not isinstance(obj.get("findings"), list)):
        return [{"code": "E_AUDIT_SCHEMA", "uid": "*", "detail": "须返回含整数 checked_count 和数组 findings 的对象"}]
    if "pack_id" in obj and obj["pack_id"] != pack.get("pack_id"):
        return [{"code": "E_AUDIT_SCHEMA", "uid": "*", "detail": "pack_id 与当前包不符"}]

    errors = []
    count = len(pack["items"])
    if obj["checked_count"] != count:
        errors.append({"code": "E_AUDIT_COUNT", "uid": "*", "detail": f"请检查全部 {count} 条，checked_count 应为 {count}"})
    expected = {str(item["uid"]) for item in pack["items"]}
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
    return errors


def _audit_entry(pid: str, item: dict[str, Any], finding: dict[str, str]) -> str:
    # 缩进代码块保留原始换行与游戏标签，避免将模型回复当作 Markdown 渲染。
    fields = (("文件", item.get("file", "")), ("uid", finding["uid"]), ("key", item.get("key", "")),
              ("原文", item.get("original", "")), ("现译", item.get("existing_translation", "")),
              ("问题", finding["issue"]), ("建议", finding["suggestion"]))
    body = "\n".join(f"{label}：{value}" for label, value in fields)
    return f"### {pid} · {finding['category']}\n\n" + "\n".join("    " + line for line in body.splitlines())


def aggregate_audit(pack_files: list[Path], audit_dir: Path, records: dict | None = None) -> dict[str, Any]:
    """网页端与 API 共用；缺失、未通过或协议不符的包不计入审条数。"""
    sections: dict[str, list[str]] = {severity: [] for severity in AUDIT_SECTIONS}
    by_category: Counter[str] = Counter()
    by_file: Counter[str] = Counter()
    errors = []
    total = passed = checked = 0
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
        items = {str(item["uid"]): item for item in pack["items"]}
        for finding in result["findings"]:
            item = items[finding["uid"]]
            by_category[finding["category"]] += 1
            by_file[str(item.get("file") or "")] += 1
            sections[finding["severity"]].append(_audit_entry(pid, item, finding))

    if not total:
        raise ValueError("未找到独立二审包")
    summary = {
        "total_packs": total, "passed_packs": passed, "checked_count": checked,
        "must_fix": len(sections["must_fix"]), "polish": len(sections["polish"]),
        "by_category": dict(by_category), "by_file": dict(by_file), "errors": errors,
    }
    lines = ["# 独立二审报告", f"通过 {passed}/{total} 包，共审 {checked} 条。"]
    if errors:
        lines.append("> 未通过的包不计入下列结果，详见 audit_summary.json 的 errors。")
    for severity, title in AUDIT_SECTIONS.items():
        lines.append(f"## {title}（{severity}） · {summary[severity]} 条")
        lines.extend(sections[severity] or ["无。"])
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
    return Counter({tok: n for tok, n in cnt.items() if tok.lower() not in ("<br>", "<br/>", "<br />")})


def br_count(cnt: Counter[str]) -> int:
    return sum(n for tok, n in cnt.items() if tok.lower() in ("<br>", "<br/>", "<br />"))


def strip_marks(text: str) -> str:
    # 用制表符保留分词边界，避免把标签两边的汉字误判为夹有半角空格。
    return MARK_RE.sub("\t", text or "")


def strip_marks_and_urls(text: str) -> str:
    return URL_RE.sub("\t", strip_marks(text))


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


def count_source_term_hits(orig: str, term_entry: dict[str, Any]) -> tuple[int, int]:
    """统计术语（含所有别名）在原文中的非重叠命中总次数，以及其中以 /alias/ 斜杠形式出现的次数。"""
    aliases = [str(a).strip() for a in (term_entry.get("aliases") or [term_entry.get("term", "")]) if str(a).strip()]
    if not aliases:
        return 0, 0
    aliases_sorted = sorted(set(aliases), key=len, reverse=True)
    slash_wrapped = bool(term_entry.get("slash_wrapped"))
    joined = "|".join(re.escape(a) for a in aliases_sorted)
    if slash_wrapped and aliases_sorted[0][0].isupper() and any(c.islower() for c in aliases_sorted[0]):
        slash_pat = re.compile(r"/(?:" + joined + r")/", re.IGNORECASE)
        slash_hits = slash_pat.findall(orig)
        orig_no_slash = slash_pat.sub(" ", orig)
        cap_pat = re.compile(r"(?<![A-Za-z0-9_])(?:" + joined + r")(?![A-Za-z0-9_])")
        cap_hits = cap_pat.findall(orig_no_slash)
        total_hits = len(slash_hits) + len(cap_hits)
        return total_hits, len(slash_hits)

    if "caseSensitive" in term_entry and isinstance(term_entry["caseSensitive"], bool):
        is_cs = term_entry["caseSensitive"]
    else:
        is_cs = aliases_sorted[0][0].isupper() and any(c.islower() for c in aliases_sorted[0])
    flags = 0 if is_cs else re.IGNORECASE
    pat = re.compile(r"(?<![A-Za-z0-9_])(?:" + joined + r")(?![A-Za-z0-9_])", flags)
    hits = pat.findall(orig)
    if not hits:
        return 0, 0
    slash_pat = re.compile(r"/(?:" + joined + r")/", flags)
    slash_hits = slash_pat.findall(orig)
    return len(hits), len(slash_hits)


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
) -> dict[str, Any]:
    items = pack.get("items") or []
    matched_terms = pack.get("matched_terms") or []
    expected_ids = [str(it["uid"]) for it in items]
    expected_set = set(expected_ids)
    actual_set = set(trans_map.keys())

    # 收集术语表中明确允许保留的英文斜杠形态，防止误报 W_SLASH_EN_RESIDUAL
    allowed_en_slash: set[str] = set()
    for t in matched_terms:
        opts, _ = get_translation_options(t)
        for o in opts:
            if o.startswith("/") and o.endswith("/") and len(o) >= 3:
                allowed_en_slash.add(o[1:-1].strip().lower())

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
        if orig_nb != zh_nb:
            errors.append(
                {
                    "code": "E_MARK_MISMATCH",
                    "uid": uid,
                    "detail": f"占位符/标签计数不一致：原文 {dict(orig_nb)} vs 译文 {dict(zh_nb)}",
                }
            )

        orig_br = br_count(orig_marks)
        zh_br = br_count(zh_marks)
        if orig_br != zh_br:
            target = errors if strict_newline else warnings
            target.append(
                {
                    "code": "W_BR_DIFF",
                    "uid": uid,
                    "detail": f"<br> 数量不一致：原文 {orig_br} vs 译文 {zh_br}",
                }
            )

        orig_nl = orig.count("\n")
        zh_nl = zh.count("\n")
        if orig_nl != zh_nl:
            target = errors if strict_newline else warnings
            extra = "（原文分段/空行已全部丢失）" if (orig_nl > 0 and zh_nl == 0) else ""
            target.append(
                {
                    "code": "W_NEWLINE_DIFF",
                    "uid": uid,
                    "detail": f"换行符数量不一致：原文 {orig_nl} vs 译文 {zh_nl}{extra}",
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

        for t in matched_terms:
            tier = t.get("tier", "strict")
            if tier != "strict" and not check_context_terms:
                continue
            src_hits, slash_src_hits = count_source_term_hits(orig, t)
            if src_hits == 0:
                continue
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

    for pack, rev_rep in zip(loaded_packs, reviewed_reports):
        items = pack.get("items") or []
        base_map = {str(it["uid"]): str(it.get("existing_translation") or "") for it in items}
        base_rep = check_pack(
            pack,
            base_map,
            strict_newline=strict_newline,
            check_context_terms=check_context_terms,
            ignore_cjk_space=ignore_cjk_space,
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
        f"`ignore_cjk_space={options.get('ignore_cjk_space', False)}`",
        "",
        "## 1. 同口径 QA 总览",
        "",
        "| 检查项 | 原译基线 | 试校建议稿 |",
        "|---|---:|---:|",
        f"| 门禁结论 | **{base['overall_gate']}** | **{rev['overall_gate']}** |",
        f"| 硬错误总数 | {base['total_errors']} | {rev['total_errors']} |",
        f"| 告警总数 | {base['total_warnings']} | {rev['total_warnings']} |",
        "",
        f"- 改动统计：共 **{chg['total_items']}** 条，建议修改 **{chg['modified_count']}** 条（{chg['modified_rate'] * 100:.1f}%），原样保留 **{chg['unchanged_count']}** 条。",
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
    parser = argparse.ArgumentParser(description="对 AI 翻译/试校结果执行本地确定性 QA 硬门禁并可选导出 ParaTranz 初稿 JSON。")
    parser.add_argument("--packs-dir", required=True, type=Path, help="build_web_packs.py 输出的包目录")
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--trans-dir", type=Path, help="译文 JSON 目录（命名为 pack_001_out.json 或 pack_001.json）")
    source.add_argument("--audit-dir", type=Path, help="校验 pack_*_audit.json，在同目录写出二审汇总和报告")
    parser.add_argument("--report", type=Path, help="译文 QA 汇总报告 JSON 输出路径（--trans-dir 必填）")
    parser.add_argument("--strict-newline", action="store_true", help="将换行符与 <br> 差异也升级为硬错误 FAIL（做原译 vs 试校对比时务必两端保持同口径）")
    parser.add_argument("--check-context-terms", action="store_true", help="连同 B 档语境参考术语一并做告警检查（默认仅查 A 档硬术语，避免叙事假阳性）")
    parser.add_argument("--ignore-cjk-space", action="store_true", help="不提示汉字之间的半角空格")
    parser.add_argument("--compare-baseline", action="store_true", help="使用完全相同的 QA 参数同时评测 pack_*.json 内置原译基线，输出同口径对照与改写统计")
    parser.add_argument("--render-diff", type=Path, default=None, help="可选：自动生成同口径 Markdown 逐条对照报告（会自动启用 --compare-baseline）")
    parser.add_argument("--audit-guide", type=Path, default=None, help="可选：核验风格指南 SHA-256 与切包封签是否一致（防切包后倒灌改指南）")
    parser.add_argument("--samples-meta", type=Path, default=None, help="可选：配合 --audit-guide 使用，核验指南引用的词条 ID 是否越界翻查样本外数据")
    parser.add_argument("--allow-partial", action="store_true", help="允许仅校验 trans-dir 中已完成的包")
    parser.add_argument("--propagate-dups", action="store_true", help="按 dup_of 强制使用同包或跨包主条目译文；缺少主译文时即使允许部分校验也报错")
    parser.add_argument("--export-pz", type=Path, default=None, help="可选：所有已检验包 PASS 时，按文件导出 ParaTranz 格式 JSON 目录")
    parser.add_argument("--export-stage", type=int, default=1, choices=(0, 1), help="导出 ParaTranz JSON 的 stage（仅允许 0 或 1，默认 1）")
    args = parser.parse_args()

    if args.audit_dir is not None:
        if (args.export_pz or args.report or args.render_diff or args.compare_baseline
                or args.audit_guide or args.samples_meta or args.allow_partial or args.propagate_dups
                or args.strict_newline or args.check_context_terms or args.ignore_cjk_space):
            parser.error("--audit-dir 仅汇总二审结果，不支持译文 QA、对照、指南审计或导出参数")
        if not args.audit_dir.is_dir():
            parser.error("--audit-dir 须指向已有的二审结果目录")
        try:
            index_path = args.packs_dir / "index.json"
            index = json.loads(index_path.read_text(encoding="utf-8-sig")) if index_path.exists() else {}
            summary = aggregate_audit(pack_paths(args.packs_dir, index), args.audit_dir)
        except (OSError, ValueError, KeyError, TypeError) as exc:
            print(f"二审汇总失败：{exc}", file=sys.stderr)
            return 1
        print(f"二审通过 {summary['passed_packs']}/{summary['total_packs']} 包，共审 {summary['checked_count']} 条，"
              f"必改 {summary['must_fix']} 条，可选润色 {summary['polish']} 条。详见 {args.audit_dir / 'audit_summary.json'}")
        return 2 if summary["errors"] else 0
    if not args.report:
        parser.error("--trans-dir 需要同时指定 --report")

    qa_options = {
        "strict_newline": args.strict_newline,
        "check_context_terms": args.check_context_terms,
        "ignore_cjk_space": args.ignore_cjk_space,
    }

    pack_files = sorted(args.packs_dir.glob("pack_*.json"))
    if not pack_files:
        print(f"错误：目录 {args.packs_dir} 下未找到 pack_*.json。", file=sys.stderr)
        return 1

    pack_reports: list[dict[str, Any]] = []
    loaded_packs: list[dict[str, Any]] = []
    merged_trans: dict[str, str] = {}
    missing_packs: list[str] = []
    pending: list[tuple[int, dict[str, str]]] = []
    primary_trans: dict[str, str] = {}

    for pf in pack_files:
        pack = json.loads(pf.read_text(encoding="utf-8-sig"))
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

    fail_packs = [r for r in pack_reports if r["gate"] != "PASS"]
    total_errors = sum(r["error_count"] for r in pack_reports)
    total_warnings = sum(r["warning_count"] for r in pack_reports)
    overall = "PASS" if (not fail_packs and (args.allow_partial or not missing_packs)) else "FAIL"

    exported_files: list[dict[str, Any]] = []
    if args.export_pz:
        if overall != "PASS":
            print("警告：存在 QA FAIL 包，已拒绝导出 ParaTranz 文件。请先修复所有硬错误。", file=sys.stderr)
        else:
            exported_files = export_paratranz_files(loaded_packs, merged_trans, args.export_pz, args.export_stage)

    options_dict = {
        **qa_options,
        "allow_partial": args.allow_partial,
        "propagate_dups": args.propagate_dups,
    }

    guide_audit: dict[str, Any] | None = None
    if args.audit_guide is not None:
        guide_audit = audit_guide_integrity(args.audit_guide, loaded_packs, args.samples_meta)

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
        status = "PASS" if guide_audit["ok"] else f"WARN ({len(guide_audit['findings'])} 项)"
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
