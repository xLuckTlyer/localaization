#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Ren'Py 嵌入式扫描、源码回填与打包闸门的离线 CLI 回归测试。"""

from __future__ import annotations

import ast
import json
import subprocess
import sys
import tempfile
import unittest
from collections import Counter
from pathlib import Path

TOOLS = Path(__file__).resolve().parent
SCAN = "rpy_embedded_scan.py"
PATCH = "rpy_source_patcher.py"
GATE = "rpy_patch_gate.py"
BILINGUAL = "build_bilingual_tl.py"
SAFE, RISK, SKIP = "SAFE_DISPLAY", "RISK_LOGIC_KEY", "SKIP_CODE"


def put(path, text):
    path.parent.mkdir(parents=True, exist_ok=True)
    # 不经过文本模式换行转换，尤其是 Windows 下的 CRCRLF 样例。
    path.write_bytes(text.encode("utf-8"))
    return path


def dump(path, obj):
    return put(path, json.dumps(obj, ensure_ascii=False))


def load(path):
    return json.loads(path.read_text(encoding="utf-8"))


def strings(*pairs, lang="zh"):
    def literal(s):
        return json.dumps(s, ensure_ascii=False)

    return f"translate {lang} strings:\n" + "".join(
        f"    old {literal(old)}\n    new {literal(new)}\n" for old, new in pairs
    )


class RenPyCLI(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.game = self.root / "game"
        self.stage = self.root / "stage"
        self.pos = self.root / "positions.json"
        self.pz = self.root / "pz.json"
        self.decisions = self.root / "decisions.json"
        self.report = self.root / "report.json"

    def cli(self, script, *args, exit_code=0):
        if self.report.exists():
            self.report.unlink()
        result = subprocess.run(
            [sys.executable, "-B", "-X", "utf8", str(TOOLS / script), *map(str, args)],
            cwd=self.root, capture_output=True, encoding="utf-8", timeout=20,
        )
        self.assertEqual(result.returncode, exit_code, f"{result.args}\n{result.stdout}\n{result.stderr}")

    def scan(self, *args):
        self.cli(SCAN, "--game-dir", self.game, "--out-positions", self.pos,
                 "--out-pz", self.pz, "--report", self.report, *args)
        data = load(self.pos)
        self.assertEqual(data["schema_version"], 1)
        self.assertEqual(Path(data["game_dir"]).resolve(), self.game.resolve())
        self.assertIn("**/sample.rpy", data["exclude_globs"])
        items = data["items"]
        self.assertEqual(len({item["id"] for item in items}), len(items))
        counts = Counter(item["risk"] for item in items)
        self.assertEqual(set(counts) - {SAFE, RISK, SKIP}, set())
        summary = data["summary"]
        self.assertEqual(load(self.report), summary)
        self.assertEqual(summary["total"], len(items))
        for risk in (SAFE, RISK, SKIP):
            self.assertEqual(summary[risk], counts[risk])
        self.assertEqual(summary["covered_by_tl"], sum(i["covered_by_tl"] for i in items))
        return items

    def patch(self, translations, *args, exit_code=0):
        if isinstance(translations, (dict, list)):
            translations = dump(self.root / "input.json", translations)
        self.cli(PATCH, "--game-dir", self.game, "--positions", self.pos,
                 "--translations", translations, "--report", self.report, *args, exit_code=exit_code)
        report = load(self.report)
        self.assertEqual(report["error_count"], len(report["errors"]))
        self.assertEqual(bool(report["errors"]), exit_code != 0, report)
        return report

    def apply(self, translations, *args, exit_code=0):
        return self.patch(translations, "--apply", "--out-dir", self.stage, *args, exit_code=exit_code)

    def gate(self, *args, exit_code=0):
        self.cli(GATE, "--stage", self.stage, "--report", self.report, *args, exit_code=exit_code)
        report = load(self.report)
        for level in ("error", "warning"):
            issues = report[level + "s"]
            self.assertEqual(report[level + "_count"], len(issues))
            for issue in issues:
                self.assertTrue({"code", "file", "line", "message"} <= issue.keys())
                self.assertTrue(issue["message"])
        return report

    def test_lexical_spans_prefixes_and_multiline_color(self):
        cases = [
            ("r", '"', r"Raw \n text", r"Raw \n text"),
            ("u", "'", r"It\'s fine", "It's fine"),
            ("b", '"', "Byte text", "Byte text"),
            ("f", "'", "Format text", "Format text"),
            ("fr", '"', r"Mixed \t text", r"Mixed \t text"),
            ("rb", "'", r"More \n text", r"More \n text"),
            ("", '"', r'Escaped \"quote\" and \\ slash', 'Escaped "quote" and \\ slash'),
            ("", "'''", "First\nsecond", "First\nsecond"),
            ("", '"""', "{color=\n#f6d6bd}Bright sky{/color}", "{color=\n#f6d6bd}Bright sky{/color}"),
            ("", '"', "After color", "After color"),
        ]
        text = '# 中文注释 $ hidden = "Ignore this"\n'
        expected = {}
        for index, (prefix, quote, body, value) in enumerate(cases):
            name = f"caption_{index}"
            head = f"$ {name} = "
            token = prefix + quote + body + quote
            start = len((text + head).encode("utf-8"))
            expected[name] = (value, prefix, quote, text.count("\n") + 1, len(head) + 1,
                              start, start + len(token.encode("utf-8")))
            text += head + token + '  # "Ignore too"\n'
        put(self.game / "lines.rpy", text)
        items = self.scan()
        self.assertCountEqual([i["var_name"] for i in items], expected.keys())
        for item in items:
            self.assertEqual(tuple(item[k] for k in ("original", "prefix", "quote", "line", "col",
                                                     "start_offset", "end_offset")), expected[item["var_name"]])

    def test_constructs_exclusions_tl_decoding_and_pz(self):
        source = (
            '$ prompt = "Choose a door"\n'
            'default hint = "Open the box"\n'
            'define title = "Read the note"\n'
            'init python:\n'
            '    label_text = "Enter the hall"\n'
            '    options = {"internal_key": "Take a seat"}\n'
            '    labels = ["Left side", "Right side"]\n'
            '    pair = ("Go back", "Stay here")\n'
            '    renpy.notify("Saved successfully")\n'
            '    roll = renpy.random.choice(["First option", "Second option"])\n'
            'screen actions():\n'
            '    text "Click here"\n'
            '    textbutton "Continue now" action Return()\n'
            '    tooltip "More details"\n'
            '$ covered = \'Read "this" note\'\n'
            '$ mood = "angry"\n'
            'if mood == "angry":\n    pass\n'
        )
        noise = ["art/card.png", "bell.ogg", "ui.ttf", "intro.rpy", "[pcname]", "...", "", "snake_case", "{w}"]
        source += "".join(f'$ code_{n} = "{value}"\n' for n, value in enumerate(noise))
        put(self.game / "ui/actions.rpy", source)
        tl = self.game / "tl/zh"
        put(tl / "notes.rpy", strings(('Read "this" note', "读这张纸条")))
        for path in ("sample.rpy", "ui/sample.rpy", "extra/omit.rpy", "bad.rpy", "tl/zh/code.rpy", "cache.rpyc"):
            put(self.game / path, '$ unrelated = "Hidden text"\nif prompt == "Choose a door":\n    pass\n')
        args = ("--tl-dir", tl, "--exclude-glob", "extra/*.rpy", "--exclude-glob", "bad.rpy")
        items = self.scan(*args)
        self.assertTrue({"bad.rpy", "extra/*.rpy"} <= set(load(self.pos)["exclude_globs"]))
        self.assertEqual({i["file"] for i in items}, {"ui/actions.rpy"})
        self.assertEqual([i["original"] for i in items if i["covered_by_tl"]], ['Read "this" note'])
        self.assertEqual([i["original"] for i in items if i["risk"] == RISK], ["angry"])
        visible = {"Choose a door", "Open the box", "Read the note", "Enter the hall", "Take a seat",
                   "Left side", "Right side", "Go back", "Stay here", "Saved successfully", "First option",
                   "Second option", "Click here", "Continue now", "More details"}
        self.assertEqual({i["original"] for i in items if i["risk"] == SAFE and not i["covered_by_tl"]}, visible)
        self.assertCountEqual([i["original"] for i in items if i["risk"] == SKIP], noise)
        by_id = {i["id"]: i for i in items}
        for item in items:
            self.assertTrue(item["construct"])
            self.assertIn("var_name", item)
            if item["original"] in noise:
                self.assertEqual(item["risk"], SKIP)
        for name, value in (("prompt", "Choose a door"), ("hint", "Open the box"),
                            ("title", "Read the note"), ("label_text", "Enter the hall")):
            self.assertEqual([i["var_name"] for i in items if i["original"] == value], [name])
        self.assertCountEqual([row["original"] for row in load(self.pz)], visible)
        self.scan(*args, "--include-risky-in-pz")
        rows = load(self.pz)
        self.assertCountEqual([row["original"] for row in rows], visible | {"angry"})
        for row in rows:
            item = by_id[row["key"]]
            self.assertEqual((row["original"], row["translation"]), (item["original"], ""))
            for fragment in (f"{item['file']}:{item['line']}", item["construct"], "var=", f"risk={item['risk']}"):
                self.assertIn(fragment, row["context"])
            if item["var_name"]:
                self.assertIn(f"var={item['var_name']}", row["context"])
            if item["risk"] == RISK:
                self.assertRegex(row["context"].split(RISK)[-1], r"\b1\b")

    def test_cross_file_variable_literal_audit_and_precise_sites(self):
        put(self.game / "values.rpy", '$ mood = "angry"\n$ status = "Clear skies"\n$ title = "Read more"\n')
        lines = [
            'if mood == "angry": pass', 'if mood != "other": pass',
            'if mood in ["angry", "sad"]: pass', 'if other not in ("angry", "idle"): pass',
            'if mood is marker: pass', 'if mood.startswith("angry"): pass',
            'if other.endswith("angry"): pass', '$ x = table["angry"]', '$ y = table.get(mood)',
            'if other == "Clear skies": pass', 'if other == "angry": pass',
            '# if title == "Read more": pass', 'python:', '    match mood:', '        case "angry": pass',
        ]
        code = put(self.game / "logic/checks.rpy", "\n".join(lines) + "\n").read_bytes()
        items = {i["var_name"]: i for i in self.scan()}
        self.assertEqual((items["title"]["risk"], items["title"]["compare_sites"]), (SAFE, []))
        self.assertEqual(items["status"]["risk"], RISK)
        self.assertEqual([(s["line"], s["via"]) for s in items["status"]["compare_sites"]], [(10, "literal")])
        self.assertEqual(items["mood"]["risk"], RISK)
        sites = items["mood"]["compare_sites"]
        for s in sites:
            self.assertEqual(s["file"], "logic/checks.rpy")
            self.assertTrue(s["snippet"].strip())
            self.assertGreaterEqual(s["ordinal"], 0)
            for lit in s["literals"]:
                raw = code[lit["start_offset"]:lit["end_offset"]].decode("utf-8")
                self.assertEqual(raw, lit["prefix"] + lit["quote"] + lit["original"] + lit["quote"])
                self.assertEqual(lines[lit["line"] - 1].index(raw) + 1, lit["col"])
        expected = [
            (1, "==", "both"), (2, "!=", "variable"), (3, "in", "both"),
            (4, "not in", "literal"), (5, "is", "variable"), (6, ".startswith", "both"),
            (7, ".endswith", "literal"), (8, "[]", "literal"), (9, ".get", "variable"),
            (11, "==", "literal"), (15, "match", "both"),
        ]
        self.assertCountEqual([(s["line"], s["op"], s["via"]) for s in sites], expected)
        by_line = {s["line"]: s for s in sites}
        for line, site in by_line.items():
            self.assertIn(lines[line - 1].strip(), site["snippet"])
        self.assertEqual(by_line[11]["ordinal"], 2)
        self.assertEqual([lit["original"] for lit in by_line[3]["literals"]], ["angry", "sad"])

    def test_dry_run_apply_isolation_and_multi_file_glob(self):
        original = '$ a = "Open door"\n$ b = "Close door"\n$ c = "Leave room"\n'
        src = put(self.game / "main.rpy", original)
        put(self.game / "other.rpy", '$ keep = "No changes"\n')
        ids = {i["var_name"]: i["id"] for i in self.scan()}
        one = dump(self.root / "one.json", {ids["a"]: "开门"})
        dump(self.root / "parts/b.json", [{"key": ids["b"], "original": "Close door", "translation": "关门"}])
        dump(self.root / "parts/c.json", {ids["c"]: "离开"})
        before = set(self.root.rglob("*")) - {self.report}
        base = ("--game-dir", self.game, "--positions", self.pos, "--translations", one)
        self.cli(PATCH, *base)
        self.assertEqual(set(self.root.rglob("*")), before)
        self.patch(one, "--dry-run", "--out-dir", self.stage)
        self.assertFalse(self.stage.exists())
        self.assertEqual(src.read_bytes(), original.encode("utf-8"))
        self.patch(one, "--apply", "--out-dir", self.game, exit_code=1)
        self.patch(one, "--apply", exit_code=1)
        self.apply(one, "--translations", self.root / "parts/*.json")
        self.assertEqual(src.read_bytes(), original.encode("utf-8"))
        self.assertEqual([p.name for p in self.stage.rglob("*.rpy")], ["main.rpy"])
        self.assertEqual((self.stage / "main.rpy").read_bytes(), '$ a = "开门"\n$ b = "关门"\n$ c = "离开"\n'.encode("utf-8"))

    def test_crcrlf_byte_exact_minimal_patch(self):
        head = '# 注释\r\r\n$ keep = "保留原样"\r\r\n$ prompt = '
        tail = '   # 注\r\r\n\r\n# end\n'
        original = head + '"Pick one"' + tail
        src = put(self.game / "lines.rpy", original)
        item, = [i for i in self.scan() if i["var_name"] == "prompt"]
        self.assertEqual((item["line"], item["col"], item["ordinal"]), (3, 12, 0))
        self.assertEqual(item["start_offset"], len(head.encode("utf-8")))
        self.assertEqual(src.read_bytes()[item["start_offset"]:item["end_offset"]], b'"Pick one"')
        self.apply({item["id"]: "选一项"})
        self.assertEqual((self.stage / src.name).read_bytes(), (head + '"选一项"' + tail).encode("utf-8"))
        self.assertEqual(src.read_bytes(), original.encode("utf-8"))

    def test_quote_styles_and_newlines_round_trip(self):
        quotes = ('"', "'", '"""', "'''")
        values = ["甲'乙\"丙\\丁\n下一行", '双"引\'号\n换行', '三重"""引号\n续行', "三重'''引号\n续行"]
        for n, q in enumerate(quotes):
            put(self.game / f"quote{n}.rpy", f"$ note = {q}Display line {n}{q}\n")
        ids = {i["file"]: i["id"] for i in self.scan()}
        self.apply({ids[f"quote{n}.rpy"]: value for n, value in enumerate(values)})
        for n, q in enumerate(quotes):
            with self.subTest(quote=q):
                result = (self.stage / f"quote{n}.rpy").read_text(encoding="utf-8")
                self.assertTrue(result.startswith("$ note = " + q) and result.endswith(q + "\n"), result)
                # 独立于扫描器解码，裸引号、非法换行和双重转义均会暴露。
                self.assertEqual(ast.literal_eval(result[len("$ note = "):]), values[n])

    def test_relocation_requires_unique_construct_variable_and_two_line_window(self):
        value = '"Select option"'
        target = f"$ choice = {value}\n"
        src = put(self.game / "choice.rpy", target)
        item, = self.scan()
        translations = {item["id"]: "选择"}
        # 在原偏移放置同长度、同值但左值不同的诱饵，附近另有菜单标题。
        bait = f"$ unused = {value}\nmenu:\n    {value}:\n        pass\n"
        for text in (bait, "# shift\n" * 3 + target, "# shift\n" + target * 2,
                     f"default choice = {value}\n"):
            with self.subTest(source=text):
                put(src, text)
                self.apply(translations, exit_code=1)
                self.assertFalse((self.stage / src.name).exists())
        put(src, "# one\n# two\n" + target + bait)
        self.apply(translations)
        expected = '# one\n# two\n$ choice = "选择"\n' + bait
        self.assertEqual((self.stage / src.name).read_bytes(), expected.encode("utf-8"))

    def test_stale_pz_and_new_risk_block_upward_relocation(self):
        line = '$ prompt = "Choose one"\n'
        src = put(self.game / "prompt.rpy", "# first\n# second\n" + line)
        item, = self.scan()
        self.assertEqual(item["risk"], SAFE)
        row, = load(self.pz)
        row["translation"] = "选一项"
        self.apply([dict(row, original="A different prompt")], exit_code=1)
        put(src, line)
        extra = put(self.game / "lookup.rpy", 'if prompt == "Choose one":\n    pass\n')
        self.apply([row], exit_code=1)
        self.assertFalse(list(self.stage.rglob("*.rpy")))
        extra.unlink()
        self.apply([row])
        self.assertEqual((self.stage / src.name).read_bytes(), '$ prompt = "选一项"\n'.encode("utf-8"))

    def test_conflicting_claims_after_source_drift(self):
        line = '$ prompt = "Choose one"\n'
        src = put(self.game / "overlap.rpy", line * 2)
        items = self.scan()
        self.assertCountEqual([i["ordinal"] for i in items], [0, 1])
        put(src, line)
        self.apply({items[0]["id"]: "选一项", items[1]["id"]: "选一个"}, exit_code=1)
        self.assertFalse((self.stage / src.name).exists())

    def test_format_failures_block_batch_and_partial_keeps_only_good_edit(self):
        cases = {
            "ok": ("Open now", "现在打开"),
            "var": ("Welcome [player]", "欢迎"),
            "tag": ("{color=#123abc}Note{/color}", "{color=#123abc}提示"),
            "percent": ("Total %s %d %(key)s", "合计 %s %d"),
        }
        for name, (old, _) in cases.items():
            put(self.game / f"{name}.rpy", f'$ {name} = "{old}"\n')
        translations = {i["id"]: cases[i["var_name"]][1] for i in self.scan()}
        self.apply(translations, exit_code=1)
        self.assertFalse(list(self.stage.rglob("*.rpy")))
        report = self.apply(translations, "--allow-partial", exit_code=1)
        self.assertGreaterEqual(report["error_count"], 3)
        self.assertEqual([p.name for p in self.stage.rglob("*.rpy")], ["ok.rpy"])
        self.assertEqual((self.stage / "ok.rpy").read_bytes(), '$ ok = "现在打开"\n'.encode("utf-8"))

    def test_risk_requires_explicit_decision_keep_or_display_only(self):
        put(self.game / "key.rpy", '$ mood = "angry"\nif mood == "angry":\n    pass\n')
        item, = self.scan()
        key = item["id"]
        translations = {key: "生气"}
        self.apply(translations, exit_code=1)
        target = self.stage / "key.rpy"
        self.assertFalse(target.exists())
        args = ("--decisions", self.decisions)
        dump(self.decisions, {key: {"decision": "KEEP_EN"}})
        self.apply(translations, *args)
        self.assertFalse(target.exists())
        dump(self.decisions, {key: "SAFE_DISPLAY"})
        self.apply(translations, *args)
        self.assertEqual(target.read_bytes(), '$ mood = "生气"\nif mood == "angry":\n    pass\n'.encode("utf-8"))

    def test_must_pair_static_enum_branches_preserve_other_values(self):
        other = ('if mood == "calm":\n    pass\nif mood != "idle":\n    pass\n'
                 'if mood in ["quiet", "happy"]:\n    pass\n'
                 'if mood not in ("shy", "sad"):\n    pass\n'
                 'if "ready" == mood:\n    pass\n'
                 'python:\n    match mood:\n        case "calm":\n            pass\n')
        put(self.game / "state.rpy", '$ mood = "angry"\nif mood == "angry":\n    pass\n' + other)
        item, = self.scan()
        key = item["id"]
        dump(self.decisions, {key: "MUST_PAIR"})
        self.apply({key: "生气"}, "--decisions", self.decisions)
        expected = '$ mood = "生气"\nif mood == "生气":\n    pass\n' + other
        self.assertEqual((self.stage / "state.rpy").read_bytes(), expected.encode("utf-8"))
        report = self.gate("--positions", self.pos, "--decisions", self.decisions, "--fail-on-error")
        self.assertEqual((report["errors"], report["warnings"]), ([], []))

    def test_must_pair_dynamic_or_unmatched_branches_block_both_tools(self):
        for branch in ('if mood == other_var:', 'if mood == other_var or mood == "calm":',
                       '$ x = table.get(mood)', '$ x = table[mood]',
                       'if mood.startswith("calm"):', 'if mood.endswith("idle"):',
                       'if mood == table.get("calm"):', 'if mood in ["calm", other_var]:',
                       'if mood in ["calm", table[other_var]]:',
                       'python:\n    match convert(mood):\n        case "calm":\n            pass',
                       None):
            with self.subTest(branch=branch):
                def script(value):
                    text = f'$ mood = "{value}"\nif mood == "calm":\n    pass\n'
                    if branch is not None:
                        text += f'if mood == "{value}":\n    pass\n' + branch + '\n'
                        if branch.endswith(":"):
                            text += '    pass\n'
                    return text

                put(self.game / "state.rpy", script("angry"))
                item, = [i for i in self.scan() if i["var_name"] == "mood"]
                key = item["id"]
                dump(self.decisions, {key: "MUST_PAIR"})
                self.apply({key: "生气"}, "--decisions", self.decisions, "--allow-partial", exit_code=1)
                staged = self.stage / "state.rpy"
                self.assertFalse(staged.exists())
                put(staged, script("生气"))
                report = self.gate("--positions", self.pos, "--decisions", self.decisions,
                                   "--fail-on-error", exit_code=1)
                self.assertIn("must_pair", {e["code"] for e in report["errors"]})
                staged.unlink()

    def test_substitute_false_keyword_argument(self):
        put(self.stage / "ui.rpy", 'init python:\n    Text(what, substitute=False)\n'
            '    Text(what, substitute = False)\n    Text(what, substitute=True)\n'
            '    Text("substitute=False")  # substitute=False\n    if substitute == False: pass\n')
        report = self.gate("--fail-on-error")
        self.assertEqual([(w["code"], w["file"], w["line"]) for w in report["warnings"]],
                         [("substitute_false", "ui.rpy", 2), ("substitute_false", "ui.rpy", 3)])
    def test_must_pair_missing_site_or_unmatched_value_is_atomic(self):
        put(self.game / "key.rpy", '$ mood = "angry"\n')
        valid = 'if mood == "angry":\n    pass\n'
        checks = put(self.game / "checks.rpy", valid + 'if mood != "angry":\n    pass\n')
        item, = self.scan()
        key = item["id"]
        dump(self.decisions, {key: "MUST_PAIR"})
        put(checks, valid)
        self.apply({key: "生气"}, "--decisions", self.decisions, "--allow-partial", exit_code=1)
        self.assertFalse(list(self.stage.rglob("*.rpy")))
        put(checks, valid + 'if mood in ["happy", other_var]:\n    pass\n')
        item, = [i for i in self.scan() if i["var_name"] == "mood"]
        self.assertEqual(len(item["compare_sites"]), 2)
        dump(self.decisions, {item["id"]: "MUST_PAIR"})
        self.apply({item["id"]: "生气"}, "--decisions", self.decisions, "--allow-partial", exit_code=1)
        self.assertFalse(list(self.stage.rglob("*.rpy")))

    def test_repeated_assignment_cannot_leave_a_branch_unpaired(self):
        put(self.game / "state.rpy", 'default mood = "angry"\nif reset:\n    $ mood = "angry"\n')
        put(self.game / "test.rpy", 'if mood == "angry":\n    pass\n')
        first, second = self.scan()
        dump(self.decisions, {first["id"]: "MUST_PAIR"})
        self.apply({first["id"]: "生气"}, "--decisions", self.decisions, "--allow-partial", exit_code=1)
        self.assertFalse(list(self.stage.rglob("*.rpy")))
        dump(self.decisions, {first["id"]: "MUST_PAIR", second["id"]: "KEEP_EN"})
        self.apply({first["id"]: "生气"}, "--decisions", self.decisions, exit_code=1)
        self.assertFalse(list(self.stage.rglob("*.rpy")))

    def test_lookup_pair_does_not_change_fallback_or_display_value(self):
        put(self.game / "state.rpy", '$ mood = "angry"\n')
        put(self.game / "keys.rpy", 'define labels = {"angry": "angry"}\n'
            '$ hint = labels.get("angry", "angry")\n$ note = labels["angry"]\n')
        mood, = [i for i in self.scan() if i["var_name"] == "mood"]
        dump(self.decisions, {mood["id"]: "MUST_PAIR"})
        self.apply({mood["id"]: "生气"}, "--decisions", self.decisions)
        expected = 'define labels = {"生气": "angry"}\n$ hint = labels.get("生气", "angry")\n$ note = labels["生气"]\n'
        self.assertEqual((self.stage / "keys.rpy").read_bytes(), expected.encode("utf-8"))
        self.assertFalse(self.gate("--positions", self.pos, "--decisions", self.decisions,
                                   "--fail-on-error")["errors"])

    def test_end_to_end_must_pair_and_gate_both_directions(self):
        source = '$ mood = "angry"\n$ hint = "Pick one"\n'
        logic = 'if mood == "angry":\n    pass\nif mood in ["angry", "sad"]:\n    pass\n'
        put(self.game / "state.rpy", source)
        put(self.game / "logic/test.rpy", logic)
        items = self.scan("--include-risky-in-pz")
        mood, = [i for i in items if i["var_name"] == "mood"]
        dump(self.decisions, {mood["id"]: "MUST_PAIR"})
        rows = load(self.pz)
        for row in rows:
            row["translation"] = {"angry": "生气", "Pick one": "选一项"}[row["original"]]
        self.apply(rows, "--decisions", self.decisions)
        state = self.stage / "state.rpy"
        checks = self.stage / "logic/test.rpy"
        new_state = '$ mood = "生气"\n$ hint = "选一项"\n'
        new_logic = 'if mood == "生气":\n    pass\nif mood in ["生气", "sad"]:\n    pass\n'
        self.assertEqual(state.read_bytes(), new_state.encode("utf-8"))
        self.assertEqual(checks.read_bytes(), new_logic.encode("utf-8"))
        args = ("--orig-game-dir", self.game, "--positions", self.pos, "--decisions", self.decisions, "--fail-on-error")
        report = self.gate(*args)
        self.assertEqual((report["errors"], report["warnings"]), ([], []))
        for assignment, comparison in ((source, new_logic), (new_state, logic),
                                       (new_state, 'if mood == "生气":\n    pass\nif mood in ["angry", "sad"]:\n    pass\n')):
            with self.subTest(assignment=assignment, comparison=comparison):
                put(state, assignment)
                put(checks, comparison)
                errors = self.gate(*args, exit_code=1)["errors"]
                self.assertIn("must_pair", {e["code"] for e in errors})
        checks.unlink()
        self.assertIn("must_pair", {e["code"] for e in self.gate(*args, exit_code=1)["errors"]})

    def test_gate_cross_file_decoded_duplicates_by_language_and_hygiene(self):
        pair = ('Say "yes"', "同意")
        put(self.stage / "tl/zh/a.rpy", strings(pair))
        put(self.stage / "tl/other/a.rpy", strings(pair, lang="other"))
        put(self.stage / "ui.rpy", '# substitute False\nscreen panel():\n    text "substitute False"\n')
        clean = self.gate("--fail-on-error")
        self.assertEqual((clean["errors"], clean["warnings"]), ([], []))
        put(self.stage / "tl/zh/sub/b.rpy", 'translate zh strings:\n    old \'Say "yes"\'\n    new "好的"\n')
        put(self.stage / "compiled/cache.rpyc", "compiled")
        put(self.stage / "ui.rpy", 'screen panel():\n    text "Message" substitute False\n')
        report = self.gate()  # 未指定 --fail-on-error 时记录错误但不改变退出码。
        self.assertEqual({e["code"] for e in report["errors"]}, {"duplicate_old", "rpyc"})
        duplicates = [e for e in report["errors"] if e["code"] == "duplicate_old"]
        details = " ".join(f"{e['file']}:{e['line']} {e['message']}" for e in duplicates)
        self.assertIn("tl/zh/a.rpy:2", details)
        self.assertIn("tl/zh/sub/b.rpy:2", details)
        self.assertNotIn("tl/other/", details)
        self.assertEqual([(w["code"], w["file"], w["line"]) for w in report["warnings"]],
                         [("substitute_false", "ui.rpy", 2)])
        self.gate("--fail-on-error", exit_code=1)

    def test_gate_lost_interpolations_nested_tags_and_percent_counts(self):
        bad = {
            "repeat": ("[who] [who]", "你好[who]"),
            "conversion": ("[who!q]", "[who!t]"),
            "nesting": ("{b}{i}Fine{/i}{/b}", "{b}{i}好{/b}{/i}"),
            "missing": ("{b}Fine{/b}", "好"),
            "positional": ("%s %s %d", "%s %d"),
            "named": ("%(total)s", "%(count)s"),
        }
        for name, pair in bad.items():
            put(self.stage / f"tl/zh/{name}.rpy", strings(pair))
        report = self.gate("--fail-on-error", exit_code=1)
        self.assertEqual({e["file"] for e in report["errors"] if e["code"] == "format"},
                         {f"tl/zh/{name}.rpy" for name in bad})

    def test_gate_escaped_brackets_controls_and_conversions_are_clean(self):
        controls = "{w}{p}{nw}{fast}{clear}{space=3}{vspace=4}{image=icon.png}{done}{#caption}"
        dynamic = "[speaker!t] [value!q] [target!i] %s %d %(count)s"
        pairs = [
            ("[[literal] {{example} Text", "[[字面] {{示例} 文本"),
            ("Wait" + controls, "等待" + controls),
            ("{b}{i}Welcome{/i}{/b}" + dynamic, "{b}{i}欢迎{/i}{/b}" + dynamic),
        ]
        put(self.stage / "tl/zh/valid.rpy", strings(*pairs))
        report = self.gate("--fail-on-error")
        self.assertEqual((report["errors"], report["warnings"]), ([], []))

    def test_gate_apostrophe_cutoff_and_tl_cannot_mask_missing_old(self):
        put(self.game / "main.rpy", '$ prompt = "Please don\'t leave"\n')
        pair = strings(("Please don", "请别离开"))
        put(self.game / "tl/zh/obsolete.rpy", pair)
        put(self.stage / "tl/zh/lines.rpy", pair)
        warnings = self.gate("--orig-game-dir", self.game, "--fail-on-error")["warnings"]
        self.assertCountEqual([(w["code"], w["line"]) for w in warnings],
                              [("missing_source", 2), ("truncated", 2)])

    def test_gate_warning_thresholds_and_original_source_lookup(self):
        long_old = "A distant bell rings. " * 4
        put(self.game / "main.rpy", f'$ hint = "{long_old}"\n$ prompt = "Read this"\n')
        put(self.stage / "tl/zh/warnings.rpy", strings(
            ("Read this", "Hello你好"), (long_old, "钟声"), ("Not in source", "不存在"),
        ))
        report = self.gate("--orig-game-dir", self.game, "--fail-on-error")
        self.assertFalse(report["errors"])
        warnings = report["warnings"]
        self.assertEqual(Counter(w["code"] for w in warnings),
                         Counter(["half_translated", "truncated", "missing_source"]))
        self.assertTrue(all(w["file"] == "tl/zh/warnings.rpy" for w in warnings))
        missing, = [w for w in warnings if w["code"] == "missing_source"]
        self.assertEqual(missing["line"], 6)


class BuildBilingualExtraStrings(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.stage_game = self.root / "stage" / "game"
        self.out = self.root / "bilingual_out"
        self.report = self.root / "gate.json"
        put(
            self.stage_game / "tl/chinese/dialogue.rpy",
            strings(("Open the gate.", "打开铁门。"), ("Yes", "是"), lang="chinese"),
        )

    def run_bilingual(self, *extra_args, exit_code=0):
        result = subprocess.run(
            [
                sys.executable, "-B", "-X", "utf8", str(TOOLS / BILINGUAL),
                "--stage-game", str(self.stage_game),
                "--out", str(self.out),
                "--samples", "1",
                *map(str, extra_args),
            ],
            cwd=self.root, capture_output=True, encoding="utf-8", timeout=20,
        )
        self.assertEqual(result.returncode, exit_code, f"{result.args}\n{result.stdout}\n{result.stderr}")
        return load(self.out / "selfcheck.json"), result.stdout

    def assert_merged_gate_clean(self, extra_name="00_extra_lang.rpy"):
        merged = self.root / "merged_stage" / "game"
        put(merged / extra_name, (self.stage_game / extra_name).read_text(encoding="utf-8"))
        out_tree = self.out / "tree" / "tl" / "bilingual"
        for p in out_tree.rglob("*.rpy"):
            rel = p.relative_to(out_tree)
            put(merged / "tl" / "bilingual" / rel, p.read_text(encoding="utf-8"))
        gate_res = subprocess.run(
            [
                sys.executable, "-B", "-X", "utf8", str(TOOLS / GATE),
                "--stage", str(merged),
                "--report", str(self.report),
            ],
            cwd=self.root, capture_output=True, encoding="utf-8", timeout=20,
        )
        self.assertEqual(gate_res.returncode, 0, f"{gate_res.stdout}\n{gate_res.stderr}")
        dup_errors = [e for e in load(self.report)["errors"] if e["code"] == "duplicate_old"]
        self.assertEqual(dup_errors, [])

    def test_extra_strings_full_bilingual_coverage_skips_duplicate_file(self):
        src = (
            "init python:\n"
            "    config.language = 'chinese'\n\n"
            "translate chinese strings:\n"
            '    old "Language:"\n'
            '    new "语言："\n\n'
            '    old "Standard"\n'
            '    new "标准"\n\n'
            '    old "Say \\"Hi\\""\n'
            '    new "打招呼"\n\n'
            "translate bilingual strings:\n"
            '    old "Language:"\n'
            '    new "语言："\n\n'
            '    old "Standard"\n'
            '    new "标准"\n\n'
            "    old 'Say \"Hi\"'\n"
            '    new "打招呼"\n'
        )
        put(self.stage_game / "00_extra_lang.rpy", src)
        # 若 --out 已有上次残留的同名文件，也应一并清理，避免遗留重键
        stale = put(self.out / "tree/tl/bilingual/00_extra_lang.rpy", "translate bilingual strings:\n")

        selfcheck, stdout = self.run_bilingual("--extra-strings", "00_extra_lang.rpy")
        self.assertTrue(selfcheck["assertions"]["ok"], selfcheck["assertions"])
        self.assertEqual(selfcheck["assertions"]["entries_mismatch"], [])
        self.assertEqual(selfcheck["files"]["extra_strings_rpy"], 0)
        self.assertFalse(stale.exists())
        self.assertTrue((self.out / "tree/tl/bilingual/dialogue.rpy").is_file())
        self.assertEqual(
            selfcheck["extra_strings"],
            [{
                "src": "00_extra_lang.rpy",
                "out": "00_extra_lang.rpy",
                "entries": 0,
                "appended": 0,
                "skipped_existing_target": 3,
                "written": False,
            }],
        )
        self.assertIn("跳过写出", stdout)
        self.assert_merged_gate_clean()

    def test_extra_strings_partial_bilingual_coverage_outputs_only_missing_keys(self):
        src = (
            "init python:\n"
            "    config.language = 'chinese'\n\n"
            "translate chinese strings:\n"
            '    old "Language:"\n'
            '    new "语言："\n\n'
            '    old "Standard"\n'
            '    new "标准"\n\n'
            '    old "Compact"\n'
            '    new "紧凑"\n\n'
            "translate bilingual strings:\n"
            '    old "Language:"\n'
            '    new "语言："\n\n'
            '    old "Standard"\n'
            '    new "标准"\n'
        )
        put(self.stage_game / "00_extra_lang.rpy", src)

        selfcheck, _stdout = self.run_bilingual("--extra-strings", "00_extra_lang.rpy")
        self.assertTrue(selfcheck["assertions"]["ok"], selfcheck["assertions"])
        self.assertEqual(selfcheck["assertions"]["entries_mismatch"], [])
        self.assertEqual(selfcheck["files"]["extra_strings_rpy"], 1)
        self.assertEqual(
            selfcheck["extra_strings"],
            [{
                "src": "00_extra_lang.rpy",
                "out": "00_extra_lang.rpy",
                "entries": 1,
                "appended": 1,
                "skipped_existing_target": 2,
                "written": True,
            }],
        )
        out_file = self.out / "tree/tl/bilingual/00_extra_lang.rpy"
        self.assertTrue(out_file.is_file())
        text = out_file.read_text(encoding="utf-8")
        self.assertIn("translate bilingual strings:", text)
        self.assertIn('old "Compact"', text)
        self.assertIn(r'new "紧凑\n{size=-6}{color=#9c8f81}Compact{/color}{/size}"', text)
        self.assertNotIn('old "Language:"', text)
        self.assertNotIn('old "Standard"', text)
        self.assertNotIn("init python:", text)
        self.assert_merged_gate_clean()

    def test_extra_strings_without_bilingual_block_zero_regression(self):
        src = (
            "init python:\n"
            "    config.language = 'chinese'\n\n"
            "translate chinese strings:\n"
            '    old "Language:"\n'
            '    new "语言："\n\n'
            '    old "Standard"\n'
            '    new "标准"\n\n'
            '    old "Compact"\n'
            '    new "紧凑"\n'
        )
        put(self.stage_game / "00_extra_lang.rpy", src)

        selfcheck, _stdout = self.run_bilingual("--extra-strings", "00_extra_lang.rpy")
        self.assertTrue(selfcheck["assertions"]["ok"], selfcheck["assertions"])
        self.assertEqual(selfcheck["assertions"]["entries_mismatch"], [])
        self.assertEqual(selfcheck["files"]["extra_strings_rpy"], 1)
        self.assertEqual(
            selfcheck["extra_strings"],
            [{
                "src": "00_extra_lang.rpy",
                "out": "00_extra_lang.rpy",
                "entries": 3,
                "appended": 3,
                "skipped_existing_target": 0,
                "written": True,
            }],
        )
        out_file = self.out / "tree/tl/bilingual/00_extra_lang.rpy"
        first_bytes = out_file.read_bytes()
        text = first_bytes.decode("utf-8")
        self.assertNotIn("init python:", text)
        for old, zh in (("Language:", "语言："), ("Standard", "标准"), ("Compact", "紧凑")):
            self.assertIn(f'old "{old}"', text)
            self.assertIn(f'new "{zh}\\n{{size=-6}}{{color=#9c8f81}}{old}{{/color}}{{/size}}"', text)
        self.assert_merged_gate_clean()

        # 二次复跑逐字节一致（幂等）
        self.run_bilingual("--extra-strings", "00_extra_lang.rpy")
        self.assertEqual(out_file.read_bytes(), first_bytes)


if __name__ == "__main__":
    unittest.main()
