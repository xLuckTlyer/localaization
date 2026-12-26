#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""capture_service.py — T0 瞬时静默抓帧（复用 capture_window.py）与焦点恢复。"""

from __future__ import annotations

import ctypes
from ctypes import wintypes
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
import sys
from typing import Any, Callable

_TOOLS_DIR = str(Path(__file__).resolve().parent.parent)
if _TOOLS_DIR not in sys.path:
    sys.path.insert(0, _TOOLS_DIR)

import capture_window  # noqa: E402

if sys.platform == "win32":
    _user32 = ctypes.WinDLL("user32", use_last_error=True)
    _user32.IsWindow.argtypes = [wintypes.HWND]
    _user32.IsWindow.restype = wintypes.BOOL
    _user32.IsIconic.argtypes = [wintypes.HWND]
    _user32.IsIconic.restype = wintypes.BOOL
    _user32.SetForegroundWindow.argtypes = [wintypes.HWND]
    _user32.SetForegroundWindow.restype = wintypes.BOOL
    _user32.BringWindowToTop.argtypes = [wintypes.HWND]
    _user32.BringWindowToTop.restype = wintypes.BOOL
else:  # pragma: no cover
    _user32 = None


@dataclass
class CaptureResult:
    ok: bool
    image: Any
    window_info: dict[str, Any]
    method: str = "PrintWindow"
    black_frame_suspected: bool = False
    captured_at: datetime = field(default_factory=lambda: datetime.now().astimezone())
    error: str | None = None
    meta: dict[str, Any] = field(default_factory=dict)


def capture_target(
    hwnd: int,
    client_only: bool = True,
    max_width: int = 0,
    capture_fn: Callable[[int, bool, int], tuple[bool, Any, dict[str, Any]]] | None = None,
) -> CaptureResult:
    """在弹窗前同步静默定格游戏画面，保留鼠标悬停浮窗/提示气泡。"""
    captured_at = datetime.now().astimezone()
    fn = capture_fn or capture_window.capture_window_image
    try:
        ok, img, meta = fn(hwnd, client_only, max_width)
    except Exception as exc:  # pragma: no cover - defensive runtime guard
        return CaptureResult(
            ok=False,
            image=None,
            window_info={"hwnd": int(hwnd or 0)},
            captured_at=captured_at,
            error=f"抓帧异常: {exc}",
            meta={},
        )

    window_info = dict(meta.get("window") or {})
    if img is not None and not window_info.get("client_size"):
        window_info["client_size"] = (img.width, img.height)

    return CaptureResult(
        ok=bool(ok and img is not None),
        image=img,
        window_info=window_info,
        method=str(meta.get("method") or "PrintWindow"),
        black_frame_suspected=bool(meta.get("black_frame_suspected", False)),
        captured_at=captured_at,
        error=meta.get("error"),
        meta=meta,
    )


def restore_window_focus(hwnd: int) -> bool:
    """编辑窗关闭后尽量将键盘/鼠标焦点切回目标游戏窗口，绝不抛异常。"""
    if sys.platform != "win32" or _user32 is None or not hwnd:
        return False
    try:
        if not _user32.IsWindow(hwnd) or _user32.IsIconic(hwnd):
            return False
        _user32.BringWindowToTop(hwnd)
        return bool(_user32.SetForegroundWindow(hwnd))
    except OSError:
        return False
