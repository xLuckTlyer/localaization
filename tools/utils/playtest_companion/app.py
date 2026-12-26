#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""app.py — 跨引擎试玩反馈伴侣主入口（Win32 全局热键、原生托盘、首次补录与 CLI）。"""

from __future__ import annotations

import argparse
import ctypes
from ctypes import wintypes
from datetime import datetime
import os
from pathlib import Path
import queue
import sys
import tempfile
import threading
from typing import Any, Callable

_TOOLS_DIR = str(Path(__file__).resolve().parent.parent)
if _TOOLS_DIR not in sys.path:
    sys.path.insert(0, _TOOLS_DIR)

import capture_window  # noqa: E402
from playtest_companion.capture_service import capture_target, restore_window_focus  # noqa: E402
from playtest_companion.config import (  # noqa: E402
    ConfigError,
    MOD_NOREPEAT,
    ensure_local_config,
    expand_windows_path,
    get_default_config_path,
    get_example_config_path,
    list_registered_projects,
    load_config,
    parse_hotkey,
    resolve_feedback_root,
    save_config,
    upsert_game_entry,
)
from playtest_companion.editor_ui import (  # noqa: E402
    AnnotationEditorWindow,
    render_annotations,
    summarize_annotations,
)
from playtest_companion.log_tailer import LogTailer  # noqa: E402
from playtest_companion.storage import (  # noqa: E402
    GitSafetyError,
    check_git_ignored,
    get_day_dir,
    next_sequence_number,
    save_feedback_entry,
)
from playtest_companion.toast_ui import ToastManager  # noqa: E402
from playtest_companion.window_tracker import WindowTracker  # noqa: E402

# Win32 常量（仅 Windows 托盘与全局热键循环使用）
WM_NULL = 0x0000
WM_DESTROY = 0x0002
WM_CLOSE = 0x0010
WM_COMMAND = 0x0111
WM_TIMER = 0x0113
WM_HOTKEY = 0x0312
WM_USER = 0x0400
WM_TRAYICON = WM_USER + 20
WM_RELOAD_HOTKEY = WM_USER + 21
WM_UPDATE_TOOLTIP = WM_USER + 22
WM_TOGGLE_PAUSE = WM_USER + 23
WM_SYNC_HOTKEY = WM_USER + 24
WM_LBUTTONDBLCLK = 0x0203
WM_RBUTTONUP = 0x0205
WM_CONTEXTMENU = 0x007B

EVENT_SYSTEM_FOREGROUND = 0x0003
WINEVENT_OUTOFCONTEXT = 0x0000
DIB_RGB_COLORS = 0
ERROR_ALREADY_EXISTS = 183
SINGLE_INSTANCE_MUTEX_NAME = "Local\\PlaytestCompanionSingleton"

NIF_MESSAGE = 0x00000001
NIF_ICON = 0x00000002
NIF_TIP = 0x00000004
NIM_ADD = 0x00000000
NIM_MODIFY = 0x00000001
NIM_DELETE = 0x00000002

MF_STRING = 0x00000000
MF_GRAYED = 0x00000001
MF_SEPARATOR = 0x00000800
TPM_RIGHTBUTTON = 0x0002
TPM_NONOTIFY = 0x0080
TPM_RETURNCMD = 0x0100

IDI_APPLICATION = 32512
HOTKEY_ID = 1
POLL_TIMER_ID = 101
POLL_INTERVAL_MS = 1500

MENU_STATUS = 1000
MENU_CAPTURE_NOW = 1001
MENU_LOCK_WINDOW = 1002
MENU_OPEN_TODAY = 1003
MENU_OPEN_CONFIG = 1004
MENU_RELOAD_CONFIG = 1005
MENU_TOGGLE_PAUSE = 1006
MENU_EXIT = 1007


class _GUID(ctypes.Structure):
    _fields_ = [
        ("Data1", wintypes.DWORD),
        ("Data2", wintypes.WORD),
        ("Data3", wintypes.WORD),
        ("Data4", ctypes.c_ubyte * 8),
    ]


class _NOTIFYICONDATAW(ctypes.Structure):
    _fields_ = [
        ("cbSize", wintypes.DWORD),
        ("hWnd", wintypes.HWND),
        ("uID", wintypes.UINT),
        ("uFlags", wintypes.UINT),
        ("uCallbackMessage", wintypes.UINT),
        ("hIcon", wintypes.HICON),
        ("szTip", ctypes.c_wchar * 128),
        ("dwState", wintypes.DWORD),
        ("dwStateMask", wintypes.DWORD),
        ("szInfo", ctypes.c_wchar * 256),
        ("uTimeoutOrVersion", wintypes.UINT),
        ("szInfoTitle", ctypes.c_wchar * 64),
        ("dwInfoFlags", wintypes.DWORD),
        ("guidItem", _GUID),
        ("hBalloonIcon", wintypes.HICON),
    ]


_LRESULT = ctypes.c_ssize_t
_WNDPROC = ctypes.WINFUNCTYPE(_LRESULT, wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM)
_WINEVENTPROC = ctypes.WINFUNCTYPE(
    None,
    wintypes.HANDLE,
    wintypes.DWORD,
    wintypes.HWND,
    wintypes.LONG,
    wintypes.LONG,
    wintypes.DWORD,
    wintypes.DWORD,
)


class _ICONINFO(ctypes.Structure):
    _fields_ = [
        ("fIcon", wintypes.BOOL),
        ("xHotspot", wintypes.DWORD),
        ("yHotspot", wintypes.DWORD),
        ("hbmMask", wintypes.HBITMAP),
        ("hbmColor", wintypes.HBITMAP),
    ]


class _WNDCLASSW(ctypes.Structure):
    _fields_ = [
        ("style", wintypes.UINT),
        ("lpfnWndProc", _WNDPROC),
        ("cbClsExtra", ctypes.c_int),
        ("cbWndExtra", ctypes.c_int),
        ("hInstance", wintypes.HINSTANCE),
        ("hIcon", wintypes.HICON),
        ("hCursor", wintypes.HICON),
        ("hbrBackground", wintypes.HBRUSH),
        ("lpszMenuName", wintypes.LPCWSTR),
        ("lpszClassName", wintypes.LPCWSTR),
    ]


if sys.platform == "win32":
    _user32 = ctypes.WinDLL("user32", use_last_error=True)
    _gdi32 = ctypes.WinDLL("gdi32", use_last_error=True)
    _shell32 = ctypes.WinDLL("shell32", use_last_error=True)
    _kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)

    _kernel32.GetModuleHandleW.argtypes = [wintypes.LPCWSTR]
    _kernel32.GetModuleHandleW.restype = wintypes.HMODULE
    _kernel32.CreateMutexW.argtypes = [ctypes.c_void_p, wintypes.BOOL, wintypes.LPCWSTR]
    _kernel32.CreateMutexW.restype = wintypes.HANDLE
    _kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    _kernel32.CloseHandle.restype = wintypes.BOOL

    _gdi32.CreateDIBSection.argtypes = [
        wintypes.HDC,
        ctypes.c_void_p,
        wintypes.UINT,
        ctypes.POINTER(ctypes.c_void_p),
        wintypes.HANDLE,
        wintypes.DWORD,
    ]
    _gdi32.CreateDIBSection.restype = wintypes.HBITMAP
    _gdi32.CreateBitmap.argtypes = [
        ctypes.c_int,
        ctypes.c_int,
        wintypes.UINT,
        wintypes.UINT,
        ctypes.c_void_p,
    ]
    _gdi32.CreateBitmap.restype = wintypes.HBITMAP
    _gdi32.DeleteObject.argtypes = [wintypes.HGDIOBJ]
    _gdi32.DeleteObject.restype = wintypes.BOOL

    _user32.LoadIconW.argtypes = [wintypes.HINSTANCE, ctypes.c_void_p]
    _user32.LoadIconW.restype = wintypes.HICON
    _user32.CreateIconIndirect.argtypes = [ctypes.POINTER(_ICONINFO)]
    _user32.CreateIconIndirect.restype = wintypes.HICON
    _user32.DestroyIcon.argtypes = [wintypes.HICON]
    _user32.DestroyIcon.restype = wintypes.BOOL
    _user32.SetWinEventHook.argtypes = [
        wintypes.DWORD,
        wintypes.DWORD,
        wintypes.HMODULE,
        _WINEVENTPROC,
        wintypes.DWORD,
        wintypes.DWORD,
        wintypes.DWORD,
    ]
    _user32.SetWinEventHook.restype = wintypes.HANDLE
    _user32.UnhookWinEvent.argtypes = [wintypes.HANDLE]
    _user32.UnhookWinEvent.restype = wintypes.BOOL
    _user32.RegisterClassW.argtypes = [ctypes.POINTER(_WNDCLASSW)]
    _user32.RegisterClassW.restype = wintypes.ATOM
    _user32.UnregisterClassW.argtypes = [wintypes.LPCWSTR, wintypes.HINSTANCE]
    _user32.UnregisterClassW.restype = wintypes.BOOL
    _user32.CreateWindowExW.argtypes = [
        wintypes.DWORD,
        wintypes.LPCWSTR,
        wintypes.LPCWSTR,
        wintypes.DWORD,
        ctypes.c_int,
        ctypes.c_int,
        ctypes.c_int,
        ctypes.c_int,
        wintypes.HWND,
        wintypes.HMENU,
        wintypes.HINSTANCE,
        ctypes.c_void_p,
    ]
    _user32.CreateWindowExW.restype = wintypes.HWND
    _user32.DestroyWindow.argtypes = [wintypes.HWND]
    _user32.DestroyWindow.restype = wintypes.BOOL
    _user32.DefWindowProcW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
    _user32.DefWindowProcW.restype = _LRESULT
    _user32.GetMessageW.argtypes = [ctypes.POINTER(wintypes.MSG), wintypes.HWND, wintypes.UINT, wintypes.UINT]
    _user32.GetMessageW.restype = wintypes.BOOL
    _user32.TranslateMessage.argtypes = [ctypes.POINTER(wintypes.MSG)]
    _user32.TranslateMessage.restype = wintypes.BOOL
    _user32.DispatchMessageW.argtypes = [ctypes.POINTER(wintypes.MSG)]
    _user32.DispatchMessageW.restype = _LRESULT
    _user32.PostQuitMessage.argtypes = [ctypes.c_int]
    _user32.PostQuitMessage.restype = None
    _user32.PostMessageW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
    _user32.PostMessageW.restype = wintypes.BOOL
    _user32.RegisterHotKey.argtypes = [wintypes.HWND, ctypes.c_int, wintypes.UINT, wintypes.UINT]
    _user32.RegisterHotKey.restype = wintypes.BOOL
    _user32.UnregisterHotKey.argtypes = [wintypes.HWND, ctypes.c_int]
    _user32.UnregisterHotKey.restype = wintypes.BOOL
    _user32.SetTimer.argtypes = [wintypes.HWND, ctypes.c_size_t, wintypes.UINT, ctypes.c_void_p]
    _user32.SetTimer.restype = ctypes.c_size_t
    _user32.KillTimer.argtypes = [wintypes.HWND, ctypes.c_size_t]
    _user32.KillTimer.restype = wintypes.BOOL
    _user32.CreatePopupMenu.argtypes = []
    _user32.CreatePopupMenu.restype = wintypes.HMENU
    _user32.AppendMenuW.argtypes = [wintypes.HMENU, wintypes.UINT, ctypes.c_size_t, wintypes.LPCWSTR]
    _user32.AppendMenuW.restype = wintypes.BOOL
    _user32.DestroyMenu.argtypes = [wintypes.HMENU]
    _user32.DestroyMenu.restype = wintypes.BOOL
    _user32.TrackPopupMenu.argtypes = [
        wintypes.HMENU,
        wintypes.UINT,
        ctypes.c_int,
        ctypes.c_int,
        ctypes.c_int,
        wintypes.HWND,
        ctypes.c_void_p,
    ]
    _user32.TrackPopupMenu.restype = wintypes.BOOL
    _user32.GetCursorPos.argtypes = [ctypes.POINTER(wintypes.POINT)]
    _user32.GetCursorPos.restype = wintypes.BOOL
    _user32.SetForegroundWindow.argtypes = [wintypes.HWND]
    _user32.SetForegroundWindow.restype = wintypes.BOOL
    _user32.RegisterWindowMessageW.argtypes = [wintypes.LPCWSTR]
    _user32.RegisterWindowMessageW.restype = wintypes.UINT
    _user32.MessageBoxW.argtypes = [wintypes.HWND, wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.UINT]
    _user32.MessageBoxW.restype = ctypes.c_int

    _shell32.Shell_NotifyIconW.argtypes = [wintypes.DWORD, ctypes.POINTER(_NOTIFYICONDATAW)]
    _shell32.Shell_NotifyIconW.restype = wintypes.BOOL
else:  # pragma: no cover
    _user32 = None
    _gdi32 = None
    _shell32 = None
    _kernel32 = None


def create_custom_tray_icon(size: int = 32) -> int:
    """在内存中绘制高辨识度托盘图标（深蓝底 + 亮红取景框 + 白色快门点），返回 HICON。"""
    if sys.platform != "win32" or _user32 is None or _gdi32 is None:
        return 0
    try:
        from PIL import Image, ImageDraw

        img = Image.new("RGBA", (size, size), (0, 0, 0, 0))
        draw = ImageDraw.Draw(img, "RGBA")
        # 圆角深蓝底徽章
        draw.rounded_rectangle([1, 1, size - 2, size - 2], radius=7, fill=(24, 34, 54, 255), outline=(71, 85, 105, 255), width=1)
        # 亮红取景框（红框标注象征）
        draw.rectangle([6, 7, size - 7, size - 8], outline=(255, 59, 59, 255), width=3)
        # 中心白色焦点/快门圆点
        c = size // 2
        draw.ellipse([c - 3, c - 3, c + 3, c + 3], fill=(248, 250, 252, 255))

        bgra_bytes = img.tobytes("raw", "BGRA")
        bmi = capture_window.BITMAPINFO()
        bmi.bmiHeader.biSize = ctypes.sizeof(capture_window.BITMAPINFOHEADER)
        bmi.bmiHeader.biWidth = size
        bmi.bmiHeader.biHeight = -size
        bmi.bmiHeader.biPlanes = 1
        bmi.bmiHeader.biBitCount = 32

        bits_ptr = ctypes.c_void_p()
        hbm_color = _gdi32.CreateDIBSection(None, ctypes.byref(bmi), DIB_RGB_COLORS, ctypes.byref(bits_ptr), None, 0)
        if not hbm_color or not bits_ptr.value:
            return 0
        # MSDN: 单色 1bpp 位图行按 WORD(2字节) 对齐，传入显式全 0 缓冲区确保无未定义像素
        mask_row_bytes = ((size + 15) // 16) * 2
        zero_mask = ctypes.create_string_buffer(mask_row_bytes * size)
        hbm_mask = _gdi32.CreateBitmap(size, size, 1, 1, zero_mask)
        if not hbm_mask:
            _gdi32.DeleteObject(hbm_color)
            return 0
        try:
            ctypes.memmove(bits_ptr.value, bgra_bytes, len(bgra_bytes))
            ii = _ICONINFO()
            ii.fIcon = True
            ii.hbmMask = hbm_mask
            ii.hbmColor = hbm_color
            hicon = int(_user32.CreateIconIndirect(ctypes.byref(ii)) or 0)
            return hicon
        finally:
            _gdi32.DeleteObject(hbm_color)
            _gdi32.DeleteObject(hbm_mask)
    except Exception:
        return 0


def acquire_single_instance_mutex(name: str = SINGLE_INSTANCE_MUTEX_NAME) -> tuple[bool, int]:
    """创建 Windows 命名互斥体防止伴侣重复启动。返回 `(acquired, handle)`。"""
    if sys.platform != "win32" or _kernel32 is None:
        return True, 0
    handle = int(_kernel32.CreateMutexW(None, False, name) or 0)
    if not handle:
        return True, 0
    if ctypes.get_last_error() == ERROR_ALREADY_EXISTS:
        _kernel32.CloseHandle(handle)
        return False, 0
    return True, handle


def release_single_instance_mutex(handle: int) -> None:
    if sys.platform == "win32" and _kernel32 is not None and handle:
        _kernel32.CloseHandle(handle)


class Win32TrayHotkeyService:
    """后台 Win32 消息循环线程：承载动态按需 RegisterHotKey、前景切换事件钩子与原生系统托盘。"""

    def __init__(
        self,
        *,
        hotkey_str: str,
        on_hotkey: Callable[[], None],
        on_poll: Callable[[], None],
        on_menu_action: Callable[[str], None],
        get_status_label: Callable[[], str],
        on_hotkey_error: Callable[[str], None],
        should_enable_hotkey: Callable[[], bool] | None = None,
    ) -> None:
        self._hotkey_str = hotkey_str
        self._on_hotkey = on_hotkey
        self._on_poll = on_poll
        self._on_menu_action = on_menu_action
        self._get_status_label = get_status_label
        self._on_hotkey_error = on_hotkey_error
        self._should_enable_hotkey = should_enable_hotkey or (lambda: True)

        self.paused = False
        self.hotkey_registered = False
        self._hwnd: int = 0
        self._hinst: int = 0
        self._custom_hicon: int = 0
        self._win_event_hook: int = 0
        self._tray_added: bool = False
        self._wm_taskbar_created: int = 0
        self._last_hotkey_error_key: str = ""
        self._class_name = f"PlaytestCompanionTray_{os.getpid()}_{id(self)}"
        self._wndproc_ref = _WNDPROC(self._wndproc)
        self._winevent_ref = _WINEVENTPROC(self._on_foreground_win_event)
        self._ready_event = threading.Event()
        self._thread: threading.Thread | None = None
        self._lock = threading.Lock()

    def start(self) -> None:
        if sys.platform != "win32" or _user32 is None:
            raise RuntimeError("Win32 托盘与全局热键仅支持 Windows 平台")
        self._thread = threading.Thread(target=self._run_loop, name="Win32TrayHotkey", daemon=True)
        self._thread.start()
        self._ready_event.wait(timeout=5.0)

    def stop(self) -> None:
        if self._hwnd and _user32 is not None:
            _user32.PostMessageW(self._hwnd, WM_CLOSE, 0, 0)
        if self._thread is not None:
            self._thread.join(timeout=3.0)

    def request_tooltip_refresh(self) -> None:
        if self._hwnd and _user32 is not None:
            _user32.PostMessageW(self._hwnd, WM_UPDATE_TOOLTIP, 0, 0)

    def request_sync_hotkey(self) -> None:
        if self._hwnd and _user32 is not None:
            _user32.PostMessageW(self._hwnd, WM_SYNC_HOTKEY, 0, 0)

    def request_reload_hotkey(self, new_hotkey_str: str) -> None:
        with self._lock:
            self._hotkey_str = new_hotkey_str
            self._last_hotkey_error_key = ""
        if self._hwnd and _user32 is not None:
            _user32.PostMessageW(self._hwnd, WM_RELOAD_HOTKEY, 0, 0)

    def request_toggle_pause(self) -> None:
        if self._hwnd and _user32 is not None:
            _user32.PostMessageW(self._hwnd, WM_TOGGLE_PAUSE, 0, 0)

    def _build_nid(self, tip: str) -> _NOTIFYICONDATAW:
        nid = _NOTIFYICONDATAW()
        nid.cbSize = ctypes.sizeof(_NOTIFYICONDATAW)
        nid.hWnd = self._hwnd
        nid.uID = 1
        nid.uFlags = NIF_MESSAGE | NIF_ICON | NIF_TIP
        nid.uCallbackMessage = WM_TRAYICON
        nid.hIcon = self._custom_hicon or _user32.LoadIconW(None, ctypes.c_void_p(IDI_APPLICATION))
        nid.szTip = tip[:127]
        return nid

    def _sync_hotkey_state(self, *, force_reregister: bool = False) -> None:
        if not self._hwnd:
            return
        if force_reregister and self.hotkey_registered:
            _user32.UnregisterHotKey(self._hwnd, HOTKEY_ID)
            self.hotkey_registered = False

        want_active = (not self.paused) and bool(self._should_enable_hotkey())
        if not want_active:
            if self.hotkey_registered:
                _user32.UnregisterHotKey(self._hwnd, HOTKEY_ID)
                self.hotkey_registered = False
            self._last_hotkey_error_key = ""
            return

        if self.hotkey_registered:
            return

        with self._lock:
            hk_text = self._hotkey_str
        try:
            mods, vk, normalized = parse_hotkey(hk_text)
        except ConfigError as exc:
            err_key = f"parse:{hk_text}"
            if self._last_hotkey_error_key != err_key:
                self._last_hotkey_error_key = err_key
                self._on_hotkey_error(str(exc))
            return

        ok = bool(_user32.RegisterHotKey(self._hwnd, HOTKEY_ID, mods | MOD_NOREPEAT, vk))
        if ok:
            self.hotkey_registered = True
            self._last_hotkey_error_key = ""
        else:
            err = ctypes.get_last_error()
            err_key = f"win32:{normalized}:{err}"
            if self._last_hotkey_error_key != err_key:
                self._last_hotkey_error_key = err_key
                self._on_hotkey_error(
                    f"全局热键 {normalized} 注册失败（Win32 错误码 {err}，可能被其它软件或游戏占用）。"
                    f"可在托盘打开本机对照表修改 hotkey 字段后重新加载。"
                )

    def _on_foreground_win_event(
        self,
        _hook: int,
        _event: int,
        _hwnd: int,
        _id_object: int,
        _id_child: int,
        _event_thread: int,
        _event_time: int,
    ) -> None:
        self._on_poll()
        self._sync_hotkey_state()
        self._update_tooltip()

    def _build_tooltip_text(self) -> str:
        status = self._get_status_label()
        with self._lock:
            hk = self._hotkey_str
        if self.paused:
            state_tag = "已暂停"
        elif self.hotkey_registered:
            state_tag = f"已激活 {hk}"
        else:
            state_tag = "待命·未占热键"
        return f"试玩反馈伴侣 | {status} ({state_tag})"

    def _add_tray_icon(self, tip: str = "试玩反馈伴侣") -> bool:
        if not self._hwnd:
            return False
        nid = self._build_nid(tip)
        ok = bool(_shell32.Shell_NotifyIconW(NIM_ADD, ctypes.byref(nid)))
        self._tray_added = ok
        return ok

    def _update_tooltip(self) -> None:
        if not self._hwnd:
            return
        tip = self._build_tooltip_text()
        if not self._tray_added:
            self._add_tray_icon(tip)
            return
        nid = self._build_nid(tip)
        if not bool(_shell32.Shell_NotifyIconW(NIM_MODIFY, ctypes.byref(nid))):
            self._tray_added = False
            self._add_tray_icon(tip)

    def _show_context_menu(self) -> None:
        menu = _user32.CreatePopupMenu()
        if not menu:
            return
        try:
            status = self._get_status_label()
            with self._lock:
                hk = self._hotkey_str
            if self.paused:
                hk_state = "已暂停"
            elif self.hotkey_registered:
                hk_state = f"热键已激活 {hk}"
            else:
                hk_state = f"待命（不占 {hk}）"
            _user32.AppendMenuW(menu, MF_STRING | MF_GRAYED, MENU_STATUS, f"状态：{status} · {hk_state}")
            _user32.AppendMenuW(menu, MF_SEPARATOR, 0, None)
            _user32.AppendMenuW(menu, MF_STRING, MENU_CAPTURE_NOW, f"立即抓图 ({hk})")
            _user32.AppendMenuW(menu, MF_STRING, MENU_LOCK_WINDOW, "手动锁定 / 登记窗口...")
            _user32.AppendMenuW(menu, MF_STRING, MENU_OPEN_TODAY, "打开今日反馈目录")
            _user32.AppendMenuW(menu, MF_STRING, MENU_OPEN_CONFIG, "打开本机对照表 (JSON)")
            _user32.AppendMenuW(menu, MF_STRING, MENU_RELOAD_CONFIG, "重新加载对照表")
            pause_label = "恢复热键监听" if self.paused else "暂停热键监听"
            _user32.AppendMenuW(menu, MF_STRING, MENU_TOGGLE_PAUSE, pause_label)
            _user32.AppendMenuW(menu, MF_SEPARATOR, 0, None)
            _user32.AppendMenuW(menu, MF_STRING, MENU_EXIT, "退出伴侣")

            pt = wintypes.POINT()
            _user32.GetCursorPos(ctypes.byref(pt))
            _user32.SetForegroundWindow(self._hwnd)
            cmd = int(
                _user32.TrackPopupMenu(
                    menu,
                    TPM_RIGHTBUTTON | TPM_NONOTIFY | TPM_RETURNCMD,
                    pt.x,
                    pt.y,
                    0,
                    self._hwnd,
                    None,
                )
            )
            _user32.PostMessageW(self._hwnd, WM_NULL, 0, 0)
            self._dispatch_menu_cmd(cmd)
        finally:
            _user32.DestroyMenu(menu)

    def _dispatch_menu_cmd(self, cmd: int) -> None:
        mapping = {
            MENU_CAPTURE_NOW: "capture_now",
            MENU_LOCK_WINDOW: "lock_window",
            MENU_OPEN_TODAY: "open_today",
            MENU_OPEN_CONFIG: "open_config",
            MENU_RELOAD_CONFIG: "reload_config",
            MENU_TOGGLE_PAUSE: "toggle_pause",
            MENU_EXIT: "exit",
        }
        action = mapping.get(cmd)
        if action:
            self._on_menu_action(action)

    def _wndproc(self, hwnd: int, msg: int, wparam: int, lparam: int) -> int:
        if self._wm_taskbar_created and msg == self._wm_taskbar_created:
            self._tray_added = False
            self._add_tray_icon(self._build_tooltip_text())
            return 0
        if msg == WM_HOTKEY and wparam == HOTKEY_ID:
            if not self.paused:
                self._on_hotkey()
            return 0
        if msg == WM_TIMER and wparam == POLL_TIMER_ID:
            self._on_poll()
            self._sync_hotkey_state()
            self._update_tooltip()
            return 0
        if msg == WM_TRAYICON:
            evt = lparam & 0xFFFF
            if evt in (WM_RBUTTONUP, WM_CONTEXTMENU):
                self._show_context_menu()
            elif evt == WM_LBUTTONDBLCLK:
                self._on_menu_action("open_today")
            return 0
        if msg == WM_UPDATE_TOOLTIP:
            self._update_tooltip()
            return 0
        if msg == WM_SYNC_HOTKEY:
            self._sync_hotkey_state()
            self._update_tooltip()
            return 0
        if msg == WM_RELOAD_HOTKEY:
            self._sync_hotkey_state(force_reregister=True)
            self._update_tooltip()
            return 0
        if msg == WM_TOGGLE_PAUSE:
            self.paused = not self.paused
            self._sync_hotkey_state(force_reregister=True)
            self._update_tooltip()
            return 0
        if msg == WM_CLOSE:
            _user32.DestroyWindow(hwnd)
            return 0
        if msg == WM_DESTROY:
            _user32.KillTimer(hwnd, POLL_TIMER_ID)
            if self._win_event_hook:
                _user32.UnhookWinEvent(self._win_event_hook)
                self._win_event_hook = 0
            if self.hotkey_registered:
                _user32.UnregisterHotKey(hwnd, HOTKEY_ID)
                self.hotkey_registered = False
            nid = self._build_nid("")
            if self._tray_added:
                _shell32.Shell_NotifyIconW(NIM_DELETE, ctypes.byref(nid))
                self._tray_added = False
            if self._custom_hicon:
                _user32.DestroyIcon(self._custom_hicon)
                self._custom_hicon = 0
            _user32.PostQuitMessage(0)
            return 0
        return int(_user32.DefWindowProcW(hwnd, msg, wparam, lparam))

    def _run_loop(self) -> None:
        self._hinst = int(_kernel32.GetModuleHandleW(None) or 0)
        wc = _WNDCLASSW()
        wc.lpfnWndProc = self._wndproc_ref
        wc.hInstance = self._hinst
        wc.lpszClassName = self._class_name
        _user32.RegisterClassW(ctypes.byref(wc))

        self._hwnd = int(
            _user32.CreateWindowExW(
                0,
                self._class_name,
                "PlaytestCompanionHidden",
                0,
                0,
                0,
                0,
                0,
                None,
                None,
                self._hinst,
                None,
            )
            or 0
        )

        if self._hwnd:
            self._wm_taskbar_created = int(_user32.RegisterWindowMessageW("TaskbarCreated") or 0)
            self._custom_hicon = create_custom_tray_icon(32)
            # 首次 NIM_ADD 用干净名称，避免 Win11 在任务栏设置中永久快照为“启动中…”
            self._add_tray_icon("试玩反馈伴侣")
            self._win_event_hook = int(
                _user32.SetWinEventHook(
                    EVENT_SYSTEM_FOREGROUND,
                    EVENT_SYSTEM_FOREGROUND,
                    None,
                    self._winevent_ref,
                    0,
                    0,
                    WINEVENT_OUTOFCONTEXT,
                )
                or 0
            )
            self._sync_hotkey_state()
            _user32.SetTimer(self._hwnd, POLL_TIMER_ID, POLL_INTERVAL_MS, None)
            self._update_tooltip()

        self._ready_event.set()
        if not self._hwnd:
            return

        msg = wintypes.MSG()
        while _user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
            _user32.TranslateMessage(ctypes.byref(msg))
            _user32.DispatchMessageW(ctypes.byref(msg))

        _user32.UnregisterClassW(self._class_name, self._hinst)
        self._hwnd = 0


class PlaytestCompanionApp:
    """伴侣主协调器：Tk 主线程管理编辑窗/轻提示/登记窗，Win32 后台线程承载热键与托盘。"""

    def __init__(self, config_path: Path, *, silent_start: bool = False, mutex_handle: int = 0) -> None:
        import tkinter as tk

        capture_window.enable_dpi_awareness()
        self._tk = tk
        self.config_path = Path(config_path)
        self.silent_start = bool(silent_start)
        self._mutex_handle = int(mutex_handle or 0)
        self.config = load_config(self.config_path, auto_init=True)
        self.tracker = WindowTracker(self.config.get("games") or [])
        self.tracker.scan_initial_lock()
        self.log_tailer = LogTailer()

        self.root = tk.Tk()
        self.root.withdraw()
        self.toast = ToastManager(self.root, default_duration_ms=int(self.config.get("toast_duration_ms", 1800)))

        self._ui_queue: queue.Queue[tuple[str, Any]] = queue.Queue()
        self._busy_lock = threading.Lock()
        self._modal_open = False
        self._active_editor: AnnotationEditorWindow | None = None
        self._tray: Win32TrayHotkeyService | None = None
        self._running = True

    def _should_enable_hotkey(self) -> bool:
        with self._busy_lock:
            if self._modal_open:
                return False
        scope = str(self.config.get("hotkey_scope", "foreground_game") or "foreground_game")
        return self.tracker.should_enable_hotkey(scope)

    def _status_label(self) -> str:
        snap = self.tracker.get_status_snapshot()
        if snap["locked"]:
            return f"已锁定：{snap['game_name']}"
        return "等待游戏窗口"

    def _handle_hotkey_in_bg(self) -> None:
        with self._busy_lock:
            if self._modal_open:
                return
            self._modal_open = True

        target = self.tracker.resolve_capture_target()
        status = target["status"]

        if status == "ready":
            hwnd = int(target["hwnd"])
            game = target["game"]
            cap = capture_target(hwnd, client_only=True, max_width=0)
            if not cap.ok or cap.image is None:
                with self._busy_lock:
                    self._modal_open = False
                self._ui_queue.put(("toast", ("抓图失败", str(cap.error or "无法读取游戏画面"), "error")))
                return

            log_result = self.log_tailer.sample_sources(
                game.get("log_sources") or [],
                default_tail_lines=int(self.config.get("default_log_tail_lines", 60)),
                max_bytes=int(self.config.get("max_log_bytes_per_capture", 65536)),
            )
            self._ui_queue.put(
                (
                    "open_editor",
                    {
                        "hwnd": hwnd,
                        "game": game,
                        "capture": cap,
                        "log_result": log_result,
                    },
                )
            )
            return

        if status == "minimized":
            with self._busy_lock:
                self._modal_open = False
            game_name = str((target.get("game") or {}).get("display_name") or "目标游戏")
            self._ui_queue.put(
                ("toast", (f"{game_name} 已最小化", "请先还原游戏窗口再按快捷键抓图。", "warning"))
            )
            return

        if status == "unregistered":
            self._ui_queue.put(("register_window", {"target": target, "trigger_capture_after": True}))
            return

        with self._busy_lock:
            self._modal_open = False
        self._ui_queue.put(("toast", ("未检测到游戏窗口", "请先切入游戏窗口，或在托盘菜单手动锁定窗口。", "info")))

    def _handle_poll_in_bg(self) -> None:
        self.tracker.poll_foreground()

    def _handle_menu_action(self, action: str) -> None:
        if action == "capture_now":
            threading.Thread(target=self._handle_hotkey_in_bg, daemon=True).start()
        elif action == "toggle_pause":
            if self._tray is not None:
                self._tray.request_toggle_pause()
            self._ui_queue.put(("toast_pause_state", None))
        else:
            self._ui_queue.put((f"menu_{action}", None))

    def _drain_queue(self) -> None:
        if not self._running:
            return
        while True:
            try:
                event, payload = self._ui_queue.get_nowait()
            except queue.Empty:
                break

            if event == "toast":
                title, subtitle, level = payload
                self.toast.show(title, subtitle, level=level)
            elif event == "toast_pause_state":
                paused = bool(self._tray and self._tray.paused)
                if paused:
                    self.toast.show("已暂停热键监听", "托盘右键可随时恢复。", level="info")
                else:
                    self.toast.show("已恢复热键监听", f"当前热键: {self.config.get('hotkey', 'Alt+Q')}", level="success")
            elif event == "hotkey_error":
                self.toast.show("全局热键注册失败", str(payload), level="error", duration_ms=5000)
            elif event == "open_editor":
                self._open_editor_window(payload)
            elif event == "register_window":
                self._open_lock_or_register_dialog(
                    initial_window=payload["target"].get("window_info"),
                    trigger_capture_after=bool(payload.get("trigger_capture_after")),
                )
            elif event == "menu_lock_window":
                with self._busy_lock:
                    if self._modal_open:
                        continue
                    self._modal_open = True
                self._open_lock_or_register_dialog(initial_window=None, trigger_capture_after=False)
            elif event == "menu_open_today":
                self._open_today_folder()
            elif event == "menu_open_config":
                self._open_path_in_shell(self.config_path)
            elif event == "menu_reload_config":
                self._reload_config()
            elif event == "menu_exit":
                self.shutdown()
                return

        if self._running:
            self.root.after(50, self._drain_queue)

    def _open_editor_window(self, payload: dict[str, Any]) -> None:
        hwnd = int(payload["hwnd"])
        game = payload["game"]
        cap = payload["capture"]
        log_result = payload["log_result"]

        project_id = str(game.get("project_id") or "unknown")
        game_name = str(game.get("display_name") or project_id)

        try:
            feedback_root = resolve_feedback_root(game)
        except ConfigError as exc:
            with self._busy_lock:
                self._modal_open = False
            self.toast.show("反馈目录解析失败", str(exc), level="error", duration_ms=4500)
            return

        day_dir = get_day_dir(feedback_root, cap.captured_at)
        next_seq = next_sequence_number(day_dir)

        def _on_complete(res: dict[str, Any]) -> None:
            self._active_editor = None
            with self._busy_lock:
                self._modal_open = False
            if self._tray is not None:
                self._tray.request_sync_hotkey()

            if res.get("saved"):
                try:
                    saved = save_feedback_entry(
                        feedback_root=feedback_root,
                        project_id=project_id,
                        game_name=game_name,
                        raw_image=cap.image,
                        window_info=cap.window_info,
                        captured_at=cap.captured_at,
                        note=str(res.get("note") or ""),
                        shapes=res.get("shapes") or [],
                        annotated_image=res.get("rendered_image"),
                        capture_method=cap.method,
                        black_frame_suspected=cap.black_frame_suspected,
                        log_result=log_result,
                        enforce_git_ignore=True,
                    )
                except GitSafetyError as exc:
                    restore_window_focus(hwnd)
                    self.toast.show("已拦截：目录未被 .gitignore 忽略", str(exc), level="error", duration_ms=5500)
                    return
                except Exception as exc:
                    restore_window_focus(hwnd)
                    self.toast.show("保存失败", str(exc), level="error", duration_ms=4500)
                    return

                restore_window_focus(hwnd)
                detail_parts = [game_name]
                if saved["annotated_path"] is not None:
                    detail_parts.append("含标注图")
                if saved["log_path"] is not None:
                    hits = int((saved["record"].get("log_capture") or {}).get("error_keyword_hits") or 0)
                    detail_parts.append(f"日志报错 {hits}" if hits > 0 else "含日志")
                self.toast.show(f"已保存 #{saved['seq_str']}", " · ".join(detail_parts), level="success")
            else:
                restore_window_focus(hwnd)

        self._active_editor = AnnotationEditorWindow(
            self.root,
            cap.image,
            game_name=game_name,
            next_seq=next_seq,
            default_tool=str(self.config.get("default_tool", "rect")),
            default_color=str(self.config.get("default_color", "#FF2D2D")),
            default_stroke_width=int(self.config.get("default_stroke_width", 3)),
            black_frame_suspected=cap.black_frame_suspected,
            log_error_hits=int(log_result.get("error_keyword_hits") or 0),
            on_before_destroy=lambda: restore_window_focus(hwnd),
            on_complete=_on_complete,
        )

    def _open_lock_or_register_dialog(
        self,
        *,
        initial_window: dict[str, Any] | None,
        trigger_capture_after: bool,
    ) -> None:
        tk = self._tk
        candidates = self.tracker.list_candidate_windows()
        if initial_window and all(c.get("hwnd") != initial_window.get("hwnd") for c in candidates):
            candidates.insert(0, initial_window)

        if not candidates:
            with self._busy_lock:
                self._modal_open = False
            self.toast.show("无可用窗口", "未找到可锁定的可见游戏窗口。", level="info")
            return

        reg_projects = list_registered_projects()
        proj_ids = [str(p["project_id"]) for p in reg_projects]

        dlg = tk.Toplevel(self.root)
        dlg.title("登记并锁定游戏窗口")
        dlg.configure(bg="#1E212B")
        dlg.attributes("-topmost", True)
        dlg.resizable(False, False)

        def _release_modal() -> None:
            with self._busy_lock:
                self._modal_open = False
            if self._tray is not None:
                self._tray.request_sync_hotkey()
            try:
                dlg.destroy()
            except Exception:
                pass

        dlg.protocol("WM_DELETE_WINDOW", _release_modal)

        frame = tk.Frame(dlg, bg="#1E212B", padx=16, pady=14)
        frame.pack(fill="both", expand=True)

        tk.Label(
            frame,
            text="当前窗口尚未在对照表登记。选择要锁定的窗口与归属项目：",
            bg="#1E212B",
            fg="#E5E7EB",
            font=("Microsoft YaHei UI", 9, "bold"),
            anchor="w",
        ).grid(row=0, column=0, columnspan=2, sticky="w", pady=(0, 10))

        win_labels = [f"{c.get('exe') or '未知进程'} — {c.get('title') or '(无标题)'}" for c in candidates]
        selected_win_var = tk.StringVar(value=win_labels[0])

        tk.Label(frame, text="目标窗口:", bg="#1E212B", fg="#CBD5E1", font=("Microsoft YaHei UI", 9)).grid(
            row=1, column=0, sticky="w", pady=4
        )
        win_menu = tk.OptionMenu(frame, selected_win_var, *win_labels)
        win_menu.configure(bg="#2A2F3D", fg="#F9FAFB", highlightthickness=0, width=46, anchor="w")
        win_menu.grid(row=1, column=1, sticky="ew", pady=4)

        def _suggest_project_id(win_info: dict[str, Any]) -> str:
            title_low = str(win_info.get("title") or "").lower()
            exe_stem = Path(str(win_info.get("exe") or "")).stem.lower()
            for proj in reg_projects:
                pid_cand = str(proj.get("project_id") or "")
                ppath_low = str(proj.get("project_path") or "").lower()
                if pid_cand and (pid_cand.lower() in title_low or pid_cand.lower() in exe_stem):
                    return pid_cand
                if ppath_low and (ppath_low in title_low or ppath_low.replace(" ", "") in exe_stem.replace(" ", "")):
                    return pid_cand
            raw_slug = exe_stem or title_low
            slug = "".join(ch if ch.isalnum() else "-" for ch in raw_slug).strip("-")
            while "--" in slug:
                slug = slug.replace("--", "-")
            return slug[:40] if slug else "custom-game"

        default_pid = _suggest_project_id(candidates[0])
        pid_var = tk.StringVar(value=default_pid)
        tk.Label(frame, text="项目 ID:", bg="#1E212B", fg="#CBD5E1", font=("Microsoft YaHei UI", 9)).grid(
            row=2, column=0, sticky="w", pady=4
        )
        pid_entry = tk.Entry(frame, textvariable=pid_var, bg="#12141A", fg="#F9FAFB", insertbackground="#FFFFFF", width=48)
        pid_entry.grid(row=2, column=1, sticky="ew", pady=4)

        if proj_ids:
            tk.Label(
                frame,
                text="已登记项目: " + ", ".join(proj_ids),
                bg="#1E212B",
                fg="#94A3B8",
                font=("Microsoft YaHei UI", 8),
                wraplength=390,
                justify="left",
            ).grid(row=3, column=1, sticky="w", pady=(0, 6))

        name_var = tk.StringVar(value=str(candidates[0].get("title") or default_pid))
        tk.Label(frame, text="显示名称:", bg="#1E212B", fg="#CBD5E1", font=("Microsoft YaHei UI", 9)).grid(
            row=4, column=0, sticky="w", pady=4
        )
        tk.Entry(frame, textvariable=name_var, bg="#12141A", fg="#F9FAFB", insertbackground="#FFFFFF", width=48).grid(
            row=4, column=1, sticky="ew", pady=4
        )

        def _on_window_selected(*_args: Any) -> None:
            sel = selected_win_var.get()
            if sel in win_labels:
                chosen_win = candidates[win_labels.index(sel)]
                pid_var.set(_suggest_project_id(chosen_win))
                name_var.set(str(chosen_win.get("title") or chosen_win.get("exe") or "custom-game"))

        selected_win_var.trace_add("write", _on_window_selected)

        fb_var = tk.StringVar(value="")
        tk.Label(frame, text="反馈目录(可选):", bg="#1E212B", fg="#CBD5E1", font=("Microsoft YaHei UI", 9)).grid(
            row=5, column=0, sticky="w", pady=4
        )
        tk.Entry(frame, textvariable=fb_var, bg="#12141A", fg="#F9FAFB", insertbackground="#FFFFFF", width=48).grid(
            row=5, column=1, sticky="ew", pady=4
        )
        tk.Label(
            frame,
            text="留空则按项目 ID 自动解析 <canonical_root>/playtest_feedback",
            bg="#1E212B",
            fg="#94A3B8",
            font=("Microsoft YaHei UI", 8),
        ).grid(row=6, column=1, sticky="w", pady=(0, 6))

        log_var = tk.StringVar(value="")
        tk.Label(frame, text="日志路径(可选):", bg="#1E212B", fg="#CBD5E1", font=("Microsoft YaHei UI", 9)).grid(
            row=7, column=0, sticky="w", pady=4
        )
        tk.Entry(frame, textvariable=log_var, bg="#12141A", fg="#F9FAFB", insertbackground="#FFFFFF", width=48).grid(
            row=7, column=1, sticky="ew", pady=4
        )

        def _apply(save_to_disk: bool) -> None:
            idx = win_labels.index(selected_win_var.get()) if selected_win_var.get() in win_labels else 0
            chosen = candidates[idx]
            pid = pid_var.get().strip() or "custom-game"
            disp = name_var.get().strip() or str(chosen.get("title") or pid)
            fb_root = fb_var.get().strip()
            log_path = log_var.get().strip()

            match_dict: dict[str, Any] = {}
            if chosen.get("exe"):
                match_dict["exe_names"] = [str(chosen["exe"])]
            if chosen.get("title"):
                match_dict["title_contains"] = [str(chosen["title"])]

            entry: dict[str, Any] = {
                "project_id": pid,
                "display_name": disp,
                "match": match_dict,
                "feedback_root": fb_root,
                "log_sources": ([{"name": "game_log", "path": log_path, "tail_lines": 60}] if log_path else []),
            }

            try:
                resolve_feedback_root(entry)
            except ConfigError as exc:
                self.toast.show("目录配置无效", str(exc), level="error", duration_ms=4500)
                return

            if save_to_disk:
                upsert_game_entry(self.config, entry)
                save_config(self.config, self.config_path)
                self.tracker.update_games(self.config.get("games") or [])

            try:
                self.tracker.lock_window(int(chosen["hwnd"]), entry, manual=True)
            except ValueError as exc:
                _release_modal()
                self.toast.show("锁定失败（窗口已关闭）", str(exc), level="warning", duration_ms=4000)
                return

            if self._tray is not None:
                self._tray.request_sync_hotkey()
            _release_modal()

            if trigger_capture_after:
                threading.Thread(target=self._handle_hotkey_in_bg, daemon=True).start()
            else:
                self.toast.show(f"已锁定：{disp}", "现在按快捷键将只抓该游戏窗口。", level="success")

        btn_bar = tk.Frame(frame, bg="#1E212B", pady=10)
        btn_bar.grid(row=8, column=0, columnspan=2, sticky="e")

        tk.Button(
            btn_bar,
            text="取消",
            command=_release_modal,
            bg="#374151",
            fg="#E5E7EB",
            relief="flat",
            padx=12,
            pady=5,
        ).pack(side="right")
        tk.Button(
            btn_bar,
            text="仅临时锁定",
            command=lambda: _apply(False),
            bg="#2563EB",
            fg="#FFFFFF",
            relief="flat",
            padx=12,
            pady=5,
        ).pack(side="right", padx=(0, 8))
        tk.Button(
            btn_bar,
            text="登记并锁定",
            command=lambda: _apply(True),
            bg="#16A34A",
            fg="#FFFFFF",
            relief="flat",
            padx=12,
            pady=5,
        ).pack(side="right", padx=(0, 8))

        dlg.bind("<Escape>", lambda _e: _release_modal())
        dlg.update_idletasks()
        dlg.lift()
        dlg.focus_force()

    def _open_today_folder(self) -> None:
        game = self.tracker.locked_game
        if game is None:
            games = self.config.get("games") or []
            game = games[0] if games else None
        if game is None:
            self.toast.show("暂无游戏配置", "请先在本机对照表登记至少一个游戏。", level="info")
            return
        try:
            fb_root = resolve_feedback_root(game)
        except ConfigError as exc:
            self.toast.show("反馈目录解析失败", str(exc), level="error")
            return
        today = get_day_dir(fb_root)
        target = today if today.is_dir() else fb_root
        if not target.exists():
            git_chk = check_git_ignored(fb_root)
            if not git_chk["safe"]:
                self.toast.show("拒绝创建目录", git_chk["reason"], level="error", duration_ms=5000)
                return
            target.mkdir(parents=True, exist_ok=True)
        self._open_path_in_shell(target)

    def _open_path_in_shell(self, path: Path) -> None:
        try:
            if sys.platform == "win32":
                os.startfile(str(path))  # type: ignore[attr-defined]
        except OSError as exc:
            self.toast.show("打开失败", f"{path}: {exc}", level="error")

    def _reload_config(self) -> None:
        try:
            new_cfg = load_config(self.config_path, auto_init=False)
        except ConfigError as exc:
            self.toast.show("重载对照表失败", str(exc), level="error", duration_ms=4500)
            return
        self.config = new_cfg
        self.tracker.update_games(self.config.get("games") or [])
        self.toast.default_duration_ms = int(self.config.get("toast_duration_ms", 1800))
        if self._tray is not None:
            self._tray.request_reload_hotkey(str(self.config.get("hotkey", "Alt+Q")))
        self.toast.show("对照表已重新加载", f"热键: {self.config.get('hotkey', 'Alt+Q')}", level="success")

    def run(self) -> int:
        capture_window.enable_dpi_awareness()
        self._tray = Win32TrayHotkeyService(
            hotkey_str=str(self.config.get("hotkey", "Alt+Q")),
            on_hotkey=self._handle_hotkey_in_bg,
            on_poll=self._handle_poll_in_bg,
            on_menu_action=self._handle_menu_action,
            get_status_label=self._status_label,
            on_hotkey_error=lambda msg: self._ui_queue.put(("hotkey_error", msg)),
            should_enable_hotkey=self._should_enable_hotkey,
        )
        self._tray.start()
        if not self.silent_start:
            scope = str(self.config.get("hotkey_scope", "foreground_game"))
            scope_hint = "仅游戏在前台生效" if scope == "foreground_game" else ("仅游戏运行时生效" if scope == "running_game" else "全局常驻")
            self.toast.show(
                "试玩反馈伴侣已就绪",
                f"热键 {self.config.get('hotkey', 'Alt+Q')} ({scope_hint}) · {self._status_label()}",
                level="info",
                duration_ms=2200,
            )
        self.root.after(50, self._drain_queue)
        try:
            self.root.mainloop()
        except KeyboardInterrupt:
            self.shutdown()
        return 0

    def shutdown(self) -> None:
        if not self._running:
            return
        self._running = False
        if self._active_editor is not None:
            self._active_editor.force_close()
        self.toast.dismiss()
        if self._tray is not None:
            self._tray.stop()
        release_single_instance_mutex(self._mutex_handle)
        self._mutex_handle = 0
        try:
            self.root.quit()
            self.root.destroy()
        except Exception:
            pass


def run_check_config(config_path: Path) -> int:
    """校验本机对照表、快捷键解析、反馈目录定位、.gitignore 安全边界与日志源状态。"""
    try:
        cfg = load_config(config_path, auto_init=False)
    except ConfigError as exc:
        print(f"[FAIL] 配置加载失败: {exc}", file=sys.stderr)
        return 1

    mods, vk, normalized = parse_hotkey(str(cfg.get("hotkey", "Alt+Q")))
    scope = str(cfg.get("hotkey_scope", "foreground_game"))
    print(f"[OK] 对照表: {config_path}")
    print(f"[OK] 热键解析: {normalized} (mods=0x{mods:X}, vk=0x{vk:X}, scope={scope})")

    games = cfg.get("games") or []
    print(f"[INFO] 已登记游戏条目数: {len(games)}")
    all_ok = True
    for game in games:
        pid = str(game.get("project_id") or "")
        name = str(game.get("display_name") or pid)
        try:
            fb_root = resolve_feedback_root(game)
        except ConfigError as exc:
            print(f"[FAIL] {name} ({pid}): 反馈目录解析失败 -> {exc}", file=sys.stderr)
            all_ok = False
            continue

        git_chk = check_git_ignored(fb_root)
        status_tag = "OK" if git_chk["safe"] else "FAIL"
        print(f"[{status_tag}] {name} ({pid}) -> {fb_root} ({git_chk['reason']})")
        if not git_chk["safe"]:
            all_ok = False

        for src in game.get("log_sources") or []:
            expanded = expand_windows_path(str(src.get("path") or ""))
            exists_str = "已存在" if Path(expanded).is_file() else "当前未生成（游戏运行后可读）"
            print(f"       日志源 [{src.get('name', 'log')}]: {expanded} ({exists_str})")

    return 0 if all_ok else 1


def run_headless_selftest() -> int:
    """无窗口离线自检：覆盖 DPI、裁切、黑帧、热键、窗口锁、日志增量、矢量渲染与存储契约。"""
    from PIL import Image

    checks: list[tuple[str, bool, str]] = []

    def _record(name: str, ok: bool, detail: str) -> None:
        checks.append((name, ok, detail))
        tag = "PASS" if ok else "FAIL"
        print(f"[{tag}] {name}: {detail}")

    mode = capture_window.enable_dpi_awareness()
    _record("dpi_awareness", bool(mode), f"mode={mode}")

    crop = capture_window.compute_client_crop_box((100, 100, 1116, 747), (108, 131, 1108, 731))
    _record("client_crop_box", crop == (8, 31, 1008, 631), f"crop={crop}")

    black_img = Image.new("RGB", (320, 180), (0, 0, 0))
    bright_img = Image.new("RGB", (320, 180), (30, 80, 140))
    black_ok = capture_window.is_suspected_black_frame(black_img) and not capture_window.is_suspected_black_frame(bright_img)
    _record("black_frame_detector", black_ok, "black=True, normal=False")

    mods, vk, norm = parse_hotkey("Alt+Q")
    _record("hotkey_parse", (mods, vk, norm) == (1, ord("Q"), "Alt+Q"), f"parsed={norm}")

    ex_cfg = load_config(get_example_config_path(), auto_init=False)
    _record("example_config_load", len(ex_cfg.get("games") or []) >= 1, f"games={len(ex_cfg.get('games') or [])}")

    game_win = {"hwnd": 100, "pid": 5000, "is_valid": True, "is_visible": True, "is_minimized": False, "exe": "Sample RPG.exe", "title": "Sample RPG", "client_size": (1920, 1080), "dpi_scale": 1.25}
    browser_win = {"hwnd": 200, "pid": 6000, "is_valid": True, "is_visible": True, "is_minimized": False, "exe": "chrome.exe", "title": "Sample RPG - Google Chrome", "client_size": (1920, 1080), "dpi_scale": 1.0}
    fg = [100]
    wins = {100: game_win, 200: browser_win}
    tracker = WindowTracker(
        ex_cfg["games"],
        own_pid=9999,
        get_foreground_hwnd_fn=lambda: fg[0],
        get_window_info_fn=lambda h: wins[h],
        enum_visible_hwnds_fn=lambda: [100, 200],
    )
    tracker.poll_foreground()
    fg[0] = 200
    target = tracker.resolve_capture_target()
    _record("window_lock_retention", target["status"] == "ready" and target["hwnd"] == 100, f"locked_hwnd={target['hwnd']}")

    with tempfile.TemporaryDirectory(prefix="playtest_selftest_") as tmp:
        tmp_path = Path(tmp)
        log_file = tmp_path / "godot.log"
        log_file.write_text("INFO boot\nERROR font glyph missing\n", encoding="utf-8")
        tailer = LogTailer()
        r1 = tailer.sample_file(log_file, "godot_log", tail_lines=10, max_bytes=4096)
        r2 = tailer.sample_file(log_file, "godot_log", tail_lines=10, max_bytes=4096)
        with open(log_file, "a", encoding="utf-8") as fh:
            fh.write("SCRIPT ERROR: label overflow\n")
        r3 = tailer.sample_file(log_file, "godot_log", tail_lines=10, max_bytes=4096)
        log_ok = (r1["mode"] == "tail" and r1["error_keyword_hits"] == 1 and r2["mode"] == "unchanged" and r3["mode"] == "delta" and r3["error_keyword_hits"] == 1)
        _record("log_tailer_modes", log_ok, f"modes=({r1['mode']},{r2['mode']},{r3['mode']})")

        shapes = [
            {"type": "rect", "x1": 20, "y1": 20, "x2": 180, "y2": 100, "color": "#FF2D2D", "width": 3},
            {"type": "arrow", "x1": 240, "y1": 140, "x2": 185, "y2": 95, "color": "#FFD600", "width": 3},
            {"type": "text", "x": 30, "y": 115, "text": "超框测试", "color": "#00D8FF", "width": 3},
        ]
        rendered = render_annotations(bright_img, shapes)
        counts, texts = summarize_annotations(shapes)
        render_ok = rendered.size == bright_img.size and counts["rect"] == 1 and texts == ["超框测试"] and rendered.tobytes() != bright_img.tobytes()
        _record("headless_vector_render", render_ok, f"counts={counts}, texts={texts}")

        fb_root = tmp_path / "playtest_feedback"
        saved = save_feedback_entry(
            feedback_root=fb_root,
            project_id="sample-rpg",
            game_name="Sample RPG",
            raw_image=bright_img,
            window_info=game_win,
            captured_at=datetime.now().astimezone(),
            note="自检备注",
            shapes=shapes,
            annotated_image=rendered,
            log_result=r3,
            enforce_git_ignore=True,
        )
        storage_ok = (
            saved["raw_path"].is_file()
            and saved["annotated_path"] is not None
            and saved["annotated_path"].is_file()
            and saved["log_path"] is not None
            and saved["log_path"].is_file()
            and saved["jsonl_path"].is_file()
            and saved["index_path"].is_file()
            and saved["record"]["schema_version"] == 1
        )
        _record("storage_contract", storage_ok, f"id={saved['issue_id']}")

    passed = all(ok for _, ok, _ in checks)
    print(f"\n[SUMMARY] {sum(1 for _, ok, _ in checks if ok)}/{len(checks)} 项通过")
    return 0 if passed else 1


def build_arg_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(
        prog="playtest_companion",
        description="跨引擎试玩截图与问题反馈伴侣工具（M1）",
    )
    ap.add_argument(
        "--config",
        type=str,
        default="",
        help="本机对照表路径（默认: <repo_root>/local/playtest_companion.local.json）",
    )
    ap.add_argument(
        "--init-config",
        action="store_true",
        help="若本机对照表不存在，则从 config.example.json 初始化后退出",
    )
    ap.add_argument(
        "--check-config",
        action="store_true",
        help="校验对照表、解析反馈目录并执行 git check-ignore 检查后退出",
    )
    ap.add_argument(
        "--headless-selftest",
        action="store_true",
        help="无窗口快速校验核心链路（DPI/裁切/黑帧/热键/窗口锁/日志/渲染/存储）后退出",
    )
    ap.add_argument(
        "--silent-start",
        action="store_true",
        help="静默启动（直接驻留托盘，不弹启动提示条；适合开机自启）",
    )
    return ap


def main(argv: list[str] | None = None) -> int:
    ap = build_arg_parser()
    args = ap.parse_args(argv)

    if args.headless_selftest:
        return run_headless_selftest()

    config_path = Path(args.config) if args.config else get_default_config_path()

    if args.init_config:
        path, created = ensure_local_config(config_path)
        if created:
            print(f"[OK] 已从示例模板初始化本机对照表: {path}")
        else:
            print(f"[OK] 本机对照表已存在（未覆盖）: {path}")
        return 0

    if args.check_config:
        return run_check_config(config_path)

    acquired, mutex_handle = acquire_single_instance_mutex()
    if not acquired:
        print("[INFO] 试玩反馈伴侣已在后台运行（请查看右下角系统托盘图标），本次跳过重复启动。")
        return 0

    try:
        app = PlaytestCompanionApp(config_path, silent_start=bool(args.silent_start), mutex_handle=mutex_handle)
        return app.run()
    except Exception as exc:
        release_single_instance_mutex(mutex_handle)
        import traceback

        tb = traceback.format_exc()
        err_log = config_path.parent / "playtest_companion.error.log"
        try:
            err_log.parent.mkdir(parents=True, exist_ok=True)
            with open(err_log, "a", encoding="utf-8") as fh:
                fh.write(f"\n[{datetime.now().astimezone().isoformat(timespec='seconds')}] {exc}\n{tb}\n")
        except OSError:
            pass

        if sys.stderr is not None:
            print(f"[ERROR] 试玩反馈伴侣启动失败: {exc}\n详见: {err_log}", file=sys.stderr)
        elif sys.platform == "win32" and _user32 is not None:
            _user32.MessageBoxW(
                None,
                f"试玩反馈伴侣启动失败：\n{exc}\n\n详情已写入：\n{err_log}",
                "试玩反馈伴侣",
                0x00000010,
            )
        return 1


if __name__ == "__main__":
    sys.exit(main())
