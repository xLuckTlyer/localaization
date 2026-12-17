#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""AI/MT 协作套件纯离线单元测试（Python 标准库 unittest，零外部依赖）。"""

from __future__ import annotations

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
import run_mt_api as api  # noqa: E402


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
                    sys.executable,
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
                    sys.executable,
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
                    sys.executable,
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
                    sys.executable,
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
                    sys.executable, str(TOOL_DIR / "inspect_pz_snapshot.py"),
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
                    sys.executable, str(TOOL_DIR / "extract_style_samples.py"),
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
                    sys.executable, str(TOOL_DIR / "build_web_packs.py"),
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
                    sys.executable, str(TOOL_DIR / "qa_check.py"),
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
                    sys.executable, str(TOOL_DIR / "qa_check.py"),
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
        result = subprocess.run([sys.executable, TOOL_DIR / script, *args], capture_output=True)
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
            [sys.executable, TOOL_DIR / "build_web_packs.py", "--strings", limited_src, "--mode", "audit",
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
                report = qc.check_pack(pack, {"1": text}, ignore_cjk_space=False)
                self.assertEqual(report["gate"], "PASS")
                self.assertEqual([w["code"] for w in report["warnings"]], [cases[text]] if text in cases else [])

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
                           "W_ELLIPSIS_STYLE", "W_DASH_HALF", "W_ASCII_PUNCT_IN_ZH", "W_CJK_EXTRA_SPACE",
                           "optIgnoreCjkSpace", r"```([A-Za-z0-9_-]*)\s*([\s\S]*?)```"):
                self.assertIn(marker, script)
            self.assertNotIn("const auditFields", script)
            self.assertEqual(script.count("("), script.count(")"))
            self.assertTrue(script.strip().endswith("})();"))
            return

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
  save({
    pack_id: 'pack_001', checked_count: 1,
    findings: [{uid: '1', severity: 'polish', category: 'tone', issue: '略生硬', suggestion: '你好'}]
  });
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


if __name__ == "__main__":
    unittest.main(verbosity=2)
