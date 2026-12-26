#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""check_build_env.py、tools_lock.json 与 requirements-build.txt 离线单元测试。"""

from __future__ import annotations

import hashlib
import importlib.metadata
import json
import os
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from typing import Any

TESTS_DIR = Path(__file__).resolve().parent
BUILD_ENV_DIR = TESTS_DIR.parent / "build_env"
CHECK_SCRIPT = BUILD_ENV_DIR / "check_build_env.py"
REPO_LOCK = BUILD_ENV_DIR / "tools_lock.json"
REPO_REQS = BUILD_ENV_DIR / "requirements-build.txt"
REPO_README = BUILD_ENV_DIR / "README.md"

if str(BUILD_ENV_DIR) not in sys.path:
    sys.path.insert(0, str(BUILD_ENV_DIR))

import check_build_env as cbe  # noqa: E402


def _sha256_bytes(payload: bytes) -> str:
    return hashlib.sha256(payload).hexdigest().lower()


def _make_lock(tools: list[dict[str, Any]]) -> dict[str, Any]:
    return {
        "schema_version": 1,
        "local_tools_default_relpath": "tools/local_tools",
        "local_tools_env_var": "LOCALIZATION_LOCAL_TOOLS_ROOT",
        "tools": tools,
    }


def _make_tool(
    tool_id: str,
    relpath: str,
    env_var: str,
    expected_sha256: str | None,
    *,
    engines: list[str] | None = None,
    required: bool = True,
    required_for_engines: list[str] | None = None,
    path_candidates: list[str] | None = None,
    sha256_status: str | None = None,
) -> dict[str, Any]:
    entry: dict[str, Any] = {
        "id": tool_id,
        "name": f"Mock {tool_id}",
        "version": "1.0.0",
        "license": "MIT",
        "official_url": "https://example.invalid/releases/v1.0.0",
        "default_relpath": relpath,
        "env_var": env_var,
        "path_candidates": path_candidates if path_candidates is not None else [],
        "expected_sha256": expected_sha256,
        "sha256_status": sha256_status
        if sha256_status is not None
        else ("verified" if expected_sha256 is not None else "unpinned"),
        "engines": engines if engines is not None else ["common"],
        "required": required,
        "notes": "mock tool for unittest",
    }
    if required_for_engines is not None:
        entry["required_for_engines"] = required_for_engines
    return entry


def _fake_version_lookup(installed: dict[str, str]):
    norm_map = {k.lower(): v for k, v in installed.items()}

    def _lookup(pkg_name: str) -> str:
        key = pkg_name.lower()
        if key not in norm_map:
            raise importlib.metadata.PackageNotFoundError(pkg_name)
        return norm_map[key]

    return _lookup


class TestRepoBuildEnvArtifacts(unittest.TestCase):
    """验证仓库内真实的 tools_lock.json / requirements-build.txt / 脚本与文档合法性。"""

    def test_repo_tools_lock_schema_and_entries(self) -> None:
        lock_data = cbe.load_tools_lock(REPO_LOCK)
        self.assertEqual(lock_data["schema_version"], 1)
        self.assertEqual(lock_data["local_tools_default_relpath"], "tools/local_tools")
        self.assertEqual(lock_data["local_tools_env_var"], "LOCALIZATION_LOCAL_TOOLS_ROOT")
        default_root, default_src = cbe.resolve_local_tools_root(lock_data, REPO_LOCK, None, {})
        self.assertEqual(default_src, "default")
        self.assertEqual(default_root, (TESTS_DIR.parents[1] / "local_tools").resolve())

        tools_by_id = {t["id"]: t for t in lock_data["tools"]}
        for expected_id in ("xdelta3", "gdre_tools", "bepinex_5_x64"):
            self.assertIn(expected_id, tools_by_id)

        self.assertEqual(tools_by_id["xdelta3"]["env_var"], "LOCALIZATION_XDELTA3_PATH")
        self.assertEqual(tools_by_id["xdelta3"]["default_relpath"], "xdelta3/xdelta3.exe")
        self.assertFalse(tools_by_id["xdelta3"]["required"])

        self.assertEqual(tools_by_id["gdre_tools"]["env_var"], "LOCALIZATION_GDRE_PATH")
        self.assertEqual(tools_by_id["gdre_tools"]["default_relpath"], "gdre/gdre_tools.exe")

        self.assertEqual(tools_by_id["bepinex_5_x64"]["env_var"], "LOCALIZATION_BEPINEX5_ZIP")
        self.assertEqual(tools_by_id["bepinex_5_x64"]["default_relpath"], "bepinex/BepInEx_win_x64.zip")

        for tool in lock_data["tools"]:
            self.assertIn(tool["sha256_status"], ("verified", "unpinned"))
            if tool["sha256_status"] == "verified":
                self.assertIsNotNone(tool["expected_sha256"])
                self.assertRegex(tool["expected_sha256"], r"^[0-9a-f]{64}$")
            else:
                self.assertIsNone(tool["expected_sha256"])
            self.assertTrue(tool["official_url"].startswith("https://"))

    def test_repo_requirements_parse_and_engines(self) -> None:
        entries = cbe.parse_requirements_file(REPO_REQS)
        by_name = {e.name.lower(): e for e in entries}
        for pkg in ("fonttools", "zstandard", "unitypy", "pillow"):
            self.assertIn(pkg, by_name)
            self.assertTrue(by_name[pkg].specifiers, f"{pkg} 应配置版本约束")
        self.assertEqual(set(by_name["fonttools"].engines), {"godot", "renpy", "unity"})
        self.assertEqual(set(by_name["zstandard"].engines), {"godot"})
        self.assertEqual(set(by_name["unitypy"].engines), {"unity"})
        self.assertEqual(set(by_name["pillow"].engines), {"common"})

    def test_no_hardcoded_machine_paths(self) -> None:
        forbidden_patterns = (
            re.compile(r"(?<![A-Za-z0-9_])[A-Za-z]:\\"),
            re.compile(r"(?<![A-Za-z0-9_])[A-Za-z]:/"),
            re.compile(r"(?:^|[\s\"'/\\])home[/\\]", re.IGNORECASE),
            re.compile(r"(?:^|[\s\"'/\\])Users[/\\]", re.IGNORECASE),
        )
        for path in (REPO_LOCK, REPO_REQS, CHECK_SCRIPT, REPO_README):
            content = path.read_text(encoding="utf-8")
            for pat in forbidden_patterns:
                self.assertIsNone(
                    pat.search(content),
                    f"{path.name} 中不得出现机器专属绝对路径模式 {pat.pattern!r}",
                )


class TestVersionAndRequirementsParsing(unittest.TestCase):
    """覆盖 requirements-build.txt 解析与纯标准库 PEP 440 版本比较。"""

    def test_version_comparisons(self) -> None:
        cases = [
            ("4.63.0", ">=4.50.0,<5.0.0", True),
            ("4.50.0", ">=4.50.0,<5.0.0", True),
            ("5.0.0", ">=4.50.0,<5.0.0", False),
            ("4.49.9", ">=4.50.0", False),
            ("1.2.0", "==1.2", True),
            ("1.2.0", "==1.2.0", True),
            ("1.2.1", "==1.2.0", False),
            ("1.2.5", "==1.2.*", True),
            ("1.3.0", "==1.2.*", False),
            ("1.2.5", "!=1.2.*", False),
            ("1.3.0", "!=1.2.*", True),
            ("1.2.3", "~=1.2.0", True),
            ("1.3.0", "~=1.2.0", False),
            ("1.9.0", "~=1.2", True),
            ("2.0.0", "~=1.2", False),
            ("5.0.0.93", ">=5.0.0.90,<5.0.1", True),
            ("2026.7.19", ">=2026.7.0", True),
            ("1.0.0rc1", "<1.0.0", True),
            ("1.0.0.post1", ">1.0.0", True),
            ("1.0.0.dev0", "<1.0.0a1", True),
            ("1.0.0a1", "<1.0.0b1", True),
        ]
        for installed, spec_text, expected in cases:
            specs = cbe.parse_specifiers(spec_text)
            self.assertEqual(
                cbe.version_satisfies(installed, specs),
                expected,
                f"installed={installed} spec={spec_text} expected={expected}",
            )

    def test_requirements_file_parsing_and_strict_pkg_gate(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            req_file = tmp_path / "requirements-build.txt"
            req_file.write_text(
                "\n".join(
                    [
                        "# 注释行",
                        "# [engine:godot,renpy]",
                        "fonttools>=4.50.0,<5.0.0  # 字体",
                        "# [engine:unity]",
                        "UnityPy==1.25.3  # Unity 资源",
                        "# [engine:common]",
                        "Pillow~=12.0  # 截图",
                    ]
                ),
                encoding="utf-8",
            )
            lock_file = tmp_path / "tools_lock.json"
            lock_file.write_text(json.dumps(_make_lock([])), encoding="utf-8")

            # 全部满足
            res_ok = cbe.run_check(
                engine="all",
                lock_path=lock_file,
                requirements_path=req_file,
                local_tools_root=str(tmp_path / "local_tools"),
                strict=True,
                env={},
                version_lookup=_fake_version_lookup(
                    {"fonttools": "4.63.0", "UnityPy": "1.25.3", "Pillow": "12.3.0"}
                ),
                which_fn=lambda _: None,
                python_version_info=(3, 12, 4),
            )
            self.assertEqual(res_ok["exit_code"], 0)
            self.assertEqual(res_ok["overall_status"], "ok")
            self.assertEqual(res_ok["summary"]["packages_ok"], 3)

            # 版本不满足 -> strict 返回 1，非 strict 返回 0
            res_mismatch_strict = cbe.run_check(
                engine="unity",
                lock_path=lock_file,
                requirements_path=req_file,
                local_tools_root=str(tmp_path / "local_tools"),
                strict=True,
                env={},
                version_lookup=_fake_version_lookup({"UnityPy": "1.24.0", "Pillow": "12.3.0"}),
                which_fn=lambda _: None,
                python_version_info=(3, 12, 4),
            )
            self.assertEqual(res_mismatch_strict["exit_code"], 1)
            self.assertEqual(res_mismatch_strict["summary"]["packages_version_mismatch"], 1)
            # fonttools 仅属 godot/renpy，不应出现在 unity 过滤结果中
            pkg_names = [p["name"] for p in res_mismatch_strict["python_packages"]]
            self.assertEqual(pkg_names, ["UnityPy", "Pillow"])

            # 缺失包 -> strict 返回 1
            res_missing = cbe.run_check(
                engine="renpy",
                lock_path=lock_file,
                requirements_path=req_file,
                local_tools_root=str(tmp_path / "local_tools"),
                strict=True,
                env={},
                version_lookup=_fake_version_lookup({"Pillow": "12.3.0"}),
                which_fn=lambda _: None,
                python_version_info=(3, 12, 4),
            )
            self.assertEqual(res_missing["exit_code"], 1)
            self.assertEqual(res_missing["summary"]["packages_missing"], 1)


class TestExternalToolsDiscoveryAndHashing(unittest.TestCase):
    """覆盖 local_tools 命中、环境变量覆盖、PATH 兜底、哈希篡改与引擎过滤。"""

    def test_local_tools_hit_and_hash_ok(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            local_tools = tmp_path / "local_tools"
            bin_path = local_tools / "xdelta3" / "xdelta3.exe"
            bin_path.parent.mkdir(parents=True, exist_ok=True)
            payload = b"mock-xdelta3-clean-binary-v3.0.11"
            bin_path.write_bytes(payload)

            lock_file = tmp_path / "tools_lock.json"
            lock_file.write_text(
                json.dumps(
                    _make_lock(
                        [
                            _make_tool(
                                "xdelta3",
                                "xdelta3/xdelta3.exe",
                                "LOCALIZATION_XDELTA3_PATH",
                                _sha256_bytes(payload),
                                engines=["common", "unity", "godot"],
                                required=True,
                            )
                        ]
                    )
                ),
                encoding="utf-8",
            )
            req_file = tmp_path / "requirements-build.txt"
            req_file.write_text("", encoding="utf-8")

            res = cbe.run_check(
                engine="all",
                lock_path=lock_file,
                requirements_path=req_file,
                local_tools_root=str(local_tools),
                strict=True,
                env={},
                version_lookup=_fake_version_lookup({}),
                which_fn=lambda _: None,
                python_version_info=(3, 12, 0),
            )
            self.assertEqual(res["exit_code"], 0)
            self.assertEqual(res["overall_status"], "ok")
            t0 = res["external_tools"][0]
            self.assertEqual(t0["status"], "ok")
            self.assertEqual(t0["source"], "local_tools")
            self.assertEqual(Path(t0["resolved_path"]), bin_path.resolve())
            self.assertEqual(t0["actual_sha256"], _sha256_bytes(payload))

    def test_unpinned_tool_reports_ok_unpinned(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            local_tools = tmp_path / "local_tools"
            bin_path = local_tools / "sample" / "sample.exe"
            bin_path.parent.mkdir(parents=True, exist_ok=True)
            payload = b"unpinned-binary-content"
            bin_path.write_bytes(payload)

            lock_file = tmp_path / "tools_lock.json"
            lock_file.write_text(
                json.dumps(
                    _make_lock(
                        [
                            _make_tool(
                                "sample",
                                "sample/sample.exe",
                                "LOCALIZATION_SAMPLE_PATH",
                                None,
                                engines=["common"],
                                required=True,
                                sha256_status="unpinned",
                            )
                        ]
                    )
                ),
                encoding="utf-8",
            )
            req_file = tmp_path / "requirements-build.txt"
            req_file.write_text("", encoding="utf-8")

            res = cbe.run_check(
                engine="common",
                lock_path=lock_file,
                requirements_path=req_file,
                local_tools_root=str(local_tools),
                strict=True,
                env={},
                version_lookup=_fake_version_lookup({}),
                which_fn=lambda _: None,
                python_version_info=(3, 12, 0),
            )
            self.assertEqual(res["exit_code"], 0)
            self.assertEqual(res["external_tools"][0]["status"], "ok_unpinned")
            self.assertEqual(res["external_tools"][0]["actual_sha256"], _sha256_bytes(payload))

    def test_env_var_overrides_local_tools(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            local_tools = tmp_path / "local_tools"
            local_bin = local_tools / "gdre" / "gdre_tools.exe"
            local_bin.parent.mkdir(parents=True, exist_ok=True)
            local_bin.write_bytes(b"stale-local-binary")

            override_bin = tmp_path / "custom_override" / "gdre_tools.exe"
            override_bin.parent.mkdir(parents=True, exist_ok=True)
            good_payload = b"verified-override-gdre-binary"
            override_bin.write_bytes(good_payload)

            lock_file = tmp_path / "tools_lock.json"
            lock_file.write_text(
                json.dumps(
                    _make_lock(
                        [
                            _make_tool(
                                "gdre_tools",
                                "gdre/gdre_tools.exe",
                                "LOCALIZATION_GDRE_PATH",
                                _sha256_bytes(good_payload),
                                engines=["godot"],
                                required=True,
                            )
                        ]
                    )
                ),
                encoding="utf-8",
            )
            req_file = tmp_path / "requirements-build.txt"
            req_file.write_text("", encoding="utf-8")

            res = cbe.run_check(
                engine="godot",
                lock_path=lock_file,
                requirements_path=req_file,
                local_tools_root=str(local_tools),
                strict=True,
                env={"LOCALIZATION_GDRE_PATH": str(override_bin)},
                version_lookup=_fake_version_lookup({}),
                which_fn=lambda _: None,
                python_version_info=(3, 12, 0),
            )
            self.assertEqual(res["exit_code"], 0)
            t0 = res["external_tools"][0]
            self.assertEqual(t0["status"], "ok")
            self.assertEqual(t0["source"], "env")
            self.assertEqual(Path(t0["resolved_path"]), override_bin.resolve())

    def test_local_tools_root_env_var_and_path_fallback(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            env_root = tmp_path / "env_local_tools"
            bin_a = env_root / "a" / "tool_a.exe"
            bin_a.parent.mkdir(parents=True, exist_ok=True)
            payload_a = b"tool-a-payload"
            bin_a.write_bytes(payload_a)

            bin_b = tmp_path / "on_path" / "tool_b.exe"
            bin_b.parent.mkdir(parents=True, exist_ok=True)
            payload_b = b"tool-b-payload"
            bin_b.write_bytes(payload_b)

            lock_file = tmp_path / "tools_lock.json"
            lock_file.write_text(
                json.dumps(
                    _make_lock(
                        [
                            _make_tool(
                                "tool_a",
                                "a/tool_a.exe",
                                "ENV_TOOL_A",
                                _sha256_bytes(payload_a),
                                engines=["common"],
                                required=True,
                            ),
                            _make_tool(
                                "tool_b",
                                "b/tool_b.exe",
                                "ENV_TOOL_B",
                                _sha256_bytes(payload_b),
                                engines=["common"],
                                required=True,
                                path_candidates=["tool_b.exe"],
                            ),
                        ]
                    )
                ),
                encoding="utf-8",
            )
            req_file = tmp_path / "requirements-build.txt"
            req_file.write_text("", encoding="utf-8")

            res = cbe.run_check(
                engine="common",
                lock_path=lock_file,
                requirements_path=req_file,
                local_tools_root=None,
                strict=True,
                env={"LOCALIZATION_LOCAL_TOOLS_ROOT": str(env_root)},
                version_lookup=_fake_version_lookup({}),
                which_fn=lambda name: str(bin_b) if name == "tool_b.exe" else None,
                python_version_info=(3, 12, 0),
            )
            self.assertEqual(res["exit_code"], 0)
            self.assertEqual(res["local_tools_root_source"], "env")
            by_id = {t["id"]: t for t in res["external_tools"]}
            self.assertEqual(by_id["tool_a"]["source"], "local_tools")
            self.assertEqual(by_id["tool_b"]["source"], "path")

    def test_tampered_binary_hash_mismatch_returns_error_code_2(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            local_tools = tmp_path / "local_tools"
            bin_path = local_tools / "xdelta3" / "xdelta3.exe"
            bin_path.parent.mkdir(parents=True, exist_ok=True)
            expected_payload = b"official-xdelta3-bytes"
            tampered_payload = b"TAMPERED-xdelta3-bytes!"
            bin_path.write_bytes(tampered_payload)

            lock_file = tmp_path / "tools_lock.json"
            lock_file.write_text(
                json.dumps(
                    _make_lock(
                        [
                            _make_tool(
                                "xdelta3",
                                "xdelta3/xdelta3.exe",
                                "LOCALIZATION_XDELTA3_PATH",
                                _sha256_bytes(expected_payload),
                                engines=["common"],
                                required=False,
                                required_for_engines=[],
                            )
                        ]
                    )
                ),
                encoding="utf-8",
            )
            req_file = tmp_path / "requirements-build.txt"
            req_file.write_text("", encoding="utf-8")

            for strict_flag in (False, True):
                res = cbe.run_check(
                    engine="common",
                    lock_path=lock_file,
                    requirements_path=req_file,
                    local_tools_root=str(local_tools),
                    strict=strict_flag,
                    env={},
                    version_lookup=_fake_version_lookup({}),
                    which_fn=lambda _: None,
                    python_version_info=(3, 12, 0),
                )
                self.assertEqual(res["exit_code"], 2, f"strict={strict_flag} 时哈希不匹配应返回 2")
                self.assertEqual(res["overall_status"], "error")
                self.assertEqual(res["external_tools"][0]["status"], "hash_mismatch")
                report = cbe.format_human_report(res)
                self.assertIn("[ERROR]", report)
                self.assertIn(_sha256_bytes(expected_payload), report)
                self.assertIn(_sha256_bytes(tampered_payload), report)

    def test_engine_filtering_and_strict_exit_codes(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            lock_file = tmp_path / "tools_lock.json"
            lock_file.write_text(
                json.dumps(
                    _make_lock(
                        [
                            _make_tool(
                                "xdelta3",
                                "xdelta3/xdelta3.exe",
                                "ENV_XD",
                                "0" * 64,
                                engines=["common", "unity", "godot"],
                                required=False,
                                required_for_engines=[],
                            ),
                            _make_tool(
                                "gdre_tools",
                                "gdre/gdre_tools.exe",
                                "ENV_GDRE",
                                "1" * 64,
                                engines=["godot"],
                                required=True,
                                required_for_engines=["godot"],
                            ),
                            _make_tool(
                                "bepinex_5_x64",
                                "bepinex/BepInEx_win_x64.zip",
                                "ENV_BEP",
                                "2" * 64,
                                engines=["unity"],
                                required=True,
                                required_for_engines=["unity"],
                            ),
                        ]
                    )
                ),
                encoding="utf-8",
            )
            req_file = tmp_path / "requirements-build.txt"
            req_file.write_text("", encoding="utf-8")
            empty_root = str(tmp_path / "empty_local_tools")

            # godot 非 strict：缺必选工具仅告警，退出码 0，且不含 unity 工具
            res_godot = cbe.run_check(
                engine="godot",
                lock_path=lock_file,
                requirements_path=req_file,
                local_tools_root=empty_root,
                strict=False,
                env={},
                version_lookup=_fake_version_lookup({}),
                which_fn=lambda _: None,
                python_version_info=(3, 12, 0),
            )
            self.assertEqual(res_godot["exit_code"], 0)
            self.assertEqual([t["id"] for t in res_godot["external_tools"]], ["xdelta3", "gdre_tools"])
            self.assertEqual(res_godot["summary"]["tools_missing_required"], 1)
            self.assertEqual(res_godot["summary"]["tools_missing_optional"], 1)

            # godot + strict：缺 gdre_tools -> 退出码 1
            res_godot_strict = cbe.run_check(
                engine="godot",
                lock_path=lock_file,
                requirements_path=req_file,
                local_tools_root=empty_root,
                strict=True,
                env={},
                version_lookup=_fake_version_lookup({}),
                which_fn=lambda _: None,
                python_version_info=(3, 12, 0),
            )
            self.assertEqual(res_godot_strict["exit_code"], 1)

            # common + strict：仅有可选 xdelta3 -> 退出码 0
            res_common_strict = cbe.run_check(
                engine="common",
                lock_path=lock_file,
                requirements_path=req_file,
                local_tools_root=empty_root,
                strict=True,
                env={},
                version_lookup=_fake_version_lookup({}),
                which_fn=lambda _: None,
                python_version_info=(3, 12, 0),
            )
            self.assertEqual(res_common_strict["exit_code"], 0)
            self.assertEqual([t["id"] for t in res_common_strict["external_tools"]], ["xdelta3"])

            # renpy + strict：仅有可选 common xdelta3 -> 退出码 0
            res_renpy_strict = cbe.run_check(
                engine="renpy",
                lock_path=lock_file,
                requirements_path=req_file,
                local_tools_root=empty_root,
                strict=True,
                env={},
                version_lookup=_fake_version_lookup({}),
                which_fn=lambda _: None,
                python_version_info=(3, 12, 0),
            )
            self.assertEqual(res_renpy_strict["exit_code"], 0)


class TestCLISubprocess(unittest.TestCase):
    """端到端验证 CLI 参数、--json 结构与进程退出码。"""

    def test_cli_json_and_exit_codes(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            local_tools = tmp_path / "local_tools"
            bin_path = local_tools / "xdelta3" / "xdelta3.exe"
            bin_path.parent.mkdir(parents=True, exist_ok=True)
            good_bytes = b"clean-cli-test-binary"
            bin_path.write_bytes(good_bytes)

            lock_file = tmp_path / "tools_lock.json"
            lock_file.write_text(
                json.dumps(
                    _make_lock(
                        [
                            _make_tool(
                                "xdelta3",
                                "xdelta3/xdelta3.exe",
                                "LOCALIZATION_XDELTA3_PATH",
                                _sha256_bytes(good_bytes),
                                engines=["common", "godot"],
                                required=True,
                            )
                        ]
                    )
                ),
                encoding="utf-8",
            )
            req_file = tmp_path / "requirements-build.txt"
            req_file.write_text("", encoding="utf-8")

            clean_env = {
                k: v
                for k, v in os.environ.items()
                if not k.startswith("LOCALIZATION_")
            }

            # 1. 正常命中 -> 退出码 0 + 合法 JSON
            proc_ok = subprocess.run(
                [
                    sys.executable,
                    "-B",
                    str(CHECK_SCRIPT),
                    "--engine",
                    "godot",
                    "--lock",
                    str(lock_file),
                    "--requirements",
                    str(req_file),
                    "--local-tools-root",
                    str(local_tools),
                    "--strict",
                    "--json",
                ],
                capture_output=True,
                text=True,
                encoding="utf-8",
                env=clean_env,
                check=False,
            )
            self.assertEqual(proc_ok.returncode, 0, proc_ok.stderr)
            payload = json.loads(proc_ok.stdout)
            for key in (
                "schema_version",
                "engine",
                "strict",
                "overall_status",
                "exit_code",
                "local_tools_root",
                "runtime",
                "python_packages",
                "external_tools",
                "summary",
                "suggestions",
            ):
                self.assertIn(key, payload)
            self.assertEqual(payload["overall_status"], "ok")
            self.assertEqual(payload["external_tools"][0]["status"], "ok")

            # 2. 篡改二进制 -> 退出码 2（即使不传 --strict）
            bin_path.write_bytes(b"corrupted-cli-test-binary")
            proc_bad = subprocess.run(
                [
                    sys.executable,
                    "-B",
                    str(CHECK_SCRIPT),
                    "--engine",
                    "godot",
                    "--lock",
                    str(lock_file),
                    "--requirements",
                    str(req_file),
                    "--local-tools-root",
                    str(local_tools),
                    "--json",
                ],
                capture_output=True,
                text=True,
                encoding="utf-8",
                env=clean_env,
                check=False,
            )
            self.assertEqual(proc_bad.returncode, 2, proc_bad.stderr)
            bad_payload = json.loads(proc_bad.stdout)
            self.assertEqual(bad_payload["overall_status"], "error")
            self.assertEqual(bad_payload["external_tools"][0]["status"], "hash_mismatch")


if __name__ == "__main__":
    unittest.main()
