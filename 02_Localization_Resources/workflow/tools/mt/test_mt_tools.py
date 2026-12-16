#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""AI/MT 协作套件纯离线单元测试（Python 标准库 unittest，零外部依赖）。"""

from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

TOOL_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(TOOL_DIR))

import build_web_packs as bwp  # noqa: E402
import extract_style_samples as ess  # noqa: E402
import inspect_pz_snapshot as ips  # noqa: E402
import qa_check as qc  # noqa: E402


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
                    "original": f"The caravan marches across ridge {i} while /outriders/ scout ahead.",
                    "translation": f"商队翻越第 {i} 道山脊，/前哨/在前方侦察。",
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
                    "term": "wayinn",
                    "variants": ["wayinns"],
                    "translation": "/旅驿/",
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
                {"id": 101, "key": "events_evAAA1_title", "file": "events_batch.json", "stage": 1, "original": "Return to the /wayinn/", "translation": "返回客栈"},
                {"id": 102, "key": "events_evAAA1_steps_s1_description", "file": "events_batch.json", "stage": 1, "original": "We scout the road, leave /wayinn/, and meet your /scout/.\n\nPrepare for %price% and <<Image:Map>>.", "translation": "我们侦察道路，离开/wayinn/去见/斥候/。准备%price%和<<Image:Map>>。"},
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

            # 术语分级：wayinn（6字母小写斜杠专词）与 Scout 为 A 档 strict；UI 词 turn 在叙事文件中被过滤
            by_term = {t["term"]: t for t in p1["matched_terms"]}
            self.assertIn("wayinn", by_term)
            self.assertEqual(by_term["wayinn"]["tier"], "strict")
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
                    "term": "wayinn",
                    "translation": "/旅驿/",
                    "translation_options": ["/旅驿/", "旅驿"],
                    "slash_wrapped": True,
                    "aliases": ["wayinn", "wayinns"],
                    "caseSensitive": False,
                    "tier": "strict",
                },
                {
                    "term": "Salt Wastes",
                    "translation": "盐碱荒原",
                    "translation_options": ["盐碱荒原"],
                    "slash_wrapped": False,
                    "aliases": ["Salt Wastes"],
                    "caseSensitive": False,
                    "tier": "strict",
                },
            ],
            "items": [
                {
                    "uid": "1",
                    "key": "k1",
                    "file": "events.json",
                    "original": "Return to /wayinn/.",
                },
                {
                    "uid": "2",
                    "key": "k2",
                    "file": "events.json",
                    "original": "Leave /wayinn/ and reach /wayinn/.\n\n*Desert Heat*: %baseheat% <<Image:Icon>>",
                },
                {
                    "uid": "3",
                    "key": "k3",
                    "file": "events.json",
                    "original": "'Cross the Salt Wastes, yes, the Salt Wastes!'",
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
        # 1: 残留英文 /wayinn/ + 缺硬术语 /旅驿/
        # 2: 2 处 /wayinn/ 只加了 1 处斜杠 + 丢光换行 + 漏 *强调* + 篡改 %baseheat% + 破损 <<Image:Icon>>
        # 3: 2 处 Salt Wastes 1 对 1 错 + 英文半角直双引号
        # 4: HTML 属性带引号（合法！不应误报 W_PUNCT_STYLE）
        bad_trans = {
            "1": "返回/wayinn/。",
            "2": "离开/旅驿/后回到旅驿。沙漠热浪：%baseheat <Image:Icon>",
            "3": '"穿越盐碱荒原，没错，盐荒地！"',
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
            "1": "返回/旅驿/。",
            "2": "离开/旅驿/后回到/旅驿/。\n\n*沙漠热浪*：%baseheat% <<Image:Icon>>",
            "3": "“穿越盐碱荒原，没错，盐碱荒原！”",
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
                {"id": 1000001, "key": "events_goldA1_steps_s1_description", "file": "events_release.json", "stage": 9, "original": "The /wayinn/ stands quiet at dusk.\n\n'Keep watch,' the captain says.", "translation": "黄昏时分，/旅驿/一片寂静。\n\n“保持警戒，”队长说。"},
                {"id": 1000002, "key": "events_goldA1_steps_s1_choices_0_description", "file": "events_release.json", "stage": 9, "original": "Enter the /wayinn/.", "translation": "进入/旅驿/。"},
                {"id": 2000001, "key": "events_draftB1_title", "file": "events_batch.json", "stage": 1, "original": "Troubles at the /wayinn/", "translation": "客栈风波"},
                {"id": 2000002, "key": "events_draftB1_steps_s1_description", "file": "events_batch.json", "stage": 1, "original": "A guard blocks your path.\n\n'Leave now,' he growls.", "translation": '一名卫兵拦住去路。"立刻离开，"他低吼道。'},
                {"id": 2000003, "key": "events_draftB1_steps_s1_choices_0_description", "file": "events_batch.json", "stage": 1, "original": "Return to the /wayinn/.", "translation": "返回/wayinn/。"},
            ]
            s2_rows = [
                {"id": 3000001, "key": "events_humanC1_steps_s1_description", "file": "events_batch.json", "stage": 3, "original": "Line one.\n\nLine two.", "translation": "第一段。\n\n第二段。"},
            ]
            terms = [
                {"id": 1, "term": "wayinn", "variants": [], "translation": "/旅驿/", "pos": "noun", "caseSensitive": False, "note": ""},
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
            guide_path.write_text("# 指南\n依据样本 1000001，保留段落空行与 /旅驿/。\n", encoding="utf-8")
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
                    "2000001": "/旅驿/风波",
                    "2000002": "一名卫兵拦住去路。\n\n“立刻离开，”他低吼道。",
                    "2000003": "返回/旅驿/。",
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
            guide_path.write_text("# 指南\n偷偷加了一条来自样本外 9999999 的规则。\n", encoding="utf-8")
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


if __name__ == "__main__":
    unittest.main(verbosity=2)
