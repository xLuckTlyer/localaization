#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""apply_ink_zh.py -- 把 ink 叙事机翻（`local/corpus/mt/narr_batch_*_zh.jsonl`）
按 `narrative_en.jsonl` 的 path 应用到 `Advaris_Main.ink.json` 的副本上，并写回
`local/build_zh/tree/.godot/imported/*.res`（Godot 二进制资源）。

工作方式：
  1. 读 `local/extracted/ink/Advaris_Main.ink.json`（只读原件）；
  2. 按 `path` 定位每个 `kind=narrative|choice` 文本节点，断言当前值 == `"^"+原文`
     （`^` 是 ink 文本节点类型标记，MUST 原样，见 S3 风格指南 §2.6），替换为 `"^"+译文`；
     全程序列化口径 = `json.dumps(doc, ensure_ascii=False, separators=(",", ":"))`，
     该口径已实测与原件逐字节相等（见下方 `canonical_serialization`）。
  3. 用 `repack_ink.build()`（模板补丁）重建 `.res` 写入 tree；
  4. 回读校验：解回 `.res` -> JSON，确认 1,583 个目标 path 均为译文、控制串区
     （`narrative_control_strings.txt` 的每个串按 path 逐一比对）零改动、JSON 可解析。

用法：
    python tools/apply_ink_zh.py [--tree local/build_zh/tree] [--build-dir local/build_zh]
                                 [--report PATH]

可复跑：目标 JSON 从原件重新生成（幂等），tree 里的 `.res` 被覆盖。
"""

from __future__ import annotations

import argparse
import glob
import json
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import godot_res as G  # noqa: E402
import repack_ink as R  # noqa: E402

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
CANONICAL = dict(ensure_ascii=False, separators=(",", ":"))


def dumps(doc) -> bytes:
    """与 extracted 原件逐字节一致（实测）的 JSON 序列化口径。"""
    return json.dumps(doc, **CANONICAL).encode("utf-8")


def parse_path(p: str) -> list:
    """把 `root[0][16]["c-0"][4]` / `root[2].knot[3]` 解析为 [seg, ...]。"""
    segs, i, n = [], 0, len(p)
    while i < n:
        c = p[i]
        if c == "[":
            if p[i + 1] == '"':
                j, buf = i + 2, []
                while True:
                    ch = p[j]
                    if ch == "\\":
                        buf.append(p[j:j + 2])
                        j += 2
                        continue
                    if ch == '"':
                        break
                    buf.append(ch)
                    j += 1
                segs.append(json.loads('"' + "".join(buf) + '"'))
                if p[j + 1] != "]":
                    raise ValueError(f"bad path {p!r}")
                i = j + 2
            else:
                j = p.index("]", i)
                segs.append(int(p[i + 1:j]))
                i = j + 1
        elif c == ".":
            j = i + 1
            while j < n and (p[j].isalnum() or p[j] == "_"):
                j += 1
            segs.append(p[i + 1:j])
            i = j
        else:
            j = i
            while j < n and (p[j].isalnum() or p[j] == "_"):
                j += 1
            if j == i:
                raise ValueError(f"bad path {p!r}")
            segs.append(p[i:j])
            i = j
    return segs


def get_at(doc, path: str):
    cur = doc
    for seg in parse_path(path):
        cur = cur[seg]
    return cur


def load_jsonl(path: str) -> list:
    out = []
    with open(path, encoding="utf-8") as fh:
        for line in fh:
            line = line.strip()
            if line:
                out.append(json.loads(line))
    return out


def load_targets(corpus_dir: str):
    """返回 [(id, path, en, kind)]（仅 narrative/choice）与 id->zh 映射及其来源批次。"""
    en_rows = load_jsonl(os.path.join(corpus_dir, "narrative_en.jsonl"))
    targets = [r for r in en_rows if r["kind"] in ("narrative", "choice")]
    zh, zh_src = {}, {}
    for i in range(1, 100):
        p = os.path.join(corpus_dir, "mt", f"narr_batch_{i}_zh.jsonl")
        if not os.path.exists(p):
            break
        for r in load_jsonl(p):
            if r["id"] in zh:
                raise ValueError(f"duplicate zh id {r['id']} (batch {i})")
            zh[r["id"]] = r["zh"]
            zh_src[r["id"]] = os.path.basename(p)
    return en_rows, targets, zh, zh_src


def find_ink_res(tree: str) -> str:
    pat = os.path.join(tree, ".godot", "imported", "*Main.ink.json*.res")
    hits = sorted(glob.glob(pat))
    if len(hits) != 1:
        raise SystemExit(f"expected exactly 1 ink .res under {tree}, found {hits}")
    return hits[0]


def load_control_entries(ctrl_path: str):
    """`narrative_control_strings.txt` -> [(value, path, is_key)]。"""
    entries = []
    with open(ctrl_path, encoding="utf-8") as fh:
        for line in fh:
            if line.startswith("#") or not line.strip():
                continue
            lit, _, rest = line.rstrip("\n").partition("\t# ")
            value = json.loads(lit)
            is_key = rest.endswith(" (key)")
            p = rest[:-6] if is_key else rest
            entries.append((value, p, is_key))
    return entries


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--src-ink", default=os.path.join("local", "extracted", "ink",
                                                      "Advaris_Main.ink.json"))
    ap.add_argument("--corpus", default=os.path.join("local", "corpus"))
    ap.add_argument("--tree", default=os.path.join("local", "build_zh", "tree"))
    ap.add_argument("--build-dir", default=os.path.join("local", "build_zh"))
    ap.add_argument("--report", default=os.path.join("local", "build_zh",
                                                     "_apply_ink_zh_report.json"))
    a = ap.parse_args(argv)

    _, targets, zh, zh_src = load_targets(a.corpus)

    # --- 只读原件 -----------------------------------------------------------
    with open(a.src_ink, "rb") as fh:
        src_bytes = fh.read()
    doc = json.loads(src_bytes.decode("utf-8"))
    canonical_ok = dumps(doc) == src_bytes

    # --- 应用（在内存副本上改） --------------------------------------------
    applied, noop, used_ids = 0, [], set()
    for r in targets:
        rid, path, en = r["id"], r["path"], r["text"]
        if rid not in zh:
            raise SystemExit(f"target id {rid} missing from zh batches")
        zh_text = zh[rid]
        cur = get_at(doc, path)
        if cur != "^" + en:
            raise SystemExit(f"id {rid} path {path}: expected {'^'+en!r}, got {cur!r}")
        new = "^" + zh_text
        if new != cur:
            applied += 1
        else:
            noop.append(rid)
        # 按 path 最后一段写回
        segs = parse_path(path)
        holder = doc
        for s in segs[:-1]:
            holder = holder[s]
        holder[segs[-1]] = new
        used_ids.add(rid)

    if used_ids != set(zh):
        raise SystemExit(f"unused zh ids: {sorted(set(zh) - used_ids)[:10]}")
    if applied + len(noop) != len(targets):
        raise SystemExit("count mismatch")

    # --- 写副本 JSON + 重建 .res -------------------------------------------
    os.makedirs(a.build_dir, exist_ok=True)
    out_json = os.path.join(a.build_dir, "Advaris_Main.ink.json")
    with open(out_json, "wb") as fh:
        fh.write(dumps(doc))

    ink_res = find_ink_res(a.tree)
    build = R.build(ink_res, out_json, ink_res)

    # --- 回读校验 -----------------------------------------------------------
    info = G.parse_resource_file(ink_res)
    res_json_bytes = info["resources"][0]["props"]["json"][1].encode("utf-8")
    readback_bytes_ok = res_json_bytes == open(out_json, "rb").read()
    doc2 = json.loads(res_json_bytes.decode("utf-8"))

    verify_ok, verify_bad = 0, []
    for r in targets:
        want = "^" + zh[r["id"]]
        got = get_at(doc2, r["path"])
        if got == want:
            verify_ok += 1
        else:
            verify_bad.append({"id": r["id"], "path": r["path"], "want": want, "got": got})

    # 控制串区：按 path 逐一比对（原件 vs 重建件 双口径）
    ctrl_entries = load_control_entries(os.path.join(a.corpus, "narrative_control_strings.txt"))
    ctrl_bad = []
    for value, path, is_key in ctrl_entries:
        try:
            segs = parse_path(path)
            if is_key:
                holder = doc2
                for s in segs[:-1]:
                    holder = holder[s]
                if not isinstance(holder, dict) or segs[-1] not in holder:
                    raise KeyError(path)
                got = segs[-1]
            else:
                got = get_at(doc2, path)
        except Exception as exc:  # noqa: BLE001
            ctrl_bad.append({"path": path, "is_key": is_key, "error": repr(exc)})
            continue
        if got != value:
            ctrl_bad.append({"path": path, "is_key": is_key, "want": value, "got": got})

    stats = {
        "src_ink": a.src_ink,
        "canonical_serialization": canonical_ok,
        "targets": len(targets),
        "applied": applied,
        "noop_en_equals_zh": len(noop),
        "noop_ids_sample": noop[:5],
        "zh_batches": sorted({v for v in zh_src.values()}),
        "out_json": os.path.relpath(out_json).replace("\\", "/"),
        "out_res": os.path.relpath(ink_res).replace("\\", "/"),
        "out_res_bytes": build["out_bytes"],
        "readback": {
            "res_payload_equals_written_json": readback_bytes_ok,
            "targets_ok": verify_ok,
            "targets_bad": verify_bad[:5],
            "control_entries": len(ctrl_entries),
            "control_bad": ctrl_bad[:5],
            "json_parseable": True,
        },
    }
    ok = (canonical_ok and readback_bytes_ok and not verify_bad and not ctrl_bad
          and verify_ok == len(targets))
    stats["all_ok"] = ok
    with open(a.report, "w", encoding="utf-8", newline="\n") as fh:
        json.dump(stats, fh, ensure_ascii=False, indent=2)

    print(json.dumps(stats, ensure_ascii=False, indent=2))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())