#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""editor_ui.py — 无头矢量标注渲染引擎 + 类微信截图轻量 Tkinter 标注编辑窗。"""

from __future__ import annotations

import ctypes
from ctypes import wintypes
import math
import os
from pathlib import Path
import sys
from typing import Any, Callable

from PIL import Image, ImageDraw, ImageFont

PALETTE: tuple[str, ...] = ("#FF2D2D", "#FFD600", "#00D8FF", "#39E600")
STROKE_PRESETS: tuple[tuple[str, int], ...] = (("细", 2), ("中", 3), ("粗", 6))
TOOLS: tuple[str, ...] = ("rect", "arrow", "brush", "text")

_TOOL_LABELS: dict[str, str] = {
    "rect": "矩形 (Alt+1)",
    "arrow": "箭头 (Alt+2)",
    "brush": "画笔 (Alt+3)",
    "text": "文字 (Alt+4)",
}

_FONT_CANDIDATES: tuple[str, ...] = (
    "msyh.ttc",
    "msyhl.ttc",
    "simhei.ttf",
    "simsun.ttc",
    "arial.ttf",
)

_CACHED_FONT_PATH: str | None = None
_FONT_LOOKUP_DONE: bool = False


def _hex_to_rgba(color: str, alpha: int = 255) -> tuple[int, int, int, int]:
    s = str(color or "#FF2D2D").strip().lstrip("#")
    if len(s) == 3:
        s = "".join(ch * 2 for ch in s)
    if len(s) != 6:
        return (255, 45, 45, alpha)
    try:
        return (int(s[0:2], 16), int(s[2:4], 16), int(s[4:6], 16), alpha)
    except ValueError:
        return (255, 45, 45, alpha)


def resolve_cjk_font_path() -> str | None:
    """按 Windows 中文字体回退链定位可用字体文件（msyh -> simhei -> simsun -> arial）。"""
    global _CACHED_FONT_PATH, _FONT_LOOKUP_DONE
    if _FONT_LOOKUP_DONE:
        return _CACHED_FONT_PATH
    _FONT_LOOKUP_DONE = True

    windir = os.environ.get("WINDIR", r"C:\Windows")
    search_dirs = [
        Path(windir) / "Fonts",
        Path(os.environ.get("LOCALAPPDATA", "")) / "Microsoft" / "Windows" / "Fonts",
    ]
    for candidate in _FONT_CANDIDATES:
        for base in search_dirs:
            if not str(base):
                continue
            font_file = base / candidate
            if font_file.is_file():
                _CACHED_FONT_PATH = str(font_file)
                return _CACHED_FONT_PATH
    return None


def load_cjk_font(size: int) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    font_size = max(12, int(size))
    font_path = resolve_cjk_font_path()
    if font_path:
        try:
            return ImageFont.truetype(font_path, size=font_size)
        except OSError:
            pass
    return ImageFont.load_default()


def compute_display_geometry(
    img_w: int,
    img_h: int,
    max_w: int,
    max_h: int,
) -> tuple[int, int, float]:
    """纯函数：计算画布自适应缩放尺寸与缩放比（不放大超出 1:1，严格保真宽高比）。"""
    if img_w <= 0 or img_h <= 0:
        return (1, 1, 1.0)
    avail_w = max(100, int(max_w))
    avail_h = max(100, int(max_h))
    scale = min(1.0, avail_w / float(img_w), avail_h / float(img_h))
    disp_w = max(1, int(round(img_w * scale)))
    disp_h = max(1, int(round(img_h * scale)))
    return (disp_w, disp_h, scale)


def canvas_to_image(
    cx: float,
    cy: float,
    scale: float,
    img_w: int,
    img_h: int,
) -> tuple[float, float]:
    """将画布显示坐标换算回原图 1:1 像素坐标并钳位到图像范围内。"""
    s = scale if scale > 0 else 1.0
    ix = max(0.0, min(float(img_w), float(cx) / s))
    iy = max(0.0, min(float(img_h), float(cy) / s))
    return (ix, iy)


def image_to_canvas(ix: float, iy: float, scale: float) -> tuple[float, float]:
    """将原图 1:1 像素坐标换算到画布显示坐标。"""
    s = scale if scale > 0 else 1.0
    return (float(ix) * s, float(iy) * s)


def summarize_annotations(shapes: list[dict[str, Any]]) -> tuple[dict[str, int], list[str]]:
    """统计各类矢量标注数量并提取画布文字内容列表。"""
    counts: dict[str, int] = {"rect": 0, "arrow": 0, "brush": 0, "text": 0}
    canvas_texts: list[str] = []
    for shape in shapes:
        if not isinstance(shape, dict):
            continue
        stype = str(shape.get("type") or "")
        if stype in counts:
            counts[stype] += 1
        if stype == "text":
            txt = str(shape.get("text") or "").strip()
            if txt:
                canvas_texts.append(txt)
    return counts, canvas_texts


def _draw_arrow(
    draw: ImageDraw.ImageDraw,
    x1: float,
    y1: float,
    x2: float,
    y2: float,
    rgba: tuple[int, int, int, int],
    width: int,
    *,
    head_len_override: float | None = None,
    head_pad: float = 0.0,
) -> None:
    dx = x2 - x1
    dy = y2 - y1
    length = math.hypot(dx, dy)
    if length < 2.0:
        return

    ux = dx / length
    uy = dy / length
    head_len = (
        head_len_override
        if head_len_override is not None
        else min(length * 0.65, max(14.0, float(width) * 5.0))
    )
    head_half_w = head_len * 0.45 + head_pad

    shaft_end_x = x2 - ux * (head_len * 0.72)
    shaft_end_y = y2 - uy * (head_len * 0.72)
    draw.line([(x1, y1), (shaft_end_x, shaft_end_y)], fill=rgba, width=width)

    tip_x = x2 + ux * head_pad
    tip_y = y2 + uy * head_pad
    base_x = x2 - ux * (head_len + head_pad * 0.5)
    base_y = y2 - uy * (head_len + head_pad * 0.5)
    px = -uy
    py = ux
    p_left = (base_x + px * head_half_w, base_y + py * head_half_w)
    p_right = (base_x - px * head_half_w, base_y - py * head_half_w)
    draw.polygon([(tip_x, tip_y), p_left, p_right], fill=rgba)


def render_annotations(base_img: Image.Image, shapes: list[dict[str, Any]]) -> Image.Image:
    """纯无头矢量渲染：将原图坐标系的标注对象无损绘制到原分辨率新图上（不修改原图）。"""
    canvas = base_img.convert("RGBA")
    overlay = Image.new("RGBA", canvas.size, (0, 0, 0, 0))
    draw = ImageDraw.Draw(overlay, "RGBA")
    img_w, img_h = canvas.size

    for shape in shapes:
        if not isinstance(shape, dict):
            continue
        stype = str(shape.get("type") or "")
        color = str(shape.get("color") or PALETTE[0])
        rgba = _hex_to_rgba(color, 255)
        width = max(1, int(shape.get("width") or 3))

        if stype == "rect":
            x1 = float(shape.get("x1", 0))
            y1 = float(shape.get("y1", 0))
            x2 = float(shape.get("x2", 0))
            y2 = float(shape.get("y2", 0))
            left, right = sorted((x1, x2))
            top, bottom = sorted((y1, y2))
            if right - left < 1 and bottom - top < 1:
                continue
            # 1px 深色外框提亮浅底可读性
            draw.rectangle(
                [max(0.0, left - 1), max(0.0, top - 1), min(float(img_w - 1), right + 1), min(float(img_h - 1), bottom + 1)],
                outline=(0, 0, 0, 150),
                width=width + 2,
            )
            draw.rectangle([left, top, right, bottom], outline=rgba, width=width)

        elif stype == "arrow":
            x1 = float(shape.get("x1", 0))
            y1 = float(shape.get("y1", 0))
            x2 = float(shape.get("x2", 0))
            y2 = float(shape.get("y2", 0))
            length = math.hypot(x2 - x1, y2 - y1)
            base_head_len = min(length * 0.65, max(14.0, float(width) * 5.0))
            _draw_arrow(
                draw, x1, y1, x2, y2, (0, 0, 0, 150), width + 2,
                head_len_override=base_head_len, head_pad=1.5,
            )
            _draw_arrow(
                draw, x1, y1, x2, y2, rgba, width,
                head_len_override=base_head_len, head_pad=0.0,
            )

        elif stype == "brush":
            raw_pts = shape.get("points") or []
            pts = [(float(p[0]), float(p[1])) for p in raw_pts if isinstance(p, (list, tuple)) and len(p) >= 2]
            if not pts:
                continue
            radius = max(1.0, width / 2.0)
            if len(pts) == 1:
                cx, cy = pts[0]
                draw.ellipse([cx - radius, cy - radius, cx + radius, cy + radius], fill=rgba)
            else:
                draw.line(pts, fill=rgba, width=width, joint="curve")
                for cx, cy in (pts[0], pts[-1]):
                    draw.ellipse([cx - radius, cy - radius, cx + radius, cy + radius], fill=rgba)

        elif stype == "text":
            text = str(shape.get("text") or "").strip()
            if not text:
                continue
            tx = float(shape.get("x", 0))
            ty = float(shape.get("y", 0))
            default_size = max(18, int(round(width * 5 + min(img_w, img_h) * 0.014)))
            font_size = int(shape.get("font_size") or default_size)
            font = load_cjk_font(font_size)

            bbox = draw.multiline_textbbox((0, 0), text, font=font, stroke_width=1)
            text_w = bbox[2] - bbox[0]
            text_h = bbox[3] - bbox[1]
            pad_x = max(6, font_size // 3)
            pad_y = max(4, font_size // 5)

            box_w = text_w + pad_x * 2
            box_h = text_h + pad_y * 2
            bx1 = max(2.0, min(tx, max(2.0, float(img_w) - box_w - 2.0)))
            by1 = max(2.0, min(ty, max(2.0, float(img_h) - box_h - 2.0)))
            bx2 = min(float(img_w - 2), bx1 + box_w)
            by2 = min(float(img_h - 2), by1 + box_h)

            draw.rounded_rectangle(
                [bx1, by1, bx2, by2],
                radius=max(4, font_size // 4),
                fill=(15, 18, 24, 205),
                outline=(rgba[0], rgba[1], rgba[2], 220),
                width=max(1, min(3, width // 2 + 1)),
            )
            draw.multiline_text(
                (bx1 + pad_x - bbox[0], by1 + pad_y - bbox[1]),
                text,
                font=font,
                fill=rgba,
                stroke_width=1,
                stroke_fill=(0, 0, 0, 220),
            )

    merged = Image.alpha_composite(canvas, overlay)
    return merged.convert("RGB")


def _get_primary_work_area() -> tuple[int, int, int, int]:
    if sys.platform == "win32":
        try:
            rc = wintypes.RECT()
            u32 = ctypes.WinDLL("user32", use_last_error=True)
            if u32.SystemParametersInfoW(0x0030, 0, ctypes.byref(rc), 0):
                return (int(rc.left), int(rc.top), int(rc.right), int(rc.bottom))
        except OSError:
            pass
    return (0, 0, 1920, 1040)


class AnnotationEditorWindow:
    """类微信/QQ 截图的轻量 Tkinter 标注编辑窗。"""

    _PLACEHOLDER = "写一句问题描述，留空也可直接按回车保存…"

    def __init__(
        self,
        master: Any,
        base_image: Image.Image,
        *,
        game_name: str,
        next_seq: int,
        default_tool: str = "rect",
        default_color: str = "#FF2D2D",
        default_stroke_width: int = 3,
        black_frame_suspected: bool = False,
        log_error_hits: int = 0,
        on_before_destroy: Callable[[], None] | None = None,
        on_complete: Callable[[dict[str, Any]], None] | None = None,
    ) -> None:
        import tkinter as tk
        from PIL import ImageTk

        self._tk = tk
        self.base_image = base_image.convert("RGB")
        self.img_w, self.img_h = self.base_image.size
        self.game_name = game_name
        self.next_seq = next_seq
        self.on_before_destroy = on_before_destroy
        self.on_complete = on_complete
        self.result: dict[str, Any] = {
            "saved": False,
            "shapes": [],
            "note": "",
            "rendered_image": None,
        }

        self.current_tool = default_tool if default_tool in TOOLS else "rect"
        self.current_color = default_color if default_color in PALETTE else PALETTE[0]
        self.current_width = int(default_stroke_width) if int(default_stroke_width) > 0 else 3

        self.shapes: list[dict[str, Any]] = []
        self.redo_stack: list[dict[str, Any]] = []
        self._dragging = False
        self._drag_start_img: tuple[float, float] = (0.0, 0.0)
        self._brush_points_img: list[tuple[float, float]] = []
        self._preview_ids: list[int] = []
        self._shape_canvas_ids: list[int] = []
        self._inline_entry: Any = None
        self._inline_window_id: int | None = None
        self._inline_img_pos: tuple[float, float] = (0.0, 0.0)
        self._last_interaction = "canvas"
        self._closed = False

        self._owns_root = master is None
        self.win = tk.Tk() if self._owns_root else tk.Toplevel(master)
        self.win.title(f"试玩反馈标注 - {game_name} #{next_seq:03d}")
        self.win.configure(bg="#181A20")
        self.win.attributes("-topmost", True)
        self.win.protocol("WM_DELETE_WINDOW", self._on_cancel)

        wa_l, wa_t, wa_r, wa_b = _get_primary_work_area()
        wa_w = max(640, wa_r - wa_l)
        wa_h = max(480, wa_b - wa_t)
        extra_h = 205 if black_frame_suspected else 165
        self.disp_w, self.disp_h, self.scale = compute_display_geometry(
            self.img_w, self.img_h, wa_w - 80, wa_h - extra_h
        )

        # 顶部工具栏
        toolbar = tk.Frame(self.win, bg="#22252E", padx=10, pady=6)
        toolbar.pack(fill="x", side="top")

        self._tool_buttons: dict[str, Any] = {}
        for tool in TOOLS:
            btn = tk.Button(
                toolbar,
                text=_TOOL_LABELS[tool],
                command=lambda t=tool: self._set_tool(t),
                relief="flat",
                bd=0,
                padx=9,
                pady=4,
                font=("Microsoft YaHei UI", 9),
                cursor="hand2",
                takefocus=0,
            )
            btn.pack(side="left", padx=(0, 4))
            self._tool_buttons[tool] = btn

        tk.Frame(toolbar, bg="#383D4A", width=1, height=22).pack(side="left", padx=8, fill="y")

        self._color_buttons: dict[str, Any] = {}
        for color in PALETTE:
            btn = tk.Button(
                toolbar,
                text="  ",
                bg=color,
                activebackground=color,
                command=lambda c=color: self._set_color(c),
                width=2,
                relief="solid",
                bd=1,
                cursor="hand2",
                takefocus=0,
            )
            btn.pack(side="left", padx=2)
            self._color_buttons[color] = btn

        tk.Frame(toolbar, bg="#383D4A", width=1, height=22).pack(side="left", padx=8, fill="y")

        self._width_buttons: dict[int, Any] = {}
        for label, wval in STROKE_PRESETS:
            btn = tk.Button(
                toolbar,
                text=label,
                command=lambda w=wval: self._set_width(w),
                relief="flat",
                bd=0,
                padx=7,
                pady=4,
                font=("Microsoft YaHei UI", 9),
                cursor="hand2",
                takefocus=0,
            )
            btn.pack(side="left", padx=2)
            self._width_buttons[wval] = btn

        tk.Frame(toolbar, bg="#383D4A", width=1, height=22).pack(side="left", padx=8, fill="y")

        for label, cmd in (("撤销", self._undo_canvas), ("重做", self._redo_canvas), ("清空", self._clear_canvas)):
            tk.Button(
                toolbar,
                text=label,
                command=cmd,
                bg="#2E323D",
                fg="#E5E7EB",
                activebackground="#3C4252",
                activeforeground="#FFFFFF",
                relief="flat",
                bd=0,
                padx=8,
                pady=4,
                font=("Microsoft YaHei UI", 9),
                cursor="hand2",
                takefocus=0,
            ).pack(side="left", padx=2)

        badge_text = f"{game_name} #{next_seq:03d}"
        if log_error_hits > 0:
            badge_text += f"  |  日志报错: {log_error_hits}"
        tk.Label(
            toolbar,
            text=badge_text,
            bg="#22252E",
            fg="#FBBF24" if log_error_hits > 0 else "#93C5FD",
            font=("Microsoft YaHei UI", 9, "bold"),
        ).pack(side="right", padx=(8, 0))

        # 疑似黑帧醒目横幅
        if black_frame_suspected:
            banner = tk.Frame(self.win, bg="#B91C1C", padx=12, pady=6)
            banner.pack(fill="x", side="top")
            tk.Label(
                banner,
                text="⚠ 检测到疑似独占全屏黑屏：建议在游戏设置中切换为「窗口化」或「无边框全屏」后再截图。",
                bg="#B91C1C",
                fg="#FFFFFF",
                font=("Microsoft YaHei UI", 9, "bold"),
                anchor="w",
            ).pack(fill="x")

        # 中部缩放画布
        canvas_holder = tk.Frame(self.win, bg="#111318", padx=8, pady=8)
        canvas_holder.pack(expand=True, fill="both")

        preview_img = (
            self.base_image
            if (self.disp_w == self.img_w and self.disp_h == self.img_h)
            else self.base_image.resize((self.disp_w, self.disp_h), Image.Resampling.LANCZOS)
        )
        self._photo = ImageTk.PhotoImage(preview_img, master=self.win)

        self.canvas = tk.Canvas(
            canvas_holder,
            width=self.disp_w,
            height=self.disp_h,
            bg="#0B0C10",
            highlightthickness=1,
            highlightbackground="#3B4252",
            cursor="crosshair",
            takefocus=0,
        )
        self.canvas.pack(anchor="center")
        self.canvas.create_image(0, 0, anchor="nw", image=self._photo)

        # 底部备注与确认条
        footer = tk.Frame(self.win, bg="#22252E", padx=10, pady=8)
        footer.pack(fill="x", side="bottom")

        tk.Label(
            footer,
            text="备注:",
            bg="#22252E",
            fg="#D1D5DB",
            font=("Microsoft YaHei UI", 10),
        ).pack(side="left", padx=(0, 6))

        self.note_var = tk.StringVar(value="")
        note_box = tk.Frame(footer, bg="#15171E")
        note_box.pack(side="left", fill="x", expand=True, padx=(0, 10))

        self.note_entry = tk.Entry(
            note_box,
            textvariable=self.note_var,
            bg="#15171E",
            fg="#F9FAFB",
            insertbackground="#F9FAFB",
            relief="flat",
            bd=6,
            font=("Microsoft YaHei UI", 10),
        )
        self.note_entry.pack(fill="x", expand=True)

        self._placeholder_label = tk.Label(
            note_box,
            text=self._PLACEHOLDER,
            bg="#15171E",
            fg="#6B7280",
            font=("Microsoft YaHei UI", 10),
            anchor="w",
            cursor="xterm",
        )
        self._placeholder_label.place(x=8, rely=0.5, anchor="w")
        self._placeholder_label.bind("<Button-1>", lambda _e: self.note_entry.focus_set())
        self.note_var.trace_add("write", self._on_note_var_changed)

        tk.Button(
            footer,
            text="放弃 (Esc)",
            command=self._on_cancel,
            bg="#374151",
            fg="#E5E7EB",
            activebackground="#4B5563",
            activeforeground="#FFFFFF",
            relief="flat",
            bd=0,
            padx=12,
            pady=6,
            font=("Microsoft YaHei UI", 9),
            cursor="hand2",
            takefocus=0,
        ).pack(side="right")

        tk.Button(
            footer,
            text="保存 (Enter)",
            command=self._on_save,
            bg="#16A34A",
            fg="#FFFFFF",
            activebackground="#15803D",
            activeforeground="#FFFFFF",
            relief="flat",
            bd=0,
            padx=14,
            pady=6,
            font=("Microsoft YaHei UI", 9, "bold"),
            cursor="hand2",
            takefocus=0,
        ).pack(side="right", padx=(0, 8))

        self._refresh_toolbar_styles()
        self._bind_events()

        # 居中定位到主工作区
        self.win.update_idletasks()
        win_w = self.win.winfo_reqwidth()
        win_h = self.win.winfo_reqheight()
        pos_x = wa_l + max(0, (wa_w - win_w) // 2)
        pos_y = wa_t + max(0, (wa_h - win_h) // 2)
        self.win.geometry(f"+{pos_x}+{pos_y}")
        self.win.lift()
        self.win.focus_force()
        self.note_entry.focus_set()

    def _bind_events(self) -> None:
        self.canvas.bind("<ButtonPress-1>", self._on_canvas_press)
        self.canvas.bind("<B1-Motion>", self._on_canvas_drag)
        self.canvas.bind("<ButtonRelease-1>", self._on_canvas_release)

        self.win.bind("<Alt-Key-1>", lambda _e: self._hotkey_tool("rect"))
        self.win.bind("<Alt-Key-2>", lambda _e: self._hotkey_tool("arrow"))
        self.win.bind("<Alt-Key-3>", lambda _e: self._hotkey_tool("brush"))
        self.win.bind("<Alt-Key-4>", lambda _e: self._hotkey_tool("text"))
        self.win.bind("<Control-z>", self._on_ctrl_z)
        self.win.bind("<Control-Z>", self._on_ctrl_z)
        self.win.bind("<Control-y>", self._on_ctrl_y)
        self.win.bind("<Control-Y>", self._on_ctrl_y)
        self.win.bind("<Return>", self._on_return_key)
        self.win.bind("<Escape>", self._on_escape_key)

    def _hotkey_tool(self, tool: str) -> str:
        self._set_tool(tool)
        return "break"

    def _set_tool(self, tool: str) -> None:
        if tool in TOOLS:
            self._commit_inline_text()
            self.current_tool = tool
            self.canvas.configure(cursor="xterm" if tool == "text" else "crosshair")
            self._refresh_toolbar_styles()

    def _set_color(self, color: str) -> None:
        self.current_color = color
        self._refresh_toolbar_styles()

    def _set_width(self, width: int) -> None:
        self.current_width = int(width)
        self._refresh_toolbar_styles()

    def _refresh_toolbar_styles(self) -> None:
        for tool, btn in self._tool_buttons.items():
            if tool == self.current_tool:
                btn.configure(bg="#2563EB", fg="#FFFFFF", activebackground="#1D4ED8", activeforeground="#FFFFFF")
            else:
                btn.configure(bg="#2E323D", fg="#D1D5DB", activebackground="#3C4252", activeforeground="#FFFFFF")

        for color, btn in self._color_buttons.items():
            if color == self.current_color:
                btn.configure(bd=3, relief="ridge")
            else:
                btn.configure(bd=1, relief="solid")

        for wval, btn in self._width_buttons.items():
            if wval == self.current_width:
                btn.configure(bg="#2563EB", fg="#FFFFFF")
            else:
                btn.configure(bg="#2E323D", fg="#D1D5DB")

    def _on_note_var_changed(self, *_args: Any) -> None:
        if self.note_var.get():
            self._placeholder_label.place_forget()
            self._last_interaction = "note"
        else:
            self._placeholder_label.place(x=8, rely=0.5, anchor="w")

    def _get_clean_note(self) -> str:
        return self.note_var.get().strip()

    def _on_canvas_press(self, event: Any) -> None:
        if self._inline_entry is not None:
            self._commit_inline_text()
            if self.current_tool != "text":
                return

        ix, iy = canvas_to_image(event.x, event.y, self.scale, self.img_w, self.img_h)
        self._last_interaction = "canvas"

        if self.current_tool == "text":
            self._open_inline_text(event.x, event.y, ix, iy)
            return

        self._dragging = True
        self._drag_start_img = (ix, iy)
        self._brush_points_img = [(ix, iy)]
        self._clear_preview()

    def _on_canvas_drag(self, event: Any) -> None:
        if not self._dragging:
            return
        ix, iy = canvas_to_image(event.x, event.y, self.scale, self.img_w, self.img_h)
        if self.current_tool == "brush":
            last_x, last_y = self._brush_points_img[-1]
            if math.hypot(ix - last_x, iy - last_y) >= 2.0:
                self._brush_points_img.append((ix, iy))
                self._draw_preview_shape(
                    {
                        "type": "brush",
                        "points": list(self._brush_points_img),
                        "color": self.current_color,
                        "width": self.current_width,
                    }
                )
        elif self.current_tool in ("rect", "arrow"):
            self._draw_preview_shape(
                {
                    "type": self.current_tool,
                    "x1": self._drag_start_img[0],
                    "y1": self._drag_start_img[1],
                    "x2": ix,
                    "y2": iy,
                    "color": self.current_color,
                    "width": self.current_width,
                }
            )

    def _on_canvas_release(self, event: Any) -> None:
        if not self._dragging:
            return
        self._dragging = False
        self._clear_preview()

        ix, iy = canvas_to_image(event.x, event.y, self.scale, self.img_w, self.img_h)
        sx, sy = self._drag_start_img

        shape: dict[str, Any] | None = None
        if self.current_tool in ("rect", "arrow"):
            if math.hypot(ix - sx, iy - sy) >= 4.0:
                shape = {
                    "type": self.current_tool,
                    "x1": sx,
                    "y1": sy,
                    "x2": ix,
                    "y2": iy,
                    "color": self.current_color,
                    "width": self.current_width,
                }
        elif self.current_tool == "brush":
            pts = list(self._brush_points_img)
            if not pts or math.hypot(ix - pts[-1][0], iy - pts[-1][1]) >= 1.5:
                pts.append((ix, iy))
            shape = {
                "type": "brush",
                "points": pts,
                "color": self.current_color,
                "width": self.current_width,
            }

        if shape is not None:
            self.shapes.append(shape)
            self.redo_stack.clear()
            self._redraw_all_shapes()
        self._last_interaction = "canvas"

    def _open_inline_text(self, cx: int, cy: int, ix: float, iy: float) -> None:
        tk = self._tk
        self._inline_img_pos = (ix, iy)
        entry = tk.Entry(
            self.canvas,
            bg="#111318",
            fg=self.current_color,
            insertbackground="#FFFFFF",
            relief="solid",
            bd=1,
            width=22,
            font=("Microsoft YaHei UI", 11, "bold"),
        )
        clamped_x = max(4, min(cx, max(4, self.disp_w - 190)))
        clamped_y = max(4, min(cy, max(4, self.disp_h - 32)))
        win_id = self.canvas.create_window(clamped_x, clamped_y, anchor="nw", window=entry)
        self._inline_entry = entry
        self._inline_window_id = win_id
        entry.bind("<Return>", lambda _e: self._commit_inline_text_event())
        entry.bind("<Escape>", lambda _e: self._cancel_inline_text_event())
        entry.focus_set()

    def _commit_inline_text_event(self) -> str:
        self._commit_inline_text()
        return "break"

    def _cancel_inline_text_event(self) -> str:
        self._cancel_inline_text()
        return "break"

    def _commit_inline_text(self) -> None:
        if self._inline_entry is None:
            return
        text = self._inline_entry.get().strip()
        self._destroy_inline_widget()
        if text:
            self.shapes.append(
                {
                    "type": "text",
                    "x": self._inline_img_pos[0],
                    "y": self._inline_img_pos[1],
                    "text": text,
                    "color": self.current_color,
                    "width": self.current_width,
                }
            )
            self.redo_stack.clear()
            self._redraw_all_shapes()
            self._last_interaction = "canvas"
        self.note_entry.focus_set()

    def _cancel_inline_text(self) -> None:
        self._destroy_inline_widget()
        self.note_entry.focus_set()

    def _destroy_inline_widget(self) -> None:
        if self._inline_window_id is not None:
            try:
                self.canvas.delete(self._inline_window_id)
            except Exception:
                pass
            self._inline_window_id = None
        if self._inline_entry is not None:
            try:
                self._inline_entry.destroy()
            except Exception:
                pass
            self._inline_entry = None

    def _clear_preview(self) -> None:
        for cid in self._preview_ids:
            self.canvas.delete(cid)
        self._preview_ids.clear()

    def _draw_shape_on_canvas(self, shape: dict[str, Any]) -> list[int]:
        ids: list[int] = []
        stype = shape.get("type")
        color = str(shape.get("color") or PALETTE[0])
        disp_w = max(1, int(round(int(shape.get("width") or 3) * self.scale)))

        if stype == "rect":
            x1, y1 = image_to_canvas(shape["x1"], shape["y1"], self.scale)
            x2, y2 = image_to_canvas(shape["x2"], shape["y2"], self.scale)
            ids.append(self.canvas.create_rectangle(x1, y1, x2, y2, outline=color, width=disp_w))
        elif stype == "arrow":
            x1, y1 = image_to_canvas(shape["x1"], shape["y1"], self.scale)
            x2, y2 = image_to_canvas(shape["x2"], shape["y2"], self.scale)
            head = max(10, disp_w * 4)
            ids.append(
                self.canvas.create_line(
                    x1,
                    y1,
                    x2,
                    y2,
                    fill=color,
                    width=disp_w,
                    arrow="last",
                    arrowshape=(head, head + 3, max(5, int(head * 0.45))),
                )
            )
        elif stype == "brush":
            pts = shape.get("points") or []
            if len(pts) == 1:
                cx, cy = image_to_canvas(pts[0][0], pts[0][1], self.scale)
                r = max(2, disp_w / 2)
                ids.append(self.canvas.create_oval(cx - r, cy - r, cx + r, cy + r, fill=color, outline=color))
            elif len(pts) >= 2:
                flat: list[float] = []
                for px, py in pts:
                    cx, cy = image_to_canvas(px, py, self.scale)
                    flat.extend((cx, cy))
                ids.append(
                    self.canvas.create_line(
                        *flat,
                        fill=color,
                        width=disp_w,
                        capstyle="round",
                        joinstyle="round",
                        smooth=True,
                    )
                )
        elif stype == "text":
            cx, cy = image_to_canvas(shape["x"], shape["y"], self.scale)
            raw_font_px = max(18, int(round(int(shape.get("width") or 3) * 5 + min(self.img_w, self.img_h) * 0.014)))
            font_px = max(12, int(round(raw_font_px * self.scale)))
            tid = self.canvas.create_text(
                cx + 4,
                cy + 3,
                anchor="nw",
                text=str(shape.get("text") or ""),
                fill=color,
                font=("Microsoft YaHei UI", -font_px, "bold"),
            )
            bbox = self.canvas.bbox(tid)
            if bbox:
                bg_id = self.canvas.create_rectangle(
                    bbox[0] - 4,
                    bbox[1] - 2,
                    bbox[2] + 4,
                    bbox[3] + 2,
                    fill="#101318",
                    outline=color,
                    width=1,
                )
                self.canvas.tag_lower(bg_id, tid)
                ids.append(bg_id)
            ids.append(tid)
        return ids

    def _draw_preview_shape(self, shape: dict[str, Any]) -> None:
        self._clear_preview()
        self._preview_ids = self._draw_shape_on_canvas(shape)

    def _redraw_all_shapes(self) -> None:
        for cid in self._shape_canvas_ids:
            self.canvas.delete(cid)
        self._shape_canvas_ids.clear()
        for shape in self.shapes:
            self._shape_canvas_ids.extend(self._draw_shape_on_canvas(shape))

    def _undo_canvas(self) -> None:
        if self.shapes:
            self.redo_stack.append(self.shapes.pop())
            self._redraw_all_shapes()

    def _redo_canvas(self) -> None:
        if self.redo_stack:
            self.shapes.append(self.redo_stack.pop())
            self._redraw_all_shapes()

    def _clear_canvas(self) -> None:
        if self.shapes:
            self.redo_stack.extend(reversed(self.shapes))
            self.shapes.clear()
            self._redraw_all_shapes()

    def _on_ctrl_z(self, _event: Any) -> str:
        if self._inline_entry is not None:
            return ""
        if self._last_interaction == "canvas" or not self._get_clean_note():
            self._undo_canvas()
            return "break"
        return ""

    def _on_ctrl_y(self, _event: Any) -> str:
        if self._inline_entry is not None:
            return ""
        self._redo_canvas()
        return "break"

    def _on_return_key(self, _event: Any) -> str:
        if self._inline_entry is not None:
            self._commit_inline_text()
            return "break"
        self._on_save()
        return "break"

    def _on_escape_key(self, _event: Any) -> str:
        if self._inline_entry is not None:
            self._cancel_inline_text()
            return "break"
        self._on_cancel()
        return "break"

    def _finish(self, saved: bool) -> None:
        if self._closed:
            return
        self._closed = True
        if saved:
            self._commit_inline_text()
            note = self._get_clean_note()
            shapes_copy = list(self.shapes)
            rendered = render_annotations(self.base_image, shapes_copy) if shapes_copy else None
            self.result = {
                "saved": True,
                "shapes": shapes_copy,
                "note": note,
                "rendered_image": rendered,
            }
        else:
            self._destroy_inline_widget()
            self.result = {
                "saved": False,
                "shapes": [],
                "note": "",
                "rendered_image": None,
            }

        # 在销毁顶层编辑窗前先交接前台焦点（趁本进程仍持有 Win32 前台权限）
        if self.on_before_destroy is not None:
            try:
                self.on_before_destroy()
            except Exception:
                pass
        try:
            self.win.destroy()
        except Exception:
            pass
        if self.on_complete is not None:
            self.on_complete(self.result)

    def _on_save(self) -> None:
        self._finish(True)

    def _on_cancel(self) -> None:
        self._finish(False)

    def force_close(self) -> None:
        self._finish(False)

    def run_modal(self) -> dict[str, Any]:
        if self._owns_root:
            self.win.mainloop()
        else:
            self.win.wait_window()
        return self.result
