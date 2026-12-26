#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""toast_ui.py — 右下角置顶不抢焦点的轻量提示条（WS_EX_NOACTIVATE | WS_EX_TOOLWINDOW）。"""

from __future__ import annotations

import ctypes
from ctypes import wintypes
import sys
from typing import Any

GWL_EXSTYLE = -20
WS_EX_TOPMOST = 0x00000008
WS_EX_TOOLWINDOW = 0x00000080
WS_EX_NOACTIVATE = 0x08000000

HWND_TOPMOST = -1
SWP_NOSIZE = 0x0001
SWP_NOMOVE = 0x0002
SWP_NOACTIVATE = 0x0010
SWP_SHOWWINDOW = 0x0040
SW_SHOWNOACTIVATE = 4
SPI_GETWORKAREA = 0x0030
GA_ROOT = 2

if sys.platform == "win32":
    _user32 = ctypes.WinDLL("user32", use_last_error=True)
    _LONG_PTR = ctypes.c_ssize_t

    _get_window_long = getattr(_user32, "GetWindowLongPtrW", _user32.GetWindowLongW)
    _get_window_long.argtypes = [wintypes.HWND, ctypes.c_int]
    _get_window_long.restype = _LONG_PTR

    _set_window_long = getattr(_user32, "SetWindowLongPtrW", _user32.SetWindowLongW)
    _set_window_long.argtypes = [wintypes.HWND, ctypes.c_int, _LONG_PTR]
    _set_window_long.restype = _LONG_PTR

    _user32.SetWindowPos.argtypes = [
        wintypes.HWND,
        ctypes.c_void_p,
        ctypes.c_int,
        ctypes.c_int,
        ctypes.c_int,
        ctypes.c_int,
        wintypes.UINT,
    ]
    _user32.SetWindowPos.restype = wintypes.BOOL
    _user32.ShowWindow.argtypes = [wintypes.HWND, ctypes.c_int]
    _user32.ShowWindow.restype = wintypes.BOOL
    _user32.SystemParametersInfoW.argtypes = [wintypes.UINT, wintypes.UINT, ctypes.c_void_p, wintypes.UINT]
    _user32.SystemParametersInfoW.restype = wintypes.BOOL
    _user32.GetAncestor.argtypes = [wintypes.HWND, wintypes.UINT]
    _user32.GetAncestor.restype = wintypes.HWND
else:  # pragma: no cover
    _user32 = None
    _get_window_long = None
    _set_window_long = None


def _get_work_area() -> tuple[int, int, int, int]:
    if sys.platform == "win32" and _user32 is not None:
        rc = wintypes.RECT()
        if _user32.SystemParametersInfoW(SPI_GETWORKAREA, 0, ctypes.byref(rc), 0):
            return (int(rc.left), int(rc.top), int(rc.right), int(rc.bottom))
    return (0, 0, 1920, 1040)


def apply_noactivate_style(hwnd: int) -> bool:
    """为浮条顶层 HWND 施加 WS_EX_NOACTIVATE | WS_EX_TOOLWINDOW | WS_EX_TOPMOST，确保绝不抢焦点。"""
    if sys.platform != "win32" or _user32 is None or not hwnd:
        return False
    try:
        top_hwnd = int(_user32.GetAncestor(hwnd, GA_ROOT) or hwnd)
        style = int(_get_window_long(top_hwnd, GWL_EXSTYLE))
        new_style = style | WS_EX_NOACTIVATE | WS_EX_TOOLWINDOW | WS_EX_TOPMOST
        _set_window_long(top_hwnd, GWL_EXSTYLE, new_style)
        _user32.SetWindowPos(
            top_hwnd,
            ctypes.c_void_p(HWND_TOPMOST),
            0,
            0,
            0,
            0,
            SWP_NOMOVE | SWP_NOSIZE | SWP_NOACTIVATE | SWP_SHOWWINDOW,
        )
        _user32.ShowWindow(top_hwnd, SW_SHOWNOACTIVATE)
        return True
    except OSError:
        return False


class ToastManager:
    """管理右下角单实例不抢焦点轻提示，默认 1.8 秒自动销毁。"""

    _ACCENT_COLORS = {
        "success": "#22C55E",
        "info": "#38BDF8",
        "warning": "#F59E0B",
        "error": "#EF4444",
    }

    def __init__(self, master: Any, default_duration_ms: int = 1800) -> None:
        self.master = master
        self.default_duration_ms = max(400, int(default_duration_ms))
        self._active_win: Any = None
        self._after_id: str | None = None

    def dismiss(self) -> None:
        if self._after_id is not None:
            try:
                self.master.after_cancel(self._after_id)
            except Exception:
                pass
            self._after_id = None
        if self._active_win is not None:
            try:
                self._active_win.destroy()
            except Exception:
                pass
            self._active_win = None

    def show(
        self,
        title: str,
        subtitle: str = "",
        *,
        level: str = "success",
        duration_ms: int | None = None,
    ) -> None:
        import tkinter as tk

        self.dismiss()
        accent = self._ACCENT_COLORS.get(level, self._ACCENT_COLORS["info"])
        ttl = max(400, int(duration_ms if duration_ms is not None else self.default_duration_ms))

        win = tk.Toplevel(self.master)
        win.withdraw()
        win.overrideredirect(True)
        win.configure(bg="#1E212B")
        win.attributes("-topmost", True)

        outer = tk.Frame(win, bg="#1E212B", highlightbackground="#383E52", highlightthickness=1)
        outer.pack(fill="both", expand=True)

        tk.Frame(outer, bg=accent, width=5).pack(side="left", fill="y")

        body = tk.Frame(outer, bg="#1E212B", padx=12, pady=9)
        body.pack(side="left", fill="both", expand=True)

        tk.Label(
            body,
            text=title,
            bg="#1E212B",
            fg="#F9FAFB",
            font=("Microsoft YaHei UI", 10, "bold"),
            anchor="w",
            justify="left",
        ).pack(fill="x")

        if subtitle:
            tk.Label(
                body,
                text=subtitle,
                bg="#1E212B",
                fg="#CBD5E1",
                font=("Microsoft YaHei UI", 9),
                anchor="w",
                justify="left",
                wraplength=320,
            ).pack(fill="x", pady=(2, 0))

        win.update_idletasks()
        w = max(240, win.winfo_reqwidth())
        h = win.winfo_reqheight()
        _wa_l, _wa_t, wa_r, wa_b = _get_work_area()
        pos_x = max(8, wa_r - w - 20)
        pos_y = max(8, wa_b - h - 20)
        win.geometry(f"{w}x{h}+{pos_x}+{pos_y}")

        hwnd = int(win.winfo_id())
        if apply_noactivate_style(hwnd):
            # WS_EX_NOACTIVATE 已就位，通知 Tk 映射子控件并保持不抢焦点置顶
            win.deiconify()
            apply_noactivate_style(hwnd)
        else:
            win.deiconify()

        self._active_win = win
        self._after_id = self.master.after(ttl, self.dismiss)
