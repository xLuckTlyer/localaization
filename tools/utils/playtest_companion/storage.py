#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""storage.py — .gitignore 防误入库校验、按日落盘双图、日志增量、issues.jsonl(v1) 与 INDEX.md 维护。"""

from __future__ import annotations

from datetime import datetime
import json
from pathlib import Path
import re
import subprocess
from typing import Any

from playtest_companion.editor_ui import render_annotations, summarize_annotations

SCHEMA_VERSION = 1
_SEQ_FILE_RE = re.compile(r"^(\d+)_")
_ID_SEQ_RE = re.compile(r"-(\d+)$")


class GitSafetyError(RuntimeError):
    """目标反馈目录位于 Git 跟踪区且未被 .gitignore 忽略时抛出。"""


def _nearest_existing_dir(path: Path) -> Path | None:
    current = Path(path).resolve(strict=False)
    for candidate in (current, *current.parents):
        if candidate.is_dir():
            return candidate
    return None


def check_git_ignored(path: Path) -> dict[str, Any]:
    """检测目标目录是否处于 Git 跟踪区内；若在仓库内但未被忽略则返回 safe=False。"""
    target = Path(path).resolve(strict=False)
    probe_dir = _nearest_existing_dir(target)
    if probe_dir is None:
        return {
            "in_git_repo": False,
            "ignored": True,
            "safe": True,
            "repo_root": None,
            "reason": "目标路径无已存在上级目录，按非 Git 仓库处理",
        }

    try:
        top = subprocess.run(
            ["git", "-C", str(probe_dir), "rev-parse", "--show-toplevel"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            shell=False,
            timeout=10,
        )
    except OSError as exc:
        return {
            "in_git_repo": False,
            "ignored": True,
            "safe": True,
            "repo_root": None,
            "reason": f"未检测到 git 可执行文件，跳过仓库校验 ({exc})",
        }

    if top.returncode != 0 or not top.stdout.strip():
        return {
            "in_git_repo": False,
            "ignored": True,
            "safe": True,
            "repo_root": None,
            "reason": "目录不在 Git 仓库内",
        }

    repo_root = Path(top.stdout.strip()).resolve(strict=False)
    try:
        rel_dir = target.relative_to(repo_root)
    except ValueError:
        return {
            "in_git_repo": False,
            "ignored": True,
            "safe": True,
            "repo_root": None,
            "reason": "目标路径位于 Git 仓库根之外",
        }

    # 检查目录本身及目录内将写入的 issues.jsonl，兼容 `<dir>/**` 与 `<dir>/` 两种规则
    rel_probe_file = (rel_dir / "issues.jsonl").as_posix()
    rel_probe_dir = rel_dir.as_posix()
    for probe in (rel_probe_file, rel_probe_dir):
        chk = subprocess.run(
            ["git", "-C", str(repo_root), "check-ignore", "-q", "--", probe],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            shell=False,
            timeout=10,
        )
        if chk.returncode == 0:
            return {
                "in_git_repo": True,
                "ignored": True,
                "safe": True,
                "repo_root": str(repo_root),
                "reason": f"已被 .gitignore 忽略（{probe}）",
            }
        if chk.returncode not in (0, 1):
            return {
                "in_git_repo": True,
                "ignored": False,
                "safe": False,
                "repo_root": str(repo_root),
                "reason": f"git check-ignore 执行异常 (exit={chk.returncode}): {chk.stderr.strip()}",
            }

    return {
        "in_git_repo": True,
        "ignored": False,
        "safe": False,
        "repo_root": str(repo_root),
        "reason": f"目录位于 Git 仓库 {repo_root} 内且未被 .gitignore 忽略，拒绝静默写入跟踪目录: {target}",
    }


def get_day_dir(feedback_root: Path, captured_at: datetime | None = None) -> Path:
    dt = captured_at or datetime.now().astimezone()
    return Path(feedback_root) / dt.strftime("%Y-%m-%d")


def next_sequence_number(day_dir: Path) -> int:
    """扫描当日已有 issues.jsonl、images/ 与 logs/，保证重启续编永不覆盖既有序号。"""
    max_seq = 0
    jsonl_path = day_dir / "issues.jsonl"
    if jsonl_path.is_file():
        try:
            for line in jsonl_path.read_text(encoding="utf-8-sig").splitlines():
                line = line.strip()
                if not line:
                    continue
                try:
                    rec = json.loads(line)
                except json.JSONDecodeError:
                    continue
                rec_id = str(rec.get("id") or "")
                m = _ID_SEQ_RE.search(rec_id)
                if m:
                    max_seq = max(max_seq, int(m.group(1)))
        except OSError:
            pass

    for sub in ("images", "logs"):
        sub_dir = day_dir / sub
        if sub_dir.is_dir():
            for entry in sub_dir.iterdir():
                m = _SEQ_FILE_RE.match(entry.name)
                if m:
                    max_seq = max(max_seq, int(m.group(1)))

    return max_seq + 1


def _escape_md_cell(text: str) -> str:
    return text.replace("\\", "\\\\").replace("|", "\\|").replace("\r\n", " ").replace("\n", " ").strip()


def rebuild_index_md(day_dir: Path) -> Path:
    """依据当日 `issues.jsonl` 重新生成轻量 `INDEX.md` 速览表。"""
    jsonl_path = day_dir / "issues.jsonl"
    records: list[dict[str, Any]] = []
    if jsonl_path.is_file():
        for line in jsonl_path.read_text(encoding="utf-8-sig").splitlines():
            line = line.strip()
            if not line:
                continue
            try:
                rec = json.loads(line)
                if isinstance(rec, dict):
                    records.append(rec)
            except json.JSONDecodeError:
                continue

    date_label = day_dir.name
    games = sorted({str(r.get("game_name") or r.get("project_id") or "") for r in records if r.get("game_name") or r.get("project_id")})
    annotated_total = sum(1 for r in records if (r.get("capture") or {}).get("has_annotations"))
    log_err_total = sum(1 for r in records if int((r.get("log_capture") or {}).get("error_keyword_hits") or 0) > 0)

    lines: list[str] = [
        f"# 试玩反馈清单（{date_label}）",
        "",
        f"- **游戏**：{', '.join(games) if games else '（空）'}",
        f"- **累计条目**：{len(records)} 条（含标注 {annotated_total} 条，日志命中报错 {log_err_total} 条）",
        "- **AI 推荐排查顺序**：先通读 `issues.jsonl` 与报错日志，再按需定向打开 `annotated` 标注图（遮挡文字时再补读 `raw` 原图）。",
        "",
        "| 编号 | 时间 | 标注 | 日志报错 | 备注与画布文字 | 文件 |",
        "|---|---|---|---|---|---|",
    ]

    for rec in records:
        rec_id = str(rec.get("id") or "")
        seq_short = rec_id.split("-")[-1] if "-" in rec_id else rec_id
        captured_at = str(rec.get("captured_at") or "")
        time_part = captured_at[11:19] if len(captured_at) >= 19 else captured_at

        cap = rec.get("capture") or {}
        has_ann = bool(cap.get("has_annotations"))
        black_flag = bool(cap.get("black_frame_suspected"))
        ann_counts = rec.get("annotations_count") or {}
        ann_total = sum(int(ann_counts.get(k) or 0) for k in ("rect", "arrow", "brush", "text"))
        ann_cell = f"是 ({ann_total})" if has_ann else "无"
        if black_flag:
            ann_cell += " [疑似黑屏]"

        log_cap = rec.get("log_capture") or {}
        hits = int(log_cap.get("error_keyword_hits") or 0)
        log_mode = str(log_cap.get("mode") or "none")
        if log_cap.get("error"):
            log_cell = f"读取降级"
        elif hits > 0:
            log_cell = f"**{hits}** ({log_mode})"
        else:
            log_cell = f"0 ({log_mode})"

        note = str(rec.get("note") or "").strip()
        canvas_texts = [str(t).strip() for t in (rec.get("canvas_texts") or []) if str(t).strip()]
        summary_parts: list[str] = []
        if note:
            summary_parts.append(note)
        if canvas_texts:
            summary_parts.append("画布: " + " / ".join(canvas_texts))
        summary = _escape_md_cell(" ｜ ".join(summary_parts)) if summary_parts else "（仅截图，无备注）"

        files: list[str] = []
        if cap.get("annotated_image"):
            files.append(f"`{cap['annotated_image']}`")
        if cap.get("raw_image"):
            files.append(f"`{cap['raw_image']}`")
        if log_cap.get("tail_file"):
            files.append(f"`{log_cap['tail_file']}`")
        files_cell = " ".join(files)

        lines.append(
            f"| `{_escape_md_cell(seq_short)}` | `{_escape_md_cell(time_part)}` | "
            f"{_escape_md_cell(ann_cell)} | {log_cell} | {summary} | {files_cell} |"
        )

    index_path = day_dir / "INDEX.md"
    index_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return index_path


def save_feedback_entry(
    *,
    feedback_root: Path,
    project_id: str,
    game_name: str,
    raw_image: Any,
    window_info: dict[str, Any],
    captured_at: datetime | None = None,
    note: str = "",
    shapes: list[dict[str, Any]] | None = None,
    annotated_image: Any = None,
    capture_method: str = "PrintWindow",
    black_frame_suspected: bool = False,
    log_result: dict[str, Any] | None = None,
    enforce_git_ignore: bool = True,
) -> dict[str, Any]:
    """按设计文档 §6.2 与 §7.2(v1) 契约落盘双图、日志片段、issues.jsonl 与 INDEX.md。"""
    root = Path(feedback_root)
    if enforce_git_ignore:
        git_check = check_git_ignored(root)
        if not git_check["safe"]:
            raise GitSafetyError(git_check["reason"])

    dt = captured_at or datetime.now().astimezone()
    day_dir = get_day_dir(root, dt)
    images_dir = day_dir / "images"
    images_dir.mkdir(parents=True, exist_ok=True)

    seq = next_sequence_number(day_dir)
    seq_str = f"{seq:03d}"
    date_str = dt.strftime("%Y-%m-%d")
    issue_id = f"{date_str}-{seq_str}"

    raw_rel = f"images/{seq_str}_raw.png"
    raw_path = day_dir / raw_rel
    raw_image.save(raw_path, format="PNG")

    shape_list = list(shapes or [])
    annotations_count, canvas_texts = summarize_annotations(shape_list)
    has_annotations = len(shape_list) > 0

    annotated_rel: str | None = None
    annotated_path: Path | None = None
    if has_annotations:
        rendered = annotated_image if annotated_image is not None else render_annotations(raw_image, shape_list)
        annotated_rel = f"images/{seq_str}_annotated.png"
        annotated_path = day_dir / annotated_rel
        rendered.save(annotated_path, format="PNG")

    log_info = dict(log_result or {})
    log_content = str(log_info.get("content") or "")
    tail_rel: str | None = None
    log_path: Path | None = None
    if log_content:
        logs_dir = day_dir / "logs"
        logs_dir.mkdir(parents=True, exist_ok=True)
        tail_rel = f"logs/{seq_str}_tail.log"
        log_path = day_dir / tail_rel
        log_path.write_text(log_content, encoding="utf-8")

    log_capture: dict[str, Any] = {
        "source": log_info.get("source"),
        "tail_file": tail_rel,
        "lines": int(log_info.get("lines") or 0),
        "mode": str(log_info.get("mode") or "none"),
        "error_keyword_hits": int(log_info.get("error_keyword_hits") or 0),
    }
    if log_info.get("error"):
        log_capture["error"] = str(log_info["error"])

    client_size = window_info.get("client_size")
    if not client_size or len(client_size) != 2 or client_size[0] <= 0 or client_size[1] <= 0:
        client_size = [int(raw_image.width), int(raw_image.height)]
    else:
        client_size = [int(client_size[0]), int(client_size[1])]

    record: dict[str, Any] = {
        "schema_version": SCHEMA_VERSION,
        "id": issue_id,
        "captured_at": dt.isoformat(timespec="seconds"),
        "project_id": str(project_id),
        "game_name": str(game_name),
        "window": {
            "title": str(window_info.get("title") or ""),
            "exe": str(window_info.get("exe") or ""),
            "client_size": client_size,
            "dpi_scale": round(float(window_info.get("dpi_scale") or 1.0), 3),
        },
        "capture": {
            "method": str(capture_method),
            "raw_image": raw_rel,
            "annotated_image": annotated_rel,
            "has_annotations": has_annotations,
            "black_frame_suspected": bool(black_frame_suspected),
        },
        "note": str(note or "").strip(),
        "canvas_texts": canvas_texts,
        "annotations_count": annotations_count,
        "log_capture": log_capture,
        "status": "open",
    }

    jsonl_path = day_dir / "issues.jsonl"
    with open(jsonl_path, "a", encoding="utf-8") as fh:
        fh.write(json.dumps(record, ensure_ascii=False) + "\n")

    index_path = rebuild_index_md(day_dir)

    return {
        "seq": seq,
        "seq_str": seq_str,
        "issue_id": issue_id,
        "day_dir": day_dir,
        "raw_path": raw_path,
        "annotated_path": annotated_path,
        "log_path": log_path,
        "jsonl_path": jsonl_path,
        "index_path": index_path,
        "record": record,
    }
