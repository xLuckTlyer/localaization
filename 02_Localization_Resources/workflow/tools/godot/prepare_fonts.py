#!/usr/bin/env python3
"""从本地 TTC 字体集合导出可注入 Godot 的等宽 CJK 字体子集。

背景（见 docs/S1_RECON_20261010.md §5.1、§7.1 与 docs/FONTS.md）：
SampleGodot47 包内无字体，中文需注入可再分发 CJK 字体；终端 UI 需等宽网格对齐。
本地最合适的可再分发等宽 CJK 字源是第三方 OCR/嵌字工具 manga-image-translator
随包携带的 Noto Sans Mono CJK VF（SIL OFL 1.1），文件为 5 面 TTC（35 MB，含
JP/KR/SC/TC/HK 面与可变字重轴），不适合直接注入 27 MB 的 PCK 差分补丁。

本脚本只做确定性预处理，不改动任何字源文件：
  1. 从 TTC 取出 SC 面（face index 2，Noto Sans Mono CJK SC Regular）；
  2. 子集化到 GB2312 全集 + ASCII/Latin-1 + CJK 标点 + 全角形式 + 箭头/制表符/几何图形；
  3. 在 wght=400 实例化可变轴（静态字体，减小体积并避免 Godot 变体轴歧义）；
  4. 保留 name 表（含版权与 OFL 许可声明），输出独立 .ttf。

用法：
  python tools/prepare_fonts.py \\
      --source "<path>/NotoSansMonoCJK-VF.ttf.ttc" \\
      --out    "local/fonts/NotoSansMonoCJKsc-Regular-subset.ttf"

依赖：fontTools（必要时 python -m pip install fonttools）。
"""

from __future__ import annotations

import argparse
import sys

from fontTools import subset
from fontTools.ttLib import TTCollection
from fontTools.varLib import instancer

# TTC 内 Noto Sans Mono CJK SC 所在的面序号（0=JP 1=KR 2=SC 3=TC 4=HK）。
SC_FACE_INDEX = 2

# 抽样自检用：等宽字体应为 ASCII 500 / CJK 1000（unitsPerEm=1000）。
MONO_PROBE = "AiW 0"


def gb2312_charset() -> set[str]:
    """返回 GB2312 可表示的全部字符（6763 汉字 + 符号区）。"""
    chars: set[str] = set()
    for hi in range(0xA1, 0xF8):
        for lo in range(0xA1, 0xFF):
            try:
                chars.add(bytes([hi, lo]).decode("gb2312"))
            except UnicodeDecodeError:
                pass
    return chars


def build_codepoints() -> list[int]:
    """构造保留码点集合：GB2312 + 常用拉丁 + 标点 + 全角 + 符号区。"""
    keep: set[str] = set(gb2312_charset())
    keep |= {chr(cp) for cp in range(0x20, 0x7F)}    # ASCII 可打印
    keep |= {chr(cp) for cp in range(0xA0, 0x100)}   # Latin-1 补充
    keep |= {chr(cp) for cp in range(0x2010, 0x2060)}  # 连字符/引号/省略号/千分号
    keep |= {chr(cp) for cp in range(0x2190, 0x21A0)}  # 箭头
    keep |= {chr(cp) for cp in range(0x2500, 0x2580)}  # 制表符 + 方块元素
    keep |= {chr(cp) for cp in range(0x25A0, 0x2600)}  # 几何图形
    keep |= {chr(cp) for cp in range(0x3000, 0x3040)}  # CJK 标点
    keep |= {chr(cp) for cp in range(0xFF00, 0xFFF0)}  # 全角形式（含全角标点/ASCII）
    keep |= {"→", "←", "↑", "↓", "·", "…", "—", "≈", "±", "×", "÷", "°", "℃", "€", "£", "¥"}
    return sorted({ord(ch) for ch in keep})


def main() -> int:
    ap = argparse.ArgumentParser(description="导出等宽 CJK 字体子集（OFL 字源 → 可注入 .ttf）")
    ap.add_argument("--source", required=True, help="源字体路径（.ttc 集合或单面 .ttf/.otf）")
    ap.add_argument("--out", required=True, help="输出 .ttf 路径")
    ap.add_argument("--face-index", type=int, default=SC_FACE_INDEX, help="TTC 面序号，默认 2（SC）")
    ap.add_argument("--weight", type=int, default=400, help="可变字重实例化目标（默认 400）")
    args = ap.parse_args()

    if args.source.lower().endswith((".ttc", ".otc")):
        collection = TTCollection(args.source)
        if args.face_index >= len(collection.fonts):
            print(f"face index {args.face_index} 超出范围（集合共 {len(collection.fonts)} 面）", file=sys.stderr)
            return 2
        font = collection.fonts[args.face_index]
    else:
        from fontTools.ttLib import TTFont

        font = TTFont(args.source)

    family = sorted({r.toUnicode() for r in font["name"].names if r.nameID == 1})
    print(f"字源: {args.source}")
    print(f"面: index={args.face_index} family={family}")

    opts = subset.Options()
    opts.layout_features = ["*"]
    opts.name_IDs = ["*"]  # 保留版权/OFL 许可声明（nameID 0/13/14）
    opts.name_legacy = True
    opts.notdef_outline = True
    opts.recalc_bounds = True
    opts.drop_tables = []
    opts.glyph_names = False

    sub = subset.Subsetter(options=opts)
    sub.populate(unicodes=build_codepoints())
    sub.subset(font)

    if "fvar" in font:
        instancer.instantiateVariableFont(font, {"wght": args.weight}, inplace=True, updateFontNames=False)
        # 实例化后 fvar 已消失，STAT（描述可变轴）成为孤儿表，删除以免工具误判
        for table in ("STAT", "HVAR", "VVAR", "MVAR", "avar"):
            if table in font:
                del font[table]

    font.save(args.out)

    # 自检
    cmap = font.getBestCmap()
    missing = [ch for ch in gb2312_charset() if ord(ch) not in cmap]
    hmtx = font["hmtx"]
    ups = font["head"].unitsPerEm

    def adv(ch: str) -> int | None:
        gid = cmap.get(ord(ch))
        return None if gid is None else hmtx[gid][0] * 1000 // ups

    print(f"输出: {args.out}")
    print(f"glyphs={len(font.getGlyphOrder())} cmap={len(cmap)} GB2312 缺失={len(missing)}")
    print(f"等宽自检: {MONO_PROBE} → {[adv(c) for c in MONO_PROBE]} / 中 → {adv('中')} / ─ → {adv('─')}")
    if missing:
        print(f"警告: GB2312 仍有缺失，前 20 个: {''.join(missing[:20])}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())