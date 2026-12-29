#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""audit_font_metrics.py -- 通用字体垂直度量、真实字形外框、港台居中标点、许可与覆盖体检工具（只读）。

设计目标：
- 适用于任意游戏本地化项目（Unity / Godot / Ren'Py / 其它），补齐仅查缺字不查尺寸/行高/基线/标点位置的盲区。
- 直接读取 `.ttf` / `.otf` / `.ttc` 文件；若 Godot 解析模块可用（同级 `godot/` 或 `recipes/godot4-ink-sample/`），也按需支持 Godot `.fontdata` 文件与
  `pck_or_exe_path::entry_path` 语法（复用 `pck_tool.py` 与 `godot_res.py`，兼容独立
  PCK v2/v3/v4 及 PE 内嵌 PCK v3/v4）。全程纯只读，不修改任何源文件。
- 重要原则：输出中的缩放与偏移建议仅作「防爆护栏」参考，严禁以公式硬匹配替代真实游戏 UI 实景目视定稿。

输出维度（均按 `unitsPerEm` 归一化）：
  1. 三套垂直度量表：`hhea`（含 `lineGap`）、`OS/2 sTypo*`、`OS/2 usWin*` 与 `USE_TYPO_METRICS` 标志，
     自动告警异常制字（如 `sTypoDescender > 0`）或相对基准字体的行高膨胀（默认超 ±6% 告警）；
  2. 真实笔画 ink bbox（`BoundsPen`）：拉丁 `H/x/p/g`、汉字 `国/永/一/中` 与中文标点 `，。！？、`，
     计算 CJK 相对拉丁 `H` 的字面高度比与基线下沉幅度，并自动检出疑似港台居中标点
     （`，。、` 若 `xmin > 0.25` 或 `ymin > 0.15` 告警）；
  3. 覆盖与合规信息：CJK 码点数、GB2312 6,763 缺失数、可选目标语料码点缺失数、`fvar` 可变轴检查、
     TTF 轮廓绕向反转自检、Godot `FontFile` 的 `msdf` 标记、`name` 表字体族/版权/许可摘录与只读 `license_hint` 提示；
  4. 可选输出 `--render-strip <png>` 离线标尺对照图（叠画基线、参考 `H` 高线与 `hhea` 行高框；**仅供开发者内部初筛度量与硬伤，严禁直接作为面向用户的字体选型演示**）。

用法示例：
    python audit_font_metrics.py \
        --ref "OrigBody=path/to/latin_font.ttf" \
        --cand "CandFont=path/to/cjk_font.ttf" \
        --corpus-file "path/to/translations.json" \
        --out-json "metrics_report.json" \
        --out-md "metrics_summary.md" \
        --render-strip "metrics_strip.png"
"""

from __future__ import annotations

import argparse
import io
import json
import os
import re
import struct
import sys
import tempfile
from pathlib import Path
from typing import Any

from fontTools.pens.boundsPen import BoundsPen
from fontTools.ttLib import TTFont

SCRIPT_DIR = Path(__file__).resolve().parent
GODOT_TOOLS_DIRS = (
    SCRIPT_DIR / "godot",
    SCRIPT_DIR.parent.parent / "recipes" / "godot4-ink-sample",
)
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))
import calibrate_font as CF  # noqa: E402

SAMPLE_LATIN = ("H", "x", "p", "g")
SAMPLE_CJK = ("国", "永", "一", "中")
SAMPLE_PUNCT = ("，", "。", "！", "？", "、")
CJK_PUNCT_REQUIRED = "，。！？；：“”‘’……——、《》【】（）·"
CENTERED_PUNCT_TARGETS = ("，", "。", "、")
CENTERED_PUNCT_XMIN_MAX = 0.25
CENTERED_PUNCT_YMIN_MAX = 0.15

DEFAULT_SAMPLE_TEXT = "Hpxg Abc-def 中文混排「国永一中」，“字体标尺”！"

_GB2312_CACHE: set[int] | None = None


def _ensure_godot_tools_on_path() -> None:
    for candidate in GODOT_TOOLS_DIRS:
        if candidate.is_dir() and str(candidate) not in sys.path:
            sys.path.insert(0, str(candidate))


def get_gb2312_codepoints() -> set[int]:
    global _GB2312_CACHE
    if _GB2312_CACHE is None:
        cps: set[int] = set()
        for hi in range(0xA1, 0xF8):
            for lo in range(0xA1, 0xFF):
                try:
                    ch = bytes([hi, lo]).decode("gb2312")
                    if len(ch) == 1:
                        cps.add(ord(ch))
                except UnicodeDecodeError:
                    pass
        _GB2312_CACHE = cps
    return _GB2312_CACHE


def _parse_fontdata_bytes(raw: bytes) -> tuple[bytes, dict[str, Any]]:
    _ensure_godot_tools_on_path()
    import godot_res as G  # noqa: E402

    with tempfile.NamedTemporaryFile(delete=False, suffix=".fontdata") as tf:
        tf.write(raw)
        tmp = tf.name
    try:
        info = G.parse_resource_file(tmp)
    finally:
        os.unlink(tmp)
    ff = next((r for r in info.get("resources", []) if r.get("type") == "FontFile"), None)
    if ff is None:
        raise ValueError("未在 .fontdata 中找到 FontFile 资源")
    props = ff.get("props", {})
    ttf_bytes = props["data"][1]
    meta = {
        "msdf": bool(props.get("multichannel_signed_distance_field", ("BOOL", False))[1]),
        "oversampling": props.get("oversampling", (None, None))[1],
        "fixed_size": props.get("fixed_size", (None, None))[1],
    }
    return ttf_bytes, meta


def _read_pck_entry(pck_path: str, entry_path: str) -> bytes:
    """复用共享 `godot/pck_tool.py` 只读读取独立 PCK v2/v3/v4 或 PE 内嵌 PCK v3/v4 条目。"""
    _ensure_godot_tools_on_path()
    import pck_tool as PT  # noqa: E402

    want = entry_path.replace("\\", "/").lstrip("/")
    if want.startswith("res://"):
        want = want[len("res://"):]

    file_size = os.path.getsize(pck_path)
    if PT.is_standalone_pck(pck_path):
        with open(pck_path, "rb") as fh:
            header = PT.parse_standalone_header(fh, file_size)
            entries = PT.parse_standalone_directory(fh, header, file_size)
            for e in entries:
                rel = PT.stored_to_relative(e["path"])
                if rel == want or e["path"] == entry_path:
                    if e.get("encrypted"):
                        raise ValueError(f"PCK 条目已加密，无法只读解析: {entry_path}")
                    if e.get("removal"):
                        raise FileNotFoundError(f"PCK 条目为删除标记: {entry_path}")
                    fh.seek(header["file_base"] + e["ofs"])
                    return fh.read(e["size"])
    else:
        data = Path(pck_path).read_bytes()
        pck_off = PT.locate_pck(data)
        header = PT.parse_header(data, pck_off)
        entries = PT.parse_directory(data, header)
        for e in entries:
            rel = PT.stored_to_relative(e["path"])
            if rel == want or e["path"] == entry_path:
                if e.get("encrypted"):
                    raise ValueError(f"PCK 条目已加密，无法只读解析: {entry_path}")
                if e.get("removal"):
                    raise FileNotFoundError(f"PCK 条目为删除标记: {entry_path}")
                start = PT.abs_offset(header, e["ofs"])
                return data[start:start + e["size"]]

    raise FileNotFoundError(f"PCK 中未找到条目: {pck_path}::{entry_path}")


def load_font_spec(spec: str) -> tuple[str, bytes, dict[str, Any]]:
    """解析 `[Label=]path[::pck_entry][#ttc_index]` 为 `(label, sfnt_bytes, source_meta)`。"""
    label: str | None = None
    body = spec
    if "=" in spec and not Path(spec).exists():
        maybe_label, rest = spec.split("=", 1)
        if maybe_label and "::" not in maybe_label and not maybe_label.endswith(":"):
            label, body = maybe_label.strip(), rest.strip()

    ttc_index = 0
    if "#" in body and "::" not in body.split("#", 1)[1]:
        body, idx_str = body.rsplit("#", 1)
        if idx_str.isdigit():
            ttc_index = int(idx_str)

    meta: dict[str, Any] = {"source": body, "ttc_index": ttc_index, "msdf": None}
    if "::" in body:
        pck_part, entry_path = body.split("::", 1)
        raw = _read_pck_entry(pck_part, entry_path)
        if entry_path.lower().endswith(".fontdata"):
            ttf_bytes, fd_meta = _parse_fontdata_bytes(raw)
            meta.update(fd_meta)
        else:
            ttf_bytes = raw
        if not label:
            label = re.split(r"\.(?:ttf|otf|ttc|fontdata)", Path(entry_path).name, maxsplit=1, flags=re.I)[0]
    else:
        p = Path(body)
        if not p.is_file():
            raise FileNotFoundError(f"找不到字体文件: {p}")
        raw = p.read_bytes()
        if p.suffix.lower() == ".fontdata":
            ttf_bytes, fd_meta = _parse_fontdata_bytes(raw)
            meta.update(fd_meta)
        else:
            ttf_bytes = raw
        if not label:
            label = p.stem

    return label, ttf_bytes, meta


def _glyph_ink_metrics(tt: TTFont, upm: int, ch: str) -> dict[str, Any] | None:
    cmap = tt.getBestCmap() or {}
    cp = ord(ch)
    if cp not in cmap:
        return None
    gname = cmap[cp]
    gs = tt.getGlyphSet()
    if gname not in gs:
        return None
    pen = BoundsPen(gs)
    gs[gname].draw(pen)
    hmtx = tt["hmtx"].metrics
    adv, _lsb = hmtx.get(gname, (0, 0))
    if pen.bounds is None:
        return {
            "char": ch,
            "glyph": gname,
            "advance": round(adv / upm, 4),
            "xmin": None,
            "ymin": None,
            "xmax": None,
            "ymax": None,
            "width": 0.0,
            "height": 0.0,
        }
    xmin, ymin, xmax, ymax = pen.bounds
    return {
        "char": ch,
        "glyph": gname,
        "advance": round(adv / upm, 4),
        "xmin": round(xmin / upm, 4),
        "ymin": round(ymin / upm, 4),
        "xmax": round(xmax / upm, 4),
        "ymax": round(ymax / upm, 4),
        "width": round((xmax - xmin) / upm, 4),
        "height": round((ymax - ymin) / upm, 4),
    }


def _extract_names(tt: TTFont) -> dict[str, str]:
    id_map = {
        0: "copyright",
        1: "family",
        2: "subfamily",
        4: "full_name",
        5: "version",
        6: "postscript_name",
        13: "license",
        14: "license_url",
    }
    out: dict[str, str] = {}
    if "name" not in tt:
        return out
    for nr in tt["name"].names:
        key = id_map.get(nr.nameID)
        if not key:
            continue
        try:
            txt = nr.toUnicode().strip()
        except Exception:
            continue
        if not txt:
            continue
        if key not in out or (nr.platformID == 3 and nr.langID == 0x0409):
            out[key] = txt[:240]
    return out


def detect_license_hint(names: dict[str, str]) -> dict[str, Any]:
    """根据 `name` 表只读识别常见开源许可提示（不构成法律意见）。"""
    lic_text = " ".join(names.get(k, "") for k in ("license", "license_url", "copyright")).lower()
    if not names.get("license") and not names.get("license_url"):
        hint = "missing_license_field"
        note = "name 表缺少 license/license_url，请人工核对再分发与改造权"
    elif "open font license" in lic_text or re.search(r"\bofl\b", lic_text):
        hint = "SIL-OFL"
        note = "疑似 SIL OFL：随包附协议正文，改制时注意保留字体名（RFN）要求"
    elif (
        "ipa font license" in lic_text
        or "ipa_font_license" in lic_text
        or "ipamj" in lic_text
        or "licenses/ipa" in lic_text
        or "information-technology promotion agency" in lic_text
    ):
        hint = "IPA-1.0"
        note = "疑似 IPA Font License：随包附协议正文，衍生改制须改名不得冒用原名"
    elif "apache license" in lic_text or "apache-2" in lic_text:
        hint = "Apache"
        note = "疑似 Apache 许可：随包附协议正文与声明"
    elif "mit license" in lic_text:
        hint = "MIT"
        note = "疑似 MIT 许可：随包附协议正文"
    elif "gnu general public license" in lic_text or re.search(r"\bgpl\b", lic_text):
        hint = "GPL"
        note = "疑似 GPL 许可：请核对字体嵌入例外条款"
    elif "all rights reserved" in lic_text or "commercial" in lic_text or "proprietary" in lic_text:
        hint = "check_proprietary"
        note = "疑似商业/保留权利字体，严禁未经授权随补丁再分发"
    else:
        hint = "unknown_check_manually"
        note = "未识别许可类型，请人工核对再分发与改造权"
    return {"hint": hint, "note": note}


def analyze_font_bytes(
    label: str,
    ttf_bytes: bytes,
    source_meta: dict[str, Any],
    corpus_cps: set[int] | None = None,
) -> dict[str, Any]:
    ttc_index = int(source_meta.get("ttc_index") or 0)
    tt = TTFont(io.BytesIO(ttf_bytes), fontNumber=ttc_index)
    try:
        upm = int(tt["head"].unitsPerEm)
        hhea = tt["hhea"]
        os2 = tt["OS/2"] if "OS/2" in tt else None
        cmap = tt.getBestCmap() or {}
        cmap_set = set(cmap.keys())

        h_asc, h_desc, h_lg = int(hhea.ascent), int(hhea.descent), int(hhea.lineGap)
        h_span_no_lg = (h_asc - h_desc) / upm
        h_span_total = (h_asc - h_desc + h_lg) / upm

        os2_info: dict[str, Any] = {}
        anomalies: list[str] = []
        if os2 is not None:
            t_asc = int(os2.sTypoAscender)
            t_desc = int(os2.sTypoDescender)
            t_lg = int(os2.sTypoLineGap)
            w_asc = int(os2.usWinAscent)
            w_desc = int(os2.usWinDescent)
            use_typo = bool(os2.fsSelection & 0x80)
            os2_info = {
                "version": int(getattr(os2, "version", 0)),
                "weight_class": int(getattr(os2, "usWeightClass", 0)),
                "use_typo_metrics": use_typo,
                "typo_ascent": round(t_asc / upm, 4),
                "typo_descent": round(t_desc / upm, 4),
                "typo_line_gap": round(t_lg / upm, 4),
                "typo_span": round((t_asc - t_desc + t_lg) / upm, 4),
                "win_ascent": round(w_asc / upm, 4),
                "win_descent": round(-w_desc / upm, 4),
                "win_span": round((w_asc + w_desc) / upm, 4),
            }
            if t_desc > 0:
                anomalies.append(f"OS/2.sTypoDescender 为正值 ({t_desc})，属于制字瑕疵")
            if abs(h_span_total - os2_info["win_span"]) > 0.12:
                anomalies.append(
                    f"hhea 总跨度 ({h_span_total:.3f}) 与 usWin 跨度 ({os2_info['win_span']:.3f}) 差异超过 0.12 em"
                )
        else:
            anomalies.append("缺少 OS/2 表")

        has_fvar = "fvar" in tt
        if has_fvar:
            anomalies.append("含 fvar 可变字体轴表（引擎内建议先静态实例化）")

        glyphs: dict[str, Any] = {}
        for ch in SAMPLE_LATIN + SAMPLE_CJK + SAMPLE_PUNCT:
            glyphs[ch] = _glyph_ink_metrics(tt, upm, ch)

        cjk_unified = sum(1 for cp in cmap_set if 0x4E00 <= cp <= 0x9FFF)
        cjk_ext_a = sum(1 for cp in cmap_set if 0x3400 <= cp <= 0x4DBF)
        cjk_total = sum(
            1
            for cp in cmap_set
            if (0x3400 <= cp <= 0x4DBF)
            or (0x4E00 <= cp <= 0x9FFF)
            or (0xF900 <= cp <= 0xFAFF)
            or (0x20000 <= cp <= 0x2A6DF)
        )
        if source_meta.get("msdf") is True and cjk_total > 0:
            anomalies.append("Godot CJK FontFile 开启了 msdf=True（大字符集 CJK 易糊或超图集）")
        gb_missing = len([cp for cp in get_gb2312_codepoints() if cp not in cmap_set]) if cjk_total > 0 else None
        punct_missing = [ch for ch in CJK_PUNCT_REQUIRED if ord(ch) not in cmap_set] if cjk_total > 0 else []

        corpus_missing: list[str] | None = None
        if corpus_cps is not None:
            miss_cps = sorted(cp for cp in corpus_cps if cp not in cmap_set)
            corpus_missing = [f"U+{cp:04X}({chr(cp)})" for cp in miss_cps]

        cjk_heights = [glyphs[c]["height"] for c in ("国", "永", "中") if glyphs.get(c) and glyphs[c]["height"]]
        cjk_ymins = [glyphs[c]["ymin"] for c in ("国", "永", "中") if glyphs.get(c) and glyphs[c]["ymin"] is not None]
        cjk_ymaxs = [glyphs[c]["ymax"] for c in ("国", "永", "中") if glyphs.get(c) and glyphs[c]["ymax"] is not None]
        cjk_advs = [glyphs[c]["advance"] for c in ("国", "永", "中") if glyphs.get(c) and glyphs[c]["advance"]]

        cjk_summary = None
        if cjk_heights:
            avg_ymin = round(sum(cjk_ymins) / len(cjk_ymins), 4)
            avg_ymax = round(sum(cjk_ymaxs) / len(cjk_ymaxs), 4)
            avg_h = round(sum(cjk_heights) / len(cjk_heights), 4)
            avg_adv = round(sum(cjk_advs) / len(cjk_advs), 4)
            cjk_summary = {
                "avg_ymin": avg_ymin,
                "avg_ymax": avg_ymax,
                "avg_height": avg_h,
                "avg_advance": avg_adv,
                "guo_ymin": glyphs["国"]["ymin"] if glyphs.get("国") else None,
                "guo_ymax": glyphs["国"]["ymax"] if glyphs.get("国") else None,
                "guo_height": glyphs["国"]["height"] if glyphs.get("国") else None,
            }
            if avg_ymin < -0.05:
                anomalies.append(f"汉字底边平均下沉至 {avg_ymin:+.3f} em（中英混排易偏低）")

        centered_puncts: list[str] = []
        for pch in CENTERED_PUNCT_TARGETS:
            pg = glyphs.get(pch)
            if pg and pg.get("xmin") is not None and pg.get("ymin") is not None:
                if pg["xmin"] > CENTERED_PUNCT_XMIN_MAX or pg["ymin"] > CENTERED_PUNCT_YMIN_MAX:
                    centered_puncts.append(f"{pch}(x={pg['xmin']:.2f},y={pg['ymin']:+.2f})")
        if centered_puncts:
            anomalies.append("疑似港台居中标点（非大陆左下角国标）：" + " ".join(centered_puncts))

        names = _extract_names(tt)
        license_info = detect_license_hint(names)
        if license_info["hint"] in ("missing_license_field", "check_proprietary"):
            anomalies.append(f"许可提示({license_info['hint']}): {license_info['note']}")

        fmt = "CFF/OTF" if ("CFF " in tt or "CFF2" in tt) else "TTF/glyf"

        winding_audit: dict[str, Any] | None = None
        if "glyf" in tt:
            if corpus_cps is not None:
                w_scope = "corpus"
                w_target: set[int] | None = corpus_cps
            elif cjk_total > 0:
                w_scope = "gb2312"
                w_target = get_gb2312_codepoints() | {ord(c) for c in SAMPLE_CJK}
            else:
                w_scope = "all"
                w_target = None
            w_issues = CF.audit_glyf_winding(tt, codepoints=w_target)
            winding_audit = {
                "checked_scope": w_scope,
                "issue_count": len(w_issues),
                "sample": w_issues[:20],
            }
            if w_issues:
                chars_preview = "".join(item["char"] for item in w_issues[:12])
                anomalies.append(
                    f"TTF 轮廓绕向异常（{len(w_issues)} 字，scope={w_scope}，样例：{chars_preview}；"
                    "可能呈实心块 ■ 或在 embolden 下反向收缩，可用 calibrate_font.py --fix-winding 修复并复核内孔）"
                )

        return {
            "label": label,
            "source": source_meta.get("source"),
            "format": fmt,
            "size_bytes": len(ttf_bytes),
            "units_per_em": upm,
            "glyph_count": len(tt.getGlyphOrder()),
            "cmap_size": len(cmap_set),
            "has_fvar": has_fvar,
            "msdf": source_meta.get("msdf"),
            "hhea": {
                "ascent": round(h_asc / upm, 4),
                "descent": round(h_desc / upm, 4),
                "line_gap": round(h_lg / upm, 4),
                "span_no_gap": round(h_span_no_lg, 4),
                "span_total": round(h_span_total, 4),
                "raw": [h_asc, h_desc, h_lg],
            },
            "os2": os2_info,
            "glyphs": glyphs,
            "cjk_summary": cjk_summary,
            "coverage": {
                "cjk_unified": cjk_unified,
                "cjk_ext_a": cjk_ext_a,
                "cjk_total": cjk_total,
                "gb2312_missing": gb_missing,
                "punct_missing": punct_missing,
                "corpus_total": len(corpus_cps) if corpus_cps is not None else None,
                "corpus_missing_count": len(corpus_missing) if corpus_missing is not None else None,
                "corpus_missing_sample": corpus_missing[:30] if corpus_missing is not None else None,
            },
            "names": names,
            "license_hint": license_info,
            "winding_audit": winding_audit,
            "anomalies": anomalies,
        }
    finally:
        tt.close()


def compare_against_refs(cand: dict[str, Any], refs: list[dict[str, Any]]) -> dict[str, Any]:
    comparisons: dict[str, Any] = {}
    cand_span = cand["hhea"]["span_total"]
    cand_cjk = cand.get("cjk_summary")
    for ref in refs:
        rlabel = ref["label"]
        ref_span = ref["hhea"]["span_total"]
        ref_H = ref["glyphs"].get("H")
        ref_H_h = ref_H["height"] if ref_H else None
        span_diff_pct = round((cand_span - ref_span) / ref_span * 100.0, 1) if ref_span else None
        flags: list[str] = []
        if span_diff_pct is not None and abs(span_diff_pct) > 6.0:
            flags.append(f"hhea 行高偏差 {span_diff_pct:+.1f}%")

        cjk_vs_H_pct = None
        suggested_scale_match_H106 = None
        suggested_y_shift_to_zero = None
        if cand_cjk and ref_H_h:
            cjk_h = cand_cjk["guo_height"] or cand_cjk["avg_height"]
            cjk_vs_H_pct = round((cjk_h - ref_H_h) / ref_H_h * 100.0, 1)
            if cjk_vs_H_pct > 18.0:
                flags.append(f"汉字字面比拉丁 H 高 {cjk_vs_H_pct:+.1f}%")
            elif cjk_vs_H_pct < -5.0:
                flags.append(f"汉字字面比拉丁 H 矮 {cjk_vs_H_pct:+.1f}%")
            # 仅作防爆护栏参考值：汉字字面相对拉丁 H +6% 作为初筛起点，最终以游戏内实景目视拍板
            target_h = ref_H_h * 1.06
            suggested_scale_match_H106 = round(min(1.0, target_h / cjk_h), 3)
            ymin_base = cand_cjk["guo_ymin"] if cand_cjk["guo_ymin"] is not None else cand_cjk["avg_ymin"]
            ymin_after = ymin_base * suggested_scale_match_H106
            suggested_y_shift_to_zero = round(-0.015 - ymin_after, 4)

        comparisons[rlabel] = {
            "ref_hhea_span": ref_span,
            "cand_hhea_span": cand_span,
            "hhea_span_diff_pct": span_diff_pct,
            "ref_H_height": ref_H_h,
            "cand_guo_height": cand_cjk["guo_height"] if cand_cjk else None,
            "cjk_vs_H_pct": cjk_vs_H_pct,
            "suggested_align_guardrail_only": {
                "note": "仅供参考防爆护栏，严禁替代真实游戏 UI 实景目视定稿",
                "target_hhea_ascent": ref["hhea"]["ascent"],
                "target_hhea_descent": ref["hhea"]["descent"],
                "target_hhea_line_gap": 0.0,
                "suggested_cjk_scale_for_H_plus_6pct": suggested_scale_match_H106,
                "suggested_y_shift_em": suggested_y_shift_to_zero,
            },
            "flags": flags,
        }
    return comparisons


def load_corpus_codepoints(path: Path) -> set[int]:
    """从纯文本、码点列表 JSON、`{"entries": [...]}`、`{"translations": {...}}` 或 `{uid: str}` 读取非 ASCII 码点。"""
    raw = path.read_text(encoding="utf-8-sig")
    if path.suffix.lower() == ".json":
        obj = json.loads(raw)
        if isinstance(obj, list):
            cps: set[int] = set()
            for item in obj:
                if isinstance(item, int):
                    cps.add(item)
                elif isinstance(item, str) and len(item) == 1:
                    cps.add(ord(item))
            return cps
        if isinstance(obj, dict) and "entries" in obj and isinstance(obj["entries"], list):
            cps = set()
            for row in obj["entries"]:
                if not isinstance(row, dict):
                    continue
                for k in ("zh", "text", "translation"):
                    if isinstance(row.get(k), str):
                        for ch in row[k]:
                            if ord(ch) >= 0x80:
                                cps.add(ord(ch))
            return cps
        if isinstance(obj, dict) and "translations" in obj and isinstance(obj["translations"], dict):
            cps = set()
            for v in obj["translations"].values():
                if isinstance(v, str):
                    for ch in v:
                        if ord(ch) >= 0x80:
                            cps.add(ord(ch))
            return cps
        if isinstance(obj, dict):
            cps = set()
            for v in obj.values():
                if isinstance(v, str):
                    for ch in v:
                        if ord(ch) >= 0x80:
                            cps.add(ord(ch))
            if cps:
                return cps
    return {ord(ch) for ch in raw if ord(ch) >= 0x80 and not ch.isspace()}


def render_metric_strip(
    font_blobs: list[tuple[str, bytes, dict[str, Any]]],
    out_png: Path,
    *,
    font_size: int = 56,
    ref_H_em: float | None = None,
    sample_text: str = DEFAULT_SAMPLE_TEXT,
) -> None:
    """使用 Pillow 渲染带基线、参考 H 高线与 hhea 行高框的离线标尺对照图。"""
    from PIL import Image, ImageDraw, ImageFont

    if ref_H_em is None:
        for _lbl, _blob, info in font_blobs:
            hg = info["glyphs"].get("H")
            if hg and hg.get("height"):
                ref_H_em = float(hg["height"])
                break
        if ref_H_em is None:
            ref_H_em = 0.70

    row_h = int(font_size * 2.5)
    width = 1600
    height = 70 + row_h * len(font_blobs)
    img = Image.new("RGB", (width, height), (28, 25, 22))
    draw = ImageDraw.Draw(img)

    draw.text(
        (24, 20),
        f"[INTERNAL METRIC CHECK ONLY - NOT FOR USER UI DEMO] size={font_size}px | red=baseline, green={ref_H_em:.2f}em H-line, blue=hhea box",
        fill=(225, 208, 180),
    )

    for i, (label, blob, info) in enumerate(font_blobs):
        y_top = 65 + i * row_h
        y_base = y_top + int(font_size * 1.45)
        h_asc_px = info["hhea"]["ascent"] * font_size
        h_desc_px = -info["hhea"]["descent"] * font_size
        ref_H_px = ref_H_em * font_size

        bg = (38, 34, 30) if i % 2 == 0 else (32, 29, 25)
        draw.rectangle([0, y_top, width, y_top + row_h], fill=bg)
        draw.rectangle([380, y_base - h_asc_px, width - 20, y_base + h_desc_px], outline=(70, 120, 175), width=1)
        draw.line([380, y_base - ref_H_px, width - 20, y_base - ref_H_px], fill=(80, 175, 110), width=1)
        draw.line([380, y_base, width - 20, y_base], fill=(210, 80, 80), width=1)

        span = info["hhea"]["span_total"]
        guo_h = info["cjk_summary"]["guo_height"] if info.get("cjk_summary") else None
        guo_y = info["cjk_summary"]["guo_ymin"] if info.get("cjk_summary") else None
        h_val = info["glyphs"]["H"]["height"] if info["glyphs"].get("H") else None
        draw.text((20, y_top + 22), label[:34], fill=(242, 224, 195))
        draw.text((20, y_top + 48), f"span={span:.3f}  H={h_val if h_val is not None else '-'}", fill=(180, 168, 150))
        draw.text(
            (20, y_top + 72),
            f"国={guo_h:.3f} (ymin={guo_y:+.3f})" if guo_h is not None else "Latin only",
            fill=(180, 168, 150),
        )

        try:
            pil_font = ImageFont.truetype(io.BytesIO(blob), size=font_size)
            draw.text((395, y_base), sample_text, font=pil_font, fill=(240, 232, 218), anchor="ls")
        except Exception as e:
            draw.text((395, y_base - 24), f"[render err: {e}]", fill=(230, 110, 110))

    out_png.parent.mkdir(parents=True, exist_ok=True)
    img.save(out_png)


def format_markdown_table(refs: list[dict[str, Any]], cands: list[dict[str, Any]]) -> str:
    lines = [
        "| 角色 | 字体 | 格式 | `hhea` (asc/desc/lg → span) | `OS/2` (useTypo / typo / win) | `H` 高 | `国` (ymin~ymax / 高) | CJK数 | 语料缺字 | 许可提示 | 告警 |",
        "|---|---|---|---|---|---|---|---|---|---|---|",
    ]
    for role, group in (("基准", refs), ("候选", cands)):
        for it in group:
            h = it["hhea"]
            o = it["os2"]
            H_g = it["glyphs"].get("H")
            H_str = f"{H_g['height']:.3f}" if H_g else "-"
            cs = it.get("cjk_summary")
            guo_str = (
                f"{cs['guo_ymin']:+.3f}~{cs['guo_ymax']:+.3f} / {cs['guo_height']:.3f}"
                if cs and cs.get("guo_height") is not None
                else "-"
            )
            os2_str = f"{o.get('use_typo_metrics')} / {o.get('typo_span', 0):.3f} / {o.get('win_span', 0):.3f}" if o else "-"
            miss = it["coverage"].get("corpus_missing_count")
            miss_str = str(miss) if miss is not None else "-"
            lic_str = it.get("license_hint", {}).get("hint", "-")
            warns = list(it.get("anomalies", []))
            for rlbl, cmp_res in it.get("comparisons", {}).items():
                for f in cmp_res.get("flags", []):
                    warns.append(f"vs {rlbl}: {f}")
            warn_str = "; ".join(warns) if warns else "OK"
            lines.append(
                f"| {role} | {it['label']} | {it['format']} | "
                f"`{h['ascent']:+.3f}/{h['descent']:+.3f}/{h['line_gap']:.3f}` → **{h['span_total']:.3f}** | "
                f"`{os2_str}` | `{H_str}` | `{guo_str}` | {it['coverage']['cjk_total']} | {miss_str} | `{lic_str}` | {warn_str} |"
            )
    return "\n".join(lines)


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
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--ref", action="append", default=[], help="基准字体（[Label=]path[::pck_entry][#ttc]）")
    ap.add_argument("--cand", action="append", default=[], help="候选/待测字体（[Label=]path[::pck_entry][#ttc]）")
    ap.add_argument("--corpus-file", action="append", default=[], help="目标语料文本或译文 JSON（可重复，用于核算缺字）")
    ap.add_argument("--out-json", type=Path, default=None, help="输出完整 JSON 体检报告")
    ap.add_argument("--out-md", type=Path, default=None, help="输出 Markdown 对比摘要表")
    ap.add_argument("--render-strip", type=Path, default=None, help="可选：输出离线标尺对照 PNG（仅供内部初筛度量与硬伤，严禁代替实机多界面选型演示）")
    ap.add_argument("--sample-text", default=DEFAULT_SAMPLE_TEXT, help="标尺图自定义示例文本")
    a = ap.parse_args(argv)

    if not a.ref and not a.cand:
        ap.error("至少提供一个 --ref 或 --cand 字体")

    corpus_cps: set[int] | None = None
    if a.corpus_file:
        corpus_cps = set()
        for cf in a.corpus_file:
            corpus_cps |= load_corpus_codepoints(Path(cf))

    refs_res: list[dict[str, Any]] = []
    cands_res: list[dict[str, Any]] = []
    strip_items: list[tuple[str, bytes, dict[str, Any]]] = []

    for spec in a.ref:
        lbl, blob, meta = load_font_spec(spec)
        info = analyze_font_bytes(lbl, blob, meta, corpus_cps=None)
        refs_res.append(info)
        strip_items.append((f"[REF] {lbl}", blob, info))

    for spec in a.cand:
        lbl, blob, meta = load_font_spec(spec)
        info = analyze_font_bytes(lbl, blob, meta, corpus_cps=corpus_cps)
        if refs_res:
            info["comparisons"] = compare_against_refs(info, refs_res)
        cands_res.append(info)
        strip_items.append((lbl, blob, info))

    md = format_markdown_table(refs_res, cands_res)
    print(md)

    report = {
        "schema_version": 1,
        "corpus_non_ascii_count": len(corpus_cps) if corpus_cps is not None else None,
        "references": refs_res,
        "candidates": cands_res,
    }
    if a.out_json:
        a.out_json.parent.mkdir(parents=True, exist_ok=True)
        a.out_json.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8", newline="\n")
    if a.out_md:
        a.out_md.parent.mkdir(parents=True, exist_ok=True)
        a.out_md.write_text(md + "\n", encoding="utf-8", newline="\n")
    if a.render_strip:
        render_metric_strip(strip_items, a.render_strip, sample_text=a.sample_text)
    return 0


if __name__ == "__main__":
    sys.exit(main())
