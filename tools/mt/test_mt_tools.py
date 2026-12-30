#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""AI/MT 协作套件纯离线单元测试（Python 标准库 unittest，零外部依赖）。"""

from __future__ import annotations

import csv
import hashlib
import io
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
import urllib.error
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest.mock import Mock, patch

TOOL_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(TOOL_DIR))

import build_web_packs as bwp  # noqa: E402
import extract_style_samples as ess  # noqa: E402
import inspect_pz_snapshot as ips  # noqa: E402
import qa_check as qc  # noqa: E402
import render_script as rsc  # noqa: E402
import run_mt_api as api  # noqa: E402
import style_lint as sl  # noqa: E402


class TestMtToolkit(unittest.TestCase):
    def test_multi_page_natural_order_and_dedup(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            # s10 应排在 s2 之后，且 project.json / files.json / terms1.json 在目录模式下应自动跳过
            (root / "s1.json").write_text(
                json.dumps({"results": [{"id": 1, "key": "ev_a_1", "original": "First", "translation": "一", "stage": 9}]}),
                encoding="utf-8",
            )
            (root / "s2.json").write_text(
                json.dumps({"results": [{"id": 2, "key": "ev_a_2", "original": "Second", "translation": "二", "stage": 9}]}),
                encoding="utf-8",
            )
            (root / "s10.json").write_text(
                json.dumps({"results": [
                    {"id": 2, "key": "ev_a_2", "original": "Second", "translation": "二", "stage": 9},
                    {"id": 3, "key": "ev_a_3", "original": "Third", "translation": "三", "stage": 9},
                ]}),
                encoding="utf-8",
            )
            (root / "project.json").write_text(json.dumps({"id": 123, "name": "Demo"}), encoding="utf-8")
            (root / "files.json").write_text(json.dumps({"value": [{"id": 1, "name": "events.json"}]}), encoding="utf-8")
            (root / "terms1.json").write_text(json.dumps({"results": []}), encoding="utf-8")

            paths_glob = bwp.expand_input_paths([str(root / "s*.json")])
            self.assertEqual([p.name for p in paths_glob], ["s1.json", "s2.json", "s10.json"])

            paths_dir = bwp.expand_input_paths([str(root)])
            self.assertEqual([p.name for p in paths_dir], ["s1.json", "s2.json", "s10.json"])

            rows = bwp.load_strings_multi(paths_dir)
            self.assertEqual([r["id"] for r in rows], [1, 2, 3])

    def test_extract_samples_weighted_dedup_and_dynamic_prompt(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            # 模拟大文件（200 条）与小文件（10 条 + 5 条重复）
            rows = []
            for i in range(200):
                rows.append({
                    "id": 1000 + i,
                    "key": f"events_big{i:03d}_steps_s1_description",
                    "file": "events_release.json",
                    "original": f"The team marches across bridge {i} while /rangers/ scout ahead.",
                    "translation": f"小队穿过第 {i} 座桥，/巡林员/在前方侦察。",
                    "stage": 9,
                })
            for i in range(10):
                rows.append({
                    "id": 2000 + i,
                    "key": f"events_small{i:02d}_choices_0_description",
                    "file": "events_batch.json",
                    "original": f"Inspect camp perimeter {i}.",
                    "translation": f"巡查营地外围 {i}。",
                    "stage": 9,
                })
            # 重复文案应被自动去重
            for i in range(5):
                rows.append({
                    "id": 3000 + i,
                    "key": f"events_dup{i:02d}_choices_0_description",
                    "file": "events_batch.json",
                    "original": "Inspect camp perimeter 0.",
                    "translation": "巡查营地外围 0。",
                    "stage": 9,
                })

            src = root / "strings.json"
            out = root / "samples.md"
            src.write_text(json.dumps(rows, ensure_ascii=False), encoding="utf-8")

            res = subprocess.run(
                [
                    sys.executable, "-B",
                    str(TOOL_DIR / "extract_style_samples.py"),
                    "--strings", str(src),
                    "--min-stage", "9",
                    "--max-samples", "30",
                    "--out", str(out),
                ],
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(res.returncode, 0, msg=res.stderr)
            md = out.read_text(encoding="utf-8")
            # 1. 不应出现未转义断行 bug（如 `<br>`、` 换行 `、`[tag]`）
            self.assertNotIn("`<br>`、`\n`", md)
            # 2. 样本标题含 id
            self.assertIn("id: `", md)
            # 3. 提示词应明确提示未覆盖文体标注而非强行要求四类全写
            self.assertIn("本次样本未覆盖，需另行补充", md)
            self.assertIn("严格盲测隔离", md)
            # 4. 重复原文被去重，小文件不会拿走一半名额（应明显少于 15 条）
            small_hits = md.count("`events_batch.json`")
            self.assertGreaterEqual(small_hits, 1)
            self.assertLessEqual(small_hits, 12)
            self.assertEqual(md.count("Inspect camp perimeter 0."), 1)

    def test_slash_term_stays_strict_and_key_and_event_group_preserved(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            terms = [
                {
                    "id": 1,
                    "term": "beacon",
                    "variants": ["beacons"],
                    "translation": "/灯塔/",
                    "pos": "noun",
                    "caseSensitive": False,
                    "note": "照搬原文斜杠格式",
                },
                {
                    "id": 2,
                    "term": "turn",
                    "variants": ["turns"],
                    "translation": "轮次",
                    "pos": "noun",
                    "caseSensitive": False,
                    "note": "UI",
                },
                {
                    "id": 3,
                    "term": "Scout",
                    "variants": [],
                    "translation": "/斥候/",
                    "pos": "noun",
                    "caseSensitive": False,
                    "note": "",
                },
            ]
            # 事件 A 共 3 条，事件 B 共 3 条；max_items=4 时应按事件整组切为 [3条, 3条]，不把事件 B 腰斩
            strings = [
                {"id": 101, "key": "events_evAAA1_title", "file": "events_batch.json", "stage": 1, "original": "Return to the /beacon/", "translation": "返回信标"},
                {"id": 102, "key": "events_evAAA1_steps_s1_description", "file": "events_batch.json", "stage": 1, "original": "We scout the road, leave /beacon/, and meet your /scout/.\n\nPrepare for %price% and <<Image:Map>>.", "translation": "我们侦察道路，离开/beacon/去见/斥候/。准备%price%和<<Image:Map>>。"},
                {"id": 103, "key": "events_evAAA1_steps_s1_choices_0_description", "file": "events_batch.json", "stage": 1, "original": "Take a turn down the lane (50% chance).", "translation": "拐进小巷（50% 几率）。"},
                {"id": 201, "key": "events_evBBB2_title", "file": "events_batch.json", "stage": 1, "original": "Second Event", "translation": "事件二"},
                {"id": 202, "key": "events_evBBB2_steps_s1_description", "file": "events_batch.json", "stage": 1, "original": "Another scene unfolds.", "translation": "另一幕展开。"},
                {"id": 203, "key": "events_evBBB2_steps_s1_choices_0_description", "file": "events_batch.json", "stage": 1, "original": "Move on.", "translation": "继续前行。"},
            ]
            (root / "terms.json").write_text(json.dumps(terms, ensure_ascii=False), encoding="utf-8")
            (root / "strings.json").write_text(json.dumps(strings, ensure_ascii=False), encoding="utf-8")

            packs_dir = root / "packs"
            res = subprocess.run(
                [
                    sys.executable, "-B",
                    str(TOOL_DIR / "build_web_packs.py"),
                    "--strings", str(root / "strings.json"),
                    "--terms", str(root / "terms.json"),
                    "--mode", "review",
                    "--target-stages", "1",
                    "--max-items", "4",
                    "--out-dir", str(packs_dir),
                ],
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(res.returncode, 0, msg=res.stderr)

            p1 = json.loads((packs_dir / "pack_001.json").read_text(encoding="utf-8"))
            p2 = json.loads((packs_dir / "pack_002.json").read_text(encoding="utf-8"))
            # 事件分组保护：两包各 3 条，无腰斩
            self.assertEqual([x["uid"] for x in p1["items"]], ["101", "102", "103"])
            self.assertEqual([x["uid"] for x in p2["items"]], ["201", "202", "203"])

            # 提示词里必须保留 key 且无未转义换行断行 bug
            prompt = p1["prompt_full"]
            self.assertIn('"key": "events_evAAA1_title"', prompt)
            self.assertNotIn("`[tag]`、`\n`", prompt)

            # 术语分级：beacon（6字母小写斜杠专词）与 Scout 为 A 档 strict；UI 词 turn 在叙事文件中被过滤
            by_term = {t["term"]: t for t in p1["matched_terms"]}
            self.assertIn("beacon", by_term)
            self.assertEqual(by_term["beacon"]["tier"], "strict")
            self.assertIn("Scout", by_term)
            self.assertEqual(by_term["Scout"]["tier"], "strict")
            self.assertNotIn("turn", by_term)

            # MARK_RE 扫描：%price% 与 <<Image:Map>> 完整命中，且 50% chance 不误报
            marks_102 = p1["items"][1]["marks"]
            self.assertEqual(marks_102.get("%price%"), 1)
            self.assertEqual(marks_102.get("<<Image:Map>>"), 1)
            self.assertNotIn("%p", marks_102)
            self.assertEqual(p1["items"][2]["marks"], {})

            # --key-filter 精准单事件截取测试
            filtered_dir = root / "packs_filtered"
            res_f = subprocess.run(
                [
                    sys.executable, "-B",
                    str(TOOL_DIR / "build_web_packs.py"),
                    "--strings", str(root / "strings.json"),
                    "--key-filter", "evBBB2",
                    "--target-stages", "1",
                    "--out-dir", str(filtered_dir),
                ],
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(res_f.returncode, 0, msg=res_f.stderr)
            pf = json.loads((filtered_dir / "pack_001.json").read_text(encoding="utf-8"))
            self.assertEqual([x["uid"] for x in pf["items"]], ["201", "202", "203"])

    def test_qa_catches_new_marks_slash_en_multi_slash_and_punct(self) -> None:
        pack = {
            "pack_id": "pack_001",
            "matched_terms": [
                {
                    "term": "beacon",
                    "translation": "/灯塔/",
                    "translation_options": ["/灯塔/", "灯塔"],
                    "slash_wrapped": True,
                    "aliases": ["beacon", "beacons"],
                    "caseSensitive": False,
                    "tier": "strict",
                },
                {
                    "term": "Blue Valley",
                    "translation": "青蓝谷",
                    "translation_options": ["青蓝谷"],
                    "slash_wrapped": False,
                    "aliases": ["Blue Valley"],
                    "caseSensitive": False,
                    "tier": "strict",
                },
            ],
            "items": [
                {
                    "uid": "1",
                    "key": "k1",
                    "file": "events.json",
                    "original": "Return to /beacon/.",
                },
                {
                    "uid": "2",
                    "key": "k2",
                    "file": "events.json",
                    "original": "Leave /beacon/ and reach /beacon/.\n\n*Sea Breeze*: %windrate% <<Image:Icon>>",
                },
                {
                    "uid": "3",
                    "key": "k3",
                    "file": "events.json",
                    "original": "'Cross the Blue Valley, yes, the Blue Valley!'",
                },
                {
                    "uid": "4",
                    "key": "k4",
                    "file": "events.json",
                    "original": 'Pay <color="red">{0}</color> gold.',
                },
            ],
        }

        # 问题译文：
        # 1: 残留英文 /beacon/ + 缺硬术语 /灯塔/
        # 2: 2 处 /beacon/ 只加了 1 处斜杠 + 丢光换行 + 漏 *强调* + 篡改 %windrate% + 破损 <<Image:Icon>>
        # 3: 2 处 Blue Valley 1 对 1 错 + 英文半角直双引号
        # 4: HTML 属性带引号（合法！不应误报 W_PUNCT_STYLE）
        bad_trans = {
            "1": "返回/beacon/。",
            "2": "离开/灯塔/后回到灯塔。海上微风：%windrate <Image:Icon>",
            "3": '"穿越青蓝谷，没错，蓝山谷！"',
            "4": '支付 <color="red">{0}</color> 金币。',
        }
        rep = qc.check_pack(pack, bad_trans, strict_newline=True)
        self.assertEqual(rep["gate"], "FAIL")

        err_pairs = {(e["uid"], e["code"]) for e in rep["errors"]}
        warn_pairs = {(w["uid"], w["code"]) for w in rep["warnings"]}

        self.assertIn(("2", "E_MARK_MISMATCH"), err_pairs)
        self.assertIn(("2", "W_NEWLINE_DIFF"), err_pairs)
        self.assertIn(("1", "W_SLASH_EN_RESIDUAL"), warn_pairs)
        self.assertIn(("1", "W_TERM_MISSING"), warn_pairs)
        self.assertIn(("2", "W_TERM_SLASH_FMT"), warn_pairs)
        self.assertIn(("2", "W_STYLE_DELIM_DIFF"), warn_pairs)
        self.assertIn(("3", "W_TERM_COUNT_LOW"), warn_pairs)
        self.assertIn(("3", "W_PUNCT_STYLE"), warn_pairs)
        # 4 号条目的 <color="red"> 被 strip_marks 剥离，绝不能误报 W_PUNCT_STYLE
        self.assertNotIn(("4", "W_PUNCT_STYLE"), warn_pairs)

        # 修复后的干净译文：0 错 0 告警
        good_trans = {
            "1": "返回/灯塔/。",
            "2": "离开/灯塔/后回到/灯塔/。\n\n*海上微风*：%windrate% <<Image:Icon>>",
            "3": "“穿越青蓝谷，没错，青蓝谷！”",
            "4": '支付 <color="red">{0}</color> 金币。',
        }
        rep_ok = qc.check_pack(pack, good_trans, strict_newline=True)
        self.assertEqual(rep_ok["gate"], "PASS")
        self.assertEqual(rep_ok["error_count"], 0)
        self.assertEqual(rep_ok["warning_count"], 0)

    def test_qa_report_records_options_and_exports_pz(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            packs_dir = root / "packs"
            trans_dir = root / "out"
            export_dir = root / "pz_export"
            report_path = root / "report.json"
            packs_dir.mkdir()
            trans_dir.mkdir()

            pack = {
                "schema_version": 2,
                "pack_id": "pack_001",
                "matched_terms": [],
                "items": [
                    {"uid": "10", "key": "k10", "file": "demo.json", "original": "Line 1\nLine 2"},
                ],
            }
            (packs_dir / "pack_001.json").write_text(json.dumps(pack, ensure_ascii=False), encoding="utf-8")
            (trans_dir / "pack_001_out.json").write_text(json.dumps({"10": "第一行\n第二行"}, ensure_ascii=False), encoding="utf-8")

            res = subprocess.run(
                [
                    sys.executable, "-B",
                    str(TOOL_DIR / "qa_check.py"),
                    "--packs-dir", str(packs_dir),
                    "--trans-dir", str(trans_dir),
                    "--strict-newline",
                    "--check-context-terms",
                    "--report", str(report_path),
                    "--export-pz", str(export_dir),
                ],
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(res.returncode, 0, msg=res.stderr)
            rep = json.loads(report_path.read_text(encoding="utf-8"))
            self.assertEqual(rep["overall_gate"], "PASS")
            self.assertEqual(rep["options"]["strict_newline"], True)
            self.assertEqual(rep["options"]["check_context_terms"], True)
            exported = json.loads((export_dir / "demo.json").read_text(encoding="utf-8"))
            self.assertEqual(len(exported), 1)
            self.assertEqual(exported[0]["stage"], 1)

    def test_inspect_snapshot_and_blind_audit_and_compare_baseline(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            pz = root / "pz"
            pz.mkdir()
            # 构造分页快照：stage 9 已校对 + stage 1 丢换行/直引号机翻完整事件 + stage 3 人工完好在审稿
            s1_rows = [
                {"id": 1000001, "key": "events_goldA1_steps_s1_description", "file": "events_release.json", "stage": 9, "original": "The /beacon/ stands quiet at dusk.\n\n'Keep watch,' the captain says.", "translation": "黄昏时分，/灯塔/一片寂静。\n\n“保持警戒，”队长说。"},
                {"id": 1000002, "key": "events_goldA1_steps_s1_choices_0_description", "file": "events_release.json", "stage": 9, "original": "Enter the /beacon/.", "translation": "进入/灯塔/。"},
                {"id": 2000001, "key": "events_draftB1_title", "file": "events_batch.json", "stage": 1, "original": "Troubles at the /beacon/", "translation": "信标风波"},
                {"id": 2000002, "key": "events_draftB1_steps_s1_description", "file": "events_batch.json", "stage": 1, "original": "A guard blocks your path.\n\n'Leave now,' he growls.", "translation": '一名卫兵拦住去路。"立刻离开，"他低吼道。'},
                {"id": 2000003, "key": "events_draftB1_steps_s1_choices_0_description", "file": "events_batch.json", "stage": 1, "original": "Return to the /beacon/.", "translation": "返回/beacon/。"},
            ]
            s2_rows = [
                {"id": 3000001, "key": "events_humanC1_steps_s1_description", "file": "events_batch.json", "stage": 3, "original": "Line one.\n\nLine two.", "translation": "第一段。\n\n第二段。"},
            ]
            terms = [
                {"id": 1, "term": "beacon", "variants": [], "translation": "/灯塔/", "pos": "noun", "caseSensitive": False, "note": ""},
            ]
            (pz / "s1.json").write_text(json.dumps({"results": s1_rows}, ensure_ascii=False), encoding="utf-8")
            (pz / "s2.json").write_text(json.dumps({"results": s2_rows}, ensure_ascii=False), encoding="utf-8")
            (pz / "terms1.json").write_text(json.dumps({"results": terms}, ensure_ascii=False), encoding="utf-8")
            (pz / "project.json").write_text(json.dumps({"id": 12345}), encoding="utf-8")

            # 1. inspect_pz_snapshot.py 应区分 stage 1 丢换行/直引号 与 stage 3 人工完好，并列出完整事件 draftB1
            inv_json = root / "inv.json"
            r_inv = subprocess.run(
                [
                    sys.executable, "-B", str(TOOL_DIR / "inspect_pz_snapshot.py"),
                    "--strings", str(pz / "s*.json"),
                    "--terms", str(pz / "terms*.json"),
                    "--target-stages", "1",
                    "--min-group-items", "2",
                    "--json-out", str(inv_json),
                ],
                capture_output=True, text=True, check=False,
            )
            self.assertEqual(r_inv.returncode, 0, msg=r_inv.stderr)
            inv = json.loads(inv_json.read_text(encoding="utf-8"))
            self.assertEqual(inv["global_stages"]["1"]["lost_all_nl"], 1)
            self.assertEqual(inv["global_stages"]["1"]["straight_quote_zh"], 1)
            self.assertEqual(inv["global_stages"]["3"]["lost_all_nl"], 0)
            self.assertEqual([g["group_id"] for g in inv["candidate_groups"]], ["events_draftB1"])

            # 2. extract_style_samples.py 生成 samples.md 与 samples.meta.json
            samples_md = root / "samples.md"
            r_ext = subprocess.run(
                [
                    sys.executable, "-B", str(TOOL_DIR / "extract_style_samples.py"),
                    "--strings", str(pz / "s*.json"),
                    "--terms", str(pz / "terms*.json"),
                    "--min-stage", "9",
                    "--out", str(samples_md),
                ],
                capture_output=True, text=True, check=False,
            )
            self.assertEqual(r_ext.returncode, 0, msg=r_ext.stderr)
            samples_meta = root / "samples.meta.json"
            self.assertTrue(samples_meta.is_file())
            meta = json.loads(samples_meta.read_text(encoding="utf-8"))
            self.assertEqual(set(meta["sample_ids"]), {"1000001", "1000002"})

            # 3. 写入合法指南（仅引用样本内 ID 1000001）并切包（自动封签 guide SHA-256）
            guide_path = root / "guide.md"
            guide_path.write_text("# 指南\n依据样本 1000001，保留段落空行与 /灯塔/。\n", encoding="utf-8")
            packs_dir = root / "packs"
            r_pack = subprocess.run(
                [
                    sys.executable, "-B", str(TOOL_DIR / "build_web_packs.py"),
                    "--strings", str(pz / "s*.json"),
                    "--terms", str(pz / "terms*.json"),
                    "--style-guide", str(guide_path),
                    "--mode", "review",
                    "--target-stages", "1",
                    "--key-filter", "events_draftB1",
                    "--out-dir", str(packs_dir),
                ],
                capture_output=True, text=True, check=False,
            )
            self.assertEqual(r_pack.returncode, 0, msg=r_pack.stderr)

            # 4. 写出合规试校稿，运行 --compare-baseline + --audit-guide + --samples-meta + --render-diff
            out_dir = root / "reviewed"
            out_dir.mkdir()
            (out_dir / "pack_001_out.json").write_text(
                json.dumps({
                    "2000001": "/灯塔/风波",
                    "2000002": "一名卫兵拦住去路。\n\n“立刻离开，”他低吼道。",
                    "2000003": "返回/灯塔/。",
                }, ensure_ascii=False, indent=2),
                encoding="utf-8",
            )
            qa_clean_path = root / "qa_clean.json"
            diff_md_path = root / "diff.md"
            r_qa = subprocess.run(
                [
                    sys.executable, "-B", str(TOOL_DIR / "qa_check.py"),
                    "--packs-dir", str(packs_dir),
                    "--trans-dir", str(out_dir),
                    "--strict-newline",
                    "--compare-baseline",
                    "--audit-guide", str(guide_path),
                    "--samples-meta", str(samples_meta),
                    "--render-diff", str(diff_md_path),
                    "--report", str(qa_clean_path),
                ],
                capture_output=True, text=True, check=False,
            )
            self.assertEqual(r_qa.returncode, 0, msg=r_qa.stderr)
            qa_clean = json.loads(qa_clean_path.read_text(encoding="utf-8"))
            self.assertEqual(qa_clean["overall_gate"], "PASS")
            self.assertEqual(qa_clean["baseline_comparison"]["baseline"]["overall_gate"], "FAIL")
            self.assertEqual(qa_clean["baseline_comparison"]["baseline"]["total_errors"], 1)
            self.assertEqual(qa_clean["baseline_comparison"]["reviewed"]["total_errors"], 0)
            self.assertEqual(qa_clean["baseline_comparison"]["changes"]["modified_count"], 3)
            self.assertTrue(qa_clean["guide_audit"]["ok"])
            self.assertIn("同口径试校 QA 与逐条对照", diff_md_path.read_text(encoding="utf-8"))

            # 5. 负例测试：切包后篡改指南并塞入样本外 ID 9999999，应同时抓出 W_GUIDE_MODIFIED_AFTER_PACK 与 W_GUIDE_OUT_OF_SAMPLE_ID
            guide_path.write_text("# 指南\n新增一条引用样本外 9999999 的规则。\n", encoding="utf-8")
            qa_tamper_path = root / "qa_tamper.json"
            r_qa2 = subprocess.run(
                [
                    sys.executable, "-B", str(TOOL_DIR / "qa_check.py"),
                    "--packs-dir", str(packs_dir),
                    "--trans-dir", str(out_dir),
                    "--strict-newline",
                    "--audit-guide", str(guide_path),
                    "--samples-meta", str(samples_meta),
                    "--report", str(qa_tamper_path),
                ],
                capture_output=True, text=True, check=False,
            )
            self.assertEqual(r_qa2.returncode, 0, msg=r_qa2.stderr)
            qa_tamper = json.loads(qa_tamper_path.read_text(encoding="utf-8"))
            self.assertFalse(qa_tamper["guide_audit"]["ok"])
            finding_codes = {f["code"] for f in qa_tamper["guide_audit"]["findings"]}
            self.assertIn("W_GUIDE_MODIFIED_AFTER_PACK", finding_codes)
            self.assertIn("W_GUIDE_OUT_OF_SAMPLE_ID", finding_codes)
            self.assertEqual(qa_tamper["guide_audit"]["out_of_sample_ids"], ["9999999"])


class TestMtAutomation(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.packs = self.root / "packs"
        self.out = self.root / "out"
        self.src = self.root / "src"
        self.src.mkdir()
        self.guide = self.root / "guide.md"
        self.guide.write_text("STYLE-MARKER", encoding="utf-8")
        self.terms = self.save("src/terms1.json", {"results": [
            {"term": "Orion", "translation": "OFFICIAL", "variants": ["Hunter"]},
        ]})
        self.news = self.save("src/announcements.json", {"results": [
            {"id": 10, "title": "NEWS-HEADER", "content": "NEWS-RULE", "internal": True,
             "user": {"name": "NOT-FOR-PROMPT"}},
        ]})

    def save(self, path, data):
        path = self.root / path
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(data), encoding="utf-8")
        return path

    @staticmethod
    def load(path):
        return json.loads(path.read_text(encoding="utf-8-sig"))

    def cli(self, script, *args, expected=0):
        result = subprocess.run([sys.executable, "-B", TOOL_DIR / script, *args], capture_output=True)
        self.assertEqual(result.returncode, expected, (result.stdout, result.stderr))

    def build(self, rows, *args, with_guide=True):
        source = self.save("src/s1.json", [dict({"id": i, "file": "demo.json", "stage": 1}, **row)
                                          for i, row in enumerate(rows, 1)])
        guide = ("--style-guide", self.guide) if with_guide else ()
        self.cli("build_web_packs.py", "--strings", source, "--terms", self.terms,
                 *guide, "--out-dir", self.packs, *args)
        index = self.load(self.packs / "index.json")
        return [self.load(self.packs / entry["json_file"]) for entry in index["packs"]]

    def test_prescan_stages_aliases_and_voice_samples(self):
        def confirmed(uid, key, en, zh, context="", stage=9):
            return dict(id=uid, key=key, original=en, translation=zh, stage=stage, context=context)

        rows = [confirmed(1, "a_NPC_Title", "Taris", "T0"),
                confirmed(2, "b_AlternateTitle", "Azure Port", "P0"),
                confirmed(3, "c", "black stone", "S0", "item"),
                confirmed(4, "d_Name", "Vesta", "LOW", stage=4),
                confirmed(5, "e_Title", "***", "SYMBOL"),
                confirmed(6, "f_Name", "Blank", "  "),
                confirmed(7, "g_Title", "Long " * 60, "LONG"),
                confirmed(8, "h", 'Taris: "First signal."', 'T0: "X"'),
                confirmed(9, "i", 'Taris: "Second signal."', 'T0: "Y"')]
        self.save("src/s1.json", {"results": rows})
        self.save("src/s2.json", [dict(id=i, stage=1, original=
            "Taris, Azure Port, /black stone/, Vesta, /zeta/, Orion, Hunter. /zeta/.")
            for i in (10, 11)] + [dict(id=12, stage=9, original="Ignored. Ignored.")])
        files = self.save("src/files.json", [{"id": 1, "name": "demo"}])
        self.cli("prescan_entities.py", "--strings", self.src, self.src / "s*.json", "--files", files,
                 "--terms", self.terms, "--max-quotes", "1", "--out-dir", self.out)
        terms = self.load(self.out / "provisional_terms.json")
        self.assertEqual({x["en"]: x["zh"] for x in terms["matched_from_confirmed"]},
                         {"Taris": "T0", "Azure Port": "P0", "black stone": "S0"})
        candidates = terms["unregistered_candidates"]
        self.assertEqual([(x["en"], x["count"]) for x in candidates], [("zeta", 4), ("Vesta", 2)])
        self.assertEqual(set(map(str, candidates[0]["sample_ids"])), {"10", "11"})
        lexicon = self.load(self.out / "confirmed_lexicon.json")
        for excluded in ("***", "Blank", "Vesta", rows[6]["original"].strip()):
            self.assertNotIn(excluded, lexicon)
        card, = self.load(self.out / "character_voices.template.json")
        self.assertEqual((card["name"], card["zh"], card["aliases"], card["voice"]),
                         ("Taris", "T0", ["Taris"], ""))
        self.assertEqual(len(card["examples"]), 1)
        self.assertIn("Taris", (self.out / "voice_samples.md").read_text(encoding="utf-8"))
        self.assertIn("zeta", (self.out / "prescan_report.md").read_text(encoding="utf-8"))

    def test_voice_samples_require_aligned_quotes_or_leading_speaker(self):
        rows = [
            ("[title Criftaa: Hunter-Killer]", "TITLE"),
            ("[title Criftaa: Hunter-Killer] Find the target.", "OBJECTIVE"),
            ("These are forsaken ruins at dawn.", "CODEX"),
            ('The forsaken call it "shelter".', '"NOUN"'),
            ('dawn: "Early."', '"LOWER"'),
            ("Dawn is a time of day.", 'The term is "DAY".'),
            ('Dawn: "First."', "NO-QUOTES"),
            ('Dawn: "First." "Next."', '"ONLY-ONE"'),
            ("Find Criftaa: return to camp.", "JOURNAL"),
            ("Criftaa: Wait.", "C: WAIT"),
            ("[tag] Dawn：Ready.", "D：READY"),
            ('Forsaken says, "Go."', '“GO”'),
        ]
        page = self.save("src/s1.json", [dict(id=i, key="dialogue_line", stage=9,
            file="journals_release.json", original=en, translation=zh, context="Criftaa" if i in (1, 8) else "")
            for i, (en, zh) in enumerate(rows)])
        self.cli("prescan_entities.py", "--strings", page, "--characters", "Criftaa", "Dawn", "Forsaken",
                 "--out-dir", self.out)
        cards = self.load(self.out / "character_voices.template.json")
        self.assertEqual({c["name"]: c["examples"] for c in cards},
                         {"Criftaa": ["WAIT"], "Dawn": ["READY"], "Forsaken": ["GO"]})

    def test_prescan_single_words_need_more_mid_sentence_caps_than_lowercase(self):
        texts = [
            'Once upon a time. Pay now! Perhaps later? Once again… Pay here: Perhaps soon.',
            'lead\n  Once more. "Pay now" and “Perhaps later”.',
            'we saw Praeclarum, then Praeclarum. Crimson Order. Crimson Order.',
            'we saw Banner, Banner, Banner. keep a banner and a banner.',
            'we saw Flag, Flag. Flag at start. /Rune/ and /Rune/.',
            'flag, flag. rune, rune, rune. Known. Known.',
        ]
        page = self.save("src/s1.json", [dict(id=0, key="a_Title", original="Known", translation="K0", stage=9)]
                         + [dict(id=i, original=text, stage=1) for i, text in enumerate(texts, 1)])
        self.cli("prescan_entities.py", "--strings", page, "--out-dir", self.out)
        terms = self.load(self.out / "provisional_terms.json")
        found = {x["en"]: x["count"] for x in terms["unregistered_candidates"]}
        self.assertEqual(found, {"Praeclarum": 2, "Crimson Order": 2, "Banner": 3, "Rune": 2})
        self.assertEqual([x["en"] for x in terms["matched_from_confirmed"]], ["Known"])

    def test_prescan_custom_titles_manual_names_and_frequency(self):
        page = self.save("src/s1.json", [
            dict(id=1, stage=6, key="aa_Caption", original="Mira", translation="M0"),
            dict(id=2, stage=6, key="bb", original='Mira: "Ping."', translation='M0: "P"'),
            dict(id=3, stage=0, original="Mira. /delta/."),
            dict(id=4, stage=1, original="Skipped. Skipped."),
        ])
        self.cli("prescan_entities.py", "--strings", page, "--title-key-regex", "_Caption$",
                 "--min-confirmed-stage", "6", "--target-stages", "0", "--min-freq", "1",
                 "--characters", "Mira", "--out-dir", self.out)
        data = self.load(self.out / "provisional_terms.json")
        self.assertEqual([x["zh"] for x in data["matched_from_confirmed"]], ["M0"])
        self.assertEqual([x["en"] for x in data["unregistered_candidates"]], ["delta"])
        self.assertTrue(self.load(self.out / "character_voices.template.json")[0]["examples"])

    def test_announcements_term_priority_voices_and_protocol(self):
        extra = self.save("provisional_terms.json", {
            "matched_from_confirmed": [{"en": "Orion", "zh": "BAD"}, {"en": "Mira", "zh": "M0"}],
            "unregistered_candidates": [{"en": "Nova", "zh": "UNAPPROVED"}],
        })
        locks = self.save("discovered_registry.json", {"entries": [
            {"en": "Hunter", "zh": "ALIAS-BAD"}, {"en": "Rigel", "zh": "R0"}]})
        voices = self.save("voices.json", [dict(name=name, zh="", aliases=[alias], voice=marker, examples=[])
            for name, alias, marker in [("Mira", "Mi", "V-ORIG"), ("Tal", "Talos", "V-KEY"),
                                        ("Sid", "Captain", "V-CTX"), ("Ori", "Oz", "V-ABSENT")]])
        rows = [dict(original="Orion, Hunter, Mira, Rigel, Nova.", key="ev_Talos_1", context="Captain"),
                dict(original="Nothing.")]
        one, two = self.build(rows, "--announcements", self.news, "--voices", voices,
                              "--extra-terms", extra, "--extra-terms", locks, "--max-items", "1",
                              "--enable-discovery", "--mode", "review")
        full, body = one["prompt_full"], one["prompt_gem_body"]
        self.assertTrue(full.endswith(body))
        for marker in ("NEWS-HEADER", "NEWS-RULE", "官方公告硬规则优先级高于样本归纳"):
            self.assertLess(full.index(marker), full.index("STYLE-MARKER"))
            self.assertNotIn(marker, body)
        self.assertNotIn("NOT-FOR-PROMPT", full)
        self.assertRegex(one["meta"]["announcements_sha256"], r"^[0-9a-f]{64}$")
        self.assertEqual({x["term"]: x["translation"] for x in one["matched_terms"]},
                         {"Orion": "OFFICIAL", "Mira": "M0", "Rigel": "R0"})
        self.assertEqual(one["meta"]["voice_count"], 3)
        for marker in ("V-ORIG", "V-KEY", "V-CTX"):
            self.assertIn(marker, body)
            self.assertNotIn(marker, two["prompt_full"])
        self.assertNotIn("V-ABSENT", body)
        for field in ('"translations"', '"discovered_terms"', "character_quirk", "proper_noun"):
            self.assertIn(field, body)
        md = self.root / "news.md"
        md.write_text("# OTHER-RULE", encoding="utf-8")
        single, = self.build(rows, "--announcements", md)
        self.assertIn("OTHER-RULE", single["prompt_full"])
        code, requests, plan = self.run_api("--dry-run")
        self.assertEqual((code, requests), (0, []))
        self.assertIn("pack_001", plan)
        self.assertNotIn("pack_002", plan)
        self.assertNotEqual(one["meta"]["announcements_sha256"], single["meta"]["announcements_sha256"])
        self.assertNotIn("discovered_terms", single["prompt_full"])
        self.assertNotIn("dup_of", single["items"][0])

    def test_audit_drafts_priority_filtering_and_prompt(self):
        drafts = self.root / "previous"
        self.save(drafts / "pack_001_out.json", {"1": "首轮译文"})
        self.save(drafts / "pack_002_out.json", {"translations": {"2": "扩展译文"}})
        self.save(self.terms, [{"term": "Orion", "translation": "猎户"},
                               {"term": "rest", "translation": "休整", "pos": "verb"}])
        voices = self.save("voices.json", [{"name": "Mira", "voice": "VOICE-CARD"}])
        rows = [dict(original="Orion, rest.", translation="旧稿", key="camp_call", context="Mira speaks"),
                dict(original="Go."), dict(original="Stay.", translation="快照译文"), dict(original="Stop.")]
        args = ("--mode", "audit", "--drafts-dir", drafts, "--voices", voices)
        pack, = self.build(rows, *args)
        self.assertEqual(pack["meta"]["mode"], "audit")
        self.assertEqual(pack["meta"]["drafts_source"], drafts.name)
        self.assertEqual({i["uid"]: i["existing_translation"] for i in pack["items"]},
                         {"1": "首轮译文", "2": "扩展译文", "3": "快照译文"})
        self.assertEqual({t["term"]: t["tier"] for t in pack["matched_terms"]},
                         {"Orion": "strict", "rest": "context"})
        self.assertIn("二审", pack["prompt_full"])
        self.assertIn("可直接替换的完整译文", pack["prompt_gem_body"])
        self.assertIn("待人裁", pack["prompt_gem_body"])
        for marker in ("camp_call", "Mira speaks", "VOICE-CARD", "猎户", "休整", "首轮译文", "扩展译文",
                       "快照译文", "checked_count", "findings", "must_fix", "polish", "category", "issue",
                       "suggestion", "mistranslation", "truncation"):
            self.assertIn(marker, pack["prompt_gem_body"])
        self.assertNotIn("旧稿", pack["prompt_full"])
        all_rows, = self.build(rows, *args, "--include-empty-drafts", "--dedup")
        self.assertEqual([i["uid"] for i in all_rows["items"]], ["1", "2", "3", "4"])
        dup_pack, = self.build([dict(original="Go.", translation="走。"), dict(original="Go.", translation="走。")],
                               "--mode", "audit", "--dedup")
        self.assertFalse(any("dup_of" in item for item in dup_pack["items"]))
        self.assertNotIn("dup_of", dup_pack["prompt_full"])
        empty_drafts = self.root / "empty_drafts"
        empty_drafts.mkdir()
        source = self.save("src/s_empty.json", [dict(id=1, file="demo.json", stage=1, original="Go.", translation="走。")])
        self.cli("build_web_packs.py", "--strings", source, "--mode", "audit",
                 "--drafts-dir", empty_drafts, "--out-dir", self.root / "packs_empty", expected=2)
        # --limit-items 截断后，--drafts-dir 统计应只反映最终入包条目，而非截断前全量
        limited_src = self.save("src/s_lim.json", [
            dict(id=1, file="demo.json", stage=1, original="One.", translation="旧1"),
            dict(id=2, file="demo.json", stage=1, original="Two.", translation="旧2"),
            dict(id=3, file="demo.json", stage=1, original="Three.", translation="旧3"),
        ])
        res = subprocess.run(
            [sys.executable, "-B", TOOL_DIR / "build_web_packs.py", "--strings", limited_src, "--mode", "audit",
             "--drafts-dir", drafts, "--limit-items", "2", "--out-dir", self.root / "packs_lim"],
            capture_output=True, text=True, encoding="utf-8",
            env={**os.environ, "PYTHONUTF8": "1"},
        )
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertIn("命中 2 条，沿用快照 0 条", res.stdout)

    def test_polish_baseline_defaults_and_overrides(self):
        for guide, flags, enabled in ((False, (), True), (True, (), False),
                                      (True, ("--polish-baseline",), True),
                                      (False, ("--no-polish-baseline",), False)):
            with self.subTest(guide=guide, flags=flags):
                pack, = self.build([dict(original="Go.")], *flags, with_guide=guide)
                self.assertIs(pack["meta"]["polish_baseline"], enabled)
                self.assertEqual("GB/T 15834" in pack["prompt_full"], enabled)
                self.assertEqual("STYLE-MARKER" in pack["prompt_full"], guide)

    def test_cjk_punctuation_warnings_and_exclusions(self):
        cases = {"等等。。。": "W_ELLIPSIS_STYLE", "哦…好": "W_ELLIPSIS_STYLE",
                 "等等...": "W_ELLIPSIS_STYLE", "...好吧": "W_ELLIPSIS_STYLE",
                 "你好—世界": "W_DASH_HALF", "你好--世界": "W_DASH_HALF",
                 "你好,世界": "W_ASCII_PUNCT_IN_ZH", "中文!": "W_ASCII_PUNCT_IN_ZH",
                 "真的吗?": "W_ASCII_PUNCT_IN_ZH", "好的 测试": "W_CJK_EXTRA_SPACE"}
        clean = ("等等……", "你好——世界", "共1,000件", "<color=#fff>测试</color>", "你好{player_name}！",
                 "Hello, world", "他说：Hello, world", "Wait… —", "Wait...", "v1...v2", "测试<tag>...</tag>",
                 "好的\n测试", '<a title="甲 乙?—…">测试</a>', "链接：https://example.invalid/甲--乙?x=…",
                 "链接：https://example.invalid/a...b")
        for text in (*cases, *clean):
            with self.subTest(text=text):
                pack = {"items": [{"uid": "1", "original": text}]}
                report = qc.check_pack(pack, {"1": text}, ignore_cjk_space=False, no_zero_cjk_check=True)
                self.assertEqual(report["gate"], "PASS")
                self.assertEqual([w["code"] for w in report["warnings"]], [cases[text]] if text in cases else [])

    def test_source_copy_is_not_a_hint_but_remains_the_review_baseline(self):
        original = "Please open the gate."
        pack, = self.build([dict(original=original, translation=original)], "--mode", "review")
        self.assertEqual(pack["items"][0]["existing_translation"], original)
        self.assertNotIn('"existing_draft"', pack["prompt_gem_body"])
        summary = self.load(self.packs / "index.json")["summary"]
        self.assertEqual(summary["input_breakdown"]["existing_draft_tokens"], 0)
        self.save("out/pack_001_out.json", {"1": original})
        report = self.root / "qa.json"
        self.cli("qa_check.py", "--packs-dir", self.packs, "--trans-dir", self.out,
                 "--report", report, "--compare-baseline")
        result = self.load(report)["baseline_comparison"]
        self.assertEqual(result["changes"]["modified_count"], 0)
        self.assertEqual(result["changes"]["empty_baseline_count"], 0)
        for side in ("baseline", "reviewed"):
            self.assertEqual(result[side]["warning_codes"]["W_EN_RESIDUAL"], 1)

    def test_ignore_cjk_space_applies_to_both_baselines(self):
        self.build([dict(original="Ready?", translation="准备 好了?")], "--mode", "review")
        self.save("out/pack_001_out.json", {"1": "好了 吗?"})
        report = self.root / "report.json"
        for flags in ((), ("--ignore-cjk-space",)):
            with self.subTest(flags=flags):
                self.cli("qa_check.py", "--packs-dir", self.packs, "--trans-dir", self.out,
                         "--report", report, "--compare-baseline", *flags)
                result = self.load(report)
                self.assertIs(result["options"]["ignore_cjk_space"], bool(flags))
                expected = {"W_ASCII_PUNCT_IN_ZH": 1}
                if not flags:
                    expected["W_CJK_EXTRA_SPACE"] = 1
                for side in ("baseline", "reviewed"):
                    self.assertEqual(result["baseline_comparison"][side]["warning_codes"], expected)

    def test_flat_extended_and_invalid_payload(self):
        path = self.save("reply.json", {"1": "A"})
        self.assertEqual(qc.parse_translation_payload(path), {"1": "A"})
        path.write_text('```json\n{"translations":{"1":"B"},"discovered_terms":[]}\n```', encoding="utf-8")
        self.assertEqual(qc.parse_translation_payload(path), {"1": "B"})
        for bad in ([], None, 42):
            self.save(path, {"translations": bad, "discovered_terms": []})
            with self.assertRaises(ValueError):
                qc.parse_translation_payload(path)

    def test_cross_pack_duplicate_propagation_before_qa_and_export(self):
        rows = [dict(original=s, key=f"item{i}") for i, s in enumerate(("Ping {x}", "Ping {x}",
                                                                         "Ping {x}", "Ping {y}"))]
        a, b = self.build(rows, "--dedup", "--max-items", "2")
        self.assertEqual(a["items"][1]["dup_of"], "1")
        self.assertEqual(b["items"][0]["dup_of"], "1")
        self.assertFalse(b["items"][1].get("dup_of"))
        self.assertIn("dup_of", b["prompt_gem_body"])
        primary = self.save("out/pack_001_out.json", {"translations": {"1": "P{x}", "2": "BAD"},
                                                     "discovered_terms": []})
        self.save("out/pack_002_out.json", {"3": "WRONG{x}", "4": "Q{y}"})
        report = self.root / "report.json"
        export = self.root / "export"
        argv = ["qa_check.py", "--packs-dir", self.packs, "--trans-dir", self.out,
                "--strict-newline", "--report", report, "--compare-baseline", "--export-pz", export]
        self.cli(*argv, expected=2)
        self.assertFalse(export.exists())
        self.cli(*argv, "--propagate-dups")
        self.assertEqual(self.load(report)["overall_gate"], "PASS")
        self.assertEqual([x["translation"] for x in self.load(export / "demo.json")],
                         ["P{x}", "P{x}", "P{x}", "Q{y}"])
        primary.unlink()
        self.cli(*argv, "--propagate-dups", "--allow-partial", expected=2)
        self.assertEqual(self.load(report)["overall_gate"], "FAIL")

    @staticmethod
    def completion(content):
        return {"choices": [{"message": {"content": content}}], "usage": {
            "prompt_tokens": 21, "prompt_tokens_details": {"cached_tokens": 8}, "completion_tokens": 5}}

    @classmethod
    def response(cls, uid, zh, discoveries=()):
        return cls.completion(json.dumps({"translations": {uid: zh}, "discovered_terms": discoveries}))

    def run_api(self, *args, env=None, replies=(), sleep_fn=None):
        transport = Mock(side_effect=replies)
        log = io.StringIO()
        with patch.dict(os.environ, env or {}, clear=True), redirect_stdout(log), redirect_stderr(log), \
                patch("socket.getaddrinfo", side_effect=AssertionError("unexpected DNS")), \
                patch("socket.socket.connect", side_effect=AssertionError("unexpected network")):
            code = api.main(["--packs-dir", str(self.packs), "--out-dir", str(self.out),
                             "--model", "test-model", *args], transport=transport,
                            sleep_fn=sleep_fn if sleep_fn is not None else Mock())
        for value in (env or {}).values():
            self.assertNotIn(value, log.getvalue())
            for path in self.out.glob("*.json"):
                self.assertNotIn(value, path.read_text(encoding="utf-8"))
        return code, [call.args[0] for call in transport.call_args_list], log.getvalue()

    @staticmethod
    def audit_issue(uid):
        return dict(uid=uid, severity="must_fix", category="mistranslation", issue="方向相反", suggestion="向左转")

    def test_invalid_audit_responses(self):
        pack = {"items": [{"uid": "1"}]}
        issue = self.audit_issue("1")
        with self.assertRaises(ValueError):
            qc.parse_audit_response('{"checked_count":')
        with self.assertRaises(ValueError):
            qc.parse_audit_response("   ")
        self.assertEqual(
            qc.parse_audit_response('以下是二审结果：\n```json\n{"checked_count": 1, "findings": []}\n```\n供复核。'),
            {"checked_count": 1, "findings": []},
        )
        # 多代码块回复：前置裸代码块含 {0}、或后置说明代码块含 {0}，以及围栏间出现 {附注} 均不跨块吞并
        for multi in (
            '说明：\n```\n{0} 个银币\n```\n```json\n{"checked_count": 1, "findings": []}\n```',
            '```json\n{"checked_count": 1, "findings": []}\n```\n附注：\n```text\n示例 {0}\n```',
            '```text\n前文\n```\n{附注}\n```json\n{"checked_count": 1, "findings": []}\n```',
        ):
            with self.subTest(multi=multi):
                self.assertEqual(qc.parse_audit_response(multi), {"checked_count": 1, "findings": []})
        # 宽容模型附带的无害多余字段，落盘辅助函数按白名单裁剪为标准五字段
        extra_finding = dict(issue, note="benign-extra")
        self.assertEqual(qc.validate_audit_pack(pack, {"checked_count": 1, "findings": [extra_finding], "summary": "ok"}), [])
        self.assertEqual(qc.sanitize_audit_findings([extra_finding]), [issue])
        for code, objects in {
            "E_AUDIT_SCHEMA": [[], {"checked_count": 1}, {"checked_count": 1, "findings": {}},
                               *[dict(checked_count=n, findings=[]) for n in (None, True, 1.0, "1")]],
            "E_AUDIT_COUNT": [dict(checked_count=0, findings=[])],
            "E_AUDIT_UID": [dict(checked_count=1, findings=[self.audit_issue(uid)]) for uid in ("9", 1)],
            "E_AUDIT_FIELD": [dict(checked_count=1, findings=[row]) for row in (
                dict(issue, severity="minor"), dict(issue, category="other"), dict(issue, issue="  "),
                dict(issue, suggestion=None), {k: v for k, v in issue.items() if k != "suggestion"})],
        }.items():
            for obj in objects:
                with self.subTest(obj=obj):
                    self.assertIn(code, {e["code"] for e in qc.validate_audit_pack(pack, obj)})

    def test_audit_dry_run_repair_billing_report_and_resume(self):
        pack, = self.build([dict(id=101, key="direction", original="Turn left.", translation="向右转"),
                            dict(id=202, key="greeting", original="Welcome!", translation="欢迎您！")], "--mode", "audit")
        pack.pop("mode", None)  # 仅 meta 标明模式的包也应走二审协议
        self.save(self.packs / "pack_001.json", pack)
        code, requests, plan = self.run_api("--dry-run")
        self.assertEqual((code, requests), (0, []))
        self.assertIn("mode=audit", plan)
        self.assertFalse(self.out.exists())

        polish = dict(uid="202", severity="polish", category="tone", issue="过于正式", suggestion="欢迎！")
        valid = dict(checked_count=2, findings=[polish, self.audit_issue("101")])
        noisy_reply = dict(checked_count=2, summary="all checked",
                           findings=[dict(polish, note="extra-note"), self.audit_issue("101")])
        env = {"MT_API_KEY": "offline-only"}
        code, requests, _ = self.run_api("--execute", env=env, replies=[
            self.completion('{"checked_count":1,"findings":[]}'),
            self.completion("```json\n" + json.dumps(noisy_reply) + "\n```")])
        self.assertEqual((code, len(requests)), (0, 2))
        self.assertIn("E_AUDIT_COUNT", requests[1].data.decode())
        state = self.load(self.out / "run_manifest.json")["packs"]["pack_001"]
        self.assertEqual((state["status"], state["retries"], state["http_retries"]), ("passed", 1, 0))
        self.assertEqual([state[k] for k in ("prompt_tokens", "cached_tokens", "completion_tokens")], [42, 16, 10])
        self.assertEqual(self.load(self.out / "pack_001_audit.json"), dict(valid, pack_id="pack_001"))
        summary = self.load(self.out / "audit_summary.json")
        self.assertEqual([summary[k] for k in ("total_packs", "passed_packs", "checked_count", "must_fix", "polish")],
                         [1, 1, 2, 1, 1])
        self.assertEqual(summary["by_category"], {"mistranslation": 1, "tone": 1})
        self.assertEqual(summary["by_file"], {"demo.json": 2})
        report = (self.out / "audit_report.md").read_text(encoding="utf-8")
        _, sections = report.split("## 必改项（must_fix）")
        hard, soft = sections.split("## 可选润色（polish）")
        for section, markers in ((hard, ("demo.json", "101", "direction", "Turn left.", "向右转", "mistranslation",
                                         "方向相反", "向左转")),
                                 (soft, ("demo.json", "202", "greeting", "Welcome!", "欢迎您！", "tone",
                                         "过于正式", "欢迎！"))):
            for marker in ("pack_001", *markers):
                self.assertIn(marker, section)
        self.assertNotIn("方向相反", soft)
        self.assertNotIn("过于正式", hard)
        self.assertEqual(self.run_api("--execute", env=env)[:2], (0, []))
        self.assertEqual(self.load(self.out / "audit_summary.json"), summary)
        self.assertFalse((self.out / "pack_001_out.json").exists())
        self.assertFalse(list(self.out.glob("discovered_*")))

    def test_audit_api_triggers_rework_on_noop_and_mark_mismatch(self):
        self.build([dict(id=701, key="k701", original="Open [q:Door]", translation="打开 [q:Door]")], "--mode", "audit")
        noop_reply = json.dumps({
            "checked_count": 1,
            "findings": [{"uid": "701", "severity": "must_fix", "category": "format", "issue": "空改", "suggestion": "打开 [q:Door]"}],
        }, ensure_ascii=False)
        mark_reply = json.dumps({
            "checked_count": 1,
            "findings": [{"uid": "701", "severity": "must_fix", "category": "format", "issue": "漏变量", "suggestion": "开启门扉"}],
        }, ensure_ascii=False)
        good_reply = json.dumps({
            "checked_count": 1,
            "findings": [{"uid": "701", "severity": "polish", "category": "tone", "issue": "改得更简练", "suggestion": "开启 [q:Door]"}],
        }, ensure_ascii=False)
        code, requests, _ = self.run_api(
            "--execute", env={"MT_API_KEY": "offline-only"},
            replies=[self.completion(noop_reply), self.completion(mark_reply), self.completion(good_reply)],
        )
        self.assertEqual((code, len(requests)), (0, 3))
        self.assertIn("E_AUDIT_NOOP", requests[1].data.decode("utf-8"))
        self.assertIn("E_AUDIT_MARK_MISMATCH", requests[2].data.decode("utf-8"))

    def test_legacy_manifest_without_mode_keeps_review_and_resets_audit(self):
        env = {"MT_API_KEY": "offline-only"}
        self.build([dict(original="Go.", translation="走。")], "--mode", "review")
        self.save(self.out / "run_manifest.json", {"packs": {"pack_001": {"status": "passed", "retries": 0}}})
        # v1.4 遗留清单不含 mode：同为 review 译文任务应跳过不重跑
        code, requests, _ = self.run_api("--execute", env=env)
        self.assertEqual((code, requests), (0, []))
        # 同一包号切到 audit 模式时必须重置并执行
        self.build([dict(original="Go.", translation="走。")], "--mode", "audit")
        code, requests, _ = self.run_api("--execute", env=env,
                                         replies=[self.completion('{"checked_count":1,"findings":[]}')])
        self.assertEqual((code, len(requests)), (0, 1))
        self.assertEqual(self.load(self.out / "run_manifest.json")["packs"]["pack_001"]["mode"], "audit")

    def test_audit_no_findings_calls_for_sampling_only_at_scale(self):
        for count in (49, 50):
            packs = self.build([dict(original=f"Line {i}", translation="译文") for i in range(count)],
                               "--mode", "audit", "--max-items", "25")
            for pack in packs:
                self.save(self.out / f"{pack['pack_id']}_audit.json",
                          dict(checked_count=len(pack["items"]), findings=[]))
            self.cli("qa_check.py", "--packs-dir", self.packs, "--audit-dir", self.out)
            report = (self.out / "audit_report.md").read_text(encoding="utf-8")
            self.assertIn("格式通过", report)
            self.assertEqual("抽查" in report, count >= 50)

    def test_offline_audit_aggregation_empty_and_malformed(self):
        packs = self.build([dict(original="Turn left.", translation="向右"),
                            dict(original="Stop.", translation="停"),
                            dict(original="Left", translation="右转", file="menu.json")],
                           "--mode", "audit", "--max-items", "1")
        for pack in packs:
            uid = pack["items"][0]["uid"]
            findings = [] if uid == "2" else [self.audit_issue(uid)]
            self.save(self.out / f"{pack['pack_id']}_audit.json",
                      dict(pack_id=pack["pack_id"], checked_count=1, findings=findings))
        self.cli("qa_check.py", "--packs-dir", self.packs, "--audit-dir", self.out)
        for bad_flag in (("--samples-meta", self.root / "samples.meta.json"), ("--allow-partial",), ("--strict-newline",)):
            self.cli("qa_check.py", "--packs-dir", self.packs, "--audit-dir", self.out, *bad_flag, expected=2)
        summary = self.load(self.out / "audit_summary.json")
        self.assertEqual([summary[k] for k in ("total_packs", "passed_packs", "checked_count", "must_fix", "polish")],
                         [3, 3, 3, 2, 0])
        self.assertEqual(summary["by_file"], {"demo.json": 1, "menu.json": 1})
        self.assertEqual(summary["by_category"], {"mistranslation": 2})
        self.assertFalse(summary["errors"])
        report = (self.out / "audit_report.md").read_text(encoding="utf-8")
        for pid in ("pack_001", "pack_003"):
            self.assertIn(pid, report)
        (self.out / "pack_003_audit.json").write_text('{"findings":', encoding="utf-8")
        partial = qc.aggregate_audit(sorted(self.packs.glob("pack_*.json")), self.out)
        self.assertTrue(partial["errors"])
        self.assertEqual((partial["passed_packs"], partial["checked_count"], partial["must_fix"]), (2, 2, 1))
        missing_rec = qc.aggregate_audit(sorted(self.packs.glob("pack_*.json")), self.out,
                                         records={"pack_001": {"status": "passed"}})
        self.assertEqual(missing_rec["passed_packs"], 1)
        self.assertEqual({e["pack_id"] for e in missing_rec["errors"] if e["code"] == "E_AUDIT_STATUS"},
                         {"pack_002", "pack_003"})

    def test_dry_run_default_and_explicit_never_use_transport(self):
        self.build([dict(original="Test")], "--enable-discovery")
        for args in ([], ["--dry-run", "--provider", "gemini"]):
            code, requests, log = self.run_api(*args)
            self.assertEqual((code, requests), (0, []))
            for marker in ("pack_001", "test-model", "system", "user"):
                self.assertIn(marker, log.lower())
        self.assertFalse((self.out / "run_manifest.json").exists())

    def test_api_rejects_plaintext_keys_and_unset_explicit_env(self):
        self.build([dict(original="Ping")])
        for args in (["--api-key", "test-secret"], ["--api-key-env", "test-secret"],
                     ["--dry-run", "--execute"]):
            log = io.StringIO()
            with redirect_stderr(log), self.assertRaises(SystemExit) as exc:
                api.main(["--packs-dir", str(self.packs), "--out-dir", str(self.out), *args], transport=Mock())
            self.assertNotEqual(exc.exception.code, 0)
            self.assertNotIn("test-secret", log.getvalue())
        code, requests, _ = self.run_api("--execute", "--api-key-env", "UNSET_KEY",
                                         env={"MT_API_KEY": "not-an-authorized-fallback"})
        self.assertNotEqual(code, 0)
        self.assertFalse(requests)
        code, requests, log = self.run_api("--base-url", "https://test.invalid/v1?key=test-secret")
        self.assertNotEqual(code, 0)
        self.assertFalse(requests)
        self.assertNotIn("test-secret", log)

    @staticmethod
    def http_error(code, after=None):
        headers = {} if after is None else {"Retry-After": after}
        return urllib.error.HTTPError("https://test.invalid/?key=private-query", code, "private-message",
                                      headers, io.BytesIO(b"private-body"))

    def retry_run(self, replies, *args):
        sleeps = []
        code, requests, log = self.run_api("--execute", *args, env={"MT_API_KEY": "offline-only"},
                                            replies=replies, sleep_fn=sleeps.append)
        state = self.load(self.out / "run_manifest.json")["packs"]["pack_001"]
        self.assertNotIn("private-", log + json.dumps(state))
        self.assertEqual(state["http_retries"], len(sleeps))
        self.assertEqual(len(requests), 1 + state["retries"] + len(sleeps))
        return code, state, sleeps

    def test_retry_after_then_success(self):
        self.build([dict(original="Ping")])
        code, state, sleeps = self.retry_run([self.http_error(429, "7"), self.http_error(429, "90"),
                                              self.http_error(502, "invalid"), self.response("1", "好")])
        self.assertEqual((code, state["status"], sleeps), (0, "passed", [7, 30, 20]))
        self.assertEqual((state["http_retries"], state["retries"], state["prompt_tokens"]), (3, 0, 21))
        self.assertNotIn("error", state)

    def test_http_retry_exhaustion(self):
        self.build([dict(original="Ping")])
        code, state, sleeps = self.retry_run([self.http_error(503) for _ in range(4)], "--http-retries", "3",
                                              "--retry-base-delay", "0.5", "--retry-max-delay", "1.5")
        self.assertEqual((code, state["status"], state["error"]), (1, "failed", "HTTP 503"))
        self.assertEqual((sleeps, state["retries"], state["prompt_tokens"]), ([0.5, 1, 1.5], 0, 0))

    def test_non_retryable_http_and_disabled_retries(self):
        self.build([dict(original="Ping")])
        for status in (401, 400, 403, 404, 501, 429):
            with self.subTest(status=status):
                args = ["--http-retries", "0"] if status == 429 else []
                code, state, sleeps = self.retry_run([self.http_error(status, "5")], *args)
                self.assertEqual((code, state["status"], state["error"], sleeps),
                                 (1, "failed", f"HTTP {status}", []))

    def test_transient_retries_reset_for_qa_repair(self):
        self.build([dict(original="Ping {x}")])
        code, state, sleeps = self.retry_run([
            TimeoutError("private-timeout"), urllib.error.URLError("private-url"), self.response("1", "错"),
            ConnectionResetError(), self.http_error(500), self.response("1", "好{x}")], "--http-retries", "2")
        self.assertEqual((code, sleeps, state["retries"], state["prompt_tokens"]), (0, [5, 10, 5, 10], 1, 42))

    def test_retry_argument_bounds(self):
        for flag, value in (("--http-retries", "-1"), ("--http-retries", "1.5"),
                            ("--retry-base-delay", "-1"), ("--retry-max-delay", "-1"),
                            ("--retry-base-delay", "nan"), ("--retry-max-delay", "inf")):
            with self.subTest(flag=flag, value=value), redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
                self.run_api(flag, value)
        self.build([dict(original="Ping")])
        code, _, sleeps = self.retry_run([self.http_error(504), self.response("1", "好")],
                                          "--retry-base-delay", "0", "--retry-max-delay", "0")
        self.assertEqual((code, sleeps), (0, [0]))

    def test_workbench_discovery_qa_download_and_voices(self):
        html = (TOOL_DIR / "web_workbench.html").read_text(encoding="utf-8")
        script, = re.findall(r"<script>(.*?)</script>", html, re.S)
        node = shutil.which("node")
        if not node:
            for marker in ("function extractJsonObject(", "discovered_terms", "validatePack(entry.pack, trans)",
                           "matched_voices", "本批命中角色声音卡", "JSON.stringify(entry.payload",
                           "function parseAuditResponse(", "function validateAuditPack(",
                           "auditSeverities", "consistency",
                           "function decodeHtmlEntities(", "function countNewlines(", "W_NON_LATIN_RESIDUAL",
                           "W_ELLIPSIS_STYLE", "W_DASH_HALF", "W_ASCII_PUNCT_IN_ZH", "W_CJK_EXTRA_SPACE",
                           "optIgnoreCjkSpace", r"```([A-Za-z0-9_-]*)\s*([\s\S]*?)```"):
                self.assertIn(marker, script)
            self.assertNotIn("const auditFields", script)
            self.assertNotIn("PINYIN_SYLLABLES", script)
            self.assertNotIn("W_IME_PINYIN_LEAK", script)
            self.assertEqual(script.count("("), script.count(")"))
            self.assertTrue(script.strip().endswith("})();"))
            return
        self.assertNotIn("PINYIN_SYLLABLES", script)
        self.assertNotIn("W_IME_PINYIN_LEAK", script)

        # 执行页面原脚本，借助最小 DOM 触发导入、修补、下载和切包事件。
        harness = r"""
const assert = require('node:assert/strict');
function element() {
  return { children: [], style: {}, classList: {add() {}}, click() {},
    set innerHTML(html) { this.html = html; this.children = []; },
    get innerHTML() { return this.html; }, appendChild(child) { this.children.push(child); } };
}
const ui = Object.fromEntries(IDS.map(id => [id, element()]));
global.document = {getElementById: id => ui[id], createElement: element};
global.setTimeout = () => 0;
let download;
global.Blob = class { constructor([text]) { download = JSON.parse(text); } };
global.URL = {createObjectURL() { return 'blob:test'; }, revokeObjectURL() {}};
""".replace("IDS", json.dumps(re.findall(r'id="(\w+)"', html)))
        checks = r"""
(async () => {
  const pack = {items: [{uid: '1', original: 'Hi {x}'}]};
  const files = [[{name:'Mira', zh:'米拉', voice:'简短<直率>'}], undefined, []].map((matched_voices, i) =>
    ({name: String(i), text: () => JSON.stringify({...pack, pack_id: 'pack_' + i, matched_voices})}));
  await ui.packInput.onchange({target:{files}});
  assert.equal(ui.voiceBox.hidden, false);
  assert.match(ui.voiceBox.innerHTML, /本批命中角色声音卡.*Mira.*米拉.*简短&lt;直率&gt;/);
  const check = obj => { ui.replyInput.value = JSON.stringify(obj); ui.checkBtn.onclick(); };
  const save = expected => {
    assert.equal(ui.downloadBtn.disabled, false);
    download = null;
    ui.downloadBtn.onclick();
    assert.deepEqual(download, expected);
  };
  const translations = {'1':'好{x}'};
  check(translations);
  save(translations);
  const discovered_terms = [{en:'Vega', zh:'织女星', type:'proper_noun', note:'keep'},
                            {en:'Aye', zh:'是', type:'character_quirk'}];
  check({translations:{'1':'错'}, discovered_terms});
  assert.match(ui.qaIssues.innerHTML, /E_MARK_MISMATCH/);
  assert.doesNotMatch(ui.qaIssues.innerHTML, /E_EXTRA_ID/);
  assert.equal(ui.downloadBtn.disabled, true);
  const editor = ui.inlineEditor.children[1].children[0];
  editor.value = translations['1'];
  editor.onchange();
  assert.match(ui.discoveryBox.innerHTML, /2 条.*Vega.*织女星.*proper_noun.*Aye.*是.*character_quirk/);
  assert.equal(ui.discoveryBox.hidden, false);
  save({translations, discovered_terms});
  check({translations:{...translations, extra:'多余'}, discovered_terms});
  assert.match(ui.qaIssues.innerHTML, /E_EXTRA_ID.*extra/);
  check({translations:[], discovered_terms});
  assert.match(ui.qaIssues.innerHTML, /E_JSON/);
  assert.equal(ui.discoveryBox.hidden, true);
  check({translations, discovered_terms:'bad'});
  save(translations);
  check({translations, discovered_terms:[]});
  save({translations, discovered_terms:[]});
  for (const i of [1, 2]) {
    ui.packList.children[i].onclick();
    assert.equal(ui.voiceBox.hidden, true);
    assert.equal(ui.discoveryBox.hidden, true);
  }
  // 校验四项新增中文标点与空格告警及 optIgnoreCjkSpace 开关
  ui.packList.children[0].onclick();
  ui.optIgnoreCjkSpace.checked = false;
  check({'1': '等等...你好--世界,好的 测试{x}'});
  for (const code of ['W_ELLIPSIS_STYLE', 'W_DASH_HALF', 'W_ASCII_PUNCT_IN_ZH', 'W_CJK_EXTRA_SPACE']) {
    assert.match(ui.qaIssues.innerHTML, new RegExp(code));
  }
  ui.optIgnoreCjkSpace.checked = true;
  ui.optIgnoreCjkSpace.onchange();
  assert.doesNotMatch(ui.qaIssues.innerHTML, /W_CJK_EXTRA_SPACE/);
  // 校验轻量同步：HTML 实体解码、XML 转义标签防混用、CRLF/\r\r\n 归一化与 W_NON_LATIN_RESIDUAL
  const syncPackFile = {name: 'pack_sync.json', text: () => JSON.stringify({
    pack_id: 'pack_sync',
    items: [
      {uid: '1', original: 'He said &#8220;it&#8217;s 5 gold&#8221;.A\r\r\nB'},
      {uid: '2', original: 'Page one&lt;page&gt;Page two&lt;br&gt;End'},
      {uid: '3', original: 'Producer: Ivan'},
    ]
  })};
  await ui.packInput.onchange({target:{files:[syncPackFile]}});
  ui.optStrictNewline.checked = true;
  check({'1': '他说“值5枚金币”。甲\n\n乙', '2': '第一页&lt;page&gt;第二页&lt;br&gt;终', '3': '制作人：Иван Петров'});
  assert.equal(ui.downloadBtn.disabled, false);
  assert.doesNotMatch(ui.qaIssues.innerHTML, /W_NUM_MISSING|W_NEWLINE_DIFF|E_MARK_MISMATCH/);
  assert.match(ui.qaIssues.innerHTML, /W_NON_LATIN_RESIDUAL/);
  check({'1': '他说“值5枚金币”。甲\n\n乙', '2': '第一页<page>第二页<br>终', '3': '制作人：伊万'});
  assert.equal(ui.downloadBtn.disabled, true);
  assert.match(ui.qaIssues.innerHTML, /E_MARK_MISMATCH/);
  // 校验独立二审模式：前置说明代码块剥离、宽容多余字段与白名单裁剪下载
  const auditFile = {name: 'pack_001.json', text: () => JSON.stringify({
    pack_id: 'pack_001', mode: 'audit', items: [{uid: '1', original: 'Hi', existing_translation: '嗨'}]
  })};
  await ui.packInput.onchange({target:{files:[auditFile]}});
  ui.replyInput.value = '说明：\n```\n{0} 个银币\n```\n{附注}\n```json\n' + JSON.stringify({
    checked_count: 1, summary: 'extra-top',
    findings: [{uid: '1', severity: 'polish', category: 'tone', issue: '略生硬', suggestion: '你好', extra: 'drop'}]
  }) + '\n```\n附注：\n```text\n示例 {0}\n```';
  ui.checkBtn.onclick();
  assert.match(ui.qaIssues.innerHTML, /校验通过/);
  assert.match(ui.qaIssues.innerHTML, /未修改译文/);
  assert.doesNotMatch(ui.qaSummary.textContent, /consistency/);
  save({
    pack_id: 'pack_001', checked_count: 1,
    findings: [{uid: '1', severity: 'polish', category: 'tone', issue: '略生硬', suggestion: '你好'}]
  });
  // 校验二审第 3 档 consistency：合法通过并在汇总栏展示条数；非法 severity 仍拦截
  const auditFile3 = {name: 'pack_002.json', text: () => JSON.stringify({
    pack_id: 'pack_002', mode: 'audit', items: [
      {uid: '1', original: 'Hi', existing_translation: '嗨'},
      {uid: '2', original: 'Sister Port', existing_translation: '姊妹港'},
      {uid: '3', original: 'Turn left.', existing_translation: '向右转。'},
    ]
  })};
  await ui.packInput.onchange({target:{files:[auditFile3]}});
  ui.replyInput.value = JSON.stringify({
    checked_count: 3,
    findings: [
      {uid: '3', severity: 'must_fix', category: 'mistranslation', issue: '方向反了', suggestion: '向左转。'},
      {uid: '2', severity: 'consistency', category: 'term', issue: '统一称姐妹港', suggestion: '姐妹港'},
      {uid: '1', severity: 'polish', category: 'tone', issue: '略生硬', suggestion: '你好'},
    ]
  });
  ui.checkBtn.onclick();
  assert.match(ui.qaIssues.innerHTML, /校验通过/);
  assert.match(ui.qaSummary.textContent, /必改（must_fix）1 条/);
  assert.match(ui.qaSummary.textContent, /术语与前后一致（consistency）1 条/);
  assert.match(ui.qaSummary.textContent, /可选润色（polish）1 条/);
  save({
    pack_id: 'pack_002', checked_count: 3,
    findings: [
      {uid: '3', severity: 'must_fix', category: 'mistranslation', issue: '方向反了', suggestion: '向左转。'},
      {uid: '2', severity: 'consistency', category: 'term', issue: '统一称姐妹港', suggestion: '姐妹港'},
      {uid: '1', severity: 'polish', category: 'tone', issue: '略生硬', suggestion: '你好'},
    ]
  });
  ui.replyInput.value = JSON.stringify({
    checked_count: 3,
    findings: [{uid: '1', severity: 'minor', category: 'tone', issue: '非法档位', suggestion: '你好'}]
  });
  ui.checkBtn.onclick();
  assert.equal(ui.downloadBtn.disabled, true);
  assert.match(ui.qaIssues.innerHTML, /E_AUDIT_FIELD/);
  // 输入防抖期间点击下载保护（entry.qa 清空时不抛错）
  ui.replyInput.oninput();
  assert.equal(ui.downloadBtn.disabled, true);
  download = null;
  ui.downloadBtn.onclick();
  assert.equal(download, null);
})().catch(err => { console.error(err); process.exitCode = 1; });
"""
        result = subprocess.run([node, "-"], input=(harness + script + checks).encode(), capture_output=True)
        self.assertEqual(result.returncode, 0, result.stderr.decode(errors="replace"))


    def test_repair_retry_billing_and_resume(self):
        self.build([dict(original="Value {x}")], "--announcements", self.news, "--enable-discovery")
        env = {"LOCAL_KEY": "offline-test-value"}
        args = ["--execute", "--api-key-env", "LOCAL_KEY", "--base-url", "https://test.invalid/v1"]
        rejected = {"en": "Value", "zh": "NO", "type": "proper_noun", "note": ""}
        code, requests, _ = self.run_api(*args, env=env, replies=[
            self.response("1", "BAD", [rejected]), self.response("1", "OK{x}")])
        self.assertEqual((code, len(requests)), (0, 2))
        self.assertEqual(requests[0].full_url, "https://test.invalid/v1/chat/completions")
        self.assertEqual(requests[0].get_header("Authorization"), "Bearer offline-test-value")
        first, retry = [json.loads(req.data)["messages"] for req in requests]
        self.assertEqual(first[0], retry[0])
        self.assertEqual(first[0]["role"], "system")
        for marker in ("STYLE-MARKER", "NEWS-RULE"):
            self.assertIn(marker, first[0]["content"])
            self.assertNotIn(marker, first[1]["content"])
        self.assertIn("Value {x}", first[1]["content"])
        self.assertNotIn("Value {x}", first[0]["content"])
        self.assertIn("E_MARK_MISMATCH", retry[-1]["content"])
        state = self.load(self.out / "run_manifest.json")["packs"]["pack_001"]
        self.assertEqual((state["status"], state["retries"]), ("passed", 1))
        usage = state.get("usage", state)
        self.assertEqual([usage[k] for k in ("prompt_tokens", "cached_tokens", "completion_tokens")], [42, 16, 10])
        self.assertFalse(self.load(self.out / "discovered_registry.json")["entries"])
        self.assertEqual(qc.parse_translation_payload(self.out / "pack_001_out.json"), {"1": "OK{x}"})
        self.assertEqual(self.run_api(*args, env=env)[:2], (0, []))

    def test_failed_qa_exhaustion_and_transport_redaction(self):
        self.build([dict(original="First\nSecond")])
        args = ["--execute", "--strict-newline"]
        env = {"MT_API_KEY": "test-transport-secret"}
        code, requests, _ = self.run_api(*args, env=env, replies=[self.response("1", "BAD")] * 3)
        self.assertNotEqual(code, 0)
        self.assertEqual(len(requests), 3)
        self.assertIn("W_NEWLINE_DIFF", requests[1].data.decode())
        state = self.load(self.out / "run_manifest.json")["packs"]["pack_001"]
        self.assertEqual((state["status"], state["retries"]), ("rework_needed", 2))
        code, _, _ = self.run_api(*args, "--max-retries", "0", env=env,
                                  replies=[OSError("failure: test-transport-secret")])
        self.assertNotEqual(code, 0)
        self.assertEqual(self.load(self.out / "run_manifest.json")["packs"]["pack_001"]["status"], "failed")

    def test_first_lock_wins_and_official_alias_conflicts(self):
        self.build([dict(original="Vega, Aye, Deneb."), dict(original="Vega, Aye.")],
                   "--enable-discovery", "--max-items", "1")
        def term(en, zh, kind="proper_noun"):
            return dict(en=en, zh=zh, type=kind, note="test")

        quirk = term("Aye", "Q-LOCK", "character_quirk")
        code, requests, _ = self.run_api("--execute", env={"OPENAI_API_KEY": "fake-offline-key"}, replies=[
            self.response("1", "A", [term("Vega", "V-LOCK"), quirk, term("Deneb", "D-LOCK"),
                                      term("Orion", "OFFICIAL")]),
            self.response("2", "B", [term("Vega", "CHANGE"), quirk, term("Hunter", "CHANGE2")]),
        ])
        self.assertEqual(code, 0)
        user = json.loads(requests[1].data)["messages"][1]["content"]
        for marker in ("本轮已锁定新增专名与角色口癖", "V-LOCK", "Q-LOCK"):
            self.assertIn(marker, user)
        self.assertNotIn("D-LOCK", user)
        registry = self.load(self.out / "discovered_registry.json")
        by_name = {e["en"]: e for e in registry["entries"]}
        self.assertEqual(by_name["Vega"]["zh"], "V-LOCK")
        self.assertEqual(by_name["Vega"]["first_uid"], "1")
        self.assertEqual(by_name["Aye"]["count"], 2)
        self.assertEqual(set(by_name["Aye"]["sources"]), {"pack_001", "pack_002"})
        self.assertEqual(len(registry["conflicts"]), 2)
        official, = registry["official_occurrences"]
        self.assertEqual((official["en"], official["count"], official["sources"]), ("Orion", 1, ["pack_001"]))
        review = (self.out / "discovered_review.md").read_text(encoding="utf-8")
        for marker in ("Q-LOCK", "CHANGE2", "V-LOCK", "pack_002"):
            self.assertIn(marker, review)
        imported = self.load(self.out / "discovered_pz_terms.json")
        self.assertEqual({r["term"]: r["translation"] for r in imported},
                         {"Vega": "V-LOCK", "Aye": "Q-LOCK", "Deneb": "D-LOCK"})

    def test_gemini_fixed_prefix_and_usage(self):
        self.build([dict(original="Marker")])
        response = {"candidates": [{"content": {"parts": [{"text": '{"1":"OK"}'}]}}],
                    "usageMetadata": {"promptTokenCount": 23, "cachedContentTokenCount": 13,
                                      "candidatesTokenCount": 7}}
        code, requests, _ = self.run_api("--provider", "gemini", "--execute",
                                         env={"GEMINI_API_KEY": "key-in-header-only"}, replies=[response])
        self.assertEqual(code, 0)
        req, = requests
        self.assertTrue(req.full_url.endswith("/models/test-model:generateContent"))
        self.assertEqual(req.get_header("X-goog-api-key"), "key-in-header-only")
        data = json.loads(req.data)
        self.assertIn("STYLE-MARKER", data["systemInstruction"]["parts"][0]["text"])
        self.assertIn("Marker", data["contents"][0]["parts"][0]["text"])
        state = self.load(self.out / "run_manifest.json")["packs"]["pack_001"]
        usage = state.get("usage", state)
        self.assertEqual([usage[k] for k in ("prompt_tokens", "cached_tokens", "completion_tokens")], [23, 13, 7])


class TestMtV16Quality(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)

    def save(self, rel: str | Path, data: object) -> Path:
        path = self.root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
        return path

    @staticmethod
    def load(path: Path):
        return json.loads(path.read_text(encoding="utf-8-sig"))

    def run_cli(self, script: str, *args, expected: int | None = 0) -> subprocess.CompletedProcess:
        res = subprocess.run(
            [sys.executable, "-B", str(TOOL_DIR / script), *[str(a) for a in args]],
            capture_output=True,
            text=True,
            encoding="utf-8",
            env={**os.environ, "PYTHONUTF8": "1"},
            check=False,
        )
        if expected is not None:
            self.assertEqual(res.returncode, expected, msg=f"STDOUT:\n{res.stdout}\nSTDERR:\n{res.stderr}")
        return res

    def test_style_lint_voices_negation_and_translationese(self) -> None:
        voices_path = self.save("voices.json", [
            {
                "name": "Mira",
                "zh": "米拉",
                "aliases": ["Mira_Rogue"],
                "voice": "直爽干脆",
                "examples": [],
                "speaker_match": [r"^dlg_mira_"],
                "forbidden_terms": ["阁下", "在下"],
                "disallow_nin": True,
                "require_self_pronoun": "咱",
            },
            {
                "name": "Steward",
                "zh": "管家",
                "aliases": ["Steward"],
                "voice": "恭敬严谨",
                "preferred_pronoun": "您",
            },
        ])
        legacy_rules_path = self.save("legacy_rules.json", {
            "exemptions": {
                "near_repeat_words": ["石柱"],
                "nin_cues": ["patron"],
            },
        })
        rows = [
            # 1: voice forbidden + disallow_nin + require_self_pronoun via explicit speaker
            {"id": 1, "file": "dlg.json", "key": "line_1", "speaker": "Mira",
             "original": "I told you to move.", "translation": "我告诉阁下，您快点走。"},
            # 2: voice matched via speaker_match regex on key — clean!
            {"id": 2, "file": "dlg.json", "key": "dlg_mira_clean",
             "original": "I got your back.", "translation": "咱替你兜着。"},
            # 3: voice matched via context [Steward] — polite 您 allowed
            {"id": 3, "file": "dlg.json", "key": "line_3", "context": "[Steward]",
             "original": "Your tea is ready.", "translation": "您的茶备好了。"},
            # 4 & 4b: genuine negation mismatches (severity=low)
            {"id": 4, "file": "story.json", "key": "s_neg_bad",
             "original": "He never leaves the tower.", "translation": "他离开高塔。"},
            {"id": 40, "file": "story.json", "key": "s_neg_bad_queen",
             "original": "The realm cannot thrive under a ruler with such ambition.",
             "translation": "有这样一位野心勃勃的统治者坐镇，王国必能兴盛。"},
            # 5: negation properly translated — clean
            {"id": 5, "file": "story.json", "key": "s_neg_ok",
             "original": "Do not open that door.", "translation": "别打开那扇门。"},
            # 6-10: idiomatic negation / tag question / rhetorical question / non-Latin exemptions
            {"id": 6, "file": "story.json", "key": "s_idiom_1",
             "original": "I cannot wait to see the harbor!", "translation": "我迫不及待想看看港口！"},
            {"id": 7, "file": "story.json", "key": "s_idiom_2",
             "original": "Don't say anything.", "translation": "保持沉默。"},
            {"id": 70, "file": "story.json", "key": "s_idiom_3",
             "original": "Me neither.", "translation": "我也一样。"},
            {"id": 71, "file": "story.json", "key": "s_tag_q",
             "original": "You carry the regalia, don't you?", "translation": "王权徽记在你身上，对吧？"},
            {"id": 72, "file": "story.json", "key": "s_rhet_q1",
             "original": "Didn't you hear the bell?", "translation": "你听见钟声了吧？"},
            {"id": 73, "file": "story.json", "key": "s_rhet_q2",
             "original": "Oh, can't ya see it?", "translation": "瞧见了吧？"},
            {"id": 74, "file": "story.json", "key": "s_ru_skip",
             "original": "Он never никогда не покидает башню.", "translation": "他离开高塔。"},
            # 8a-8d: translationese hits (进行过移动 / 作出决定 / 作为一个 / 当夜晚来临的时候 / 4个的)
            {"id": 8, "file": "story.json", "key": "s_trans_1",
             "original": "The crew moved.", "translation": "船员进行过移动，并作出决定。"},
            {"id": 81, "file": "story.json", "key": "s_trans_2",
             "original": "As a knight, when night falls.", "translation": "作为一个骑士，当夜晚来临的时候他举起红色的铁皮的旧的破的盾。"},
            # 82-84: translationese denoised (设法 / 想方设法 / 当年……的时候 / 当夜……的时候) — clean
            {"id": 82, "file": "story.json", "key": "s_trans_ok1",
             "original": "He tried to escape.", "translation": "他设法脱身，同伴也在想方设法接应。"},
            {"id": 83, "file": "story.json", "key": "s_trans_ok2",
             "original": "Back in the day.", "translation": "当年我们离开港城的时候，当夜起风的时候海面漆黑。"},
            # 9 & 13: removed rules (L_BUTTON_LE / L_UNWANTED_NIN / L_NEAR_REPEAT) must NOT trigger
            {"id": 9, "file": "events.json", "key": "events_ev1_choices_0_description",
             "original": "Open the iron gate", "translation": "打开铁门了。"},
            {"id": 13, "file": "story.json", "key": "s_nin_plain",
             "original": "Watch where you step.", "translation": "看清楚您脚下的路。"},
            {"id": 14, "file": "story.json", "key": "s_repeat_removed",
             "original": "Ancient pillars.", "translation": "古老的石柱刻着古老的符文，散发着古老的气息。"},
            # 15: tags stripped before prose check
            {"id": 15, "file": "story.json", "key": "s_tag_ok",
             "original": "<color=red>Do not</color> touch %item%.", "translation": "<color=red>切勿</color>触碰%item%。"},
        ]
        src = self.save("corpus.json", rows)
        rep_path = self.root / "lint_report.json"
        md_path = self.root / "lint_report.md"

        # 默认 --fail-on none 返回 0，且兼容 --disable 旧规则码与 --rules 旧字段
        self.run_cli(
            "style_lint.py", "--strings", src, "--voices", voices_path,
            "--rules", legacy_rules_path,
            "--disable", "L_UNWANTED_NIN,L_NEAR_REPEAT,L_BUTTON_LE",
            "--report", rep_path, "--render-md", md_path, expected=0,
        )
        rep = self.load(rep_path)
        self.assertEqual(rep["summary"]["gate"], "PASS")
        by_uid_code = {(f["uid"], f["code"]) for f in rep["findings"]}
        all_codes = {f["code"] for f in rep["findings"]}

        # 已移除规则不得产生任何告警
        for removed_code in ("L_UNWANTED_NIN", "L_NEAR_REPEAT", "L_BUTTON_LE"):
            self.assertNotIn(removed_code, all_codes)

        self.assertIn(("1", "L_VOICE_FORBIDDEN"), by_uid_code)
        self.assertIn(("1", "L_VOICE_HONORIFIC"), by_uid_code)
        self.assertIn(("4", "L_NEGATION_MISMATCH"), by_uid_code)
        self.assertIn(("40", "L_NEGATION_MISMATCH"), by_uid_code)
        # L_NEGATION_MISMATCH 降级为 low
        neg_findings = [f for f in rep["findings"] if f["code"] == "L_NEGATION_MISMATCH"]
        self.assertTrue(all(f["severity"] == "low" for f in neg_findings))

        self.assertIn(("8", "L_TRANSLATIONESE"), by_uid_code)
        self.assertIn(("81", "L_TRANSLATIONESE"), by_uid_code)
        trans8_detail = next(f["detail"] for f in rep["findings"] if f["uid"] == "8" and f["code"] == "L_TRANSLATIONESE")
        self.assertIn("进行过移动", trans8_detail)
        self.assertIn("作出决定", trans8_detail)
        trans81_detail = next(f["detail"] for f in rep["findings"] if f["uid"] == "81" and f["code"] == "L_TRANSLATIONESE")
        self.assertIn("作为一个", trans81_detail)
        self.assertIn("当夜晚来临的时候", trans81_detail)

        for clean_uid in ("2", "3", "5", "6", "7", "70", "71", "72", "73", "74", "82", "83", "9", "13", "14", "15"):
            self.assertFalse(any(f["uid"] == clean_uid for f in rep["findings"]), msg=f"unexpected hit on uid {clean_uid}")

        md = md_path.read_text(encoding="utf-8")
        self.assertIn("# 风格与语料一致性 Lint 报告", md)
        self.assertIn("L_VOICE_FORBIDDEN", md)
        self.assertIn("L_NEGATION_MISMATCH", md)

        # --fail-on high 返回 2（因 L_VOICE_FORBIDDEN 为 high）
        self.run_cli(
            "style_lint.py", "--strings", src, "--voices", voices_path,
            "--fail-on", "high", "--report", rep_path, expected=2,
        )
        self.assertEqual(self.load(rep_path)["summary"]["gate"], "FAIL")

        # 仅禁用 L_VOICE_FORBIDDEN 后，--fail-on high 返回 0（证明 L_NEGATION_MISMATCH 为 low 不触发 high 门禁）
        self.run_cli(
            "style_lint.py", "--strings", src, "--voices", voices_path,
            "--disable", "L_VOICE_FORBIDDEN",
            "--fail-on", "high", expected=0,
        )

    def test_style_lint_typos_variants_term_drift_and_packs_mode(self) -> None:
        terms_path = self.save("terms.json", [
            {"term": "Blue Valley", "translation": "青蓝谷", "aliases": ["Blue Valley"]},
        ])
        rules_path = self.save("custom_rules.json", {
            "forbidden_patterns": [
                {"pattern": "绝密禁词", "code": "L_CUSTOM_BAN", "severity": "high", "message": "禁止出现项目黑名单词"},
            ],
            "variant_pairs": [["讯息", "信息"]],
        })
        rows = [
            # 已移除的近距重复规则不应告警
            {"id": 101, "file": "ch1.json", "key": "k101", "original": "Ancient pillars.",
             "translation": "古老的石柱刻着古老的符文，散发着古老的气息。"},
            {"id": 102, "file": "ch1.json", "key": "k102", "original": "Sharp blade.",
             "translation": "锋利的剑刃闪着锋利的光芒。"},
            # 错别字 L_TYPO_VARIANT [high]
            {"id": 104, "file": "ch1.json", "key": "k104", "original": "Eager to go.",
             "translation": "他迫不急待地冲了出去，结果走头无路。"},
            # 异体共存 L_VARIANT_DRIFT [medium]（账号 vs 帐号 + 自定义 讯息 vs 信息）
            {"id": 105, "file": "ch1.json", "key": "k105", "original": "Account info.",
             "translation": "请核对你的账号与讯息。"},
            {"id": 106, "file": "ch2.json", "key": "k106", "original": "Account info.",
             "translation": "请核对你的帐号与信息。"},
            # 单一形态（仅出现「部署」，未出现「布署」）— 不触发 L_VARIANT_DRIFT
            {"id": 107, "file": "ch1.json", "key": "k107", "original": "Deploy troops.",
             "translation": "立即部署兵力。"},
            # 跨文件未登记次级专名短标题冲突（Silver Citadel: 银色堡垒 vs 白银要塞）
            {"id": 108, "file": "ch1.json", "key": "loc_title_1", "original": "Silver Citadel",
             "translation": "银色堡垒"},
            {"id": 109, "file": "ch2.json", "key": "loc_title_2", "original": "Silver Citadel",
             "translation": "白银要塞"},
            # 跨文件纯正文共识漂移（Ironwatch Keep: 铁望要塞 vs 铁守要塞）
            {"id": 110, "file": "ch1.json", "key": "ev_1",
             "original": "The riders left Ironwatch Keep at dusk.", "translation": "骑手们黄昏离开铁望要塞。"},
            {"id": 111, "file": "ch1.json", "key": "ev_2",
             "original": "Ironwatch Keep holds the eastern road.", "translation": "铁望要塞扼守东路。"},
            {"id": 112, "file": "ch2.json", "key": "ev_3",
             "original": "Send word to Ironwatch Keep immediately.", "translation": "立刻传信给铁守要塞。"},
            {"id": 113, "file": "ch2.json", "key": "ev_4",
             "original": "Winter supplies reached Ironwatch Keep.", "translation": "冬日补给送达铁守要塞。"},
            # 非拉丁原文（俄语）中夹带拉丁词，但非拉丁字数占多数 — L_TERM_DRIFT 拉丁门控跳过
            {"id": 1130, "file": "ch1.json", "key": "ru_1",
             "original": "Привет из Москвы и отряда Alpha Team сегодня", "translation": "来自莫斯科阿尔法小队的问候"},
            {"id": 1131, "file": "ch2.json", "key": "ru_2",
             "original": "Новости из Москвы и отряда Alpha Team завтра", "translation": "明天来自莫斯科甲队的消息"},
            # 官方术语 Blue Valley 跨文件出现 — 即使不同也不应由 L_TERM_DRIFT 重复报警
            {"id": 114, "file": "ch1.json", "key": "bv_1", "original": "Blue Valley", "translation": "青蓝谷"},
            {"id": 115, "file": "ch2.json", "key": "bv_2", "original": "Blue Valley", "translation": "蓝谷"},
            # 跨文件一致的未登记专名 — 不触发 L_TERM_DRIFT
            {"id": 116, "file": "ch1.json", "key": "ok_1", "original": "Amber Harbor", "translation": "琥珀港"},
            {"id": 117, "file": "ch2.json", "key": "ok_2", "original": "Amber Harbor", "translation": "琥珀港"},
            # 自定义禁用规则命中
            {"id": 118, "file": "ch2.json", "key": "cust_1", "original": "Secret.", "translation": "这是绝密禁词。"},
        ]
        src = self.save("corpus2.json", rows)
        rep_path = self.root / "rep2.json"
        self.run_cli(
            "style_lint.py", "--strings", src, "--terms", terms_path, "--rules", rules_path,
            "--report", rep_path, expected=0,
        )
        rep = self.load(rep_path)
        findings = rep["findings"]
        by_uid_code = {(f["uid"], f["code"]) for f in findings}

        self.assertNotIn(("101", "L_NEAR_REPEAT"), by_uid_code)
        self.assertNotIn(("102", "L_NEAR_REPEAT"), by_uid_code)
        self.assertIn(("104", "L_TYPO_VARIANT"), by_uid_code)
        self.assertIn(("118", "L_CUSTOM_BAN"), by_uid_code)

        variant_pairs = {tuple(f["evidence"]["pair"]) for f in findings if f["code"] == "L_VARIANT_DRIFT"}
        self.assertIn(("账号", "帐号"), variant_pairs)
        self.assertIn(("讯息", "信息"), variant_pairs)
        self.assertNotIn(("部署", "布署"), variant_pairs)

        drift_entities = {f["evidence"]["entity"] for f in findings if f["code"] == "L_TERM_DRIFT"}
        self.assertIn("Silver Citadel", drift_entities)
        self.assertIn("Ironwatch Keep", drift_entities)
        self.assertNotIn("Alpha Team", drift_entities)
        self.assertNotIn("Blue Valley", drift_entities)
        self.assertNotIn("Amber Harbor", drift_entities)

        # 验证 Mode A（--packs-dir + --trans-dir）与 Mode B（dict map + --source-strings）
        packs_dir = self.root / "packs"
        trans_dir = self.root / "trans"
        self.save("packs/pack_001.json", {
            "pack_id": "pack_001",
            "items": [{"uid": "1", "key": "k1", "file": "a.json", "original": "He never yields."}],
        })
        self.save("trans/pack_001_out.json", {"translations": {"1": "他屈服了。"}, "discovered_terms": []})
        rep_a = self.root / "rep_a.json"
        self.run_cli("style_lint.py", "--packs-dir", packs_dir, "--trans-dir", trans_dir, "--report", rep_a)
        self.assertEqual([f["code"] for f in self.load(rep_a)["findings"]], ["L_NEGATION_MISMATCH"])

        dict_map = self.save("flat_map.json", {"1": "他屈服了。"})
        src_meta = self.save("src_meta.json", [{"id": 1, "key": "k1", "file": "a.json", "original": "He never yields."}])
        rep_b = self.root / "rep_b.json"
        self.run_cli("style_lint.py", "--strings", dict_map, "--source-strings", src_meta, "--report", rep_b)
        self.assertEqual([f["code"] for f in self.load(rep_b)["findings"]], ["L_NEGATION_MISMATCH"])

    def test_style_lint_production_corpus_precision_regressions(self) -> None:
        terms_path = self.save("reg_terms.json", [
            {"term": "Kaldor", "translation": "卡尔多", "aliases": ["Kaldor"]},
        ])
        rows = [
            # 1. 「对象是」与「像是」共存不应触发 L_VARIANT_DRIFT
            {"id": 1, "file": "ink.json", "key": "ink_1", "original": "Her target is her childhood friend.",
             "translation": "对象是她的青梅竹马。"},
            {"id": 2, "file": "ink.json", "key": "ink_2", "original": "It looks like rain.",
             "translation": "看起来像是要下雨。"},
            # 2. 中文地道否定/上限/反问译法不应误报 L_NEGATION_MISMATCH
            {"id": 7, "file": "ui.json", "key": "ui_cap", "original": "Can't take more than 3 damage.",
             "translation": "最多承受3点伤害。"},
            {"id": 8, "file": "ink.json", "key": "ink_avoid", "original": "Don't try to avoid the question.",
             "translation": "少给我岔开话题。"},
            {"id": 9, "file": "ink.json", "key": "ink_end", "original": "If he finds out, we won't see the end of it.",
             "translation": "要是让他知道了，那还了得？"},
            # 3. 增补的中文词汇级否定与惯用语不误报 L_NEGATION_MISMATCH
            {"id": 10, "file": "ink.json", "key": "ink_silent", "original": "Do nothing and wait.",
             "translation": "袖手旁观，静候时机。"},
            {"id": 11, "file": "ink.json", "key": "ink_remember", "original": "Do not forget the oath.",
             "translation": "切记誓言。"},
            # 4. 反意疑问句 weren't you? 绝不误报（严禁向 EN_NEG_RE 加 weren't / 裸 not）
            {"id": 12, "file": "dlg.json", "key": "k_tag_q",
             "original": "You were there when the north gate fell, weren’t you?",
             "translation": "北门陷落的时候，你也在场，对吧？"},
            # 5. no one 正确带中文否定时不误报
            {"id": 13, "file": "dlg.json", "key": "k_no_one_ok",
             "original": "...and no one will leave.",
             "translation": "……谁也别想逃离。"},
        ]
        rep = sl.lint_corpus(
            [
                {
                    "uid": str(r["id"]),
                    "key": r["key"],
                    "file": r["file"],
                    "original": r["original"],
                    "translation": r["translation"],
                    "context": "",
                    "speaker": "",
                    "pack_id": "",
                }
                for r in rows
            ],
            term_paths=[str(terms_path)],
        )
        self.assertEqual(rep["findings"], [])
        self.assertIs(sl.NEAR_REPEAT_STOPWORDS, sl.CJK_SPAN_STOPWORDS)

        # 6. EN_NEG_RE 精准补漏 no one / none：译文漏否定时命中 L_NEGATION_MISMATCH [low]
        rep_no_one = sl.lint_corpus([
            {
                "uid": "no_one_bad",
                "key": "k_no_one",
                "file": "dlg.json",
                "original": "...and no one will leave.",
                "translation": "……大家都会离开。",
                "context": "",
                "speaker": "",
                "pack_id": "",
            },
            {
                "uid": "none_bad",
                "key": "k_none",
                "file": "dlg.json",
                "original": "None of the guards survived the ambush.",
                "translation": "所有卫兵都活了下来。",
                "context": "",
                "speaker": "",
                "pack_id": "",
            },
        ])
        self.assertEqual(
            {(f["uid"], f["code"], f["severity"]) for f in rep_no_one["findings"]},
            {
                ("no_one_bad", "L_NEGATION_MISMATCH", "low"),
                ("none_bad", "L_NEGATION_MISMATCH", "low"),
            },
        )

    def test_qa_html_entities_xml_tags_ime_non_latin_and_crlf_newlines(self) -> None:
        # 1. HTML 实体解转义 + XML 转义标签保护（&lt;page&gt; / &lt;br&gt;）
        entity_pack = {
            "pack_id": "pack_001",
            "matched_terms": [],
            "items": [
                {"uid": "1", "key": "k1", "file": "a.xml",
                 "original": "He said &#8220;it&#8217;s 5 gold&#8221;."},
                {"uid": "2", "key": "k2", "file": "a.xml",
                 "original": "Page one.&lt;page&gt;Page two."},
                {"uid": "3", "key": "k3", "file": "a.xml",
                 "original": "Page one.&lt;page&gt;Page two."},
                {"uid": "4", "key": "k4", "file": "a.xml",
                 "original": "Line A&lt;br&gt;Line B&lt;br /&gt;Line C"},
                {"uid": "5", "key": "k5", "file": "a.xml",
                 "original": "Line A&lt;br&gt;Line B"},
            ],
        }
        rep_bad = qc.check_pack(
            entity_pack,
            {
                "1": "他说“值5枚金币”。",           # 合法：&#8217;/&#8220; 不得报 W_NUM_MISSING
                "2": "第一页。第二页。",              # 漏删 &lt;page&gt; -> E_MARK_MISMATCH
                "3": "第一页。<page>第二页。",        # 误改写成裸 <page> -> E_MARK_MISMATCH
                "4": "甲行&lt;br&gt;乙行丙行",        # 少 1 个 &lt;br&gt; -> W_BR_DIFF（strict 下 FAIL）
                "5": "甲行<br>乙行",                  # 误把 &lt;br&gt; 反转义为裸 <br> -> E_MARK_MISMATCH
            },
            strict_newline=True,
        )
        self.assertEqual(rep_bad["gate"], "FAIL")
        err_pairs = {(e["uid"], e["code"]) for e in rep_bad["errors"]}
        warn_pairs = {(w["uid"], w["code"]) for w in rep_bad["warnings"]}
        self.assertNotIn(("1", "W_NUM_MISSING"), warn_pairs)
        self.assertIn(("2", "E_MARK_MISMATCH"), err_pairs)
        self.assertIn(("3", "E_MARK_MISMATCH"), err_pairs)
        self.assertIn(("4", "W_BR_DIFF"), err_pairs)
        self.assertIn(("5", "E_MARK_MISMATCH"), err_pairs)

        rep_ok = qc.check_pack(
            entity_pack,
            {
                "1": "他说“值5枚金币”。",
                "2": "第一页。&lt;page&gt;第二页。",
                "3": "第一页。&lt;page&gt;第二页。",
                "4": "甲行&lt;br&gt;乙行&lt;br /&gt;丙行",
                "5": "甲行&lt;br /&gt;乙行",
            },
            strict_newline=True,
        )
        self.assertEqual(rep_ok["gate"], "PASS")
        self.assertEqual(rep_ok["error_count"], 0)
        self.assertEqual(rep_ok["warning_count"], 0)

        # 2. W_IME_PINYIN_LEAK（R4 标准汉语拼音音节表）：抓真实 2–8 位拼音漏键，放行单字母/OOV 游戏缩写/罗马数字/碰撞白名单与原文回显
        ime_pack = {
            "pack_id": "pack_002",
            "matched_terms": [],
            "items": [
                {"uid": "1", "key": "i1", "file": "ui.json", "original": "A round ends right here."},
                {"uid": "2", "key": "i2", "file": "ui.json", "original": "You can pass directly through."},
                {"uid": "3", "key": "i3", "file": "ui.json", "original": "He almost fell down."},
                {"uid": "4", "key": "i4", "file": "ui.json", "original": "Approach and interact."},
                {"uid": "5", "key": "i5", "file": "ui.json", "original": "The nth attempt along axis."},
                {"uid": "6", "key": "i6", "file": "ui.json", "original": "Begin the Fourth Tier Trial."},
                {"uid": "7", "key": "i7", "file": "ui.json", "original": "Heal fully before fighting the guardian."},
                {"uid": "8", "key": "i8", "file": "ui.json", "original": "Awarded most valuable player of the match."},
                {"uid": "9", "key": "i9", "file": "ui.json", "original": "Enemy artificial intelligence and max level."},
                {"uid": "10", "key": "i10", "file": "ui.json", "original": "Failed to call de protocol."},
            ],
        }
        rep_ime = qc.check_pack(
            ime_pack,
            {
                "1": "一轮游戏就ci结束了。",
                "2": "这里keyi直接过去。",
                "3": "他ch点就摔下去了。",
                "4": "靠近后按e交互。",
                "5": "第n次沿x轴移动。",
                "6": "开启第iv阶试炼。",
                "7": "记得先回hp再打boss战。",
                "8": "荣获本局mvp称号，别当troll玩家。",
                "9": "敌方ai实在太笨，满lv解锁aoe和bo赛制。",
                "10": "调用de协议失败。",
            },
        )
        ime_warns = {w["uid"]: w["detail"] for w in rep_ime["warnings"] if w["code"] == "W_IME_PINYIN_LEAK"}
        self.assertEqual(set(ime_warns.keys()), {"1", "2", "3"})
        self.assertIn("ci", ime_warns["1"])
        self.assertIn("keyi", ime_warns["2"])
        self.assertIn("ch", ime_warns["3"])

        # 3. W_NON_LATIN_RESIDUAL：西里尔无条件抓，假名/谚文仅当原文含同语种时抓
        non_latin_pack = {
            "pack_id": "pack_003",
            "matched_terms": [],
            "items": [
                {"uid": "1", "key": "n1", "file": "credits.json", "original": "Producer: Ivan Petrov"},
                {"uid": "2", "key": "n2", "file": "jp.json", "original": "こんにちは、勇者よ"},
                {"uid": "3", "key": "n3", "file": "kr.json", "original": "안녕하세요 용사님"},
                {"uid": "4", "key": "n4", "file": "en.json", "original": "So cute!"},
                {"uid": "5", "key": "n5", "file": "en.json", "original": "Ouch!"},
            ],
        }
        rep_nl = qc.check_pack(
            non_latin_pack,
            {
                "1": "制作人：Иван Петров",
                "2": "你好，こんにちは勇者",
                "3": "你好 안녕하세요 勇者",
                "4": "卖萌の日常！",
                "5": "呜っっ好痛！",
            },
        )
        nl_warns = {w["uid"]: w["detail"] for w in rep_nl["warnings"] if w["code"] == "W_NON_LATIN_RESIDUAL"}
        self.assertEqual(set(nl_warns.keys()), {"1", "2", "3"})
        self.assertIn("西里尔", nl_warns["1"])
        self.assertIn("日文假名", nl_warns["2"])
        self.assertIn("韩文", nl_warns["3"])

        # 4. W_NEWLINE_DIFF：\r\r\n 与 \n\n 在 --strict-newline 下视为等价，真少换行仍 FAIL
        crlf_pack = {
            "pack_id": "pack_004",
            "matched_terms": [],
            "items": [
                {"uid": "1", "key": "nl1", "file": "doc.json", "original": "A\r\r\nB\nC\r\n"},
            ],
        }
        rep_nl_ok = qc.check_pack(crlf_pack, {"1": "A\n\nB\nC\n"}, strict_newline=True)
        self.assertEqual(rep_nl_ok["gate"], "PASS")
        self.assertEqual(rep_nl_ok["error_count"], 0)
        self.assertEqual(rep_nl_ok["warning_count"], 0)

        rep_nl_fail = qc.check_pack(crlf_pack, {"1": "A\nB\nC\n"}, strict_newline=True)
        self.assertEqual(rep_nl_fail["gate"], "FAIL")
        self.assertEqual({(e["uid"], e["code"]) for e in rep_nl_fail["errors"]}, {("1", "W_NEWLINE_DIFF")})

    def test_qa_pack_paths_paired_num_word_dropped_and_cross_script_packs(self) -> None:
        # 1. qa_check.py 译文主分支统一走 index.json + pack_paths()，按清单顺序且忽略目录内残留旧包
        packs_dir = self.root / "packs_ordered"
        trans_dir = self.root / "trans_ordered"
        self.save("packs_ordered/index.json", {"packs": [{"pack_id": "pack_2"}, {"pack_id": "pack_10"}]})
        self.save("packs_ordered/pack_2.json", {
            "pack_id": "pack_2",
            "matched_terms": [],
            "items": [{
                "uid": "1001",
                "key": "tut_slots",
                "file": "tut.json",
                "original": "In Story Mode, you start with two special slots available.",
                "existing_translation": "在故事模式下，每场开始你有两个特殊槽位可用。",
            }],
        })
        self.save("packs_ordered/pack_10.json", {
            "pack_id": "pack_10",
            "matched_terms": [],
            "items": [
                {
                    "uid": "2",
                    "key": "one_exempt",
                    "file": "tut.json",
                    "original": "Take one more step forward.",
                    "existing_translation": "再向前迈出一步。",
                },
                {
                    "uid": "3",
                    "key": "idiom_exempt",
                    "file": "tut.json",
                    "original": "That merchant is two-faced.",
                    "existing_translation": "那商人两面三刀。",
                },
                {
                    "uid": "5",
                    "key": "hyphen_compound_exempt",
                    "file": "tut.json",
                    "original": "Equip a two-handed sword.",
                    "existing_translation": "装备双手剑。",
                },
                {
                    "uid": "4",
                    "key": "ten_100_safe",
                    "file": "tut.json",
                    "original": "Wait ten seconds.",
                    "existing_translation": "等100毫秒再行动。",
                },
            ],
        })
        # 故意放一个未登记在 index.json 中的残留旧包，若误扫会因缺译文报错
        self.save("packs_ordered/pack_999.json", {
            "pack_id": "pack_999",
            "matched_terms": [],
            "items": [{"uid": "999", "key": "stale", "file": "old.json", "original": "Stale."}],
        })
        self.save("trans_ordered/pack_2_out.json", {
            "1001": "在故事模式下，你开局便带有一个可用的特殊槽位。",
        })
        self.save("trans_ordered/pack_10_out.json", {
            "2": "再向前迈进些许。",
            "3": "那商人虚伪透顶。",
            "5": "装备大剑。",
            "4": "稍候片刻再行动。",
        })

        # 单稿模式（无 --compare-baseline）：绝不触发 W_NUM_WORD_DROPPED，且忽略 pack_999
        rep_single = self.root / "qa_single.json"
        self.run_cli(
            "qa_check.py", "--packs-dir", packs_dir, "--trans-dir", trans_dir,
            "--report", rep_single, expected=0,
        )
        single_data = self.load(rep_single)
        self.assertEqual([p["pack_id"] for p in single_data["packs"]], ["pack_2", "pack_10"])
        self.assertEqual(single_data["overall_gate"], "PASS")
        self.assertEqual(single_data["total_warnings"], 0)

        # 配对差分模式（--compare-baseline + --render-diff）：精准对 1001 发 WARN，排除 one/习语/100，门禁仍 PASS
        rep_cmp = self.root / "qa_cmp.json"
        diff_md = self.root / "qa_cmp_diff.md"
        self.run_cli(
            "qa_check.py", "--packs-dir", packs_dir, "--trans-dir", trans_dir,
            "--compare-baseline", "--render-diff", diff_md,
            "--report", rep_cmp, expected=0,
        )
        cmp_data = self.load(rep_cmp)
        self.assertEqual(cmp_data["overall_gate"], "PASS")
        paired_warns = cmp_data["baseline_comparison"]["paired_warnings"]
        self.assertEqual(len(paired_warns), 1)
        self.assertEqual((paired_warns[0]["uid"], paired_warns[0]["code"]), ("1001", "W_NUM_WORD_DROPPED"))
        self.assertEqual(cmp_data["baseline_comparison"]["reviewed"]["warning_codes"].get("W_NUM_WORD_DROPPED"), 1)
        self.assertIn("W_NUM_WORD_DROPPED", diff_md.read_text(encoding="utf-8"))

        # 2. build_web_packs.py + qa_check.py 跨语种（西里尔 / 拉丁扩展）词数、Token、词边界与 XML 转义标签扫描
        self.assertEqual(bwp.word_count("Привет, мир! Это тест."), 4)
        self.assertEqual(bwp.word_count("Café résumé naïve"), 3)
        ru_sample = "Привет, мир! Это тестовая строка на русском языке."
        self.assertGreater(bwp.estimate_tokens(ru_sample), 20)
        self.assertEqual(
            bwp.scan_marks("A&lt;page&gt;B&lt;hpage&gt;C"),
            {"&lt;page&gt;": 1, "&lt;hpage&gt;": 1},
        )

        ru_terms_path = self.save("ru_terms.json", [
            {"term": "Корвус", "translation": "渡鸦", "caseSensitive": False},
            {"term": "Café", "translation": "咖啡馆", "caseSensitive": False},
        ])
        compiled_ru = bwp.compile_terms([str(ru_terms_path)])
        matched_hit = bwp.match_terms_for_chunk(
            [{"file": "story.json", "original": "Я встретил Корвус в Café."}],
            compiled_ru,
        )
        self.assertEqual({t["term"] for t in matched_hit}, {"Корвус", "Café"})
        # 词边界校验：不得在更长西里尔词/拉丁扩展词内部误命中
        matched_sub = bwp.match_terms_for_chunk(
            [{"file": "story.json", "original": "Корвушка и Cafés"}],
            compiled_ru,
        )
        self.assertEqual(matched_sub, [])
        ru_term_entry = next(t for t in matched_hit if t["term"] == "Корвус")
        self.assertEqual(qc.count_source_term_hits("Встретил Корвус.", ru_term_entry), (1, 0))
        self.assertEqual(qc.count_source_term_hits("Встретил Корвушка.", ru_term_entry), (0, 0))

    def test_render_script_roundtrip_flat_json_and_safety_guards(self) -> None:
        strings_data = {
            "page": 1,
            "total": 3,
            "results": [
                {"id": 101, "key": "ev_A1_title", "file": "ch1.json", "stage": 1,
                 "original": "Dawn at the Gate", "translation": "城门黎明", "extra_meta": "keep-me"},
                {"id": 102, "key": "ev_A1_body", "file": "ch1.json", "stage": 1,
                 "original": "Line one.\n\nLine two.", "translation": "第一段。\n\n第二段。"},
                {"id": 103, "key": "ev_B2_line", "file": "ch2.json", "stage": 1,
                 "original": "Stay quiet.\nDon't move.", "translation": "保持安静。\n别动。"},
            ],
        }
        src_path = self.save("strings_src.json", strings_data)
        script_path = self.root / "playscript.md"
        manifest_path = self.root / "playscript.manifest.json"

        # 1. 纯中文导出（默认 clean v2，不含英文原文与 HTML/AST 噪音）
        self.run_cli("render_script.py", "export", "--strings", src_path, "--out", script_path)
        self.assertTrue(script_path.is_file())
        self.assertTrue(manifest_path.is_file())
        md_raw = script_path.read_text(encoding="utf-8")
        self.assertNotIn("> EN:", md_raw)
        self.assertNotIn("Dawn at the Gate", md_raw)
        self.assertNotIn("<!-- uid:", md_raw)
        self.assertIn("[001] 城门黎明", md_raw)
        self.assertIn("第一段。\n\n第二段。", md_raw)

        # 2. 无改动回写：0 修订且输出文件字节级一致
        out_unchanged = self.root / "unchanged.json"
        self.run_cli(
            "render_script.py", "apply",
            "--script", script_path, "--manifest", manifest_path,
            "--target", src_path, "--out", out_unchanged,
        )
        self.assertEqual(out_unchanged.read_bytes(), src_path.read_bytes())
        self.assertEqual(self.load(out_unchanged.parent / "revisions_applied.json"), [])

        # 3. 单行 + 多行修订（含双换行段落）回写，并保留全部外层与条目元数据
        edited_md = md_raw.replace("城门黎明", "破晓城门").replace("第一段。\n\n第二段。", "首段润色。\n\n次段润色。")
        edited_path = self.root / "edited.md"
        edited_path.write_text(edited_md, encoding="utf-8")

        # --dry-run 不修改原文件也不创建 --out
        dry_rev = self.root / "dry_revs.json"
        dry_out = self.root / "should_not_exist.json"
        self.run_cli(
            "render_script.py", "apply",
            "--script", edited_path, "--manifest", manifest_path,
            "--target", src_path, "--out", dry_out, "--dry-run", "--revisions-out", dry_rev,
        )
        self.assertFalse(dry_out.exists())
        self.assertEqual(len(self.load(dry_rev)), 2)

        # 正式回写到新路径
        applied_path = self.root / "applied" / "strings_out.json"
        self.run_cli(
            "render_script.py", "apply",
            "--script", edited_path, "--manifest", manifest_path,
            "--target", src_path, "--out", applied_path,
        )
        applied_obj = self.load(applied_path)
        self.assertEqual((applied_obj["page"], applied_obj["total"]), (1, 3))
        by_id = {r["id"]: r for r in applied_obj["results"]}
        self.assertEqual(by_id[101]["translation"], "破晓城门")
        self.assertEqual(by_id[101]["extra_meta"], "keep-me")
        self.assertEqual(by_id[102]["translation"], "首段润色。\n\n次段润色。")
        self.assertEqual(by_id[103]["translation"], "保持安静。\n别动。")
        revs = self.load(applied_path.parent / "revisions_applied.json")
        self.assertEqual({r["uid"]: (r["old"], r["new"]) for r in revs}, {
            "101": ("城门黎明", "破晓城门"),
            "102": ("第一段。\n\n第二段。", "首段润色。\n\n次段润色。"),
        })

        # 4. 旧值断言 fail-closed：目标已漂移时必须拒绝回写
        drifted_target = self.save("drifted.json", {
            "results": [
                {"id": 101, "key": "ev_A1_title", "file": "ch1.json", "original": "Dawn at the Gate", "translation": "别人已改过"},
                {"id": 102, "key": "ev_A1_body", "file": "ch1.json", "original": "Line one.\n\nLine two.", "translation": "第一段。\n\n第二段。"},
                {"id": 103, "key": "ev_B2_line", "file": "ch2.json", "original": "Stay quiet.\nDon't move.", "translation": "保持安静。\n别动。"},
            ],
        })
        blocked_out = self.root / "blocked.json"
        res_fail = self.run_cli(
            "render_script.py", "apply",
            "--script", edited_path, "--manifest", manifest_path,
            "--target", drifted_target, "--out", blocked_out, expected=2,
        )
        self.assertIn("101", res_fail.stderr)
        self.assertFalse(blocked_out.exists())

        # --force 显式覆盖并记录 forced=True
        forced_out = self.root / "forced" / "out.json"
        res_force = self.run_cli(
            "render_script.py", "apply",
            "--script", edited_path, "--manifest", manifest_path,
            "--target", drifted_target, "--out", forced_out, "--force", expected=0,
        )
        self.assertIn("FORCE OVERRIDE", res_force.stderr)
        self.assertEqual(self.load(forced_out)["results"][0]["translation"], "破晓城门")
        forced_revs = {r["uid"]: r for r in self.load(forced_out.parent / "revisions_applied.json")}
        self.assertTrue(forced_revs["101"]["forced"])
        self.assertEqual(forced_revs["101"]["old"], "别人已改过")
        self.assertEqual(forced_revs["101"]["manifest_expected"], "城门黎明")

        # 5. 未知编号与重复编号必须 fail-closed
        unknown_md = self.root / "unknown.md"
        unknown_md.write_text(md_raw + "\n[999] 幽灵条目\n", encoding="utf-8")
        self.run_cli(
            "render_script.py", "apply",
            "--script", unknown_md, "--manifest", manifest_path,
            "--target", src_path, "--out", self.root / "u_out.json", expected=2,
        )
        dup_md = self.root / "dup.md"
        dup_md.write_text(md_raw + "\n[001] 重复\n", encoding="utf-8")
        self.run_cli(
            "render_script.py", "apply",
            "--script", dup_md, "--manifest", manifest_path,
            "--target", src_path, "--out", self.root / "d_out.json", expected=1,
        )

    def test_render_script_pack_dir_include_source_and_chapters(self) -> None:
        packs_dir = self.root / "packs"
        trans_dir = self.root / "trans"
        self.save("packs/pack_001.json", {
            "pack_id": "pack_001",
            "items": [
                {"uid": "1", "key": "k1", "file": "a.json", "original": "First\nSecond"},
                {"uid": "2", "key": "k2", "file": "a.json", "original": "Stay."},
            ],
        })
        self.save("packs/pack_002.json", {
            "pack_id": "pack_002",
            "items": [{"uid": "3", "key": "k3", "file": "b.json", "original": "Untouched."}],
        })
        p1_out = self.save("trans/pack_001_out.json", {
            "translations": {"1": "一行\n二行", "2": "留下。"},
            "discovered_terms": [{"en": "Vega", "zh": "织女星", "type": "proper_noun", "note": "keep"}],
        })
        p2_out = self.save("trans/pack_002_out.json", {"3": "原样保留。"})
        p2_bytes = p2_out.read_bytes()

        chapters_dir = self.root / "chapters"
        manifest_path = self.root / "chapters.manifest.json"
        self.run_cli(
            "render_script.py", "export",
            "--packs-dir", packs_dir, "--trans-dir", trans_dir,
            "--include-source", "--max-items-per-file", "2", "--out", chapters_dir,
        )
        self.assertTrue((chapters_dir / "chapter_001.md").is_file())
        self.assertTrue((chapters_dir / "chapter_002.md").is_file())
        chap1 = (chapters_dir / "chapter_001.md").read_text(encoding="utf-8")
        chap2 = (chapters_dir / "chapter_002.md").read_text(encoding="utf-8")
        self.assertIn("[001]", chap1)
        self.assertIn("[003]", chap2)
        self.assertIn("> EN: First", chap1)
        self.assertIn("> EN: Second", chap1)

        # 仅改 uid=1（且故意修改 > EN: 行以验证 apply 忽略 > EN: 行）
        chap1_edited = chap1.replace("> EN: First", "> EN: MODIFIED_IGNORED").replace("一行\n二行", "首行\n次行")
        (chapters_dir / "chapter_001.md").write_text(chap1_edited, encoding="utf-8")

        applied_dir = self.root / "trans_applied"
        self.run_cli(
            "render_script.py", "apply",
            "--script", chapters_dir, "--manifest", manifest_path,
            "--target", trans_dir, "--out", applied_dir,
        )
        # 未修改的 pack_002_out.json 必须字节级一致
        self.assertEqual((applied_dir / "pack_002_out.json").read_bytes(), p2_bytes)
        # 修改的 pack_001_out.json 必须完整保留 discovered_terms 与未改条 uid=2
        p1_new = self.load(applied_dir / "pack_001_out.json")
        self.assertEqual(p1_new["translations"], {"1": "首行\n次行", "2": "留下。"})
        self.assertEqual(p1_new["discovered_terms"][0]["en"], "Vega")
        # 原 target 目录未被污染
        self.assertEqual(self.load(p1_out)["translations"]["1"], "一行\n二行")
        revs = self.load(applied_dir / "revisions_applied.json")
        self.assertEqual(len(revs), 1)
        self.assertEqual((revs[0]["uid"], revs[0]["old"], revs[0]["new"]), ("1", "一行\n二行", "首行\n次行"))

    def test_build_web_packs_reference_card_ordering_seal_audit_and_api_system(self) -> None:
        news = self.save("announcements.json", {"results": [{"title": "ANNO-TITLE", "content": "ANNO-BODY"}]})
        guide = self.root / "style_guide.md"
        guide.write_text("# 项目风格指南\nGUIDE-RULE-101\n", encoding="utf-8")
        ref_card = self.root / "custom_reference_card.md"
        ref_card.write_text("# 自定义参考\nCUSTOM-REF-MARKER\n", encoding="utf-8")
        src = self.save("strings.json", [
            {"id": 101, "key": "k1", "file": "demo.json", "stage": 1, "original": "Hold the line.", "translation": "守住防线。"},
        ])

        packs_dir = self.root / "packs_ref"
        self.run_cli(
            "build_web_packs.py",
            "--strings", src,
            "--announcements", news,
            "--style-guide", guide,
            "--polish-baseline",
            "--reference-card", ref_card,
            "--mode", "review",
            "--out-dir", packs_dir,
        )
        pack = self.load(packs_dir / "pack_001.json")
        index = self.load(packs_dir / "index.json")
        full = pack["prompt_full"]
        body = pack["prompt_gem_body"]

        # 1. 严格先后顺序：announcements -> style_guide -> polish_baseline -> reference_card -> gem_body
        self.assertTrue(full.endswith(body))
        self.assertLess(full.index("ANNO-BODY"), full.index("GUIDE-RULE-101"))
        self.assertLess(full.index("GUIDE-RULE-101"), full.index("GB/T 15834"))
        self.assertLess(full.index("GB/T 15834"), full.index("CUSTOM-REF-MARKER"))
        self.assertLess(full.index("CUSTOM-REF-MARKER"), full.index(body))
        self.assertIn("优先级严格低于官方公告与项目已锁定的《风格指南》", full)
        self.assertNotIn("CUSTOM-REF-MARKER", body)

        # 2. 独立封签 reference_card_sha256，不污染 style_guide_sha256
        expected_guide_sha = hashlib.sha256(guide.read_bytes()).hexdigest()
        expected_ref_sha = hashlib.sha256(ref_card.read_bytes()).hexdigest()
        for container in (pack["meta"], index):
            self.assertEqual(container["style_guide_sha256"], expected_guide_sha)
            self.assertEqual(container["reference_card_file"], "custom_reference_card.md")
            self.assertEqual(container["reference_card_sha256"], expected_ref_sha)

        # 3. qa_check.py --audit-guide 照常通过
        trans_dir = self.root / "trans_ref"
        self.save("trans_ref/pack_001_out.json", {"101": "守住防线。"})
        qa_rep = self.root / "qa_ref.json"
        self.run_cli(
            "qa_check.py", "--packs-dir", packs_dir, "--trans-dir", trans_dir,
            "--audit-guide", guide, "--report", qa_rep, expected=0,
        )
        qa_data = self.load(qa_rep)
        self.assertEqual(qa_data["overall_gate"], "PASS")
        self.assertTrue(qa_data["guide_audit"]["ok"])

        # 4. run_mt_api.py 将 reference_card 稳妥置于 system prompt（OpenAI 与 Gemini 均验证）
        system, user, _ = api.build_messages(pack, {})
        self.assertIn("CUSTOM-REF-MARKER", system)
        self.assertNotIn("CUSTOM-REF-MARKER", user)
        for provider in ("openai", "gemini"):
            args = api.parse_args(["--packs-dir", str(packs_dir), "--out-dir", str(self.root / "api_out"), "--provider", provider])
            req = api.build_request(args, system, user, "")
            payload = json.loads(req.data.decode("utf-8"))
            if provider == "openai":
                self.assertIn("CUSTOM-REF-MARKER", payload["messages"][0]["content"])
                self.assertNotIn("CUSTOM-REF-MARKER", payload["messages"][1]["content"])
            else:
                self.assertIn("CUSTOM-REF-MARKER", payload["systemInstruction"]["parts"][0]["text"])
                self.assertNotIn("CUSTOM-REF-MARKER", payload["contents"][0]["parts"][0]["text"])

    def test_style_lint_paratranz_translator_uid_does_not_collapse(self) -> None:
        """ParaTranz strings_all.json 中 uid 是译员 ID、id 才是词条主键，不得按译员 ID 静默去重塌缩。"""
        src = self.save("pz_strings_all.json", [
            {
                "id": 100001, "uid": 5001, "stage": 1, "fileId": 200,
                "key": "k1", "file": {"id": 200, "name": "ch3.rpy"},
                "original": "First line.", "translation": "第一句正常译文。",
            },
            {
                "id": 100002, "uid": 5001, "stage": 1, "fileId": 200,
                "key": "k2", "file": {"id": 200, "name": "ch3.rpy"},
                "original": "It supports basic simulation drills.",
                "translation": "该据点用于进行基础的模拟演练。",
            },
            {
                "id": 100003, "uid": None, "stage": 1, "fileId": 200,
                "key": "k3", "file": {"id": 200, "name": "ch3.rpy"},
                "original": "Third line.", "translation": "第三句正常译文。",
            },
        ])
        rep = self.root / "lint_pz.json"
        self.run_cli("style_lint.py", "--strings", src, "--report", rep, expected=0)
        data = self.load(rep)
        self.assertEqual(data["summary"]["checked_entries"], 3)
        codes = [f["code"] for f in data["findings"]]
        self.assertIn("L_TRANSLATIONESE", codes)
        self.assertEqual(data["findings"][0]["uid"], "100002")


class TestMtV18Quality(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)

    def save(self, rel: str | Path, data: object) -> Path:
        path = self.root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
        return path

    @staticmethod
    def load(path: Path):
        return json.loads(path.read_text(encoding="utf-8-sig"))

    def run_cli(self, script: str, *args, expected: int | None = 0) -> subprocess.CompletedProcess:
        res = subprocess.run(
            [sys.executable, "-B", str(TOOL_DIR / script), *[str(a) for a in args]],
            capture_output=True,
            text=True,
            encoding="utf-8",
            env={**os.environ, "PYTHONUTF8": "1"},
            check=False,
        )
        if expected is not None:
            self.assertEqual(res.returncode, expected, msg=f"STDOUT:\n{res.stdout}\nSTDERR:\n{res.stderr}")
        return res

    def test_qa_dead_br_count_removed_zero_cjk_lone_cr_and_bracket_labels(self) -> None:
        # 1. 死函数 br_count 已删除
        self.assertFalse(hasattr(qc, "br_count"))

        # 2. W_ZERO_CJK_TRANSLATION 命中短词英文占位/未译，防误报缩写/代码/路径/camelCase/已知术语及已被其他规则覆盖条目
        zc_pack = {
            "pack_id": "pack_zc",
            "matched_terms": [
                {"term": "Alpha", "translation": "Alpha", "aliases": ["Alpha"], "tier": "strict"},
                {"term": "beacon", "translation": "/beacon/", "aliases": ["beacon"], "tier": "strict"},
            ],
            "items": [
                {"uid": "hit_1", "key": "k1", "file": "ui.json", "original": "Волшебник"},
                {"uid": "hit_2", "key": "k2", "file": "ui.json", "original": "Настройки"},
                {"uid": "hit_3", "key": "k3", "file": "ui.json", "original": "New Game"},
                {"uid": "hit_4", "key": "k4", "file": "ui.json", "original": "START"},
                {"uid": "hit_5", "key": "k5", "file": "ui.json", "original": "Я"},
                {"uid": "ok_abbr", "key": "k6", "file": "ui.json", "original": "OK"},
                {"uid": "ok_hp", "key": "k7", "file": "ui.json", "original": "HP +10 / MP"},
                {"uid": "ok_fps", "key": "k8", "file": "ui.json", "original": "60 FPS"},
                {"uid": "ok_snake", "key": "k9", "file": "ui.json", "original": "btn_start_game"},
                {"uid": "ok_path", "key": "k10", "file": "ui.json", "original": "assets/ui/icon.png"},
                {"uid": "ok_ext", "key": "k11", "file": "ui.json", "original": "config.json"},
                {"uid": "ok_camel", "key": "k12", "file": "ui.json", "original": "playerName"},
                {"uid": "ok_ver", "key": "k13", "file": "ui.json", "original": "v1.2.3"},
                {"uid": "ok_vrange", "key": "k14", "file": "ui.json", "original": "v1...v2"},
                {"uid": "ok_term", "key": "k15", "file": "ui.json", "original": "Alpha"},
                {"uid": "ok_slash_term", "key": "k16", "file": "ui.json", "original": "/beacon/"},
                {"uid": "ok_num", "key": "k17", "file": "ui.json", "original": "12345"},
                {"uid": "ok_keybind", "key": "k18", "file": "ui.json", "original": "Ctrl+C"},
                {"uid": "cov_en", "key": "k19", "file": "ui.json", "original": "Click here to start now"},
                {"uid": "cov_cyr", "key": "k20", "file": "ui.json", "original": "Настройки"},
            ],
        }
        zc_trans = {
            "hit_1": "Wizard",
            "hit_2": "Settings",
            "hit_3": "New Game",
            "hit_4": "START",
            "hit_5": "Я",
            "ok_abbr": "OK",
            "ok_hp": "HP +10 / MP",
            "ok_fps": "60 FPS",
            "ok_snake": "btn_start_game",
            "ok_path": "assets/ui/icon.png",
            "ok_ext": "config.json",
            "ok_camel": "playerName",
            "ok_ver": "v1.2.3",
            "ok_vrange": "v1...v2",
            "ok_term": "Alpha",
            "ok_slash_term": "/beacon/",
            "ok_num": "12345",
            "ok_keybind": "Ctrl+C",
            "cov_en": "Click here to start now",
            "cov_cyr": "Настройки",
        }
        rep_zc = qc.check_pack(zc_pack, zc_trans)
        self.assertEqual(rep_zc["gate"], "PASS")
        zc_hits = {w["uid"] for w in rep_zc["warnings"] if w["code"] == "W_ZERO_CJK_TRANSLATION"}
        self.assertEqual(zc_hits, {"hit_1", "hit_2", "hit_3", "hit_4", "hit_5"})
        # 已被 W_EN_RESIDUAL / W_NON_LATIN_RESIDUAL 覆盖的条目不得重复报 W_ZERO_CJK_TRANSLATION
        warn_by_uid = {}
        for w in rep_zc["warnings"]:
            warn_by_uid.setdefault(w["uid"], set()).add(w["code"])
        self.assertEqual(warn_by_uid["cov_en"], {"W_EN_RESIDUAL"})
        self.assertEqual(warn_by_uid["cov_cyr"], {"W_NON_LATIN_RESIDUAL"})

        # 关闭开关 --no-zero-cjk-check 后不再产生 W_ZERO_CJK_TRANSLATION
        rep_zc_off = qc.check_pack(zc_pack, zc_trans, no_zero_cjk_check=True)
        self.assertFalse(any(w["code"] == "W_ZERO_CJK_TRANSLATION" for w in rep_zc_off["warnings"]))

        # 3. 孤立 \r 容忍：不配对 \n 的孤立 \r 不触发 W_NEWLINE_DIFF，但真实 \n/\r\n 差异仍严格报错
        cr_pack = {
            "pack_id": "pack_cr",
            "matched_terms": [],
            "items": [
                {"uid": "1", "key": "cr1", "file": "yarn.json", "original": "Hello world!\r"},
                {"uid": "2", "key": "cr2", "file": "yarn.json", "original": "Line 1\r\nLine 2\rLine 3"},
                {"uid": "3", "key": "cr3", "file": "yarn.json", "original": "Line 1\r\nLine 2\rLine 3"},
                {"uid": "4", "key": "cr4", "file": "yarn.json", "original": "Line 1\nLine 2"},
            ],
        }
        rep_cr_ok = qc.check_pack(
            cr_pack,
            {
                "1": "你好世界！",                 # 丢弃孤立 \r -> PASS
                "2": "第一行\n第二行第三行",       # 保留真实 \r\n，丢弃孤立 \r -> PASS
                "3": "第一行\n第二行\n第三行",     # 保留真实 \r\n 且把孤立 \r 转为 \n -> PASS
                "4": "第一行\n第二行\r",           # 仅译文端多出孤立 \r -> PASS
            },
            strict_newline=True,
        )
        self.assertEqual(rep_cr_ok["gate"], "PASS")
        self.assertEqual(rep_cr_ok["error_count"], 0)

        rep_cr_fail = qc.check_pack(
            cr_pack,
            {
                "1": "你好世界！",
                "2": "第一行第二行第三行",         # 连真实 \r\n 也丢了 -> FAIL
                "3": "第一行\n第二行\n第三行",
                "4": "第一行第二行",               # 丢真实 \n -> FAIL
            },
            strict_newline=True,
        )
        self.assertEqual(rep_cr_fail["gate"], "FAIL")
        self.assertEqual({(e["uid"], e["code"]) for e in rep_cr_fail["errors"]}, {("2", "W_NEWLINE_DIFF"), ("4", "W_NEWLINE_DIFF")})

        # 4. 可选 --ignore-bracket-labels：默认严格报错，开启后仅豁免非 BBCode 方括号文本标签
        br_pack = {
            "pack_id": "pack_001",
            "matched_terms": [],
            "items": [
                {"uid": "1", "key": "b1", "file": "ui.json", "original": "[Start Task] Go [Locked]", "existing_translation": "Wizard"},
                {"uid": "2", "key": "b2", "file": "ui.json", "original": "[b]Bold[/b] [Optional]", "existing_translation": "[b]粗体[/b] [可选]"},
                {"uid": "3", "key": "b3", "file": "ui.json", "original": "[b]Keep[/b] and [color=red]Red[/color] [icon=sword]", "existing_translation": "全丢了"},
            ],
        }
        # 默认严格基线：uid 1 报 E_MARK_MISMATCH
        rep_strict = qc.check_pack(
            br_pack,
            {
                "1": "[开始任务] 出发 [已锁定]",
                "2": "[b]粗体[/b] [可选]",
                "3": "[b]保留[/b]和[color=red]红色[/color][icon=sword]",
            },
        )
        self.assertEqual({(e["uid"], e["code"]) for e in rep_strict["errors"]}, {("1", "E_MARK_MISMATCH"), ("2", "E_MARK_MISMATCH")})

        # 开启 ignore_bracket_labels：uid 1/2 放行，uid 3 丢失成对 BBCode 或含 '=' 标签仍严格 FAIL
        rep_ignore_ok = qc.check_pack(
            br_pack,
            {
                "1": "[开始任务] 出发 [已锁定]",
                "2": "[b]粗体[/b] [可选]",
                "3": "[b]保留[/b]和[color=red]红色[/color][icon=sword]",
            },
            ignore_bracket_labels=True,
        )
        self.assertEqual(rep_ignore_ok["gate"], "PASS")
        self.assertEqual(rep_ignore_ok["error_count"], 0)

        rep_ignore_bb_fail = qc.check_pack(
            br_pack,
            {
                "1": "[开始任务] 出发 [已锁定]",
                "2": "粗体 [可选]",                  # 丢弃 [b]...[/b] -> 仍报错
                "3": "[b]保留[/b]和红色",            # 丢弃 [color=red]/[/color]/[icon=sword] -> 仍报错
            },
            ignore_bracket_labels=True,
        )
        self.assertEqual(rep_ignore_bb_fail["gate"], "FAIL")
        self.assertEqual({(e["uid"], e["code"]) for e in rep_ignore_bb_fail["errors"]}, {("2", "E_MARK_MISMATCH"), ("3", "E_MARK_MISMATCH")})

        # CLI 集成验证：--ignore-bracket-labels + --no-zero-cjk-check + --compare-baseline
        pdir = self.root / "qa_cli_packs"
        tdir = self.root / "qa_cli_trans"
        self.save("qa_cli_packs/index.json", {"packs": [{"pack_id": "pack_001"}]})
        self.save("qa_cli_packs/pack_001.json", {
            "pack_id": "pack_001",
            "matched_terms": [],
            "items": [
                {"uid": "1", "key": "b1", "file": "ui.json", "original": "[Start Task] Go", "existing_translation": "Wizard"},
            ],
        })
        self.save("qa_cli_trans/pack_001_out.json", {"1": "[开始任务] 出发"})
        rep_cli = self.root / "qa_cli_rep.json"
        self.run_cli(
            "qa_check.py",
            "--packs-dir", pdir, "--trans-dir", tdir,
            "--ignore-bracket-labels", "--no-zero-cjk-check", "--compare-baseline",
            "--report", rep_cli, expected=0,
        )
        cli_data = self.load(rep_cli)
        self.assertEqual(cli_data["overall_gate"], "PASS")
        self.assertTrue(cli_data["options"]["ignore_bracket_labels"])
        self.assertTrue(cli_data["options"]["no_zero_cjk_check"])
        self.assertNotIn("W_ZERO_CJK_TRANSLATION", cli_data["baseline_comparison"]["baseline"]["warning_codes"])

    def test_style_lint_containers_italic_stage_pass_c_denoise_and_worldview(self) -> None:
        # 1. 容器键兼容：units / entries / terms 以及 --json-key 显式指定
        for container_key, rows in (
            ("units", [{"uid": "u1", "file": "a.json", "original": "Hi", "translation": "他迫不急待地跑了。"}]),
            ("entries", [{"id": "e1", "file": "a.json", "original": "Hi", "translation": "他迫不急待地跑了。"}]),
            ("terms", [{"id": "t1", "file": "g.json", "term": "Sword", "translation": "他迫不急待地挥剑。"}]),
        ):
            with self.subTest(container_key=container_key):
                src = self.save(f"c_{container_key}.json", {container_key: rows})
                rep = self.root / f"rep_{container_key}.json"
                self.run_cli("style_lint.py", "--strings", src, "--report", rep, expected=0)
                data = self.load(rep)
                self.assertEqual(data["summary"]["checked_entries"], 1)
                self.assertEqual([f["code"] for f in data["findings"]], ["L_TYPO_VARIANT"])

        custom_src = self.save("c_custom.json", {
            "my_lines": [{"uid": "m1", "file": "c.json", "original": "Go", "translation": "他走头无路了。"}],
        })
        rep_custom = self.root / "rep_custom.json"
        self.run_cli("style_lint.py", "--strings", custom_src, "--json-key", "my_lines", "--report", rep_custom, expected=0)
        self.assertEqual([f["code"] for f in self.load(rep_custom)["findings"]], ["L_TYPO_VARIANT"])
        # 错误的 --json-key 应明确报错退出 1
        self.run_cli("style_lint.py", "--strings", custom_src, "--json-key", "missing_key", expected=1)

        # 2. L_VOICE_FORBIDDEN / L_VOICE_HONORIFIC 剥离大小写不敏感的 <i>...</i> 舞台旁白
        voices_path = self.save("v_bram.json", [
            {
                "name": "Bram",
                "zh": "布拉姆",
                "aliases": ["Bram"],
                "forbidden_terms": ["靴子", "阁下"],
                "disallow_nin": True,
                "require_self_pronoun": "咱",
            },
        ])
        stage_rows = [
            # 禁词与自称「我」「您」都在 <I>...</i> 舞台说明内，台词正文合规 -> 0 告警
            {
                "id": 1, "file": "dlg.json", "key": "k1", "speaker": "Bram",
                "original": "<I>Bram nudges the box with his boot. I bow to you.</i> I will handle this.",
                "translation": "<I>布拉姆用靴子拨了拨箱子，我对阁下与您微微点头。</i>咱来收拾残局。",
            },
            # 舞台说明之外出现禁用词「阁下」-> 必须命中 L_VOICE_FORBIDDEN
            {
                "id": 2, "file": "dlg.json", "key": "k2", "speaker": "Bram",
                "original": "<i>Bram sighs.</i> My lord, wait.",
                "translation": "<i>布拉姆叹了口气。</i>阁下请留步。",
            },
            # 舞台说明之外用了通用「我」-> 必须命中 L_VOICE_HONORIFIC
            {
                "id": 3, "file": "dlg.json", "key": "k3", "speaker": "Bram",
                "original": "<I>He steps forward.</I> I am ready.",
                "translation": "<I>他上前一步。</I>我准备好了。",
            },
        ]
        stage_src = self.save("stage_voice.json", stage_rows)
        rep_stage = self.root / "rep_stage.json"
        self.run_cli("style_lint.py", "--strings", stage_src, "--voices", voices_path, "--report", rep_stage, expected=0)
        stage_findings = {(f["uid"], f["code"]) for f in self.load(rep_stage)["findings"]}
        self.assertNotIn(("1", "L_VOICE_FORBIDDEN"), stage_findings)
        self.assertNotIn(("1", "L_VOICE_HONORIFIC"), stage_findings)
        self.assertIn(("2", "L_VOICE_FORBIDDEN"), stage_findings)
        self.assertIn(("3", "L_VOICE_HONORIFIC"), stage_findings)

        # 3. L_TERM_DRIFT Pass C 降噪 + 最长 span 覆盖掩码 + 真漂移保真（科文 vs 柯文）
        drift_rows = [
            # 真漂移：Corvin 在 ch1 叫「科文」，ch2 叫「柯文」
            {"id": 10, "file": "ch1.json", "key": "c1", "original": "Ask Corvin about the map.", "translation": "去问科文地图的事。"},
            {"id": 11, "file": "ch1.json", "key": "c2", "original": "Tell Corvin to wait here.", "translation": "让科文在这儿等着。"},
            {"id": 12, "file": "ch2.json", "key": "c3", "original": "Send Corvin to the harbor.", "translation": "派柯文去港口。"},
            {"id": 13, "file": "ch2.json", "key": "c4", "original": "Thank Corvin for his help.", "translation": "替大家谢过柯文。"},
            # 假阳性 1：头衔/姓氏前缀 Lady Eleanor Vance vs Eleanor（ch1 埃莉诺·万斯夫人/万斯夫人 vs ch2 埃莉诺夫人/埃莉诺女士）
            {"id": 20, "file": "ch1.json", "key": "s1", "original": "Greet Lady Eleanor Vance politely.", "translation": "向万斯夫人礼貌致意。"},
            {"id": 21, "file": "ch1.json", "key": "s2", "original": "Escort Lady Eleanor Vance inside.", "translation": "护送万斯夫人进屋。"},
            {"id": 22, "file": "ch2.json", "key": "s3", "original": "Ask Lady Eleanor Vance for help.", "translation": "请埃莉诺夫人出手相助。"},
            {"id": 23, "file": "ch2.json", "key": "s4", "original": "Inform Lady Eleanor Vance tonight.", "translation": "今晚通知埃莉诺夫人。"},
            {"id": 24, "file": "ch1.json", "key": "s5", "original": "Tell Eleanor the storm passed.", "translation": "告诉埃莉诺暴风雨停了。"},
            {"id": 25, "file": "ch2.json", "key": "s6", "original": "Ask Eleanor about the letter.", "translation": "向埃莉诺打听那封信。"},
            # 假阳性 2：短词 Pa（译单字「爸」）与 Liam/Nora 共现，不得误报 Pa 漂移
            {"id": 30, "file": "ch1.json", "key": "p1", "original": "Tell Pa that Liam arrived.", "translation": "告诉爸，利亚姆已经到了。"},
            {"id": 31, "file": "ch1.json", "key": "p2", "original": "Ask Pa to meet Liam outside.", "translation": "叫爸去外面见利亚姆。"},
            {"id": 32, "file": "ch2.json", "key": "p3", "original": "Tell Pa that Nora returned.", "translation": "告诉爸，诺拉回来了。"},
            {"id": 33, "file": "ch2.json", "key": "p4", "original": "Ask Pa to help Nora today.", "translation": "叫爸今天帮帮诺拉。"},
            # 假阳性 3：中文虚字/动词粘连（找罗文/跟罗文 vs 罗文说/罗文道）
            {"id": 40, "file": "ch1.json", "key": "o1", "original": "Go find Rowan at noon.", "translation": "中午去跟罗文碰头。"},
            {"id": 41, "file": "ch1.json", "key": "o2", "original": "Always trust Rowan here.", "translation": "在这儿跟罗文走没错。"},
            {"id": 42, "file": "ch2.json", "key": "o3", "original": "Listen when Rowan speaks.", "translation": "罗文说话时留心听。"},
            {"id": 43, "file": "ch2.json", "key": "o4", "original": "Remember what Rowan warned.", "translation": "记住罗文说的警告。"},
            # 假阳性 4：短地名嵌套在官方长地名内（Official: Silver Bay Harbor；单独 Silver Bay 一致译「银湾」）
            {"id": 50, "file": "ch1.json", "key": "b1", "original": "Sail from Silver Bay Harbor.", "translation": "从银湾大港起航。"},
            {"id": 51, "file": "ch1.json", "key": "b2", "original": "Anchor at Silver Bay Harbor.", "translation": "在银湾大港抛锚。"},
            {"id": 52, "file": "ch2.json", "key": "b3", "original": "Fish in Silver Bay today.", "translation": "今天去银湾捕鱼。"},
            {"id": 53, "file": "ch2.json", "key": "b4", "original": "Cross Silver Bay at dawn.", "translation": "黎明横渡银湾。"},
        ]
        terms_path = self.save("official_terms.json", {
            "terms": [{"term": "Silver Bay Harbor", "translation": "银湾大港", "aliases": ["Silver Bay Harbor"]}],
        })
        drift_src = self.save("drift_v18.json", drift_rows)
        rep_drift = self.root / "rep_drift.json"
        self.run_cli("style_lint.py", "--strings", drift_src, "--terms", terms_path, "--report", rep_drift, expected=0)
        drift_findings = [f for f in self.load(rep_drift)["findings"] if f["code"] == "L_TERM_DRIFT"]
        drift_entities = {f["evidence"]["entity"] for f in drift_findings}
        self.assertIn("Corvin", drift_entities)
        self.assertNotIn("Eleanor Vance", drift_entities)
        self.assertNotIn("Lady Eleanor Vance", drift_entities)
        self.assertNotIn("Eleanor", drift_entities)
        self.assertNotIn("Pa", drift_entities)
        self.assertNotIn("Rowan", drift_entities)
        self.assertNotIn("Silver Bay", drift_entities)

        # 4. --worldview non-cn 文化穿越词检查（默认关闭，仅传 non-cn 开启，low 级别且不误伤通用成语/口语）
        wv_rows = [
            {"id": 1, "file": "f.json", "key": "w1", "original": "Speak of the devil.", "translation": "说曹操，曹操到。"},
            {"id": 2, "file": "f.json", "key": "w2", "original": "Like a mastermind.", "translation": "他自诩诸葛亮，却忘了阎王和孟婆的规矩。"},
            {"id": 3, "file": "f.json", "key": "w3", "original": "Heaven and legends.", "translation": "玉皇大帝、孙悟空、唐僧和如来都不是这里的神明。"},
            {"id": 4, "file": "f.json", "key": "w4", "original": "Poetic night.", "translation": "举头望明月，春风又绿江南岸。"},
            {"id": 5, "file": "f.json", "key": "w5", "original": "Idiom and rough talk.", "translation": "这步画龙点睛，老子才不是井底之蛙。"},
        ]
        wv_src = self.save("wv.json", wv_rows)
        rep_wv_default = self.root / "rep_wv_default.json"
        self.run_cli("style_lint.py", "--strings", wv_src, "--report", rep_wv_default, expected=0)
        self.assertFalse(any(f["code"] == "L_WORLDVIEW_ANACHRONISM" for f in self.load(rep_wv_default)["findings"]))

        rep_wv_on = self.root / "rep_wv_on.json"
        self.run_cli("style_lint.py", "--strings", wv_src, "--worldview", "non-cn", "--report", rep_wv_on, expected=0)
        wv_data = self.load(rep_wv_on)
        wv_hits = [f for f in wv_data["findings"] if f["code"] == "L_WORLDVIEW_ANACHRONISM"]
        self.assertEqual({f["uid"] for f in wv_hits}, {"1", "2", "3", "4"})
        self.assertTrue(all(f["severity"] == "low" for f in wv_hits))
        self.assertEqual(wv_data["options"]["worldview"], "non-cn")

    def test_qa_export_blocks_tampered_guide_and_partial_run(self):
        rows = [
            {"id": 1, "file": "ch1.json", "key": "k1", "original": "Hello world.", "translation": "你好，世界。", "stage": 1},
            {"id": 2, "file": "ch1.json", "key": "k2", "original": "Goodbye world.", "translation": "再见，世界。", "stage": 1},
        ]
        src = self.save("src.json", rows)
        guide = self.root / "guide.md"
        guide.write_text("# 指南\n原始规则。\n", encoding="utf-8")
        orig_stat = guide.stat()
        packs_dir = self.root / "packs"
        self.run_cli(
            "build_web_packs.py", "--strings", src, "--style-guide", guide,
            "--max-items", "1", "--out-dir", packs_dir, expected=0,
        )
        out_dir = self.root / "out"
        self.save("out/pack_001_out.json", {"1": "你好，世界。"})
        self.save("out/pack_002_out.json", {"2": "再见，世界。"})

        # 0. --strict-guide 漏传 --audit-guide 应由参数校验直接报错；指南干净时 --export-pz + --audit-guide 正路径通过
        self.run_cli(
            "qa_check.py", "--packs-dir", packs_dir, "--trans-dir", out_dir,
            "--strict-guide", "--report", self.root / "rep_bad_cli.json", expected=2,
        )
        export_ok = self.root / "export_ok"
        rep_ok = self.root / "rep_ok.json"
        self.run_cli(
            "qa_check.py", "--packs-dir", packs_dir, "--trans-dir", out_dir,
            "--audit-guide", guide, "--export-pz", export_ok, "--report", rep_ok, expected=0,
        )
        d_ok = self.load(rep_ok)
        self.assertEqual(d_ok["overall_gate"], "PASS")
        self.assertTrue(d_ok["guide_audit"]["ok"])
        self.assertEqual(len(d_ok["exported_pz_files"]), 1)
        self.assertTrue((export_ok / "ch1.json").is_file())

        # 1. 篡改指南后：不导出时（1A）保持返回 0 + 告警；加 --strict-guide 或 --export-pz 时阻断并返回 2
        guide.write_text("# 指南\n切包后被修改的规则。\n", encoding="utf-8")
        rep_warn = self.root / "rep_warn.json"
        self.run_cli(
            "qa_check.py", "--packs-dir", packs_dir, "--trans-dir", out_dir,
            "--audit-guide", guide, "--report", rep_warn, expected=0,
        )
        d_warn = self.load(rep_warn)
        self.assertEqual(d_warn["overall_gate"], "PASS")
        self.assertFalse(d_warn["guide_audit"]["ok"])

        rep_strict = self.root / "rep_strict.json"
        self.run_cli(
            "qa_check.py", "--packs-dir", packs_dir, "--trans-dir", out_dir,
            "--audit-guide", guide, "--strict-guide", "--report", rep_strict, expected=2,
        )
        self.assertEqual(self.load(rep_strict)["overall_gate"], "FAIL")

        # 空 trans-dir + --allow-partial + --strict-guide 不得因 loaded_packs 为空绕过指南审计
        empty_trans = self.root / "empty_trans"
        empty_trans.mkdir()
        rep_empty = self.root / "rep_empty.json"
        self.run_cli(
            "qa_check.py", "--packs-dir", packs_dir, "--trans-dir", empty_trans,
            "--allow-partial", "--audit-guide", guide, "--strict-guide", "--report", rep_empty, expected=2,
        )
        d_empty = self.load(rep_empty)
        self.assertEqual(d_empty["overall_gate"], "FAIL")
        self.assertFalse(d_empty["guide_audit"]["ok"])

        export_blocked = self.root / "export_blocked"
        rep_exp = self.root / "rep_exp.json"
        self.run_cli(
            "qa_check.py", "--packs-dir", packs_dir, "--trans-dir", out_dir,
            "--audit-guide", guide, "--export-pz", export_blocked, "--report", rep_exp, expected=2,
        )
        d_exp = self.load(rep_exp)
        self.assertEqual(d_exp["overall_gate"], "FAIL")
        self.assertEqual(d_exp["exported_pz_files"], [])
        self.assertTrue(any("指南盲测审计" in r for r in d_exp.get("export_blocked_reasons", [])))
        self.assertFalse(export_blocked.exists())

        # 2. 恢复指南内容与 mtime 后：局部检查（缺 pack_002）不导出可通过，带 --export-pz 必须阻断导出
        guide.write_text("# 指南\n原始规则。\n", encoding="utf-8")
        os.utime(guide, (orig_stat.st_atime, orig_stat.st_mtime))
        (out_dir / "pack_002_out.json").unlink()
        rep_part = self.root / "rep_part.json"
        self.run_cli(
            "qa_check.py", "--packs-dir", packs_dir, "--trans-dir", out_dir,
            "--audit-guide", guide, "--allow-partial", "--report", rep_part, expected=0,
        )
        d_part = self.load(rep_part)
        self.assertEqual(d_part["overall_gate"], "PASS")
        self.assertTrue(d_part["guide_audit"]["ok"])

        export_part = self.root / "export_part"
        rep_part_exp = self.root / "rep_part_exp.json"
        self.run_cli(
            "qa_check.py", "--packs-dir", packs_dir, "--trans-dir", out_dir,
            "--audit-guide", guide, "--allow-partial", "--export-pz", export_part,
            "--report", rep_part_exp, expected=2,
        )
        d_part_exp = self.load(rep_part_exp)
        self.assertEqual(d_part_exp["overall_gate"], "FAIL")
        self.assertEqual(d_part_exp["exported_pz_files"], [])
        self.assertTrue(any("局部检查" in r for r in d_part_exp.get("export_blocked_reasons", [])))
        self.assertFalse(export_part.exists())

    def test_pack_input_breakdown_context_warnings_omit_context_and_api_dry_run_total(self):
        html_ctx = (
            '<div style="font-family:system-ui,sans-serif;line-height:1.7">'
            '<strong>排版</strong><div>现译末行只剩单字，建议调整换行并附带大段重复上下文说明。'
            + ("重复背景上下文信息。" * 30)
            + "</div></div>"
        )
        rows = [
            {"id": 1, "file": "ch1.json", "key": "k1", "original": "Hello there.", "context": html_ctx, "stage": 0},
            {"id": 2, "file": "ch1.json", "key": "k2", "original": "Wait a moment.", "context": html_ctx, "stage": 0},
        ]
        src = self.save("ctx_src.json", rows)
        packs_dir = self.root / "ctx_packs"
        self.run_cli(
            "build_web_packs.py", "--strings", src, "--max-items", "1", "--out-dir", packs_dir, expected=0,
        )
        idx = self.load(packs_dir / "index.json")
        bd = idx["summary"]["input_breakdown"]
        expected_orig_chars = sum(len(r["original"]) for r in rows)
        expected_ctx_chars = sum(len(r["context"]) for r in rows)
        self.assertEqual(bd["original_chars"], expected_orig_chars)
        self.assertEqual(bd["context_chars"], expected_ctx_chars)
        self.assertGreater(bd["context_to_original_ratio"], 1.5)
        self.assertEqual(bd["html_context_items"], 2)
        warn_codes = {w["code"] for w in idx["summary"]["warnings"]}
        self.assertIn("W_CONTEXT_BLOAT", warn_codes)
        self.assertIn("W_CONTEXT_HTML", warn_codes)
        self.assertIn("font-family:system-ui", self.load(packs_dir / "pack_001.json")["prompt_gem_body"])

        # 多条合包时字符统计不受 \n 拼接影响
        packs_merged = self.root / "ctx_packs_merged"
        self.run_cli(
            "build_web_packs.py", "--strings", src, "--max-items", "10", "--out-dir", packs_merged, expected=0,
        )
        bd_merged = self.load(packs_merged / "index.json")["summary"]["input_breakdown"]
        self.assertEqual(bd_merged["original_chars"], expected_orig_chars)
        self.assertEqual(bd_merged["context_chars"], expected_ctx_chars)

        # --omit-context 剥离 context 后，不报 W_CONTEXT_BLOAT / W_CONTEXT_HTML
        clean_packs = self.root / "clean_packs"
        self.run_cli(
            "build_web_packs.py", "--strings", src, "--max-items", "1",
            "--omit-context", "--out-dir", clean_packs, expected=0,
        )
        idx_clean = self.load(clean_packs / "index.json")
        self.assertTrue(idx_clean.get("omit_context"))
        self.assertEqual(idx_clean["summary"]["input_breakdown"]["context_chars"], 0)
        self.assertEqual(idx_clean["summary"]["warnings"], [])
        self.assertNotIn("font-family:system-ui", self.load(clean_packs / "pack_001.json")["prompt_gem_body"])

        # run_mt_api.py --dry-run 打印跨包合计估算（含续跑跳过包精确扣减）
        api_dry_dir = self.root / "api_dry"
        dry = self.run_cli(
            "run_mt_api.py", "--packs-dir", clean_packs, "--out-dir", api_dry_dir,
            "--model", "test-model", "--dry-run", expected=0,
        )
        self.assertIn("dry-run total pending=2 skipped=0 estimated tokens:", dry.stdout)

        api_dry_dir.mkdir(parents=True, exist_ok=True)
        (api_dry_dir / "run_manifest.json").write_text(
            json.dumps({"packs": {"pack_001": {"mode": "translate", "status": "passed"}}}),
            encoding="utf-8",
        )
        dry_resume = self.run_cli(
            "run_mt_api.py", "--packs-dir", clean_packs, "--out-dir", api_dry_dir,
            "--model", "test-model", "--dry-run", expected=0,
        )
        self.assertIn("dry-run total pending=1 skipped=1 estimated tokens:", dry_resume.stdout)

    def test_audit_export_patch_pending_adjudication_and_render_script_compat(self) -> None:
        # 构造 4 条已译稿：1 条带保留末尾换行的 must_fix、1 条带剧烈缩句的 polish、
        # 1 条同时有空建议 must_fix + 非空 polish 冲突的 uid、1 条重复 uid 冲突
        rows = [
            {"id": 101, "file": "ch1.json", "key": "ch1:ev1:l1", "original": "Keep 5 shields ready.\n", "translation": "准备好5面盾牌。\n", "stage": 1},
            {"id": 102, "file": "ch1.json", "key": "ch1:ev1:l2", "original": "Walk slowly along the ridge until the morning mist clears from the valley.", "translation": "沿着山脊缓缓前行，直到清晨的薄雾从山谷间彻底散去为止。", "stage": 1},
            {"id": 103, "file": "ch1.json", "key": "ch1:ev1:l3", "original": "Chief Steward Anna arrives.", "translation": "首席内务官安娜到了。", "stage": 1},
            {"id": 104, "file": "ch1.json", "key": "ch1:ev1:l4", "original": "Hold the line.", "translation": "守住防线。", "stage": 1},
        ]
        src = self.save("audit_export_src.json", rows)
        packs_dir = self.root / "audit_export_packs"
        self.run_cli(
            "build_web_packs.py", "--strings", src, "--mode", "audit",
            "--max-items", "10", "--out-dir", packs_dir, expected=0,
        )
        audit_dir = self.root / "audit_export_out"
        audit_dir.mkdir(parents=True, exist_ok=True)
        audit_resp = {
            "pack_id": "pack_001",
            "checked_count": 4,
            "findings": [
                {"uid": "101", "severity": "must_fix", "category": "mistranslation", "issue": "译名笔误", "suggestion": "保持5面护盾就绪。\n"},
                {"uid": "102", "severity": "polish", "category": "tone", "issue": "过度精简示例", "suggestion": "沿山脊走到雾散。"},
                {"uid": "103", "severity": "must_fix", "category": "term", "issue": "安娜与另一角色撞名，待人裁定译名", "suggestion": ""},
                {"uid": "103", "severity": "polish", "category": "tone", "issue": "顺带润色（不得绕过同条 pending 溜进补丁）", "suggestion": "首席内务官安娜抵达了。"},
                {"uid": "104", "severity": "polish", "category": "tone", "issue": "建议一", "suggestion": "死守防线。"},
                {"uid": "104", "severity": "polish", "category": "tone", "issue": "建议二", "suggestion": "稳住防线。"},
            ],
        }
        (audit_dir / "pack_001_audit.json").write_text(json.dumps(audit_resp, ensure_ascii=False), encoding="utf-8")

        patch_out = self.root / "exported" / "audit_patch.json"
        res = self.run_cli(
            "qa_check.py", "--packs-dir", packs_dir, "--audit-dir", audit_dir,
            "--export-patch", patch_out, expected=0,
        )
        self.assertIn("待人裁建议", res.stdout)
        summary = self.load(audit_dir / "audit_summary.json")
        self.assertEqual(summary["pending_adjudication"], 1)
        self.assertEqual(summary["pending_must_fix"], 1)
        report_md = (audit_dir / "audit_report.md").read_text(encoding="utf-8")
        self.assertIn("待人裁建议", report_md)

        patch_data = self.load(patch_out)
        pending_data = self.load(patch_out.with_name("audit_patch_pending.json"))
        # 101 & 102 进入候选补丁；103(空建议 + 同条冲突 polish) 与 104(重复 uid 冲突×2) 全部分流到 pending
        self.assertEqual([p["uid"] for p in patch_data["patches"]], ["101", "102"])
        p101 = next(p for p in patch_data["patches"] if p["uid"] == "101")
        self.assertEqual(p101["new"], "保持5面护盾就绪。\n")
        self.assertEqual(p101["anomalies"], [])
        self.assertEqual(patch_data["flagged_anomaly_count"], 1)
        p102 = next(p for p in patch_data["patches"] if p["uid"] == "102")
        self.assertIn("shrink_ratio_low", p102["anomalies"])
        pending_reasons = {(p["uid"], p["pending_reason"]) for p in pending_data["pending"]}
        self.assertIn(("103", "empty_suggestion"), pending_reasons)
        self.assertIn(("103", "conflict_with_pending"), pending_reasons)
        self.assertIn(("104", "duplicate_uid_conflict"), pending_reasons)
        self.assertEqual(pending_data["pending_must_fix_count"], 1)

        # --patch-severity must_fix 仅导出 must_fix 候选
        must_out = self.root / "exported" / "must_only.json"
        self.run_cli(
            "qa_check.py", "--packs-dir", packs_dir, "--audit-dir", audit_dir,
            "--export-patch", must_out, "--patch-severity", "must_fix", expected=0,
        )
        self.assertEqual([p["uid"] for p in self.load(must_out)["patches"]], ["101"])

        # 验证导出的 patch JSON 可直接被 render_script.py apply --patch 无缝消费且保留末尾换行
        script_md = self.root / "script.md"
        self.run_cli(
            "render_script.py", "export", "--strings", src, "--out", script_md, expected=0,
        )
        v2_file = self.root / "v2_strings.json"
        self.run_cli(
            "render_script.py", "apply",
            "--patch", must_out,
            "--manifest", self.root / "script.manifest.json",
            "--target", src,
            "--out", v2_file,
            expected=0,
        )
        v2_rows = {str(r["id"]): r["translation"] for r in self.load(v2_file)}
        self.assertEqual(v2_rows["101"], "保持5面护盾就绪。\n")
        self.assertEqual(v2_rows["103"], "首席内务官安娜到了。")

        # --export-patch 不能用于 --trans-dir
        self.run_cli(
            "qa_check.py", "--packs-dir", packs_dir, "--trans-dir", audit_dir,
            "--report", self.root / "bad.json", "--export-patch", patch_out, expected=2,
        )

    def test_colon_group_explicit_term_tier_compact_prompt_and_longest_span_masking(self) -> None:
        terms = [
            {"id": 1, "term": "Calm", "translation": "宁静期", "tier": "context", "caseSensitive": True},
            {"id": 2, "term": "Royal Straight of 3", "translation": "三连皇家顺", "caseSensitive": False},
            {"id": 3, "term": "Straight of 3", "translation": "三连顺", "caseSensitive": False},
        ]
        # 冒号三段事件命名空间：evA 3 条 + evB 3 条，max_items=4 时整组保护不腰斩
        rows = [
            {"id": 1, "file": "story_a.json", "key": "ns:story_a:evA:l1", "stage": 1, "original": "Calm lane leads to Royal Straight of 3."},
            {"id": 2, "file": "story_a.json", "key": "ns:story_a:evA:l2", "stage": 1, "original": "Continue along the lane."},
            {"id": 3, "file": "story_a.json", "key": "ns:story_a:evA:l3", "stage": 1, "original": "Reach the door."},
            {"id": 4, "file": "story_a.json", "key": "ns:story_a:evB:l1", "stage": 1, "original": "Second scene starts."},
            {"id": 5, "file": "story_a.json", "key": "ns:story_a:evB:l2", "stage": 1, "original": "Check the card."},
            {"id": 6, "file": "story_a.json", "key": "ns:story_a:evB:l3", "stage": 1, "original": "Finish scene."},
        ]
        t_path = self.save("colon_terms.json", terms)
        s_path = self.save("colon_rows.json", rows)
        packs_dir = self.root / "colon_packs"
        res = self.run_cli(
            "build_web_packs.py", "--strings", s_path, "--terms", t_path,
            "--max-items", "4", "--out-dir", packs_dir, expected=0,
        )
        self.assertIn("事件分组命中 6/6 条", res.stdout)
        idx = self.load(packs_dir / "index.json")
        self.assertEqual(idx["summary"]["grouped_items"], 6)
        p1 = self.load(packs_dir / "pack_001.json")
        p2 = self.load(packs_dir / "pack_002.json")
        self.assertEqual([x["uid"] for x in p1["items"]], ["1", "2", "3"])
        self.assertEqual([x["uid"] for x in p2["items"]], ["4", "5", "6"])

        # 显式 tier="context" 生效（Calm 不会被归入 strict）
        by_term = {t["term"]: t for t in p1["matched_terms"]}
        self.assertEqual(by_term["Calm"]["tier"], "context")
        self.assertEqual(by_term["Royal Straight of 3"]["tier"], "strict")
        self.assertEqual(by_term["Straight of 3"]["tier"], "strict")

        # 单文件包：提示词头部声明所属文件，条目 JSON 内不再重复 "file" 字段，但 pack_001.json items 保留 "file"
        self.assertIn("所属文件：`story_a.json`", p1["prompt_gem_body"])
        self.assertNotIn('"file": "story_a.json"', p1["prompt_gem_body"])
        self.assertEqual(p1["items"][0]["file"], "story_a.json")

        # 最长 span 掩码：Royal Straight of 3 译作 三连皇家顺，不得再触发短子串 Straight of 3 的 W_TERM_MISSING，
        # 且 context 档 Calm 也不触发 W_TERM_MISSING
        rep = qc.check_pack(p1, {
            "1": "平静的小巷通向三连皇家顺。",
            "2": "沿着小巷继续走。",
            "3": "抵达门口。",
        })
        self.assertEqual(rep["gate"], "PASS")
        self.assertNotIn("W_TERM_MISSING", [w["code"] for w in rep["warnings"]])

        # 跨术语全局最长 span 回归：Term A 虽含超长全名别名 "Captain Jonathan Vance" 及短别名 "Vance"，
        # 在 "We arrived at Vance Manor." 中仍必须由更长的 Term B "Vance Manor" 胜出，不得被短别名遮蔽
        cross_pack = {
            "pack_id": "pack_cross",
            "matched_terms": [
                {"term": "Captain Jonathan Vance", "aliases": ["Captain Jonathan Vance", "Vance"], "translation": "凡斯上校", "tier": "strict", "caseSensitive": True},
                {"term": "Vance Manor", "aliases": ["Vance Manor"], "translation": "凡斯庄园", "tier": "strict", "caseSensitive": True},
            ],
            "items": [
                {"uid": "1", "key": "k1", "file": "c.json", "original": "We arrived at Vance Manor."},
            ],
        }
        rep_ok_cross = qc.check_pack(cross_pack, {"1": "我们抵达了凡斯庄园。"})
        self.assertEqual(rep_ok_cross["warnings"], [])
        rep_miss_cross = qc.check_pack(cross_pack, {"1": "我们抵达了那座庄园。"})
        self.assertEqual(
            [(w["code"], "Vance Manor" in w["detail"]) for w in rep_miss_cross["warnings"]],
            [("W_TERM_MISSING", True)],
        )

    def test_style_lint_30k_false_positive_guards_and_pass_c_shared_core(self) -> None:
        # 1. L_WORLDVIEW_ANACHRONISM 边界守卫 + L_TRANSLATIONESE 假阳性守卫 + L_NEGATION_MISMATCH 自然否定
        clean_rows = [
            {"id": 1, "file": "a.json", "key": "k1", "original": "Let's go.", "translation": "不如来逛一圈吧，比如来到这里看看。这个月老妈让我多休息。"},
            {"id": 2, "file": "a.json", "key": "k2", "original": "Parade march.", "translation": "阅兵进行曲录音进行到一半，植物开始进行光合作用。"},
            {"id": 3, "file": "a.json", "key": "k3", "original": "When I am governor.", "translation": "当然还早着呢——大概得等到你抱孙子的时候。我当上总督的时候再说。"},
            {"id": 4, "file": "a.json", "key": "k4", "original": "He won't relax until dawn.", "translation": "直到天亮他才放松下来，过去的一切已化为乌有。"},
            {"id": 5, "file": "a.json", "key": "k5", "original": "Like I said before, Sometimes I wonder.", "translation": "就像我之前说的，有时我会好奇。"},
            {"id": 6, "file": "b.json", "key": "k6", "original": "Like I told you, Sometimes I wait.", "translation": "正如我告诉过你的，有时我会等等。"},
            {"id": 7, "file": "a.json", "key": "k7", "original": "Like I care, Sometimes I laugh.", "translation": "我才不在乎，有时我会发笑。"},
            {"id": 8, "file": "b.json", "key": "k8", "original": "Like I knew, Sometimes I sigh.", "translation": "我早就知道，有时我会叹气。"},
            # Pass C 共享短核心译名（两文件均稳定译作 塔伦，但文件 A 同事件另共享更长短语「专业训练的精锐」不应触发假漂移）
            {"id": 9, "file": "a.json", "key": "k9", "original": "Taron guards the eastern gate.", "translation": "专业训练的精锐塔伦守在东门外。"},
            {"id": 10, "file": "a.json", "key": "k10", "original": "Taron inspects the eastern wall.", "translation": "专业训练的精锐塔伦巡查东墙。"},
            {"id": 11, "file": "b.json", "key": "k11", "original": "Taron greets the travelers.", "translation": "塔伦向旅人们致意。"},
            {"id": 12, "file": "b.json", "key": "k12", "original": "Taron hands over a lantern.", "translation": "塔伦递过一盏提灯。"},
        ]
        # 2. 确认真命中仍保留（月老庙、如来佛、真正机械当……的时候、真正弱动词进行扫描）
        real_hit_rows = [
            {"id": 21, "file": "c.json", "key": "k21", "original": "Old shrine.", "translation": "他跑去月老庙拜神，还念叨着如来。"},
            {"id": 22, "file": "c.json", "key": "k22", "original": "Scan when entering.", "translation": "当飞船进入大气层的时候，系统进行扫描。"},
        ]
        # 直接编程调用 lint_corpus（不含 pack_id 字段，顺带校验不报 KeyError）
        entries = [
            {"uid": str(r["id"]), "key": r["key"], "file": r["file"], "original": r["original"], "translation": r["translation"], "context": "", "speaker": ""}
            for r in (*clean_rows, *real_hit_rows)
        ]
        rep = sl.lint_corpus(entries, worldview="non-cn")
        by_uid_code = {(f["uid"], f["code"]) for f in rep["findings"]}
        # clean_rows 全部 0 命中（含 0 L_TERM_DRIFT 假漂移）
        for cid in range(1, 13):
            self.assertFalse(any(f["uid"] == str(cid) for f in rep["findings"]), msg=f"unexpected hit on uid {cid}: {rep['findings']}")
        self.assertFalse(any(f["code"] == "L_TERM_DRIFT" for f in rep["findings"]), msg=f"unexpected drift: {rep['findings']}")
        # real_hit_rows 精准命中
        self.assertIn(("21", "L_WORLDVIEW_ANACHRONISM"), by_uid_code)
        self.assertIn(("22", "L_TRANSLATIONESE"), by_uid_code)


    def test_p0_bracket_var_protection_invisible_char_and_login_land_pair(self) -> None:
        # 1. --ignore-bracket-labels 默认保护 [q:...] / [var:...] 短前缀冒号命名空间变量，同时仍豁免自然语言方括号提示
        pack = {
            "pack_id": "pack_p0",
            "matched_terms": [],
            "items": [
                {"uid": "1", "key": "k1", "file": "ui.json", "original": "Hello [q:Addressed as] and [var:rank]. [Equip to an Auxiliary slot.]"},
                {"uid": "2", "key": "k2", "file": "ui.json", "original": "[Note: Equip to an Auxiliary slot.]"},
                {"uid": "3", "key": "k3", "file": "ui.json", "original": "Plain line"},
                {"uid": "4", "key": "k4", "file": "ui.json", "original": "Custom [ns_tag] value"},
            ],
        }
        # 保留引擎变量、翻译自然语言方括号提示 -> PASS；uid 3 混入零宽字符 -> W_INVISIBLE_CHAR
        rep_ok = qc.check_pack(
            pack,
            {
                "1": "你好，[q:Addressed as]与[var:rank]。[装备到辅助栏位。]",
                "2": "[提示：装备到辅助栏位。]",
                "3": "普通\u200c文本\u200b行\u200d\ufeff",
                "4": "自定义 [标签] 值",
            },
            ignore_bracket_labels=True,
        )
        self.assertEqual(rep_ok["gate"], "PASS")
        inv_warns = [w for w in rep_ok["warnings"] if w["code"] == "W_INVISIBLE_CHAR"]
        self.assertEqual(len(inv_warns), 1)
        self.assertEqual(inv_warns[0]["uid"], "3")
        for cp in ("U+200B", "U+200C", "U+200D", "U+FEFF"):
            self.assertIn(cp, inv_warns[0]["detail"])

        # 误删或误译 [q:Addressed as] / [var:rank] 必须仍报 E_MARK_MISMATCH 硬 FAIL
        rep_bad = qc.check_pack(
            pack,
            {
                "1": "你好，称呼与[var:职级]。[装备到辅助栏位。]",
                "2": "[提示：装备到辅助栏位。]",
                "3": "普通文本行",
                "4": "自定义 [ns_tag] 值",
            },
            ignore_bracket_labels=True,
        )
        self.assertEqual(rep_bad["gate"], "FAIL")
        self.assertEqual({(e["uid"], e["code"]) for e in rep_bad["errors"]}, {("1", "E_MARK_MISMATCH")})

        # 自定义 --protect-bracket-regex 覆盖默认规则（保护 [ns_tag] 并允许按自定义策略控制）
        custom_re = re.compile(r"^\[ns_")
        rep_custom = qc.check_pack(
            pack,
            {
                "1": "你好，称呼与职级。[装备到辅助栏位。]",
                "2": "[提示：装备到辅助栏位。]",
                "3": "普通文本行",
                "4": "自定义 [标签] 值",
            },
            ignore_bracket_labels=True,
            protect_bracket_re=custom_re,
        )
        self.assertEqual(rep_custom["gate"], "FAIL")
        self.assertEqual({(e["uid"], e["code"]) for e in rep_custom["errors"]}, {("4", "E_MARK_MISMATCH")})

        # CLI 集成验证：--protect-bracket-regex 与 W_INVISIBLE_CHAR
        pdir = self.root / "p0_packs"
        tdir = self.root / "p0_trans"
        self.save("p0_packs/index.json", {"packs": [{"pack_id": "pack_001"}]})
        self.save("p0_packs/pack_001.json", {
            "pack_id": "pack_001",
            "matched_terms": [],
            "items": [
                {"uid": "1", "key": "k1", "file": "ui.json", "original": "[q:Title] [Equip item.]"},
            ],
        })
        self.save("p0_trans/pack_001_out.json", {"1": "[称谓] [装备物品。]"})
        rep_cli = self.root / "p0_rep.json"
        self.run_cli(
            "qa_check.py", "--packs-dir", pdir, "--trans-dir", tdir,
            "--ignore-bracket-labels", "--report", rep_cli, expected=2,
        )
        self.assertEqual(self.load(rep_cli)["overall_gate"], "FAIL")
        self.run_cli(
            "qa_check.py", "--packs-dir", pdir, "--trans-dir", tdir,
            "--ignore-bracket-labels", "--protect-bracket-regex", r"^\[custom:",
            "--report", rep_cli, expected=0,
        )
        self.assertEqual(self.load(rep_cli)["overall_gate"], "PASS")

        # 2. style_lint.py 移除 ("登录", "登陆") 无条件异体词冲突（账号登录与登岛剧情并存 0 误报）
        self.assertNotIn(("登录", "登陆"), sl.DEFAULT_VARIANT_PAIRS)
        entries = [
            {"uid": "1", "key": "ui_login", "file": "ui.json", "original": "Log in to your account.", "translation": "登录你的账号。", "context": "", "speaker": ""},
            {"uid": "2", "key": "ev_land", "file": "events.json", "original": "Go ashore at the cove.", "translation": "在小湾登陆。", "context": "", "speaker": ""},
        ]
        lint_rep = sl.lint_corpus(entries)
        self.assertFalse(any(f["code"] == "L_VARIANT_DRIFT" for f in lint_rep["findings"]))

    def test_p1_inspect_escaped_nl_pipe_group_tech_id_and_term_health(self) -> None:
        rows = [
            # 字面转义 \\n 原文：1 条丢失转义、1 条泄漏真实回车、1 条完好
            {"id": 1, "file": "story.json", "key": "events.json:||EV100||desc", "stage": 1, "original": "Line A\\nLine B", "translation": "甲行乙行"},
            {"id": 2, "file": "story.json", "key": "events.json:||EV100||branch", "stage": 1, "original": "Line C\\nLine D", "translation": "丙行\n丁行"},
            {"id": 3, "file": "story.json", "key": "events.json:||EV100||ok", "stage": 1, "original": "Line E\\nLine F", "translation": "戊行\\n己行"},
            # 混用 \\n 与真实 \n
            {"id": 4, "file": "story.json", "key": "events.json:||EV100||mix", "stage": 1, "original": "Alpha\\nBeta", "translation": "甲\\n乙\n丙"},
            # 内部技术 ID vs 正文照搬英文
            {"id": 5, "file": "tiles.json", "key": "tiles||Name", "stage": 1, "original": "TILE_HARBOR_01", "translation": "TILE_HARBOR_01"},
            {"id": 6, "file": "tiles.json", "key": "tiles||Name2", "stage": 1, "original": "TileHarborEast", "translation": "TileHarborEast"},
            {"id": 7, "file": "tiles.json", "key": "tiles||Name3", "stage": 1, "original": "ui/icons/anchor.png", "translation": "ui/icons/anchor.png"},
            {"id": 8, "file": "ui.json", "key": "ui_start", "stage": 1, "original": "Harbor", "translation": "Harbor"},
            # 真实英文术语命中
            {"id": 9, "file": "story.json", "key": "k9", "stage": 1, "original": "Reach Dawn Spire before dusk.", "translation": "黄昏前抵达黎明尖塔。"},
        ]
        terms = [
            {"id": 1, "term": "Dawn Spire", "translation": "黎明尖塔"},
            {"id": 2, "term": "Port，North", "translation": "北港"},
            {"id": 3, "term": "Ghost Term", "translation": "幽灵术语"},
        ]
        s_path = self.save("p1_inspect_s.json", {"results": rows})
        t_path = self.save("p1_inspect_t.json", {"results": terms})
        out_json = self.root / "p1_inspect.json"
        res = self.run_cli(
            "inspect_pz_snapshot.py",
            "--strings", s_path, "--terms", t_path,
            "--target-stages", "1", "--min-group-items", "3",
            "--json-out", out_json, expected=0,
        )
        data = self.load(out_json)
        st1 = data["global_stages"]["1"]
        self.assertEqual(st1["orig_has_escaped_nl"], 4)
        self.assertEqual(st1["lost_all_escaped_nl"], 2)
        self.assertEqual(st1["real_nl_leak"], 2)
        self.assertEqual(st1["mixed_nl"], 1)
        self.assertEqual(st1["same_as_orig"], 4)
        self.assertEqual(st1["same_as_orig_tech_id"], 3)
        self.assertEqual(st1["same_as_orig_text"], 1)
        self.assertEqual([g["group_id"] for g in data["candidate_groups"]], ["EV100"])

        th = data["term_health"]
        self.assertEqual(th["total_terms"], 3)
        self.assertEqual(th["fullwidth_punct_count"], 1)
        self.assertEqual(th["fullwidth_punct_terms"][0]["term"], "Port，North")
        self.assertEqual(th["zero_hit_count"], 2)
        self.assertEqual({x["term"] for x in th["zero_hit_terms"]}, {"Port，North", "Ghost Term"})
        self.assertIn("转义\\n全丢=2/4", res.stdout)
        self.assertIn("疑似ID=3", res.stdout)
        self.assertIn("术语表自检", res.stdout)

    def test_p1_qa_audit_consistency_cards_folding_csv_paired_tags_and_byte_limit(self) -> None:
        long_orig = "A very long passage describing harbor customs and lantern signals across the dark archipelago. " * 2
        long_old = "这是一段非常长的旧译文，用来测试审校报告对长条目自动折叠为 details 块的能力，避免单页报告无限拉长影响人工浏览体验。" * 2
        long_new = "这是一段更精炼的长译文建议，用来验证折叠块里仍保留完整可复制的原文、现译、建议与短理由。" * 2
        rows = [
            {"id": 1, "file": "ui.json", "key": "u1", "original": "Turn left.", "translation": "向右转。", "context": "最大 15 UTF-8 字节", "stage": 1},
            {"id": 2, "file": "ui.json", "key": "u2", "original": "Sister Port", "translation": "姊妹港", "context": "UTF-16LE byte limit: 8", "stage": 1},
            {"id": 3, "file": "events.json", "key": "e1", "original": long_orig, "translation": long_old, "context": "", "stage": 1},
            {"id": 4, "file": "events.json", "key": "e2", "original": "Signal flare", "translation": "<b>信号弹</b>", "context": "", "stage": 1},
        ]
        src = self.save("p1_qa_src.json", rows)
        packs_dir = self.root / "p1_qa_packs"
        self.run_cli("build_web_packs.py", "--strings", src, "--mode", "audit", "--max-items", "10", "--out-dir", packs_dir, expected=0)
        audit_dir = self.root / "p1_qa_audit"
        audit_dir.mkdir()
        by_file_findings = {
            "1": {"uid": "1", "severity": "must_fix", "category": "mistranslation", "issue": "方向译反", "suggestion": "向左转。这是一个明显超过十五字节的建议"},
            "2": {"uid": "2", "severity": "consistency", "category": "term", "issue": "统一称「姐妹港」", "suggestion": "姐妹港"},
            "3": {"uid": "3", "severity": "polish", "category": "tone", "issue": "长句去冗余", "suggestion": long_new},
        }
        for pmeta in self.load(packs_dir / "index.json")["packs"]:
            pid = pmeta["pack_id"]
            pack = self.load(packs_dir / f"{pid}.json")
            findings = [by_file_findings[str(it["uid"])] for it in pack["items"] if str(it["uid"]) in by_file_findings]
            (audit_dir / f"{pid}_audit.json").write_text(
                json.dumps({"pack_id": pid, "checked_count": len(pack["items"]), "findings": findings}, ensure_ascii=False),
                encoding="utf-8",
            )

        csv_out = self.root / "p1_audit.csv"
        patch_out = self.root / "p1_audit_patch.json"
        self.run_cli(
            "qa_check.py", "--packs-dir", packs_dir, "--audit-dir", audit_dir,
            "--split-by-file", "--export-csv", csv_out, "--export-patch", patch_out,
            "--context-byte-limit", "auto", "--allow-extra-paired-tags", "b",
            expected=0,
        )
        summary = self.load(audit_dir / "audit_summary.json")
        self.assertEqual((summary["must_fix"], summary["consistency"], summary["polish"]), (1, 1, 1))
        self.assertEqual(len(summary["split_files"]), 2)
        report_md = (audit_dir / "audit_report.md").read_text(encoding="utf-8")
        self.assertIn("术语与前后一致 1 项", report_md)
        self.assertIn("## 分文件审阅卡片", report_md)
        self.assertIn("cards/ui.json.md", report_md)
        self.assertIn("cards/events.json.md", report_md)

        ui_card = (audit_dir / "cards" / "ui.json.md").read_text(encoding="utf-8")
        self.assertIn("| 定位 | 原文 | 现译 | 建议改法 | 理由 |", ui_card)
        self.assertIn("术语与前后一致（consistency）", ui_card)
        ev_card = (audit_dir / "cards" / "events.json.md").read_text(encoding="utf-8")
        self.assertIn("<details><summary>", ev_card)

        # CSV 必须带 UTF-8 BOM 防 Windows Excel 乱码，且含原文与中文表头
        raw_csv = csv_out.read_bytes()
        self.assertTrue(raw_csv.startswith(b"\xef\xbb\xbf"))
        csv_text = raw_csv.decode("utf-8-sig")
        self.assertIn("级别,文件,UID,Key,包号,分类,原文,现译,建议改法,理由", csv_text)
        self.assertIn("consistency,ui.json,2,u2", csv_text)

        # 导出补丁应标记 uid 1 超 UTF-8 字节上限
        p1 = next(p for p in self.load(patch_out)["patches"] if p["uid"] == "1")
        self.assertIn("byte_limit_exceeded", p1["anomalies"])

        # check_pack 校验 --allow-extra-paired-tags 与 --context-byte-limit (auto/utf8/utf16le)
        qa_pack = {
            "pack_id": "pack_001",
            "matched_terms": [],
            "items": [
                {"uid": "a", "key": "k", "file": "f", "original": "Plain", "context": "字节上限: 10"},
                {"uid": "b", "key": "k", "file": "f", "original": "Plain", "context": "UTF-16LE上限: 8"},
                {"uid": "c", "key": "k", "file": "f", "original": "Plain", "context": ""},
                {"uid": "d", "key": "k", "file": "f", "original": "Plain", "context": ""},
            ],
        }
        rep_opts = qc.check_pack(
            qa_pack,
            {
                "a": "超长中文四个字",    # 7*3=21 > 10 UTF-8 bytes
                "b": "五个中文字符",      # 6*2=12 > 8 UTF-16LE bytes
                "c": "<b>成对粗体</b>",   # allowed paired <b> -> PASS
                "d": "<b>未闭合",         # unbalanced extra <b> -> FAIL
            },
            allow_extra_paired_tags=frozenset({"b"}),
            context_byte_limit="auto",
        )
        self.assertEqual(rep_opts["gate"], "FAIL")
        self.assertEqual(
            {(e["uid"], e["code"]) for e in rep_opts["errors"]},
            {("a", "E_BYTE_LIMIT_EXCEEDED"), ("b", "E_BYTE_LIMIT_EXCEEDED"), ("d", "E_MARK_MISMATCH")},
        )
        # 交叉验证：b 为 4 个汉字（UTF-8=12字节，UTF-16LE=8字节）在 utf16le 下刚好 PASS，在 utf8 下 FAIL
        only_b = {"pack_id": "p", "matched_terms": [], "items": [{"uid": "b", "key": "k", "file": "f", "original": "Ok", "context": "上限 8 字节"}]}
        self.assertEqual(qc.check_pack(only_b, {"b": "四个汉字"}, context_byte_limit="utf16le")["gate"], "PASS")
        self.assertEqual(qc.check_pack(only_b, {"b": "四个汉字"}, context_byte_limit="utf8")["gate"], "FAIL")
        # 倒序 </b><b> 不得被 allow_extra_paired_tags 放行
        only_rev = {"pack_id": "p", "matched_terms": [], "items": [{"uid": "r", "key": "k", "file": "f", "original": "Ok"}]}
        self.assertEqual(
            qc.check_pack(only_rev, {"r": "</b>倒序<b>"}, allow_extra_paired_tags=frozenset({"b"}))["gate"],
            "FAIL",
        )

    def test_p1_extract_style_samples_fallback_stage(self) -> None:
        rows = [
            {"id": 1, "file": "events.json", "key": "e1", "stage": 1, "original": "The harbor bell tolls at dusk.", "translation": "黄昏时分，港湾的钟声响起。"},
            {"id": 2, "file": "ui.json", "key": "u1", "stage": 2, "original": "Set sail", "translation": "启航"},
        ]
        src = self.save("low_stage.json", {"results": rows})
        out_md = self.root / "samples_fb.md"

        # 无 --fallback-stage 时应报错并给出清晰提示
        r_fail = subprocess.run(
            [sys.executable, str(TOOL_DIR / "extract_style_samples.py"), "--strings", str(src), "--out", str(out_md)],
            capture_output=True, text=True, encoding="utf-8", check=False,
        )
        self.assertNotEqual(r_fail.returncode, 0)
        self.assertIn("--fallback-stage 1", r_fail.stderr)

        # 显式 --fallback-stage 1 时成功生成并明确标注「现状采样（非已核准终稿）」
        r_ok = subprocess.run(
            [
                sys.executable, str(TOOL_DIR / "extract_style_samples.py"),
                "--strings", str(src), "--min-stage", "5", "--fallback-stage", "1",
                "--out", str(out_md),
            ],
            capture_output=True, text=True, encoding="utf-8", check=False,
        )
        self.assertEqual(r_ok.returncode, 0, msg=r_ok.stderr)
        md = out_md.read_text(encoding="utf-8")
        self.assertIn("现状采样（非已核准终稿）", md)
        self.assertIn("仅用于反推既有定译与漂移", md)
        meta = self.load(out_md.with_suffix(".meta.json"))
        self.assertTrue(meta["is_fallback_sample"])
        self.assertEqual(meta["requested_min_stage"], 5)
        self.assertEqual(meta["min_stage"], 1)
        self.assertEqual(meta["sample_count"], 2)

    def test_audit_hard_anomalies_pz_links_split_punct_and_api_rework(self) -> None:
        long_orig = "Harbor beacon guidance across the quiet strait after dusk for visiting ships. " * 2
        long_old = "黄昏过后，灯塔为驶入海峡的来访船只指引方向，提醒水手注意礁石与暗流位置。" * 2
        rows = [
            {"id": 901, "file": "ui.json", "key": "ui:btn:save", "original": "Save [q:Slot]", "translation": "保存 [q:Slot]", "context": "最大 12 UTF-8 字节", "stage": 1},
            {"id": 902, "file": "ui.json", "key": "ui:btn:load", "original": "Load\nGame", "translation": "读取\n游戏", "context": "", "stage": 1},
            {"id": 903, "file": "ui.json", "key": "ui:punct:note", "original": "Ready?", "translation": "准备好了?", "context": "", "stage": 1},
            {"id": 904, "file": "story.json", "key": "st:long:01", "original": long_orig, "translation": long_old, "context": "", "stage": 1},
        ]
        src = self.save("hard_audit_src.json", rows)
        packs_dir = self.root / "hard_audit_packs"
        self.run_cli("build_web_packs.py", "--strings", src, "--mode", "audit", "--max-items", "10", "--out-dir", packs_dir, expected=0)
        audit_dir = self.root / "hard_audit_out"
        audit_dir.mkdir()
        by_uid_findings = {
            # 空改 + 超字节上限（无 --export-patch 仍须全路径告警）
            "901": {"uid": "901", "severity": "must_fix", "category": "term", "issue": "误交空改", "suggestion": "保存 [q:Slot]"},
            # 破坏换行 + 引入零宽字符
            "902": {"uid": "902", "severity": "must_fix", "category": "format", "issue": "破坏换行且带零宽", "suggestion": "读取游戏\u200b"},
            # 纯标点（应分流至 *_punctuation.csv）
            "903": {"uid": "903", "severity": "polish", "category": "punctuation", "issue": "改全角问号", "suggestion": "准备好了？"},
            # 长条目 + 误插标签（测 <details> 链接 + 硬门禁）
            "904": {"uid": "904", "severity": "polish", "category": "tone", "issue": "误插标签", "suggestion": long_old + "<b>多</b>"},
        }
        for pmeta in self.load(packs_dir / "index.json")["packs"]:
            pid = pmeta["pack_id"]
            pack_obj = self.load(packs_dir / f"{pid}.json")
            findings = [by_uid_findings[str(it["uid"])] for it in pack_obj["items"] if str(it["uid"]) in by_uid_findings]
            (audit_dir / f"{pid}_audit.json").write_text(
                json.dumps({"pack_id": pid, "checked_count": len(pack_obj["items"]), "findings": findings}, ensure_ascii=False),
                encoding="utf-8",
            )

        csv_main = self.root / "hard_csv" / "review.csv"
        # 默认不加 --strict-audit-suggestions 返回 0，但顶部/行内/CSV 全路径透传硬门禁告警
        res_soft = self.run_cli(
            "qa_check.py", "--packs-dir", packs_dir, "--audit-dir", audit_dir,
            "--split-by-file", "--export-csv", csv_main, "--split-punctuation-csv",
            "--pz-project-id", "55555", "--context-byte-limit", "auto",
            expected=0,
        )
        self.assertIn("硬门禁告警", res_soft.stdout)
        summary = self.load(audit_dir / "audit_summary.json")
        self.assertEqual(summary["suggestion_hard_anomaly_count"], 3)
        self.assertEqual(
            summary["suggestion_hard_anomaly_by_code"],
            {
                "byte_limit_exceeded": 1,
                "invisible_char": 1,
                "mark_mismatch": 1,
                "newline_diff": 1,
                "noop_suggestion": 1,
            },
        )
        self.assertEqual(summary["main_csv_count"], 3)
        self.assertEqual(summary["punctuation_csv_count"], 1)

        report_md = (audit_dir / "audit_report.md").read_text(encoding="utf-8")
        self.assertIn("硬门禁告警", report_md)
        self.assertIn("| 硬异常 |", report_md)
        ui_card = (audit_dir / "cards" / "ui.json.md").read_text(encoding="utf-8")
        self.assertIn("硬门禁告警", ui_card)
        self.assertIn("`ui:btn:save` · `ui.json` · `901` · [PZ直达](https://paratranz.cn/projects/55555/strings?id=901)", ui_card)
        self.assertIn("**[硬门禁：noop_suggestion, byte_limit_exceeded]**", ui_card)
        self.assertIn("**[硬门禁：invisible_char, newline_diff]**", ui_card)

        story_card = (audit_dir / "cards" / "story.json.md").read_text(encoding="utf-8")
        self.assertIn("<details><summary>", story_card)
        self.assertIn("- **直达**：[PZ直达](https://paratranz.cn/projects/55555/strings?id=904)", story_card)
        self.assertIn("- **硬门禁提醒**：`mark_mismatch`", story_card)

        # 验证主 CSV 与纯标点分表（均含 UTF-8 BOM、硬门禁提醒、PZ直达链接）
        raw_main = csv_main.read_bytes()
        punct_csv = csv_main.with_name("review_punctuation.csv")
        raw_punct = punct_csv.read_bytes()
        self.assertTrue(raw_main.startswith(b"\xef\xbb\xbf"))
        self.assertTrue(raw_punct.startswith(b"\xef\xbb\xbf"))
        main_txt = raw_main.decode("utf-8-sig")
        punct_txt = raw_punct.decode("utf-8-sig")
        self.assertIn("硬门禁提醒,PZ直达链接", main_txt.splitlines()[0])
        self.assertIn("https://paratranz.cn/projects/55555/strings?id=901", main_txt)
        self.assertNotIn("ui:punct:note", main_txt)
        self.assertIn("ui:punct:note", punct_txt)
        self.assertIn("https://paratranz.cn/projects/55555/strings?id=903", punct_txt)

        # 加 --strict-audit-suggestions 必须返回退出码 2 硬拦截
        self.run_cli(
            "qa_check.py", "--packs-dir", packs_dir, "--audit-dir", audit_dir,
            "--strict-audit-suggestions", "--context-byte-limit", "auto",
            expected=2,
        )

        # 参数校验：--split-punctuation-csv 缺少 --export-csv、--pz-project-id <= 0
        self.run_cli("qa_check.py", "--packs-dir", packs_dir, "--audit-dir", audit_dir, "--split-punctuation-csv", expected=2)
        self.run_cli("qa_check.py", "--packs-dir", packs_dir, "--audit-dir", audit_dir, "--pz-project-id", "0", expected=2)

        # 独立校验 validate_audit_pack(check_suggestions=True)
        pack = next(
            self.load(packs_dir / f"{pm['pack_id']}.json")
            for pm in self.load(packs_dir / "index.json")["packs"]
            if any(str(it["uid"]) == "901" for it in self.load(packs_dir / f"{pm['pack_id']}.json")["items"])
        )
        bad_api_obj = {
            "checked_count": len(pack["items"]),
            "findings": [
                {"uid": "901", "severity": "must_fix", "category": "term", "issue": "空改", "suggestion": "保存 [q:Slot]"},
                {"uid": "901", "severity": "must_fix", "category": "format", "issue": "漏变量", "suggestion": "保存"},
            ],
        }
        # 默认向后兼容：不开启 check_suggestions 时只校 5 字段结构
        self.assertEqual(qc.validate_audit_pack(pack, bad_api_obj), [])
        codes = {e["code"] for e in qc.validate_audit_pack(pack, bad_api_obj, check_suggestions=True)}
        self.assertEqual(codes, {"E_AUDIT_NOOP", "E_AUDIT_MARK_MISMATCH"})

    def test_style_lint_func_stutter_and_allowlist(self) -> None:
        bad_rows = [
            ("s1", "这艘船的的舵坏了。"),
            ("s2", "他躲在在仓库后面。"),
            ("s3", "水手看着着远方。"),
            ("s4", "他们早就出发了了。"),
            ("s5", "大家全都都同意了。"),
            ("s6", "他把把钥匙塞进口袋。"),
            ("s7", "货箱被被海浪卷走。"),
            ("s8", "船长将将命令传达下去。"),
            ("s9", "那是是真的吗？"),
            ("s10", "在此此停下等待。"),
            ("s11", "这这里没有灯光。"),
            ("s12", "去那那里找补给。"),
            # 同一句前有合法「现在在」，后有真叠字「的的」 -> 仍须命中「的的」
            ("s13", "现在在这里，你的的灯灭了。"),
        ]
        good_rows = [
            ("g1", "你现在在港湾吗？"),
            ("g2", "这个问题存在在底层逻辑里。"),
            ("g3", "为了了解真相，他独自出发。"),
            ("g4", "我简直受不了了！"),
            ("g5", "实现这个目的的方法很多。"),
            ("g6", "这是实实在在的进步。"),
            ("g7", "但是是谁打开了闸门？"),
            ("g8", "结果总是是出人意料的。"),
            ("g9", "连首都都被封锁了。"),
            ("g10", "火把把夜空照亮。"),
            ("g11", "因此此处非常危险。"),
            ("g12", "他一直执着着寻找旧信。"),
            ("g13", "他除了了解情况外没动任何东西。"),
            ("g14", "大将将印信交给副官。"),
            ("g15", "棉被被雨水打湿了。"),
            # 被标签隔开不误报
            ("g16", "我的<b>的</b>测试"),
        ]
        entries = [
            {"uid": uid, "key": uid, "file": "demo.json", "original": "Test line.", "translation": zh, "context": "", "speaker": ""}
            for uid, zh in (*bad_rows, *good_rows)
        ]
        rep = sl.lint_corpus(entries)
        stutter_hits = [f for f in rep["findings"] if f["code"] == "L_FUNC_STUTTER"]
        self.assertEqual({f["uid"] for f in stutter_hits}, {uid for uid, _ in bad_rows})
        self.assertTrue(all(f["severity"] == "medium" for f in stutter_hits))
        self.assertEqual(sl.evaluate_gate(rep, "none"), "PASS")
        self.assertEqual(sl.evaluate_gate(rep, "medium"), "FAIL")

    def test_e38c869_p1_p2_review_fixes(self) -> None:
        # ---- P1-1: qa_check.py Markdown 表格管道符转义（含 ||<id>|| Key 与含 | 文件名，不破坏 <details>）----
        long_orig = "A long description spanning over one hundred and twenty characters so that it folds into a details block cleanly without table pipes. " * 2
        long_old = "一段超过一百字的长译文用于验证折叠块渲染不会错误引入反斜杠转义管道符，保持非表格场景干净可读。" * 2
        p1_rows = [
            {"id": 1001, "file": "part|one.json", "key": "events.json:||100234||Name", "original": "Harbor|Gate", "translation": "港门", "stage": 1},
            {"id": 1002, "file": "part|one.json", "key": "events.json:||100234||LongDesc", "original": long_orig, "translation": long_old, "stage": 1},
        ]
        p1_src = self.save("p1_pipe_src.json", p1_rows)
        p1_packs = self.root / "p1_pipe_packs"
        self.run_cli("build_web_packs.py", "--strings", p1_src, "--mode", "audit", "--max-items", "10", "--out-dir", p1_packs, expected=0)
        p1_audit = self.root / "p1_pipe_audit"
        p1_audit.mkdir()
        (p1_audit / "pack_001_audit.json").write_text(
            json.dumps({
                "pack_id": "pack_001",
                "checked_count": 2,
                "findings": [
                    {"uid": "1001", "severity": "must_fix", "category": "term", "issue": "统一为港湾之门", "suggestion": "港湾之门"},
                    {"uid": "1002", "severity": "polish", "category": "tone", "issue": "精简长句", "suggestion": long_old + "补充。"},
                ],
            }, ensure_ascii=False),
            encoding="utf-8",
        )
        # 先验证非拆分报告的短条目表格行严格有 6 个未转义 |，且 <details> 保留原始 ||<id>||
        self.run_cli("qa_check.py", "--packs-dir", p1_packs, "--audit-dir", p1_audit, expected=0)
        report_flat = (p1_audit / "audit_report.md").read_text(encoding="utf-8")
        short_row = next(line for line in report_flat.splitlines() if "100234" in line and line.startswith("|"))
        unescaped_pipes = re.findall(r"(?<!\\)\|", short_row)
        self.assertEqual(len(unescaped_pipes), 6, msg=f"broken table row: {short_row}")
        self.assertIn(r"events.json:\|\|100234\|\|Name", short_row)
        self.assertIn(r"part\|one.json", short_row)
        details_line = next(line for line in report_flat.splitlines() if line.startswith("<details><summary>"))
        self.assertIn("events.json:||100234||LongDesc", details_line)
        self.assertNotIn(r"\|\|", details_line)

        # 再验证 --split-by-file 索引表含 | 文件名不破表（7 列表格严格 8 个未转义 |），并验证 P2-3 陈旧 cards/*.md 清理
        cards_dir = p1_audit / "cards"
        cards_dir.mkdir(exist_ok=True)
        stale_card = cards_dir / "stale_old.md"
        keep_non_md = cards_dir / "keep_notes.txt"
        stale_card.write_text("# stale\n", encoding="utf-8")
        keep_non_md.write_text("keep me\n", encoding="utf-8")
        self.run_cli("qa_check.py", "--packs-dir", p1_packs, "--audit-dir", p1_audit, "--split-by-file", expected=0)
        self.assertFalse(stale_card.exists())
        self.assertTrue(keep_non_md.is_file())
        self.assertTrue((cards_dir / "part_one.json.md").is_file())
        idx_report = (p1_audit / "audit_report.md").read_text(encoding="utf-8")
        idx_row = next(line for line in idx_report.splitlines() if "part_one.json.md" in line)
        self.assertEqual(len(re.findall(r"(?<!\\)\|", idx_row)), 8, msg=f"broken index row: {idx_row}")
        self.assertIn(r"`part\|one.json`", idx_row)
        # 零发现重跑时，旧的 part_one.json.md 也会被清理，但非 .md 文件保持不动
        (p1_audit / "pack_001_audit.json").write_text(
            json.dumps({"pack_id": "pack_001", "checked_count": 2, "findings": []}, ensure_ascii=False),
            encoding="utf-8",
        )
        self.run_cli("qa_check.py", "--packs-dir", p1_packs, "--audit-dir", p1_audit, "--split-by-file", expected=0)
        self.assertFalse((cards_dir / "part_one.json.md").exists())
        self.assertTrue(keep_non_md.is_file())

        # ---- P1-2: parse_context_byte_limit() 中文/英文上限全识别 + 纯长度描述必须拒绝 ----
        positive_byte_cases = [
            ("最大字节数: 146", (146, "utf8")),
            ("限制字节数：146", (146, "utf8")),
            ("字节数上限: 146", (146, "utf8")),
            ("UTF-8 最大字节数: 146", (146, "utf8")),
            ("max_bytes=146", (146, "utf8")),
            ("max_bytes: 146", (146, "utf8")),
            ("最大 146 UTF-8 字节", (146, "utf8")),
            ("UTF-16LE byte limit: 8", (8, "utf16le")),
            ("字节上限: 10", (10, "utf8")),
            ("UTF-16LE上限: 8", (8, "utf16le")),
            ("上限 8 字节", (8, "utf8")),
            ("UTF-16LE 最大字节数：16", (16, "utf16le")),
            ("字节数 <= 146", (146, "utf8")),
            ("max_bytes <= 146", (146, "utf8")),
            ("字节上限 <= 10", (10, "utf8")),
            ("UTF-16LE limit <= 8", (8, "utf16le")),
            ("UTF-8 max_bytes<=146", (146, "utf8")),
            ("上限 <= 8 字节", (8, "utf8")),
        ]
        for ctx, expected_spec in positive_byte_cases:
            with self.subTest(byte_limit_pos=ctx):
                self.assertEqual(qc.parse_context_byte_limit(ctx, "auto"), expected_spec)

        negative_byte_cases = [
            "字节长度: 120",
            "原文长度: 120 bytes",
            "当前字节数: 120",
            "UTF-8 字节长度: 120",
            "bytes: 120",
            "byte_length: 120",
        ]
        for ctx in negative_byte_cases:
            with self.subTest(byte_limit_neg=ctx):
                self.assertIsNone(qc.parse_context_byte_limit(ctx, "auto"))

        # ---- P1-3: relax_extra_paired_tags() 跨标签交叉嵌套必须拦截，正常嵌套正常 PASS ----
        nest_pack = {
            "pack_id": "pack_nest",
            "matched_terms": [],
            "items": [
                {"uid": "cross_i", "key": "k1", "file": "f", "original": "<i>alpha</i> beta"},
                {"uid": "cross_color", "key": "k2", "file": "f", "original": "<color=#ff0000>alpha</color> beta"},
                {"uid": "cross_xml", "key": "k3", "file": "f", "original": "&lt;i&gt;alpha&lt;/i&gt; beta"},
                {"uid": "ok_outer", "key": "k4", "file": "f", "original": "<i>alpha</i> beta"},
                {"uid": "ok_inner", "key": "k5", "file": "f", "original": "<i>alpha</i> beta"},
                {"uid": "ok_plain", "key": "k6", "file": "f", "original": "alpha"},
                {"uid": "ok_br", "key": "k7", "file": "f", "original": "Line 1<br>Line 2"},
                {"uid": "ok_xml", "key": "k8", "file": "f", "original": "&lt;i&gt;alpha&lt;/i&gt; beta"},
            ],
        }
        rep_nest = qc.check_pack(
            nest_pack,
            {
                "cross_i": "<b><i>甲</b>乙</i>",
                "cross_color": "<b><color=#ff0000>甲</b>乙</color>",
                "cross_xml": "&lt;b&gt;&lt;i&gt;甲&lt;/b&gt;乙&lt;/i&gt;",
                "ok_outer": "<b><i>甲</i></b>乙",
                "ok_inner": "<i><b>甲</b></i>乙",
                "ok_plain": "<b>甲</b>",
                "ok_br": "<b>第一行<br>第二行</b>",
                "ok_xml": "&lt;b&gt;&lt;i&gt;甲&lt;/i&gt;&lt;/b&gt;乙",
            },
            allow_extra_paired_tags=frozenset({"b"}),
        )
        self.assertEqual(rep_nest["gate"], "FAIL")
        self.assertEqual(
            {(e["uid"], e["code"]) for e in rep_nest["errors"]},
            {
                ("cross_i", "E_MARK_MISMATCH"),
                ("cross_color", "E_MARK_MISMATCH"),
                ("cross_xml", "E_MARK_MISMATCH"),
            },
        )

        # ---- P1-4 & P2-1: inspect_pz_snapshot.py 单行原文真实回车泄漏 + CJK 源术语不误报全角标点 ----
        insp_rows = [
            {"id": 1, "file": "a.json", "key": "k1", "stage": 1, "original": "Single line prompt.", "translation": "第一行\n第二行"},
            {"id": 2, "file": "a.json", "key": "k2", "stage": 1, "original": "Line A\\nLine B", "translation": "甲\n乙"},
            {"id": 3, "file": "a.json", "key": "k3", "stage": 1, "original": "Line 1\nLine 2", "translation": "一\n二"},
            {"id": 4, "file": "a.json", "key": "k4", "stage": 1, "original": "魔法。と（仮）とHP（仮）", "translation": "魔法和暂定"},
        ]
        insp_terms = [
            {"id": 1, "term": "（仮）", "translation": "暂定"},
            {"id": 2, "term": "魔法。", "translation": "魔法"},
            {"id": 3, "term": "HP（仮）", "translation": "生命值（暂定）"},
            {"id": 4, "term": "アタック（小）", "translation": "轻击"},
            {"id": 5, "term": "Port，North", "translation": "北港"},
        ]
        insp_s = self.save("p1_insp_s.json", {"results": insp_rows})
        insp_t = self.save("p1_insp_t.json", {"results": insp_terms})
        insp_out = self.root / "p1_insp_out.json"
        res_insp = self.run_cli(
            "inspect_pz_snapshot.py", "--strings", insp_s, "--terms", insp_t,
            "--target-stages", "1", "--json-out", insp_out, expected=0,
        )
        insp_data = self.load(insp_out)
        # id=1（单行原文）与 id=2（含 \\n 原文）均须计入 real_nl_leak；id=3（原文已有真实 \n）不计
        self.assertEqual(insp_data["global_stages"]["1"]["real_nl_leak"], 2)
        self.assertIn("真实回车泄漏=2", res_insp.stdout)
        # 仅英文源术语 Port，North 命中全角标点告警，日文/CJK 源术语全部 0 误报
        th = insp_data["term_health"]
        self.assertEqual(th["fullwidth_punct_count"], 1)
        self.assertEqual([x["term"] for x in th["fullwidth_punct_terms"]], ["Port，North"])

        # ---- P1-5: build_web_packs.py ||<id>|| 分组 + audit 提示词纳入 consistency + qa_check --patch-severity ----
        pipe_grp_rows = [
            {"id": 1, "file": "ev.json", "key": "events.json:||EV900||title", "stage": 1, "original": "Event A title", "translation": "事件甲标题"},
            {"id": 2, "file": "ev.json", "key": "events.json:||EV900||body", "stage": 1, "original": "Event A body", "translation": "事件甲正文"},
            {"id": 3, "file": "ev.json", "key": "events.json:||EV900||choice", "stage": 1, "original": "Event A choice", "translation": "事件甲选项"},
            {"id": 4, "file": "ev.json", "key": "events.json:||EV901||title", "stage": 1, "original": "Event B title", "translation": "事件乙标题"},
            {"id": 5, "file": "ev.json", "key": "events.json:||EV901||body", "stage": 1, "original": "Event B body", "translation": "事件乙正文"},
            {"id": 6, "file": "ev.json", "key": "events.json:||EV901||choice", "stage": 1, "original": "Event B choice", "translation": "事件乙选项"},
        ]
        pg_src = self.save("pipe_grp_src.json", pipe_grp_rows)
        pg_packs = self.root / "pipe_grp_packs"
        self.run_cli(
            "build_web_packs.py", "--strings", pg_src, "--mode", "audit",
            "--max-items", "4", "--out-dir", pg_packs, expected=0,
        )
        pg_idx = self.load(pg_packs / "index.json")
        self.assertEqual(pg_idx["summary"]["grouped_items"], 6)
        pg_p1 = self.load(pg_packs / "pack_001.json")
        pg_p2 = self.load(pg_packs / "pack_002.json")
        self.assertEqual([x["uid"] for x in pg_p1["items"]], ["1", "2", "3"])
        self.assertEqual([x["uid"] for x in pg_p2["items"]], ["4", "5", "6"])
        # audit 提示词包含可选第 3 档 consistency 且保留 must_fix / polish
        for marker in ("must_fix", "consistency", "术语与前后一致", "polish"):
            self.assertIn(marker, pg_p1["prompt_gem_body"])

        # qa_check.py --patch-severity 支持 all / must_fix / must_fix_and_consistency
        sev_audit = self.root / "sev_audit"
        sev_audit.mkdir()
        (sev_audit / "pack_001_audit.json").write_text(
            json.dumps({
                "pack_id": "pack_001",
                "checked_count": 3,
                "findings": [
                    {"uid": "1", "severity": "must_fix", "category": "mistranslation", "issue": "必改", "suggestion": "甲标题改"},
                    {"uid": "2", "severity": "consistency", "category": "term", "issue": "一致", "suggestion": "甲正文改"},
                    {"uid": "3", "severity": "polish", "category": "tone", "issue": "润色", "suggestion": "甲选项改"},
                ],
            }, ensure_ascii=False),
            encoding="utf-8",
        )
        (sev_audit / "pack_002_audit.json").write_text(
            json.dumps({"pack_id": "pack_002", "checked_count": 3, "findings": []}, ensure_ascii=False),
            encoding="utf-8",
        )
        for sev_flag, expected_uids in (
            ("all", ["1", "2", "3"]),
            ("must_fix_and_consistency", ["1", "2"]),
            ("must_fix", ["1"]),
        ):
            out_p = self.root / f"patch_{sev_flag}.json"
            self.run_cli(
                "qa_check.py", "--packs-dir", pg_packs, "--audit-dir", sev_audit,
                "--export-patch", out_p, "--patch-severity", sev_flag, expected=0,
            )
            self.assertEqual([p["uid"] for p in self.load(out_p)["patches"]], expected_uids)

        # ---- P2-2: qa_check.py --audit-dir 透传 --ignore-bracket-labels 与 --protect-bracket-regex ----
        br_rows = [
            {"id": 1, "file": "ui.json", "key": "u1", "stage": 1, "original": "[Start Task] Go [q:Slot]", "translation": "旧译"},
            {"id": 2, "file": "ui.json", "key": "u2", "stage": 1, "original": "[ns:hero] [Locked]", "translation": "旧译二"},
        ]
        br_src = self.save("p2_br_src.json", br_rows)
        br_packs = self.root / "p2_br_packs"
        self.run_cli("build_web_packs.py", "--strings", br_src, "--mode", "audit", "--max-items", "10", "--out-dir", br_packs, expected=0)
        br_audit = self.root / "p2_br_audit"
        br_audit.mkdir()
        (br_audit / "pack_001_audit.json").write_text(
            json.dumps({
                "pack_id": "pack_001",
                "checked_count": 2,
                "findings": [
                    {"uid": "1", "severity": "must_fix", "category": "mistranslation", "issue": "补译方括号标签", "suggestion": "[开始任务] 出发 [q:Slot]"},
                    {"uid": "2", "severity": "must_fix", "category": "mistranslation", "issue": "误译自定义命名空间", "suggestion": "[英雄] [已锁定]"},
                ],
            }, ensure_ascii=False),
            encoding="utf-8",
        )
        # 不传 --ignore-bracket-labels 时两条均被标 mark_mismatch
        patch_strict = self.root / "p2_br_strict.json"
        self.run_cli(
            "qa_check.py", "--packs-dir", br_packs, "--audit-dir", br_audit,
            "--export-patch", patch_strict, expected=0,
        )
        strict_anoms = {p["uid"]: p["anomalies"] for p in self.load(patch_strict)["patches"]}
        self.assertIn("mark_mismatch", strict_anoms["1"])
        self.assertIn("mark_mismatch", strict_anoms["2"])

        # 透传 --ignore-bracket-labels + 自定义 --protect-bracket-regex "^\[ns:"：
        # uid 1 合法翻译 [Start Task] 且保留 [q:Slot] -> 无 mark_mismatch；uid 2 破坏 [ns:hero] -> 仍标 mark_mismatch
        patch_relaxed = self.root / "p2_br_relaxed.json"
        self.run_cli(
            "qa_check.py", "--packs-dir", br_packs, "--audit-dir", br_audit,
            "--ignore-bracket-labels", "--protect-bracket-regex", r"^\[ns:",
            "--export-patch", patch_relaxed, expected=0,
        )
        relaxed_anoms = {p["uid"]: p["anomalies"] for p in self.load(patch_relaxed)["patches"]}
        self.assertNotIn("mark_mismatch", relaxed_anoms["1"])
        self.assertIn("mark_mismatch", relaxed_anoms["2"])

    def test_global_audit_api_constraints_whitespace_suggestion_br_and_stutter_allowlist(self) -> None:
        # ---- 1. run_mt_api.py --mode audit 透传 --ignore-bracket-labels / --protect-bracket-regex /
        #        --allow-extra-paired-tags / --context-byte-limit，并拦截 E_AUDIT_INVISIBLE_CHAR 与 E_AUDIT_BYTE_LIMIT ----
        api_rows = [
            {
                "id": 1, "file": "ui.json", "key": "u1", "stage": 1,
                "original": "[Start Task] Go [q:Slot]", "translation": "旧译一 [q:Slot]",
                "context": "最大 28 UTF-8 字节",
            },
            {
                "id": 2, "file": "ui.json", "key": "u2", "stage": 1,
                "original": "[ns:hero] Plain", "translation": "[ns:hero] 旧译二",
                "context": "",
            },
        ]
        api_src = self.save("ga_api_src.json", api_rows)
        api_packs = self.root / "ga_api_packs"
        self.run_cli(
            "build_web_packs.py", "--strings", api_src, "--mode", "audit",
            "--max-items", "10", "--out-dir", api_packs, expected=0,
        )

        # 未开 --ignore-bracket-labels 时 [Start Task] -> [开始任务] 会触发 E_AUDIT_MARK_MISMATCH 返修；
        # 开启 --ignore-bracket-labels + --allow-extra-paired-tags b + --context-byte-limit auto 后：
        # 第 1 次回复含零宽字符 + 超字节上限 -> 触发 E_AUDIT_INVISIBLE_CHAR & E_AUDIT_BYTE_LIMIT 返修；
        # 第 2 次回复合法翻译方括号标签、保留 [q:Slot]、加合法成对 <b> 且未超字节上限 -> PASS 且最终 aggregate_audit 0 硬异常
        api_out = self.root / "ga_api_out"
        bad_reply = json.dumps({
            "checked_count": 2,
            "findings": [
                {"uid": "1", "severity": "must_fix", "category": "term", "issue": "含零宽且超长", "suggestion": "[开始任务] 出发\u200b 这是一段明显超过二十八字节的译文 [q:Slot]"},
                {"uid": "2", "severity": "must_fix", "category": "format", "issue": "误译命名空间", "suggestion": "[英雄] <b>新译</b>"},
            ],
        }, ensure_ascii=False)
        good_reply = json.dumps({
            "checked_count": 2,
            "findings": [
                {"uid": "1", "severity": "must_fix", "category": "term", "issue": "补译方括号标签", "suggestion": "[开始任务] 走 [q:Slot]"},
                {"uid": "2", "severity": "polish", "category": "tone", "issue": "加粗强调", "suggestion": "[ns:hero] <b>普通</b>"},
            ],
        }, ensure_ascii=False)

        responses = iter([
            {"choices": [{"message": {"content": bad_reply}}], "usage": {"prompt_tokens": 10, "completion_tokens": 5}},
            {"choices": [{"message": {"content": good_reply}}], "usage": {"prompt_tokens": 12, "completion_tokens": 6}},
        ])
        requests_seen: list[bytes] = []

        def fake_transport(req):
            requests_seen.append(req.data)
            return next(responses)

        old_key = os.environ.get("MT_API_KEY")
        os.environ["MT_API_KEY"] = "offline-test-key"
        try:
            rc = api.main([
                "--packs-dir", str(api_packs), "--out-dir", str(api_out),
                "--ignore-bracket-labels",
                "--protect-bracket-regex", r"^\[(?:q|ns):",
                "--allow-extra-paired-tags", "b",
                "--context-byte-limit", "auto",
                "--execute",
            ], transport=fake_transport, sleep_fn=lambda _: None)
        finally:
            if old_key is None:
                os.environ.pop("MT_API_KEY", None)
            else:
                os.environ["MT_API_KEY"] = old_key

        self.assertEqual(rc, 0)
        self.assertEqual(len(requests_seen), 2)
        retry_prompt = requests_seen[1].decode("utf-8")
        self.assertIn("E_AUDIT_INVISIBLE_CHAR", retry_prompt)
        self.assertIn("E_AUDIT_BYTE_LIMIT", retry_prompt)
        self.assertIn("E_AUDIT_MARK_MISMATCH", retry_prompt)
        summary_api = self.load(api_out / "audit_summary.json")
        self.assertEqual(summary_api["passed_packs"], 1)
        self.assertEqual(summary_api["suggestion_hard_anomaly_count"], 0)

        # run_mt_api.py 翻译模式同样透传 --ignore-bracket-labels / --allow-extra-paired-tags / --context-byte-limit
        tr_packs = self.root / "ga_tr_packs"
        self.run_cli(
            "build_web_packs.py", "--strings", api_src, "--mode", "translate",
            "--max-items", "10", "--out-dir", tr_packs, expected=0,
        )
        tr_out = self.root / "ga_tr_out"
        tr_reply = json.dumps({"1": "[开始任务] 走 [q:Slot]", "2": "[ns:hero] <b>普通</b>"}, ensure_ascii=False)
        os.environ["MT_API_KEY"] = "offline-test-key"
        try:
            rc_tr = api.main([
                "--packs-dir", str(tr_packs), "--out-dir", str(tr_out),
                "--ignore-bracket-labels",
                "--protect-bracket-regex", r"^\[(?:q|ns):",
                "--allow-extra-paired-tags", "b",
                "--context-byte-limit", "auto",
                "--execute",
            ], transport=lambda _r: {"choices": [{"message": {"content": tr_reply}}], "usage": {}}, sleep_fn=lambda _: None)
        finally:
            if old_key is None:
                os.environ.pop("MT_API_KEY", None)
            else:
                os.environ["MT_API_KEY"] = old_key
        self.assertEqual(rc_tr, 0)
        self.assertEqual(self.load(tr_out / "run_manifest.json")["packs"]["pack_001"]["status"], "passed")

        # 独立单测 validate_audit_pack：<br> 与 &lt;br&gt; 混用判 E_AUDIT_MARK_MISMATCH，纯丢 <br> 在汇总标 newline_diff
        br_pack = {
            "pack_id": "pack_br",
            "items": [
                {"uid": "b1", "key": "kb1", "file": "f.json", "original": "Line 1&lt;br&gt;Line 2", "existing_translation": "第一行&lt;br&gt;第二行"},
                {"uid": "b2", "key": "kb2", "file": "f.json", "original": "Line 1<br>Line 2", "existing_translation": "第一行<br>第二行"},
            ],
        }
        br_errs = qc.validate_audit_pack(
            br_pack,
            {
                "checked_count": 2,
                "findings": [
                    {"uid": "b1", "severity": "polish", "category": "format", "issue": "误反转义", "suggestion": "第一行<br>第二行"},
                ],
            },
            check_suggestions=True,
        )
        self.assertEqual([e["code"] for e in br_errs], ["E_AUDIT_MARK_MISMATCH"])
        br_anoms = qc._compute_audit_suggestion_anomalies("Line 1<br>Line 2", "第一行<br>第二行", "第一行第二行")
        self.assertIn("newline_diff", br_anoms)

        # ---- 2. qa_check.py 纯空白 suggestion: "   " 在 Markdown 表格、长条目折叠与 CSV 统一渲染「待人裁（未提供替换译文）」----
        long_orig = "A long narration passage with over one hundred twenty characters to trigger details folding in the audit report output cleanly. " * 2
        long_old = "一段超过一百字的长译文用于验证纯空白建议在折叠块里也会正确渲染为待人裁提示，而不是空白格。" * 2
        ws_rows = [
            {"id": 11, "file": "ui.json", "key": "k11", "stage": 1, "original": "Short line", "translation": "短句现译"},
            {"id": 12, "file": "ui.json", "key": "k12", "stage": 1, "original": long_orig, "translation": long_old},
        ]
        ws_src = self.save("ga_ws_src.json", ws_rows)
        ws_packs = self.root / "ga_ws_packs"
        self.run_cli("build_web_packs.py", "--strings", ws_src, "--mode", "audit", "--max-items", "10", "--out-dir", ws_packs, expected=0)
        ws_audit = self.root / "ga_ws_audit"
        ws_audit.mkdir()
        (ws_audit / "pack_001_audit.json").write_text(
            json.dumps({
                "pack_id": "pack_001",
                "checked_count": 2,
                "findings": [
                    {"uid": "11", "severity": "must_fix", "category": "term", "issue": "待主校定译", "suggestion": "   \n\n\n\n  "},
                    {"uid": "12", "severity": "polish", "category": "tone", "issue": "长段待裁", "suggestion": "   "},
                ],
            }, ensure_ascii=False),
            encoding="utf-8",
        )
        ws_csv = self.root / "ga_ws.csv"
        ws_patch = self.root / "ga_ws_patch.json"
        self.run_cli(
            "qa_check.py", "--packs-dir", ws_packs, "--audit-dir", ws_audit,
            "--export-csv", ws_csv, "--export-patch", ws_patch, expected=0,
        )
        ws_summary = self.load(ws_audit / "audit_summary.json")
        self.assertEqual(ws_summary["pending_adjudication"], 2)
        self.assertEqual(ws_summary["pending_must_fix"], 1)
        ws_md = (ws_audit / "audit_report.md").read_text(encoding="utf-8")
        # uid=11 虽含多换行空白但属于待人裁，必须落在短表格行中并显示待人裁文案，不能渲染成空白格
        short_row = next(line for line in ws_md.splitlines() if "`11`" in line and line.startswith("|"))
        self.assertIn("待人裁（未提供替换译文）", short_row)
        self.assertIn("- **建议**：待人裁（未提供替换译文）", ws_md)
        ws_csv_rows = list(csv.reader(ws_csv.read_text(encoding="utf-8-sig").splitlines()))
        self.assertEqual(len(ws_csv_rows), 3)
        self.assertEqual(ws_csv_rows[1][8], "待人裁（未提供替换译文）")
        self.assertEqual(ws_csv_rows[2][8], "待人裁（未提供替换译文）")
        self.assertEqual(len(self.load(ws_patch.with_name("ga_ws_patch_pending.json"))["pending"]), 2)

        # ---- 3. style_lint.py L_FUNC_STUTTER 新增高频合法白名单 0 误报，真实叠字仍精准命中 ----
        legit_new = [
            ("n1", "这的的确确是他的亲笔信。"),
            ("n2", "是是是，我马上就去办。"),
            ("n3", "山谷里的植被被大火烧光了。"),
            ("n4", "这件事绝不能草草了了。"),
            ("n5", "我对古代历法不甚了了。"),
            ("n6", "正所谓小时了了，大未必佳。"),
            ("n7", "那位老战将将令旗递给副官。"),
        ]
        real_bad = [
            ("b1", "这的的确确是的的错字。"),
            ("b2", "那是是真的吗？"),
            ("b3", "山坡草被被风吹歪了。"),
            ("b4", "他们早就草草出发了了。"),
        ]
        st_entries = [
            {"uid": uid, "key": uid, "file": "demo.json", "original": "Test line.", "translation": zh, "context": "", "speaker": ""}
            for uid, zh in (*legit_new, *real_bad)
        ]
        st_rep = sl.lint_corpus(st_entries)
        st_uids = {f["uid"] for f in st_rep["findings"] if f["code"] == "L_FUNC_STUTTER"}
        self.assertEqual(st_uids, {"b1", "b2", "b3", "b4"})


if __name__ == "__main__":
    unittest.main(verbosity=2)
