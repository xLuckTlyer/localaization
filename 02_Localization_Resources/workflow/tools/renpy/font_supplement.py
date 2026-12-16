#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Ren'Py 字体补字工具（font supplement）。

功能一：常规合并
    按 ``--source`` 的顺序（先中先用），把目标字体缺失、来源字体拥有的字形
    轮廓复制进目标字体，并正确挂接 hmtx / cmap。保留目标字体的 name、OS/2
    与竖直度量；写盘后重新打开自检，逐个新码点断言。

功能二：像素合成（--pixel-grid N）
    对来源字体也没有的字，把 ``--synth-source``（默认取第一个 --source）
    的字形光栅化到 N×N 逻辑栅格，按覆盖率阈值量化成方块，再合并成矩形轮廓，
    按目标字体的 unitsPerEm / 全角 advance 写入。用于补齐像素字体缺失的
    极少数汉字。

用法示例::

    # 常规合并
    python tools/font_supplement.py \
        --target path/to/SourceHanSansLite.ttf \
        --source path/to/NotoSansSC-VF.ttf path/to/SourceHanSansSC-Normal-2.otf \
        --chars gaps.txt --out out/SourceHanSansLite.ttf \
        --proof out/basic_proof.png --report out/basic.json

    # 像素合并 + 合成
    python tools/font_supplement.py \
        --target path/to/munro.ttf \
        --source path/to/fusion-pixel-12px-monospaced-zh_hans.ttf \
        --synth-source path/to/NotoSansSC-VF.ttf \
        --chars "飨镞辘鹌瘙鹞" --pixel-grid 12 \
        --out out/munro.ttf --proof out/pixel_proof.png

退出码：0 成功；1 参数/写入/自检失败；2 仍有字符无法补齐。
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from collections import Counter
from pathlib import Path

from fontTools.pens.cu2quPen import Cu2QuPen
from fontTools.pens.transformPen import TransformPen
from fontTools.pens.ttGlyphPen import TTGlyphPen
from fontTools.ttLib import TTFont
from fontTools.varLib.instancer import instantiateVariableFont

try:  # Pillow 只在需要 proof / 合成时使用
    from PIL import Image, ImageDraw, ImageFont
except Exception:  # pragma: no cover - 环境缺 Pillow 时给出明确错误
    Image = ImageDraw = ImageFont = None

#: 判定为全角（CJK）字符的码点区间，用于选择 advance。
WIDE_RANGES = (
    (0x3000, 0x303F),
    (0x3400, 0x9FFF),
    (0xF900, 0xFAFF),
    (0xFF00, 0xFF9F),
)

#: 合成字栅格中每个逻辑像素对应的目标字体单位数上限（防止异常栅格）。
MAX_GRID = 64

#: 样张里固定混排的句子（覆盖本工具产出的合成字）。
SAMPLE_TEXT = "永不餍足 飨宴 镞 辘轳 鹌鹑 瘙痒 鹞鹰 中文样张 ABC 123"


def is_wide_codepoint(cp: int) -> bool:
    """码点是否属于全角/CJK 区（决定 advance 与合成栅格）。"""
    return any(lo <= cp <= hi for lo, hi in WIDE_RANGES)


def unicode_cmap_subtables(font: TTFont):
    """返回字体中可承载 Unicode 码点的 cmap 子表。"""
    out = []
    for table in font["cmap"].tables:
        if table.isUnicode() or (table.platformID == 3 and table.platEncID in (1, 10)):
            out.append(table)
    return out


def font_cmap_keys(font: TTFont) -> set:
    """字体全部 Unicode cmap 子表的码点并集。"""
    keys = set()
    for table in unicode_cmap_subtables(font):
        keys.update(table.cmap.keys())
    return keys


def fullwidth_advance(font: TTFont) -> int:
    """估算目标字体的全角 advance（取 CJK 字符 advance 的众数）。"""
    cmap = font.getBestCmap() or {}
    hmtx = font["hmtx"]
    counter = Counter()
    for cp, name in cmap.items():
        if is_wide_codepoint(cp) and name in hmtx.metrics:
            counter[hmtx.metrics[name][0]] += 1
    if counter:
        return counter.most_common(1)[0][0]
    return font["head"].unitsPerEm


def vertical_advance(font: TTFont, fallback: int) -> int:
    """目标字体 CJK 字形竖直 advance 的众数。"""
    if "vmtx" not in font:
        return fallback
    cmap = font.getBestCmap() or {}
    counter = Counter()
    for cp, name in cmap.items():
        if is_wide_codepoint(cp) and name in font["vmtx"].metrics:
            counter[font["vmtx"].metrics[name][0]] += 1
    return counter.most_common(1)[0][0] if counter else fallback


def parse_chars(spec: str) -> list[str]:
    """解析 --chars：已存在的文件（纯文本或 JSON 数组）或直接字符串。"""
    path = Path(spec)
    if path.is_file():
        text = path.read_text(encoding="utf-8-sig")
        stripped = text.lstrip()
        if stripped.startswith("["):
            data = json.loads(stripped)
            chars = "".join(str(item) for item in data)
        else:
            # 清单文件允许换行/空格分隔；注释行以 # 开头
            lines = [line for line in text.splitlines() if not line.lstrip().startswith("#")]
            chars = "".join("".join(line.split()) for line in lines)
    else:
        chars = "".join(spec.split())
    seen = set()
    result = []
    for ch in chars:
        if ch not in seen:
            seen.add(ch)
            result.append(ch)
    return result


def glyph_name_for(cp: int, taken: set) -> str:
    """为目标码点生成不冲突的字形名。"""
    base = f"uni{cp:04X}" if cp <= 0xFFFF else f"u{cp:05X}"
    name = base
    index = 1
    while name in taken:
        name = f"{base}.supp{index}"
        index += 1
    return name


def add_cmap_entry(font: TTFont, cp: int, glyph_name: str) -> list[str]:
    """把码点挂到所有能表示它的 Unicode cmap 子表上，返回子表标识列表。"""
    attached = []
    for table in unicode_cmap_subtables(font):
        if table.format == 4 and cp > 0xFFFF:
            continue
        if table.format == 14:  # 变体选择符表不承载普通映射
            continue
        table.cmap[cp] = glyph_name
        attached.append(f"platform={table.platformID},encoding={table.platEncID},format={table.format}")
    return attached


def draw_glyph_from_source(target: TTFont, source: TTFont, cp: int, src_name: str):
    """把来源字形（含复合字形展开）画成目标字体的简单 glyf 轮廓。"""
    source_upm = source["head"].unitsPerEm
    target_upm = target["head"].unitsPerEm
    scale = target_upm / float(source_upm)
    is_cff = "CFF " in source
    pen = TTGlyphPen(None)
    if is_cff:
        pen = Cu2QuPen(pen, max_err=1.0, reverse_direction=True)
    if scale != 1.0:
        pen = TransformPen(pen, (scale, 0, 0, scale, 0, 0))
    source.getGlyphSet()[src_name].draw(pen)
    glyph = pen.glyph()
    return glyph, scale


def prepare_source(path: Path, target_weight, override_weight):
    """打开来源字体；若是可变字体则把 wght 轴固定到目标字重。

    Noto Sans SC VF 的 fvar 默认实例是 Thin(100)，直接复制默认轮廓会明显
    偏细。这里默认按目标字体 OS/2.usWeightClass 固定（例如思源 Lite 为 300），
    也可用 --source-weight 覆盖。
    """
    font = TTFont(str(path))
    if "fvar" in font:
        axes = {axis.axisTag: axis for axis in font["fvar"].axes}
        axis = axes.get("wght")
        if axis is not None:
            weight = override_weight if override_weight is not None else target_weight
            if weight is None:
                weight = axis.defaultValue
            weight = max(axis.minValue, min(axis.maxValue, float(weight)))
            instantiateVariableFont(font, {"wght": weight}, inplace=True, updateFontNames=False)
            font._pinned_weight = weight
    return font


def copy_glyph(target: TTFont, source: TTFont, cp: int) -> dict:
    """复制单个码点的字形（轮廓 + hmtx + cmap + vmtx）。"""
    src_cmap = source.getBestCmap() or {}
    src_name = src_cmap[cp]
    glyph, scale = draw_glyph_from_source(target, source, cp, src_name)
    glyph.recalcBounds(target["glyf"])
    name = glyph_name_for(cp, set(target.getGlyphOrder()))
    target["glyf"][name] = glyph

    src_advance = source["hmtx"].metrics[src_name][0] * scale
    advance = fullwidth_advance(target) if is_wide_codepoint(cp) else int(round(src_advance))
    target["hmtx"].metrics[name] = (advance, glyph.xMin)
    if "vmtx" in target:
        v_advance = vertical_advance(target, target["head"].unitsPerEm)
        target["vmtx"].metrics[name] = (v_advance, 0)
    attached = add_cmap_entry(target, cp, name)
    return {
        "status": "merged",
        "source": "",
        "source_glyph": src_name,
        "glyph": name,
        "advance": advance,
        "contours": glyph.numberOfContours,
        "cmap_subtables": attached,
    }


def derive_pixel_geometry(target: TTFont, grid: int) -> dict:
    """从目标像素字体的既有 CJK 字形反推方块栅格。

    像素字体是 100 单位方块堆叠：检查 CJK 简单字形的全部坐标是否对齐到
    ``unitsPerEm / grid`` 的整数倍，并给出 em 上下边界。返回的 metrics 用于
    合成字定位；若坐标未对齐，仅记录 ``coordinate_aligned=False``，仍按
    OS/2 竖直度量继续（并由调用方打印警告）。
    """
    upm = target["head"].unitsPerEm
    if upm % grid != 0:
        raise ValueError(f"unitsPerEm={upm} 不能被栅格 {grid} 整除")
    cell = upm // grid
    os2 = target["OS/2"]
    em_top = float(os2.sTypoAscender)
    em_bottom = float(os2.sTypoDescender)
    if abs((em_top - em_bottom) - upm) > 1e-6:
        em_bottom = em_top - upm
    glyf = target["glyf"]
    cmap = target.getBestCmap() or {}
    sampled = 0
    aligned = 0
    for cp, glyph_name in cmap.items():
        if not is_wide_codepoint(cp) or glyph_name not in glyf.glyphs:
            continue
        glyph = glyf[glyph_name]
        if glyph.numberOfContours <= 0 or glyph.isComposite():
            continue
        coordinates = glyph.getCoordinates(glyf)[0]
        sampled += 1
        if all(x % cell == 0 and y % cell == 0 for x, y in coordinates):
            aligned += 1
    return {
        "grid": grid,
        "cell": cell,
        "em_top": em_top,
        "em_bottom": em_bottom,
        "sampled_cjk_glyphs": sampled,
        "coordinate_aligned_glyphs": aligned,
        "coordinate_aligned": sampled > 0 and aligned == sampled,
    }


def _pixel_source_variation(font_path: Path, weight: float | None):
    """读取来源字体的 fvar 轴，返回 Pillow 需要的轴值列表（wght 覆盖）。"""
    if weight is None:
        return None
    try:
        font = TTFont(str(font_path), lazy=True)
        if "fvar" not in font:
            return None
        axes = font["fvar"].axes
        values = []
        for axis in axes:
            value = axis.defaultValue
            if axis.axisTag == "wght":
                value = max(axis.minValue, min(axis.maxValue, float(weight)))
            values.append(value)
        font.close()
        return values
    except Exception:
        return None


def _render_source_glyph(ch: str, font_path: Path, grid: int, weight: float | None):
    """以 grid×grid 逻辑栅格光栅化来源字形，返回覆盖率矩阵。"""
    if Image is None:
        raise RuntimeError("需要 Pillow 才能进行像素合成")
    source = TTFont(str(font_path), lazy=True)
    try:
        upm = source["head"].unitsPerEm
        os2 = source["OS/2"]
        asc = float(os2.sTypoAscender)
        desc = float(os2.sTypoDescender)
        if abs((asc - desc) - upm) > 1e-6:
            asc, desc = float(upm), 0.0
        cmap = source.getBestCmap() or {}
        if ord(ch) not in cmap:
            raise ValueError(f"合成来源字体没有字符 {ch!r}")
        src_name = cmap[ord(ch)]
        advance = source["hmtx"].metrics[src_name][0]
    finally:
        source.close()

    # 逻辑栅格边长 100 px：12 栅格 → 1200 px 画布，1 个目标单位 ≈ 1 px。
    size = grid * 100
    px_per_unit = size / upm
    pad = int(asc * px_per_unit) + 50
    width = pad + int(advance * px_per_unit) + pad
    height = pad + int((asc - desc) * px_per_unit) + pad
    image = Image.new("L", (width, height), 0)
    drawer = ImageDraw.Draw(image)

    font = ImageFont.truetype(str(font_path), size)
    axes = _pixel_source_variation(font_path, weight)
    if axes is not None:
        try:
            font.set_variation_by_axes(axes)
        except Exception:
            pass
    baseline = pad + int(asc * px_per_unit)
    drawer.text((pad, baseline), ch, font=font, fill=255, anchor="ls")

    box = (
        pad,
        baseline - int(asc * px_per_unit),
        pad + int(advance * px_per_unit),
        baseline + int(-desc * px_per_unit),
    )
    crop = image.crop(box).resize((grid, grid), Image.BOX)
    pixels = crop.load()
    return [[pixels[c, r] / 255.0 for c in range(grid)] for r in range(grid)]


def bitmap_to_rects(bitmap, grid: int, cell: int, em_top: int):
    """二值栅格 → 合并后的矩形列表 ``(x0, y0, x1, y1)``。"""
    rects = []
    open_runs: dict[tuple[int, int], tuple[int, int]] = {}
    for row_index in range(grid):
        row = bitmap[row_index]
        runs = []
        start = None
        for col in range(grid + 1):
            on = col < grid and row[col]
            if on and start is None:
                start = col
            elif not on and start is not None:
                runs.append((start, col - 1))
                start = None
        current: dict[tuple[int, int], tuple[int, int]] = {}
        for run in runs:
            if run in open_runs and open_runs[run][1] == row_index - 1:
                current[run] = (open_runs[run][0], row_index)
            else:
                current[run] = (row_index, row_index)
        for run, (row_start, row_end) in open_runs.items():
            if run not in current:
                rects.append((run[0], row_start, run[1], row_end))
        open_runs = current
    for run, (row_start, row_end) in open_runs.items():
        rects.append((run[0], row_start, run[1], row_end))
    result = []
    for col_start, row_start, col_end, row_end in rects:
        x0 = col_start * cell
        x1 = (col_end + 1) * cell
        y1 = em_top - row_start * cell
        y0 = em_top - (row_end + 1) * cell
        result.append((x0, y0, x1, y1))
    return result


def _write_rects_glyph(target: TTFont, ch: str, rects, metrics: dict, grid: int) -> dict:
    """把矩形列表写成目标字体的简单 glyf 字形，并挂接 cmap / hmtx / vmtx。"""
    if not rects:
        raise ValueError(f"{ch!r} 的矩形列表为空")
    pen = TTGlyphPen(None)
    for x0, y0, x1, y1 in rects:
        pen.moveTo((x0, y0))
        pen.lineTo((x0, y1))
        pen.lineTo((x1, y1))
        pen.lineTo((x1, y0))
        pen.closePath()
    glyph = pen.glyph()
    glyph.recalcBounds(target["glyf"])
    name = glyph_name_for(ord(ch), set(target.getGlyphOrder()))
    target["glyf"][name] = glyph
    advance = fullwidth_advance(target) if is_wide_codepoint(ord(ch)) else metrics["cell"] * grid
    target["hmtx"].metrics[name] = (advance, glyph.xMin)
    if "vmtx" in target:
        target["vmtx"].metrics[name] = (vertical_advance(target, target["head"].unitsPerEm), 0)
    attached = add_cmap_entry(target, ord(ch), name)
    return {
        "glyph": name,
        "advance": advance,
        "contours": glyph.numberOfContours,
        "rectangles": len(rects),
        "cmap_subtables": attached,
    }


def synthesize_glyph(target: TTFont, ch: str, source_path: Path, grid: int,
                     threshold: float, weight: float | None, metrics: dict) -> dict:
    """光栅化 → 二值化 → 矩形轮廓 → 写入目标字体。"""
    coverage = _render_source_glyph(ch, source_path, grid, weight)
    bitmap = [[value >= threshold for value in row] for row in coverage]
    rects = bitmap_to_rects(bitmap, grid, metrics["cell"], metrics["em_top"])
    if not rects:
        raise ValueError(f"合成 {ch!r} 失败：栅格全空（阈值 {threshold}）")
    info = _write_rects_glyph(target, ch, rects, metrics, grid)
    info.update({
        "status": "synthesized",
        "source": str(source_path),
        "lit_cells": sum(1 for row in bitmap for value in row if value),
    })
    return info


def synthesize_from_bitmap(target: TTFont, ch: str, bitmap, grid: int,
                           metrics: dict, bitmap_source: str = "") -> dict:
    """部件拼装：直接使用给定 0/1 点阵（12×12，内容区 x0-10 y1-11）写字形。

    与光栅合成路径共用矩形合并 / cmap 挂接逻辑；若目标字体已有该字（替换场景），
    旧轮廓会被同名/新名覆盖并由 cmap 指向新字形。
    """
    if len(bitmap) != grid or any(len(row) != grid for row in bitmap):
        raise ValueError(f"{ch!r} 点阵尺寸与栅格 {grid} 不一致")
    binary = [[bool(v) for v in row] for row in bitmap]
    rects = bitmap_to_rects(binary, grid, metrics["cell"], metrics["em_top"])
    if not rects:
        raise ValueError(f"{ch!r} 点阵为空")
    info = _write_rects_glyph(target, ch, rects, metrics, grid)
    info.update({
        "status": "composed",
        "bitmap_source": bitmap_source,
        "lit_cells": sum(1 for row in binary for v in row if v),
    })
    return info


def _semantic_signature(font: TTFont, tag: str):
    """提取 name / OS/2 的语义签名，用于验证\"未被改动\"。"""
    if tag == "name":
        table = font["name"]
        return sorted(
            (record.nameID, record.platformID, record.platEncID, record.langID, record.toUnicode())
            for record in table.names
        )
    table = font["OS/2"]
    signature = {}
    for key, value in sorted(vars(table).items()):
        if key == "panose" and value is not None:
            signature[key] = tuple(sorted((k, repr(v)) for k, v in vars(value).items()))
        else:
            signature[key] = repr(value)
    return signature


def verify_output(target_path: Path, out_path: Path, chars, results, initial_order):
    """重新打开输出字体做逐项断言，并核对受保护表未被改动。"""
    errors = []
    checked = 0
    out = TTFont(str(out_path))
    original = TTFont(str(target_path), lazy=True)
    try:
        cmap = out.getBestCmap() or {}
        keys = font_cmap_keys(out)
        for ch in chars:
            cp = ord(ch)
            if cp not in keys:
                errors.append(f"cmap 缺少 {ch} (U+{cp:04X})")
                continue
            name = cmap.get(cp)
            if not name or name not in out.getGlyphOrder():
                errors.append(f"{ch} 映射到不存在的字形 {name!r}")
                continue
            if "glyf" in out:
                glyph = out["glyf"][name]
                if glyph.numberOfContours == 0:
                    errors.append(f"{ch} 的字形 {name} 没有轮廓")
            if out["hmtx"].metrics[name][0] <= 0:
                errors.append(f"{ch} 的字形 {name} advance 非正")
            for table in unicode_cmap_subtables(out):
                if table.format == 14 or (table.format == 4 and cp > 0xFFFF):
                    continue
                if table.cmap.get(cp) != name:
                    errors.append(
                        f"{ch} 在 cmap(platform={table.platformID},encoding={table.platEncID},"
                        f"format={table.format}) 中未正确挂接"
                    )
            checked += 1
        for tag in ("name", "OS/2"):
            if _semantic_signature(original, tag) != _semantic_signature(out, tag):
                errors.append(f"{tag} 表被意外修改")
        if "vhea" in original:
            if "vhea" not in out:
                errors.append("vhea 丢失")
            elif original["vhea"].__dict__ != out["vhea"].__dict__:
                errors.append("vhea 表被意外修改")
        if "vmtx" in original and "vmtx" in out:
            for name in initial_order:
                if name in original["vmtx"].metrics:
                    if original["vmtx"].metrics[name] != out["vmtx"].metrics[name]:
                        errors.append(f"既有字形 {name} 的 vmtx 被修改")
                        break
    finally:
        out.close()
        original.close()
    return {"ok": not errors, "errors": errors, "checked_chars": checked}


def render_proof(out_path: Path, chars, results, pixel_grid, synth_source, synth_weight, proof_path: Path):
    """渲染补后字体样张；像素字体用 12 的倍数字号，并附合成字对比。"""
    if Image is None:
        raise RuntimeError("需要 Pillow 才能输出 proof PNG")
    if pixel_grid:
        sizes = [pixel_grid, pixel_grid * 2, pixel_grid * 3]
    else:
        sizes = [20, 28, 36]
    synth_chars = [ch for ch, info in results.items() if info["status"] == "synthesized"]
    margin = 24
    canvas = Image.new("RGB", (1600, 6000), "white")
    draw = ImageDraw.Draw(canvas)
    label_font = ImageFont.load_default(size=14)
    y = margin

    def label(text):
        nonlocal y
        y += 10
        draw.text((margin, y), text, font=label_font, fill=(90, 90, 90))
        y += 22

    def line(text, font, gap=14, fill=(0, 0, 0)):
        nonlocal y
        draw.text((margin, y), text, font=font, fill=fill)
        bbox = draw.textbbox((margin, y), text, font=font)
        y = bbox[3] + gap

    label(f"Font proof: {Path(out_path).name}")
    for size in sizes:
        label(f"{Path(out_path).name} @ {size}px")
        font = ImageFont.truetype(str(out_path), size)
        line(SAMPLE_TEXT, font, gap=10)
        line("".join(chars), font, gap=18)

    if synth_chars and synth_source:
        weight_note = f", wght={int(synth_weight)}" if synth_weight is not None else ""
        label(f"Synthesized glyphs: output font vs reference source{weight_note}")
        out_fonts = [(size, ImageFont.truetype(str(out_path), size)) for size in sizes]
        ref_size = sizes[-1]
        ref_font = ImageFont.truetype(str(synth_source), ref_size)
        axes = _pixel_source_variation(Path(synth_source), synth_weight)
        if axes is not None:
            try:
                ref_font.set_variation_by_axes(axes)
            except Exception:
                pass
        columns = [(f"out {size}px", font) for size, font in out_fonts] + [(f"ref {ref_size}px", ref_font)]
        column_width = 150
        for index, (caption, _) in enumerate(columns):
            draw.text((margin + index * column_width, y), caption, font=label_font, fill=(90, 90, 90))
        y += 22
        for ch in synth_chars:
            x = margin
            row_bottom = y
            for _, font in columns:
                draw.text((x, y), ch, font=font, fill=(0, 0, 0))
                bbox = draw.textbbox((x, y), ch, font=font)
                row_bottom = max(row_bottom, bbox[3])
                x += column_width
            y = row_bottom + 12

    canvas = canvas.crop((0, 0, 1600, min(6000, y + margin)))
    proof_path.parent.mkdir(parents=True, exist_ok=True)
    canvas.save(str(proof_path))


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="Ren'Py 字体补字（合并 + 像素合成）")
    parser.add_argument("--target", required=True, help="目标字体（ttf）")
    parser.add_argument("--source", nargs="+", required=True, help="来源字体，按优先级排列")
    parser.add_argument("--chars", required=True, help="缺字清单文件或直接字符串")
    parser.add_argument("--out", required=True, help="输出字体路径")
    parser.add_argument("--pixel-grid", type=int, default=None, help="像素合成栅格（如 12），留空则只做常规合并")
    parser.add_argument("--synth-source", default=None, help="像素合成的参考字体（默认第一个 --source）")
    parser.add_argument("--threshold", type=float, default=0.35, help="像素合成覆盖率阈值（默认 0.35；0.45 以上会丢笔画）")
    parser.add_argument("--synth-weight", type=float, default=200.0, help="合成参考字体的 wght 轴（默认 200，配合 --threshold 0.35 实测 12px 最清晰）")
    parser.add_argument("--source-weight", type=float, default=None, help="可变来源字体复制时固定的 wght（默认取目标字体 OS/2.usWeightClass）")
    parser.add_argument("--bitmap-json", default=None,
                        help="部件拼装点阵 JSON（glyphs: {字: [[0/1 × grid]]}）；命中 --chars 的字符直接用点阵写字形")
    parser.add_argument("--bitmap-chars", default=None,
                        help="使用点阵的字符集（默认 JSON 内全部）")
    parser.add_argument("--proof", default=None, help="渲染样张 PNG 路径")
    parser.add_argument("--report", default=None, help="输出 JSON 报告路径")
    args = parser.parse_args(argv)

    target_path = Path(args.target)
    out_path = Path(args.out)
    if not target_path.is_file():
        print(f"[supplement] 错误：目标字体不存在: {target_path}", file=sys.stderr)
        return 1
    chars = parse_chars(args.chars)
    if not chars:
        print("[supplement] 错误：--chars 为空", file=sys.stderr)
        return 1
    source_paths = [Path(p) for p in args.source]
    for path in source_paths:
        if not path.is_file():
            print(f"[supplement] 错误：来源字体不存在: {path}", file=sys.stderr)
            return 1
    synth_path = Path(args.synth_source) if args.synth_source else source_paths[0]
    if not synth_path.is_file():
        print(f"[supplement] 错误：合成来源字体不存在: {synth_path}", file=sys.stderr)
        return 1

    bitmap_glyphs = {}
    bitmap_grid = None
    if args.bitmap_json:
        bj_path = Path(args.bitmap_json)
        if not bj_path.is_file():
            print(f"[supplement] 错误：点阵 JSON 不存在: {bj_path}", file=sys.stderr)
            return 1
        bj = json.loads(bj_path.read_text(encoding="utf-8"))
        m = re.match(r"\s*(\d+)\s*[x×]\s*(\d+)", str(bj.get("grid", "")))
        bitmap_grid = int(m.group(1)) if m else args.pixel_grid
        if not bitmap_grid:
            print("[supplement] 错误：点阵 JSON 未给出栅格（grid 字段或 --pixel-grid）", file=sys.stderr)
            return 1
        if args.pixel_grid is None:
            args.pixel_grid = bitmap_grid
        elif args.pixel_grid != bitmap_grid:
            print(f"[supplement] 错误：--pixel-grid={args.pixel_grid} 与点阵栅格 {bitmap_grid} 不一致", file=sys.stderr)
            return 1
        wanted = parse_chars(args.bitmap_chars) if args.bitmap_chars else list(chars)
        glyph_table = bj.get("glyphs") or {}
        for ch in wanted:
            if ch in glyph_table:
                bitmap_glyphs[ch] = glyph_table[ch]
            else:
                print(f"[supplement] 警告：点阵 JSON 中没有 {ch!r}，将走常规/光栅路径", file=sys.stderr)

    target = TTFont(str(target_path))
    if "glyf" not in target:
        print("[supplement] 错误：目标字体不是 TrueType glyf 轮廓，暂不支持", file=sys.stderr)
        return 1
    target_keys = font_cmap_keys(target)
    initial_order = list(target.getGlyphOrder())
    results = {}
    unresolved = []

    target_weight = target["OS/2"].usWeightClass if "OS/2" in target else None
    sources = []
    for path in source_paths:
        source_font = prepare_source(path, target_weight, args.source_weight)
        sources.append((path, source_font))
    source_cmaps = [(path, font, font.getBestCmap() or {}) for path, font in sources]
    synth_cmap = {}
    if args.pixel_grid:
        synth_font = TTFont(str(synth_path), lazy=True)
        synth_cmap = synth_font.getBestCmap() or {}
        synth_font.close()

    # 目标字体像素几何（合成模式）
    metrics = {}
    if args.pixel_grid:
        if args.pixel_grid < 8 or args.pixel_grid > MAX_GRID:
            print(f"[supplement] 错误：--pixel-grid 应在 8..{MAX_GRID}", file=sys.stderr)
            return 1
        try:
            metrics = derive_pixel_geometry(target, args.pixel_grid)
        except ValueError as exc:
            print(f"[supplement] 错误：{exc}", file=sys.stderr)
            return 1
        if not metrics["coordinate_aligned"]:
            print(
                f"[supplement] 警告：仅 {metrics['coordinate_aligned_glyphs']}/"
                f"{metrics['sampled_cjk_glyphs']} 个 CJK 字形坐标对齐到 {metrics['cell']} 单位方块",
                file=sys.stderr,
            )

    for ch in chars:
        cp = ord(ch)
        if ch in bitmap_glyphs:
            try:
                results[ch] = synthesize_from_bitmap(
                    target, ch, bitmap_glyphs[ch], args.pixel_grid, metrics,
                    str(Path(args.bitmap_json)),
                )
                target_keys.add(cp)
            except Exception as exc:  # noqa: BLE001
                print(f"[supplement] 警告：点阵写入 {ch!r} 失败: {exc}", file=sys.stderr)
                unresolved.append(ch)
            continue
        if cp in target_keys:
            results[ch] = {"status": "present", "glyph": target.getBestCmap()[cp]}
            continue
        merged = False
        for path, source, cmap in source_cmaps:
            if cp in cmap:
                try:
                    info = copy_glyph(target, source, cp)
                    info["source"] = str(path)
                    info["source_weight"] = getattr(source, "_pinned_weight", None)
                    results[ch] = info
                    target_keys.add(cp)
                    merged = True
                    break
                except Exception as exc:  # noqa: BLE001
                    print(f"[supplement] 警告：从 {path.name} 复制 {ch!r} 失败: {exc}", file=sys.stderr)
        if merged:
            continue
        if args.pixel_grid and cp in synth_cmap:
            try:
                results[ch] = synthesize_glyph(
                    target, ch, synth_path, args.pixel_grid, args.threshold,
                    args.synth_weight, metrics,
                )
                target_keys.add(cp)
            except Exception as exc:  # noqa: BLE001
                print(f"[supplement] 警告：合成 {ch!r} 失败: {exc}", file=sys.stderr)
                unresolved.append(ch)
        else:
            unresolved.append(ch)

    for _, font in sources:
        font.close()

    out_path.parent.mkdir(parents=True, exist_ok=True)
    target.save(str(out_path))
    target.close()

    # ---- 写后自检 ----
    check = verify_output(target_path, out_path, chars, results, initial_order)
    merged_count = sum(1 for r in results.values() if r["status"] == "merged")
    synth_count = sum(1 for r in results.values() if r["status"] == "synthesized")
    composed_count = sum(1 for r in results.values() if r["status"] == "composed")
    print(f"[supplement] 写出 {out_path}（合并 {merged_count}，光栅合成 {synth_count}，"
          f"部件拼装 {composed_count}，未解决 {len(unresolved)}）")
    if check["errors"]:
        for error in check["errors"]:
            print(f"[supplement] 自检失败：{error}", file=sys.stderr)

    if args.report:
        report = {
            "schema": "font-supplement/1",
            "target": str(target_path),
            "out": str(out_path),
            "pixel_grid": args.pixel_grid,
            "pixel_geometry": metrics if args.pixel_grid else None,
            "threshold": args.threshold,
            "synth_weight": args.synth_weight,
            "target_weight_class": target_weight,
            "source_weights": {str(path): getattr(font, "_pinned_weight", None) for path, font in sources},
            "chars": "".join(chars),
            "bitmap_json": str(Path(args.bitmap_json)) if args.bitmap_json else None,
            "bitmap_chars": "".join(sorted(bitmap_glyphs)),
            "composed": composed_count,
            "results": results,
            "unresolved": "".join(unresolved),
            "checks": check,
        }
        report_path = Path(args.report)
        report_path.parent.mkdir(parents=True, exist_ok=True)
        report_path.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    if check["errors"]:
        return 1
    if unresolved:
        print(f"[supplement] 未能补齐：{''.join(unresolved)}", file=sys.stderr)
        return 2
    if args.proof:
        render_proof(
            out_path, chars, results, args.pixel_grid,
            synth_path if args.pixel_grid else None, args.synth_weight, Path(args.proof),
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
