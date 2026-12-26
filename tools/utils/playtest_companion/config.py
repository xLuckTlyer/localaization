#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""config.py — 本机游戏对照表读写、canonical root 解析、环境变量展开与快捷键解析。"""

from __future__ import annotations

import copy
import json
import os
from pathlib import Path
import re
import subprocess
from typing import Any, Mapping

SCHEMA_VERSION = 1

MOD_ALT = 0x0001
MOD_CONTROL = 0x0002
MOD_SHIFT = 0x0004
MOD_WIN = 0x0008
MOD_NOREPEAT = 0x4000

VALID_HOTKEY_SCOPES: tuple[str, ...] = ("foreground_game", "running_game", "always")

DEFAULT_CONFIG: dict[str, Any] = {
    "schema_version": SCHEMA_VERSION,
    "hotkey": "Alt+Q",
    "hotkey_scope": "foreground_game",
    "toast_duration_ms": 1800,
    "default_log_tail_lines": 60,
    "max_log_bytes_per_capture": 65536,
    "default_tool": "rect",
    "default_color": "#FF2D2D",
    "default_stroke_width": 3,
    "games": [],
}

_MODIFIER_MAP: dict[str, tuple[int, str]] = {
    "alt": (MOD_ALT, "Alt"),
    "ctrl": (MOD_CONTROL, "Ctrl"),
    "control": (MOD_CONTROL, "Ctrl"),
    "shift": (MOD_SHIFT, "Shift"),
    "win": (MOD_WIN, "Win"),
    "super": (MOD_WIN, "Win"),
    "meta": (MOD_WIN, "Win"),
}

_SPECIAL_VK_MAP: dict[str, tuple[int, str]] = {
    "space": (0x20, "Space"),
    "tab": (0x09, "Tab"),
    "pause": (0x13, "Pause"),
    "pageup": (0x21, "PageUp"),
    "pgup": (0x21, "PageUp"),
    "pagedown": (0x22, "PageDown"),
    "pgdn": (0x22, "PageDown"),
    "end": (0x23, "End"),
    "home": (0x24, "Home"),
    "printscreen": (0x2C, "PrintScreen"),
    "prtsc": (0x2C, "PrintScreen"),
    "insert": (0x2D, "Insert"),
    "ins": (0x2D, "Insert"),
    "delete": (0x2E, "Delete"),
    "del": (0x2E, "Delete"),
    "scrolllock": (0x91, "ScrollLock"),
    "minus": (0xBD, "-"),
    "-": (0xBD, "-"),
    "equal": (0xBB, "="),
    "=": (0xBB, "="),
    "backquote": (0xC0, "`"),
    "`": (0xC0, "`"),
    "~": (0xC0, "`"),
    "[": (0xDB, "["),
    "]": (0xDD, "]"),
}

_NO_MODIFIER_ALLOWED_VKS: set[int] = set(range(0x70, 0x88)) | {0x13, 0x2C, 0x91}

_ENV_VAR_RE = re.compile(r"%([^%]+)%")


class ConfigError(RuntimeError):
    """对照表加载、校验或路径解析错误。"""


def get_package_dir() -> Path:
    return Path(__file__).resolve().parent


def get_workflow_root() -> Path:
    return Path(__file__).resolve().parents[3]


def get_main_repo_root() -> Path:
    env_root = os.environ.get("LOCALIZATION_ROOT", "").strip()
    if env_root:
        candidate = Path(env_root)
        if candidate.is_dir():
            return candidate.resolve()
    return get_workflow_root().resolve()


def get_example_config_path() -> Path:
    return get_package_dir() / "config.example.json"


def get_default_config_path(main_root: Path | None = None) -> Path:
    if main_root is not None:
        return Path(main_root) / "local" / "playtest_companion.local.json"
    env_root = os.environ.get("LOCALIZATION_ROOT", "").strip()
    if env_root:
        candidate = Path(env_root)
        if candidate.is_dir():
            return candidate / "local" / "playtest_companion.local.json"
    return get_workflow_root() / "local" / "playtest_companion.local.json"


def get_local_asset_roots_path(main_root: Path | None = None) -> Path:
    if main_root is not None:
        return Path(main_root) / "local" / "local_asset_roots.json"
    return get_workflow_root() / "local" / "local_asset_roots.json"


def expand_windows_path(path_str: str, env: Mapping[str, str] | None = None) -> str:
    """展开 Windows `%VAR%` 环境变量（不区分大小写）及 `~`。"""
    if not path_str:
        return ""
    env_source = env if env is not None else os.environ
    ci_env = {k.upper(): v for k, v in env_source.items()}

    def _replace(match: re.Match[str]) -> str:
        name = match.group(1)
        val = ci_env.get(name.upper())
        return val if val is not None else match.group(0)

    expanded = _ENV_VAR_RE.sub(_replace, path_str)
    if expanded.startswith("~"):
        home = ci_env.get("USERPROFILE") or ci_env.get("HOME")
        if home and (expanded == "~" or expanded.startswith(("~/", "~\\"))):
            expanded = home + expanded[1:]
        else:
            expanded = os.path.expanduser(expanded)
    return expanded


def parse_hotkey(hotkey_str: str) -> tuple[int, int, str]:
    """将热键字符串（如 `Alt+Q`、`Ctrl+Shift+A`、`F10`）解析为 `(modifiers, vk, normalized)`。"""
    if not isinstance(hotkey_str, str) or not hotkey_str.strip():
        raise ConfigError("热键不能为空，例如 Alt+Q 或 Ctrl+Shift+A")

    parts = [p.strip() for p in hotkey_str.split("+") if p.strip()]
    if not parts:
        raise ConfigError(f"无法解析热键: {hotkey_str!r}")

    mods = 0
    mod_labels: list[str] = []
    seen_mods: set[int] = set()
    key_tokens: list[str] = []

    for token in parts:
        lower = token.lower()
        if lower in _MODIFIER_MAP:
            bit, label = _MODIFIER_MAP[lower]
            if bit not in seen_mods:
                seen_mods.add(bit)
                mods |= bit
                mod_labels.append(label)
        else:
            key_tokens.append(token)

    if len(key_tokens) != 1:
        raise ConfigError(f"热键必须且只能包含一个主键: {hotkey_str!r}")

    raw_key = key_tokens[0]
    lower_key = raw_key.lower()
    vk: int | None = None
    key_label = raw_key.upper()

    if len(raw_key) == 1 and raw_key.isascii() and raw_key.isalpha():
        vk = ord(raw_key.upper())
        key_label = raw_key.upper()
    elif len(raw_key) == 1 and raw_key.isdigit():
        vk = ord(raw_key)
        key_label = raw_key
    elif re.fullmatch(r"f([1-9]|1[0-9]|2[0-4])", lower_key):
        num = int(lower_key[1:])
        vk = 0x70 + (num - 1)
        key_label = f"F{num}"
    elif lower_key in _SPECIAL_VK_MAP:
        vk, key_label = _SPECIAL_VK_MAP[lower_key]
    else:
        raise ConfigError(f"不支持的热键主键 {raw_key!r}（完整热键: {hotkey_str!r}）")

    if mods == 0 and vk not in _NO_MODIFIER_ALLOWED_VKS:
        raise ConfigError(
            f"热键 {hotkey_str!r} 缺少修饰键（如 Alt/Ctrl/Shift），单字母或数字键会干扰游戏与打字"
        )

    ordered_mods = []
    for bit, label in ((MOD_CONTROL, "Ctrl"), (MOD_ALT, "Alt"), (MOD_SHIFT, "Shift"), (MOD_WIN, "Win")):
        if mods & bit:
            ordered_mods.append(label)
    normalized = "+".join([*ordered_mods, key_label])
    return mods, vk, normalized


def ensure_local_config(
    config_path: Path | None = None,
    example_path: Path | None = None,
) -> tuple[Path, bool]:
    """若本机对照表不存在，则从 `config.example.json` 自动初始化。返回 `(path, created)`。"""
    target = Path(config_path) if config_path is not None else get_default_config_path()
    if target.exists():
        return target, False

    target.parent.mkdir(parents=True, exist_ok=True)
    src = Path(example_path) if example_path is not None else get_example_config_path()
    if src.is_file():
        content = src.read_text(encoding="utf-8-sig")
        data = json.loads(content)
        save_config(data, target)
    else:
        save_config(copy.deepcopy(DEFAULT_CONFIG), target)
    return target, True


def load_config(
    config_path: Path | None = None,
    auto_init: bool = False,
    example_path: Path | None = None,
) -> dict[str, Any]:
    """读取并补全默认字段的本机对照表。"""
    target = Path(config_path) if config_path is not None else get_default_config_path()
    if auto_init and not target.exists():
        ensure_local_config(target, example_path=example_path)
    if not target.is_file():
        raise ConfigError(f"找不到本机对照表: {target}（可先运行 --init-config 初始化）")

    try:
        raw = json.loads(target.read_text(encoding="utf-8-sig"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ConfigError(f"无法读取对照表 {target}: {exc}") from exc

    if not isinstance(raw, dict):
        raise ConfigError(f"对照表顶层必须是 JSON 对象: {target}")

    merged = copy.deepcopy(DEFAULT_CONFIG)
    merged.update(raw)

    if merged.get("schema_version") != SCHEMA_VERSION:
        raise ConfigError(f"不支持的 schema_version: {merged.get('schema_version')!r}（仅支持 {SCHEMA_VERSION}）")

    parse_hotkey(str(merged.get("hotkey", "")))

    scope = str(merged.get("hotkey_scope", "foreground_game") or "foreground_game").strip().lower()
    if scope not in VALID_HOTKEY_SCOPES:
        raise ConfigError(
            f"不支持的 hotkey_scope: {scope!r}（可选: {', '.join(VALID_HOTKEY_SCOPES)}）"
        )
    merged["hotkey_scope"] = scope

    games = merged.get("games")
    if not isinstance(games, list):
        raise ConfigError("对照表中的 games 必须是数组")
    for idx, game in enumerate(games):
        if not isinstance(game, dict):
            raise ConfigError(f"games[{idx}] 必须是对象")
        if not isinstance(game.get("project_id"), str) or not game["project_id"].strip():
            raise ConfigError(f"games[{idx}] 缺少有效的 project_id")
        match = game.get("match", {})
        if not isinstance(match, dict):
            raise ConfigError(f"games[{idx}].match 必须是对象")

    return merged


def save_config(config: dict[str, Any], config_path: Path) -> Path:
    """以 UTF-8 原子替换方式保存本机对照表。"""
    target = Path(config_path)
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = target.with_suffix(target.suffix + ".tmp")
    text = json.dumps(config, ensure_ascii=False, indent=2) + "\n"
    tmp_path.write_text(text, encoding="utf-8")
    os.replace(tmp_path, target)
    return target


def parse_worktree_porcelain(output: str) -> dict[str, Path]:
    """解析 `git worktree list --porcelain` 输出，返回 `{branch_short: Path}`。"""
    result: dict[str, Path] = {}
    record: dict[str, str] = {}
    for line in [*output.splitlines(), ""]:
        if not line.strip():
            if record and "prunable" not in record:
                branch_ref = record.get("branch", "")
                wt_path = record.get("worktree", "")
                if branch_ref.startswith("refs/heads/") and wt_path:
                    branch_short = branch_ref[len("refs/heads/"):]
                    result[branch_short] = Path(wt_path)
            record = {}
            continue
        key, _, value = line.partition(" ")
        record[key] = value
    return result


def list_git_worktrees(repo_root: Path) -> dict[str, Path]:
    """查询当前仓库所有活动 worktree 映射。"""
    try:
        proc = subprocess.run(
            ["git", "-C", str(repo_root), "worktree", "list", "--porcelain"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            shell=False,
            timeout=10,
        )
    except (OSError, subprocess.SubprocessError):
        return {}
    if proc.returncode != 0:
        return {}
    return parse_worktree_porcelain(proc.stdout)


def load_local_asset_registry(
    main_root: Path | None = None,
    registry_path: Path | None = None,
) -> dict[str, Any]:
    path = Path(registry_path) if registry_path is not None else get_local_asset_roots_path(main_root)
    if not path.is_file():
        return {"schema_version": 1, "projects": []}
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ConfigError(f"无法读取资产根登记表 {path}: {exc}") from exc
    return data if isinstance(data, dict) else {"schema_version": 1, "projects": []}


def list_registered_projects(
    main_root: Path | None = None,
    registry_path: Path | None = None,
) -> list[dict[str, Any]]:
    registry = load_local_asset_registry(main_root=main_root, registry_path=registry_path)
    projects = registry.get("projects", [])
    return [p for p in projects if isinstance(p, dict) and p.get("project_id")]


def resolve_project_canonical_root(
    project_id: str,
    main_root: Path | None = None,
    registry_path: Path | None = None,
    worktrees: dict[str, Path] | None = None,
    env: Mapping[str, str] | None = None,
) -> Path:
    """根据 `local_asset_roots.json` 与 `git worktree list` 解析项目的 canonical local-only root。"""
    resolved_main = Path(main_root) if main_root is not None else get_main_repo_root()
    projects = list_registered_projects(main_root=resolved_main, registry_path=registry_path)
    entry = next((p for p in projects if p.get("project_id") == project_id), None)
    if entry is None:
        raise ConfigError(f"local_asset_roots.json 中未登记 project_id={project_id!r}，请在对照表显式填写 feedback_root")

    locator = entry.get("root_locator", {})
    loc_type = locator.get("type")
    env_map = env if env is not None else os.environ

    if loc_type == "worktree_branch":
        branch = str(locator.get("branch", "")).strip()
        rel = str(locator.get("root_relative", "")).strip()
        wt_map = worktrees if worktrees is not None else list_git_worktrees(resolved_main)
        wt_root = wt_map.get(branch)
        if wt_root is None:
            raise ConfigError(f"未找到分支 {branch!r} 对应的活动 worktree（project_id={project_id!r}）")
        return (wt_root / Path(rel)).resolve(strict=False)

    if loc_type == "environment":
        var_name = str(locator.get("environment", "")).strip()
        val = ""
        for k, v in env_map.items():
            if k.upper() == var_name.upper():
                val = v.strip()
                break
        if not val:
            raise ConfigError(
                f"环境变量 {var_name!r} 未设置（project_id={project_id!r}），请设置该变量或在对照表显式填写 feedback_root"
            )
        return Path(expand_windows_path(val, env=env_map)).resolve(strict=False)

    if loc_type == "sidecar":
        sidecar_base = resolved_main
        branch = str(locator.get("branch", "")).strip()
        if branch:
            wt_map = worktrees if worktrees is not None else list_git_worktrees(resolved_main)
            if branch not in wt_map:
                raise ConfigError(f"未找到 sidecar 分支 {branch!r} 对应的活动 worktree")
            sidecar_base = wt_map[branch]
        sidecar_file = sidecar_base / Path(str(locator.get("sidecar_relative", "")))
        if not sidecar_file.is_file():
            raise ConfigError(f"找不到 sidecar 配置文件: {sidecar_file}")
        try:
            sidecar_data = json.loads(sidecar_file.read_text(encoding="utf-8-sig"))
        except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise ConfigError(f"sidecar 无法读取: {sidecar_file}: {exc}") from exc
        json_key = str(locator.get("json_key", "workspace_root"))
        configured = str(sidecar_data.get(json_key, "")).strip()
        if not configured:
            raise ConfigError(f"sidecar {sidecar_file} 缺少字段 {json_key!r}")
        return Path(expand_windows_path(configured, env=env_map)).resolve(strict=False)

    if loc_type == "project_relative":
        proj_path = str(entry.get("project_path", "")).strip()
        rel = str(locator.get("root_relative", "")).strip()
        return (resolved_main / Path(proj_path) / Path(rel)).resolve(strict=False)

    raise ConfigError(f"不支持的 root_locator.type: {loc_type!r}（project_id={project_id!r}）")


def resolve_feedback_root(
    game_cfg: dict[str, Any],
    main_root: Path | None = None,
    registry_path: Path | None = None,
    worktrees: dict[str, Path] | None = None,
    env: Mapping[str, str] | None = None,
) -> Path:
    """解析单个游戏的反馈根目录：显式 `feedback_root` 优先，否则按 `project_id` 自动解析。"""
    explicit = str(game_cfg.get("feedback_root", "") or "").strip()
    if explicit:
        expanded = expand_windows_path(explicit, env=env)
        return Path(expanded).resolve(strict=False)

    project_id = str(game_cfg.get("project_id", "") or "").strip()
    if not project_id:
        raise ConfigError("游戏配置既未提供 feedback_root，也未提供 project_id")

    canonical_root = resolve_project_canonical_root(
        project_id=project_id,
        main_root=main_root,
        registry_path=registry_path,
        worktrees=worktrees,
        env=env,
    )
    return (canonical_root / "playtest_feedback").resolve(strict=False)


def upsert_game_entry(config: dict[str, Any], game_entry: dict[str, Any]) -> dict[str, Any]:
    """新增或按 `project_id` 合并游戏条目（保留既有配置并去重合并匹配特征）。"""
    games = config.setdefault("games", [])
    pid = str(game_entry.get("project_id", "")).strip()
    if not pid:
        raise ConfigError("game_entry 缺少 project_id")

    existing = next((g for g in games if g.get("project_id") == pid), None)
    if existing is None:
        games.append(copy.deepcopy(game_entry))
        return config

    if game_entry.get("display_name"):
        existing["display_name"] = game_entry["display_name"]
    if game_entry.get("feedback_root") is not None and str(game_entry.get("feedback_root")).strip():
        existing["feedback_root"] = game_entry["feedback_root"]

    ex_match = existing.setdefault("match", {})
    new_match = game_entry.get("match", {})
    for field in ("exe_names", "title_contains"):
        current_vals = list(ex_match.get(field, []) or [])
        seen = {v.lower() for v in current_vals}
        for item in new_match.get(field, []) or []:
            if item and item.lower() not in seen:
                current_vals.append(item)
                seen.add(item.lower())
        ex_match[field] = current_vals

    if game_entry.get("log_sources"):
        ex_logs = list(existing.get("log_sources", []) or [])
        seen_paths = {str(s.get("path", "")).lower() for s in ex_logs if isinstance(s, dict)}
        for src in game_entry["log_sources"]:
            p = str(src.get("path", "")).lower()
            if p and p not in seen_paths:
                ex_logs.append(copy.deepcopy(src))
                seen_paths.add(p)
        existing["log_sources"] = ex_logs

    return config
