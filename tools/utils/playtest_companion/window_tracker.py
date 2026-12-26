#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""window_tracker.py — 基于游戏对照表的窗口自动识别、防误抓锁定与候选窗口枚举。"""

from __future__ import annotations

import ctypes
from ctypes import wintypes
import os
from pathlib import Path
import sys
import threading
from typing import Any, Callable

_TOOLS_DIR = str(Path(__file__).resolve().parent.parent)
if _TOOLS_DIR not in sys.path:
    sys.path.insert(0, _TOOLS_DIR)

import capture_window  # noqa: E402

_IGNORED_SHELL_TITLES = {
    "",
    "program manager",
    "windows input experience",
    "microsoft text input application",
}

if sys.platform == "win32":
    _user32 = ctypes.WinDLL("user32", use_last_error=True)
    _WNDENUMPROC = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    _user32.GetForegroundWindow.argtypes = []
    _user32.GetForegroundWindow.restype = wintypes.HWND
    _user32.EnumWindows.argtypes = [_WNDENUMPROC, wintypes.LPARAM]
    _user32.EnumWindows.restype = wintypes.BOOL
    _user32.IsWindowVisible.argtypes = [wintypes.HWND]
    _user32.IsWindowVisible.restype = wintypes.BOOL
else:  # pragma: no cover
    _user32 = None


def get_foreground_hwnd() -> int:
    if sys.platform != "win32" or _user32 is None:
        return 0
    return int(_user32.GetForegroundWindow() or 0)


def enum_visible_hwnds() -> list[int]:
    if sys.platform != "win32" or _user32 is None:
        return []
    hwnds: list[int] = []

    def _cb(hwnd: int, _lparam: int) -> bool:
        if _user32.IsWindowVisible(hwnd):
            hwnds.append(int(hwnd))
        return True

    _user32.EnumWindows(_WNDENUMPROC(_cb), 0)
    return hwnds


def _exe_matches(actual_exe: str, candidates: list[str]) -> bool:
    if not actual_exe:
        return False
    actual_lower = actual_exe.strip().lower()
    actual_stem = Path(actual_lower).stem
    for cand in candidates:
        c = cand.strip().lower()
        if not c:
            continue
        if actual_lower == c:
            return True
        if not c.endswith(".exe") and actual_stem == c:
            return True
    return False


def _title_matches(actual_title: str, substrings: list[str]) -> bool:
    if not actual_title:
        return False
    title_lower = actual_title.lower()
    return any(sub.strip().lower() in title_lower for sub in substrings if sub.strip())


def match_game(
    window_info: dict[str, Any] | None,
    games: list[dict[str, Any]],
    own_pid: int | None = None,
) -> dict[str, Any] | None:
    """按对照表 `exe_names` / `title_contains`（不区分大小写）匹配窗口。

    当同时配置 `exe_names` 与 `title_contains` 时，默认要求两者同时满足（`match_mode="all"`），
    防止浏览器标签页或文档窗口因标题包含游戏名而误抢锁定；可显式设 `match_mode="any"` 改为或匹配。
    """
    if not window_info or not window_info.get("is_valid", True):
        return None
    if own_pid is not None and int(window_info.get("pid") or 0) == int(own_pid):
        return None

    exe = str(window_info.get("exe") or "")
    title = str(window_info.get("title") or "")

    for game in games:
        if not isinstance(game, dict) or game.get("enabled") is False:
            continue
        match_cfg = game.get("match") or {}
        if not isinstance(match_cfg, dict):
            continue
        exe_names = [s for s in (match_cfg.get("exe_names") or []) if isinstance(s, str) and s.strip()]
        title_contains = [s for s in (match_cfg.get("title_contains") or []) if isinstance(s, str) and s.strip()]
        if not exe_names and not title_contains:
            continue

        exe_ok = _exe_matches(exe, exe_names) if exe_names else False
        title_ok = _title_matches(title, title_contains) if title_contains else False
        mode = str(match_cfg.get("match_mode", "all") or "all").strip().lower()

        if exe_names and title_contains:
            matched = (exe_ok or title_ok) if mode == "any" else (exe_ok and title_ok)
        elif exe_names:
            matched = exe_ok
        else:
            matched = title_ok

        if matched:
            return game

    return None


class WindowTracker:
    """维护已锁定游戏窗口状态，避免切去浏览器/聊窗时误抓桌面。"""

    def __init__(
        self,
        games: list[dict[str, Any]],
        own_pid: int | None = None,
        get_foreground_hwnd_fn: Callable[[], int] | None = None,
        get_window_info_fn: Callable[[int], dict[str, Any]] | None = None,
        enum_visible_hwnds_fn: Callable[[], list[int]] | None = None,
    ) -> None:
        self.games: list[dict[str, Any]] = list(games)
        self.own_pid: int = os.getpid() if own_pid is None else int(own_pid)
        self._get_foreground_hwnd = get_foreground_hwnd_fn or get_foreground_hwnd
        self._get_window_info = get_window_info_fn or capture_window.get_window_info
        self._enum_visible_hwnds = enum_visible_hwnds_fn or enum_visible_hwnds

        self.locked_hwnd: int | None = None
        self.locked_pid: int | None = None
        self.locked_game: dict[str, Any] | None = None
        self.locked_window_info: dict[str, Any] | None = None
        self.manual_lock: bool = False
        self._lock = threading.RLock()

    def update_games(self, games: list[dict[str, Any]]) -> None:
        with self._lock:
            self.games = list(games)
            if self.locked_game is not None:
                pid = self.locked_game.get("project_id")
                refreshed = next((g for g in self.games if g.get("project_id") == pid), None)
                if refreshed is not None:
                    self.locked_game = refreshed

    def unlock(self) -> None:
        with self._lock:
            self.locked_hwnd = None
            self.locked_pid = None
            self.locked_game = None
            self.locked_window_info = None
            self.manual_lock = False

    def lock_window(self, hwnd: int, game_cfg: dict[str, Any], manual: bool = True) -> dict[str, Any]:
        with self._lock:
            info = self._get_window_info(hwnd)
            if not info.get("is_valid"):
                raise ValueError(f"无法锁定无效窗口句柄: {hwnd}")
            self.locked_hwnd = int(hwnd)
            self.locked_pid = int(info.get("pid") or 0)
            self.locked_game = game_cfg
            self.locked_window_info = info
            self.manual_lock = bool(manual)
            return self.get_status_snapshot()

    def check_locked_valid(self) -> tuple[bool, str, dict[str, Any] | None]:
        """校验当前锁定句柄状态，返回 `(ready_to_capture, state, window_info)`。"""
        with self._lock:
            if not self.locked_hwnd:
                return False, "unlocked", None

            info = self._get_window_info(self.locked_hwnd)
            if not info.get("is_valid"):
                self.unlock()
                return False, "lost", None

            current_pid = int(info.get("pid") or 0)
            if self.locked_pid and current_pid and current_pid != self.locked_pid:
                self.unlock()
                return False, "lost", None

            self.locked_window_info = info
            if info.get("is_minimized"):
                return False, "minimized", info

            cw, ch = info.get("client_size", (0, 0))
            if cw <= 0 or ch <= 0:
                return False, "minimized", info

            return True, "ok", info

    def scan_initial_lock(self) -> dict[str, Any]:
        """启动时扫描已打开的可见窗口：若命中对照表游戏则提前自动锁定。"""
        with self._lock:
            if self.locked_hwnd:
                return self.get_status_snapshot()
            for hwnd in self._enum_visible_hwnds():
                info = self._get_window_info(hwnd)
                if not info.get("is_valid") or not info.get("is_visible"):
                    continue
                matched = match_game(info, self.games, own_pid=self.own_pid)
                if matched is not None:
                    self.locked_hwnd = int(hwnd)
                    self.locked_pid = int(info.get("pid") or 0)
                    self.locked_game = matched
                    self.locked_window_info = info
                    self.manual_lock = False
                    break
            return self.get_status_snapshot()

    def poll_foreground(self) -> dict[str, Any]:
        """低频轮询或热键前检测前台窗口：命中游戏则自动锁定/切换，非游戏则保持现有锁定。"""
        with self._lock:
            if self.locked_hwnd:
                self.check_locked_valid()

            fg_hwnd = self._get_foreground_hwnd()
            if fg_hwnd:
                fg_info = self._get_window_info(fg_hwnd)
                if fg_info.get("is_valid"):
                    matched = match_game(fg_info, self.games, own_pid=self.own_pid)
                    if matched is not None:
                        self.locked_hwnd = int(fg_hwnd)
                        self.locked_pid = int(fg_info.get("pid") or 0)
                        self.locked_game = matched
                        self.locked_window_info = fg_info
                        self.manual_lock = False

            return self.get_status_snapshot()

    def resolve_capture_target(self) -> dict[str, Any]:
        """热键触发时解析本次抓帧目标。

        返回状态：
        - `ready`: 有有效且未最小化的锁定游戏窗口，可直接 T0 抓帧；
        - `minimized`: 锁定游戏窗口当前已最小化；
        - `unregistered`: 当前未锁定任何游戏，且前台窗口未命中对照表，可弹首次登记窗；
        - `no_window`: 当前未锁定且前台无可用窗口（如桌面或伴侣自身窗口）。
        """
        with self._lock:
            self.poll_foreground()

            if self.locked_hwnd and self.locked_game is not None:
                ready, state, info = self.check_locked_valid()
                if ready and info is not None:
                    return {
                        "status": "ready",
                        "hwnd": self.locked_hwnd,
                        "game": self.locked_game,
                        "window_info": info,
                    }
                if state == "minimized" and info is not None:
                    return {
                        "status": "minimized",
                        "hwnd": self.locked_hwnd,
                        "game": self.locked_game,
                        "window_info": info,
                    }

            fg_hwnd = self._get_foreground_hwnd()
            if fg_hwnd:
                fg_info = self._get_window_info(fg_hwnd)
                if (
                    fg_info.get("is_valid")
                    and int(fg_info.get("pid") or 0) != self.own_pid
                    and str(fg_info.get("title") or "").strip().lower() not in _IGNORED_SHELL_TITLES
                ):
                    return {
                        "status": "unregistered",
                        "hwnd": int(fg_hwnd),
                        "game": None,
                        "window_info": fg_info,
                    }

            return {
                "status": "no_window",
                "hwnd": 0,
                "game": None,
                "window_info": None,
            }

    def list_candidate_windows(self) -> list[dict[str, Any]]:
        """列出可供托盘手动锁定/登记的可见窗口（排除伴侣自身和系统壳窗口）。"""
        candidates: list[dict[str, Any]] = []
        for hwnd in self._enum_visible_hwnds():
            info = self._get_window_info(hwnd)
            if not info.get("is_valid") or not info.get("is_visible"):
                continue
            if int(info.get("pid") or 0) == self.own_pid:
                continue
            title = str(info.get("title") or "").strip()
            if title.lower() in _IGNORED_SHELL_TITLES:
                continue
            cw, ch = info.get("client_size", (0, 0))
            if not info.get("is_minimized") and (cw < 80 or ch < 80):
                continue
            candidates.append(info)
        return candidates

    def is_foreground_target_game(self) -> bool:
        """判断当前前台窗口是否为对照表内游戏或手动锁定的目标窗口。"""
        with self._lock:
            fg_hwnd = self._get_foreground_hwnd()
            if not fg_hwnd:
                return False
            if self.locked_hwnd and int(fg_hwnd) == int(self.locked_hwnd):
                ready, _state, _info = self.check_locked_valid()
                return ready
            fg_info = self._get_window_info(fg_hwnd)
            if not fg_info.get("is_valid"):
                return False
            matched = match_game(fg_info, self.games, own_pid=self.own_pid)
            if matched is not None:
                self.locked_hwnd = int(fg_hwnd)
                self.locked_pid = int(fg_info.get("pid") or 0)
                self.locked_game = matched
                self.locked_window_info = fg_info
                self.manual_lock = False
                return True
            return False

    def is_target_game_running(self) -> bool:
        """判断当前是否存在正在运行的对照表游戏或已手动锁定的有效窗口。"""
        with self._lock:
            if self.locked_hwnd:
                ready, state, _info = self.check_locked_valid()
                if ready or state == "minimized":
                    return True
            self.scan_initial_lock()
            return self.locked_hwnd is not None and self.locked_game is not None

    def should_enable_hotkey(self, scope: str = "foreground_game") -> bool:
        """按 hotkey_scope 判定此刻是否应注册全局热键：
        - `foreground_game`（默认）：仅目标游戏在前台时接管热键，切到其它软件立即释放；
        - `running_game`：仅当目标游戏窗口存活时接管热键；
        - `always`：始终接管全局热键。
        """
        mode = str(scope or "foreground_game").strip().lower()
        if mode == "always":
            return True
        if mode == "running_game":
            return self.is_target_game_running()
        return self.is_foreground_target_game()

    def get_status_snapshot(self) -> dict[str, Any]:
        with self._lock:
            game_name = None
            project_id = None
            if self.locked_game is not None:
                game_name = str(self.locked_game.get("display_name") or self.locked_game.get("project_id") or "")
                project_id = str(self.locked_game.get("project_id") or "")
            return {
                "locked": self.locked_hwnd is not None and self.locked_game is not None,
                "locked_hwnd": self.locked_hwnd,
                "locked_pid": self.locked_pid,
                "game_name": game_name,
                "project_id": project_id,
                "manual_lock": self.manual_lock,
                "window_info": self.locked_window_info,
            }
