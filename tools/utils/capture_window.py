#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""按精确标题抓取可见的 Windows 窗口，无需切换前台。依赖 Pillow。

用法：python capture_window.py --title "游戏窗口标题" --out smoke.png --max-width 1600
退出码：0 已保存（需检查画面）；2 找不到窗口；3 抓取失败。
"""
import argparse, ctypes, sys
from ctypes import wintypes

user32 = ctypes.windll.user32
gdi32 = ctypes.windll.gdi32


def find_window(title):
    found = []
    WNDENUMPROC = ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_void_p)

    def cb(h, _):
        if user32.IsWindowVisible(h):
            n = user32.GetWindowTextLengthW(h)
            buf = ctypes.create_unicode_buffer(n + 1)
            user32.GetWindowTextW(h, buf, n + 1)
            if buf.value == title:
                found.append(h)
                return False
        return True

    user32.EnumWindows(WNDENUMPROC(cb), None)
    return found[0] if found else None


class BITMAPINFOHEADER(ctypes.Structure):
    _fields_ = [('biSize', wintypes.DWORD), ('biWidth', wintypes.LONG), ('biHeight', wintypes.LONG),
                ('biPlanes', wintypes.WORD), ('biBitCount', wintypes.WORD), ('biCompression', wintypes.DWORD),
                ('biSizeImage', wintypes.DWORD), ('biXPelsPerMeter', wintypes.LONG), ('biYPelsPerMeter', wintypes.LONG),
                ('biClrUsed', wintypes.DWORD), ('biClrImportant', wintypes.DWORD)]


class BITMAPINFO(ctypes.Structure):
    _fields_ = [('bmiHeader', BITMAPINFOHEADER), ('bmiColors', wintypes.DWORD * 3)]


def capture_window(hwnd, out_path, max_width=1600):
    """抓取整个窗口到 out_path，返回 (ok, (w, h))。部分渲染器可能输出黑屏。"""
    from PIL import Image
    rc = wintypes.RECT()
    user32.GetWindowRect(hwnd, ctypes.byref(rc))
    w, h = rc.right - rc.left, rc.bottom - rc.top
    if w <= 0 or h <= 0:
        return False, (w, h)
    hwndDC = user32.GetWindowDC(hwnd)
    mfcDC = gdi32.CreateCompatibleDC(hwndDC)
    bmp = gdi32.CreateCompatibleBitmap(hwndDC, w, h)
    gdi32.SelectObject(mfcDC, bmp)
    ok = user32.PrintWindow(hwnd, mfcDC, 0x00000002)
    bmi = BITMAPINFO()
    bmi.bmiHeader.biSize = ctypes.sizeof(BITMAPINFOHEADER)
    bmi.bmiHeader.biWidth, bmi.bmiHeader.biHeight = w, -h
    bmi.bmiHeader.biPlanes, bmi.bmiHeader.biBitCount = 1, 32
    buf = ctypes.create_string_buffer(w * h * 4)
    gdi32.GetDIBits(mfcDC, bmp, 0, h, buf, ctypes.byref(bmi), 0)
    gdi32.DeleteObject(bmp)
    gdi32.DeleteDC(mfcDC)
    user32.ReleaseDC(hwnd, hwndDC)
    if not ok:
        return False, (w, h)
    img = Image.frombuffer('RGBA', (w, h), buf, 'raw', 'BGRA', 0, 1).convert('RGB')
    if max_width and w > max_width:
        img.thumbnail((max_width, max_width * h // w))
    img.save(out_path)
    return True, (w, h)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--title', required=True, help='窗口标题(精确匹配)')
    ap.add_argument('--out', required=True)
    ap.add_argument('--max-width', type=int, default=1600)
    args = ap.parse_args()
    hwnd = find_window(args.title)
    if not hwnd:
        print(f'找不到窗口: {args.title!r}', file=sys.stderr)
        sys.exit(2)
    ok, size = capture_window(hwnd, args.out, args.max_width)
    if not ok:
        print('PrintWindow 失败(窗口可能最小化)', file=sys.stderr)
        sys.exit(3)
    print(f'已抓 {args.title!r} {size[0]}x{size[1]} -> {args.out}')


if __name__ == '__main__':
    main()
