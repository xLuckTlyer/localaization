#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Ren'Py 字体用字覆盖闸门（font coverage gate）。

扫描 game-root 下全部 ``.rpy`` 脚本，抽取游戏内可能显示的字符，逐一与给定
字体的 cmap 比对，输出每个字体的缺字清单（JSON + 中文 Markdown 报告）。

设计取向（v1，保守优先）：
    * 不做注释 / 逻辑行过滤，脚本里出现的所有目标字符都计入。这样宁可在
      注释里多算几十个用不到的字符，也不漏掉运行时动态拼接出来的文本
      （例如 ``"已解锁 " + str(n) + " 件物品"`` 这类碎片拼接）。
    * 只统计"中文可见字符"集合：CJK 表意文字、CJK 标点、全角字符，以及
      中文排版常用的破折号/引号/省略号/间隔号。ASCII 与其余符号不纳入。

用法示例::

    python tools/font_coverage_gate.py \
        --game-root "path/to/patch/game" \
        --font "path/to/munro.ttf" "path/to/tl/chinese/SourceHanSansLite.ttf" \
        --report reports/gate.json --md reports/gate.md \
        --fail-on-gap

退出码：
    0  无缺口（或未指定 --fail-on-gap）
    1  存在缺口且指定了 --fail-on-gap
    2  参数 / 读取错误
"""

from __future__ import annotations

import argparse
import datetime as _dt
import hashlib
import json
import os
import sys
from pathlib import Path

#: 逐字判定的码点区间（闭区间）。
CHAR_RANGES = (
    (0x3400, 0x9FFF),   # CJK 扩展 A + 基本区
    (0xF900, 0xFAFF),   # CJK 兼容表意文字
    (0x3000, 0x303F),   # CJK 标点（、。《》「」等）
    (0xFF00, 0xFF9F),   # 全角 ASCII / 全角标点
)

#: 区间之外仍需纳入的中文排版符号。
EXTRA_CHARS = "—‘’“”…·"

#: 每个缺字最多列出的出现文件数。
MAX_EXAMPLES = 3


def _cp_in_charset(cp: int) -> bool:
    """判断码点是否属于本闸门统计的字符集。"""
    if 0xD800 <= cp <= 0xDFFF:  # 代理区，UTF-8 解码后不会出现
        return False
    if chr(cp) in EXTRA_CHARS:
        return True
    for lo, hi in CHAR_RANGES:
        if lo <= cp <= hi:
            return True
    return False


def iter_rpy_files(game_root: Path):
    """稳定顺序遍历 game-root 下的 .rpy 文件。"""
    for path in sorted(game_root.rglob("*.rpy")):
        if path.is_file():
            yield path


def scan_game_root(game_root: Path):
    """扫描全部 .rpy，返回 (码点 -> 出现文件相对路径集合, 文件数)。

    以 ``utf-8-sig`` 读取（Ren'Py 脚本通常带 BOM）；解码失败直接抛出，
    避免静默漏字。
    """
    occurrences: dict[int, list[str]] = {}
    files = 0
    for path in iter_rpy_files(game_root):
        files += 1
        rel = path.relative_to(game_root).as_posix()
        text = path.read_text(encoding="utf-8-sig")
        for ch in text:
            cp = ord(ch)
            if not _cp_in_charset(cp):
                continue
            bucket = occurrences.setdefault(cp, [])
            if rel not in bucket:
                bucket.append(rel)
    return occurrences, files


def load_unicode_cmap(font_path: Path):
    """读取字体全部 Unicode cmap 子表的并集，返回 (集合, 元信息字典)。

    并集而非"最佳 cmap"：宁可认为字体覆盖了某个字符，也不要漏报。
    """
    from fontTools.ttLib import TTFont

    font = TTFont(str(font_path), lazy=True)
    covered: set[int] = set()
    subtables = 0
    try:
        for table in font["cmap"].tables:
            if not (table.isUnicode() or (table.platformID == 3 and table.platEncID in (1, 10))):
                continue
            subtables += 1
            covered.update(table.cmap.keys())
        best_size = len(font.getBestCmap() or {})
        upm = font["head"].unitsPerEm if "head" in font else None
        num_glyphs = font["maxp"].numGlyphs if "maxp" in font else None
    finally:
        font.close()
    meta = {
        "cmap_union": len(covered),
        "cmap_best": best_size,
        "unicode_subtables": subtables,
        "units_per_em": upm,
        "num_glyphs": num_glyphs,
    }
    return covered, meta


def sha256_of(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def build_report(game_root: Path, font_paths, occurrences: dict[int, list[str]], file_count: int):
    """生成报告数据结构。"""
    all_cps = sorted(occurrences)
    fonts = []
    total_missing = 0
    for raw in font_paths:
        font_path = Path(raw).resolve()
        if not font_path.is_file():
            raise FileNotFoundError(f"字体不存在: {font_path}")
        covered, meta = load_unicode_cmap(font_path)
        missing_cps = [cp for cp in all_cps if cp not in covered]
        missing = []
        for cp in missing_cps:
            files = occurrences[cp]
            missing.append(
                {
                    "char": chr(cp),
                    "codepoint": f"U+{cp:04X}",
                    "files": files[:MAX_EXAMPLES],
                    "file_count": len(files),
                }
            )
        total_missing += len(missing_cps)
        fonts.append(
            {
                "path": str(font_path),
                "name": font_path.name,
                "sha256": sha256_of(font_path),
                "size_bytes": font_path.stat().st_size,
                **meta,
                "missing_count": len(missing_cps),
                "missing": "".join(chr(cp) for cp in missing_cps),
                "missing_detail": missing,
            }
        )
    report = {
        "schema": "font-coverage-gate/1",
        "generated_at": _dt.datetime.now().astimezone().isoformat(timespec="seconds"),
        "game_root": str(game_root.resolve()),
        "rpy_files": file_count,
        "charset": {
            "total_codepoints": len(all_cps),
            "ranges": [f"U+{lo:04X}-U+{hi:04X}" for lo, hi in CHAR_RANGES],
            "extra_chars": EXTRA_CHARS,
            "filtering": "v1 不过滤注释/逻辑行，全部 .rpy 文本全量统计",
        },
        "fonts": fonts,
        "total_missing": total_missing,
        "ok": total_missing == 0,
    }
    return report


def render_markdown(report: dict) -> str:
    """把报告渲染成中文 Markdown。"""
    lines = []
    lines.append("# 字体用字覆盖闸门报告")
    lines.append("")
    lines.append(f"- 生成时间：{report['generated_at']}")
    lines.append(f"- 扫描目录：`{report['game_root']}`")
    lines.append(f"- `.rpy` 文件数：{report['rpy_files']}")
    lines.append(
        f"- 统计字符集：共 {report['charset']['total_codepoints']} 个码点（区间 "
        + "、".join(report["charset"]["ranges"])
        + f"，外加 `{report['charset']['extra_chars']}`）"
    )
    lines.append(f"- 扫描策略：{report['charset']['filtering']}")
    lines.append("")
    lines.append("## 总览")
    lines.append("")
    lines.append("| 字体 | cmap 码点 | 缺字数 | 结论 |")
    lines.append("|---|---:|---:|---|")
    for font in report["fonts"]:
        verdict = "✅ 零缺口" if font["missing_count"] == 0 else "❌ 有缺口"
        lines.append(
            f"| `{font['name']}` | {font['cmap_union']:,} | {font['missing_count']} | {verdict} |"
        )
    lines.append("")
    lines.append(f"合计缺口：**{report['total_missing']}** 处（按字体分别累计）。")
    lines.append("")
    for font in report["fonts"]:
        lines.append(f"## `{font['name']}`")
        lines.append("")
        lines.append(f"- 路径：`{font['path']}`")
        lines.append(f"- SHA256：`{font['sha256']}`")
        lines.append(
            f"- 大小：{font['size_bytes']:,} 字节；UPM={font['units_per_em']}；"
            f"glyph 数={font['num_glyphs']}；cmap 并集={font['cmap_union']:,}"
        )
        if not font["missing_detail"]:
            lines.append("- 缺字：无")
            lines.append("")
            continue
        lines.append(f"- 缺字（{font['missing_count']}）：`{font['missing']}`")
        lines.append("")
        lines.append("| 字 | 码点 | 出现文件（最多 3 例） | 文件数 |")
        lines.append("|---|---|---|---:|")
        for item in font["missing_detail"]:
            files = "<br>".join(f"`{f}`" for f in item["files"])
            lines.append(
                f"| {item['char']} | {item['codepoint']} | {files} | {item['file_count']} |"
            )
        lines.append("")
    return "\n".join(lines).rstrip() + "\n"


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(
        description="扫描 Ren'Py .rpy 的全部用字，检查指定字体 cmap 覆盖情况。"
    )
    parser.add_argument("--game-root", required=True, help="游戏的 game/ 目录（递归扫描 .rpy）")
    parser.add_argument(
        "--font", nargs="+", required=True, action="extend",
        help="一个或多个字体文件路径（ttf/otf）",
    )
    parser.add_argument("--report", default=None, help="输出 JSON 报告路径（可选）")
    parser.add_argument("--md", default=None, help="输出中文 Markdown 报告路径（可选）")
    parser.add_argument(
        "--fail-on-gap", action="store_true",
        help="任一字体存在缺字时以退出码 1 结束（用于 CI/打包闸门）",
    )
    args = parser.parse_args(argv)

    game_root = Path(args.game_root)
    if not game_root.is_dir():
        print(f"[gate] 错误：game-root 不是目录: {game_root}", file=sys.stderr)
        return 2
    try:
        occurrences, file_count = scan_game_root(game_root)
        report = build_report(game_root, args.font, occurrences, file_count)
    except Exception as exc:  # noqa: BLE001 - CLI 需要给出明确错误并返回 2
        print(f"[gate] 错误：{exc}", file=sys.stderr)
        return 2

    if args.report:
        out = Path(args.report)
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    if args.md:
        out = Path(args.md)
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(render_markdown(report), encoding="utf-8")

    print(
        f"[gate] 扫描 {report['rpy_files']} 个 .rpy，统计 {report['charset']['total_codepoints']} 个码点"
    )
    for font in report["fonts"]:
        tail = "" if font["missing_count"] == 0 else f"  缺字: {font['missing']}"
        print(f"[gate] {font['name']}: 缺 {font['missing_count']}{tail}")
    print(f"[gate] 合计缺口 {report['total_missing']}，ok={report['ok']}")

    if args.fail_on_gap and not report["ok"]:
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
