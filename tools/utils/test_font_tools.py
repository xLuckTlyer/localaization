#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Offline unit tests for shared font tools (`audit_font_metrics.py` & `calibrate_font.py`).

Uses `fontTools.fontBuilder.FontBuilder` to synthesize tiny TTF and CFF/OTF fonts in a
temporary directory — zero external game files, zero committed font binaries.
"""

from __future__ import annotations

import contextlib
import io
import json
import sys
import tempfile
import unittest
from pathlib import Path

from fontTools.fontBuilder import FontBuilder
from fontTools.pens.t2CharStringPen import T2CharStringPen
from fontTools.pens.ttGlyphPen import TTGlyphPen
from fontTools.ttLib import TTFont
from fontTools.ttLib.tables import ttProgram

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

import audit_font_metrics as AFM  # noqa: E402
import calibrate_font as CF  # noqa: E402


def _rect_ttf(x0: int, y0: int, x1: int, y1: int):
    pen = TTGlyphPen(None)
    pen.moveTo((x0, y0))
    pen.lineTo((x0, y1))
    pen.lineTo((x1, y1))
    pen.lineTo((x1, y0))
    pen.closePath()
    return pen.glyph()


def _rect_cff(adv: int, x0: int, y0: int, x1: int, y1: int):
    pen = T2CharStringPen(adv, None)
    pen.moveTo((x0, y0))
    pen.lineTo((x0, y1))
    pen.lineTo((x1, y1))
    pen.lineTo((x1, y0))
    pen.closePath()
    return pen.getCharString()


def _build_synthetic_ttf(
    out_path: Path,
    *,
    upm: int = 1000,
    ascent: int = 970,
    descent: int = -270,
    line_gap: int = 0,
    os2_version: int = 4,
    typo_descent: int | None = None,
    win_ascent: int | None = None,
    win_descent: int | None = None,
    centered_punct: bool = False,
    license_text: str | None = "This Font Software is licensed under the SIL Open Font License, Version 1.1.",
    h_box: tuple[int, int, int, int] = (80, 0, 620, 700),
    cjk_box: tuple[int, int, int, int] = (100, -80, 900, 770),
    include_cjk: bool = True,
) -> Path:
    cmap = {ord("H"): "H", ord("x"): "x", ord("p"): "p", ord("g"): "g", ord("0"): "zero", ord("3"): "three"}
    glyph_order = [".notdef", "H", "x", "p", "g", "zero", "three"]
    glyphs = {
        ".notdef": _rect_ttf(50, 0, 450, 700),
        "H": _rect_ttf(*h_box),
        "x": _rect_ttf(80, h_box[1], 520, h_box[1] + 500),
        "p": _rect_ttf(80, h_box[1] - 200, 520, h_box[1] + 500),
        "g": _rect_ttf(80, h_box[1] - 200, 520, h_box[1] + 500),
        "zero": _rect_ttf(80, h_box[1], 560, h_box[3] - 20),
        "three": _rect_ttf(80, h_box[1], 560, h_box[3] - 20),
    }
    metrics = {g: (700, 50) for g in glyph_order}

    if include_cjk:
        for name, ch in (("uni56FD", "国"), ("uni6C38", "永"), ("uni4E00", "一"), ("uni4E2D", "中")):
            cmap[ord(ch)] = name
            glyph_order.append(name)
            glyphs[name] = _rect_ttf(*cjk_box)
            metrics[name] = (1000, cjk_box[0])
        punct_specs = (
            ("comma_full", "，", (400, 260, 560, 540) if centered_punct else (80, -110, 230, 170)),
            ("period_full", "。", (360, 240, 640, 520) if centered_punct else (40, -80, 290, 170)),
            ("ideog_comma", "、", (350, 250, 580, 490) if centered_punct else (50, -70, 280, 160)),
        )
        for name, ch, box in punct_specs:
            cmap[ord(ch)] = name
            glyph_order.append(name)
            glyphs[name] = _rect_ttf(*box)
            metrics[name] = (1000, box[0])

    fb = FontBuilder(upm, isTTF=True)
    fb.setupGlyphOrder(glyph_order)
    fb.setupCharacterMap(cmap)
    fb.setupGlyf(glyphs)
    fb.setupHorizontalMetrics(metrics)
    fb.setupHorizontalHeader(ascent=ascent, descent=descent, lineGap=line_gap)
    name_dict = {
        "copyright": "Copyright (c) 2026 Synthetic Test",
        "familyName": "SynthTest",
        "styleName": "Regular",
        "fullName": "SynthTest Regular",
        "psName": "SynthTest-Regular",
    }
    if license_text is not None:
        name_dict["licenseDescription"] = license_text
    fb.setupNameTable(name_dict)
    fb.setupOS2(
        version=os2_version,
        sTypoAscender=ascent,
        sTypoDescender=descent if typo_descent is None else typo_descent,
        sTypoLineGap=line_gap,
        usWinAscent=ascent if win_ascent is None else win_ascent,
        usWinDescent=(-descent) if win_descent is None else win_descent,
    )
    fb.setupPost()
    fb.save(str(out_path))
    return out_path


def _build_synthetic_cff(out_path: Path, *, upm: int = 1000) -> Path:
    glyph_order = [".notdef", "H", "uni56FD"]
    cmap = {ord("H"): "H", ord("国"): "uni56FD"}
    charstrings = {
        ".notdef": _rect_cff(500, 50, 0, 450, 700),
        "H": _rect_cff(700, 80, 0, 620, 700),
        "uni56FD": _rect_cff(1000, 100, -80, 900, 820),
    }
    metrics = {".notdef": (500, 50), "H": (700, 80), "uni56FD": (1000, 100)}

    fb = FontBuilder(upm, isTTF=False)
    fb.setupGlyphOrder(glyph_order)
    fb.setupCharacterMap(cmap)
    fb.setupCFF(psName="SynthCFF-Regular", fontInfo={"FullName": "SynthCFF Regular"}, charStringsDict=charstrings, privateDict={})
    fb.setupHorizontalMetrics(metrics)
    fb.setupHorizontalHeader(ascent=880, descent=-120, lineGap=0)
    fb.setupNameTable({
        "copyright": "Copyright (c) 2026 Synthetic CFF",
        "familyName": "SynthCFF",
        "styleName": "Regular",
        "fullName": "SynthCFF Regular",
        "psName": "SynthCFF-Regular",
        "licenseDescription": "IPA Font License Agreement v1.0",
    })
    fb.setupOS2(
        version=4,
        sTypoAscender=880,
        sTypoDescender=-120,
        sTypoLineGap=0,
        usWinAscent=880,
        usWinDescent=120,
    )
    fb.setupPost()
    fb.save(str(out_path))
    return out_path


class TestFontTools(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory(prefix="font_tools_test_")
        self.tmp = Path(self._tmp.name)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_audit_detects_centered_punct_typo_desc_and_missing_license(self) -> None:
        ref_ttf = _build_synthetic_ttf(self.tmp / "ref.ttf", include_cjk=False)
        tw_ttf = _build_synthetic_ttf(
            self.tmp / "tw_bad.ttf",
            ascent=1150,
            descent=-300,
            typo_descent=492,
            win_ascent=2000,
            win_descent=500,
            centered_punct=True,
            license_text=None,
        )
        corpus = self.tmp / "corpus.json"
        corpus.write_text(json.dumps({"entries": [{"zh": "国中缺"}]}, ensure_ascii=False), encoding="utf-8")

        out_json = self.tmp / "report.json"
        out_md = self.tmp / "report.md"
        with contextlib.redirect_stdout(io.StringIO()):
            rc = AFM.main([
                "--ref", f"Ref={ref_ttf}",
                "--cand", f"BadTW={tw_ttf}",
                "--corpus-file", str(corpus),
                "--out-json", str(out_json),
                "--out-md", str(out_md),
            ])
        self.assertEqual(rc, 0)
        rep = json.loads(out_json.read_text(encoding="utf-8"))
        cand = rep["candidates"][0]
        anoms = " | ".join(cand["anomalies"])
        self.assertIn("港台居中标点", anoms)
        self.assertIn("sTypoDescender", anoms)
        self.assertIn("missing_license_field", anoms)
        self.assertIn("usWin", anoms)
        self.assertEqual(cand["coverage"]["corpus_missing_count"], 1)
        self.assertIn("suggested_align_guardrail_only", cand["comparisons"]["Ref"])
        self.assertIn("hhea 行高偏差", " | ".join(cand["comparisons"]["Ref"]["flags"]))
        self.assertTrue(out_md.is_file())
        self.assertIn("missing_license_field", out_md.read_text(encoding="utf-8"))

    def test_audit_passes_clean_gb_punct_and_detects_ofl_ipa(self) -> None:
        ofl_ttf = _build_synthetic_ttf(self.tmp / "ofl.ttf", centered_punct=False)
        ipa_cff = _build_synthetic_cff(self.tmp / "ipa.otf")
        ipa_url_ttf = _build_synthetic_ttf(
            self.tmp / "ipa_url.ttf",
            license_text="https://opensource.org/licenses/IPA/",
        )
        ofl_info = AFM.analyze_font_bytes("OFL", ofl_ttf.read_bytes(), {"source": str(ofl_ttf)})
        ipa_info = AFM.analyze_font_bytes("IPA", ipa_cff.read_bytes(), {"source": str(ipa_cff)})
        ipa_url_info = AFM.analyze_font_bytes("IPA-URL", ipa_url_ttf.read_bytes(), {"source": str(ipa_url_ttf)})
        self.assertEqual(ofl_info["license_hint"]["hint"], "SIL-OFL")
        self.assertEqual(ipa_info["license_hint"]["hint"], "IPA-1.0")
        self.assertEqual(ipa_url_info["license_hint"]["hint"], "IPA-1.0")
        self.assertFalse(any("港台居中标点" in a for a in ofl_info["anomalies"]))

    def test_audit_render_strip_uses_ref_H(self) -> None:
        ref_ttf = _build_synthetic_ttf(self.tmp / "ref.ttf", include_cjk=False)
        cand_ttf = _build_synthetic_ttf(self.tmp / "cand.ttf", include_cjk=True)
        out_png = self.tmp / "strip.png"
        with contextlib.redirect_stdout(io.StringIO()):
            rc = AFM.main([
                "--ref", f"Ref={ref_ttf}",
                "--cand", f"Cand={cand_ttf}",
                "--render-strip", str(out_png),
                "--sample-text", "Hpxg 国永一中",
            ])
        self.assertEqual(rc, 0)
        self.assertTrue(out_png.is_file())
        self.assertGreater(out_png.stat().st_size, 1000)

    def test_calibrate_ttf_upm_shift_metrics_name_and_os2_version_guard(self) -> None:
        in_v3 = _build_synthetic_ttf(self.tmp / "in_v3.ttf", os2_version=3)
        out_v3 = self.tmp / "out_v3.ttf"
        res_v3 = CF.calibrate_font(
            in_v3,
            out_v3,
            line_height=1.25,
            asc_ratio=0.78,
            scale=0.94,
            y_shift_em=0.05,
            family_suffix="CalTest",
        )
        self.assertEqual(res_v3["new_upm"], round(1000 / 0.94))
        self.assertFalse(res_v3["use_typo_metrics"])
        self.assertAlmostEqual(res_v3["hhea_span_em"], 1.25, delta=0.005)
        with TTFont(str(out_v3)) as tt:
            # License record preserved while family renamed
            lic = [nr.toUnicode() for nr in tt["name"].names if nr.nameID == 13]
            fam = [nr.toUnicode() for nr in tt["name"].names if nr.nameID == 1]
            self.assertTrue(any("SIL Open Font License" in s for s in lic))
            self.assertTrue(any("CalTest" in s for s in fam))
            # usWin matches hhea rather than raw extreme bounds
            self.assertEqual(tt["OS/2"].usWinAscent, tt["hhea"].ascent)
            self.assertEqual(tt["OS/2"].usWinDescent, -tt["hhea"].descent)
            # Glyph shifted upward by dy_units
            self.assertEqual(tt["glyf"]["uni56FD"].yMin, -80 + res_v3["dy_units"])

        in_v4 = _build_synthetic_ttf(self.tmp / "in_v4.ttf", os2_version=4)
        out_v4 = self.tmp / "out_v4.ttf"
        res_v4 = CF.calibrate_font(in_v4, out_v4, line_height=1.38, asc_ratio=0.782, scale=1.03)
        self.assertTrue(res_v4["use_typo_metrics"])
        self.assertAlmostEqual(res_v4["hhea_span_em"], 1.38, delta=0.005)
        self.assertEqual(res_v4["new_upm"], round(1000 / 1.03))

    def test_calibrate_cff_upm_and_y_shift(self) -> None:
        in_cff = _build_synthetic_cff(self.tmp / "in.otf")
        out_cff = self.tmp / "out.otf"
        res = CF.calibrate_font(in_cff, out_cff, line_height=1.30, asc_ratio=0.80, scale=0.95, y_shift_em=0.04)
        self.assertEqual(res["format"], "CFF/OTF")
        self.assertEqual(res["new_upm"], round(1000 / 0.95))
        self.assertTrue(res["use_typo_metrics"])
        info = AFM.analyze_font_bytes("CalCFF", out_cff.read_bytes(), {"source": str(out_cff)})
        self.assertAlmostEqual(info["hhea"]["span_total"], 1.30, delta=0.005)
        # Original '国' ymin=-80 units; after +dy_units normalized by new_upm
        expected_ymin = round((-80 + res["dy_units"]) / res["new_upm"], 4)
        self.assertAlmostEqual(info["cjk_summary"]["guo_ymin"], expected_ymin, delta=0.002)

    def test_calibrate_validation_guards(self) -> None:
        in_ttf = _build_synthetic_ttf(self.tmp / "g.ttf")
        out_ttf = self.tmp / "g_out.ttf"
        with self.assertRaises(ValueError):
            CF.calibrate_font(in_ttf, out_ttf, scale=2.0)
        with self.assertRaises(ValueError):
            CF.calibrate_font(in_ttf, out_ttf, line_height=138.0)
        with self.assertRaises(ValueError):
            CF.calibrate_font(in_ttf, out_ttf, asc_ratio=1.2)

    def test_winding_audit_and_fix_clears_stale_hinting(self) -> None:
        # 合成含两类绕向缺陷的极小 TTF：
        # 1) 「回」(U+56DE)：外框 CW + 内孔也错画成 CW（FreeType 填实心块 ■）+ 带非空 TrueType hinting；
        # 2) 「丽」(U+4E3D)：外轮廓错画成 CCW（embolden 下反向收缩）+ 带非空 TrueType hinting。
        pen_hui = TTGlyphPen(None)
        # outer CW
        pen_hui.moveTo((100, 0))
        pen_hui.lineTo((100, 700))
        pen_hui.lineTo((800, 700))
        pen_hui.lineTo((800, 0))
        pen_hui.closePath()
        # inner hole WRONG CW (should be CCW)
        pen_hui.moveTo((220, 120))
        pen_hui.lineTo((220, 580))
        pen_hui.lineTo((680, 580))
        pen_hui.lineTo((680, 120))
        pen_hui.closePath()
        g_hui = pen_hui.glyph()
        g_hui.program = ttProgram.Program()
        g_hui.program.fromBytecode(b"\x00")  # dummy SVTCA[y] hinting byte

        pen_li = TTGlyphPen(None)
        # outer WRONG CCW (should be CW)
        pen_li.moveTo((100, 0))
        pen_li.lineTo((800, 0))
        pen_li.lineTo((800, 700))
        pen_li.lineTo((100, 700))
        pen_li.closePath()
        g_li = pen_li.glyph()
        g_li.program = ttProgram.Program()
        g_li.program.fromBytecode(b"\x00")

        bad_ttf = self.tmp / "bad_winding.ttf"
        fb = FontBuilder(1000, isTTF=True)
        fb.setupGlyphOrder([".notdef", "H", "uni56DE", "uni4E3D"])
        fb.setupCharacterMap({ord("H"): "H", ord("回"): "uni56DE", ord("丽"): "uni4E3D"})
        fb.setupGlyf({
            ".notdef": _rect_ttf(50, 0, 450, 700),
            "H": _rect_ttf(80, 0, 620, 700),
            "uni56DE": g_hui,
            "uni4E3D": g_li,
        })
        fb.setupHorizontalMetrics({".notdef": (500, 50), "H": (700, 80), "uni56DE": (1000, 100), "uni4E3D": (1000, 100)})
        fb.setupHorizontalHeader(ascent=900, descent=-200, lineGap=0)
        fb.setupNameTable({"familyName": "BadWind", "styleName": "Regular", "licenseDescription": "SIL Open Font License 1.1"})
        fb.setupOS2(version=4, sTypoAscender=900, sTypoDescender=-200, sTypoLineGap=0, usWinAscent=900, usWinDescent=200)
        fb.setupPost()
        fb.save(str(bad_ttf))

        # 1) audit_font_metrics 自动检出绕向异常
        info_before = AFM.analyze_font_bytes("BadWind", bad_ttf.read_bytes(), {"source": str(bad_ttf)})
        self.assertEqual(info_before["winding_audit"]["issue_count"], 2)
        self.assertTrue(any("轮廓绕向异常" in a for a in info_before["anomalies"]))

        # 2) calibrate_font(..., fix_winding=True) 自动翻转绕向并清空失效 hinting
        fixed_ttf = self.tmp / "fixed_winding.ttf"
        res = CF.calibrate_font(bad_ttf, fixed_ttf, fix_winding=True)
        self.assertEqual(res["winding_fix"]["fixed_glyphs"], 2)

        info_after = AFM.analyze_font_bytes("FixedWind", fixed_ttf.read_bytes(), {"source": str(fixed_ttf)})
        self.assertEqual(info_after["winding_audit"]["issue_count"], 0)
        self.assertFalse(any("轮廓绕向异常" in a for a in info_after["anomalies"]))
        with TTFont(str(fixed_ttf)) as tt:
            self.assertEqual(tt["glyf"]["uni56DE"].program.getBytecode(), b"")
            self.assertEqual(tt["glyf"]["uni4E3D"].program.getBytecode(), b"")

    def test_audit_visual_center_allows_aligned_comfort_cjk_and_flags_float_or_sink(self) -> None:
        # 基准拉丁字体：H=[0..0.70] (ctr=+0.35), digits=[0..0.68] (ctr=+0.34) -> ref_visual_center=+0.345
        ref_ttf = _build_synthetic_ttf(self.tmp / "ref.ttf", include_cjk=False)
        ref_info = AFM.analyze_font_bytes("Ref", ref_ttf.read_bytes(), {"source": str(ref_ttf)})
        self.assertAlmostEqual(ref_info["latin_summary"]["ref_visual_center"], 0.345, delta=0.002)

        # 1) 正常舒适字高 CJK：ymin=-0.080, ymax=+0.770 (h=0.850, ctr=+0.345) -> 与基准中线完全齐平，绝不误报“基线下沉”
        comfort_ok = _build_synthetic_ttf(
            self.tmp / "comfort_ok.ttf",
            h_box=(80, 0, 620, 700),
            cjk_box=(100, -80, 900, 770),
        )
        ok_info = AFM.analyze_font_bytes("ComfortOK", comfort_ok.read_bytes(), {"source": str(comfort_ok)})
        ok_cmp = AFM.compare_against_refs(ok_info, [ref_info])["Ref"]
        self.assertAlmostEqual(ok_info["cjk_summary"]["avg_center"], 0.345, delta=0.002)
        self.assertEqual(ok_info["anomalies"], [])
        self.assertFalse(any("视觉中线" in f for f in ok_cmp["flags"]))
        self.assertAlmostEqual(ok_cmp["suggested_align_guardrail_only"]["suggested_y_shift_center_no_scale_em"], 0.0, delta=0.002)

        # 2) 被机械抬平 ymin 的上浮 CJK：H.ymin=+0.060, CJK=[-0.005..+0.845] (ctr=+0.420)
        floating = _build_synthetic_ttf(
            self.tmp / "floating.ttf",
            h_box=(80, 60, 620, 760),
            cjk_box=(100, -5, 900, 845),
        )
        fl_info = AFM.analyze_font_bytes("Floating", floating.read_bytes(), {"source": str(floating)})
        fl_cmp = AFM.compare_against_refs(fl_info, [ref_info])["Ref"]
        fl_anoms = " | ".join(fl_info["anomalies"])
        fl_flags = " | ".join(fl_cmp["flags"])
        self.assertIn("汉字视觉中线偏高", fl_anoms)
        self.assertIn("拉丁 H 底边偏离基线", fl_anoms)
        self.assertIn("汉字视觉中线高于基准", fl_flags)
        # 应给出约 -0.075 em 的下移护栏建议（而不是把 ymin 压到 0）
        self.assertAlmostEqual(
            fl_cmp["suggested_align_guardrail_only"]["suggested_y_shift_center_no_scale_em"],
            -0.075,
            delta=0.003,
        )

        # 3) 真下沉 CJK：[-0.220..+0.630] (ctr=+0.205) -> 应准确告警偏低并给正值上移建议
        sunken = _build_synthetic_ttf(
            self.tmp / "sunken.ttf",
            h_box=(80, 0, 620, 700),
            cjk_box=(100, -220, 900, 630),
        )
        sk_info = AFM.analyze_font_bytes("Sunken", sunken.read_bytes(), {"source": str(sunken)})
        sk_cmp = AFM.compare_against_refs(sk_info, [ref_info])["Ref"]
        self.assertIn("汉字视觉中线偏低", " | ".join(sk_info["anomalies"]))
        self.assertIn("汉字视觉中线低于基准", " | ".join(sk_cmp["flags"]))
        self.assertGreater(sk_cmp["suggested_align_guardrail_only"]["suggested_y_shift_center_no_scale_em"], 0.10)

    def test_load_font_spec_preserves_hash_in_directory_path(self) -> None:
        hash_dir = self.tmp / "c#_fonts"
        hash_dir.mkdir(parents=True, exist_ok=True)
        font_path = _build_synthetic_ttf(hash_dir / "sample.ttf", include_cjk=True)
        lbl, blob, meta = AFM.load_font_spec(f"HashDir={font_path}")
        self.assertEqual(lbl, "HashDir")
        self.assertEqual(meta["ttc_index"], 0)
        self.assertGreater(len(blob), 100)

    def test_render_strip_expands_canvas_and_handles_blank_guo(self) -> None:
        from PIL import Image

        ref_ttf = _build_synthetic_ttf(self.tmp / "ref.ttf", include_cjk=False)
        cand_ttf = _build_synthetic_ttf(self.tmp / "cand.ttf", include_cjk=True)

        # Build a font where '国' is mapped to an empty glyph (pen.bounds is None) while '永'/'中' have ink bounds
        blank_guo_ttf = self.tmp / "blank_guo.ttf"
        with TTFont(str(cand_ttf)) as tt:
            tt["glyf"]["uni56FD"] = TTGlyphPen(None).glyph()
            tt.save(str(blank_guo_ttf))

        out_png = self.tmp / "strip_wide.png"
        out_md = self.tmp / "strip_wide.md"
        long_sample = "Hpxg +3 国永一中国永一中国永一中国永一中国永一中国永一中 100/100"
        with contextlib.redirect_stdout(io.StringIO()):
            rc = AFM.main([
                "--ref", f"Ref={ref_ttf}",
                "--cand", f"Cand={cand_ttf}",
                "--cand", f"BlankGuo={blank_guo_ttf}",
                "--out-md", str(out_md),
                "--render-strip", str(out_png),
                "--sample-text", long_sample,
            ])
        self.assertEqual(rc, 0)
        self.assertTrue(out_png.is_file())
        with Image.open(out_png) as im:
            self.assertGreater(im.width, 1600)
        md_text = out_md.read_text(encoding="utf-8")
        self.assertIn("CJK (`国`外框/高｜均中线)", md_text)
        self.assertIn("BlankGuo", md_text)
        self.assertIn("avg -0.080~+0.770 / 0.850 ｜ +0.345", md_text)


if __name__ == "__main__":
    unittest.main()
