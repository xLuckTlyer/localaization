#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""render_script.py v2 纯离线单元测试（Python 3 标准库 unittest，零外部依赖）。"""

from __future__ import annotations

import hashlib
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from typing import Any

TOOL_DIR = Path(__file__).resolve().parent
SCRIPT_PATH = TOOL_DIR / "render_script.py"


class TestRenderScriptV2(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name)

    def save(self, rel: str | Path, data: Any) -> Path:
        path = self.root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("w", encoding="utf-8", newline="\n") as fh:
            if isinstance(data, str):
                fh.write(data)
            else:
                fh.write(json.dumps(data, ensure_ascii=False, indent=2) + "\n")
        return path

    @staticmethod
    def load(path: Path) -> Any:
        return json.loads(path.read_text(encoding="utf-8-sig"))

    @staticmethod
    def sha256_file(path: Path) -> str:
        return hashlib.sha256(path.read_bytes()).hexdigest()

    def run_cli(self, *args: Any, expected: int = 0) -> subprocess.CompletedProcess[str]:
        res = subprocess.run(
            [sys.executable, "-B", str(SCRIPT_PATH), *[str(a) for a in args]],
            capture_output=True,
            text=True,
            encoding="utf-8",
            env={**os.environ, "PYTHONUTF8": "1", "PYTHONDONTWRITEBYTECODE": "1"},
            check=False,
        )
        self.assertEqual(
            res.returncode,
            expected,
            msg=f"CLI args={args}\nSTDOUT:\n{res.stdout}\nSTDERR:\n{res.stderr}",
        )
        return res

    def test_clean_export_zero_noise_multiline_and_extreme_edge_roundtrip(self) -> None:
        rows = [
            {"uid": "e01", "key": "k01", "file": "scene.json", "original": "Normal line", "translation": "普通台词。"},
            {"uid": "e02", "key": "k02", "file": "scene.json", "original": "Multi para", "translation": "第一段。\n\n第二段。"},
            {"uid": "e03", "key": "k03", "file": "scene.json", "original": "Warn: danger", "translation": "警告：前方危险！"},
            {"uid": "e04", "key": "k04", "file": "scene.json", "original": "Empty", "translation": ""},
            {"uid": "e05", "key": "k05", "file": "scene.json", "original": "Space", "translation": " "},
            {"uid": "e06", "key": "k06", "file": "scene.json", "original": "Lead NL", "translation": "\n首行"},
            {"uid": "e07", "key": "k07", "file": "scene.json", "original": "Trail NL", "translation": "尾行\n"},
            {"uid": "e08", "key": "k08", "file": "scene.json", "original": "Fake id", "translation": "[002] 假条目"},
            {"uid": "e09", "key": "k09", "file": "scene.json", "original": "Fake div", "translation": "--- 假分隔 ---"},
            {"uid": "e10", "key": "k10", "file": "scene.json", "original": "Fake heading", "translation": "## 假文件标题"},
            {"uid": "e11", "key": "k11", "file": "scene.json", "original": "Fake EN", "translation": "> EN: 假原文行"},
            {"uid": "e12", "key": "k12", "file": "scene.json", "original": "Two lines", "translation": "甲行\n乙行"},
        ]
        src = self.save("edges.json", rows)

        for include_source in (False, True):
            with self.subTest(include_source=include_source):
                tag = "src" if include_source else "zh"
                md_path = self.root / f"clean_{tag}.md"
                mf_path = self.root / f"clean_{tag}.manifest.json"
                extra = ("--include-source",) if include_source else ()
                self.run_cli("export", "--strings", src, "--out", md_path, *extra)

                raw_bytes = md_path.read_bytes()
                self.assertNotIn(b"\r\n", raw_bytes)
                md_text = raw_bytes.decode("utf-8")

                # 零 v1 HTML 锚点 / #### 噪音；自然多行无 `  |` 丑陋前缀
                self.assertNotIn("<!-- uid:", md_text)
                self.assertNotIn("#### [", md_text)
                self.assertNotIn("  |", md_text)
                self.assertIn("第一段。\n\n第二段。", md_text)
                self.assertIn("警告：前方危险！", md_text)
                # 极端边界启用单条 raw 保护块，普通条不启用
                self.assertNotIn("<!-- raw:001 -->", md_text)
                self.assertNotIn("<!-- raw:002 -->", md_text)
                self.assertNotIn("<!-- raw:003 -->", md_text)
                for raw_sid in ("004", "005", "006", "007", "008", "009", "010", "011"):
                    self.assertIn(f"<!-- raw:{raw_sid} -->", md_text)
                self.assertNotIn("<!-- raw:012 -->", md_text)

                # 未改回写：SHA256 字节级完全一致
                out_same = self.root / f"same_{tag}.json"
                self.run_cli(
                    "apply", "--script", md_path, "--manifest", mf_path,
                    "--target", src, "--out", out_same,
                )
                self.assertEqual(self.sha256_file(out_same), self.sha256_file(src))

                # 改动普通条（含无 speaker 冒号条与多行条）+ 改动一条 raw 块，其余极端边界全量无损
                edited_text = (
                    md_text.replace("警告：前方危险！", "警告：切勿靠近！")
                    .replace("第一段。\n\n第二段。", "新首段。\n\n新次段。")
                    .replace("[002] 假条目", "[002] 改后假条目")
                )
                edited_md = self.save(f"edited_{tag}.md", edited_text)
                out_edited = self.root / f"edited_{tag}.json"
                self.run_cli(
                    "apply", "--script", edited_md, "--manifest", mf_path,
                    "--target", src, "--out", out_edited,
                )
                by_uid = {r["uid"]: r["translation"] for r in self.load(out_edited)}
                self.assertEqual(by_uid["e01"], "普通台词。")
                self.assertEqual(by_uid["e02"], "新首段。\n\n新次段。")
                self.assertEqual(by_uid["e03"], "警告：切勿靠近！")
                self.assertEqual(by_uid["e04"], "")
                self.assertEqual(by_uid["e05"], " ")
                self.assertEqual(by_uid["e06"], "\n首行")
                self.assertEqual(by_uid["e07"], "尾行\n")
                self.assertEqual(by_uid["e08"], "[002] 改后假条目")
                self.assertEqual(by_uid["e09"], "--- 假分隔 ---")
                self.assertEqual(by_uid["e10"], "## 假文件标题")
                self.assertEqual(by_uid["e11"], "> EN: 假原文行")
                self.assertEqual(by_uid["e12"], "甲行\n乙行")

    def test_clean_broken_display_prefix_fail_closed(self) -> None:
        rows = [
            {"uid": "u1", "file": "d.json", "speaker": "Hero", "tone": "Angry", "original": "Stop!", "translation": "站住！"},
            {"uid": "u2", "file": "d.json", "speaker": "Hero", "is_choice": True, "original": "Go", "translation": "前进。"},
        ]
        src = self.save("pref.json", rows)
        md = self.root / "pref.md"
        mf = self.root / "pref.manifest.json"
        self.run_cli("export", "--strings", src, "--out", md)
        raw = md.read_text(encoding="utf-8")
        self.assertIn("[001] Hero（Angry）：站住！", raw)
        self.assertIn("[002] ▸ [选项·Hero] 前进。", raw)

        # 1. 误删角色冒号
        bad1 = self.save("bad1.md", raw.replace("Hero（Angry）：站住！", "Hero（Angry）站住！"))
        res1 = self.run_cli(
            "apply", "--script", bad1, "--manifest", mf, "--target", src, "--out", self.root / "o1.json", expected=2
        )
        self.assertIn("001", res1.stderr)

        # 2. 破坏选项前缀
        bad2 = self.save("bad2.md", raw.replace("▸ [选项·Hero] 前进。", "[选项] 前进。"))
        res2 = self.run_cli(
            "apply", "--script", bad2, "--manifest", mf, "--target", src, "--out", self.root / "o2.json", expected=2
        )
        self.assertIn("002", res2.stderr)

        # 3. --include-source 模式下破坏首行角色前缀
        md_src = self.root / "pref_src.md"
        mf_src = self.root / "pref_src.manifest.json"
        self.run_cli("export", "--strings", src, "--include-source", "--out", md_src)
        bad3 = self.save("bad3.md", md_src.read_text(encoding="utf-8").replace("[001] Hero（Angry）：", "[001] Hero"))
        res3 = self.run_cli(
            "apply", "--script", bad3, "--manifest", mf_src, "--target", src, "--out", self.root / "o3.json", expected=2
        )
        self.assertIn("001", res3.stderr)

    def test_locked_prefix_strip_restore_and_patch_tamper_guard(self) -> None:
        rows = [
            {
                "uid": "c1",
                "file": "choices.json",
                "speaker": "Scout",
                "is_choice": True,
                "choice_prefix": "Scout: ",
                "original": "Scout: Leave it.",
                "translation": "Scout: 别碰那艘船。",
            },
            {
                "uid": "c2",
                "file": "choices.json",
                "speaker": "Captain",
                "is_choice": True,
                "locked_prefix": "Captain : ",
                "original": "Captain : Stand down.",
                "translation": "Captain : 退下。",
            },
            {
                "uid": "c3",
                "file": "choices.json",
                "speaker": "Guide",
                "original": "[ROUTE_A] Take left.",
                "translation": "[ROUTE_A] 往左走。",
            },
        ]
        src = self.save("locked.json", rows)
        md = self.root / "locked.md"
        mf = self.root / "locked.manifest.json"
        self.run_cli(
            "export", "--strings", src, "--lock-prefix-regex", r"^\[ROUTE_[A-Z]\] ", "--out", md
        )
        md_text = md.read_text(encoding="utf-8")
        # 剧本中已剥离锁定前缀，仅展示安全可改中文
        self.assertIn("[001] ▸ [选项·Scout] 别碰那艘船。", md_text)
        self.assertIn("[002] ▸ [选项·Captain] 退下。", md_text)
        self.assertIn("[003] Guide：往左走。", md_text)
        self.assertNotIn("Scout: 别碰", md_text)
        self.assertNotIn("[ROUTE_A]", md_text)

        # 1. --script 修订自动无损拼回所有锁定前缀
        edited = self.save(
            "locked_edit.md",
            md_text.replace("别碰那艘船。", "别动那艘船。").replace("往左走。", "走左边。"),
        )
        out_script = self.root / "locked_script_out.json"
        self.run_cli("apply", "--script", edited, "--manifest", mf, "--target", src, "--out", out_script)
        by_uid = {r["uid"]: r["translation"] for r in self.load(out_script)}
        self.assertEqual(by_uid["c1"], "Scout: 别动那艘船。")
        self.assertEqual(by_uid["c2"], "Captain : 退下。")
        self.assertEqual(by_uid["c3"], "[ROUTE_A] 走左边。")

        # 2. --patch：不带前缀自动拼回；带精确前缀不重复拼接
        patch_ok = self.save("patch_ok.json", [
            {"id": "001", "old": "别碰那艘船。", "new": "不许动这艘船。"},
            {"id": "002", "old": "Captain : 退下。", "new": "Captain : 立刻退下。"},
            {"id": 3, "new": "向左转。"},
        ])
        out_patch = self.root / "locked_patch_out.json"
        self.run_cli("apply", "--patch", patch_ok, "--manifest", mf, "--target", src, "--out", out_patch)
        by_uid_p = {r["uid"]: r["translation"] for r in self.load(out_patch)}
        self.assertEqual(by_uid_p["c1"], "Scout: 不许动这艘船。")
        self.assertEqual(by_uid_p["c2"], "Captain : 立刻退下。")
        self.assertEqual(by_uid_p["c3"], "[ROUTE_A] 向左转。")

        # 3. --patch 篡改锁定前缀变体必须 fail-closed（退出码 2）
        for bad_new in ("Scout : 篡改空格。", "Scout:少空格。", "Scout：全角冒号。", "scout: 小写前缀。"):
            with self.subTest(bad_new=bad_new):
                p_bad = self.save("patch_bad.json", [{"id": "001", "new": bad_new}])
                res = self.run_cli(
                    "apply", "--patch", p_bad, "--manifest", mf, "--target", src,
                    "--out", self.root / "blocked.json", expected=2,
                )
                self.assertIn("锁定前缀", res.stderr)
        p_bad_captain = self.save("patch_bad_captain.json", [{"id": "002", "new": "Captain: 少了冒号前空格。"}])
        self.run_cli(
            "apply", "--patch", p_bad_captain, "--manifest", mf, "--target", src,
            "--out", self.root / "blocked_a.json", expected=2,
        )

        # 4. --script 模式下手写重复精确前缀或篡改前缀均须 fail-closed（杜绝 Scout: Scout: 双拼）
        for bad_body in ("Scout: 手写重复前缀。", "Scout : 手写变体前缀。"):
            with self.subTest(script_bad_body=bad_body):
                ed_dup_pref = self.save("script_dup_pref.md", md_text.replace("别碰那艘船。", bad_body))
                res_sp = self.run_cli(
                    "apply", "--script", ed_dup_pref, "--manifest", mf, "--target", src,
                    "--out", self.root / "blocked_sp.json", expected=2,
                )
                self.assertIn("锁定前缀", res_sp.stderr)

    def test_empty_or_format_mismatched_script_fails_closed(self) -> None:
        src = self.save("fmt_src.json", [{"uid": "f1", "file": "a.json", "original": "Hi", "translation": "你好"}])
        md_clean = self.root / "clean.md"
        mf_clean = self.root / "clean.manifest.json"
        md_legacy = self.root / "legacy.md"
        mf_legacy = self.root / "legacy.manifest.json"
        self.run_cli("export", "--strings", src, "--out", md_clean)
        self.run_cli("export", "--strings", src, "--format", "legacy", "--out", md_legacy)

        # 1. 空/无条目的普通 Markdown 传给 --script 必须 fail-closed（不静默返回 0）
        empty_doc = self.save("empty_doc.md", "# 普通文档\n\n> 没有条目\n")
        res_empty = self.run_cli(
            "apply", "--script", empty_doc, "--manifest", mf_clean, "--target", src, "--dry-run", expected=2
        )
        self.assertIn("未解析到任何有效条目", res_empty.stderr)

        # 2. clean 剧本配 legacy manifest 必须 fail-closed（不静默丢失改动返回 0）
        res_mismatch = self.run_cli(
            "apply", "--script", md_clean, "--manifest", mf_legacy, "--target", src, "--dry-run", expected=2
        )
        self.assertIn("未解析到任何有效条目", res_mismatch.stderr)

        # 3. 合法空补丁 [] 在 --patch 模式下应正常通过（表示 0 改动）
        empty_patch = self.save("empty_patch.json", [])
        self.run_cli("apply", "--patch", empty_patch, "--manifest", mf_clean, "--target", src, "--dry-run", expected=0)

    def test_speaker_map_variants_and_tone_map_and_no_tone(self) -> None:
        rows = [
            {"uid": "s1", "file": "f.json", "locutor": "NPC.Commander_01", "tone": "Colerique", "en": "Halt!", "zh": "站住！"},
            {"uid": "s2", "file": "f.json", "locutor": "Captain", "tone": "Neutre", "en": "Wait.", "zh": "等等。"},
            {"uid": "s3", "file": "f.json", "locutor": "Warden", "tone": "Neutral", "en": "Easy.", "zh": "冷静。"},
            {"uid": "s4", "file": "f.json", "locutor": "Silence", "is_choice": True, "tone": "NONE", "en": "Stay quiet.", "zh": "保持沉默。"},
            {"uid": "s5", "file": "f.json", "locutor": "UnknownGuard", "tone": "Tired", "en": "Ugh.", "zh": "唉。"},
        ]
        src = self.save("voices_data.json", rows)

        # 结构 1：简单字典 + 嵌套 choice_speakers
        map1 = self.save("map1.json", {
            "NPC.Commander_01": "指挥官",
            "Captain": "队长",
            "choice_speakers": {"Silence": "沉默"},
        })
        tone_map = self.save("tones.json", {"Colerique": "怒", "Tired": ""})
        md1 = self.root / "out1.md"
        self.run_cli("export", "--strings", src, "--speaker-map", map1, "--tone-map", tone_map, "--out", md1)
        t1 = md1.read_text(encoding="utf-8")
        self.assertIn("[001] 指挥官（怒）：站住！", t1)
        self.assertIn("[002] 队长：等等。", t1)  # Neutre 默认省略
        self.assertIn("[003] Warden：冷静。", t1)  # Neutral 默认省略
        self.assertIn("[004] ▸ [选项·沉默] 保持沉默。", t1)
        self.assertIn("[005] UnknownGuard：唉。", t1)  # Tired 映射为空串隐藏

        # 结构 2：character_voices.json 风格列表 + 结构 3 叠加 + --no-tone
        voices_list = self.save("voices_list.json", [
            {"name": "Commander", "zh": "指挥官", "aliases": ["NPC.Commander_01"]},
            {"name": "Captain", "zh": "队长", "aliases": ["Captain"]},
            {"name": "Warden", "zh": "守卫长", "aliases": []},
        ])
        map3 = self.save("map3.json", {
            "speakers": {"UnknownGuard": "无名卫兵"},
            "choice_speakers": {"Silence": "静默"},
        })
        md2 = self.root / "out2.md"
        self.run_cli(
            "export", "--strings", src,
            "--speaker-map", voices_list, "--speaker-map", map3,
            "--no-tone", "--out", md2,
        )
        t2 = md2.read_text(encoding="utf-8")
        self.assertIn("[001] 指挥官：站住！", t2)
        self.assertIn("[002] 队长：等等。", t2)
        self.assertIn("[003] 守卫长：冷静。", t2)
        self.assertIn("[004] ▸ [选项·静默] 保持沉默。", t2)
        self.assertIn("[005] 无名卫兵：唉。", t2)

        # 验证 zh/en 输入格式无损回写
        edited_t2 = self.save("out2_edit.md", t2.replace("站住！", "停步！"))
        out_zh = self.root / "voices_applied.json"
        self.run_cli(
            "apply", "--script", edited_t2, "--manifest", self.root / "out2.manifest.json",
            "--target", src, "--out", out_zh,
        )
        applied = {r["uid"]: r["zh"] for r in self.load(out_zh)}
        self.assertEqual(applied["s1"], "停步！")
        self.assertEqual(applied["s2"], "等等。")

    def test_ink_profile_dividers_splices_and_dup_badges(self) -> None:
        rows = [
            # 顶层分支 [10]
            {"uid": "i01", "chapter_group": "Act1", "knot": "Scene_A", "path": "root[1].Scene_A[10][1].b[5]",
             "locutor": "A", "original": "Hello!", "translation": "你好！"},
            # 嵌套条件分支 [40]
            {"uid": "i02", "chapter_group": "Act1", "knot": "Scene_A", "path": "root[1].Scene_A[10][1].b[40][1].b[3]",
             "locutor": "B", "original": "Who goes there?", "translation": "来者何人？"},
            # 顶层分支 [11] + 本章复用 i01
            {"uid": "i03", "chapter_group": "Act1", "knot": "Scene_A", "path": "root[1].Scene_A[11][1].b[5]",
             "locutor": "A", "dup_of": "i01", "original": "Hello!", "translation": "你好！"},
            # 选项菜单
            {"uid": "i04", "chapter_group": "Act1", "knot": "Scene_A", "path": "root[1].Scene_A[20].Menu[0][2]",
             "locutor": "A", "is_choice": True, "choice_prefix": "A: ", "original": "A: Fight", "translation": "A: 迎战"},
            {"uid": "i05", "chapter_group": "Act1", "knot": "Scene_A", "path": "root[1].Scene_A[20].Menu[0][8]",
             "locutor": "A", "is_choice": True, "choice_prefix": "A: ", "original": "A: Talk", "translation": "A: 谈判"},
            # 选项分支 c-0 含句中拼接（前段 + 两个 .b[0] + 逗号尾段）+ 跨章复用
            {"uid": "i06", "chapter_group": "Act1", "knot": "Scene_A", "path": "root[1].Scene_A[20].Menu[0][15].c-0[10]",
             "locutor": "B", "original": "When my brother", "translation": "当我兄长"},
            {"uid": "i07", "chapter_group": "Act1", "knot": "Scene_A", "path": "root[1].Scene_A[20].Menu[0][15].c-0[12][1].b[0]",
             "locutor": "B", "original": " and sister fell", "translation": "与妹妹倒下时"},
            {"uid": "i08", "chapter_group": "Act1", "knot": "Scene_A", "path": "root[1].Scene_A[20].Menu[0][15].c-0[13][1].b[0]",
             "locutor": "B", "original": " fell", "translation": "倒下时"},
            {"uid": "i09", "chapter_group": "Act1", "knot": "Scene_A", "path": "root[1].Scene_A[20].Menu[0][15].c-0[16]",
             "locutor": "B", "original": ", nobody came.", "translation": "，无人前来相助。"},
            # c-0 内条件分支 [60] -> 汇合
            {"uid": "i10", "chapter_group": "Act1", "knot": "Scene_A", "path": "root[1].Scene_A[20].Menu[0][15].c-0[60][1].b[7]",
             "locutor": "A", "dup_of": "external_999", "original": "Sorry.", "translation": "抱歉。"},
            {"uid": "i11", "chapter_group": "Act1", "knot": "Scene_A", "path": "root[1].Scene_A[20].Menu[0][15].c-0[80]",
             "locutor": "B", "original": "Enough.", "translation": "够了。"},
            # 选项分支 c-1
            {"uid": "i12", "chapter_group": "Act1", "knot": "Scene_A", "path": "root[1].Scene_A[20].Menu[0][15].c-1[5]",
             "locutor": "A", "original": "Let us talk.", "translation": "我们谈谈。"},
        ]
        src = self.save("ink_demo.json", rows)
        md = self.root / "ink_demo.md"
        mf = self.root / "ink_demo.manifest.json"
        self.run_cli("export", "--strings", src, "--profile", "ink", "--out", md)

        text = md.read_text(encoding="utf-8")
        self.assertIn("## 文件：`Act1/Scene_A`", text)
        self.assertIn("--- 分支 [10] ---", text)
        self.assertIn("--- 条件分支 [40] ---", text)
        self.assertIn("--- 分支 [11] ---", text)
        self.assertIn("[003][复用←001] A：你好！", text)
        self.assertIn("=== 选项菜单 ===", text)
        self.assertIn("--- 选项分支 c-0 ---", text)
        # 句中拼接标注且不插入假条件分支分隔
        self.assertIn("[006][拼接] B：当我兄长", text)
        self.assertIn("[007][拼接] B：与妹妹倒下时", text)
        self.assertIn("[008][拼接] B：倒下时", text)
        self.assertIn("[009][拼接] B：，无人前来相助。", text)
        self.assertNotIn("--- 条件分支 [12] ---", text)
        self.assertNotIn("--- 条件分支 [13] ---", text)
        # 条件分支与汇合 + 跨章复用
        self.assertIn("--- 条件分支 [60] ---", text)
        self.assertIn("[010][跨章复用] A：抱歉。", text)
        self.assertIn("--- 汇合 ---", text)
        self.assertIn("--- 选项分支 c-1 ---", text)

        # 未改回写字节级一致
        out_same = self.root / "ink_same.json"
        self.run_cli("apply", "--script", md, "--manifest", mf, "--target", src, "--out", out_same)
        self.assertEqual(self.sha256_file(out_same), self.sha256_file(src))

    def test_failed_output_does_not_publish_a_success_card(self) -> None:
        src = self.save("source.json", [{"id": 1, "original": "Wait.", "translation": "稍等。"}])
        self.run_cli("export", "--strings", src, "--out", self.root / "review.md")
        patch = self.save("fix.json", [{"uid": "1", "new": "等等。"}])
        blocked = self.save("not_a_directory", "occupied")
        card = self.root / "actual.md"
        self.run_cli("apply", "--patch", patch, "--manifest", self.root / "review.manifest.json",
                     "--target", src, "--out", blocked / "v2.json", "--render-review", card, expected=1)
        self.assertFalse(card.exists())
        self.assertEqual(self.load(src)[0]["translation"], "稍等。")

    def test_review_card_requires_matching_result_directory(self) -> None:
        src = self.save("source.json", [{"id": 1, "original": "Wait.", "translation": "稍等。"}])
        self.run_cli("export", "--strings", src, "--out", self.root / "review.md")
        self.save("v1/pack_001_out.json", {"1": "稍等。"})
        self.save("v2/pack_002_out.json", {"2": "上一轮残留"})
        patch = self.save("fix.json", [{"uid": "1", "new": "等等。"}])
        card = self.root / "actual.md"
        result = self.run_cli("apply", "--patch", patch, "--manifest", self.root / "review.manifest.json",
                              "--target", self.root / "v1", "--out", self.root / "v2",
                              "--render-review", card, expected=2)
        self.assertIn("回读", result.stderr)
        self.assertFalse(card.exists())

    def test_patch_mode_formats_assertions_guards_and_review_card(self) -> None:
        rows = [
            {"uid": "p1", "key": "k1", "file": "f.json", "speaker": "Alice", "original": "Good morning.", "translation": "早安。"},
            {"uid": "p2", "key": "k2", "file": "f.json", "speaker": "Bob", "is_choice": True, "choice_prefix": "Bob: ",
             "original": "Bob: Follow me.", "translation": "Bob: 跟我来。"},
            {"uid": "p3", "key": "k3", "file": "f.json", "speaker": "Alice", "original": "Wait here.", "translation": "在这儿等着。"},
        ]
        src = self.save("patch_src.json", rows)
        md = self.root / "patch_src.md"
        mf = self.root / "patch_src.manifest.json"
        self.run_cli("export", "--strings", src, "--out", md)

        # 1. --script 与 --patch 互斥 / 必选其一
        self.run_cli("apply", "--manifest", mf, "--target", src, "--dry-run", expected=1)
        p_dummy = self.save("empty.json", [])
        self.run_cli("apply", "--script", md, "--patch", p_dummy, "--manifest", mf, "--target", src, "--dry-run", expected=1)

        # 2. 兼容包装对象 + markdown 代码块 + 多种 id/uid 写法 + --render-review + --dry-run
        fenced_patch = self.save(
            "fenced.json",
            "```json\n"
            + json.dumps({
                "revisions": [
                    {"id": "[001]", "old": "早安。", "new": "早上好。", "reason": "更自然口语"},
                    {"line_id": 2, "old": "跟我来。", "new": "随我来。", "reason": "贴合角色口吻"},
                    {"uid": "p3", "old": "在这儿等着。", "new": "在这儿等着。", "reason": "无改动测试"},
                ]
            }, ensure_ascii=False, indent=2)
            + "\n```\n",
        )
        review_dry = self.root / "review_dry.md"
        self.run_cli(
            "apply", "--patch", fenced_patch, "--manifest", mf,
            "--target", src, "--dry-run", "--render-review", review_dry,
        )
        review_text = review_dry.read_text(encoding="utf-8")
        self.assertIn("拟改动条数：2", review_text)
        self.assertIn("[001]", review_text)
        self.assertIn("`p1`", review_text)
        self.assertIn("Good morning.", review_text)
        self.assertIn("更自然口语", review_text)
        self.assertIn("[002]", review_text)
        self.assertIn("锁定前缀 `Bob: `", review_text)
        self.assertIn("Bob: 随我来。", review_text)
        # 未实际改动的 p3 不应出现在复核卡中
        self.assertNotIn("`p3`", review_text)

        # 正式应用（含 findings / patches 包装格式验证）
        for wrapper_key in ("patches", "findings"):
            p_wrap = self.save(f"wrap_{wrapper_key}.json", {
                wrapper_key: [{"id": "001", "old": "早安。", "new": "晨安。", "reason": f"via {wrapper_key}"}]
            })
            out_w = self.root / f"out_{wrapper_key}.json"
            rev_md = self.root / f"rev_{wrapper_key}.md"
            self.run_cli(
                "apply", "--patch", p_wrap, "--manifest", mf,
                "--target", src, "--out", out_w, "--render-review", rev_md,
            )
            self.assertEqual(self.load(out_w)[0]["translation"], "晨安。")
            self.assertIn(f"via {wrapper_key}", rev_md.read_text(encoding="utf-8"))
            self.assertIn("已回读核对", rev_md.read_text(encoding="utf-8"))

        # 3. old 不匹配 fail-closed（退出码 2）
        p_bad_old = self.save("bad_old.json", [{"id": "001", "old": "幻觉旧值", "new": "新值"}])
        res_old = self.run_cli(
            "apply", "--patch", p_bad_old, "--manifest", mf, "--target", src, "--dry-run", expected=2
        )
        self.assertIn("旧值断言失败", res_old.stderr)

        # 4. 补丁内重复条目 fail-closed（退出码 2）
        p_dup = self.save("dup_patch.json", [
            {"id": "001", "new": "改一"},
            {"uid": "p1", "new": "改二"},
        ])
        res_dup = self.run_cli(
            "apply", "--patch", p_dup, "--manifest", mf, "--target", src, "--dry-run", expected=2
        )
        self.assertIn("重复条目", res_dup.stderr)

        # 5. 未知 id / 未知 uid fail-closed（退出码 2）
        p_unk = self.save("unk_patch.json", [{"id": "999", "new": "不存在"}])
        self.run_cli("apply", "--patch", p_unk, "--manifest", mf, "--target", src, "--dry-run", expected=2)
        p_unk_u = self.save("unk_uid.json", [{"uid": "ghost_uid", "new": "不存在"}])
        self.run_cli("apply", "--patch", p_unk_u, "--manifest", mf, "--target", src, "--dry-run", expected=2)

    def test_dup_of_conflict_allow_fork_propagate_and_missing_child_hint(self) -> None:
        rows = [
            {"uid": "m1", "key": "k1", "file": "f.json", "original": "Hold fast!", "translation": "顶住！"},
            {"uid": "c1", "key": "k2", "file": "f.json", "dup_of": "m1", "original": "Hold fast!", "translation": "顶住！"},
            {"uid": "c2", "key": "k3", "file": "f.json", "dup_of": "m1", "original": "Hold fast!", "translation": "顶住！"},
        ]
        src = self.save("dup_src.json", rows)
        md = self.root / "dup_src.md"
        mf = self.root / "dup_src.manifest.json"
        self.run_cli("export", "--strings", src, "--out", md)

        # 1. 同主单元矛盾译文 -> 默认 fail-closed（退出码 2）
        p_conflict = self.save("p_conflict.json", [
            {"id": "001", "new": "守住阵线！"},
            {"id": "002", "new": "死守此处！"},
        ])
        res_c = self.run_cli(
            "apply", "--patch", p_conflict, "--manifest", mf, "--target", src,
            "--out", self.root / "c_blocked.json", expected=2,
        )
        self.assertIn("m1", res_c.stderr)
        self.assertIn("c1", res_c.stderr)

        # 两个子条目互相矛盾也拦截
        p_child_conflict = self.save("p_cc.json", [
            {"id": "002", "new": "译法甲"},
            {"id": "003", "new": "译法乙"},
        ])
        self.run_cli(
            "apply", "--patch", p_child_conflict, "--manifest", mf, "--target", src,
            "--out", self.root / "cc_blocked.json", expected=2,
        )

        # --script 模式矛盾同样拦截
        bad_script = self.save(
            "conflict.md",
            md.read_text(encoding="utf-8")
            .replace("[001] 顶住！", "[001] 守住阵线！")
            .replace("[002][复用←001] 顶住！", "[002][复用←001] 死守此处！"),
        )
        self.run_cli(
            "apply", "--script", bad_script, "--manifest", mf, "--target", src,
            "--out", self.root / "s_blocked.json", expected=2,
        )

        # 2. --allow-dup-fork 允许分叉
        out_fork = self.root / "forked.json"
        self.run_cli(
            "apply", "--patch", p_conflict, "--manifest", mf, "--target", src,
            "--allow-dup-fork", "--out", out_fork,
        )
        by_uid_f = {r["uid"]: r["translation"] for r in self.load(out_fork)}
        self.assertEqual((by_uid_f["m1"], by_uid_f["c1"], by_uid_f["c2"]), ("守住阵线！", "死守此处！", "顶住！"))

        # 3. --propagate-dups 主→子同步传播并记录 propagated_from
        p_master = self.save("p_master.json", [{"id": "001", "old": "顶住！", "new": "撑住！", "reason": "口语更自然"}])
        out_prop = self.root / "prop" / "out.json"
        self.run_cli(
            "apply", "--patch", p_master, "--manifest", mf, "--target", src,
            "--propagate-dups", "--out", out_prop,
        )
        by_uid_p = {r["uid"]: r["translation"] for r in self.load(out_prop)}
        self.assertEqual((by_uid_p["m1"], by_uid_p["c1"], by_uid_p["c2"]), ("撑住！", "撑住！", "撑住！"))
        revs = {r["uid"]: r for r in self.load(out_prop.parent / "revisions_applied.json")}
        self.assertNotIn("propagated_from", revs["m1"])
        self.assertEqual(revs["c1"]["propagated_from"], "m1")
        self.assertEqual(revs["c2"]["propagated_from"], "m1")

        # 若 --propagate-dups 同时有子条被改成矛盾值，仍 fail-closed
        self.run_cli(
            "apply", "--patch", p_conflict, "--manifest", mf, "--target", src,
            "--propagate-dups", "--out", self.root / "prop_block.json", expected=2,
        )

        # 4. 去重目标文件缺少子条目时，fail-closed 并友好提示主单元与剧本编号
        dedup_target = self.save("dedup_target.json", {"translations": {"m1": "顶住！"}})
        p_child_only = self.save("p_child_only.json", [{"id": "002", "new": "改子条"}])
        res_miss = self.run_cli(
            "apply", "--patch", p_child_only, "--manifest", mf, "--target", dedup_target,
            "--out", self.root / "miss_out.json", expected=2,
        )
        self.assertIn("m1", res_miss.stderr)
        self.assertIn("[001]", res_miss.stderr)

        # 去重目标仅含主条时，改主条并开启 --propagate-dups 应只写主条不报错
        out_dedup_prop = self.root / "dedup_prop.json"
        self.run_cli(
            "apply", "--patch", p_master, "--manifest", mf, "--target", dedup_target,
            "--propagate-dups", "--out", out_dedup_prop,
        )
        self.assertEqual(self.load(out_dedup_prop)["translations"], {"m1": "撑住！"})

    def test_multichapter_global_numbering_and_include_source(self) -> None:
        rows = [
            {"uid": f"u{i}", "key": f"k{i}", "file": "story.json", "speaker": "Narrator",
             "original": f"Line {i}", "translation": f"台词 {i}", "dup_of": "u1" if i == 5 else None}
            for i in range(1, 6)
        ]
        src = self.save("story.json", rows)
        chap_dir = self.root / "chaps"
        mf = self.root / "chaps.manifest.json"
        self.run_cli(
            "export", "--strings", src, "--include-source", "--max-items-per-file", "2", "--out", chap_dir
        )
        c1 = (chap_dir / "chapter_001.md").read_text(encoding="utf-8")
        c2 = (chap_dir / "chapter_002.md").read_text(encoding="utf-8")
        c3 = (chap_dir / "chapter_003.md").read_text(encoding="utf-8")
        self.assertIn("[001] Narrator：", c1)
        self.assertIn("[002] Narrator：", c1)
        self.assertIn("[003] Narrator：", c2)
        self.assertIn("[004] Narrator：", c2)
        self.assertIn("[005][复用←001] Narrator：", c3)

        # 仅改 chapter_002（顺便篡改 > EN: 验证忽略）
        (chap_dir / "chapter_002.md").write_text(
            c2.replace("> EN: Line 3", "> EN: IGNORED").replace("台词 3", "润色台词 3"),
            encoding="utf-8",
            newline="\n",
        )
        out_ch = self.root / "story_out.json"
        self.run_cli("apply", "--script", chap_dir, "--manifest", mf, "--target", src, "--out", out_ch)
        by_uid = {r["uid"]: r["translation"] for r in self.load(out_ch)}
        self.assertEqual(by_uid["u3"], "润色台词 3")
        self.assertEqual(by_uid["u1"], "台词 1")
        self.assertEqual(by_uid["u5"], "台词 5")

    def test_legacy_format_and_v1_manifest_compatibility(self) -> None:
        rows = [
            {"id": 10, "key": "k10", "file": "legacy.json", "original": "Hello", "translation": "你好"},
            {"id": 11, "key": "k11", "file": "legacy.json", "original": "Space", "translation": " "},
        ]
        src = self.save("legacy_src.json", rows)
        md = self.root / "legacy.md"
        mf = self.root / "legacy.manifest.json"
        self.run_cli("export", "--strings", src, "--format", "legacy", "--out", md)
        md_text = md.read_text(encoding="utf-8")
        self.assertIn("<!-- uid:10 -->", md_text)
        self.assertIn("#### [10]", md_text)
        self.assertIn("<!-- end:10 -->", md_text)
        mf_obj = self.load(mf)
        self.assertEqual(mf_obj["schema_version"], 1)

        # 未改回写字节级一致
        out_same = self.root / "legacy_same.json"
        self.run_cli("apply", "--script", md, "--manifest", mf, "--target", src, "--out", out_same)
        self.assertEqual(self.sha256_file(out_same), self.sha256_file(src))

        # 编辑回写
        ed = self.save("legacy_ed.md", md_text.replace("你好", "您好"))
        out_ed = self.root / "legacy_ed.json"
        self.run_cli("apply", "--script", ed, "--manifest", mf, "--target", src, "--out", out_ed)
        self.assertEqual(self.load(out_ed)[0]["translation"], "您好")
        self.assertEqual(self.load(out_ed)[1]["translation"], " ")

        # v1 manifest 也兼容 --patch（按 uid）
        p_v1 = self.save("patch_v1.json", [{"uid": "10", "old": "你好", "new": "哈喽"}])
        out_p1 = self.root / "legacy_p1.json"
        self.run_cli("apply", "--patch", p_v1, "--manifest", mf, "--target", src, "--out", out_p1)
        self.assertEqual(self.load(out_p1)[0]["translation"], "哈喽")

    def test_drift_fail_closed_and_force_in_patch_mode(self) -> None:
        src = self.save("drift_src.json", [{"uid": "d1", "file": "a.json", "original": "Hi", "translation": "旧译"}])
        drifted = self.save("drift_tgt.json", [{"uid": "d1", "file": "a.json", "original": "Hi", "translation": "他人已改"}])
        md = self.root / "drift.md"
        mf = self.root / "drift.manifest.json"
        self.run_cli("export", "--strings", src, "--out", md)

        patch = self.save("drift_patch.json", [{"id": "001", "old": "旧译", "new": "新译", "reason": "测试漂移"}])
        self.run_cli(
            "apply", "--patch", patch, "--manifest", mf, "--target", drifted,
            "--out", self.root / "blocked.json", expected=2,
        )
        out_forced = self.root / "forced" / "out.json"
        res_f = self.run_cli(
            "apply", "--patch", patch, "--manifest", mf, "--target", drifted,
            "--out", out_forced, "--force",
        )
        self.assertIn("FORCE OVERRIDE", res_f.stderr)
        self.assertEqual(self.load(out_forced)[0]["translation"], "新译")
        revs = self.load(out_forced.parent / "revisions_applied.json")
        self.assertTrue(revs[0]["forced"])
        self.assertEqual(revs[0]["manifest_expected"], "旧译")
        self.assertEqual(revs[0]["old"], "他人已改")
        self.assertEqual(revs[0]["reason"], "测试漂移")

    def test_paratranz_translator_uid_does_not_collapse_string_ids(self) -> None:
        """ParaTranz 原始导出中 uid 为译员用户 ID、id 才是词条主键，导出与回写均不得塌缩。"""
        rows = [
            {
                "id": 100001, "uid": 5001, "stage": 1, "fileId": 100,
                "key": "k1", "file": {"id": 100, "name": "ch1.rpy"},
                "original": "Line one.", "translation": "第一句。",
            },
            {
                "id": 100002, "uid": 5001, "stage": 1, "fileId": 100,
                "key": "k2", "file": {"id": 100, "name": "ch1.rpy"},
                "original": "Line two.", "translation": "第二句。",
            },
            {
                "id": 100003, "uid": None, "stage": 1, "fileId": 100,
                "key": "k3", "file": {"id": 100, "name": "ch1.rpy"},
                "original": "Line three.", "translation": "第三句。",
            },
        ]
        src = self.save("pz_raw.json", rows)
        md = self.root / "pz_raw.md"
        mf = self.root / "pz_raw.manifest.json"
        self.run_cli("export", "--strings", src, "--out", md)
        mf_obj = self.load(mf)
        self.assertEqual(sorted(mf_obj["entries"].keys()), ["100001", "100002", "100003"])

        patch = self.save("pz_patch.json", [{"uid": "100002", "old": "第二句。", "new": "第二句精修。"}])
        out_pz = self.root / "pz_raw_out.json"
        self.run_cli("apply", "--patch", patch, "--manifest", mf, "--target", src, "--out", out_pz)
        out_rows = self.load(out_pz)
        self.assertEqual([r["translation"] for r in out_rows], ["第一句。", "第二句精修。", "第三句。"])
        self.assertEqual([r["uid"] for r in out_rows], [5001, 5001, None])

    def test_wrapped_dict_of_dicts_paratranz_uid_roundtrip(self) -> None:
        """包装 dict-of-dicts ParaTranz JSON 在自动识别和 --json-key entries 下均不得被译员 uid 塌缩。"""
        wrapped = {
            "meta": "keep",
            "entries": {
                "k1": {
                    "id": 1001, "uid": 42, "stage": 1, "fileId": 100,
                    "key": "k1", "file": {"id": 100, "name": "ch1.rpy"},
                    "original": "First line.", "translation": "第一句。",
                },
                "k2": {
                    "id": 1002, "uid": 42, "stage": 1, "fileId": 100,
                    "key": "k2", "file": {"id": 100, "name": "ch1.rpy"},
                    "original": "Second line.", "translation": "第二句。",
                },
            },
        }
        src = self.save("pz_wrapped_dict.json", wrapped)

        for mode_label, extra_args in (("auto", ()), ("json_key", ("--json-key", "entries"))):
            with self.subTest(mode=mode_label):
                md = self.root / f"pz_dict_{mode_label}.md"
                mf = self.root / f"pz_dict_{mode_label}.manifest.json"
                self.run_cli("export", "--strings", src, *extra_args, "--out", md)
                mf_obj = self.load(mf)
                self.assertEqual(sorted(mf_obj["entries"].keys()), ["1001", "1002"])

                patch = self.save(f"pz_dict_patch_{mode_label}.json", [
                    {"uid": "1001", "old": "第一句。", "new": "第一句精修。"},
                    {"uid": "1002", "old": "第二句。", "new": "第二句精修。"},
                ])
                out_path = self.root / f"pz_dict_out_{mode_label}.json"
                self.run_cli(
                    "apply", "--patch", patch, "--manifest", mf,
                    "--target", src, *extra_args, "--out", out_path,
                )
                out_obj = self.load(out_path)
                self.assertEqual(out_obj["meta"], "keep")
                self.assertEqual(out_obj["entries"]["k1"]["id"], 1001)
                self.assertEqual(out_obj["entries"]["k1"]["uid"], 42)
                self.assertEqual(out_obj["entries"]["k1"]["translation"], "第一句精修。")
                self.assertEqual(out_obj["entries"]["k2"]["id"], 1002)
                self.assertEqual(out_obj["entries"]["k2"]["uid"], 42)
                self.assertEqual(out_obj["entries"]["k2"]["translation"], "第二句精修。")

        # 确认无内部 id/uid 字段的 dict-of-dicts 仍回退使用外层键名
        keyed_src = self.save("keyed_dict.json", {
            "entries": {
                "slot_a": {"original": "Alpha", "translation": "甲"},
                "slot_b": {"original": "Beta", "translation": "乙"},
            }
        })
        md_k = self.root / "keyed.md"
        mf_k = self.root / "keyed.manifest.json"
        self.run_cli("export", "--strings", keyed_src, "--out", md_k)
        ed_k = self.save("keyed_ed.md", md_k.read_text(encoding="utf-8").replace("乙", "乙精修"))
        out_k = self.root / "keyed_out.json"
        self.run_cli("apply", "--script", ed_k, "--manifest", mf_k, "--target", keyed_src, "--out", out_k)
        out_k_obj = self.load(out_k)
        self.assertEqual(out_k_obj["entries"]["slot_a"]["translation"], "甲")
        self.assertEqual(out_k_obj["entries"]["slot_b"]["translation"], "乙精修")

    def test_container_keys_and_explicit_json_key_roundtrip(self) -> None:
        for container_key in ("units", "entries", "terms", "strings"):
            with self.subTest(container_key=container_key):
                row = (
                    {"id": "t1", "key": "k1", "file": "f.json", "term": "Iron Gate", "translation": "铁门"}
                    if container_key == "terms"
                    else {"uid": "u1", "key": "k1", "file": "f.json", "original": "Iron Gate", "translation": "铁门"}
                )
                src = self.save(f"wrap_{container_key}.json", {"meta": "keep", container_key: [row]})
                md = self.root / f"wrap_{container_key}.md"
                mf = self.root / f"wrap_{container_key}.manifest.json"
                self.run_cli("export", "--strings", src, "--out", md)
                ed = self.save(f"wrap_{container_key}_ed.md", md.read_text(encoding="utf-8").replace("铁门", "玄铁大门"))
                out = self.root / f"wrap_{container_key}_out.json"
                self.run_cli("apply", "--script", ed, "--manifest", mf, "--target", src, "--out", out)
                res = self.load(out)
                self.assertEqual(res["meta"], "keep")
                self.assertEqual(res[container_key][0]["translation"], "玄铁大门")

        # 显式 --json-key 支持自定义容器键导出与回写
        custom_src = self.save("custom_container.json", {
            "dialogue_pool": [
                {"uid": "d1", "key": "k1", "file": "s.json", "original": "Move on.", "translation": "继续前进。"},
            ]
        })
        md_c = self.root / "custom.md"
        mf_c = self.root / "custom.manifest.json"
        self.run_cli("export", "--strings", custom_src, "--json-key", "dialogue_pool", "--out", md_c)
        ed_c = self.save("custom_ed.md", md_c.read_text(encoding="utf-8").replace("继续前进。", "向前走。"))
        out_c = self.root / "custom_out.json"
        self.run_cli("apply", "--script", ed_c, "--manifest", mf_c, "--target", custom_src, "--json-key", "dialogue_pool", "--out", out_c)
        self.assertEqual(self.load(out_c)["dialogue_pool"][0]["translation"], "向前走。")

    def test_consecutive_choices_merged_under_single_menu_header(self) -> None:
        # 1. general 模式：连续 3 条选项仅在首条前输出一次 === 选项菜单 ===，隔开后第二组再输出一次
        rows_gen = [
            {"uid": "g1", "key": "k1", "file": "ch1.json", "speaker": "Guide", "original": "Pick a path.", "translation": "选一条路吧。"},
            {"uid": "g2", "key": "k2", "file": "ch1.json", "speaker": "Hero", "is_choice": True, "original": "Left", "translation": "往左走。"},
            {"uid": "g3", "key": "k3", "file": "ch1.json", "speaker": "Hero", "is_choice": True, "original": "Right", "translation": "往右走。"},
            {"uid": "g4", "key": "k4", "file": "ch1.json", "speaker": "Hero", "is_choice": True, "original": "Back", "translation": "回头。"},
            {"uid": "g5", "key": "k5", "file": "ch1.json", "speaker": "Guide", "original": "Are you sure?", "translation": "你确定吗？"},
            {"uid": "g6", "key": "k6", "file": "ch1.json", "speaker": "Hero", "is_choice": True, "original": "Yes", "translation": "确定。"},
            {"uid": "g7", "key": "k7", "file": "ch1.json", "speaker": "Hero", "is_choice": True, "original": "No", "translation": "再想想。"},
        ]
        src_gen = self.save("choices_gen.json", rows_gen)
        md_gen = self.root / "choices_gen.md"
        mf_gen = self.root / "choices_gen.manifest.json"
        self.run_cli("export", "--strings", src_gen, "--out", md_gen)
        text_gen = md_gen.read_text(encoding="utf-8")
        gen_lines = text_gen.splitlines()
        self.assertEqual(gen_lines.count("=== 选项菜单 ==="), 2)
        first_menu_idx = gen_lines.index("=== 选项菜单 ===")
        idx_002 = next(i for i, ln in enumerate(gen_lines) if ln.startswith("[002]"))
        idx_005 = next(i for i, ln in enumerate(gen_lines) if ln.startswith("[005]"))
        self.assertLess(first_menu_idx, idx_002)
        self.assertNotIn("=== 选项菜单 ===", gen_lines[idx_002:idx_005])

        # 无损往返校验
        out_gen = self.root / "choices_gen_out.json"
        self.run_cli("apply", "--script", md_gen, "--manifest", mf_gen, "--target", src_gen, "--out", out_gen)
        self.assertEqual(self.sha256_file(out_gen), self.sha256_file(src_gen))

        # 2. ink 模式：连续选项即使路径容器不同也不重复刷出 === 选项菜单 ===
        rows_ink = [
            {"uid": "ik1", "chapter_group": "Act1", "knot": "Hub", "path": "root[1].Hub[10].M0[0][2]",
             "locutor": "A", "is_choice": True, "original": "Opt 1", "translation": "选项一"},
            {"uid": "ik2", "chapter_group": "Act1", "knot": "Hub", "path": "root[1].Hub[10].M1[0][2]",
             "locutor": "A", "is_choice": True, "original": "Opt 2", "translation": "选项二"},
            {"uid": "ik3", "chapter_group": "Act1", "knot": "Hub", "path": "choice_flat_3",
             "locutor": "A", "is_choice": True, "original": "Opt 3", "translation": "选项三"},
            {"uid": "ik4", "chapter_group": "Act1", "knot": "Hub", "path": "root[1].Hub[20]",
             "locutor": "B", "original": "Done.", "translation": "好了。"},
        ]
        src_ink = self.save("choices_ink.json", rows_ink)
        md_ink = self.root / "choices_ink.md"
        self.run_cli("export", "--strings", src_ink, "--profile", "ink", "--out", md_ink)
        text_ink = md_ink.read_text(encoding="utf-8")
        self.assertEqual(text_ink.splitlines().count("=== 选项菜单 ==="), 1)
        self.assertIn("--- 汇合 ---", text_ink)

    def test_enrich_patch_with_manifest_input_extra_langs_context_and_warnings(self) -> None:
        corpus = {
            "units": [
                {"uid": "u1", "key": "k1", "file": "ch1.json", "speaker": "Guide", "original": "Line before 1.", "translation": "上文第一句。"},
                {"uid": "u2", "key": "k2", "file": "ch1.json", "speaker": "Guide", "original": "Line before 2.", "translation": "上文第二句。"},
                {"uid": "u3", "key": "k3", "file": "ch1.json", "speaker": "Scout", "is_choice": True, "choice_prefix": "Scout: ",
                 "original": "Scout: Hold the gate.", "translation": "Scout: 守住城门。"},
                {"uid": "u4", "key": "k4", "file": "ch1.json", "speaker": "Guide", "original": "Line after 1.", "translation": "下文第一句。"},
                {"uid": "u5", "key": "k5", "file": "ch1.json", "speaker": "Guide", "original": "Line after 2.", "translation": "下文第二句。"},
                {"uid": "u6", "key": "k6", "file": "ch2.json", "speaker": "Hero", "original": "Other file line.", "translation": "另一文件台词。"},
            ]
        }
        src = self.save("corpus_units.json", corpus)
        md = self.root / "script.md"
        mf = self.root / "script.manifest.json"
        self.run_cli("export", "--strings", src, "--out", md)

        # 附加多语种原稿：JSON 容器 + TSV（带表头）
        fr_path = self.save("fr.json", {
            "entries": [
                {"uid": "u3", "key": "k3", "fr": "Scout : Tenez la porte."},
                {"uid": "u6", "key": "k6", "fr": "Autre ligne."},
            ]
        })
        ru_path = self.save("ru.tsv", "uid\ttext\nu3\tРазведчик: Держите ворота.\nu6\tДругая строка.\n")

        # 补丁包含：正常项（按 script_id 003）、old 漂移项（u6）、未知 uid 项（ghost_99）
        patch = self.save("patch.json", {
            "revisions": [
                {"id": "003", "old": "守住城门。", "new": "死守城门。", "reason": "语气更有力"},
                {"uid": "u6", "old": "错误旧译", "new": "改后他文件台词。", "reason": "测试漂移告警"},
                {"uid": "ghost_99", "old": "无", "new": "幽灵译文", "reason": "测试未知 uid"},
            ]
        })
        out_json = self.root / "enriched.json"
        out_md = self.root / "enriched.md"
        self.run_cli(
            "enrich-patch",
            "--patch", patch,
            "--manifest", mf,
            "--input", src,
            "--extra-lang", f"fr={fr_path}",
            "--extra-lang", f"ru={ru_path}",
            "--context-window", "2",
            "--out", out_json,
            "--render-md", out_md,
        )

        data = self.load(out_json)
        self.assertEqual(data["schema_version"], 1)
        self.assertEqual(data["patch_count"], 3)
        self.assertEqual(data["extra_langs"], ["fr", "ru"])
        self.assertEqual(len(data["items"]), 3)

        it0 = data["items"][0]
        self.assertEqual(it0["uid"], "u3")
        self.assertEqual(it0["file"], "ch1.json")
        self.assertEqual(it0["key"], "k3")
        self.assertEqual(it0["speaker"], "Scout")
        self.assertEqual(it0["locked_prefix"], "Scout: ")
        self.assertEqual(it0["orig"], "Scout: Hold the gate.")
        self.assertEqual(it0["extra_orig"], {"fr": "Scout : Tenez la porte.", "ru": "Разведчик: Держите ворота."})
        self.assertEqual(it0["old"], "Scout: 守住城门。")
        self.assertEqual(it0["new"], "死守城门。")
        self.assertEqual(it0["reason"], "语气更有力")
        self.assertEqual([c["uid"] for c in it0["context_before"]], ["u1", "u2"])
        self.assertEqual([c["uid"] for c in it0["context_after"]], ["u4", "u5"])
        self.assertEqual(it0["warnings"], [])

        # u6 在 ch2.json 中，context_before 不得跨文件混入 ch1.json，且报 old 漂移
        it1 = data["items"][1]
        self.assertEqual(it1["uid"], "u6")
        self.assertEqual(it1["context_before"], [])
        self.assertEqual(it1["context_after"], [])
        self.assertTrue(any("old 漂移" in w for w in it1["warnings"]))

        # ghost_99 未在 manifest/input 找到，也未在 extra-lang 找到，记录告警而不崩溃
        it2 = data["items"][2]
        self.assertEqual(it2["uid"], "ghost_99")
        self.assertTrue(any("未在 manifest 或 input 中找到" in w for w in it2["warnings"]))

        md_text = out_md.read_text(encoding="utf-8")
        self.assertIn("# 补丁双语核真包", md_text)
        self.assertIn("Scout: Hold the gate.", md_text)
        self.assertIn("Scout : Tenez la porte.", md_text)
        self.assertIn("Разведчик: Держите ворота.", md_text)
        self.assertIn("语气更有力", md_text)
        self.assertIn("上文第一句。", md_text)
        self.assertIn("下文第一句。", md_text)

        # 仅传 --input（不传 --manifest）同样工作正常
        solo_patch = self.save("solo_patch.json", [{"uid": "u4", "old": "下文第一句。", "new": "下文首句。"}])
        solo_out = self.root / "solo_enriched.json"
        self.run_cli(
            "enrich-patch", "--patch", solo_patch, "--input", src,
            "--context-window", "1", "--out", solo_out,
        )
        solo_item = self.load(solo_out)["items"][0]
        self.assertEqual(solo_item["orig"], "Line after 1.")
        self.assertEqual([c["uid"] for c in solo_item["context_before"]], ["u3"])
        self.assertEqual([c["uid"] for c in solo_item["context_after"]], ["u5"])
        self.assertEqual(solo_item["warnings"], [])

    def test_blind_zh_patch_requires_bilingual_verification(self) -> None:
        src = self.save("blind_src.json", [
            {"uid": "b1", "key": "k1", "file": "ch1.json", "original": "Hold fast.", "translation": "顶住。"},
            {"uid": "b2", "key": "k2", "file": "ch1.json", "original": "Stay calm.", "translation": "冷静。"},
        ])
        md = self.root / "blind.md"
        mf = self.root / "blind.manifest.json"
        self.run_cli("export", "--strings", src, "--out", md)

        # 1. 顶层 origin=blind_zh 且未标 bilingual_verified: true -> 拒绝落盘（退出码 2）
        p_top_unverified = self.save("p_top_unverified.json", {
            "origin": "blind_zh",
            "patches": [{"uid": "b1", "old": "顶住。", "new": "稳住。"}],
        })
        r1 = self.run_cli(
            "apply", "--patch", p_top_unverified, "--manifest", mf, "--target", src,
            "--out", self.root / "blocked1.json", expected=2,
        )
        self.assertIn("enrich-patch", r1.stderr)
        self.assertFalse((self.root / "blocked1.json").exists())

        # 2. 单条 blind_zh: true 且未标 bilingual_verified: true -> 拒绝落盘（退出码 2）
        p_item_unverified = self.save("p_item_unverified.json", [
            {"uid": "b1", "old": "顶住。", "new": "稳住。", "blind_zh": True},
        ])
        r2 = self.run_cli(
            "apply", "--patch", p_item_unverified, "--manifest", mf, "--target", src,
            "--out", self.root / "blocked2.json", expected=2,
        )
        self.assertIn("b1", r2.stderr)

        # 3. 顶层 bilingual_verified: true 但某条显式 false -> 仍须拒绝落盘（退出码 2）
        p_override_false = self.save("p_override_false.json", {
            "origin": "blind_zh",
            "bilingual_verified": True,
            "patches": [
                {"uid": "b1", "old": "顶住。", "new": "稳住。"},
                {"uid": "b2", "old": "冷静。", "new": "沉住气。", "bilingual_verified": False},
            ],
        })
        r3 = self.run_cli(
            "apply", "--patch", p_override_false, "--manifest", mf, "--target", src,
            "--out", self.root / "blocked3.json", expected=2,
        )
        self.assertIn("b2", r3.stderr)

        # 4. 顶层或逐条显式 bilingual_verified: true -> 正常放行
        p_top_ok = self.save("p_top_ok.json", {
            "origin": "blind_zh",
            "bilingual_verified": True,
            "patches": [{"uid": "b1", "old": "顶住。", "new": "稳住。"}],
        })
        out_ok1 = self.root / "ok1.json"
        self.run_cli("apply", "--patch", p_top_ok, "--manifest", mf, "--target", src, "--out", out_ok1, expected=0)
        self.assertEqual(self.load(out_ok1)[0]["translation"], "稳住。")

        p_item_ok = self.save("p_item_ok.json", {
            "origin": "blind_zh",
            "patches": [{"uid": "b2", "old": "冷静。", "new": "保持冷静。", "bilingual_verified": True}],
        })
        out_ok2 = self.root / "ok2.json"
        self.run_cli("apply", "--patch", p_item_ok, "--manifest", mf, "--target", src, "--out", out_ok2, expected=0)
        self.assertEqual(self.load(out_ok2)[1]["translation"], "保持冷静。")

        # 5. 普通无 blind_zh 标记的旧补丁完全向后兼容
        p_plain = self.save("p_plain.json", [{"uid": "b1", "old": "顶住。", "new": "守住。"}])
        out_plain = self.root / "plain.json"
        self.run_cli("apply", "--patch", p_plain, "--manifest", mf, "--target", src, "--out", out_plain, expected=0)
        self.assertEqual(self.load(out_plain)[0]["translation"], "守住。")

    def test_enrich_patch_preserves_blind_zh_provenance_metadata(self) -> None:
        src = self.save("prov_src.json", [
            {"uid": "p1", "key": "k1", "file": "ch1.json", "original": "Hold fast.", "translation": "顶住。"},
            {"uid": "p2", "key": "k2", "file": "ch1.json", "original": "Stay calm.", "translation": "冷静。"},
        ])
        md = self.root / "prov.md"
        mf = self.root / "prov.manifest.json"
        self.run_cli("export", "--strings", src, "--out", md)

        # 1. 顶层 origin="blind_zh" + 条目级 blind_zh / bilingual_verified 必须完整保留，且绝不伪造 bilingual_verified=True
        blind_patch = self.save("prov_blind.json", {
            "origin": "blind_zh",
            "patches": [
                {"uid": "p1", "old": "顶住。", "new": "稳住。", "reason": "顺读候选"},
                {"uid": "p2", "old": "冷静。", "new": "沉住气。", "blind_zh": True, "bilingual_verified": False},
            ],
        })
        out_json = self.root / "prov_enriched.json"
        out_md = self.root / "prov_enriched.md"
        self.run_cli(
            "enrich-patch", "--patch", blind_patch, "--manifest", mf,
            "--out", out_json, "--render-md", out_md, expected=0,
        )
        enriched = self.load(out_json)
        self.assertEqual(enriched["origin"], "blind_zh")
        self.assertNotIn("bilingual_verified", enriched)
        self.assertNotIn("bilingual_verified", enriched["items"][0])
        self.assertIs(enriched["items"][1]["blind_zh"], True)
        self.assertIs(enriched["items"][1]["bilingual_verified"], False)
        md_text = out_md.read_text(encoding="utf-8")
        self.assertIn("blind_zh", md_text)
        self.assertIn("bilingual_verified", md_text)

        # 2. 普通无溯源字段的补丁保持旧 schema 不多塞字段
        plain_patch = self.save("prov_plain.json", [{"uid": "p1", "old": "顶住。", "new": "守住。"}])
        out_plain = self.root / "prov_plain_enriched.json"
        out_plain_md = self.root / "prov_plain_enriched.md"
        self.run_cli(
            "enrich-patch", "--patch", plain_patch, "--manifest", mf,
            "--out", out_plain, "--render-md", out_plain_md, expected=0,
        )
        plain_enriched = self.load(out_plain)
        for k in ("origin", "blind_zh", "bilingual_verified"):
            self.assertNotIn(k, plain_enriched)
            self.assertNotIn(k, plain_enriched["items"][0])
        self.assertNotIn("来源溯源", out_plain_md.read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main(verbosity=2)
