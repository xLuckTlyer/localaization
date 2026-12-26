#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""capture_window.py — 按窗口标题/句柄直抓窗口内容（PrintWindow，被遮挡/后台也可）

动机：全屏截图（ImageGrab.grab）在多窗口/多游戏环境下容易截错；
PrintWindow(hwnd, dc, PW_RENDERFULLCONTENT=2) 直接抓取目标窗口的 D3D/GPU 呈现，
不需要把窗口抢到前台（不打扰用户当前操作）。

既支持原有命令行冒烟用法（100% 向后兼容）：
  python capture_window.py --title "Example Game" --out smoke.png
  python capture_window.py --title "Example Game" --out smoke.png --max-width 1600
退出码: 0 成功; 2 找不到窗口; 3 PrintWindow 失败。

也向 playtest_companion 等共享工具提供可复用函数：
  - enable_dpi_awareness()
  - get_window_info(hwnd)
  - compute_client_crop_box(window_rect, client_screen_rect)
  - capture_window_image(hwnd, client_only=True, max_width=0)
  - is_suspected_black_frame(img, mean_threshold=3.0, std_threshold=3.0)
"""
from __future__ import annotations

import argparse
import ctypes
from ctypes import wintypes
import os
import sys
from typing import Any

PW_RENDERFULLCONTENT = 0x00000002
PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2 = -4
LOGPIXELSX = 88

if sys.platform == "win32":
    user32 = ctypes.windll.user32
    gdi32 = ctypes.windll.gdi32
    _user32 = ctypes.WinDLL("user32", use_last_error=True)
    _gdi32 = ctypes.WinDLL("gdi32", use_last_error=True)
    _kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)

    _WNDENUMPROC = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

    _user32.EnumWindows.argtypes = [_WNDENUMPROC, wintypes.LPARAM]
    _user32.EnumWindows.restype = wintypes.BOOL
    _user32.IsWindow.argtypes = [wintypes.HWND]
    _user32.IsWindow.restype = wintypes.BOOL
    _user32.IsWindowVisible.argtypes = [wintypes.HWND]
    _user32.IsWindowVisible.restype = wintypes.BOOL
    _user32.IsIconic.argtypes = [wintypes.HWND]
    _user32.IsIconic.restype = wintypes.BOOL
    _user32.GetWindowTextLengthW.argtypes = [wintypes.HWND]
    _user32.GetWindowTextLengthW.restype = ctypes.c_int
    _user32.GetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
    _user32.GetWindowTextW.restype = ctypes.c_int
    _user32.GetWindowRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
    _user32.GetWindowRect.restype = wintypes.BOOL
    _user32.GetClientRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
    _user32.GetClientRect.restype = wintypes.BOOL
    _user32.ClientToScreen.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.POINT)]
    _user32.ClientToScreen.restype = wintypes.BOOL
    _user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
    _user32.GetWindowThreadProcessId.restype = wintypes.DWORD
    _user32.GetWindowDC.argtypes = [wintypes.HWND]
    _user32.GetWindowDC.restype = wintypes.HDC
    _user32.ReleaseDC.argtypes = [wintypes.HWND, wintypes.HDC]
    _user32.ReleaseDC.restype = ctypes.c_int
    _user32.PrintWindow.argtypes = [wintypes.HWND, wintypes.HDC, wintypes.UINT]
    _user32.PrintWindow.restype = wintypes.BOOL

    _gdi32.CreateCompatibleDC.argtypes = [wintypes.HDC]
    _gdi32.CreateCompatibleDC.restype = wintypes.HDC
    _gdi32.CreateCompatibleBitmap.argtypes = [wintypes.HDC, ctypes.c_int, ctypes.c_int]
    _gdi32.CreateCompatibleBitmap.restype = wintypes.HBITMAP
    _gdi32.SelectObject.argtypes = [wintypes.HDC, wintypes.HGDIOBJ]
    _gdi32.SelectObject.restype = wintypes.HGDIOBJ
    _gdi32.DeleteObject.argtypes = [wintypes.HGDIOBJ]
    _gdi32.DeleteObject.restype = wintypes.BOOL
    _gdi32.DeleteDC.argtypes = [wintypes.HDC]
    _gdi32.DeleteDC.restype = wintypes.BOOL
    _gdi32.GetDIBits.argtypes = [
        wintypes.HDC,
        wintypes.HBITMAP,
        wintypes.UINT,
        wintypes.UINT,
        ctypes.c_void_p,
        ctypes.c_void_p,
        wintypes.UINT,
    ]
    _gdi32.GetDIBits.restype = ctypes.c_int
    _gdi32.GetDeviceCaps.argtypes = [wintypes.HDC, ctypes.c_int]
    _gdi32.GetDeviceCaps.restype = ctypes.c_int

    _kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    _kernel32.OpenProcess.restype = wintypes.HANDLE
    _kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    _kernel32.CloseHandle.restype = wintypes.BOOL
    _kernel32.QueryFullProcessImageNameW.argtypes = [
        wintypes.HANDLE,
        wintypes.DWORD,
        wintypes.LPWSTR,
        ctypes.POINTER(wintypes.DWORD),
    ]
    _kernel32.QueryFullProcessImageNameW.restype = wintypes.BOOL
else:  # pragma: no cover - non-Windows import guard
    user32 = None
    gdi32 = None
    _user32 = None
    _gdi32 = None
    _kernel32 = None


class BITMAPINFOHEADER(ctypes.Structure):
    _fields_ = [
        ("biSize", wintypes.DWORD),
        ("biWidth", wintypes.LONG),
        ("biHeight", wintypes.LONG),
        ("biPlanes", wintypes.WORD),
        ("biBitCount", wintypes.WORD),
        ("biCompression", wintypes.DWORD),
        ("biSizeImage", wintypes.DWORD),
        ("biXPelsPerMeter", wintypes.LONG),
        ("biYPelsPerMeter", wintypes.LONG),
        ("biClrUsed", wintypes.DWORD),
        ("biClrImportant", wintypes.DWORD),
    ]


class BITMAPINFO(ctypes.Structure):
    _fields_ = [("bmiHeader", BITMAPINFOHEADER), ("bmiColors", wintypes.DWORD * 3)]


_DPI_AWARENESS_MODE: str | None = None


def enable_dpi_awareness() -> str:
    """声明 Per-Monitor DPI Aware v2，并按 Windows 版本逐级降级兼容。"""
    global _DPI_AWARENESS_MODE
    if _DPI_AWARENESS_MODE is not None:
        return _DPI_AWARENESS_MODE
    if sys.platform != "win32" or _user32 is None:
        _DPI_AWARENESS_MODE = "unavailable"
        return _DPI_AWARENESS_MODE

    try:
        fn = _user32.SetProcessDpiAwarenessContext
        fn.argtypes = [ctypes.c_void_p]
        fn.restype = wintypes.BOOL
        if fn(ctypes.c_void_p(DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2)):
            _DPI_AWARENESS_MODE = "per_monitor_v2"
            return _DPI_AWARENESS_MODE
    except (AttributeError, OSError):
        pass

    try:
        shcore = ctypes.WinDLL("shcore", use_last_error=True)
        shcore.SetProcessDpiAwareness.argtypes = [ctypes.c_int]
        shcore.SetProcessDpiAwareness.restype = ctypes.c_long
        # S_OK (0) or E_ACCESSDENIED (0x80070005, already set)
        hr = shcore.SetProcessDpiAwareness(2)
        if hr in (0, -2147024891):
            _DPI_AWARENESS_MODE = "per_monitor"
            return _DPI_AWARENESS_MODE
    except (AttributeError, OSError):
        pass

    try:
        _user32.SetProcessDPIAware.argtypes = []
        _user32.SetProcessDPIAware.restype = wintypes.BOOL
        if _user32.SetProcessDPIAware():
            _DPI_AWARENESS_MODE = "system"
            return _DPI_AWARENESS_MODE
    except (AttributeError, OSError):
        pass

    _DPI_AWARENESS_MODE = "unchanged"
    return _DPI_AWARENESS_MODE


def _get_process_image_path(pid: int) -> str:
    if sys.platform != "win32" or _kernel32 is None or pid <= 0:
        return ""
    handle = _kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
    if not handle:
        return ""
    try:
        buf_len = wintypes.DWORD(1024)
        buf = ctypes.create_unicode_buffer(buf_len.value)
        if _kernel32.QueryFullProcessImageNameW(handle, 0, buf, ctypes.byref(buf_len)):
            return buf.value
        return ""
    finally:
        _kernel32.CloseHandle(handle)


def _get_window_dpi_scale(hwnd: int) -> float:
    if sys.platform != "win32" or _user32 is None:
        return 1.0
    try:
        fn = _user32.GetDpiForWindow
        fn.argtypes = [wintypes.HWND]
        fn.restype = wintypes.UINT
        dpi = int(fn(hwnd))
        if dpi > 0:
            return round(dpi / 96.0, 4)
    except (AttributeError, OSError):
        pass

    hdc = _user32.GetWindowDC(hwnd)
    if hdc:
        try:
            dpi = int(_gdi32.GetDeviceCaps(hdc, LOGPIXELSX))
            if dpi > 0:
                return round(dpi / 96.0, 4)
        finally:
            _user32.ReleaseDC(hwnd, hdc)
    return 1.0


def get_window_info(hwnd: int) -> dict[str, Any]:
    """返回指定窗口的标题、进程路径/文件名、PID、外框/客户区矩形、DPI 缩放与状态。"""
    if sys.platform != "win32" or _user32 is None or not hwnd:
        return {
            "hwnd": int(hwnd or 0),
            "is_valid": False,
            "title": "",
            "exe_path": "",
            "exe": "",
            "pid": 0,
            "window_rect": (0, 0, 0, 0),
            "client_rect": (0, 0, 0, 0),
            "client_size": (0, 0),
            "dpi_scale": 1.0,
            "is_visible": False,
            "is_minimized": False,
        }

    is_valid = bool(_user32.IsWindow(hwnd))
    if not is_valid:
        return {
            "hwnd": int(hwnd),
            "is_valid": False,
            "title": "",
            "exe_path": "",
            "exe": "",
            "pid": 0,
            "window_rect": (0, 0, 0, 0),
            "client_rect": (0, 0, 0, 0),
            "client_size": (0, 0),
            "dpi_scale": 1.0,
            "is_visible": False,
            "is_minimized": False,
        }

    title_len = _user32.GetWindowTextLengthW(hwnd)
    if title_len > 0:
        buf = ctypes.create_unicode_buffer(title_len + 1)
        _user32.GetWindowTextW(hwnd, buf, title_len + 1)
        title = buf.value
    else:
        title = ""

    pid_val = wintypes.DWORD(0)
    _user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid_val))
    pid = int(pid_val.value)
    exe_path = _get_process_image_path(pid)
    exe_name = os.path.basename(exe_path) if exe_path else ""

    wrc = wintypes.RECT()
    _user32.GetWindowRect(hwnd, ctypes.byref(wrc))
    window_rect = (int(wrc.left), int(wrc.top), int(wrc.right), int(wrc.bottom))

    crc = wintypes.RECT()
    if _user32.GetClientRect(hwnd, ctypes.byref(crc)):
        pt_tl = wintypes.POINT(crc.left, crc.top)
        pt_br = wintypes.POINT(crc.right, crc.bottom)
        _user32.ClientToScreen(hwnd, ctypes.byref(pt_tl))
        _user32.ClientToScreen(hwnd, ctypes.byref(pt_br))
        client_rect = (int(pt_tl.x), int(pt_tl.y), int(pt_br.x), int(pt_br.y))
        client_size = (max(0, int(crc.right - crc.left)), max(0, int(crc.bottom - crc.top)))
    else:
        client_rect = window_rect
        client_size = (max(0, window_rect[2] - window_rect[0]), max(0, window_rect[3] - window_rect[1]))

    return {
        "hwnd": int(hwnd),
        "is_valid": True,
        "title": title,
        "exe_path": exe_path,
        "exe": exe_name,
        "pid": pid,
        "window_rect": window_rect,
        "client_rect": client_rect,
        "client_size": client_size,
        "dpi_scale": _get_window_dpi_scale(hwnd),
        "is_visible": bool(_user32.IsWindowVisible(hwnd)),
        "is_minimized": bool(_user32.IsIconic(hwnd)),
    }


def compute_client_crop_box(
    window_rect: tuple[int, int, int, int],
    client_screen_rect: tuple[int, int, int, int],
) -> tuple[int, int, int, int] | None:
    """纯函数：根据窗口外框与客户区屏幕坐标，计算在 PrintWindow 整窗位图内的精确裁切盒。

    裁掉标题栏以及 Win10/11 DWM 不可见阴影边；若窗口或客户区尺寸无效则返回 None。
    """
    wl, wt, wr, wb = window_rect
    cl, ct, cr, cb = client_screen_rect
    win_w = wr - wl
    win_h = wb - wt
    if win_w <= 0 or win_h <= 0:
        return None
    if cr <= cl or cb <= ct:
        return None

    left = max(0, min(win_w, cl - wl))
    top = max(0, min(win_h, ct - wt))
    right = max(0, min(win_w, cr - wl))
    bottom = max(0, min(win_h, cb - wt))
    if right <= left or bottom <= top:
        return None
    return (int(left), int(top), int(right), int(bottom))


def is_suspected_black_frame(
    img: Any,
    mean_threshold: float = 3.0,
    std_threshold: float = 3.0,
) -> bool:
    """快速检测图像是否为疑似独占全屏黑屏（RGB 各通道均值与标准差均低于阈值）。"""
    from PIL import Image, ImageStat

    if img is None or img.width <= 0 or img.height <= 0:
        return True
    sample = img if img.mode == "RGB" else img.convert("RGB")
    if sample.width * sample.height > 2_500_000:
        sample = sample.resize(
            (max(1, sample.width // 2), max(1, sample.height // 2)),
            Image.Resampling.BOX,
        )
    stat = ImageStat.Stat(sample)
    max_mean = max(stat.mean)
    max_std = max(stat.stddev)
    return bool(max_mean <= mean_threshold and max_std <= std_threshold)


def find_window(title: str) -> int | None:
    if sys.platform != "win32" or _user32 is None:
        return None
    found: list[int] = []

    def cb(h: int, _lparam: int) -> bool:
        if _user32.IsWindowVisible(h):
            n = _user32.GetWindowTextLengthW(h)
            buf = ctypes.create_unicode_buffer(n + 1)
            _user32.GetWindowTextW(h, buf, n + 1)
            if buf.value == title:
                found.append(int(h))
                return False
        return True

    _user32.EnumWindows(_WNDENUMPROC(cb), 0)
    return found[0] if found else None


def capture_window_image(
    hwnd: int,
    client_only: bool = True,
    max_width: int = 0,
) -> tuple[bool, Any, dict[str, Any]]:
    """抓帧返回 (ok, PIL.Image | None, meta_dict)，不要求先写盘。

    先调用 PrintWindow(..., PW_RENDERFULLCONTENT=2) 获取整窗呈现，再按需用
    compute_client_crop_box 精确裁切客户区，并附带黑帧检测与窗口元信息。
    """
    from PIL import Image

    info = get_window_info(hwnd)
    wl, wt, wr, wb = info["window_rect"]
    w, h = wr - wl, wb - wt
    meta: dict[str, Any] = {
        "method": "PrintWindow",
        "hwnd": int(hwnd or 0),
        "window": info,
        "raw_size": (w, h),
        "captured_size": (0, 0),
        "client_only": bool(client_only),
        "crop_box": None,
        "black_frame_suspected": False,
        "error": None,
    }

    if sys.platform != "win32" or _user32 is None:
        meta["error"] = "仅支持 Windows 平台"
        return False, None, meta
    if not info["is_valid"]:
        meta["error"] = "目标窗口句柄无效或已关闭"
        return False, None, meta
    if info["is_minimized"]:
        meta["error"] = "目标窗口当前已最小化，无法抓帧"
        return False, None, meta
    if w <= 0 or h <= 0:
        meta["error"] = f"目标窗口尺寸无效 ({w}x{h})"
        return False, None, meta

    hwnd_dc = _user32.GetWindowDC(hwnd)
    if not hwnd_dc:
        meta["error"] = "GetWindowDC 失败"
        return False, None, meta

    mfc_dc = None
    bmp = None
    old_obj = None
    try:
        mfc_dc = _gdi32.CreateCompatibleDC(hwnd_dc)
        if not mfc_dc:
            meta["error"] = "CreateCompatibleDC 失败"
            return False, None, meta
        bmp = _gdi32.CreateCompatibleBitmap(hwnd_dc, w, h)
        if not bmp:
            meta["error"] = "CreateCompatibleBitmap 失败"
            return False, None, meta
        old_obj = _gdi32.SelectObject(mfc_dc, bmp)
        ok = bool(_user32.PrintWindow(hwnd, mfc_dc, PW_RENDERFULLCONTENT))
        if not ok:
            meta["error"] = "PrintWindow 失败（窗口可能最小化或被权限隔离）"
            return False, None, meta

        bmi = BITMAPINFO()
        bmi.bmiHeader.biSize = ctypes.sizeof(BITMAPINFOHEADER)
        bmi.bmiHeader.biWidth = w
        bmi.bmiHeader.biHeight = -h
        bmi.bmiHeader.biPlanes = 1
        bmi.bmiHeader.biBitCount = 32
        buf = ctypes.create_string_buffer(w * h * 4)
        lines = _gdi32.GetDIBits(mfc_dc, bmp, 0, h, buf, ctypes.byref(bmi), 0)
        if lines == 0:
            meta["error"] = "GetDIBits 失败"
            return False, None, meta
    finally:
        if mfc_dc and old_obj:
            _gdi32.SelectObject(mfc_dc, old_obj)
        if bmp:
            _gdi32.DeleteObject(bmp)
        if mfc_dc:
            _gdi32.DeleteDC(mfc_dc)
        _user32.ReleaseDC(hwnd, hwnd_dc)

    img = Image.frombuffer("RGBA", (w, h), buf, "raw", "BGRA", 0, 1).convert("RGB")
    if client_only:
        crop_box = compute_client_crop_box(info["window_rect"], info["client_rect"])
        meta["crop_box"] = crop_box
        if crop_box is not None and crop_box != (0, 0, w, h):
            img = img.crop(crop_box)

    if max_width and img.width > max_width:
        target_h = max(1, max_width * img.height // img.width)
        img.thumbnail((max_width, target_h), Image.Resampling.LANCZOS)

    meta["captured_size"] = (img.width, img.height)
    meta["black_frame_suspected"] = is_suspected_black_frame(img)
    return True, img, meta


def capture_window(hwnd: int, out_path: str, max_width: int = 1600) -> tuple[bool, tuple[int, int]]:
    """向后兼容原 CLI/调用方：直抓 hwnd 到 out_path；返回 (ok, (w, h))。"""
    ok, img, meta = capture_window_image(hwnd, client_only=False, max_width=max_width)
    raw_size = tuple(meta.get("raw_size", (0, 0)))
    if not ok or img is None:
        return False, raw_size
    img.save(out_path)
    return True, raw_size


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--title", required=True, help="窗口标题(精确匹配)")
    ap.add_argument("--out", required=True)
    ap.add_argument("--max-width", type=int, default=1600)
    args = ap.parse_args()
    hwnd = find_window(args.title)
    if not hwnd:
        print(f"找不到窗口: {args.title!r}", file=sys.stderr)
        sys.exit(2)
    ok, size = capture_window(hwnd, args.out, args.max_width)
    if not ok:
        print("PrintWindow 失败(窗口可能最小化)", file=sys.stderr)
        sys.exit(3)
    print(f"已抓 {args.title!r} {size[0]}x{size[1]} -> {args.out}")


if __name__ == "__main__":
    main()
