#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""build_font_gallery.py -- 跨引擎字体实机对照画廊生成器与硬门禁（纯标准库、零第三方依赖）。

设计目标：
- 把原版游戏实景多界面同分辨率截图打包为单文件离线交互 HTML（`file://` 直接打开，零外网依赖），
  支持单图清晰放大、双图并排、叠图拉帘，以及 `Space`/`0` 与原版原文零位移瞬切对比。
- 硬门禁（任一触发即打印明确中文错误到 stderr、不写出 HTML、退出码 `2`）：
  1. 必须有且仅有 1 个原版原文基准方案（`is_baseline=True`），且至少 1 个候选方案；输出时基准强制排首位 `[0]`；
  2. 每个场景下所有方案图片均须存在且为合法 PNG / JPEG / WEBP（纯标准库校验二进制头与像素尺寸）；
  3. 同一场景内全部方案的 `(width, height)` 像素尺寸必须完全一致（防错位裁切），且宽度 `>= min_width`（默认 `640`，防塞缩略图）；
  4. 传入 `--metrics-json`（`audit_font_metrics.py --out-json` 产物）时，若任意候选存在硬伤
     （`corpus_missing_count > 0` 或 `winding_audit.issue_count > 0`）且未传 `--allow-hard-defects`，
     直接退出码 `2` 阻断；全部软告警与许可/RFN 提示必打到终端摘要并硬渲染到 HTML 顶部不可默认折叠告警区；
  5. 传入 `baseline_style`（`spec.baseline_style` 或 `--baseline-style`）锚定原版字族时，每个非基准候选方案均须提供
     非空 `match_reason`（说明同字族贴近依据或花体简化例外原因），缺失即退出码 `2` 阻断，通过后显式呈现于画廊顶部与对照区。
- 原则：视觉与字体最终拍板权归用户；本工具交付合规实机对照画廊与体检透传，不代替用户定稿。

用法示例：
    # 方式一：目录模式（子目录名即方案，自动识别 00_ 前缀为原版原文基准，或用 --baseline 指定）
    python build_font_gallery.py \
        --from-dir path/to/shots \
        --metrics-json path/to/metrics_report.json \
        --out path/to/font_gallery.html

    # 方式二：显式 JSON 清单模式
    python build_font_gallery.py \
        --spec path/to/gallery_spec.json \
        --metrics-json path/to/metrics_report.json \
        --out path/to/font_gallery.html
"""

from __future__ import annotations

import argparse
import base64
import html
import json
import os
import re
import shutil
import struct
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from urllib.parse import quote

GATE_EXIT_CODE = 2
DEFAULT_MIN_WIDTH = 640
SUPPORTED_IMAGE_EXTS = (".png", ".jpg", ".jpeg", ".webp")

_JPEG_SOF_MARKERS = frozenset({
    0xC0, 0xC1, 0xC2, 0xC3,
    0xC5, 0xC6, 0xC7,
    0xC9, 0xCA, 0xCB,
    0xCD, 0xCE, 0xCF,
})
_JPEG_STANDALONE_MARKERS = frozenset({0x01, 0xD0, 0xD1, 0xD2, 0xD3, 0xD4, 0xD5, 0xD6, 0xD7, 0xD8, 0xD9})
_LICENSE_WARN_HINTS = frozenset({"missing_license_field", "check_proprietary", "unknown_check_manually"})


@dataclass
class SceneSpec:
    id: str
    label: str
    note: str = ""
    width: int = 0
    height: int = 0
    crop: tuple[int, int, int, int] | None = None


@dataclass
class VariantSpec:
    id: str
    label: str
    is_baseline: bool = False
    note: str = ""
    match_reason: str = ""


@dataclass
class ImageInfo:
    path: Path
    fmt: str
    width: int
    height: int


@dataclass
class GallerySpec:
    title: str
    scenes: list[SceneSpec]
    variants: list[VariantSpec]
    images: dict[str, dict[str, Path]]  # scene_id -> variant_id -> resolved path
    subtitle: str = ""
    recommended: str = ""
    baseline_style: str = ""


@dataclass
class MetricsItem:
    label: str
    kind: str
    message: str


@dataclass
class LicenseNotice:
    label: str
    hint: str
    note: str
    is_warning: bool = False


@dataclass
class MetricsSummary:
    sources: list[str] = field(default_factory=list)
    candidate_count: int = 0
    hard_defects: list[MetricsItem] = field(default_factory=list)
    warnings: list[MetricsItem] = field(default_factory=list)
    license_notices: list[LicenseNotice] = field(default_factory=list)


def _ensure_utf8_stdio() -> None:
    for stream in (sys.stdout, sys.stderr):
        reconf = getattr(stream, "reconfigure", None)
        if callable(reconf):
            try:
                reconf(encoding="utf-8", errors="replace")
            except Exception:
                pass


def probe_image_header(path: Path) -> tuple[str, int, int]:
    """纯标准库解析 PNG / JPEG / WEBP 二进制头，返回 `(fmt, width, height)`。"""
    if not path.is_file():
        raise ValueError(f"图片文件不存在: {path}")
    data = path.read_bytes()
    if len(data) < 12:
        raise ValueError(f"图片文件过短或已损坏（仅 {len(data)} 字节）: {path.name}")

    # 1. PNG
    if data[:8] == b"\x89PNG\r\n\x1a\n":
        if len(data) < 33:
            raise ValueError(f"PNG 头部截断: {path.name}")
        ihdr_len = struct.unpack(">I", data[8:12])[0]
        if ihdr_len != 13 or data[12:16] != b"IHDR":
            raise ValueError(f"PNG 缺少合法 IHDR 块: {path.name}")
        width, height = struct.unpack(">II", data[16:24])
        if width <= 0 or height <= 0:
            raise ValueError(f"PNG 尺寸非法 ({width}x{height}): {path.name}")
        return "png", width, height

    # 2. JPEG
    if data[:2] == b"\xff\xd8":
        pos = 2
        n = len(data)
        while pos < n:
            while pos < n and data[pos] == 0xFF:
                pos += 1
            if pos >= n:
                break
            marker = data[pos]
            pos += 1
            if marker == 0xD9 or marker == 0xDA:  # EOI or SOS before SOF
                break
            if marker in _JPEG_STANDALONE_MARKERS:
                continue
            if pos + 2 > n:
                raise ValueError(f"JPEG 段长度截断: {path.name}")
            seg_len = struct.unpack(">H", data[pos:pos + 2])[0]
            if seg_len < 2 or pos + seg_len > n:
                raise ValueError(f"JPEG 段长度越界 (marker=0x{marker:02X}, len={seg_len}): {path.name}")
            if marker in _JPEG_SOF_MARKERS:
                if seg_len < 7:
                    raise ValueError(f"JPEG SOF 段过短: {path.name}")
                height, width = struct.unpack(">HH", data[pos + 3:pos + 7])
                if width <= 0 or height <= 0:
                    raise ValueError(f"JPEG 尺寸非法 ({width}x{height}): {path.name}")
                return "jpeg", width, height
            pos += seg_len
        raise ValueError(f"JPEG 中未找到合法 SOF 帧头: {path.name}")

    # 3. WEBP (RIFF....WEBP + VP8 / VP8L / VP8X)
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        if len(data) < 20:
            raise ValueError(f"WEBP 头部截断: {path.name}")
        chunk_id = data[12:16]
        if chunk_id == b"VP8 ":
            if len(data) < 30:
                raise ValueError(f"WEBP(VP8) 头部截断: {path.name}")
            if data[23:26] != b"\x9d\x01\x2a":
                raise ValueError(f"WEBP(VP8) 缺少关键帧起始码: {path.name}")
            raw_w, raw_h = struct.unpack("<HH", data[26:30])
            width = raw_w & 0x3FFF
            height = raw_h & 0x3FFF
        elif chunk_id == b"VP8L":
            if len(data) < 25:
                raise ValueError(f"WEBP(VP8L) 头部截断: {path.name}")
            if data[20] != 0x2F:
                raise ValueError(f"WEBP(VP8L) 缺少无损签名 0x2F: {path.name}")
            bits = struct.unpack("<I", data[21:25])[0]
            width = (bits & 0x3FFF) + 1
            height = ((bits >> 14) & 0x3FFF) + 1
        elif chunk_id == b"VP8X":
            if len(data) < 30:
                raise ValueError(f"WEBP(VP8X) 头部截断: {path.name}")
            width = int.from_bytes(data[24:27], "little") + 1
            height = int.from_bytes(data[27:30], "little") + 1
        else:
            raise ValueError(f"WEBP 未知首块标识 {chunk_id!r}: {path.name}")
        if width <= 0 or height <= 0:
            raise ValueError(f"WEBP 尺寸非法 ({width}x{height}): {path.name}")
        return "webp", width, height

    raise ValueError(f"不支持或非法的图片格式（仅支持 PNG/JPEG/WEBP）: {path.name}")


def load_spec_json(
    spec_path: Path,
    *,
    baseline_override: str | None = None,
    title_override: str | None = None,
    baseline_style_override: str | None = None,
) -> tuple[GallerySpec | None, list[str]]:
    errors: list[str] = []
    if not spec_path.is_file():
        return None, [f"清单文件不存在: {spec_path}"]
    try:
        raw = json.loads(spec_path.read_text(encoding="utf-8-sig"))
    except Exception as exc:
        return None, [f"清单 JSON 解析失败 ({spec_path}): {exc}"]
    if not isinstance(raw, dict):
        return None, [f"清单根对象必须是 JSON dict: {spec_path}"]

    base_dir = spec_path.resolve().parent
    title = (title_override or str(raw.get("title") or "").strip() or spec_path.stem)
    subtitle = str(raw.get("subtitle") or "").strip()
    recommended = str(raw.get("recommended") or "").strip()
    baseline_style = (
        baseline_style_override.strip()
        if baseline_style_override is not None
        else str(raw.get("baseline_style") or "").strip()
    )

    raw_scenes = raw.get("scenes")
    if not isinstance(raw_scenes, list) or not raw_scenes:
        errors.append("清单缺少非空 `scenes` 列表")
        raw_scenes = []

    scenes: list[SceneSpec] = []
    seen_scenes: set[str] = set()
    for idx, item in enumerate(raw_scenes):
        if not isinstance(item, dict) or not str(item.get("id") or "").strip():
            errors.append(f"`scenes[{idx}]` 缺少合法 `id`")
            continue
        sid = str(item["id"]).strip()
        if sid in seen_scenes:
            errors.append(f"`scenes` 中存在重复场景 id: {sid}")
            continue
        seen_scenes.add(sid)
        crop_box: tuple[int, int, int, int] | None = None
        if "crop" in item and item["crop"] is not None:
            raw_crop = item["crop"]
            if (
                not isinstance(raw_crop, list)
                or len(raw_crop) != 4
                or not all(isinstance(v, int) and not isinstance(v, bool) for v in raw_crop)
            ):
                errors.append(f"`scenes[{idx}]` (`{sid}`) 的 `crop` 必须是 4 个整数 `[x0, y0, x1, y1]`")
            else:
                crop_box = (raw_crop[0], raw_crop[1], raw_crop[2], raw_crop[3])
        scenes.append(SceneSpec(
            id=sid,
            label=str(item.get("label") or sid).strip(),
            note=str(item.get("note") or "").strip(),
            crop=crop_box,
        ))

    raw_variants = raw.get("variants")
    if not isinstance(raw_variants, list) or not raw_variants:
        errors.append("清单缺少非空 `variants` 列表")
        raw_variants = []

    variants: list[VariantSpec] = []
    seen_variants: set[str] = set()
    for idx, item in enumerate(raw_variants):
        if not isinstance(item, dict) or not str(item.get("id") or "").strip():
            errors.append(f"`variants[{idx}]` 缺少合法 `id`")
            continue
        vid = str(item["id"]).strip()
        if vid in seen_variants:
            errors.append(f"`variants` 中存在重复方案 id: {vid}")
            continue
        seen_variants.add(vid)
        is_base = bool(item.get("is_baseline", False))
        variants.append(VariantSpec(
            id=vid,
            label=str(item.get("label") or vid).strip(),
            is_baseline=is_base,
            note=str(item.get("note") or "").strip(),
            match_reason=str(item.get("match_reason") or "").strip(),
        ))

    if baseline_override is not None:
        if baseline_override not in seen_variants:
            errors.append(f"`--baseline` 指定的方案不存在于 variants 中: {baseline_override}")
        else:
            for v in variants:
                v.is_baseline = (v.id == baseline_override)

    raw_images = raw.get("images")
    if not isinstance(raw_images, dict):
        errors.append("清单缺少 `images` 映射对象（`{scene_id: {variant_id: path}}`）")
        raw_images = {}

    images: dict[str, dict[str, Path]] = {}
    for s in scenes:
        scene_map = raw_images.get(s.id)
        if not isinstance(scene_map, dict):
            errors.append(f"`images` 中缺少场景 `{s.id}` 的图片映射")
            images[s.id] = {}
            continue
        resolved_map: dict[str, Path] = {}
        for v in variants:
            p_raw = scene_map.get(v.id)
            if not isinstance(p_raw, str) or not p_raw.strip():
                errors.append(f"场景 `{s.id}` 缺少方案 `{v.id}` 的图片路径")
                continue
            p = Path(p_raw.strip())
            if not p.is_absolute():
                p = (base_dir / p).resolve()
            resolved_map[v.id] = p
        images[s.id] = resolved_map

    if errors:
        return None, errors
    return GallerySpec(
        title=title,
        scenes=scenes,
        variants=variants,
        images=images,
        subtitle=subtitle,
        recommended=recommended,
        baseline_style=baseline_style,
    ), []


def load_from_directory(
    root_dir: Path,
    *,
    baseline_override: str | None = None,
    title_override: str | None = None,
    baseline_style_override: str | None = None,
) -> tuple[GallerySpec | None, list[str]]:
    errors: list[str] = []
    if not root_dir.is_dir():
        return None, [f"截图目录不存在或不是目录: {root_dir}"]

    subdirs = sorted(
        (p for p in root_dir.iterdir() if p.is_dir() and not p.name.startswith(".") and p.name != "__pycache__"),
        key=lambda p: p.name.lower(),
    )
    if not subdirs:
        return None, [f"目录 `{root_dir}` 下未找到任何方案子目录（期望 `<dir>/<variant_id>/<scene>.png`）"]

    dir_names = [d.name for d in subdirs]
    baseline_id: str | None = None
    if baseline_override is not None:
        if baseline_override not in dir_names:
            errors.append(f"`--baseline` 指定的目录 `{baseline_override}` 不存在（现有方案：{', '.join(dir_names)}）")
        else:
            baseline_id = baseline_override
    else:
        auto_bases = [name for name in dir_names if name.lower().startswith("00_")]
        if len(auto_bases) == 0:
            errors.append(
                f"未找到原版原文基准方案：请使用 `00_` 前缀命名原版基准子目录，或通过 `--baseline <variant_id>` 显式指定"
                f"（现有方案：{', '.join(dir_names)}）"
            )
        elif len(auto_bases) > 1:
            errors.append(f"发现多个 `00_` 前缀基准目录（{', '.join(auto_bases)}）：必须有且仅有 1 个原版原文基准，或用 `--baseline` 指定")
        else:
            baseline_id = auto_bases[0]

    variants = [
        VariantSpec(id=d.name, label=d.name, is_baseline=(d.name == baseline_id))
        for d in subdirs
    ]

    per_variant_scenes: dict[str, dict[str, Path]] = {}
    all_scene_ids: set[str] = set()
    for d in subdirs:
        scene_files: dict[str, Path] = {}
        for f in sorted(d.iterdir(), key=lambda p: p.name.lower()):
            if not f.is_file():
                continue
            if f.suffix.lower() not in SUPPORTED_IMAGE_EXTS:
                continue
            sid = f.stem
            if sid in scene_files:
                errors.append(f"方案 `{d.name}` 下存在同名不同后缀的场景文件: `{scene_files[sid].name}` 与 `{f.name}`")
                continue
            scene_files[sid] = f.resolve()
            all_scene_ids.add(sid)
        per_variant_scenes[d.name] = scene_files

    if not all_scene_ids:
        errors.append(f"在 `{root_dir}` 的方案子目录中未发现任何受支持的图片文件（{', '.join(SUPPORTED_IMAGE_EXTS)}）")

    ordered_scene_ids = sorted(all_scene_ids, key=lambda s: s.lower())
    scenes = [SceneSpec(id=sid, label=sid) for sid in ordered_scene_ids]
    images: dict[str, dict[str, Path]] = {}
    for sid in ordered_scene_ids:
        images[sid] = {}
        for v in variants:
            img_path = per_variant_scenes[v.id].get(sid)
            if img_path is None:
                errors.append(f"场景 `{sid}` 缺少方案 `{v.id}` 的截图文件")
            else:
                images[sid][v.id] = img_path

    if errors:
        return None, errors
    title = title_override or f"{root_dir.resolve().name} 字体实机对照画廊"
    baseline_style = (baseline_style_override or "").strip()
    return GallerySpec(
        title=title,
        scenes=scenes,
        variants=variants,
        images=images,
        baseline_style=baseline_style,
    ), []


def parse_metrics_json_files(paths: list[Path]) -> tuple[MetricsSummary | None, list[str]]:
    errors: list[str] = []
    summary = MetricsSummary()

    for path in paths:
        if not path.is_file():
            errors.append(f"`--metrics-json` 文件不存在: {path}")
            continue
        try:
            data = json.loads(path.read_text(encoding="utf-8-sig"))
        except Exception as exc:
            errors.append(f"`--metrics-json` 解析失败 ({path}): {exc}")
            continue
        if not isinstance(data, dict):
            errors.append(f"`--metrics-json` 根节点必须是 JSON 对象: {path}")
            continue
        candidates = data.get("candidates")
        if not isinstance(candidates, list):
            errors.append(f"`--metrics-json` 缺少 `candidates` 列表（请使用 audit_font_metrics.py --out-json 产物）: {path}")
            continue

        summary.sources.append(path.name)
        for idx, cand in enumerate(candidates):
            if not isinstance(cand, dict):
                continue
            summary.candidate_count += 1
            label = str(cand.get("label") or f"candidate_{idx + 1}")

            # 1. 硬伤检查：corpus_missing_count > 0 与 winding_audit.issue_count > 0
            coverage = cand.get("coverage") if isinstance(cand.get("coverage"), dict) else {}
            corpus_miss = coverage.get("corpus_missing_count")
            if isinstance(corpus_miss, int) and corpus_miss > 0:
                sample = coverage.get("corpus_missing_sample")
                sample_str = " ".join(str(x) for x in sample[:10]) if isinstance(sample, list) and sample else ""
                tail = f"（样例：{sample_str}）" if sample_str else ""
                summary.hard_defects.append(MetricsItem(
                    label=label,
                    kind="corpus_missing",
                    message=f"语料缺字 {corpus_miss} 个{tail}",
                ))

            winding = cand.get("winding_audit") if isinstance(cand.get("winding_audit"), dict) else None
            has_winding_hard = False
            if winding is not None:
                issue_count = winding.get("issue_count")
                if isinstance(issue_count, int) and issue_count > 0:
                    has_winding_hard = True
                    scope = str(winding.get("checked_scope") or "unknown")
                    w_sample = winding.get("sample")
                    chars_preview = ""
                    if isinstance(w_sample, list):
                        chars_preview = "".join(
                            str(item.get("char") or "") for item in w_sample[:12] if isinstance(item, dict)
                        )
                    sample_note = f"，样例：{chars_preview}" if chars_preview else ""
                    summary.hard_defects.append(MetricsItem(
                        label=label,
                        kind="winding_issue",
                        message=(
                            f"TTF 轮廓绕向异常 {issue_count} 字（scope={scope}{sample_note}；"
                            "可能呈实心块或加粗收缩，请先用 calibrate_font.py --fix-winding 处理并复核）"
                        ),
                    ))

            # 2. 软告警：anomalies + comparisons[*].flags + punct_missing
            seen_msgs: set[str] = set()
            anomalies = cand.get("anomalies") if isinstance(cand.get("anomalies"), list) else []
            for raw_anom in anomalies:
                msg = str(raw_anom).strip()
                if not msg:
                    continue
                if has_winding_hard and "轮廓绕向异常" in msg:
                    continue
                if msg not in seen_msgs:
                    seen_msgs.add(msg)
                    summary.warnings.append(MetricsItem(label=label, kind="anomaly", message=msg))

            punct_missing = coverage.get("punct_missing")
            if isinstance(punct_missing, list) and punct_missing:
                pmsg = f"常用中文标点缺失 {len(punct_missing)} 个：{''.join(str(x) for x in punct_missing[:16])}"
                if pmsg not in seen_msgs:
                    seen_msgs.add(pmsg)
                    summary.warnings.append(MetricsItem(label=label, kind="punct_missing", message=pmsg))

            comparisons = cand.get("comparisons") if isinstance(cand.get("comparisons"), dict) else {}
            for ref_label, cmp_obj in comparisons.items():
                if not isinstance(cmp_obj, dict):
                    continue
                flags = cmp_obj.get("flags") if isinstance(cmp_obj.get("flags"), list) else []
                for flag in flags:
                    fmsg = f"对照 {ref_label}：{str(flag).strip()}"
                    if fmsg not in seen_msgs:
                        seen_msgs.add(fmsg)
                        summary.warnings.append(MetricsItem(label=label, kind="comparison_flag", message=fmsg))

            # 3. 许可 / RFN 提示（独立保留，且高风险许可若未在 anomalies 中出现也纳入软告警）
            lic = cand.get("license_hint")
            if isinstance(lic, dict):
                hint = str(lic.get("hint") or "").strip()
                note = str(lic.get("note") or "").strip()
                if hint or note:
                    is_warn = hint in _LICENSE_WARN_HINTS
                    summary.license_notices.append(LicenseNotice(
                        label=label,
                        hint=hint or "unknown",
                        note=note,
                        is_warning=is_warn,
                    ))
                    if is_warn and not any(hint in m for m in seen_msgs):
                        lmsg = f"许可提示({hint})：{note}" if note else f"许可提示({hint})"
                        seen_msgs.add(lmsg)
                        summary.warnings.append(MetricsItem(label=label, kind="license", message=lmsg))

    if errors:
        return None, errors
    return summary, []


def validate_and_probe(
    spec: GallerySpec,
    *,
    min_width: int,
    metrics: MetricsSummary | None,
    allow_hard_defects: bool,
) -> tuple[dict[str, dict[str, ImageInfo]], list[str]]:
    errors: list[str] = []

    if min_width < 1:
        errors.append(f"`--min-width` 必须为正整数，当前值: {min_width}")

    # 门禁 1：必须有且仅有 1 个原版原文基准方案，且至少 1 个候选方案
    baselines = [v for v in spec.variants if v.is_baseline]
    candidates = [v for v in spec.variants if not v.is_baseline]
    if len(baselines) == 0:
        errors.append("缺少原版原文基准方案：必须有且仅有 1 个 `is_baseline=true` 的原版方案")
    elif len(baselines) > 1:
        names = ", ".join(v.id for v in baselines)
        errors.append(f"原版原文基准方案不唯一（共 {len(baselines)} 个：{names}）：必须有且仅有 1 个基准方案")
    if len(candidates) == 0:
        errors.append("缺少候选方案：除原版原文基准外，至少需要 1 个候选方案进行对比")

    if not spec.scenes:
        errors.append("缺少场景：至少需要 1 个实机对照场景")

    # 强制原版原文排首位 `[0]`
    if len(baselines) == 1:
        spec.variants = [baselines[0], *candidates]

    # 门禁 2 & 3：合法 PNG/JPEG/WEBP + 同场景分辨率完全一致 + 宽度 >= min_width
    probed: dict[str, dict[str, ImageInfo]] = {}
    for s in spec.scenes:
        probed[s.id] = {}
        scene_imgs = spec.images.get(s.id, {})
        dims_by_variant: list[tuple[str, int, int]] = []
        for v in spec.variants:
            img_path = scene_imgs.get(v.id)
            if img_path is None:
                errors.append(f"场景 `{s.id}` 缺少方案 `{v.id}` 的图片")
                continue
            try:
                fmt, w, h = probe_image_header(img_path)
            except ValueError as exc:
                errors.append(f"场景 `{s.id}` / 方案 `{v.id}` 图片校验失败：{exc}")
                continue
            if w < min_width:
                errors.append(
                    f"场景 `{s.id}` / 方案 `{v.id}` 图片宽度过小（{w}x{h} < min_width={min_width}，"
                    f"严禁使用低清缩略图：{img_path.name}）"
                )
            probed[s.id][v.id] = ImageInfo(path=img_path, fmt=fmt, width=w, height=h)
            dims_by_variant.append((v.id, w, h))

        if dims_by_variant:
            ref_vid, ref_w, ref_h = dims_by_variant[0]
            mismatches = [
                f"{vid}={w}x{h}"
                for vid, w, h in dims_by_variant[1:]
                if (w, h) != (ref_w, ref_h)
            ]
            if mismatches:
                errors.append(
                    f"场景 `{s.id}` 内各方案分辨率不一致（防错位裁切）：基准 `{ref_vid}` 为 {ref_w}x{ref_h}，"
                    f"冲突方案：{', '.join(mismatches)}"
                )
            else:
                s.width = ref_w
                s.height = ref_h

    # 门禁 4：`--metrics-json` 硬伤拦截
    if metrics is not None and metrics.hard_defects and not allow_hard_defects:
        errors.append(
            f"检测到 {len(metrics.hard_defects)} 项字体体检硬伤（默认阻断，修复后再生成；若确需带缺陷取证可显式加 `--allow-hard-defects`）："
        )
        for item in metrics.hard_defects:
            errors.append(f"  - [{item.label}] {item.message}")

    # 门禁 5：已锚定原版字族（baseline_style 非空）时，所有非基准候选须提供非空 match_reason
    if spec.baseline_style.strip():
        missing_reasons = [v.id for v in candidates if not v.match_reason.strip()]
        if missing_reasons:
            errors.append(
                f"已锚定原版字族（baseline_style=`{spec.baseline_style}`），但以下候选方案缺少 `match_reason`"
                f"（同源字族贴近依据或花体简化例外说明）：{', '.join(missing_reasons)}"
                "（请通过 `--spec` 为每个非基准候选补填非空 `match_reason`）"
            )

    # 门禁 6：裁切框范围校验（0 <= x0 < x1 <= width, 0 <= y0 < y1 <= height）
    for s in spec.scenes:
        if s.crop is None or s.width <= 0 or s.height <= 0:
            continue
        x0, y0, x1, y1 = s.crop
        if not (0 <= x0 < x1 <= s.width and 0 <= y0 < y1 <= s.height):
            errors.append(
                f"场景 `{s.id}` 的裁切框 crop=({x0},{y0},{x1},{y1}) 越界或非法"
                f"（场景尺寸为 {s.width}x{s.height}，须满足 0 <= x0 < x1 <= {s.width} 且 0 <= y0 < y1 <= {s.height}）"
            )

    return probed, errors


def apply_cli_crops(spec: GallerySpec, crop_specs: list[str]) -> list[str]:
    """解析并挂载 `--crop <scene_id=x0,y0,x1,y1>` 到对应场景（覆写 spec 内同名场景 crop）。"""
    errors: list[str] = []
    scene_map = {s.id: s for s in spec.scenes}
    for raw in crop_specs:
        if "=" not in raw:
            errors.append(f"`--crop` 格式非法（期望 `<scene_id>=x0,y0,x1,y1>`）：{raw}")
            continue
        sid, coords_str = raw.split("=", 1)
        sid = sid.strip()
        if sid not in scene_map:
            errors.append(f"`--crop` 指定的场景 `{sid}` 不存在（现有场景：{', '.join(scene_map.keys())}）")
            continue
        parts = [tok.strip() for tok in coords_str.split(",")]
        if len(parts) != 4:
            errors.append(f"`--crop` 场景 `{sid}` 坐标必须为 4 个逗号分隔整数（x0,y0,x1,y1）：{raw}")
            continue
        try:
            x0, y0, x1, y1 = (int(p) for p in parts)
        except ValueError:
            errors.append(f"`--crop` 场景 `{sid}` 坐标包含非整数：{raw}")
            continue
        scene_map[sid].crop = (x0, y0, x1, y1)
    return errors


def _import_pil_image() -> Any:
    """按需局部导入 Pillow（仅在导出手机端 `--crop` 1:1 放大特写时使用，默认模式保持零第三方依赖）。"""
    from PIL import Image  # type: ignore[import-not-found]
    return Image


def _safe_slug(text: str) -> str:
    cleaned = re.sub(r"[^A-Za-z0-9._-]+", "_", text).strip("._-")
    return cleaned or "item"


def _md_cell(text: str) -> str:
    return text.replace("|", "\\|").replace("\r\n", " ").replace("\n", " ").strip()


def _md_alt(text: str) -> str:
    return text.replace("[", "(").replace("]", ")").replace("\r\n", " ").replace("\n", " ").strip()


def _format_md_image_path(img_path: Path, out_md: Path, *, abs_paths: bool) -> str:
    img_abs = img_path.resolve()
    if abs_paths:
        raw_posix = img_abs.as_posix()
    else:
        out_dir = out_md.resolve().parent
        try:
            raw_posix = os.path.relpath(str(img_abs), str(out_dir)).replace("\\", "/")
        except ValueError:
            raw_posix = img_abs.as_posix()
    if any(ch in raw_posix for ch in (" ", "(", ")", "#", "%")):
        return quote(raw_posix, safe="/:.-_~")
    return raw_posix


def export_mobile_markdown(
    spec: GallerySpec,
    probed: dict[str, dict[str, ImageInfo]],
    out_md: Path,
    out_html: Path,
    *,
    metrics: MetricsSummary | None,
    allow_hard_defects: bool,
    mobile_img_dir: Path | None,
    mobile_abs_paths: bool,
    pil_image_mod: Any | None,
) -> dict[str, int]:
    """导出手机/客户端图文轮播 Markdown（支持可选 1:1 同位置放大特写轮播 + 完整全屏轮播）。"""
    cropped_scenes = [s for s in spec.scenes if s.crop is not None]
    out_md.parent.mkdir(parents=True, exist_ok=True)

    full_paths: dict[str, dict[str, Path]] = {}
    if mobile_img_dir is not None:
        mobile_img_dir.mkdir(parents=True, exist_ok=True)
        for s_idx, s in enumerate(spec.scenes):
            full_paths[s.id] = {}
            s_slug = _safe_slug(s.id)
            for v_idx, v in enumerate(spec.variants):
                src = probed[s.id][v.id].path.resolve()
                ext = src.suffix.lower() or f".{probed[s.id][v.id].fmt}"
                dst = (mobile_img_dir / f"{s_idx:02d}_{s_slug}__{v_idx:02d}_{_safe_slug(v.id)}{ext}").resolve()
                if src != dst:
                    shutil.copy2(src, dst)
                full_paths[s.id][v.id] = dst
    else:
        for s in spec.scenes:
            full_paths[s.id] = {v.id: probed[s.id][v.id].path.resolve() for v in spec.variants}

    crop_paths: dict[str, dict[str, Path]] = {}
    crop_count = 0
    if cropped_scenes:
        assert pil_image_mod is not None
        crops_dir = (
            (mobile_img_dir / "crops")
            if mobile_img_dir is not None
            else (out_md.parent / f"{out_md.stem}_assets" / "crops")
        )
        crops_dir.mkdir(parents=True, exist_ok=True)
        for s_idx, s in enumerate(cropped_scenes):
            assert s.crop is not None
            x0, y0, x1, y1 = s.crop
            crop_paths[s.id] = {}
            s_slug = _safe_slug(s.id)
            for v_idx, v in enumerate(spec.variants):
                src = probed[s.id][v.id].path.resolve()
                dst = (crops_dir / f"{s_idx:02d}_{s_slug}__{v_idx:02d}_{_safe_slug(v.id)}.png").resolve()
                with pil_image_mod.open(src) as im:
                    cropped = im.crop((x0, y0, x1, y1))
                    cropped.save(dst, format="PNG")
                crop_paths[s.id][v.id] = dst
                crop_count += 1

    lines: list[str] = [
        f"# {spec.title}（手机图文速览）",
        "",
        "> **字体视觉选型最终拍板归用户**：所有轮播均强制将 `[0] 原版基准` 排在首位，便于左右滑看同界面对照；自治推进阶段不代替用户定稿。",
        "",
    ]
    if spec.subtitle:
        lines.append(f"- **说明**：{spec.subtitle}")
    if spec.baseline_style:
        lines.append(f"- **原版字族锚点**：{spec.baseline_style}")
    if spec.recommended:
        lines.append(f"- **暂定参考推荐（待用户拍板）**：{spec.recommended}")
    lines.append(f"- **完整交互 HTML 画廊**：`{_format_md_image_path(out_html, out_md, abs_paths=mobile_abs_paths)}`")
    lines.append("")

    # 候选方案与同源依据表
    lines.extend([
        "## 候选方案与同源依据",
        "",
        "| 序号 | 方案 | 角色 | 同源依据 / 备注 |",
        "|---|---|---|---|",
    ])
    for idx, v in enumerate(spec.variants):
        role = "原版基准" if idx == 0 else "候选"
        desc_parts: list[str] = []
        if v.match_reason:
            desc_parts.append(f"同源依据：{v.match_reason}")
        if v.note:
            desc_parts.append(v.note)
        desc = "；".join(desc_parts) if desc_parts else "-"
        lines.append(f"| `[{idx}]` | {_md_cell(v.label)} (`{_md_cell(v.id)}`) | {role} | {_md_cell(desc)} |")
    lines.append("")

    # audit_font_metrics 体检摘要透传
    if metrics is not None:
        lines.extend([
            "## `audit_font_metrics` 体检摘要透传",
            "",
            f"- 候选字体数：{metrics.candidate_count} · 硬伤：{len(metrics.hard_defects)}"
            f"{'（已通过 `--allow-hard-defects` 显式放行）' if (metrics.hard_defects and allow_hard_defects) else ''}"
            f" · 软告警：{len(metrics.warnings)} · 许可提示：{len(metrics.license_notices)}",
            "",
        ])
        if metrics.hard_defects or metrics.warnings or metrics.license_notices:
            lines.extend([
                "| 级别 | 候选字体 | 说明 |",
                "|---|---|---|",
            ])
            for it in metrics.hard_defects:
                lines.append(f"| 硬伤（已放行） | `{_md_cell(it.label)}` | {_md_cell(it.message)} |")
            for it in metrics.warnings:
                lines.append(f"| 软告警 | `{_md_cell(it.label)}` | {_md_cell(it.message)} |")
            for ln in metrics.license_notices:
                lvl = f"许可警告 ({ln.hint})" if ln.is_warning else f"许可提示 ({ln.hint})"
                lines.append(f"| {_md_cell(lvl)} | `{_md_cell(ln.label)}` | {_md_cell(ln.note or '请人工核对许可正文')} |")
            lines.append("")
        else:
            lines.extend(["- 0 硬伤、0 软告警（仍须以实机人眼观感拍板）。", ""])

    # 前半部分：1:1 同位置放大特写轮播（如有 crop）
    if cropped_scenes:
        lines.extend([
            "## 一、1:1 同位置放大特写轮播（优先看字形与混排细节）",
            "",
            "> 同一场景下全部方案使用完全相同的像素裁切框 1:1 无缩放输出，左右滑看直接核对笔画、基线与中英混排。",
            "",
        ])
        for s in cropped_scenes:
            assert s.crop is not None
            x0, y0, x1, y1 = s.crop
            cw, ch = x1 - x0, y1 - y0
            lines.extend([
                f"### {s.label} — 1:1 特写（裁切框 `{x0},{y0}→{x1},{y1}`，尺寸 `{cw}×{ch}`）",
                "",
                "````carousel",
            ])
            for idx, v in enumerate(spec.variants):
                if idx > 0:
                    lines.append("<!-- slide -->")
                tag = f"[{idx}] 原版基准 · {v.label}" if idx == 0 else f"[{idx}] {v.label}"
                img_ref = _format_md_image_path(crop_paths[s.id][v.id], out_md, abs_paths=mobile_abs_paths)
                lines.append(f"![{_md_alt(tag)}（1:1 特写）]({img_ref})")
            lines.extend(["````", ""])

    # 后半部分：完整全屏轮播
    full_heading = "## 二、完整实机全屏轮播" if cropped_scenes else "## 实机全屏对照轮播"
    lines.extend([full_heading, ""])
    for s in spec.scenes:
        note_tail = f" — {s.note}" if s.note else ""
        lines.extend([
            f"### {s.label}（`{s.width}×{s.height}`{note_tail}）",
            "",
            "````carousel",
        ])
        for idx, v in enumerate(spec.variants):
            if idx > 0:
                lines.append("<!-- slide -->")
            tag = f"[{idx}] 原版基准 · {v.label}" if idx == 0 else f"[{idx}] {v.label}"
            img_ref = _format_md_image_path(full_paths[s.id][v.id], out_md, abs_paths=mobile_abs_paths)
            lines.append(f"![{_md_alt(tag)}]({img_ref})")
        lines.extend(["````", ""])

    out_md.write_text("\n".join(lines), encoding="utf-8", newline="\n")
    return {"cropped_scenes": len(cropped_scenes), "crop_images": crop_count, "full_scenes": len(spec.scenes)}


def _format_image_src(img: ImageInfo, out_html: Path, *, embed: bool) -> str:
    if embed:
        b64 = base64.b64encode(img.path.read_bytes()).decode("ascii")
        return f"data:image/{img.fmt};base64,{b64}"
    out_dir = out_html.resolve().parent
    img_abs = img.path.resolve()
    try:
        rel = os.path.relpath(str(img_abs), str(out_dir))
    except ValueError:
        return img_abs.as_uri()
    rel_posix = rel.replace("\\", "/")
    return quote(rel_posix, safe="/:@!$&'()*+,;=-._~")


def _safe_json_for_script(obj: Any) -> str:
    raw = json.dumps(obj, ensure_ascii=False)
    return (
        raw.replace("<", "\\u003c")
        .replace(">", "\\u003e")
        .replace("&", "\\u0026")
        .replace("\u2028", "\\u2028")
        .replace("\u2029", "\\u2029")
    )


def _render_metrics_panel_html(metrics: MetricsSummary | None, *, allow_hard_defects: bool) -> str:
    if metrics is None:
        return (
            '<section id="metrics-alert-panel" class="alert-panel alert-muted" aria-label="字体体检状态">'
            '<div class="alert-head"><strong>字体体检（audit_font_metrics）</strong>：未传入 <code>--metrics-json</code></div>'
            '<div class="alert-sub">提示：建议在生成画廊时接入 <code>audit_font_metrics.py --out-json</code>，自动拦截缺字/绕向硬伤并在顶部呈现全部黄灯告警与许可/RFN 提示。</div>'
            '</section>'
        )

    parts: list[str] = []
    src_text = html.escape("、".join(metrics.sources))
    if metrics.hard_defects:
        badge = f"硬伤 {len(metrics.hard_defects)} 项（已通过 --allow-hard-defects 放行）" if allow_hard_defects else f"硬伤 {len(metrics.hard_defects)} 项"
        cls = "alert-danger"
    elif metrics.warnings:
        badge = f"0 硬伤 · {len(metrics.warnings)} 项软告警（请重点核对）"
        cls = "alert-warn"
    else:
        badge = "0 硬伤 · 0 软告警（仍须以实机人眼观感为准）"
        cls = "alert-ok"

    parts.append(f'<section id="metrics-alert-panel" class="alert-panel {cls}" aria-label="字体体检告警">')
    parts.append(
        f'<div class="alert-head">'
        f'<strong>audit_font_metrics 体检透传（不可折叠）</strong>'
        f'<span class="alert-badge">{html.escape(badge)}</span>'
        f'<span class="alert-meta">候选字体数：{metrics.candidate_count} · 来源：{src_text}</span>'
        f'</div>'
    )

    if metrics.hard_defects:
        items_html = "".join(
            f'<li><span class="tag tag-danger">硬伤</span><strong>[{html.escape(it.label)}]</strong> {html.escape(it.message)}</li>'
            for it in metrics.hard_defects
        )
        parts.append(f'<div class="alert-group"><div class="alert-group-title">已显式放行的硬伤（须处理后方可定稿）</div><ul>{items_html}</ul></div>')

    if metrics.warnings:
        items_html = "".join(
            f'<li><span class="tag tag-warn">告警</span><strong>[{html.escape(it.label)}]</strong> {html.escape(it.message)}</li>'
            for it in metrics.warnings
        )
        parts.append(f'<div class="alert-group"><div class="alert-group-title">软告警与实机核对重点</div><ul>{items_html}</ul></div>')

    if metrics.license_notices:
        lic_items = "".join(
            f'<li><span class="tag {"tag-warn" if ln.is_warning else "tag-info"}">{html.escape(ln.hint)}</span>'
            f'<strong>[{html.escape(ln.label)}]</strong> {html.escape(ln.note or "请人工核对许可正文")}</li>'
            for ln in metrics.license_notices
        )
        parts.append(f'<div class="alert-group"><div class="alert-group-title">许可与 RFN / 改名合规提示</div><ul>{lic_items}</ul></div>')

    parts.append("</section>")
    return "\n".join(parts)


def build_gallery_html(
    spec: GallerySpec,
    probed: dict[str, dict[str, ImageInfo]],
    out_html: Path,
    *,
    embed: bool,
    metrics: MetricsSummary | None,
    allow_hard_defects: bool,
) -> str:
    payload = {
        "title": spec.title,
        "recommended": spec.recommended,
        "baseline_style": spec.baseline_style,
        "scenes": [
            {
                "id": s.id,
                "label": s.label,
                "note": s.note,
                "width": s.width,
                "height": s.height,
            }
            for s in spec.scenes
        ],
        "variants": [
            {
                "id": v.id,
                "label": v.label,
                "is_baseline": v.is_baseline,
                "note": v.note,
                "match_reason": v.match_reason,
            }
            for v in spec.variants
        ],
        "images": {
            s.id: {
                v.id: _format_image_src(probed[s.id][v.id], out_html, embed=embed)
                for v in spec.variants
            }
            for s in spec.scenes
        },
    }

    title_esc = html.escape(spec.title)
    subtitle_html = f'<div class="subtitle">{html.escape(spec.subtitle)}</div>' if spec.subtitle else ""
    anchor_html = ""
    if spec.baseline_style:
        anchor_html = f'<span class="style-anchor-pill" id="baseline-style-anchor">原版字族锚点：{html.escape(spec.baseline_style)}</span>'
    rec_html = ""
    if spec.recommended:
        rec_html = f'<span class="rec-pill">暂定参考推荐（待用户拍板）：{html.escape(spec.recommended)}</span>'
    metrics_panel_html = _render_metrics_panel_html(metrics, allow_hard_defects=allow_hard_defects)
    payload_json = _safe_json_for_script(payload)

    return f"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{title_esc}</title>
<style>
  :root {{
    --bg: #111318;
    --panel: #1a1e26;
    --panel-2: #222733;
    --border: #313847;
    --text: #e8ecf3;
    --muted: #9aa4b5;
    --accent: #4f9cff;
    --base: #eab308;
    --danger-bg: #35161b;
    --danger-bd: #e5484d;
    --warn-bg: #312512;
    --warn-bd: #f0a524;
    --ok-bg: #132a1e;
    --ok-bd: #30a46c;
    --info-bg: #172436;
    --info-bd: #3b82f6;
  }}
  * {{ box-sizing: border-box; }}
  body {{
    margin: 0;
    background: var(--bg);
    color: var(--text);
    font: 14px/1.5 -apple-system, BlinkMacSystemFont, "Segoe UI", "Microsoft YaHei", "PingFang SC", sans-serif;
  }}
  header {{
    padding: 14px 20px 10px;
    background: var(--panel);
    border-bottom: 1px solid var(--border);
  }}
  .header-row {{
    display: flex;
    flex-wrap: wrap;
    align-items: center;
    justify-content: space-between;
    gap: 10px;
  }}
  h1 {{ margin: 0; font-size: 18px; font-weight: 600; }}
  .subtitle {{ color: var(--muted); font-size: 13px; margin-top: 4px; }}
  .decision-banner {{
    margin-top: 10px;
    padding: 8px 12px;
    border-radius: 6px;
    background: var(--info-bg);
    border: 1px solid var(--info-bd);
    display: flex;
    flex-wrap: wrap;
    align-items: center;
    gap: 10px;
    font-size: 13px;
  }}
  .decision-banner strong {{ color: #93c5fd; }}
  .style-anchor-pill {{
    background: rgba(59, 130, 246, 0.18);
    border: 1px solid rgba(96, 165, 250, 0.6);
    color: #bfdbfe;
    padding: 2px 9px;
    border-radius: 999px;
    font-size: 12px;
    font-weight: 600;
  }}
  .rec-pill {{
    background: rgba(234, 179, 8, 0.16);
    border: 1px solid rgba(234, 179, 8, 0.5);
    color: #fde047;
    padding: 2px 8px;
    border-radius: 999px;
    font-size: 12px;
  }}
  .alert-panel {{
    margin: 10px 20px 0;
    padding: 10px 14px;
    border-radius: 8px;
    border: 1px solid var(--border);
    background: var(--panel);
  }}
  .alert-danger {{ background: var(--danger-bg); border-color: var(--danger-bd); }}
  .alert-warn {{ background: var(--warn-bg); border-color: var(--warn-bd); }}
  .alert-ok {{ background: var(--ok-bg); border-color: var(--ok-bd); }}
  .alert-muted {{ background: var(--panel); border-color: var(--border); color: var(--muted); }}
  .alert-head {{
    display: flex;
    flex-wrap: wrap;
    align-items: center;
    gap: 10px;
    font-size: 13px;
  }}
  .alert-badge {{
    padding: 2px 8px;
    border-radius: 999px;
    background: rgba(255, 255, 255, 0.1);
    font-weight: 600;
    font-size: 12px;
  }}
  .alert-meta {{ color: var(--muted); font-size: 12px; margin-left: auto; }}
  .alert-sub {{ margin-top: 4px; font-size: 12px; color: var(--muted); }}
  .alert-group {{ margin-top: 8px; }}
  .alert-group-title {{ font-size: 12px; font-weight: 600; color: #dbe4f0; margin-bottom: 4px; }}
  .alert-group ul {{ margin: 0; padding-left: 18px; }}
  .alert-group li {{ margin: 3px 0; font-size: 13px; }}
  .tag {{
    display: inline-block;
    padding: 1px 6px;
    margin-right: 6px;
    border-radius: 4px;
    font-size: 11px;
    font-weight: 600;
  }}
  .tag-danger {{ background: #e5484d; color: #fff; }}
  .tag-warn {{ background: #d97706; color: #fff; }}
  .tag-info {{ background: #2563eb; color: #fff; }}
  .controls {{
    position: sticky;
    top: 0;
    z-index: 20;
    background: rgba(26, 30, 38, 0.96);
    backdrop-filter: blur(6px);
    border-bottom: 1px solid var(--border);
    padding: 10px 20px;
    display: flex;
    flex-direction: column;
    gap: 8px;
  }}
  .bar-row {{
    display: flex;
    flex-wrap: wrap;
    align-items: center;
    gap: 6px;
  }}
  .bar-label {{
    font-size: 12px;
    color: var(--muted);
    min-width: 48px;
    font-weight: 600;
  }}
  button.btn {{
    appearance: none;
    border: 1px solid var(--border);
    background: var(--panel-2);
    color: var(--text);
    padding: 5px 10px;
    border-radius: 6px;
    cursor: pointer;
    font-size: 13px;
    line-height: 1.3;
    transition: border-color 0.12s, background 0.12s;
  }}
  button.btn:hover {{ border-color: var(--accent); }}
  button.btn.active {{
    background: var(--accent);
    border-color: var(--accent);
    color: #08111f;
    font-weight: 600;
  }}
  button.btn.baseline {{ border-color: rgba(234, 179, 8, 0.65); }}
  button.btn.baseline.active {{
    background: var(--base);
    border-color: var(--base);
    color: #1a1300;
  }}
  .kbd-hint {{
    margin-left: auto;
    font-size: 12px;
    color: var(--muted);
  }}
  kbd {{
    background: #2b3240;
    border: 1px solid #444f63;
    border-radius: 4px;
    padding: 1px 5px;
    font-family: ui-monospace, SFMono-Regular, Consolas, monospace;
    font-size: 11px;
    color: #e8ecf3;
  }}
  .meta-strip {{
    padding: 6px 20px;
    font-size: 12px;
    color: var(--muted);
    display: flex;
    flex-wrap: wrap;
    gap: 14px;
    align-items: center;
    border-bottom: 1px solid #1f2430;
  }}
  .meta-strip strong {{ color: var(--text); }}
  main.stage {{
    padding: 14px 20px 28px;
    min-height: 60vh;
  }}
  .single-wrap {{
    overflow: auto;
    border: 1px solid var(--border);
    border-radius: 8px;
    background: #0b0d11;
    text-align: center;
    max-height: calc(100vh - 210px);
    cursor: zoom-in;
    user-select: none;
  }}
  .single-wrap.zoomed {{ cursor: grab; text-align: left; }}
  .single-wrap.dragging {{ cursor: grabbing; }}
  .single-wrap img {{
    display: inline-block;
    vertical-align: top;
    max-width: 100%;
    height: auto;
    image-rendering: auto;
  }}
  .single-wrap.zoom-1x img {{ max-width: none; width: auto; }}
  .single-wrap.zoom-18x img {{ max-width: none; }}
  .side-grid {{
    display: grid;
    grid-template-columns: 1fr 1fr;
    gap: 12px;
    align-items: start;
  }}
  @media (max-width: 960px) {{
    .side-grid {{ grid-template-columns: 1fr; }}
  }}
  .side-card {{
    border: 1px solid var(--border);
    border-radius: 8px;
    background: #0b0d11;
    overflow: hidden;
  }}
  .side-card-head {{
    padding: 6px 10px;
    background: var(--panel);
    border-bottom: 1px solid var(--border);
    font-size: 13px;
    font-weight: 600;
    display: flex;
    justify-content: space-between;
    gap: 8px;
  }}
  .side-card-sub {{
    padding: 4px 10px;
    background: #141821;
    border-bottom: 1px solid var(--border);
    font-size: 12px;
    color: #bfdbfe;
  }}
  .side-card-body {{
    overflow: auto;
    max-height: calc(100vh - 250px);
    text-align: center;
    cursor: zoom-in;
    user-select: none;
  }}
  .side-card-body.zoomed {{ cursor: grab; text-align: left; }}
  .side-card-body.dragging {{ cursor: grabbing; }}
  .side-card-body img {{
    display: inline-block;
    max-width: 100%;
    height: auto;
    vertical-align: top;
  }}
  .side-card-body.zoom-1x img {{ max-width: none; width: auto; }}
  .side-card-body.zoom-18x img {{ max-width: none; }}
  .curtain-shell {{
    display: flex;
    flex-direction: column;
    align-items: center;
    gap: 10px;
  }}
  .curtain-controls {{
    display: flex;
    align-items: center;
    gap: 12px;
    width: min(760px, 100%);
    font-size: 13px;
  }}
  .curtain-controls input[type="range"] {{ flex: 1; }}
  .curtain-box {{
    position: relative;
    display: inline-block;
    max-width: 100%;
    border: 1px solid var(--border);
    border-radius: 8px;
    overflow: hidden;
    background: #0b0d11;
    user-select: none;
    touch-action: none;
    cursor: ew-resize;
  }}
  .curtain-box img.layer-cand {{
    display: block;
    max-width: 100%;
    height: auto;
  }}
  .curtain-overlay {{
    position: absolute;
    inset: 0;
    overflow: hidden;
    pointer-events: none;
  }}
  .curtain-overlay img.layer-base {{
    display: block;
    width: 100%;
    height: 100%;
    object-fit: fill;
  }}
  .curtain-divider {{
    position: absolute;
    top: 0;
    bottom: 0;
    width: 2px;
    background: var(--base);
    box-shadow: 0 0 8px rgba(0, 0, 0, 0.9);
    pointer-events: none;
  }}
  .curtain-badge {{
    position: absolute;
    top: 10px;
    padding: 3px 8px;
    border-radius: 4px;
    font-size: 12px;
    font-weight: 600;
    background: rgba(17, 19, 24, 0.82);
    border: 1px solid var(--border);
    pointer-events: none;
  }}
  .curtain-badge.left {{ left: 10px; border-color: var(--base); color: #fde047; }}
  .curtain-badge.right {{ right: 10px; border-color: var(--accent); color: #93c5fd; }}
</style>
</head>
<body>
<header>
  <div class="header-row">
    <h1>{title_esc}</h1>
    <div id="header-stats" style="font-size:12px;color:var(--muted);"></div>
  </div>
  {subtitle_html}
  <div class="decision-banner" role="note">
    <strong>字体视觉选型最终拍板归用户</strong>
    <span>原版原文固定排首位 <code>[0]</code>；本画廊用于原游戏同界面清晰切换对照，自治推进阶段不代替用户定稿。</span>
    {anchor_html}
    {rec_html}
  </div>
</header>

{metrics_panel_html}

<section class="controls" aria-label="切换控制栏">
  <div class="bar-row" id="variant-bar"><span class="bar-label">方案</span></div>
  <div class="bar-row" id="scene-bar"><span class="bar-label">场景</span></div>
  <div class="bar-row" id="tool-bar">
    <span class="bar-label">视图</span>
    <button type="button" class="btn" data-mode="single">单图清晰看</button>
    <button type="button" class="btn" data-mode="side">双图并排（原版 vs 候选）</button>
    <button type="button" class="btn" data-mode="curtain">叠图拉帘</button>
    <span style="width:10px;"></span>
    <button type="button" class="btn" id="btn-toggle-base">瞬切原版 (Space / 0)</button>
    <button type="button" class="btn" id="btn-zoom">缩放：适配窗口</button>
    <span class="kbd-hint"><kbd>←</kbd>/<kbd>→</kbd> 切方案 · <kbd>Space</kbd>/<kbd>0</kbd> 瞬切原版 · <kbd>1</kbd>–<kbd>9</kbd> 切场景 · <kbd>V</kbd> 切视图 · <kbd>Z</kbd> 切缩放</span>
  </div>
</section>

<div class="meta-strip" id="meta-strip"></div>
<main class="stage" id="stage"></main>

<script>
const GALLERY_DATA = {payload_json};

(function () {{
  const state = {{
    sceneIdx: 0,
    variantIdx: GALLERY_DATA.variants.length > 1 ? 1 : 0,
    lastCandIdx: GALLERY_DATA.variants.length > 1 ? 1 : 0,
    mode: "single", // single | side | curtain
    returnModeBeforeBase: null,
    zoom: 0,        // 0: fit, 1: 1:1, 2: 1.8x
    curtainPct: 50,
    scrollLeft: 0,
    scrollTop: 0,
    scrollKey: "",
  }};

  const zoomLabels = ["适配窗口", "1:1 原大", "1.8× 放大"];
  const modes = ["single", "side", "curtain"];

  const elStats = document.getElementById("header-stats");
  const elVariantBar = document.getElementById("variant-bar");
  const elSceneBar = document.getElementById("scene-bar");
  const elMeta = document.getElementById("meta-strip");
  const elStage = document.getElementById("stage");
  const btnToggleBase = document.getElementById("btn-toggle-base");
  const btnZoom = document.getElementById("btn-zoom");

  elStats.textContent = `场景 ${{GALLERY_DATA.scenes.length}} 个 · 方案 ${{GALLERY_DATA.variants.length}} 套（含原版原文基准）`;

  function currentScrollKey() {{
    return `${{state.sceneIdx}}:${{state.zoom}}`;
  }}

  function captureScroll() {{
    const scroller = elStage.querySelector(".single-wrap, .side-card-body");
    if (scroller && state.scrollKey === currentScrollKey()) {{
      state.scrollLeft = scroller.scrollLeft;
      state.scrollTop = scroller.scrollTop;
    }}
  }}

  function resetScroll() {{
    state.scrollLeft = 0;
    state.scrollTop = 0;
    state.scrollKey = currentScrollKey();
  }}

  function clearChildren(el) {{
    while (el.firstChild) el.removeChild(el.firstChild);
  }}

  function appendMetaItem(prefix, strongText, suffix) {{
    const sp = document.createElement("span");
    if (prefix) sp.appendChild(document.createTextNode(prefix));
    if (strongText) {{
      const st = document.createElement("strong");
      st.textContent = strongText;
      sp.appendChild(st);
    }}
    if (suffix) sp.appendChild(document.createTextNode(suffix));
    elMeta.appendChild(sp);
  }}

  function selectVariant(idx) {{
    captureScroll();
    const n = GALLERY_DATA.variants.length;
    const nextIdx = ((idx % n) + n) % n;
    if (nextIdx === 0 && state.mode !== "single") {{
      state.returnModeBeforeBase = state.mode;
      if (state.variantIdx !== 0) state.lastCandIdx = state.variantIdx;
      state.mode = "single";
      state.variantIdx = 0;
    }} else {{
      state.variantIdx = nextIdx;
      if (nextIdx !== 0) {{
        state.lastCandIdx = nextIdx;
        state.returnModeBeforeBase = null;
      }}
    }}
    render();
  }}

  function stepVariant(delta) {{
    const n = GALLERY_DATA.variants.length;
    if (state.mode !== "single" && n > 1) {{
      captureScroll();
      const candCount = n - 1;
      const curCand = state.variantIdx === 0 ? state.lastCandIdx : state.variantIdx;
      const offset = ((curCand - 1 + delta) % candCount + candCount) % candCount;
      state.variantIdx = offset + 1;
      state.lastCandIdx = state.variantIdx;
      state.returnModeBeforeBase = null;
      render();
      return;
    }}
    selectVariant(state.variantIdx + delta);
  }}

  function selectScene(idx) {{
    if (idx < 0 || idx >= GALLERY_DATA.scenes.length) return;
    state.sceneIdx = idx;
    resetScroll();
    render();
  }}

  function toggleBaseline() {{
    captureScroll();
    const viewingBaselineSingle = state.mode === "single" && state.variantIdx === 0;
    if (viewingBaselineSingle) {{
      state.variantIdx = state.lastCandIdx || (GALLERY_DATA.variants.length > 1 ? 1 : 0);
      if (state.returnModeBeforeBase) {{
        state.mode = state.returnModeBeforeBase;
        state.returnModeBeforeBase = null;
      }}
    }} else {{
      if (state.mode !== "single") {{
        state.returnModeBeforeBase = state.mode;
      }} else {{
        state.returnModeBeforeBase = null;
      }}
      if (state.variantIdx !== 0) state.lastCandIdx = state.variantIdx;
      state.mode = "single";
      state.variantIdx = 0;
    }}
    render();
  }}

  function cycleZoom() {{
    state.zoom = (state.zoom + 1) % 3;
    resetScroll();
    render();
  }}

  function setMode(m) {{
    captureScroll();
    state.returnModeBeforeBase = null;
    state.mode = m;
    if (m !== "single" && state.variantIdx === 0 && GALLERY_DATA.variants.length > 1) {{
      state.variantIdx = state.lastCandIdx || 1;
    }}
    render();
  }}

  function buildBars() {{
    GALLERY_DATA.variants.forEach((v, i) => {{
      const b = document.createElement("button");
      b.type = "button";
      b.className = "btn" + (i === 0 ? " baseline" : "");
      b.dataset.vidx = String(i);
      b.textContent = i === 0 ? `[0] 原版基准 · ${{v.label}}` : `[${{i}}] ${{v.label}}`;
      const tips = [];
      if (v.match_reason) tips.push(`同源依据：${{v.match_reason}}`);
      if (v.note) tips.push(v.note);
      if (tips.length) b.title = tips.join(" | ");
      b.addEventListener("click", () => selectVariant(i));
      elVariantBar.appendChild(b);
    }});

    GALLERY_DATA.scenes.forEach((s, i) => {{
      const b = document.createElement("button");
      b.type = "button";
      b.className = "btn";
      b.dataset.sidx = String(i);
      const keyTag = i < 9 ? `[${{i + 1}}] ` : "";
      b.textContent = `${{keyTag}}${{s.label}} (${{s.width}}×${{s.height}})`;
      if (s.note) b.title = s.note;
      b.addEventListener("click", () => selectScene(i));
      elSceneBar.appendChild(b);
    }});

    document.querySelectorAll("#tool-bar button[data-mode]").forEach((b) => {{
      b.addEventListener("click", () => setMode(b.dataset.mode));
    }});
    btnToggleBase.addEventListener("click", toggleBaseline);
    btnZoom.addEventListener("click", cycleZoom);
  }}

  function applyZoomToWrap(wrap, img, scene) {{
    wrap.classList.remove("zoom-1x", "zoom-18x", "zoomed");
    img.style.width = "";
    img.style.height = "";
    if (state.zoom === 1) {{
      wrap.classList.add("zoom-1x", "zoomed");
      img.style.width = scene.width + "px";
      img.style.height = scene.height + "px";
    }} else if (state.zoom === 2) {{
      wrap.classList.add("zoom-18x", "zoomed");
      img.style.width = Math.round(scene.width * 1.8) + "px";
      img.style.height = Math.round(scene.height * 1.8) + "px";
    }}
  }}

  function restoreScroll(wrap, img, left, top) {{
    if (state.zoom === 0) return;
    wrap.scrollLeft = left;
    wrap.scrollTop = top;
    img.addEventListener("load", () => {{
      if (state.scrollKey === currentScrollKey()) {{
        wrap.scrollLeft = state.scrollLeft;
        wrap.scrollTop = state.scrollTop;
      }}
    }}, {{ once: true }});
  }}

  function attachPanAndZoomClick(wrap, onScrollSync) {{
    let activePointerId = null;
    let moved = false;
    let startX = 0, startY = 0, startL = 0, startT = 0;

    wrap.addEventListener("pointerdown", (e) => {{
      if (e.button !== 0) return;
      activePointerId = e.pointerId;
      moved = false;
      startX = e.clientX;
      startY = e.clientY;
      startL = wrap.scrollLeft;
      startT = wrap.scrollTop;
      if (state.zoom > 0) {{
        wrap.classList.add("dragging");
        if (wrap.setPointerCapture) {{
          try {{ wrap.setPointerCapture(e.pointerId); }} catch (_) {{}}
        }}
      }}
    }});
    wrap.addEventListener("pointermove", (e) => {{
      if (activePointerId !== e.pointerId || state.zoom === 0) return;
      const dx = e.clientX - startX;
      const dy = e.clientY - startY;
      if (Math.abs(dx) > 4 || Math.abs(dy) > 4) moved = true;
      wrap.scrollLeft = startL - dx;
      wrap.scrollTop = startT - dy;
      state.scrollLeft = wrap.scrollLeft;
      state.scrollTop = wrap.scrollTop;
      if (onScrollSync) onScrollSync(wrap.scrollLeft, wrap.scrollTop);
    }});
    function endDrag(e) {{
      if (activePointerId !== e.pointerId) return;
      activePointerId = null;
      wrap.classList.remove("dragging");
      if (wrap.releasePointerCapture) {{
        try {{
          if (!wrap.hasPointerCapture || wrap.hasPointerCapture(e.pointerId)) {{
            wrap.releasePointerCapture(e.pointerId);
          }}
        }} catch (_) {{}}
      }}
    }}
    wrap.addEventListener("pointerup", endDrag);
    wrap.addEventListener("pointercancel", endDrag);
    wrap.addEventListener("click", () => {{
      if (!moved) cycleZoom();
    }});
  }}

  function render() {{
    const key = currentScrollKey();
    const keepScroll = state.scrollKey === key;
    const savedLeft = keepScroll ? state.scrollLeft : 0;
    const savedTop = keepScroll ? state.scrollTop : 0;
    state.scrollKey = key;
    state.scrollLeft = savedLeft;
    state.scrollTop = savedTop;

    const scene = GALLERY_DATA.scenes[state.sceneIdx];
    const baseVar = GALLERY_DATA.variants[0];
    const curVar = GALLERY_DATA.variants[state.variantIdx];
    const candIdx = state.variantIdx === 0 ? state.lastCandIdx : state.variantIdx;
    const candVar = GALLERY_DATA.variants[candIdx] || baseVar;
    const baseSrc = GALLERY_DATA.images[scene.id][baseVar.id];
    const curSrc = GALLERY_DATA.images[scene.id][curVar.id];
    const candSrc = GALLERY_DATA.images[scene.id][candVar.id];

    elVariantBar.querySelectorAll("button.btn").forEach((b) => {{
      b.classList.toggle("active", Number(b.dataset.vidx) === state.variantIdx);
    }});
    elSceneBar.querySelectorAll("button.btn").forEach((b) => {{
      b.classList.toggle("active", Number(b.dataset.sidx) === state.sceneIdx);
    }});
    document.querySelectorAll("#tool-bar button[data-mode]").forEach((b) => {{
      b.classList.toggle("active", b.dataset.mode === state.mode);
    }});
    btnZoom.textContent = "缩放：" + zoomLabels[state.zoom];
    if (state.mode === "single" && state.variantIdx === 0) {{
      btnToggleBase.textContent = state.returnModeBeforeBase ? "返回对比视图 (Space / 0)" : "返回候选 (Space / 0)";
    }} else {{
      btnToggleBase.textContent = "瞬切原版 (Space / 0)";
    }}

    clearChildren(elMeta);
    appendMetaItem("当前场景：", scene.label, `（${{scene.width}}×${{scene.height}} px）`);
    appendMetaItem(
      "当前方案：",
      `[${{state.variantIdx}}] ${{curVar.label}}`,
      curVar.note ? ` — ${{curVar.note}}` : ""
    );
    if (curVar.match_reason) appendMetaItem("同源依据：", curVar.match_reason, "");
    if (scene.note) appendMetaItem("场景说明：", "", scene.note);

    clearChildren(elStage);

    if (state.mode === "single") {{
      const wrap = document.createElement("div");
      wrap.className = "single-wrap";
      const img = document.createElement("img");
      img.src = curSrc;
      img.alt = `${{scene.label}} - ${{curVar.label}}`;
      img.draggable = false;
      applyZoomToWrap(wrap, img, scene);
      wrap.appendChild(img);
      attachPanAndZoomClick(wrap);
      wrap.addEventListener("scroll", () => {{
        if (state.scrollKey === currentScrollKey()) {{
          state.scrollLeft = wrap.scrollLeft;
          state.scrollTop = wrap.scrollTop;
        }}
      }});
      elStage.appendChild(wrap);
      restoreScroll(wrap, img, savedLeft, savedTop);
    }} else if (state.mode === "side") {{
      const grid = document.createElement("div");
      grid.className = "side-grid";
      const pairs = [
        {{
          title: `[0] 原版基准 · ${{baseVar.label}}`,
          note: baseVar.note,
          sub: GALLERY_DATA.baseline_style ? `原版字族锚点：${{GALLERY_DATA.baseline_style}}` : "",
          src: baseSrc,
        }},
        {{
          title: `[${{candIdx}}] 候选 · ${{candVar.label}}`,
          note: candVar.note,
          sub: candVar.match_reason ? `同源依据：${{candVar.match_reason}}` : "",
          src: candSrc,
        }},
      ];
      const bodies = [];
      const imgs = [];
      let syncing = false;
      function syncOthers(srcBody, left, top) {{
        state.scrollLeft = left;
        state.scrollTop = top;
        if (syncing) return;
        syncing = true;
        bodies.forEach((b) => {{
          if (b !== srcBody) {{
            b.scrollLeft = left;
            b.scrollTop = top;
          }}
        }});
        syncing = false;
      }}
      pairs.forEach((item) => {{
        const card = document.createElement("div");
        card.className = "side-card";
        const head = document.createElement("div");
        head.className = "side-card-head";
        const t = document.createElement("span");
        t.textContent = item.title;
        const n = document.createElement("span");
        n.style.color = "var(--muted)";
        n.style.fontWeight = "400";
        n.textContent = item.note || "";
        head.appendChild(t);
        head.appendChild(n);
        const body = document.createElement("div");
        body.className = "side-card-body";
        const img = document.createElement("img");
        img.src = item.src;
        img.alt = item.title;
        img.draggable = false;
        applyZoomToWrap(body, img, scene);
        body.appendChild(img);
        attachPanAndZoomClick(body, (l, tp) => syncOthers(body, l, tp));
        body.addEventListener("scroll", () => {{
          if (state.scrollKey === currentScrollKey()) {{
            syncOthers(body, body.scrollLeft, body.scrollTop);
          }}
        }});
        bodies.push(body);
        imgs.push(img);
        card.appendChild(head);
        if (item.sub) {{
          const sub = document.createElement("div");
          sub.className = "side-card-sub";
          sub.textContent = item.sub;
          card.appendChild(sub);
        }}
        card.appendChild(body);
        grid.appendChild(card);
      }});
      elStage.appendChild(grid);
      bodies.forEach((body, idx) => restoreScroll(body, imgs[idx], savedLeft, savedTop));
    }} else {{
      const shell = document.createElement("div");
      shell.className = "curtain-shell";
      const ctrl = document.createElement("div");
      ctrl.className = "curtain-controls";
      const lblL = document.createElement("span");
      lblL.textContent = `左：[0] 原版基准`;
      const slider = document.createElement("input");
      slider.type = "range";
      slider.min = "0";
      slider.max = "100";
      slider.value = String(state.curtainPct);
      const lblR = document.createElement("span");
      lblR.textContent = `右：[${{candIdx}}] ${{candVar.label}} (${{state.curtainPct}}%)`;
      ctrl.appendChild(lblL);
      ctrl.appendChild(slider);
      ctrl.appendChild(lblR);

      const box = document.createElement("div");
      box.className = "curtain-box";
      const imgCand = document.createElement("img");
      imgCand.className = "layer-cand";
      imgCand.src = candSrc;
      imgCand.alt = candVar.label;
      imgCand.draggable = false;

      const overlay = document.createElement("div");
      overlay.className = "curtain-overlay";
      const imgBase = document.createElement("img");
      imgBase.className = "layer-base";
      imgBase.src = baseSrc;
      imgBase.alt = baseVar.label;
      imgBase.draggable = false;
      overlay.appendChild(imgBase);

      const divider = document.createElement("div");
      divider.className = "curtain-divider";

      const badgeL = document.createElement("div");
      badgeL.className = "curtain-badge left";
      badgeL.textContent = `[0] ${{baseVar.label}}`;
      const badgeR = document.createElement("div");
      badgeR.className = "curtain-badge right";
      badgeR.textContent = `[${{candIdx}}] ${{candVar.label}}`;

      function updateCurtain(pct) {{
        const clamped = Math.max(0, Math.min(100, Math.round(pct)));
        state.curtainPct = clamped;
        slider.value = String(clamped);
        overlay.style.clipPath = `inset(0 ${{100 - clamped}}% 0 0)`;
        divider.style.left = clamped + "%";
        lblR.textContent = `右：[${{candIdx}}] ${{candVar.label}} (${{clamped}}%)`;
      }}

      slider.addEventListener("input", () => updateCurtain(Number(slider.value)));

      let activePointerId = null;
      function setFromClientX(clientX) {{
        const rect = box.getBoundingClientRect();
        if (rect.width <= 0) return;
        updateCurtain(((clientX - rect.left) / rect.width) * 100);
      }}
      box.addEventListener("pointerdown", (e) => {{
        activePointerId = e.pointerId;
        if (box.setPointerCapture) {{
          try {{ box.setPointerCapture(e.pointerId); }} catch (_) {{}}
        }}
        setFromClientX(e.clientX);
      }});
      box.addEventListener("pointermove", (e) => {{
        if (activePointerId === e.pointerId) setFromClientX(e.clientX);
      }});
      function endCurtain(e) {{
        if (activePointerId !== e.pointerId) return;
        activePointerId = null;
        if (box.releasePointerCapture) {{
          try {{
            if (!box.hasPointerCapture || box.hasPointerCapture(e.pointerId)) {{
              box.releasePointerCapture(e.pointerId);
            }}
          }} catch (_) {{}}
        }}
      }}
      box.addEventListener("pointerup", endCurtain);
      box.addEventListener("pointercancel", endCurtain);

      box.appendChild(imgCand);
      box.appendChild(overlay);
      box.appendChild(divider);
      box.appendChild(badgeL);
      box.appendChild(badgeR);
      shell.appendChild(ctrl);
      shell.appendChild(box);
      elStage.appendChild(shell);
      updateCurtain(state.curtainPct);
    }}
  }}

  window.addEventListener("keydown", (e) => {{
    if (e.target && (e.target.tagName === "INPUT" || e.target.tagName === "TEXTAREA")) return;
    if (e.key === "ArrowLeft") {{
      e.preventDefault();
      stepVariant(-1);
    }} else if (e.key === "ArrowRight") {{
      e.preventDefault();
      stepVariant(1);
    }} else if (e.key === " " || e.key === "0") {{
      e.preventDefault();
      toggleBaseline();
    }} else if (e.key >= "1" && e.key <= "9") {{
      const idx = Number(e.key) - 1;
      if (idx < GALLERY_DATA.scenes.length) {{
        e.preventDefault();
        selectScene(idx);
      }}
    }} else if (e.key === "v" || e.key === "V") {{
      e.preventDefault();
      setMode(modes[(modes.indexOf(state.mode) + 1) % modes.length]);
    }} else if (e.key === "z" || e.key === "Z") {{
      e.preventDefault();
      cycleZoom();
    }}
  }});

  buildBars();
  render();
}})();
</script>
</body>
</html>
"""


def _print_gate_errors(errors: list[str]) -> None:
    print("[FONT GALLERY GATE BLOCKED] 字体实机对照画廊门禁未通过，未生成 HTML：", file=sys.stderr)
    for err in errors:
        print(f"  * {err}", file=sys.stderr)


def _print_stdout_summary(
    spec: GallerySpec,
    out_html: Path,
    metrics: MetricsSummary | None,
    *,
    allow_hard_defects: bool,
    mobile_md: Path | None = None,
    mobile_stats: dict[str, int] | None = None,
) -> None:
    base = spec.variants[0]
    cands = spec.variants[1:]
    print(f"[OK] 已生成字体实机对照画廊: {out_html}")
    if mobile_md is not None:
        crop_desc = (
            f"（含 {mobile_stats['cropped_scenes']} 个场景 1:1 特写共 {mobile_stats['crop_images']} 张 + 全屏 {mobile_stats['full_scenes']} 场景）"
            if mobile_stats and mobile_stats.get("cropped_scenes")
            else f"（全屏 {len(spec.scenes)} 场景）"
        )
        print(f"[OK] 已导出手机图文轮播 Markdown: {mobile_md} {crop_desc}")
    print(f"  原版基准 [0]: {base.id} ({base.label})")
    if spec.baseline_style:
        print(f"  原版字族锚点: {spec.baseline_style}")
    else:
        print("  [建议] 未指定 baseline_style：推荐补填 --baseline-style（或 spec.baseline_style）与各候选 match_reason，正向锚定原版字族并亮出同源依据。")
    print(f"  候选方案 ({len(cands)}): " + ", ".join(f"[{i}] {v.id}" for i, v in enumerate(cands, 1)))
    for i, v in enumerate(cands, 1):
        if v.match_reason:
            print(f"    [{i}] {v.id} 同源依据: {v.match_reason}")
    print(
        f"  场景 ({len(spec.scenes)}): "
        + ", ".join(f"{s.id}({s.width}x{s.height})" for s in spec.scenes)
    )
    if metrics is not None:
        print(
            f"  [audit_font_metrics 摘要] 候选={metrics.candidate_count}, "
            f"硬伤={len(metrics.hard_defects)}{' (已放行)' if (metrics.hard_defects and allow_hard_defects) else ''}, "
            f"软告警={len(metrics.warnings)}, 许可提示={len(metrics.license_notices)}"
        )
        for item in metrics.hard_defects:
            print(f"    [HARD-DEFECT] [{item.label}] {item.message}")
        for item in metrics.warnings:
            print(f"    [WARN] [{item.label}] {item.message}")
        for ln in metrics.license_notices:
            print(f"    [LICENSE/{ln.hint}] [{ln.label}] {ln.note}")
    print("  [提示] 字体视觉选型最终拍板归用户，请由用户在浏览器中同界面切换对照后定稿。")


def main(argv: list[str] | None = None) -> int:
    _ensure_utf8_stdio()
    parser = argparse.ArgumentParser(
        description="跨引擎字体实机对照画廊生成器与硬门禁（纯标准库、离线单文件 HTML）。"
    )
    src_group = parser.add_mutually_exclusive_group(required=True)
    src_group.add_argument("--spec", type=Path, help="显式画廊清单 JSON 路径")
    src_group.add_argument("--from-dir", type=Path, help="按 `<dir>/<variant_id>/<scene>.{png,jpg,jpeg,webp}` 约定的截图目录")

    parser.add_argument("--baseline", default=None, help="显式指定原版原文基准方案 id（未指定时 `--from-dir` 自动识别 `00_` 前缀）")
    parser.add_argument(
        "--baseline-style",
        default=None,
        help="可选：锚定原版主字体字族与结构气质（如 '方角几何科技无衬线 · TitilliumWeb'）；设置后要求每个非基准候选均提供非空 match_reason",
    )
    parser.add_argument("--title", default=None, help="自定义画廊页面标题")
    parser.add_argument(
        "--metrics-json",
        type=Path,
        action="append",
        default=[],
        help="可选：传入 `audit_font_metrics.py --out-json` 产物（可重复指定）",
    )
    parser.add_argument("--out", type=Path, required=True, help="输出离线对照画廊 HTML 路径")
    parser.add_argument("--min-width", type=int, default=DEFAULT_MIN_WIDTH, help=f"最小允许截图宽度（默认 {DEFAULT_MIN_WIDTH}，防缩略图）")
    parser.add_argument("--embed", action="store_true", help="将图片以 base64 内嵌至 HTML（默认使用相对路径）")
    parser.add_argument(
        "--allow-hard-defects",
        action="store_true",
        help="显式放行 `--metrics-json` 中的硬伤（缺字/绕向异常），放行后仍在顶部红框强制显示",
    )
    parser.add_argument(
        "--export-mobile-md",
        type=Path,
        default=None,
        help="可选：同步导出手机/客户端图文轮播 Markdown（`carousel` + `<!-- slide -->`，原版排首位并透传体检摘要）",
    )
    parser.add_argument(
        "--mobile-img-dir",
        type=Path,
        default=None,
        help="可选：搭配 `--export-mobile-md` 拷贝全屏图到指定目录，并将 1:1 特写图输出到 `<dir>/crops/`",
    )
    parser.add_argument(
        "--mobile-abs-paths",
        action="store_true",
        help="可选：在导出的手机图文 Markdown 中使用绝对路径（适配客户端 Artifact 图片嵌入规范）",
    )
    parser.add_argument(
        "--crop",
        action="append",
        default=[],
        help="可选：为场景指定 1:1 放大特写裁切框 `<scene_id>=x0,y0,x1,y1>`（可重复；亦可在 spec 的 scene 中写 `crop: [x0,y0,x1,y1]`；仅裁切时按需使用 Pillow）",
    )
    args = parser.parse_args(argv)

    if args.spec is not None:
        spec, load_errors = load_spec_json(
            args.spec,
            baseline_override=args.baseline,
            title_override=args.title,
            baseline_style_override=args.baseline_style,
        )
    else:
        spec, load_errors = load_from_directory(
            args.from_dir,
            baseline_override=args.baseline,
            title_override=args.title,
            baseline_style_override=args.baseline_style,
        )

    if load_errors or spec is None:
        _print_gate_errors(load_errors or ["无法加载画廊输入"])
        return GATE_EXIT_CODE

    if args.crop:
        crop_errors = apply_cli_crops(spec, args.crop)
        if crop_errors:
            _print_gate_errors(crop_errors)
            return GATE_EXIT_CODE

    metrics: MetricsSummary | None = None
    if args.metrics_json:
        metrics, m_errors = parse_metrics_json_files(args.metrics_json)
        if m_errors:
            _print_gate_errors(m_errors)
            return GATE_EXIT_CODE

    probed, gate_errors = validate_and_probe(
        spec,
        min_width=args.min_width,
        metrics=metrics,
        allow_hard_defects=args.allow_hard_defects,
    )
    if gate_errors:
        _print_gate_errors(gate_errors)
        return GATE_EXIT_CODE

    pil_image_mod = None
    has_crops = any(s.crop is not None for s in spec.scenes)
    if args.export_mobile_md is not None and has_crops:
        try:
            pil_image_mod = _import_pil_image()
        except ImportError:
            _print_gate_errors([
                "启用了 `--crop` / `scene.crop` 1:1 特写裁切，需要 Pillow（`pip install pillow`），当前 Python 环境未安装；"
                "若无需特写裁切，可去掉 `--crop` 以纯标准库模式导出 `--export-mobile-md`。"
            ])
            return GATE_EXIT_CODE

    out_html = args.out
    html_text = build_gallery_html(
        spec,
        probed,
        out_html,
        embed=args.embed,
        metrics=metrics,
        allow_hard_defects=args.allow_hard_defects,
    )
    out_html.parent.mkdir(parents=True, exist_ok=True)
    out_html.write_text(html_text, encoding="utf-8", newline="\n")

    mobile_stats: dict[str, int] | None = None
    if args.export_mobile_md is not None:
        mobile_stats = export_mobile_markdown(
            spec,
            probed,
            args.export_mobile_md,
            out_html,
            metrics=metrics,
            allow_hard_defects=args.allow_hard_defects,
            mobile_img_dir=args.mobile_img_dir,
            mobile_abs_paths=args.mobile_abs_paths,
            pil_image_mod=pil_image_mod,
        )

    _print_stdout_summary(
        spec,
        out_html,
        metrics,
        allow_hard_defects=args.allow_hard_defects,
        mobile_md=args.export_mobile_md,
        mobile_stats=mobile_stats,
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
