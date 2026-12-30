#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Offline unit tests for shared Unity Mono IL probe (`scan_mono_il.py`).

Uses pure in-memory/temp JSON fixtures (zero game DLLs, zero Mono.Cecil dependency).
"""

from __future__ import annotations

import contextlib
import io
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

import scan_mono_il as SMI  # noqa: E402


def _sample_metadata() -> dict:
    return {
        "schema_version": 1,
        "assemblies": ["Assembly-CSharp.dll", "Unity.TextMeshPro.dll"],
        "types": [
            {
                "assembly": "Assembly-CSharp.dll",
                "full_name": "DeckPanel",
                "name": "DeckPanel",
                "namespace": "",
                "base_type": "UnityEngine.MonoBehaviour",
                "has_non_trivial_cctor": False,
                "nested_types": [],
                "fields": [
                    {"name": "emptySlotText", "type": "TMPro.TMP_Text", "is_static": False},
                    {"name": "emptyBagText", "type": "TMPro.TMP_Text", "is_static": False},
                ],
                "properties": [],
                "methods": [
                    {
                        "name": "LoadDeck",
                        "is_static": False,
                        "is_generic": False,
                        "generic_arity": 0,
                        "return_type": "System.Void",
                        "params": [{"name": "deckData", "type": "System.Collections.Generic.List`1<ItemData>"}],
                    },
                ],
            },
            {
                "assembly": "Assembly-CSharp.dll",
                "full_name": "ItemData",
                "name": "ItemData",
                "namespace": "",
                "base_type": "System.Object",
                "has_non_trivial_cctor": False,
                "nested_types": [],
                "fields": [],
                "properties": [],
                "methods": [],
            },
            {
                "assembly": "Assembly-CSharp.dll",
                "full_name": "SkillEffect",
                "name": "SkillEffect",
                "namespace": "",
                "base_type": "System.Object",
                "has_non_trivial_cctor": True,
                "nested_types": [],
                "fields": [],
                "properties": [],
                "methods": [
                    {
                        "name": "FormatModifierTooltip",
                        "is_static": True,
                        "is_generic": False,
                        "generic_arity": 0,
                        "return_type": "System.String",
                        "params": [{"name": "effects", "type": "System.Collections.Generic.List`1<SkillEffect>"}],
                    },
                    {
                        "name": "FormatModifierTooltip",
                        "is_static": False,
                        "is_generic": False,
                        "generic_arity": 0,
                        "return_type": "System.String",
                        "params": [
                            {"name": "targetCard", "type": "SkillCard"},
                            {"name": "valueOnly", "type": "System.Boolean"},
                            {"name": "overrideValue", "type": "System.Int32"},
                        ],
                    },
                ],
            },
            {
                "assembly": "Assembly-CSharp.dll",
                "full_name": "SkillCard",
                "name": "SkillCard",
                "namespace": "",
                "base_type": "UnityEngine.MonoBehaviour",
                "has_non_trivial_cctor": False,
                "nested_types": [],
                "fields": [],
                "properties": [],
                "methods": [],
            },
            {
                "assembly": "Assembly-CSharp.dll",
                "full_name": "DialogFormatter",
                "name": "DialogFormatter",
                "namespace": "",
                "base_type": "System.Object",
                "has_non_trivial_cctor": False,
                "nested_types": [],
                "fields": [],
                "properties": [],
                "methods": [
                    {
                        "name": "FormatEntry",
                        "is_static": True,
                        "is_generic": False,
                        "generic_arity": 0,
                        "return_type": "System.String",
                        "params": [
                            {"name": "text", "type": "System.String"},
                            {"name": "outcome", "type": "DialogOutcome"},
                            {"name": "quest", "type": "QuestContext"},
                        ],
                    },
                ],
            },
            {
                "assembly": "Assembly-CSharp.dll",
                "full_name": "DialogOutcome",
                "name": "DialogOutcome",
                "namespace": "",
                "base_type": "System.Object",
                "has_non_trivial_cctor": False,
                "nested_types": [],
                "fields": [{"name": "_quest", "type": "QuestContext", "is_static": False}],
                "properties": [{"name": "quest", "type": "QuestContext", "has_get": True, "has_set": False, "is_static": False}],
                "methods": [
                    {
                        "name": "get_quest",
                        "is_static": False,
                        "is_generic": False,
                        "generic_arity": 0,
                        "return_type": "QuestContext",
                        "params": [],
                    }
                ],
            },
            {
                "assembly": "Assembly-CSharp.dll",
                "full_name": "QuestContext",
                "name": "QuestContext",
                "namespace": "",
                "base_type": "System.Object",
                "has_non_trivial_cctor": False,
                "nested_types": [],
                "fields": [{"name": "flags", "type": "FlagTable", "is_static": False}],
                "properties": [],
                "methods": [],
            },
            {
                "assembly": "Assembly-CSharp.dll",
                "full_name": "FlagTable",
                "name": "FlagTable",
                "namespace": "",
                "base_type": "System.Object",
                "has_non_trivial_cctor": False,
                "nested_types": [],
                "fields": [],
                "properties": [],
                "methods": [
                    {
                        "name": "Get",
                        "is_static": False,
                        "is_generic": False,
                        "generic_arity": 0,
                        "return_type": "System.String",
                        "params": [{"name": "key", "type": "System.String"}],
                    }
                ],
            },
            {
                "assembly": "Assembly-CSharp.dll",
                "full_name": "OptionDropdown",
                "name": "OptionDropdown",
                "namespace": "",
                "base_type": "UnityEngine.MonoBehaviour",
                "has_non_trivial_cctor": False,
                "nested_types": [],
                "fields": [],
                "properties": [{"name": "label", "type": "System.String", "has_get": True, "has_set": True, "is_static": False}],
                "methods": [
                    {
                        "name": "SetOptions",
                        "is_static": False,
                        "is_generic": False,
                        "generic_arity": 0,
                        "return_type": "System.Void",
                        "params": [
                            {"name": "optionValues", "type": "System.Collections.Generic.List`1<System.Object>"},
                            {"name": "optionNames", "type": "System.Collections.Generic.List`1<System.String>"},
                        ],
                    }
                ],
            },
            {
                "assembly": "UnityEngine.CoreModule.dll",
                "full_name": "UnityEngine.Component",
                "name": "Component",
                "namespace": "UnityEngine",
                "base_type": "UnityEngine.Object",
                "is_interface": False,
                "has_non_trivial_cctor": False,
                "nested_types": [],
                "fields": [],
                "properties": [],
                "methods": [],
            },
            {
                "assembly": "Assembly-CSharp.dll",
                "full_name": "MyGame.UI.BaseMenu",
                "name": "BaseMenu",
                "namespace": "MyGame.UI",
                "base_type": "UnityEngine.Component",
                "is_interface": False,
                "has_non_trivial_cctor": False,
                "nested_types": ["InnerTab"],
                "fields": [{"name": "commonTitle", "type": "System.String", "is_static": False}],
                "properties": [],
                "methods": [
                    {
                        "name": ".ctor",
                        "is_static": False,
                        "is_generic": False,
                        "generic_arity": 0,
                        "return_type": "System.Void",
                        "params": [{"name": "id", "type": "System.Int32"}],
                    },
                    {
                        "name": "Open",
                        "is_static": False,
                        "is_generic": False,
                        "generic_arity": 0,
                        "return_type": "System.Void",
                        "params": [],
                    },
                    {
                        "name": "get_Title",
                        "is_static": False,
                        "is_generic": False,
                        "generic_arity": 0,
                        "return_type": "System.String",
                        "params": [],
                    },
                    {
                        "name": "SetNullableAndArrays",
                        "is_static": False,
                        "is_generic": False,
                        "generic_arity": 0,
                        "return_type": "System.Void",
                        "params": [
                            {"name": "count", "type": "System.Nullable`1<System.Int32>"},
                            {"name": "groups", "type": "System.Collections.Generic.List`1<System.String>[]"},
                            {"name": "outText", "type": "System.String&"},
                        ],
                    },
                ],
            },
            {
                "assembly": "Assembly-CSharp.dll",
                "full_name": "MyGame.UI.BaseMenu/InnerTab",
                "name": "InnerTab",
                "namespace": "",
                "base_type": "System.Object",
                "is_interface": False,
                "has_non_trivial_cctor": False,
                "nested_types": [],
                "fields": [{"name": "tabLabel", "type": "System.String", "is_static": False}],
                "properties": [],
                "methods": [],
            },
            {
                "assembly": "Assembly-CSharp.dll",
                "full_name": "MyGame.UI.ChildMenu",
                "name": "ChildMenu",
                "namespace": "MyGame.UI",
                "base_type": "MyGame.UI.BaseMenu",
                "is_interface": False,
                "has_non_trivial_cctor": False,
                "nested_types": [],
                "fields": [{"name": "childOnlyPanel", "type": "System.String", "is_static": False}],
                "properties": [],
                "methods": [],
            },
            {
                "assembly": "Assembly-CSharp.dll",
                "full_name": "PoolHelper",
                "name": "PoolHelper",
                "namespace": "",
                "base_type": "System.Object",
                "is_interface": False,
                "has_non_trivial_cctor": False,
                "nested_types": [],
                "fields": [],
                "properties": [],
                "methods": [
                    {
                        "name": "Spawn",
                        "is_static": True,
                        "is_generic": False,
                        "generic_arity": 0,
                        "generic_params": [],
                        "return_type": "System.Object",
                        "params": [{"name": "prefab", "type": "System.Object"}],
                    },
                    {
                        "name": "Spawn",
                        "is_static": True,
                        "is_generic": True,
                        "generic_arity": 1,
                        "generic_params": ["T"],
                        "return_type": "T",
                        "params": [{"name": "prefab", "type": "T"}],
                    },
                ],
            },
        ],
    }


def _sample_raw_scan() -> dict:
    return {
        "schema_version": 1,
        "stats": {
            "total_types": 4,
            "total_methods": 6,
            "methods_with_body": 6,
            "methods_with_ldstr": 4,
            "total_ldstr": 6,
            "total_loc_calls": 2,
            "total_ui_sink_calls": 2,
        },
        "ldstr": [
            {
                "id": 1,
                "type": "DeckPanel",
                "root_type": "DeckPanel",
                "base_type": "UnityEngine.MonoBehaviour",
                "method": "LoadDeck",
                "method_key": "DeckPanel::LoadDeck(List`1)",
                "signature": "public System.Void LoadDeck(List`1 deckData)",
                "return_type": "System.Void",
                "il_offset": "IL_0242",
                "value": "EMPTY INVENTORY",
                "taint_sinks": ["CALL TMPro.TMP_Text::set_text(String)"],
                "method_ui_sinks": ["TMPro.TMP_Text::set_text"],
                "method_log_sinks": [],
            },
            {
                "id": 2,
                "type": "SummaryPanel",
                "root_type": "SummaryPanel",
                "base_type": "UnityEngine.MonoBehaviour",
                "method": "UndoAction",
                "method_key": "SummaryPanel::UndoAction()",
                "signature": "public System.Void UndoAction()",
                "return_type": "System.Void",
                "il_offset": "IL_003d",
                "value": "Need a choice to go back from...",
                "taint_sinks": ["CALL UnityEngine.Debug::LogError(Object)"],
                "method_ui_sinks": [],
                "method_log_sinks": ["UnityEngine.Debug::LogError"],
            },
            {
                "id": 3,
                "type": "TextUtil",
                "root_type": "TextUtil",
                "base_type": "System.Object",
                "method": "StripNonAlphanumeric",
                "method_key": "TextUtil::StripNonAlphanumeric(String,Boolean)",
                "signature": "public static System.String StripNonAlphanumeric(System.String value, System.Boolean allowSpaces)",
                "return_type": "System.String",
                "il_offset": "IL_0004",
                "value": "[^a-zA-Z0-9 .-]",
                "taint_sinks": ["CALL System.Text.RegularExpressions.Regex::Replace(String,String,String)"],
                "method_ui_sinks": [],
                "method_log_sinks": [],
            },
            {
                "id": 4,
                "type": "Menu",
                "root_type": "Menu",
                "base_type": "UnityEngine.MonoBehaviour",
                "method": "Init",
                "method_key": "Menu::Init()",
                "signature": "public System.Void Init()",
                "return_type": "System.Void",
                "il_offset": "IL_0001",
                "value": "ui_ok_button",
                "taint_sinks": ["CALL LocManager::GetText(String)"],
                "method_ui_sinks": [],
                "method_log_sinks": [],
            },
            {
                "id": 5,
                "type": "Menu",
                "root_type": "Menu",
                "base_type": "UnityEngine.MonoBehaviour",
                "method": "Init",
                "method_key": "Menu::Init()",
                "signature": "public System.Void Init()",
                "return_type": "System.Void",
                "il_offset": "IL_0010",
                "value": " - ",
                "taint_sinks": [],
                "method_ui_sinks": [],
                "method_log_sinks": [],
            },
            {
                "id": 6,
                "type": "TurnBanner",
                "root_type": "TurnBanner",
                "base_type": "UnityEngine.MonoBehaviour",
                "method": "OnDisable",
                "method_key": "TurnBanner::OnDisable()",
                "signature": "private System.Void OnDisable()",
                "return_type": "System.Void",
                "il_offset": "IL_005b",
                "value": "Turn Complete",
                "taint_sinks": ["CALL PopupMenu::ShowMessage(String)"],
                "method_ui_sinks": ["PopupMenu::ShowMessage"],
                "method_log_sinks": [],
            },
        ],
        "loc_calls": [
            {"type": "Menu", "method": "Init", "il_offset": "IL_0005", "loc_method": "LocManager::GetText", "key": "ui_ok_button", "is_dynamic": False, "dynamic_parts": []},
            {"type": "Menu", "method": "Init", "il_offset": "IL_0020", "loc_method": "LocManager::GetText", "key": "ui_missing_key", "is_dynamic": False, "dynamic_parts": []},
        ],
        "ui_sinks": [],
        "callers": {
            "PopupMenu::ShowMessage(System.String)": ["TurnBanner::OnDisable"],
        },
    }


class TestUnityMonoILProbe(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory(prefix="unity_il_test_")
        self.tmp = Path(self._tmp.name)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_scan_accounting_scene_overlap_ascii_sanitizer_loc_keys_and_drift_gate(self) -> None:
        raw_path = self.tmp / "raw.json"
        raw_path.write_text(json.dumps(_sample_raw_scan(), ensure_ascii=False), encoding="utf-8")

        loc_tsv = self.tmp / "loc.tsv"
        loc_tsv.write_text("ID\tValue\nui_ok_button\t确定\n", encoding="utf-8")

        scene_json = self.tmp / "scene.json"
        scene_json.write_text(
            json.dumps({"records": [{"text": "(EMPTY INVENTORY)", "game_object": "EmptyInventoryText"}]}),
            encoding="utf-8",
        )

        # Baseline only knows DeckPanel.LoadDeck -> TurnBanner.OnDisable should trigger drift!
        baseline_json = self.tmp / "baseline.json"
        baseline_json.write_text(
            json.dumps({"known_ldstr": [{"type": "DeckPanel", "method": "LoadDeck", "value": "EMPTY INVENTORY"}]}),
            encoding="utf-8",
        )

        out_report = self.tmp / "scan_report.json"
        buf_out, buf_err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(buf_out), contextlib.redirect_stderr(buf_err):
            rc = SMI.main([
                "scan",
                "--from-raw", str(raw_path),
                "--loc-keys-file", str(loc_tsv),
                "--scene-census", str(scene_json),
                "--baseline-manifest", str(baseline_json),
                "--fail-on-drift",
                "--out-json", str(out_report),
            ])
        self.assertEqual(rc, SMI.GATE_EXIT_CODE)
        rep = json.loads(out_report.read_text(encoding="utf-8"))
        s = rep["summary"]
        self.assertTrue(s["accounting_ok"])
        self.assertEqual(s["accounting_sum"], 6)
        self.assertEqual(s["ui_candidates_count"], 2)
        self.assertEqual(s["log_or_debug_count"], 1)
        self.assertEqual(s["loc_keys_count"], 1)
        self.assertEqual(s["scene_runtime_overlap_count"], 1)
        self.assertEqual(rep["scene_runtime_overlaps"][0]["csharp_value"], "EMPTY INVENTORY")
        self.assertEqual(s["ascii_sanitizer_warning_count"], 1)
        self.assertEqual(rep["ascii_sanitizer_warnings"][0]["method"], "StripNonAlphanumeric")
        self.assertEqual(rep["loc_audit"]["missing_literal_keys_count"], 1)
        self.assertEqual(rep["loc_audit"]["missing_literal_keys"][0]["key"], "ui_missing_key")
        self.assertEqual(s["drift_new_ui_candidates_count"], 1)
        self.assertEqual(rep["drift_new_ui_candidates"][0]["value"], "Turn Complete")

    def test_verify_plugin_catches_silent_null_field_and_ambiguous_overload_code_2(self) -> None:
        meta_path = self.tmp / "meta.json"
        meta_path.write_text(json.dumps(_sample_metadata()), encoding="utf-8")

        bad_cs = self.tmp / "BadPlugin.cs"
        bad_cs.write_text(
            """
            using HarmonyLib;
            public class Plugin {
                private void ApplyManualPatches() {
                    PatchMethod("DialogFormatter", "FormatEntry", null, nameof(OnFormatPrefix), null);
                    // Ambiguous overload without param types + non-trivial cctor in ApplyManualPatches
                    PatchMethod("SkillEffect", "FormatModifierTooltip", null, null, nameof(OnTooltipPostfix));
                    PatchMethod("NonExistentType", "Foo", null, null, null);
                }
                private static void OnFormatPrefix(ref string text, object outcome, object quest) {
                    // Silent dead reflection bug (actual field is QuestContext::flags, NOT DialogOutcome::outcomeFlags)
                    var badField = AccessTools.Field(outcome.GetType(), "outcomeFlags");
                }
                private static void OnTooltipPostfix() {}
            }
            """,
            encoding="utf-8",
        )

        out_json = self.tmp / "verify_bad.json"
        buf_out, buf_err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(buf_out), contextlib.redirect_stderr(buf_err):
            rc = SMI.main([
                "verify-plugin",
                "--metadata-json", str(meta_path),
                "--plugin-cs", str(bad_cs),
                "--out-json", str(out_json),
            ])
        self.assertEqual(rc, SMI.GATE_EXIT_CODE)
        rep = json.loads(out_json.read_text(encoding="utf-8"))
        codes = {e["code"]: e for e in rep["errors"]}
        self.assertIn("MISSING_FIELD", codes)
        self.assertEqual(codes["MISSING_FIELD"]["target"], "DialogOutcome::outcomeFlags")
        self.assertIn("AMBIGUOUS_PATCH_OVERLOAD", codes)
        self.assertIn("MISSING_PATCH_TYPE", codes)

    def test_verify_plugin_passes_clean_plugin_with_generic_params_chained_reflection_and_cctor_warn(self) -> None:
        meta_path = self.tmp / "meta.json"
        meta_path.write_text(json.dumps(_sample_metadata()), encoding="utf-8")

        good_cs = self.tmp / "GoodPlugin.cs"
        good_cs.write_text(
            """
            using System.Collections.Generic;
            using HarmonyLib;
            public class Plugin {
                private void ApplyManualPatches() {
                    var itemDataType = AccessTools.TypeByName("ItemData");
                    PatchMethod("DeckPanel", "LoadDeck", new[] { typeof(List<>).MakeGenericType(itemDataType) }, null, nameof(OnLoadDeck));
                    PatchMethod("DialogFormatter", "FormatEntry", null, nameof(OnFormatPrefix), null);
                    // Non-trivial cctor patched directly in ApplyManualPatches -> Tier 2 warning only (still exit 0)
                    var cardType = AccessTools.TypeByName("SkillCard");
                    PatchMethod("SkillEffect", "FormatModifierTooltip", new[] { cardType, typeof(bool), typeof(int) }, null, nameof(OnTooltipPostfix));
                }
                private static void OnLoadDeck(object __instance) {
                    var t = __instance.GetType();
                    var f1 = AccessTools.Field(t, "emptySlotText");
                    var f2 = AccessTools.Field(t, "emptyBagText");
                    // Commented-out broken field must be ignored: AccessTools.Field(t, "doesNotExist")
                }
                private static void OnFormatPrefix(ref string text, object outcome, object quest) {
                    object questObj = quest;
                    var flagsField = AccessTools.Field(questObj.GetType(), "flags");
                    var flagsTable = flagsField?.GetValue(questObj);
                    var getMethod = AccessTools.Method(flagsTable.GetType(), "Get", new[] { typeof(string) });
                }
                private static void OnTooltipPostfix() {}
                private static void SetupDropdown() {
                    var ddType = AccessTools.TypeByName("OptionDropdown");
                    var lbl = AccessTools.Property(ddType, "label");
                    var setOpts = AccessTools.Method(ddType, "SetOptions", new[] { typeof(List<object>), typeof(List<string>) });
                }
            }
            """,
            encoding="utf-8",
        )

        buf_out, buf_err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(buf_out), contextlib.redirect_stderr(buf_err):
            rc = SMI.main([
                "verify-plugin",
                "--metadata-json", str(meta_path),
                "--plugin-cs", str(good_cs),
            ])
        self.assertEqual(rc, 0, f"Unexpected stderr:\n{buf_err.getvalue()}")
        self.assertIn("[PASS]", buf_out.getvalue())
        self.assertIn("CCTOR_AWAKE_HAZARD", buf_out.getvalue())

    def test_callers_subcommand_offline(self) -> None:
        raw_path = self.tmp / "raw.json"
        raw_path.write_text(json.dumps(_sample_raw_scan()), encoding="utf-8")
        buf_out = io.StringIO()
        with contextlib.redirect_stdout(buf_out):
            rc = SMI.main(["callers", "--from-raw", str(raw_path), "--pattern", "PopupMenu::ShowMessage"])
        self.assertEqual(rc, 0)
        self.assertIn("TurnBanner::OnDisable", buf_out.getvalue())

    def test_scan_extra_ui_sink_stfld_and_headerless_tsv_loc_keys(self) -> None:
        raw = {
            "schema_version": 1,
            "stats": {"total_types": 2, "total_methods": 3, "total_ldstr": 3},
            "ldstr": [
                {
                    "id": 1,
                    "type": "ToastBanner",
                    "root_type": "ToastBanner",
                    "base_type": "UnityEngine.MonoBehaviour",
                    "method": "Pop",
                    "method_key": "ToastBanner::Pop()",
                    "signature": "public System.Void Pop()",
                    "return_type": "System.Void",
                    "il_offset": "IL_0001",
                    "value": "Boss Approaching",
                    "taint_sinks": ["CALL ToastBanner::ShowToast(String)"],
                    "method_ui_sinks": [],
                    "method_log_sinks": [],
                },
                {
                    "id": 2,
                    "type": "DialogBox",
                    "root_type": "DialogBox",
                    "base_type": "UnityEngine.MonoBehaviour",
                    "method": "Reset",
                    "method_key": "DialogBox::Reset()",
                    "signature": "public System.Void Reset()",
                    "return_type": "System.Void",
                    "il_offset": "IL_0005",
                    "value": "System Notice",
                    "taint_sinks": ["STFLD DialogBox::title"],
                    "method_ui_sinks": [],
                    "method_log_sinks": [],
                },
                {
                    "id": 3,
                    "type": "Menu",
                    "root_type": "Menu",
                    "base_type": "UnityEngine.MonoBehaviour",
                    "method": "Init",
                    "method_key": "Menu::Init()",
                    "signature": "public System.Void Init()",
                    "return_type": "System.Void",
                    "il_offset": "IL_0010",
                    "value": "first_row_key_no_header",
                    "taint_sinks": [],
                    "method_ui_sinks": [],
                    "method_log_sinks": [],
                },
            ],
            "loc_calls": [],
            "ui_sinks": [],
            "callers": {},
        }
        raw_path = self.tmp / "raw_extra.json"
        raw_path.write_text(json.dumps(raw), encoding="utf-8")

        # Headerless TSV: row 0 is a real localization key and must NOT be silently dropped!
        loc_tsv = self.tmp / "headerless.tsv"
        loc_tsv.write_text("first_row_key_no_header\t首行键\nsecond_key\t次行键\n", encoding="utf-8")

        scene_json = self.tmp / "scene_items.json"
        scene_json.write_text(
            json.dumps({"items": [{"original": "Boss Approaching", "game_object": "ToastText"}]}),
            encoding="utf-8",
        )
        out_report = self.tmp / "extra_report.json"
        with contextlib.redirect_stdout(io.StringIO()):
            rc = SMI.main([
                "scan",
                "--from-raw", str(raw_path),
                "--extra-ui-sink", "ToastBanner::ShowToast",
                "--loc-keys-file", str(loc_tsv),
                "--scene-census", str(scene_json),
                "--out-json", str(out_report),
            ])
        self.assertEqual(rc, 0)
        rep = json.loads(out_report.read_text(encoding="utf-8"))
        self.assertTrue(rep["summary"]["accounting_ok"])
        self.assertEqual(rep["summary"]["loc_keys_count"], 1)
        self.assertEqual(rep["summary"]["ui_candidates_count"], 2)
        self.assertEqual(rep["summary"]["scene_runtime_overlap_count"], 1)
        self.assertEqual(rep["scene_runtime_overlaps"][0]["csharp_value"], "Boss Approaching")
        direct_by_val = {c["value"]: c["direct_ui_sinks"] for c in rep["ui_candidates"]}
        self.assertIn("CALL ToastBanner::ShowToast(String)", direct_by_val["Boss Approaching"])
        self.assertIn("STFLD DialogBox::title", direct_by_val["System Notice"])

    def test_verify_plugin_harmony_attributes_nameof_methodtype_class_fields_and_default_private(self) -> None:
        meta_path = self.tmp / "meta_attr.json"
        meta_path.write_text(json.dumps(_sample_metadata()), encoding="utf-8")

        # Valid attribute-based plugin: nameof, MethodType.Getter/Constructor/Normal, split attributes, using namespace, nested type
        ok_cs = self.tmp / "AttrOk.cs"
        ok_cs.write_text(
            """
            using System.Collections.Generic;
            using HarmonyLib;
            using MyGame.UI;

            [HarmonyPatch(typeof(BaseMenu), nameof(BaseMenu.Open))]
            public static class OpenPatch {
                // Default-private static Postfix (no explicit private keyword)
                static void Postfix(object __instance) {
                    var f = AccessTools.Field(__instance.GetType(), "commonTitle");
                    var sub = AccessTools.Field(__instance.GetType(), "childOnlyPanel");
                    var nested = AccessTools.Field(typeof(BaseMenu.InnerTab), "tabLabel");
                }
            }

            [HarmonyPatch(typeof(BaseMenu), "Title", MethodType.Getter)]
            public static class TitleGetterPatch {
                static void Postfix(ref string __result) {}
            }

            [HarmonyPatch(typeof(BaseMenu), MethodType.Constructor, new[] { typeof(int) })]
            public static class CtorPatch {
                static void Postfix() {}
            }

            [HarmonyPatch(typeof(SkillEffect))]
            public static class SplitAttrPatch {
                [HarmonyPatch("FormatModifierTooltip", MethodType.Normal, new[] { typeof(SkillCard), typeof(bool), typeof(int) })]
                [HarmonyPostfix]
                static void AfterTooltip() {}
            }

            public static class ReflectionHelpers {
                // Class-level static readonly FieldInfo & MethodInfo + nullable/array/byref/generic 4th arg + ?? fallback
                private static readonly System.Reflection.FieldInfo ValidClassField =
                    AccessTools.Field(typeof(DialogOutcome), "_quest");
                private static readonly System.Reflection.FieldInfo FallbackField =
                    AccessTools.Field(typeof(QuestContext), "legacyMissing") ?? AccessTools.Field(typeof(QuestContext), "flags");
                private static readonly System.Reflection.MethodInfo NullableArrayMethod =
                    AccessTools.Method(typeof(BaseMenu), "SetNullableAndArrays",
                        new[] { typeof(int?), typeof(List<string>[]), typeof(string).MakeByRefType() });
                private static readonly System.Reflection.MethodInfo GenericSpawn =
                    AccessTools.Method(typeof(PoolHelper), "Spawn", new[] { typeof(SkillCard) }, new[] { typeof(SkillCard) });
            }
            """,
            encoding="utf-8",
        )
        out_ok = self.tmp / "attr_ok.json"
        buf_out, buf_err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(buf_out), contextlib.redirect_stderr(buf_err):
            rc = SMI.main(["verify-plugin", "--metadata-json", str(meta_path), "--plugin-cs", str(ok_cs), "--out-json", str(out_ok)])
        self.assertEqual(rc, 0, msg=buf_err.getvalue())
        rep_ok = json.loads(out_ok.read_text(encoding="utf-8"))
        self.assertEqual(rep_ok["summary"]["verified_patches"], 4)
        self.assertEqual(rep_ok["summary"]["error_count"], 0)
        self.assertGreaterEqual(rep_ok["summary"]["verified_reflections"], 7)
        # SplitAttrPatch targets SkillEffect (has_non_trivial_cctor=True) -> Tier 2 warning emitted
        self.assertTrue(any(w["code"] == "CCTOR_AWAKE_HAZARD" for w in rep_ok["warnings"]))

        # Broken class-level static field + broken default-private attribute Postfix + broken DeclaredField + both-missing ?? chain
        bad_cs = self.tmp / "AttrBad.cs"
        bad_cs.write_text(
            """
            using HarmonyLib;
            using MyGame.UI;

            [HarmonyPatch(typeof(DialogOutcome), nameof(DialogOutcome.quest), MethodType.Getter)]
            public static class BadAttrPatch {
                private static readonly System.Reflection.FieldInfo BadClassField =
                    AccessTools.Field(typeof(DialogOutcome), "outcomeFlags");
                private static readonly System.Reflection.FieldInfo BadDeclared =
                    AccessTools.DeclaredField(typeof(ChildMenu), "commonTitle");
                private static readonly System.Reflection.FieldInfo BadFallback =
                    AccessTools.Field(typeof(QuestContext), "noA") ?? AccessTools.Field(typeof(QuestContext), "noB");
                static void Postfix(object __instance) {
                    var f = AccessTools.Field(__instance.GetType(), "nonExistentOnOutcome");
                }
            }
            """,
            encoding="utf-8",
        )
        out_bad = self.tmp / "attr_bad.json"
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            rc_bad = SMI.main(["verify-plugin", "--metadata-json", str(meta_path), "--plugin-cs", str(bad_cs), "--out-json", str(out_bad)])
        self.assertEqual(rc_bad, SMI.GATE_EXIT_CODE)
        rep_bad = json.loads(out_bad.read_text(encoding="utf-8"))
        targets = {e["target"] for e in rep_bad["errors"]}
        self.assertIn("DialogOutcome::outcomeFlags", targets)
        self.assertIn("DialogOutcome::nonExistentOnOutcome", targets)
        self.assertIn("MyGame.UI.ChildMenu::commonTitle", targets)
        self.assertIn("QuestContext::noA", targets)
        self.assertIn("QuestContext::noB", targets)

    def test_verify_plugin_zero_fp_guards_lexer_polymorphic_shared_handler_and_sibling_blocks(self) -> None:
        meta_path = self.tmp / "meta_fp.json"
        meta_path.write_text(json.dumps(_sample_metadata()), encoding="utf-8")

        # Must PASS with 0 errors despite:
        # 1) Char literals '"', '}' and verbatim path @"C:\dir\" before another method
        # 2) Fake AccessTools call inside a string literal
        # 3) Polymorphic UnityEngine.Component parameter calling panel.GetType()
        # 4) Shared handler bound to TWO different PatchMethod targets accessing a field on the FIRST target only
        # 5) Sibling if-blocks both declaring `var t = ...` with different types
        tricky_ok = self.tmp / "TrickyOk.cs"
        tricky_ok.write_text(
            r'''
            using HarmonyLib;
            using UnityEngine;
            using MyGame.UI;

            public class TrickyPlugin {
                private void Init() {
                    PatchMethod("DeckPanel", "LoadDeck", new[] { typeof(System.Collections.Generic.List<>).MakeGenericType(typeof(ItemData)) }, null, nameof(SharedHandler));
                    PatchMethod("OptionDropdown", "SetOptions", null, null, nameof(SharedHandler));
                }

                private static bool LexerStress(char c) {
                    string p = @"C:\dir\";
                    string fake = "AccessTools.Field(typeof(DialogOutcome), \"totallyFakeInString\")";
                    if (c == '"' || c == '}') return true;
                    return false;
                }

                private static void HelperOnBaseComponent(Component panel) {
                    // Runtime type of Component may be any derived MonoBehaviour -> must NOT false-positive!
                    var f = AccessTools.Field(panel.GetType(), "derivedRuntimeField");
                }

                private static void SharedHandler(object __instance) {
                    // Field exists on DeckPanel (first PatchMethod target), not on OptionDropdown (second target)
                    var f = AccessTools.Field(__instance.GetType(), "emptySlotText");
                }

                private static void SiblingScopes(bool flag) {
                    if (flag) {
                        var t = typeof(DialogOutcome);
                        var f1 = AccessTools.Field(t, "_quest");
                    }
                    if (!flag) {
                        var t = typeof(QuestContext);
                        var f2 = AccessTools.Field(t, "flags");
                    }
                }
            }
            ''',
            encoding="utf-8",
        )
        buf_out, buf_err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(buf_out), contextlib.redirect_stderr(buf_err):
            rc = SMI.main(["verify-plugin", "--metadata-json", str(meta_path), "--plugin-cs", str(tricky_ok)])
        self.assertEqual(rc, 0, msg=buf_err.getvalue())

        # Now verify that after LexerStress, a REAL broken field in a subsequent method IS STILL CAUGHT!
        tricky_bad = self.tmp / "TrickyBad.cs"
        tricky_bad.write_text(
            r'''
            using HarmonyLib;
            public class TrickyBadPlugin {
                private static bool LexerStress(char c) {
                    string p = @"C:\dir\";
                    if (c == '"' || c == '}') return true;
                    return false;
                }
                private static void AfterLexerStress() {
                    var bad = AccessTools.Field(typeof(DialogOutcome), "outcomeFlags");
                }
            }
            ''',
            encoding="utf-8",
        )
        out_tb = self.tmp / "tricky_bad.json"
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            rc_bad = SMI.main(["verify-plugin", "--metadata-json", str(meta_path), "--plugin-cs", str(tricky_bad), "--out-json", str(out_tb)])
        self.assertEqual(rc_bad, SMI.GATE_EXIT_CODE)
        rep_tb = json.loads(out_tb.read_text(encoding="utf-8"))
        self.assertEqual(rep_tb["errors"][0]["target"], "DialogOutcome::outcomeFlags")

    def test_find_mono_cecil_discovery_order(self) -> None:
        explicit = self.tmp / "explicit" / "Mono.Cecil.dll"
        explicit.parent.mkdir(parents=True)
        explicit.write_bytes(b"MZ")

        env_dll = self.tmp / "env" / "Mono.Cecil.dll"
        env_dll.parent.mkdir(parents=True)
        env_dll.write_bytes(b"MZ")

        game_root = self.tmp / "game"
        game_asm = game_root / "MyGame_Data" / "Managed" / "Assembly-CSharp.dll"
        bep_cecil = game_root / "BepInEx" / "core" / "Mono.Cecil.dll"
        game_asm.parent.mkdir(parents=True)
        bep_cecil.parent.mkdir(parents=True)
        game_asm.write_bytes(b"MZ")
        bep_cecil.write_bytes(b"MZ")

        local_tools = self.tmp / "lt"
        lt_dll = local_tools / "Mono.Cecil.dll"
        local_tools.mkdir(parents=True)
        lt_dll.write_bytes(b"MZ")

        nuget_root = self.tmp / "nuget"
        nuget_v1 = nuget_root / "mono.cecil" / "0.10.4" / "lib" / "net40" / "Mono.Cecil.dll"
        nuget_v2 = nuget_root / "mono.cecil" / "0.11.5" / "lib" / "net40" / "Mono.Cecil.dll"
        nuget_v1.parent.mkdir(parents=True)
        nuget_v2.parent.mkdir(parents=True)
        nuget_v1.write_bytes(b"MZ")
        nuget_v2.write_bytes(b"MZ")

        fake_script = self.tmp / "fake_repo" / "tools" / "unity" / "scan_mono_il.py"
        fake_script.parent.mkdir(parents=True)
        fake_script.write_text("", encoding="utf-8")

        with mock.patch.object(SMI, "__file__", str(fake_script)):
            # 1) Explicit --cecil beats env var
            with mock.patch.dict(os.environ, {"MONO_CECIL_DLL": str(env_dll)}, clear=False):
                self.assertEqual(SMI.find_mono_cecil(explicit, game_asm), explicit.resolve())

            # 2) MONO_CECIL_DLL env var beats BepInEx/core
            with mock.patch.dict(os.environ, {"MONO_CECIL_DLL": str(env_dll)}, clear=False):
                self.assertEqual(SMI.find_mono_cecil(None, game_asm), env_dll.resolve())

            # 3) Game BepInEx/core auto-discovery beats local_tools
            with mock.patch.dict(
                os.environ,
                {"MONO_CECIL_DLL": "", "LOCALIZATION_LOCAL_TOOLS_ROOT": str(local_tools), "NUGET_PACKAGES": str(nuget_root)},
                clear=False,
            ):
                self.assertEqual(SMI.find_mono_cecil(None, game_asm), bep_cecil.resolve())

            # 4) LOCALIZATION_LOCAL_TOOLS_ROOT fallback when no game BepInEx/core present
            with mock.patch.dict(
                os.environ,
                {"MONO_CECIL_DLL": "", "LOCALIZATION_LOCAL_TOOLS_ROOT": str(local_tools), "NUGET_PACKAGES": str(nuget_root)},
                clear=False,
            ):
                self.assertEqual(SMI.find_mono_cecil(None, None), lt_dll.resolve())

            # 5) NuGet cache picks highest version when earlier fallbacks absent
            with mock.patch.dict(
                os.environ,
                {"MONO_CECIL_DLL": "", "LOCALIZATION_LOCAL_TOOLS_ROOT": "", "NUGET_PACKAGES": str(nuget_root)},
                clear=False,
            ):
                self.assertEqual(SMI.find_mono_cecil(None, None), nuget_v2.resolve())


if __name__ == "__main__":
    unittest.main()
