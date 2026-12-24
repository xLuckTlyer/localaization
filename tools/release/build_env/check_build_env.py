#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""本地化开发者构建环境 10 秒离线自检器（纯 Python 3 标准库零依赖）。

功能边界：
- 严格只读：绝不执行 pip install、绝不联网下载、绝不写入或修改磁盘上的任何文件。
- 开发者端专用：玩家端严禁要求 Python/pip，共享纯文本翻译产线 tools/mt/ 保持零依赖。
- 校验项目：
  1. Python 运行时版本（支持 3.9+，建议 >= 3.10）
  2. Windows PowerShell 5.1 (powershell) 与 PowerShell 7+ (pwsh) 可用性（shutil.which）
  3. requirements-build.txt 中各引擎 Python 构建依赖及 PEP 440 版本约束
  4. tools_lock.json 中外部构建二进制的定位与流式 SHA-256 完整性校验

退出码契约：
- 0：检查通过（非 --strict 模式下允许未放置的缺失项，仅输出提示与补装建议）
- 1：--strict 模式下存在所选引擎的必选项缺失或版本不满足
- 2：完整性或配置错误（发现已放置工具的 SHA-256 与 tools_lock.json 不匹配即 hash_mismatch，
     无论是否启用 --strict 均标记 ERROR 并返回 2；或锁文件/依赖清单读取解析失败）
"""

from __future__ import annotations

import argparse
import hashlib
import importlib.metadata
import json
import os
import re
import shutil
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Mapping, Sequence

VALID_ENGINES = ("all", "common", "unity", "godot", "renpy")
MIN_SUPPORTED_PYTHON = (3, 9)
RECOMMENDED_PYTHON = (3, 10)
SHA256_CHUNK_SIZE = 1024 * 1024  # 1 MiB

_ENGINE_TAG_RE = re.compile(r"^\s*#\s*\[engine\s*:\s*([^\]]+)\]", re.IGNORECASE)
_REQ_LINE_RE = re.compile(r"^\s*([A-Za-z0-9][A-Za-z0-9._-]*)(?:\[[^\]]*\])?\s*(.*?)\s*$")
_SPEC_ITEM_RE = re.compile(r"^\s*(===|==|!=|<=|>=|~=|<|>)\s*([^\s,]+)\s*$")
_PEP440_RE = re.compile(
    r"^\s*"
    r"(?:(?P<epoch>\d+)!)?"
    r"(?P<release>\d+(?:\.\d+)*)"
    r"(?:[-_.]?(?P<pre_l>alpha|beta|preview|pre|rc|a|b|c)[-_.]?(?P<pre_n>\d+)?)?"
    r"(?:[-_.]?(?P<post_l>post|rev|r)[-_.]?(?P<post_n>\d+)?)?"
    r"(?:[-_.]?(?P<dev_l>dev)[-_.]?(?P<dev_n>\d+)?)?"
    r"(?:\+(?P<local>[A-Za-z0-9._-]+))?"
    r"\s*$",
    re.IGNORECASE,
)
_PRE_LABEL_ORDER = {
    "a": 0,
    "alpha": 0,
    "b": 1,
    "beta": 1,
    "c": 2,
    "rc": 2,
    "pre": 2,
    "preview": 2,
}
_SHA256_HEX_RE = re.compile(r"^[0-9a-f]{64}$")


@dataclass(frozen=True)
class ParsedVersion:
    raw: str
    epoch: int
    raw_release: tuple[int, ...]
    release: tuple[int, ...]
    pre: tuple[int, int] | None
    post: int | None
    dev: int | None
    local: str | None

    def sort_key(self) -> tuple[Any, ...]:
        if self.pre is None and self.post is None and self.dev is not None:
            stage = -2
        elif self.pre is not None:
            stage = -1
        elif self.post is not None:
            stage = 1
        else:
            stage = 0
        return (
            self.epoch,
            self.release,
            stage,
            self.pre if self.pre is not None else (0, 0),
            1 if self.post is not None else 0,
            self.post if self.post is not None else 0,
            -1 if self.dev is not None else 0,
            self.dev if self.dev is not None else 0,
        )


@dataclass(frozen=True)
class RequirementEntry:
    name: str
    spec: str
    specifiers: tuple[tuple[str, str], ...]
    engines: tuple[str, ...]
    required: bool
    note: str
    line_no: int


def _trim_trailing_zeros(nums: Sequence[int]) -> tuple[int, ...]:
    trimmed = list(nums)
    while len(trimmed) > 1 and trimmed[-1] == 0:
        trimmed.pop()
    return tuple(trimmed)


def parse_version(version_str: str) -> ParsedVersion:
    """解析常见 PEP 440 版本号（纯标准库实现）。"""
    match = _PEP440_RE.match(version_str)
    if not match:
        raise ValueError(f"无法解析版本号: {version_str!r}")
    epoch = int(match.group("epoch") or 0)
    raw_release = tuple(int(part) for part in match.group("release").split("."))
    release = _trim_trailing_zeros(raw_release)

    pre: tuple[int, int] | None = None
    if match.group("pre_l"):
        pre_label = match.group("pre_l").lower()
        pre_num = int(match.group("pre_n") or 0)
        pre = (_PRE_LABEL_ORDER[pre_label], pre_num)

    post: int | None = None
    if match.group("post_l"):
        post = int(match.group("post_n") or 0)

    dev: int | None = None
    if match.group("dev_l"):
        dev = int(match.group("dev_n") or 0)

    local = match.group("local")
    return ParsedVersion(
        raw=version_str.strip(),
        epoch=epoch,
        raw_release=raw_release,
        release=release,
        pre=pre,
        post=post,
        dev=dev,
        local=local,
    )


def _matches_wildcard_prefix(installed: ParsedVersion, epoch: int, prefix: tuple[int, ...]) -> bool:
    if installed.epoch != epoch:
        return False
    padded = list(installed.raw_release)
    if len(padded) < len(prefix):
        padded.extend([0] * (len(prefix) - len(padded)))
    return tuple(padded[: len(prefix)]) == prefix


def parse_specifiers(spec_str: str) -> tuple[tuple[str, str], ...]:
    """解析逗号分隔的版本约束列表，如 '>=4.50.0,<5.0.0'。"""
    cleaned = spec_str.strip()
    if not cleaned:
        return ()
    result: list[tuple[str, str]] = []
    for raw_part in cleaned.split(","):
        part = raw_part.strip()
        if not part:
            continue
        match = _SPEC_ITEM_RE.match(part)
        if not match:
            raise ValueError(f"无效的版本约束项: {part!r}")
        op, ver_text = match.group(1), match.group(2)
        if op == "===":
            result.append((op, ver_text))
            continue
        if ver_text.endswith(".*"):
            if op not in ("==", "!="):
                raise ValueError(f"通配符 '.*' 仅支持 == 或 !=: {part!r}")
            parse_version(ver_text[:-2])
        else:
            parsed = parse_version(ver_text)
            if op == "~=" and len(parsed.raw_release) < 2:
                raise ValueError(f"兼容版本约束 '~=' 至少需要两段版本号: {part!r}")
        result.append((op, ver_text))
    return tuple(result)


def version_satisfies(installed_str: str, specifiers: Sequence[tuple[str, str]]) -> bool:
    """判断已安装版本是否满足所有版本约束。"""
    if not specifiers:
        return True
    installed = parse_version(installed_str)
    inst_key = installed.sort_key()

    for op, ver_text in specifiers:
        if op == "===":
            if installed.raw != ver_text:
                return False
            continue
        if ver_text.endswith(".*"):
            prefix_ver = parse_version(ver_text[:-2])
            matched = _matches_wildcard_prefix(installed, prefix_ver.epoch, prefix_ver.raw_release)
            if op == "==" and not matched:
                return False
            if op == "!=" and matched:
                return False
            continue

        target = parse_version(ver_text)
        target_key = target.sort_key()

        if op == "==":
            if inst_key != target_key:
                return False
        elif op == "!=":
            if inst_key == target_key:
                return False
        elif op == ">=":
            if inst_key < target_key:
                return False
        elif op == "<=":
            if inst_key > target_key:
                return False
        elif op == ">":
            if inst_key <= target_key:
                return False
        elif op == "<":
            if inst_key >= target_key:
                return False
        elif op == "~=":
            if inst_key < target_key:
                return False
            prefix = target.raw_release[:-1]
            if not _matches_wildcard_prefix(installed, target.epoch, prefix):
                return False
        else:
            raise ValueError(f"不支持的版本运算符: {op!r}")
    return True


def parse_requirements_file(req_path: Path) -> list[RequirementEntry]:
    """解析带 `# [engine:...]` 分组注释的 requirements-build.txt。"""
    text = req_path.read_text(encoding="utf-8-sig")
    entries: list[RequirementEntry] = []
    current_engines: tuple[str, ...] = ("common",)

    for line_no, raw_line in enumerate(text.splitlines(), start=1):
        stripped = raw_line.strip()
        if not stripped:
            continue
        tag_match = _ENGINE_TAG_RE.match(raw_line)
        if tag_match:
            parsed_engines = tuple(
                e.strip().lower() for e in tag_match.group(1).split(",") if e.strip()
            )
            if not parsed_engines:
                raise ValueError(f"{req_path}:{line_no}: 空的引擎标签")
            current_engines = parsed_engines
            continue
        if stripped.startswith("#"):
            continue
        if stripped.startswith("-"):
            # 忽略 pip 选项行（本清单默认不使用）
            continue

        # 拆分行内注释
        if "#" in raw_line:
            req_part, note_part = raw_line.split("#", 1)
            note = note_part.strip()
        else:
            req_part = raw_line
            note = ""

        # 去掉可选环境标记（若有）
        req_core = req_part.split(";", 1)[0].strip()
        if not req_core:
            continue

        match = _REQ_LINE_RE.match(req_core)
        if not match:
            raise ValueError(f"{req_path}:{line_no}: 无法解析依赖行 {raw_line!r}")

        pkg_name = match.group(1)
        spec_text = match.group(2).strip()
        specifiers = parse_specifiers(spec_text)
        required = "[optional]" not in note.lower()

        entries.append(
            RequirementEntry(
                name=pkg_name,
                spec=spec_text,
                specifiers=specifiers,
                engines=current_engines,
                required=required,
                note=note,
                line_no=line_no,
            )
        )
    return entries


def load_tools_lock(lock_path: Path) -> dict[str, Any]:
    """加载并校验 tools_lock.json 基本结构。"""
    data = json.loads(lock_path.read_text(encoding="utf-8-sig"))
    if not isinstance(data, dict):
        raise ValueError("tools_lock.json 根节点必须为 JSON 对象")
    if data.get("schema_version") != 1:
        raise ValueError(f"不支持的 tools_lock.json schema_version: {data.get('schema_version')!r}")
    tools = data.get("tools")
    if not isinstance(tools, list):
        raise ValueError("tools_lock.json 的 tools 字段必须为数组")

    required_fields = (
        "id",
        "name",
        "version",
        "license",
        "official_url",
        "default_relpath",
        "env_var",
        "path_candidates",
        "expected_sha256",
        "sha256_status",
        "engines",
        "required",
        "notes",
    )
    for idx, tool in enumerate(tools):
        if not isinstance(tool, dict):
            raise ValueError(f"tools[{idx}] 必须为对象")
        for field in required_fields:
            if field not in tool:
                raise ValueError(f"tools[{idx}] 缺少必填字段 {field!r}")
        relpath = tool["default_relpath"]
        if not isinstance(relpath, str) or not relpath.strip():
            raise ValueError(f"tools[{idx}].default_relpath 必须为非空相对路径")
        rel_obj = Path(relpath)
        if rel_obj.is_absolute() or ".." in rel_obj.parts or ":" in relpath:
            raise ValueError(f"tools[{idx}].default_relpath 禁止使用绝对路径或越界路径: {relpath!r}")
        expected_sha = tool["expected_sha256"]
        if expected_sha is not None:
            if not isinstance(expected_sha, str) or not _SHA256_HEX_RE.match(expected_sha.lower()):
                raise ValueError(f"tools[{idx}].expected_sha256 格式无效: {expected_sha!r}")
    return data


def _is_engine_applicable(item_engines: Sequence[str], selected_engine: str) -> bool:
    normalized = {e.strip().lower() for e in item_engines if e and e.strip()}
    if selected_engine == "all":
        return True
    if selected_engine == "common":
        return "common" in normalized
    return selected_engine in normalized or "common" in normalized


def _is_tool_required(tool: Mapping[str, Any], selected_engine: str) -> bool:
    req_engines = tool.get("required_for_engines")
    if isinstance(req_engines, list):
        normalized = {str(e).strip().lower() for e in req_engines if str(e).strip()}
        if selected_engine == "all":
            return len(normalized) > 0
        if selected_engine == "common":
            return "common" in normalized
        return selected_engine in normalized or "common" in normalized
    return bool(tool.get("required", False))


def _infer_repo_root(lock_path: Path) -> Path:
    """根据锁文件或脚本自身位置推断仓库根（绝不硬编码本机路径）。"""
    for anchor in (lock_path.resolve(), Path(__file__).resolve()):
        for parent in anchor.parents:
            if parent.name == "tools" and (parent / "release").is_dir():
                return parent.parent
    script_resolved = Path(__file__).resolve()
    if len(script_resolved.parents) > 3:
        return script_resolved.parents[3]
    return script_resolved.parent


def _default_local_tools_dir() -> Path:
    """默认仓内 local_tools 目录：从 tools/release/build_env/check_build_env.py 向上两级到 tools/local_tools。"""
    script_resolved = Path(__file__).resolve()
    if len(script_resolved.parents) > 2:
        return (script_resolved.parents[2] / "local_tools").resolve()
    return (script_resolved.parent / "local_tools").resolve()


def resolve_local_tools_root(
    lock_data: Mapping[str, Any],
    lock_path: Path,
    cli_local_tools_root: str | None,
    env: Mapping[str, str],
) -> tuple[Path, str]:
    """按优先级确定 local_tools 根目录：CLI 参数 > 环境变量 > 仓库默认相对路径。"""
    if cli_local_tools_root:
        return Path(cli_local_tools_root).expanduser().resolve(), "cli"

    env_var_name = str(lock_data.get("local_tools_env_var") or "LOCALIZATION_LOCAL_TOOLS_ROOT")
    env_val = env.get(env_var_name, "").strip()
    if env_val:
        return Path(env_val).expanduser().resolve(), "env"

    default_rel = str(lock_data.get("local_tools_default_relpath") or "tools/local_tools")
    if default_rel.replace("\\", "/").strip("/") == "tools/local_tools":
        for parent in lock_path.resolve().parents:
            if parent.name == "tools" and (parent / "release").is_dir():
                return (parent / "local_tools").resolve(), "default"
        return _default_local_tools_dir(), "default"
    repo_root = _infer_repo_root(lock_path)
    return (repo_root / default_rel).resolve(), "default"


def compute_sha256_streaming(file_path: Path) -> tuple[str, int]:
    """流式计算文件 SHA-256 与字节大小（只读）。"""
    digest = hashlib.sha256()
    total = 0
    with file_path.open("rb") as fh:
        while True:
            chunk = fh.read(SHA256_CHUNK_SIZE)
            if not chunk:
                break
            digest.update(chunk)
            total += len(chunk)
    return digest.hexdigest().lower(), total


def _default_version_lookup(pkg_name: str) -> str:
    return importlib.metadata.version(pkg_name)


def check_tool_entry(
    tool: Mapping[str, Any],
    local_tools_root: Path,
    selected_engine: str,
    env: Mapping[str, str],
    which_fn: Callable[[str], str | None],
) -> dict[str, Any]:
    """定位单个外部构建工具并执行 SHA-256 校验（纯只读）。"""
    env_var = str(tool["env_var"])
    default_relpath = str(tool["default_relpath"])
    path_candidates = [str(c) for c in tool.get("path_candidates", [])]
    expected_sha = tool["expected_sha256"]
    expected_sha_norm = expected_sha.lower() if isinstance(expected_sha, str) else None
    is_required = _is_tool_required(tool, selected_engine)

    source: str | None = None
    resolved_path: Path | None = None
    warnings: list[str] = []

    # 1. 专属环境变量
    env_val = env.get(env_var, "").strip()
    if env_val:
        env_path = Path(env_val).expanduser()
        if env_path.is_file():
            source = "env"
            resolved_path = env_path.resolve()
        else:
            warnings.append(f"环境变量 {env_var} 已设置但目标文件不存在: {env_val}")

    # 2. <local_tools_root>/<default_relpath>
    if resolved_path is None:
        local_candidate = local_tools_root / default_relpath
        if local_candidate.is_file():
            source = "local_tools"
            resolved_path = local_candidate.resolve()

    # 3. PATH (shutil.which)
    if resolved_path is None:
        for cand in path_candidates:
            hit = which_fn(cand)
            if hit:
                hit_path = Path(hit)
                if hit_path.is_file():
                    source = "path"
                    resolved_path = hit_path.resolve()
                    break

    actual_sha: str | None = None
    size_bytes: int | None = None

    if resolved_path is None:
        status = "missing"
    else:
        actual_sha, size_bytes = compute_sha256_streaming(resolved_path)
        if expected_sha_norm is None:
            status = "ok_unpinned"
        elif actual_sha == expected_sha_norm:
            status = "ok"
        else:
            status = "hash_mismatch"

    return {
        "id": str(tool["id"]),
        "name": str(tool["name"]),
        "version": str(tool["version"]),
        "license": str(tool["license"]),
        "official_url": str(tool["official_url"]),
        "engines": [str(e) for e in tool["engines"]],
        "role": str(tool.get("role") or ""),
        "required": is_required,
        "env_var": env_var,
        "default_relpath": default_relpath,
        "expected_sha256": expected_sha_norm,
        "sha256_status": str(tool["sha256_status"]),
        "actual_sha256": actual_sha,
        "size_bytes": size_bytes,
        "source": source,
        "resolved_path": str(resolved_path) if resolved_path is not None else None,
        "status": status,
        "warnings": warnings,
        "notes": str(tool.get("notes") or ""),
    }


def run_check(
    engine: str = "all",
    lock_path: Path | None = None,
    requirements_path: Path | None = None,
    local_tools_root: str | None = None,
    strict: bool = False,
    *,
    env: Mapping[str, str] | None = None,
    version_lookup: Callable[[str], str] | None = None,
    which_fn: Callable[[str], str | None] | None = None,
    python_version_info: tuple[int, int, int] | None = None,
) -> dict[str, Any]:
    """执行完整离线构建环境自检并返回结构化结果字典。"""
    if engine not in VALID_ENGINES:
        raise ValueError(f"不支持的 --engine 值: {engine!r}（可选: {', '.join(VALID_ENGINES)}）")

    script_dir = Path(__file__).resolve().parent
    resolved_lock = (lock_path or (script_dir / "tools_lock.json")).resolve()
    resolved_req = (requirements_path or (script_dir / "requirements-build.txt")).resolve()

    env_map = os.environ if env is None else env
    lookup = _default_version_lookup if version_lookup is None else version_lookup
    which = shutil.which if which_fn is None else which_fn
    py_ver = (
        (sys.version_info.major, sys.version_info.minor, sys.version_info.micro)
        if python_version_info is None
        else python_version_info
    )

    # 1. 运行时检查
    py_supported = py_ver >= MIN_SUPPORTED_PYTHON
    py_recommended = py_ver >= RECOMMENDED_PYTHON
    if not py_supported:
        py_status = "unsupported"
    elif not py_recommended:
        py_status = "below_recommended"
    else:
        py_status = "ok"

    ps5_path = which("powershell.exe") or which("powershell")
    pwsh_path = which("pwsh.exe") or which("pwsh")

    runtime_info = {
        "python": {
            "version": f"{py_ver[0]}.{py_ver[1]}.{py_ver[2]}",
            "min_supported": f"{MIN_SUPPORTED_PYTHON[0]}.{MIN_SUPPORTED_PYTHON[1]}",
            "recommended_min": f"{RECOMMENDED_PYTHON[0]}.{RECOMMENDED_PYTHON[1]}",
            "meets_min_supported": py_supported,
            "meets_recommended": py_recommended,
            "status": py_status,
        },
        "powershell": {
            "available": ps5_path is not None,
            "path": ps5_path,
        },
        "pwsh": {
            "available": pwsh_path is not None,
            "path": pwsh_path,
        },
    }

    # 2. 解析依赖与工具锁清单
    req_entries = parse_requirements_file(resolved_req)
    lock_data = load_tools_lock(resolved_lock)
    tools_root, tools_root_source = resolve_local_tools_root(
        lock_data, resolved_lock, local_tools_root, env_map
    )

    # 3. 检查 Python 构建依赖
    pkg_results: list[dict[str, Any]] = []
    for entry in req_entries:
        if not _is_engine_applicable(entry.engines, engine):
            continue
        try:
            installed_ver = lookup(entry.name)
        except importlib.metadata.PackageNotFoundError:
            pkg_results.append(
                {
                    "name": entry.name,
                    "spec": entry.spec,
                    "engines": list(entry.engines),
                    "required": entry.required,
                    "installed_version": None,
                    "status": "missing",
                    "note": entry.note,
                }
            )
            continue

        try:
            matched = version_satisfies(installed_ver, entry.specifiers)
        except ValueError:
            matched = False

        pkg_results.append(
            {
                "name": entry.name,
                "spec": entry.spec,
                "engines": list(entry.engines),
                "required": entry.required,
                "installed_version": installed_ver,
                "status": "ok" if matched else "version_mismatch",
                "note": entry.note,
            }
        )

    # 4. 检查外部二进制工具
    tool_results: list[dict[str, Any]] = []
    for tool in lock_data["tools"]:
        if not _is_engine_applicable(tool["engines"], engine):
            continue
        tool_results.append(check_tool_entry(tool, tools_root, engine, env_map, which))

    # 5. 统计与退出码判定
    pkgs_ok = sum(1 for p in pkg_results if p["status"] == "ok")
    pkgs_missing = sum(1 for p in pkg_results if p["status"] == "missing")
    pkgs_mismatch = sum(1 for p in pkg_results if p["status"] == "version_mismatch")
    pkgs_required_fail = sum(
        1 for p in pkg_results if p["required"] and p["status"] in ("missing", "version_mismatch")
    )

    tools_ok = sum(1 for t in tool_results if t["status"] == "ok")
    tools_unpinned = sum(1 for t in tool_results if t["status"] == "ok_unpinned")
    tools_missing_req = sum(1 for t in tool_results if t["required"] and t["status"] == "missing")
    tools_missing_opt = sum(1 for t in tool_results if not t["required"] and t["status"] == "missing")
    tools_hash_mismatch = sum(1 for t in tool_results if t["status"] == "hash_mismatch")

    suggestions: list[str] = []
    need_pip = [p for p in pkg_results if p["status"] in ("missing", "version_mismatch")]
    if need_pip:
        spec_args = " ".join(f'"{p["name"]}{p["spec"]}"' for p in need_pip)
        suggestions.append(
            f"仅在开发者构建机补装 Python 依赖（玩家端不需要）：pip install {spec_args}"
        )
        suggestions.append(
            "或一次安装完整开发者构建依赖：pip install -r tools/release/build_env/requirements-build.txt"
        )

    for t in tool_results:
        if t["status"] == "hash_mismatch":
            suggestions.append(
                f"[严重] {t['id']} SHA-256 校验不匹配（{t['resolved_path']}），"
                f"切勿继续用于打包发布！请从官方源 {t['official_url']} 重新获取干净版本并复核哈希。"
            )
        elif t["status"] == "missing":
            target_path = tools_root / t["default_relpath"]
            level = "必选" if t["required"] else "按需"
            suggestions.append(
                f"[{level}] 放置 {t['id']} ({t['version']}) 至 {target_path}，"
                f"或设置环境变量 {t['env_var']}（官方源：{t['official_url']}）"
            )

    if tools_hash_mismatch > 0:
        overall_status = "error"
        exit_code = 2
    elif strict and (pkgs_required_fail > 0 or tools_missing_req > 0 or not py_supported):
        overall_status = "fail"
        exit_code = 1
    elif (
        pkgs_missing > 0
        or pkgs_mismatch > 0
        or tools_missing_req > 0
        or tools_missing_opt > 0
        or tools_unpinned > 0
        or not py_recommended
        or any(t["warnings"] for t in tool_results)
    ):
        overall_status = "warn"
        exit_code = 0
    else:
        overall_status = "ok"
        exit_code = 0

    return {
        "schema_version": 1,
        "engine": engine,
        "strict": strict,
        "overall_status": overall_status,
        "exit_code": exit_code,
        "local_tools_root": str(tools_root),
        "local_tools_root_source": tools_root_source,
        "lock_path": str(resolved_lock),
        "requirements_path": str(resolved_req),
        "runtime": runtime_info,
        "python_packages": pkg_results,
        "external_tools": tool_results,
        "summary": {
            "packages_total": len(pkg_results),
            "packages_ok": pkgs_ok,
            "packages_missing": pkgs_missing,
            "packages_version_mismatch": pkgs_mismatch,
            "packages_required_failed": pkgs_required_fail,
            "tools_total": len(tool_results),
            "tools_ok": tools_ok,
            "tools_unpinned": tools_unpinned,
            "tools_missing_required": tools_missing_req,
            "tools_missing_optional": tools_missing_opt,
            "tools_hash_mismatch": tools_hash_mismatch,
        },
        "suggestions": suggestions,
    }


def format_human_report(result: Mapping[str, Any]) -> str:
    """渲染清晰的中文终端自检摘要。"""
    lines: list[str] = []
    lines.append("=" * 72)
    lines.append(
        f"本地化开发者构建环境自检（只读离线） | 引擎范围: {result['engine']} | 严格模式: {'开' if result['strict'] else '关'}"
    )
    lines.append(
        f"local_tools 根目录 ({result['local_tools_root_source']}): {result['local_tools_root']}"
    )
    lines.append("=" * 72)

    # 1. Runtime
    rt = result["runtime"]
    py = rt["python"]
    py_tag = "[OK]" if py["status"] == "ok" else ("[WARN]" if py["status"] == "below_recommended" else "[FAIL]")
    lines.append("\n[1/4] Python 与 PowerShell 运行时")
    lines.append(
        f"  {py_tag} Python {py['version']}（建议 >= {py['recommended_min']}，最低支持 >= {py['min_supported']}）"
    )
    ps5 = rt["powershell"]
    pwsh = rt["pwsh"]
    lines.append(
        f"  {'[OK]' if ps5['available'] else '[WARN]'} Windows PowerShell 5.1 (powershell): "
        f"{ps5['path'] if ps5['available'] else '未在 PATH 找到'}"
    )
    lines.append(
        f"  {'[OK]' if pwsh['available'] else '[INFO]'} PowerShell 7+ (pwsh): "
        f"{pwsh['path'] if pwsh['available'] else '未在 PATH 找到（可选，ParaTranz 文件上传等需要）'}"
    )

    # 2. Python packages
    lines.append("\n[2/4] Python 开发者构建依赖（requirements-build.txt；玩家端不需要）")
    pkgs = result["python_packages"]
    if not pkgs:
        lines.append("  （当前引擎范围无匹配的 Python 构建包）")
    else:
        for p in pkgs:
            st = p["status"]
            tag = "[OK]" if st == "ok" else ("[MISS]" if st == "missing" else "[MISMATCH]")
            ver_desc = p["installed_version"] if p["installed_version"] else "未安装"
            engines_str = ",".join(p["engines"])
            spec_str = p["spec"] or "(无版本约束)"
            lines.append(
                f"  {tag:<10} {p['name']:<12} 要求 {spec_str:<18} 实装 {ver_desc:<10} [engine:{engines_str}]"
            )

    # 3. External tools
    lines.append("\n[3/4] 外部构建二进制（tools_lock.json）")
    tools = result["external_tools"]
    if not tools:
        lines.append("  （当前引擎范围无匹配的外部构建工具）")
    else:
        for t in tools:
            st = t["status"]
            req_label = "必选" if t["required"] else "按需"
            if st == "ok":
                lines.append(
                    f"  [OK]       {t['id']:<14} v{t['version']:<8} ({req_label}, {t['license']}) "
                    f"来源={t['source']} SHA-256 核验通过"
                )
                lines.append(f"             路径: {t['resolved_path']}")
            elif st == "ok_unpinned":
                lines.append(
                    f"  [UNPINNED] {t['id']:<14} v{t['version']:<8} ({req_label}, {t['license']}) "
                    f"来源={t['source']}（锁文件未钉住 SHA-256）"
                )
                lines.append(f"             路径: {t['resolved_path']}")
                lines.append(f"             实测 SHA-256: {t['actual_sha256']}")
            elif st == "hash_mismatch":
                lines.append(
                    f"  [ERROR]    {t['id']:<14} v{t['version']:<8} ({req_label}, {t['license']}) "
                    f"SHA-256 校验不匹配（hash_mismatch）！"
                )
                lines.append(f"             路径:     {t['resolved_path']}")
                lines.append(f"             期望哈希: {t['expected_sha256']}")
                lines.append(f"             实测哈希: {t['actual_sha256']}")
            else:
                tag = "[MISS]" if t["required"] else "[OPT-MISS]"
                lines.append(
                    f"  {tag:<10} {t['id']:<14} v{t['version']:<8} ({req_label}, {t['license']}) "
                    f"尚未安放（默认相对路径: {t['default_relpath']} | 环境变量: {t['env_var']}）"
                )
            for warn in t["warnings"]:
                lines.append(f"             [WARN] {warn}")

    # 4. Suggestions & summary
    lines.append("\n[4/4] 按需补装与核验建议")
    suggestions = result["suggestions"]
    if not suggestions:
        lines.append("  所有检查项均就绪，无需额外操作。")
    else:
        for item in suggestions:
            lines.append(f"  - {item}")

    sm = result["summary"]
    lines.append("\n" + "-" * 72)
    lines.append(
        f"总览: 状态={result['overall_status'].upper()} | 退出码={result['exit_code']} | "
        f"Python包={sm['packages_ok']}/{sm['packages_total']} 通过 | "
        f"外部工具={sm['tools_ok']} 核验通过, {sm['tools_unpinned']} 未钉哈希, "
        f"{sm['tools_missing_required']} 必选缺失, {sm['tools_missing_optional']} 按需缺失, "
        f"{sm['tools_hash_mismatch']} 哈希不匹配"
    )
    lines.append("-" * 72)
    return "\n".join(lines)


def build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="本地化开发者构建环境 10 秒离线自检器（纯标准库只读）。"
    )
    parser.add_argument(
        "--engine",
        choices=VALID_ENGINES,
        default="all",
        help="限定检查的引擎范围（默认: all）",
    )
    parser.add_argument(
        "--lock",
        default=None,
        help="tools_lock.json 路径（默认读取脚本同目录 tools_lock.json）",
    )
    parser.add_argument(
        "--requirements",
        default=None,
        help="requirements-build.txt 路径（默认读取脚本同目录 requirements-build.txt）",
    )
    parser.add_argument(
        "--local-tools-root",
        default=None,
        help="覆盖 local_tools 根目录（默认读取 LOCALIZATION_LOCAL_TOOLS_ROOT 或仓库内 tools/local_tools）",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        help="以纯 JSON 格式输出至 stdout（供自动化/CI 消费）",
    )
    parser.add_argument(
        "--strict",
        action="store_true",
        help="严格模式：所选引擎必选项缺失或版本不满足时返回退出码 1（SHA-256 不匹配无论是否严格均返回 2）",
    )
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    if hasattr(sys.stdout, "reconfigure"):
        try:
            sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass
    if hasattr(sys.stderr, "reconfigure"):
        try:
            sys.stderr.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass

    parser = build_arg_parser()
    args = parser.parse_args(argv)

    try:
        result = run_check(
            engine=args.engine,
            lock_path=Path(args.lock) if args.lock else None,
            requirements_path=Path(args.requirements) if args.requirements else None,
            local_tools_root=args.local_tools_root,
            strict=args.strict,
        )
    except Exception as exc:
        if args.json:
            error_payload = {
                "schema_version": 1,
                "overall_status": "error",
                "exit_code": 2,
                "error": str(exc),
            }
            print(json.dumps(error_payload, ensure_ascii=False, indent=2))
        else:
            print(f"[ERROR] 自检配置读取或解析失败: {exc}", file=sys.stderr)
        return 2

    if args.json:
        print(json.dumps(result, ensure_ascii=False, indent=2))
    else:
        print(format_human_report(result))

    return int(result["exit_code"])


if __name__ == "__main__":
    raise SystemExit(main())
