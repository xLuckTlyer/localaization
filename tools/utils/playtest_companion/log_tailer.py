#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""log_tailer.py — 只读非阻塞游戏日志增量/末尾采样器与报错关键词计数。"""

from __future__ import annotations

import os
from pathlib import Path
import re
import threading
from typing import Any, Mapping

from playtest_companion.config import expand_windows_path

ERROR_KEYWORDS: tuple[str, ...] = (
    "ERROR",
    "Exception",
    "NullReference",
    "SCRIPT ERROR",
    "Missing",
)

_ERROR_KEYWORD_RE = re.compile(
    r"(?:SCRIPT\s+ERROR|NullReference|Exception|ERROR|Missing)",
    re.IGNORECASE,
)


def count_error_keyword_hits(text: str) -> int:
    """统计日志片段中命中常见报错关键词的行数（不区分大小写）。"""
    if not text:
        return 0
    return sum(1 for line in text.splitlines() if _ERROR_KEYWORD_RE.search(line))


def _trim_lines_and_bytes(text: str, tail_lines: int, max_bytes: int) -> tuple[str, int]:
    """裁剪为末尾不超过 `tail_lines` 行且 UTF-8 字节数不超过 `max_bytes` 的最新片段。"""
    if not text:
        return "", 0
    lines = text.splitlines()
    if tail_lines > 0 and len(lines) > tail_lines:
        lines = lines[-tail_lines:]

    if max_bytes > 0:
        kept: list[str] = []
        used = 0
        for line in reversed(lines):
            encoded = (line + "\n").encode("utf-8")
            if used + len(encoded) > max_bytes:
                if not kept:
                    # 单行本身超过预算，截断保留末尾字节
                    clipped = encoded[-max_bytes:].decode("utf-8", errors="ignore").rstrip("\r\n")
                    if clipped:
                        kept.append(clipped)
                break
            kept.append(line)
            used += len(encoded)
        lines = list(reversed(kept))

    if not lines:
        return "", 0
    return "\n".join(lines) + "\n", len(lines)


class LogTailer:
    """按路径记忆上次采样 `(size, mtime_ns)`，支持 `tail` / `delta` / `unchanged` 采样。"""

    def __init__(self) -> None:
        self._state: dict[str, tuple[int, int]] = {}
        self._lock = threading.RLock()

    def reset(self) -> None:
        with self._lock:
            self._state.clear()

    def sample_file(
        self,
        path: Path,
        source_name: str,
        tail_lines: int = 60,
        max_bytes: int = 65536,
    ) -> dict[str, Any]:
        """只读采样单个日志文件，任何 I/O 错误均安全降级并返回 `error` 字段。"""
        key = os.path.normcase(os.path.abspath(os.fspath(path)))
        try:
            st = os.stat(path)
        except FileNotFoundError:
            return {
                "source": source_name,
                "mode": "missing",
                "lines": 0,
                "error_keyword_hits": 0,
                "content": "",
                "error": f"日志文件不存在: {path}",
            }
        except OSError as exc:
            return {
                "source": source_name,
                "mode": "error",
                "lines": 0,
                "error_keyword_hits": 0,
                "content": "",
                "error": f"无法访问日志文件 {path}: {exc}",
            }

        size = int(st.st_size)
        mtime_ns = int(st.st_mtime_ns)
        with self._lock:
            prev = self._state.get(key)

            if prev is not None and size == prev[0] and mtime_ns == prev[1]:
                return {
                    "source": source_name,
                    "mode": "unchanged",
                    "lines": 0,
                    "error_keyword_hits": 0,
                    "content": "",
                    "error": None,
                }

            try:
                with open(path, "rb") as fh:
                    if prev is None or size < prev[0] or size == prev[0]:
                        mode = "tail"
                        read_window = max(max_bytes, tail_lines * 512, 4096)
                        start_offset = max(0, size - read_window)
                        fh.seek(start_offset)
                        raw_bytes = fh.read()
                        if start_offset > 0:
                            nl = raw_bytes.find(b"\n")
                            if nl != -1:
                                raw_bytes = raw_bytes[nl + 1 :]
                    else:
                        mode = "delta"
                        prev_size = prev[0]
                        delta_bytes = size - prev_size
                        if max_bytes > 0 and delta_bytes > max_bytes:
                            start_offset = size - max_bytes
                            fh.seek(start_offset)
                            raw_bytes = fh.read()
                            nl = raw_bytes.find(b"\n")
                            if nl != -1:
                                raw_bytes = raw_bytes[nl + 1 :]
                        else:
                            fh.seek(prev_size)
                            raw_bytes = fh.read(delta_bytes)
            except OSError as exc:
                return {
                    "source": source_name,
                    "mode": "error",
                    "lines": 0,
                    "error_keyword_hits": 0,
                    "content": "",
                    "error": f"读取日志文件失败 {path}: {exc}",
                }

            self._state[key] = (size, mtime_ns)
        decoded = raw_bytes.decode("utf-8", errors="replace")
        content, line_count = _trim_lines_and_bytes(decoded, tail_lines=tail_lines, max_bytes=max_bytes)
        if not content:
            return {
                "source": source_name,
                "mode": "unchanged" if mode == "delta" else mode,
                "lines": 0,
                "error_keyword_hits": 0,
                "content": "",
                "error": None,
            }

        return {
            "source": source_name,
            "mode": mode,
            "lines": line_count,
            "error_keyword_hits": count_error_keyword_hits(content),
            "content": content,
            "error": None,
        }

    def sample_sources(
        self,
        log_sources: list[dict[str, Any]] | None,
        default_tail_lines: int = 60,
        max_bytes: int = 65536,
        env: Mapping[str, str] | None = None,
    ) -> dict[str, Any]:
        """按游戏配置采样全部日志源，绝不因日志缺失或锁定抛异常阻断截图。"""
        sources = [s for s in (log_sources or []) if isinstance(s, dict) and str(s.get("path") or "").strip()]
        if not sources:
            return {
                "source": None,
                "mode": "none",
                "lines": 0,
                "error_keyword_hits": 0,
                "content": "",
                "error": None,
            }

        results: list[dict[str, Any]] = []
        for idx, src in enumerate(sources):
            name = str(src.get("name") or f"log_{idx + 1}").strip()
            raw_path = str(src.get("path") or "").strip()
            expanded = expand_windows_path(raw_path, env=env)
            tail_lines = int(src.get("tail_lines") or default_tail_lines)
            results.append(
                self.sample_file(
                    path=Path(expanded),
                    source_name=name,
                    tail_lines=tail_lines,
                    max_bytes=max_bytes,
                )
            )

        if len(results) == 1:
            return results[0]

        active = [r for r in results if r["error"] is None]
        if not active:
            first = results[0]
            combined_err = "; ".join(r["error"] for r in results if r["error"])
            return {
                "source": ",".join(r["source"] for r in results),
                "mode": first["mode"],
                "lines": 0,
                "error_keyword_hits": 0,
                "content": "",
                "error": combined_err,
            }

        with_content = [r for r in active if r["content"]]
        if not with_content:
            return {
                "source": ",".join(r["source"] for r in active),
                "mode": "unchanged",
                "lines": 0,
                "error_keyword_hits": 0,
                "content": "",
                "error": None,
            }

        if len(with_content) == 1:
            return with_content[0]

        chunks: list[str] = []
        total_lines = 0
        total_hits = 0
        modes: list[str] = []
        for item in with_content:
            chunks.append(f"=== [{item['source']}] ({item['mode']}) ===\n{item['content']}")
            total_lines += int(item["lines"])
            total_hits += int(item["error_keyword_hits"])
            modes.append(str(item["mode"]))

        combined_text = "\n".join(chunks)
        encoded = combined_text.encode("utf-8")
        if max_bytes > 0 and len(encoded) > max_bytes:
            combined_text = encoded[-max_bytes:].decode("utf-8", errors="ignore")
        mode = "delta" if all(m == "delta" for m in modes) else "tail"
        return {
            "source": ",".join(item["source"] for item in with_content),
            "mode": mode,
            "lines": total_lines,
            "error_keyword_hits": total_hits,
            "content": combined_text,
            "error": None,
        }
