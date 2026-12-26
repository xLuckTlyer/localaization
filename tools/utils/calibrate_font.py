#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""calibrate_font.py -- 通用开源中文字体垂直度量、基线与字面大小校准工具（基于 fontTools）。

重要原则：本工具输出参数仅作「防爆护栏」与实景迭代手段，最终观感须以真实游戏 UI 实景目视拍板，
严禁按纯公式硬匹配跳过实看。

工程细节与功能：
- 支持 `.ttf`（glyf）与 `.otf`（CFF 1.0），也支持从可变字体（如含 `fvar` 表的 VF）按 `--weight`
  静态实例化后再校准；
- 支持三项独立可控校准：
  1. **字面等比缩放（`--scale`）**：通过调整 `head.unitsPerEm`（`round(orig_upm / scale)`），
     对 TTF 与 CFF/OTF 均无损同步缩放全部轮廓与 `hmtx` 步进宽度，保留原始曲线与 hinting；
  2. **基线垂直微移（`--y-shift`，单位 em，正值上移）**：
     - TTF（`glyf`）：直接平移轮廓坐标与非 1.0 Y 缩放复合字形偏移并重算 `head` 包围盒；
     - CFF 1.0（`CFF `）：使用 `TransformPen` + `T2CharStringPen` 平移轮廓；CID-keyed CFF 通过
       整型 `tt.getGlyphID(gname)` 查询 `FDSelect` 获取对应 `Private` 字典；
  3. **三表垂直度量统一对齐（`--line-height` + `--asc-ratio`）**：
     - 同步改写 `hhea`（`ascent` / `descent` / `lineGap=0`）、`OS/2`（`sTypoAscender` /
       `sTypoDescender` / `sTypoLineGap=0`、`usWinAscent` / `usWinDescent` 直接对齐目标 `hhea`
       而非取 `head.yMax/yMin` 极值，防止超大字库极值符号令 `usWin` 异常膨胀）；
     - 仅在 `OS/2.version >= 4` 时设置 `USE_TYPO_METRICS`（`fsSelection |= 0x80`），防止旧表越界；
  4. 可选更新 `name` 表字族/字重名称（`--family-suffix` / `--subfamily`），保留原版权与许可字段，
     便于履行 `IPA Font License 1.0` / `SIL OFL` 等衍生改名要求。

用法示例：
    python calibrate_font.py \
        --in-font path/to/source.ttf \
        --out-font path/to/calibrated.ttf \
        --line-height 1.32 --asc-ratio 0.782 --scale 0.94 --y-shift 0.05 \
        --family-suffix "ZH-Cal"
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

from fontTools.pens.t2CharStringPen import T2CharStringPen
from fontTools.pens.transformPen import TransformPen
from fontTools.ttLib import TTFont
from fontTools.varLib import instancer


def _shift_glyf_y(tt: TTFont, dy_units: int) -> None:
    if dy_units == 0:
        return
    glyf = tt["glyf"]
    for gname in tt.getGlyphOrder():
        g = glyf[gname]
        if g.numberOfContours > 0:
            coords = g.coordinates
            for i in range(len(coords)):
                x, y = coords[i]
                coords[i] = (x, y + dy_units)
            g.yMin = (g.yMin or 0) + dy_units
            g.yMax = (g.yMax or 0) + dy_units
        elif g.isComposite():
            # Simple component glyphs are already shifted by +dy_units.
            # Compensate non-1.0 Y scale so the composite shifts by exactly +dy_units.
            for comp in g.components:
                if hasattr(comp, "transform") and comp.transform is not None:
                    sy = comp.transform[1][1]
                    if abs(sy - 1.0) > 1e-4 and hasattr(comp, "y"):
                        comp.y = int(round(comp.y + dy_units * (1.0 - sy)))
    ymin_all, ymax_all = 0, 0
    for gname in tt.getGlyphOrder():
        g = glyf[gname]
        if g.isComposite():
            g.recalcBounds(glyf)
        if g.numberOfContours != 0:
            ymin_all = min(ymin_all, g.yMin)
            ymax_all = max(ymax_all, g.yMax)
    tt["head"].yMin = ymin_all
    tt["head"].yMax = ymax_all


def _shift_cff_y(tt: TTFont, dy_units: int) -> None:
    if dy_units == 0:
        return
    cff = tt["CFF "].cff
    top = cff.topDictIndex[0]
    cs_index = top.CharStrings
    gs = tt.getGlyphSet()
    hmtx = tt["hmtx"].metrics
    is_cid = hasattr(top, "FDArray") and hasattr(top, "FDSelect")
    t = (1, 0, 0, 1, 0, dy_units)
    for gname in tt.getGlyphOrder():
        if gname not in cs_index:
            continue
        adv = hmtx.get(gname, (0, 0))[0]
        pen = T2CharStringPen(adv, gs)
        tpen = TransformPen(pen, t)
        gs[gname].draw(tpen)
        if is_cid:
            # CID-keyed CFF 的 FDSelect 以整型 GlyphID 索引，不能直接传字形名字符串
            fd_idx = top.FDSelect[tt.getGlyphID(gname)]
            priv = top.FDArray[fd_idx].Private
        else:
            priv = getattr(top, "Private", None)
        cs_index[gname] = pen.getCharString(private=priv, globalSubrs=cff.GlobalSubrs)
    tt["head"].yMin += dy_units
    tt["head"].yMax += dy_units


def _update_name_records(
    tt: TTFont,
    family_suffix: str | None,
    subfamily: str | None,
    *,
    instantiated_vf: bool = False,
) -> None:
    if "name" not in tt or (not family_suffix and not subfamily):
        return
    name_tbl = tt["name"]
    orig_family = None
    for nr in name_tbl.names:
        if nr.nameID == 1:
            try:
                orig_family = nr.toUnicode().strip()
                break
            except Exception:
                pass
    if not orig_family:
        orig_family = "CalibratedFont"
    # 部分 VF 默认实例在 nameID=1 携带 ExtraLight 后缀；仅在确实执行 VF 实例化且指定 subfamily 时清理
    if instantiated_vf and subfamily and orig_family.endswith(" ExtraLight"):
        orig_family = orig_family[: -len(" ExtraLight")].strip()
    new_family = f"{orig_family} {family_suffix}".strip() if family_suffix else orig_family
    new_sub = subfamily or "Regular"
    new_full = new_family if new_sub == "Regular" else f"{new_family} {new_sub}"
    new_ps = "".join(ch for ch in f"{new_family}-{new_sub}" if ch.isalnum() or ch in "-_")[:63]

    updates = {1: new_family, 2: new_sub, 4: new_full, 6: new_ps, 16: new_family, 17: new_sub}
    for nr in name_tbl.names:
        if nr.nameID in updates:
            try:
                nr.string = updates[nr.nameID].encode(nr.getEncoding())
            except Exception:
                pass


def calibrate_font(
    in_font: Path,
    out_font: Path,
    *,
    weight: int | None = None,
    line_height: float | None = None,
    asc_ratio: float = 0.782,
    scale: float = 1.0,
    y_shift_em: float = 0.0,
    use_typo_metrics: bool = True,
    family_suffix: str | None = None,
    subfamily: str | None = None,
) -> dict[str, Any]:
    """对字体执行静态化（如为 VF）、字面缩放、基线平移与三表垂直度量统一，返回校准摘要。"""
    if line_height is not None and not (0.5 <= line_height <= 3.0):
        raise ValueError(f"line_height 超出安全范围 (0.5..3.0): {line_height}")
    if not (0.1 <= asc_ratio <= 0.99):
        raise ValueError(f"asc_ratio 超出安全范围 (0.1..0.99): {asc_ratio}")
    if not (0.5 <= scale <= 1.5):
        raise ValueError(f"scale 超出安全范围 (0.5..1.5): {scale}")

    tt = TTFont(str(in_font))
    try:
        instantiated_vf = False
        if weight is not None and "fvar" in tt:
            instancer.instantiateVariableFont(tt, {"wght": weight}, inplace=True, updateFontNames=False)
            for tbl in ("STAT", "HVAR", "VVAR", "MVAR", "avar"):
                if tbl in tt:
                    del tt[tbl]
            if "OS/2" in tt:
                tt["OS/2"].usWeightClass = int(weight)
            instantiated_vf = True

        orig_upm = int(tt["head"].unitsPerEm)
        is_cff = "CFF " in tt

        # 1. Scale via UPM (lossless for both TTF & CFF/OTF; scales glyph outlines & hmtx advances together)
        if abs(scale - 1.0) > 1e-4:
            new_upm = int(round(orig_upm / scale))
            tt["head"].unitsPerEm = new_upm
        else:
            new_upm = orig_upm

        # 2. Baseline Y shift (in final em units)
        dy_units = int(round(y_shift_em * new_upm))
        if dy_units != 0:
            if is_cff:
                _shift_cff_y(tt, dy_units)
            elif "glyf" in tt:
                _shift_glyf_y(tt, dy_units)
            else:
                raise ValueError("仅支持 TTF(glyf) 或 CFF(1.0) 字体的基线平移（不支持 CFF2）")

        # 3. Harmonize hhea + OS/2 vertical metrics
        if line_height is not None:
            asc = int(round(line_height * asc_ratio * new_upm))
            desc = -int(round(line_height * (1.0 - asc_ratio) * new_upm))
            tt["hhea"].ascent = asc
            tt["hhea"].descent = desc
            tt["hhea"].lineGap = 0
            if "OS/2" in tt:
                os2 = tt["OS/2"]
                os2.sTypoAscender = asc
                os2.sTypoDescender = desc
                os2.sTypoLineGap = 0
                os2.usWinAscent = asc
                os2.usWinDescent = -desc
                if getattr(os2, "version", 0) >= 4:
                    if use_typo_metrics:
                        os2.fsSelection |= 0x80
                    else:
                        os2.fsSelection &= ~0x80

        if family_suffix or subfamily:
            _update_name_records(tt, family_suffix, subfamily, instantiated_vf=instantiated_vf)

        out_font.parent.mkdir(parents=True, exist_ok=True)
        tt.save(str(out_font))

        h = tt["hhea"]
        os2_ver = int(getattr(tt["OS/2"], "version", 0)) if "OS/2" in tt else None
        use_typo_now = bool(tt["OS/2"].fsSelection & 0x80) if "OS/2" in tt else None
        return {
            "in_font": str(in_font),
            "out_font": str(out_font),
            "format": "CFF/OTF" if is_cff else ("CFF2/OTF" if "CFF2" in tt else "TTF/glyf"),
            "orig_upm": orig_upm,
            "new_upm": new_upm,
            "effective_scale": round(orig_upm / new_upm, 4),
            "y_shift_em": y_shift_em,
            "dy_units": dy_units,
            "hhea_ascent_em": round(h.ascent / new_upm, 4),
            "hhea_descent_em": round(h.descent / new_upm, 4),
            "hhea_span_em": round((h.ascent - h.descent + h.lineGap) / new_upm, 4),
            "os2_version": os2_ver,
            "use_typo_metrics": use_typo_now,
            "out_bytes": out_font.stat().st_size,
        }
    finally:
        tt.close()


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--in-font", type=Path, required=True)
    ap.add_argument("--out-font", type=Path, required=True)
    ap.add_argument("--weight", type=int, default=None, help="若为可变字体，先静态实例化到该 wght")
    ap.add_argument("--line-height", type=float, default=None, help="目标行高跨度（相对 em，如 1.25 / 1.38）")
    ap.add_argument("--asc-ratio", type=float, default=0.782, help="ascent 占总行高比例（默认 0.782，按基准字体 ascent/(ascent-descent) 设定）")
    ap.add_argument("--scale", type=float, default=1.0, help="字面等比缩放比例（通过 UPM 调整，范围 0.5..1.5）")
    ap.add_argument("--y-shift", type=float, default=0.0, help="基线上移量（em，正值上移）")
    ap.add_argument("--family-suffix", default=None, help="衍生字体族名后缀（用于合规改名）")
    ap.add_argument("--subfamily", default=None, help="衍生字重子族名（如 Regular）")
    a = ap.parse_args(argv)

    res = calibrate_font(
        a.in_font,
        a.out_font,
        weight=a.weight,
        line_height=a.line_height,
        asc_ratio=a.asc_ratio,
        scale=a.scale,
        y_shift_em=a.y_shift,
        family_suffix=a.family_suffix,
        subfamily=a.subfamily,
    )
    print(json.dumps(res, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
