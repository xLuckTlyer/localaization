#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Offline unit tests for `build_font_gallery.py` (pure Python standard library, zero third-party deps)."""

from __future__ import annotations

import contextlib
import importlib.util
import io
import json
import re
import struct
import sys
import tempfile
import unittest
from unittest import mock
import zlib
from pathlib import Path

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

import build_font_gallery as BFG  # noqa: E402


def _make_png(width: int, height: int) -> bytes:
    """生成合法最小 PNG 字节流（纯标准库，1-bit 灰度图，支持任意宽高且体积极小）。"""
    def _chunk(ctype: bytes, data: bytes) -> bytes:
        crc = zlib.crc32(ctype + data) & 0xFFFFFFFF
        return struct.pack(">I", len(data)) + ctype + data + struct.pack(">I", crc)

    ihdr = struct.pack(">IIBBBBB", width, height, 1, 0, 0, 0, 0)
    row_bytes = (width + 7) // 8
    raw = (b"\x00" + b"\x00" * row_bytes) * height
    idat = zlib.compress(raw, level=1)
    return b"\x89PNG\r\n\x1a\n" + _chunk(b"IHDR", ihdr) + _chunk(b"IDAT", idat) + _chunk(b"IEND", b"")


def _make_jpeg_header(width: int, height: int) -> bytes:
    """生成含合法 SOI + APP0 + SOF0 + SOS + EOI 段的最小 JPEG 字节流。"""
    app0_body = b"JFIF\x00\x01\x01\x00\x00\x01\x00\x01\x00\x00"
    app0 = b"\xff\xe0" + struct.pack(">H", len(app0_body) + 2) + app0_body
    sof0_body = struct.pack(">BHHB", 8, height, width, 1) + b"\x01\x11\x00"
    sof0 = b"\xff\xc0" + struct.pack(">H", len(sof0_body) + 2) + sof0_body
    sos = b"\xff\xda\x00\x08\x01\x01\x00\x00\x3f\x00"
    return b"\xff\xd8" + app0 + sof0 + sos + b"\xff\xd9"


def _make_webp_vp8l(width: int, height: int) -> bytes:
    bits = ((width - 1) & 0x3FFF) | (((height - 1) & 0x3FFF) << 14)
    payload = b"\x2f" + struct.pack("<I", bits) + b"\x00\x00\x00"
    riff_body = b"WEBP" + b"VP8L" + struct.pack("<I", len(payload)) + payload
    return b"RIFF" + struct.pack("<I", len(riff_body)) + riff_body


def _make_webp_vp8x(width: int, height: int) -> bytes:
    payload = b"\x00\x00\x00\x00" + (width - 1).to_bytes(3, "little") + (height - 1).to_bytes(3, "little")
    riff_body = b"WEBP" + b"VP8X" + struct.pack("<I", len(payload)) + payload
    return b"RIFF" + struct.pack("<I", len(riff_body)) + riff_body


def _make_webp_vp8(width: int, height: int) -> bytes:
    frame_tag = b"\x10\x00\x00"
    start_code = b"\x9d\x01\x2a"
    payload = frame_tag + start_code + struct.pack("<HH", width, height)
    riff_body = b"WEBP" + b"VP8 " + struct.pack("<I", len(payload)) + payload
    return b"RIFF" + struct.pack("<I", len(riff_body)) + riff_body


def _run_cli(argv: list[str]) -> tuple[int, str, str]:
    out = io.StringIO()
    err = io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        rc = BFG.main(argv)
    return rc, out.getvalue(), err.getvalue()


def _extract_embedded_json(html_text: str) -> dict:
    m = re.search(r"const GALLERY_DATA = (\{.*?\});\n", html_text, re.S)
    assert m is not None, "GALLERY_DATA payload not found in HTML"
    return json.loads(m.group(1))


class TestBuildFontGallery(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory(prefix="font_gallery_test_")
        self.tmp = Path(self._tmp.name)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def _write(self, rel: str, data: bytes) -> Path:
        p = self.tmp / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(data)
        return p

    def test_probe_image_header_formats(self) -> None:
        p_png = self._write("a.png", _make_png(1280, 720))
        p_jpg = self._write("b.jpg", _make_jpeg_header(1920, 1080))
        p_vp8 = self._write("c.webp", _make_webp_vp8(800, 600))
        p_vp8l = self._write("d.webp", _make_webp_vp8l(1024, 768))
        p_vp8x = self._write("e.webp", _make_webp_vp8x(2560, 1440))

        self.assertEqual(BFG.probe_image_header(p_png), ("png", 1280, 720))
        self.assertEqual(BFG.probe_image_header(p_jpg), ("jpeg", 1920, 1080))
        self.assertEqual(BFG.probe_image_header(p_vp8), ("webp", 800, 600))
        self.assertEqual(BFG.probe_image_header(p_vp8l), ("webp", 1024, 768))
        self.assertEqual(BFG.probe_image_header(p_vp8x), ("webp", 2560, 1440))

    def test_spec_mode_places_baseline_first_with_relative_paths(self) -> None:
        self._write("shots/cand_a/s1.png", _make_png(1280, 720))
        self._write("shots/orig_en/s1.png", _make_png(1280, 720))
        self._write("shots/cand_a/s2.png", _make_png(1600, 900))
        self._write("shots/orig_en/s2.png", _make_png(1600, 900))

        # 故意将原版基准放在第 2 位，验证输出时强制排首位 `[0]`
        spec_obj = {
            "title": "实机字体对比测试",
            "recommended": "cand_a",
            "scenes": [
                {"id": "s1", "label": "主界面"},
                {"id": "s2", "label": "对白框"},
            ],
            "variants": [
                {"id": "cand_a", "label": "候选A（舒适阅读）", "is_baseline": False, "note": "scale=1.03"},
                {"id": "orig_en", "label": "原版原文", "is_baseline": True, "note": "EN"},
            ],
            "images": {
                "s1": {"cand_a": "shots/cand_a/s1.png", "orig_en": "shots/orig_en/s1.png"},
                "s2": {"cand_a": "shots/cand_a/s2.png", "orig_en": "shots/orig_en/s2.png"},
            },
        }
        spec_path = self.tmp / "gallery_spec.json"
        spec_path.write_text(json.dumps(spec_obj, ensure_ascii=False, indent=2), encoding="utf-8")
        out_html = self.tmp / "out" / "gallery.html"

        rc, stdout, stderr = _run_cli(["--spec", str(spec_path), "--out", str(out_html)])
        self.assertEqual(rc, 0, msg=stderr)
        self.assertTrue(out_html.is_file())
        self.assertIn("原版基准 [0]: orig_en", stdout)

        html_text = out_html.read_text(encoding="utf-8")
        self.assertIn("字体视觉选型最终拍板归用户", html_text)
        self.assertIn("单图清晰看", html_text)
        self.assertIn("双图并排", html_text)
        self.assertIn("叠图拉帘", html_text)
        self.assertIn("瞬切原版", html_text)

        payload = _extract_embedded_json(html_text)
        self.assertEqual([v["id"] for v in payload["variants"]], ["orig_en", "cand_a"])
        self.assertTrue(payload["variants"][0]["is_baseline"])
        self.assertEqual(payload["images"]["s1"]["orig_en"], "../shots/orig_en/s1.png")
        self.assertEqual(payload["scenes"][0]["width"], 1280)
        self.assertEqual(payload["scenes"][1]["width"], 1600)

    def test_from_dir_mode_auto_00_baseline_explicit_baseline_and_embed(self) -> None:
        self._write("dir_auto/00_orig_en/01_title.png", _make_png(1280, 720))
        self._write("dir_auto/01_tight/01_title.jpg", _make_jpeg_header(1280, 720))
        self._write("dir_auto/02_comfort/01_title.webp", _make_webp_vp8l(1280, 720))

        out_html = self.tmp / "auto.html"
        rc, _stdout, stderr = _run_cli(["--from-dir", str(self.tmp / "dir_auto"), "--out", str(out_html)])
        self.assertEqual(rc, 0, msg=stderr)
        payload = _extract_embedded_json(out_html.read_text(encoding="utf-8"))
        self.assertEqual(payload["variants"][0]["id"], "00_orig_en")
        self.assertEqual(len(payload["variants"]), 3)

        # 显式 --baseline + --embed 模式
        self._write("dir_exp/cand_zh/scene.png", _make_png(800, 600))
        self._write("dir_exp/en_base/scene.png", _make_png(800, 600))
        out_embed = self.tmp / "embed.html"
        rc2, _stdout2, stderr2 = _run_cli([
            "--from-dir", str(self.tmp / "dir_exp"),
            "--baseline", "en_base",
            "--embed",
            "--out", str(out_embed),
        ])
        self.assertEqual(rc2, 0, msg=stderr2)
        payload2 = _extract_embedded_json(out_embed.read_text(encoding="utf-8"))
        self.assertEqual(payload2["variants"][0]["id"], "en_base")
        self.assertTrue(payload2["images"]["scene"]["en_base"].startswith("data:image/png;base64,"))

    def test_missing_baseline_or_no_candidate_fails_code_2_without_writing_html(self) -> None:
        # 1) 目录缺少 00_ 基准
        self._write("no_base/cand_a/s1.png", _make_png(1280, 720))
        self._write("no_base/cand_b/s1.png", _make_png(1280, 720))
        out1 = self.tmp / "should_not_exist_1.html"
        rc1, _o1, err1 = _run_cli(["--from-dir", str(self.tmp / "no_base"), "--out", str(out1)])
        self.assertEqual(rc1, 2)
        self.assertFalse(out1.exists())
        self.assertIn("基准", err1)

        # 2) 只有基准没有候选
        self._write("only_base/00_orig/s1.png", _make_png(1280, 720))
        out2 = self.tmp / "should_not_exist_2.html"
        rc2, _o2, err2 = _run_cli(["--from-dir", str(self.tmp / "only_base"), "--out", str(out2)])
        self.assertEqual(rc2, 2)
        self.assertFalse(out2.exists())
        self.assertIn("候选", err2)

        # 3) spec 存在两个基准
        self._write("two_base/a.png", _make_png(1280, 720))
        spec = {
            "title": "double baseline",
            "scenes": [{"id": "s1", "label": "S1"}],
            "variants": [
                {"id": "b1", "label": "B1", "is_baseline": True},
                {"id": "b2", "label": "B2", "is_baseline": True},
            ],
            "images": {"s1": {"b1": "two_base/a.png", "b2": "two_base/a.png"}},
        }
        sp = self.tmp / "two_base.json"
        sp.write_text(json.dumps(spec), encoding="utf-8")
        out3 = self.tmp / "should_not_exist_3.html"
        rc3, _o3, err3 = _run_cli(["--spec", str(sp), "--out", str(out3)])
        self.assertEqual(rc3, 2)
        self.assertFalse(out3.exists())
        self.assertIn("不唯一", err3)

    def test_mismatched_resolution_within_scene_fails_code_2(self) -> None:
        self._write("mismatch/00_orig/s1.png", _make_png(1280, 720))
        self._write("mismatch/01_cand/s1.png", _make_png(1280, 700))
        out = self.tmp / "mismatch.html"
        rc, _o, err = _run_cli(["--from-dir", str(self.tmp / "mismatch"), "--out", str(out)])
        self.assertEqual(rc, 2)
        self.assertFalse(out.exists())
        self.assertIn("分辨率不一致", err)
        self.assertIn("1280x720", err)
        self.assertIn("1280x700", err)

    def test_thumbnail_below_min_width_and_corrupt_image_fail_code_2(self) -> None:
        self._write("thumb/00_orig/s1.png", _make_png(320, 180))
        self._write("thumb/01_cand/s1.png", _make_png(320, 180))
        out_block = self.tmp / "thumb_block.html"
        rc, _o, err = _run_cli(["--from-dir", str(self.tmp / "thumb"), "--out", str(out_block)])
        self.assertEqual(rc, 2)
        self.assertFalse(out_block.exists())
        self.assertIn("宽度过小", err)

        # 显式下调 --min-width 后可通过
        out_ok = self.tmp / "thumb_ok.html"
        rc_ok, _o2, err2 = _run_cli(["--from-dir", str(self.tmp / "thumb"), "--min-width", "320", "--out", str(out_ok)])
        self.assertEqual(rc_ok, 0, msg=err2)
        self.assertTrue(out_ok.is_file())

        # 非法伪造 PNG 字节阻断
        self._write("badimg/00_orig/s1.png", _make_png(1280, 720))
        self._write("badimg/01_cand/s1.png", b"not a real png image at all")
        out_bad = self.tmp / "badimg.html"
        rc_bad, _o3, err3 = _run_cli(["--from-dir", str(self.tmp / "badimg"), "--out", str(out_bad)])
        self.assertEqual(rc_bad, 2)
        self.assertFalse(out_bad.exists())
        self.assertIn("非法", err3)

    def test_metrics_json_soft_warnings_rendered_uncollapsed_in_html_and_stdout(self) -> None:
        self._write("msoft/00_orig/s1.png", _make_png(1280, 720))
        self._write("msoft/01_cand/s1.png", _make_png(1280, 720))

        metrics_obj = {
            "schema_version": 1,
            "corpus_non_ascii_count": 3500,
            "references": [],
            "candidates": [
                {
                    "label": "CandSerif",
                    "coverage": {"corpus_missing_count": 0, "corpus_missing_sample": [], "punct_missing": []},
                    "winding_audit": {"checked_scope": "corpus", "issue_count": 0, "sample": []},
                    "anomalies": [
                        "汉字底边平均下沉至 -0.095 em（中英混排易偏低）",
                        "疑似港台居中标点（非大陆左下角国标）：，(x=0.40,y=+0.26)",
                    ],
                    "comparisons": {
                        "OrigLatin": {
                            "flags": [
                                "hhea 行高偏差 +14.2%",
                                "汉字字面比拉丁 H 高 +24.5%",
                            ]
                        }
                    },
                    "license_hint": {
                        "hint": "SIL-OFL",
                        "note": "疑似 SIL OFL：随包附协议正文，改制时注意保留字体名（RFN）要求",
                    },
                }
            ],
        }
        mpath = self.tmp / "metrics_soft.json"
        mpath.write_text(json.dumps(metrics_obj, ensure_ascii=False, indent=2), encoding="utf-8")

        out = self.tmp / "msoft.html"
        rc, stdout, stderr = _run_cli([
            "--from-dir", str(self.tmp / "msoft"),
            "--metrics-json", str(mpath),
            "--out", str(out),
        ])
        self.assertEqual(rc, 0, msg=stderr)
        self.assertTrue(out.is_file())

        # stdout 必显软告警与 RFN 提示
        self.assertIn("汉字底边平均下沉", stdout)
        self.assertIn("港台居中标点", stdout)
        self.assertIn("汉字字面比拉丁 H 高 +24.5%", stdout)
        self.assertIn("hhea 行高偏差 +14.2%", stdout)
        self.assertIn("RFN", stdout)

        # HTML 顶部告警区必显全部内容且不使用 <details> 折叠
        html_text = out.read_text(encoding="utf-8")
        self.assertIn('id="metrics-alert-panel"', html_text)
        self.assertNotIn("<details", html_text)
        self.assertIn("汉字底边平均下沉", html_text)
        self.assertIn("港台居中标点", html_text)
        self.assertIn("汉字字面比拉丁 H 高 +24.5%", html_text)
        self.assertIn("hhea 行高偏差 +14.2%", html_text)
        self.assertIn("SIL-OFL", html_text)
        self.assertIn("RFN", html_text)

    def test_metrics_json_hard_defects_blocked_by_default_and_allowed_with_flag(self) -> None:
        self._write("mhard/00_orig/s1.png", _make_png(1280, 720))
        self._write("mhard/01_cand/s1.png", _make_png(1280, 720))

        # Case A: corpus_missing_count > 0
        m_miss = {
            "schema_version": 1,
            "candidates": [
                {
                    "label": "MissFont",
                    "coverage": {"corpus_missing_count": 3, "corpus_missing_sample": ["U+9F99(龙)"]},
                    "winding_audit": {"checked_scope": "corpus", "issue_count": 0, "sample": []},
                    "anomalies": [],
                    "comparisons": {},
                    "license_hint": {"hint": "SIL-OFL", "note": "SIL OFL RFN"},
                }
            ],
        }
        p_miss = self.tmp / "m_miss.json"
        p_miss.write_text(json.dumps(m_miss, ensure_ascii=False), encoding="utf-8")

        out_miss_block = self.tmp / "miss_block.html"
        rc1, _o1, err1 = _run_cli([
            "--from-dir", str(self.tmp / "mhard"),
            "--metrics-json", str(p_miss),
            "--out", str(out_miss_block),
        ])
        self.assertEqual(rc1, 2)
        self.assertFalse(out_miss_block.exists())
        self.assertIn("语料缺字 3 个", err1)

        out_miss_allow = self.tmp / "miss_allow.html"
        rc2, stdout2, stderr2 = _run_cli([
            "--from-dir", str(self.tmp / "mhard"),
            "--metrics-json", str(p_miss),
            "--allow-hard-defects",
            "--out", str(out_miss_allow),
        ])
        self.assertEqual(rc2, 0, msg=stderr2)
        self.assertTrue(out_miss_allow.is_file())
        self.assertIn("HARD-DEFECT", stdout2)
        self.assertIn("语料缺字 3 个", out_miss_allow.read_text(encoding="utf-8"))

        # Case B: winding_audit.issue_count > 0
        m_wind = {
            "schema_version": 1,
            "candidates": [
                {
                    "label": "WindFont",
                    "coverage": {"corpus_missing_count": 0, "corpus_missing_sample": []},
                    "winding_audit": {
                        "checked_scope": "gb2312",
                        "issue_count": 2,
                        "sample": [{"char": "回"}, {"char": "丽"}],
                    },
                    "anomalies": ["TTF 轮廓绕向异常（2 字）"],
                    "comparisons": {},
                    "license_hint": {"hint": "SIL-OFL", "note": "SIL OFL RFN"},
                }
            ],
        }
        p_wind = self.tmp / "m_wind.json"
        p_wind.write_text(json.dumps(m_wind, ensure_ascii=False), encoding="utf-8")

        out_wind_block = self.tmp / "wind_block.html"
        rc3, _o3, err3 = _run_cli([
            "--from-dir", str(self.tmp / "mhard"),
            "--metrics-json", str(p_wind),
            "--out", str(out_wind_block),
        ])
        self.assertEqual(rc3, 2)
        self.assertFalse(out_wind_block.exists())
        self.assertIn("轮廓绕向异常 2 字", err3)

        out_wind_allow = self.tmp / "wind_allow.html"
        rc4, stdout4, stderr4 = _run_cli([
            "--from-dir", str(self.tmp / "mhard"),
            "--metrics-json", str(p_wind),
            "--allow-hard-defects",
            "--out", str(out_wind_allow),
        ])
        self.assertEqual(rc4, 0, msg=stderr4)
        self.assertTrue(out_wind_allow.is_file())
        self.assertIn("轮廓绕向异常 2 字", stdout4)
        html_wind = out_wind_allow.read_text(encoding="utf-8")
        self.assertIn("alert-danger", html_wind)
        self.assertIn("轮廓绕向异常 2 字", html_wind)

    def test_frontend_xss_escape_pointer_capture_scroll_and_baseline_toggle_contracts(self) -> None:
        self._write("sec/orig/s1.png", _make_png(1280, 720))
        self._write("sec/cand/s1.png", _make_png(1280, 720))
        spec_obj = {
            "title": "标题 <b>Bold</b> & hhea < 1.3",
            "scenes": [{"id": "s1", "label": "对白 <b>Tag</b>", "note": "hhea < 1.3 && span > 1.0"}],
            "variants": [
                {"id": "orig", "label": "原版 <EN>", "is_baseline": True, "note": "ref <1.2"},
                {"id": "cand", "label": "候选 <b>ZH</b>", "is_baseline": False, "note": "hhea < 1.3 & <b>bold</b>"},
            ],
            "images": {"s1": {"orig": "sec/orig/s1.png", "cand": "sec/cand/s1.png"}},
        }
        sp = self.tmp / "sec_spec.json"
        sp.write_text(json.dumps(spec_obj, ensure_ascii=False), encoding="utf-8")
        out = self.tmp / "sec.html"
        rc, _o, err = _run_cli(["--spec", str(sp), "--out", str(out)])
        self.assertEqual(rc, 0, msg=err)

        html_text = out.read_text(encoding="utf-8")
        # 1) HTML 头部转义 & JSON 中 < > & 被安全 unicode 转义
        self.assertNotIn("<b>Bold</b>", html_text)
        self.assertIn("&lt;b&gt;Bold&lt;/b&gt;", html_text)
        m = re.search(r"<script>\n(.*?)\n</script>", html_text, re.S)
        self.assertIsNotNone(m)
        script_body = m.group(1)

        # 前端脚本中彻底禁止 innerHTML，防止 label/note 含 <b> 或 hhea < 1.3 时注入或破坏 DOM
        self.assertNotIn(".innerHTML", script_body)
        self.assertIn("appendMetaItem", script_body)
        payload = _extract_embedded_json(html_text)
        self.assertEqual(payload["scenes"][0]["note"], "hhea < 1.3 && span > 1.0")
        self.assertEqual(payload["variants"][1]["label"], "候选 <b>ZH</b>")

        # 2) 不向 window 绑定 mousemove/mouseup，改用元素自身 pointer capture
        self.assertNotIn('window.addEventListener("mousemove"', script_body)
        self.assertNotIn('window.addEventListener("mouseup"', script_body)
        self.assertIn("setPointerCapture", script_body)
        self.assertIn("pointercancel", script_body)
        # 仅保留初始化时 1 处 window.addEventListener("keydown", ...)
        self.assertEqual(script_body.count("window.addEventListener("), 1)

        # 3) 放大态滚动保持与恢复 + side/curtain 下 Space/0 切入 single 原版并可恢复原模式
        self.assertIn("captureScroll", script_body)
        self.assertIn("restoreScroll", script_body)
        self.assertIn("returnModeBeforeBase", script_body)
        self.assertIn("img.style.height", script_body)
        self.assertIn("syncOthers", script_body)

    def test_baseline_style_and_match_reason_gate_and_backward_compat(self) -> None:
        self._write("anchor/orig/s1.png", _make_png(1280, 720))
        self._write("anchor/cand_a/s1.png", _make_png(1280, 720))
        self._write("anchor/cand_b/s1.png", _make_png(1280, 720))

        # 1) 传入 baseline_style 且全候选提供 match_reason（含 < > <b> 特殊字符）-> 通过并安全呈现
        spec_ok = {
            "title": "字族锚定测试",
            "baseline_style": "方角几何科技无衬线 · TitilliumWeb <v1>",
            "scenes": [{"id": "s1", "label": "主界面"}],
            "variants": [
                {"id": "orig", "label": "原版原文", "is_baseline": True},
                {"id": "cand_a", "label": "候选A", "is_baseline": False, "match_reason": "同属方角几何无衬线，<b>转折利落</b>且 hhea < 1.3"},
                {"id": "cand_b", "label": "候选B", "is_baseline": False, "match_reason": "现代黑体多字重配齐，长文可读性高"},
            ],
            "images": {"s1": {"orig": "anchor/orig/s1.png", "cand_a": "anchor/cand_a/s1.png", "cand_b": "anchor/cand_b/s1.png"}},
        }
        sp_ok = self.tmp / "anchor_ok.json"
        sp_ok.write_text(json.dumps(spec_ok, ensure_ascii=False, indent=2), encoding="utf-8")
        out_ok = self.tmp / "anchor_ok.html"
        rc_ok, stdout_ok, stderr_ok = _run_cli(["--spec", str(sp_ok), "--out", str(out_ok)])
        self.assertEqual(rc_ok, 0, msg=stderr_ok)
        self.assertTrue(out_ok.is_file())
        self.assertIn("原版字族锚点: 方角几何科技无衬线 · TitilliumWeb <v1>", stdout_ok)
        self.assertIn("同源依据:", stdout_ok)

        html_ok = out_ok.read_text(encoding="utf-8")
        self.assertIn('id="baseline-style-anchor"', html_ok)
        self.assertIn("TitilliumWeb &lt;v1&gt;", html_ok)
        self.assertNotIn("TitilliumWeb <v1>", html_ok)
        self.assertNotIn("<b>转折利落</b>", html_ok)
        m = re.search(r"<script>\n(.*?)\n</script>", html_ok, re.S)
        self.assertIsNotNone(m)
        script_body = m.group(1)
        self.assertNotIn(".innerHTML", script_body)
        self.assertIn("同源依据：", script_body)
        self.assertIn("原版字族锚点：", script_body)
        payload = _extract_embedded_json(html_ok)
        self.assertEqual(payload["baseline_style"], "方角几何科技无衬线 · TitilliumWeb <v1>")
        self.assertEqual(payload["variants"][1]["match_reason"], "同属方角几何无衬线，<b>转折利落</b>且 hhea < 1.3")

        # 2) spec 传入 baseline_style，但某个候选缺少 match_reason（空白串）-> 退码 2 且不写 HTML
        spec_missing = json.loads(json.dumps(spec_ok))
        spec_missing["variants"][2]["match_reason"] = "   "
        sp_miss = self.tmp / "anchor_missing.json"
        sp_miss.write_text(json.dumps(spec_missing, ensure_ascii=False), encoding="utf-8")
        out_miss = self.tmp / "anchor_missing.html"
        rc_miss, _o1, err_miss = _run_cli(["--spec", str(sp_miss), "--out", str(out_miss)])
        self.assertEqual(rc_miss, 2)
        self.assertFalse(out_miss.exists())
        self.assertIn("match_reason", err_miss)
        self.assertIn("cand_b", err_miss)

        # 3) 通过 CLI --baseline-style 覆写触发同一门禁（spec 模式与 --from-dir 模式均阻断）
        spec_legacy = {
            "title": "旧清单",
            "scenes": [{"id": "s1", "label": "主界面"}],
            "variants": [
                {"id": "orig", "label": "原版原文", "is_baseline": True},
                {"id": "cand_a", "label": "候选A", "is_baseline": False},
            ],
            "images": {"s1": {"orig": "anchor/orig/s1.png", "cand_a": "anchor/cand_a/s1.png"}},
        }
        sp_leg = self.tmp / "anchor_legacy.json"
        sp_leg.write_text(json.dumps(spec_legacy, ensure_ascii=False), encoding="utf-8")
        out_cli_block = self.tmp / "anchor_cli_block.html"
        rc_cb, _o2, err_cb = _run_cli([
            "--spec", str(sp_leg),
            "--baseline-style", "古典衬线",
            "--out", str(out_cli_block),
        ])
        self.assertEqual(rc_cb, 2)
        self.assertFalse(out_cli_block.exists())
        self.assertIn("cand_a", err_cb)

        self._write("anchor_dir/00_orig/s1.png", _make_png(1280, 720))
        self._write("anchor_dir/01_cand/s1.png", _make_png(1280, 720))
        out_dir_block = self.tmp / "anchor_dir_block.html"
        rc_db, _o3, err_db = _run_cli([
            "--from-dir", str(self.tmp / "anchor_dir"),
            "--baseline-style", "几何无衬线",
            "--out", str(out_dir_block),
        ])
        self.assertEqual(rc_db, 2)
        self.assertFalse(out_dir_block.exists())
        self.assertIn("01_cand", err_db)

        # 4) 未传 baseline_style 时 100% 向后兼容，并输出建议补填提示
        out_compat = self.tmp / "anchor_compat.html"
        rc_cp, stdout_cp, stderr_cp = _run_cli(["--spec", str(sp_leg), "--out", str(out_compat)])
        self.assertEqual(rc_cp, 0, msg=stderr_cp)
        self.assertTrue(out_compat.is_file())
        self.assertIn("未指定 baseline_style", stdout_cp)
        self.assertNotIn('id="baseline-style-anchor"', out_compat.read_text(encoding="utf-8"))

    def test_export_mobile_md_stdlib_only_carousel_and_metrics(self) -> None:
        self._write("mob/orig/s1.png", _make_png(1280, 720))
        self._write("mob/cand_a/s1.png", _make_png(1280, 720))
        self._write("mob/orig/s2.png", _make_png(1920, 1080))
        self._write("mob/cand_a/s2.png", _make_png(1920, 1080))

        spec = {
            "title": "手机看图测试",
            "baseline_style": "方角几何无衬线 · TitilliumWeb",
            "recommended": "cand_a",
            "scenes": [
                {"id": "s1", "label": "主界面"},
                {"id": "s2", "label": "对白框", "note": "含中英混排"},
            ],
            "variants": [
                {"id": "cand_a", "label": "候选A", "is_baseline": False, "match_reason": "同属几何无衬线"},
                {"id": "orig", "label": "原版原文", "is_baseline": True},
            ],
            "images": {
                "s1": {"orig": "mob/orig/s1.png", "cand_a": "mob/cand_a/s1.png"},
                "s2": {"orig": "mob/orig/s2.png", "cand_a": "mob/cand_a/s2.png"},
            },
        }
        sp = self.tmp / "mob_spec.json"
        sp.write_text(json.dumps(spec, ensure_ascii=False, indent=2), encoding="utf-8")

        mpath = self.tmp / "mob_metrics.json"
        mpath.write_text(json.dumps({
            "schema_version": 1,
            "candidates": [{
                "label": "CandA",
                "coverage": {"corpus_missing_count": 0, "punct_missing": []},
                "winding_audit": {"checked_scope": "corpus", "issue_count": 0, "sample": []},
                "anomalies": ["汉字底边平均下沉至 -0.070 em"],
                "comparisons": {"Orig": {"flags": ["hhea 行高偏差 +8.5%"]}},
                "license_hint": {"hint": "SIL-OFL", "note": "SIL OFL 1.1 注意 RFN"},
            }],
        }, ensure_ascii=False), encoding="utf-8")

        out_html = self.tmp / "out" / "gallery.html"
        out_md = self.tmp / "out" / "mobile.md"
        # 不传 --crop 时绝不触发 Pillow 导入
        with mock.patch.object(BFG, "_import_pil_image", side_effect=AssertionError("PIL should not be imported without crop")):
            rc, stdout, stderr = _run_cli([
                "--spec", str(sp),
                "--metrics-json", str(mpath),
                "--out", str(out_html),
                "--export-mobile-md", str(out_md),
            ])
        self.assertEqual(rc, 0, msg=stderr)
        self.assertTrue(out_html.is_file())
        self.assertTrue(out_md.is_file())
        self.assertIn("已导出手机图文轮播 Markdown", stdout)

        md = out_md.read_text(encoding="utf-8")
        self.assertIn("字体视觉选型最终拍板归用户", md)
        self.assertIn("原版字族锚点", md)
        self.assertIn("方角几何无衬线 · TitilliumWeb", md)
        self.assertIn("同源依据：同属几何无衬线", md)
        self.assertIn("汉字底边平均下沉", md)
        self.assertIn("hhea 行高偏差 +8.5%", md)
        self.assertIn("SIL-OFL", md)
        self.assertIn("RFN", md)
        self.assertEqual(md.count("````carousel"), 2)
        self.assertEqual(md.count("<!-- slide -->"), 2)
        # 验证每个 carousel 内 [0] 原版基准排在 [1] 候选之前
        for block in re.findall(r"````carousel\n(.*?)\n````", md, re.S):
            pos_base = block.find("![(0) 原版基准")
            pos_cand = block.find("![(1) 候选A")
            self.assertGreaterEqual(pos_base, 0)
            self.assertGreater(pos_cand, pos_base)

    def test_crop_out_of_bounds_and_missing_pillow_fail_code_2(self) -> None:
        self._write("cb/00_orig/s1.png", _make_png(1280, 720))
        self._write("cb/01_cand/s1.png", _make_png(1280, 720))

        # 1) 越界裁切坐标 x1=1400 > 1280 -> 退码 2 且不写出 HTML / MD
        out_h1 = self.tmp / "oob.html"
        out_m1 = self.tmp / "oob.md"
        rc1, _o1, err1 = _run_cli([
            "--from-dir", str(self.tmp / "cb"),
            "--out", str(out_h1),
            "--export-mobile-md", str(out_m1),
            "--crop", "s1=100,100,1400,400",
        ])
        self.assertEqual(rc1, 2)
        self.assertFalse(out_h1.exists())
        self.assertFalse(out_m1.exists())
        self.assertIn("越界", err1)

        # 2) 倒置坐标 x0 >= x1 -> 退码 2
        out_h2 = self.tmp / "inv.html"
        rc2, _o2, err2 = _run_cli([
            "--from-dir", str(self.tmp / "cb"),
            "--out", str(out_h2),
            "--crop", "s1=500,100,500,400",
        ])
        self.assertEqual(rc2, 2)
        self.assertFalse(out_h2.exists())
        self.assertIn("越界或非法", err2)

        # 3) 未知场景名 -> 退码 2
        out_h3 = self.tmp / "badscene.html"
        rc3, _o3, err3 = _run_cli([
            "--from-dir", str(self.tmp / "cb"),
            "--out", str(out_h3),
            "--crop", "nope=0,0,100,100",
        ])
        self.assertEqual(rc3, 2)
        self.assertFalse(out_h3.exists())
        self.assertIn("不存在", err3)

        # 3b) spec 中 scene.crop 格式非法或越界 -> 退码 2
        bad_spec = {
            "title": "bad crop spec",
            "scenes": [{"id": "s1", "label": "S1", "crop": [0, 0, 1280, 999]}],
            "variants": [
                {"id": "orig", "label": "Orig", "is_baseline": True},
                {"id": "cand", "label": "Cand", "is_baseline": False},
            ],
            "images": {"s1": {"orig": "cb/00_orig/s1.png", "cand": "cb/01_cand/s1.png"}},
        }
        sp_bad = self.tmp / "bad_crop_spec.json"
        sp_bad.write_text(json.dumps(bad_spec), encoding="utf-8")
        out_h3b = self.tmp / "bad_crop_spec.html"
        rc3b, _o3b, err3b = _run_cli(["--spec", str(sp_bad), "--out", str(out_h3b)])
        self.assertEqual(rc3b, 2)
        self.assertFalse(out_h3b.exists())
        self.assertIn("越界", err3b)

        # 4) 缺失 Pillow 且启用了 --export-mobile-md + --crop -> 退码 2 且不写文件
        out_h4 = self.tmp / "nopil.html"
        out_m4 = self.tmp / "nopil.md"
        with mock.patch.object(BFG, "_import_pil_image", side_effect=ImportError("No module named PIL")):
            rc4, _o4, err4 = _run_cli([
                "--from-dir", str(self.tmp / "cb"),
                "--out", str(out_h4),
                "--export-mobile-md", str(out_m4),
                "--crop", "s1=100,100,500,400",
            ])
        self.assertEqual(rc4, 2)
        self.assertFalse(out_h4.exists())
        self.assertFalse(out_m4.exists())
        self.assertIn("Pillow", err4)

    @unittest.skipUnless(importlib.util.find_spec("PIL") is not None, "Pillow not installed")
    def test_export_mobile_md_with_crop_and_img_dir_pillow(self) -> None:
        self._write("cp/00_orig/s1.png", _make_png(1280, 720))
        self._write("cp/01_cand/s1.png", _make_png(1280, 720))
        self._write("cp/00_orig/s2.png", _make_png(1280, 720))
        self._write("cp/01_cand/s2.png", _make_png(1280, 720))

        out_html = self.tmp / "cp_out" / "gallery.html"
        out_md = self.tmp / "cp_out" / "mobile.md"
        img_dir = self.tmp / "cp_assets"
        rc, stdout, stderr = _run_cli([
            "--from-dir", str(self.tmp / "cp"),
            "--out", str(out_html),
            "--export-mobile-md", str(out_md),
            "--mobile-img-dir", str(img_dir),
            "--mobile-abs-paths",
            "--crop", "s1=100,80,740,440",
        ])
        self.assertEqual(rc, 0, msg=stderr)
        self.assertTrue(out_md.is_file())
        self.assertIn("1:1 特写共 2 张", stdout)

        crops_dir = img_dir / "crops"
        crop_files = sorted(crops_dir.glob("*.png"))
        self.assertEqual(len(crop_files), 2)
        for cf in crop_files:
            self.assertEqual(BFG.probe_image_header(cf), ("png", 640, 360))

        md = out_md.read_text(encoding="utf-8")
        # 1:1 特写轮播必须在完整全屏轮播之前
        pos_crop_sec = md.find("## 一、1:1 同位置放大特写轮播")
        pos_full_sec = md.find("## 二、完整实机全屏轮播")
        self.assertGreater(pos_crop_sec, 0)
        self.assertGreater(pos_full_sec, pos_crop_sec)
        # 共 1 个特写 carousel + 2 个全屏 carousel = 3 个 carousel
        self.assertEqual(md.count("````carousel"), 3)
        # --mobile-abs-paths 模式下引用 POSIX 绝对路径且含 /crops/
        self.assertIn(crops_dir.resolve().as_posix(), md)
        self.assertIn(img_dir.resolve().as_posix(), md)


if __name__ == "__main__":
    unittest.main()
