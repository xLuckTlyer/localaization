#!/usr/bin/env python3
# -*- coding: utf-8 -*-
r"""用三列 TSV 修订工作副本中的 CSV、Ink 或 .gdc 字面量。

首列分别是 key、id 或 string，后两列是 old_zh 和 new_zh。裸制表符分隔，
引号属于正文。旧值不符时停止；重复执行前请恢复副本。额外标题替换需显式启用。"""

from __future__ import annotations

import argparse
import csv
import json
import os
import subprocess
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import godot_res as G  # noqa: E402
import repack_ink as R  # noqa: E402
from apply_ink_zh import parse_path, dumps, get_at, find_ink_res  # noqa: E402

HERE = os.path.dirname(os.path.abspath(__file__))


def unescape(s: str) -> str:
    """反转义 `\\r`/`\\n`/`\\t`（与 gdc_replace_strings.unescape 同口径）。"""
    return s.replace("\\r", "\r").replace("\\n", "\n").replace("\\t", "\t")


def read_revise_tsv(path: str):
    """裸制表符切分 -> (header, [(col0, col1, col2, line_no)])。"""
    with open(path, encoding="utf-8-sig", newline="") as fh:
        lines = fh.read().split("\n")
    header = lines[0].rstrip("\r").split("\t")
    rows = []
    for n, line in enumerate(lines[1:], 2):
        line = line.rstrip("\r")
        if not line.strip():
            continue
        cols = line.split("\t")
        if len(cols) != 3:
            raise SystemExit(f"{path}:{n}: expected 3 tab fields, got {len(cols)}")
        rows.append((cols[0], cols[1], cols[2], n))
    return header, rows


# --------------------------------------------------------------- 1) csv 修订

def apply_csv(a) -> dict:
    rev_path = os.path.join(a.corpus, "mt", "revise_csv_zh.tsv")
    header, rows = read_revise_tsv(rev_path)

    full_path = os.path.join(a.staging, "localization_full_zh.csv")
    with open(full_path, encoding="utf-8", newline="") as fh:
        full = list(csv.DictReader(fh))
    by_key = {r["keys"]: r for r in full}

    applied, noop, esc_used, bad = [], [], [], []
    for key, old, new, line in rows:
        row = by_key.get(key)
        if row is None:
            bad.append({"key": key, "line": line, "why": "key not in table"})
            continue
        cur = row["zh"]
        if cur == old:
            row["zh"] = new
        elif cur == unescape(old):
            row["zh"] = unescape(new)
            esc_used.append(key)
        else:
            bad.append({"key": key, "line": line, "why": "old_zh mismatch",
                        "cur": cur[:60], "old": old[:60]})
            continue
        if row["zh"] == cur:
            noop.append(key)
        applied.append(key)
    if bad:
        raise SystemExit(f"csv revisions failed: {json.dumps(bad, ensure_ascii=False)}")

    extra = None
    if a.extra_help_title:
        row = by_key["UI_HELP_TITLE"]
        old, new = "[b]Help: {topic}[/b]", "[b]帮助：{topic}[/b]"
        if row["zh"] != old:
            raise SystemExit(f"extra UI_HELP_TITLE: expected {old!r}, got {row['zh']!r}")
        row["zh"] = new
        extra = {"key": "UI_HELP_TITLE", "old": old, "new": new}

    # 全量表：固定列序，所有字段加引号。
    with open(full_path, "w", encoding="utf-8", newline="") as fh:
        w = csv.writer(fh, quoting=csv.QUOTE_ALL, lineterminator="\n")
        w.writerow(["keys", "en", "zh"])
        for r in full:
            w.writerow([r["keys"], r["en"], r["zh"]])

    # 3b) 编译工程两列 csv（keys,en，en 列即 zh 值）
    proj_csv = os.path.join(a.staging, "godot_proj", "localization", "localization.csv")
    with open(proj_csv, "w", encoding="utf-8", newline="") as fh:
        w = csv.writer(fh, quoting=csv.QUOTE_ALL, lineterminator="\n")
        w.writerow(["keys", "en"])
        for r in full:
            w.writerow([r["keys"], r["zh"]])

    # 回读校验：按 key 断言新值落盘
    back = list(csv.DictReader(open(full_path, encoding="utf-8")))
    got = {r["keys"]: r["zh"] for r in back}
    verify_bad = [k for k in applied if got[k] != by_key[k]["zh"]]
    return {
        "tsv": os.path.relpath(rev_path, a.root).replace("\\", "/"),
        "rows": len(rows),
        "applied": len(applied),
        "noop_new_equals_old": len(noop),
        "unescape_matches": esc_used,
        "extra": extra,
        "full_csv": os.path.relpath(full_path, a.root).replace("\\", "/"),
        "full_csv_rows": len(back),
        "proj_csv": os.path.relpath(proj_csv, a.root).replace("\\", "/"),
        "readback_mismatches": verify_bad,
    }


# --------------------------------------------------------------- 2) ink 修订

def apply_ink(a) -> dict:
    rev_path = os.path.join(a.corpus, "mt", "revise_ink_zh.tsv")
    header, rows = read_revise_tsv(rev_path)

    id2path = {}
    with open(os.path.join(a.corpus, "narrative_en.jsonl"), encoding="utf-8") as fh:
        for line in fh:
            r = json.loads(line)
            id2path[r["id"]] = r["path"]

    work_json = os.path.join(a.build, "Main.ink.json")
    doc = json.load(open(work_json, encoding="utf-8"))

    applied, bad = [], []
    for rid_s, old, new, line in rows:
        rid = int(rid_s)
        path = id2path.get(rid)
        if path is None:
            bad.append({"id": rid, "line": line, "why": "no path for id"})
            continue
        cur = get_at(doc, path)
        if cur != "^" + old:
            bad.append({"id": rid, "path": path, "why": "old_zh mismatch",
                        "cur": cur[:60], "old": old[:60]})
            continue
        segs = parse_path(path)
        holder = doc
        for s in segs[:-1]:
            holder = holder[s]
        holder[segs[-1]] = "^" + new
        applied.append(rid)
    if bad:
        raise SystemExit(f"ink revisions failed: {json.dumps(bad, ensure_ascii=False)}")

    with open(work_json, "wb") as fh:
        fh.write(dumps(doc))

    ink_res = find_ink_res(a.tree)

    build = R.build(ink_res, work_json, ink_res)
    info = G.parse_resource_file(ink_res)
    payload = info["resources"][0]["props"]["json"][1].encode("utf-8")
    readback_ok = payload == open(work_json, "rb").read()
    doc2 = json.loads(payload.decode("utf-8"))
    verify_bad = []
    for rid_s, old, new, line in rows:
        rid = int(rid_s)
        if get_at(doc2, id2path[rid]) != "^" + new:
            verify_bad.append(rid)

    return {
        "tsv": os.path.relpath(rev_path, a.root).replace("\\", "/"),
        "rows": len(rows),
        "applied": len(applied),
        "work_json": os.path.relpath(work_json, a.root).replace("\\", "/"),
        "out_res": os.path.relpath(ink_res, a.root).replace("\\", "/"),
        "out_res_bytes": build["out_bytes"],
        "readback_payload_ok": readback_ok,
        "readback_mismatches": verify_bad,
    }


# --------------------------------------------------------- 3) hardcoded 修订

def apply_hardcoded(a) -> dict:
    rev_path = os.path.join(a.corpus, "mt", "revise_hardcoded_zh.tsv")
    header, rows = read_revise_tsv(rev_path)

    # gdc_replace_strings.py 的映射键必须是「tree 里该常量的现值」= old_zh
    map_path = os.path.join(a.build, "_revise_hardcoded_map.tsv")
    with open(map_path, "w", encoding="utf-8", newline="\n") as fh:
        fh.write("string\tzh\n")
        for _literal, old, new, _line in rows:
            fh.write(f"{old}\t{new}\n")

    # 以修订前的工作树为基准检查旧译文是否存在。
    snap = os.path.join(a.build, "revise", "_pre_gdc_snapshot")
    if os.path.isdir(snap):
        import shutil
        shutil.rmtree(snap)
    import glob
    import shutil
    for src in glob.glob(os.path.join(a.tree, "**", "*.gdc"), recursive=True):
        rel = os.path.relpath(src, a.tree)
        dst = os.path.join(snap, rel)
        os.makedirs(os.path.dirname(dst), exist_ok=True)
        shutil.copy2(src, dst)

    report_path = os.path.join(a.build, "_revise_hardcoded_report.json")
    cp = subprocess.run([sys.executable,
                         os.path.join(HERE, "gdc_replace_strings.py"),
                         "--tree", a.tree, "--source", snap,
                         "--tsv", map_path, "--report", report_path],
                        capture_output=True, text=True)
    report = json.load(open(report_path, encoding="utf-8"))
    return {
        "tsv": os.path.relpath(rev_path, a.root).replace("\\", "/"),
        "map_tsv": os.path.relpath(map_path, a.root).replace("\\", "/"),
        "rows": len(rows),
        "returncode": cp.returncode,
        "stdout_tail": cp.stdout.strip().splitlines()[-1:] if cp.stdout else [],
        "stderr_tail": cp.stderr.strip().splitlines()[-2:] if cp.stderr else [],
        "report": os.path.relpath(report_path, a.root).replace("\\", "/"),
        "entries_replaced_total": report["entries_replaced_total"],
        "files_patched": report["files_patched"],
        "all_diffs_ok": report["all_diffs_ok"],
        "targets_missing_from_tree": report["targets_missing_from_tree"],
        "targets_still_present": report["targets_still_present"],
        "pairs_applied": report["pairs_applied"],
        "per_file_replaced": {f["file"]: f["replaced"] for f in report["per_file"]
                              if f["replaced"]},
    }


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--root", default=".", help="报告中的相对路径基准")
    ap.add_argument("--corpus", default=os.path.join("work", "corpus"))
    ap.add_argument("--staging", default=os.path.join("work", "build_zh", "staging"))
    ap.add_argument("--build", default=os.path.join("work", "build_zh"))
    ap.add_argument("--tree", default=os.path.join("work", "build_zh", "tree"))
    ap.add_argument("--step", choices=["csv", "ink", "hardcoded", "all"], default="all")
    ap.add_argument("--extra-help-title", action="store_true", help="应用自定义帮助标题修订")
    ap.add_argument("--no-extra-help-title", dest="extra_help_title",
                    action="store_false")
    ap.add_argument("--report", default=os.path.join("work", "build_zh",
                                                     "_revise_apply_report.json"))
    a = ap.parse_args(argv)

    out = {"tsv_dir": a.corpus}
    if a.step in ("csv", "all"):
        out["csv"] = apply_csv(a)
    if a.step in ("ink", "all"):
        out["ink"] = apply_ink(a)
    if a.step in ("hardcoded", "all"):
        out["hardcoded"] = apply_hardcoded(a)
    with open(a.report, "w", encoding="utf-8", newline="\n") as fh:
        json.dump(out, fh, ensure_ascii=False, indent=2)
    print(json.dumps(out, ensure_ascii=False, indent=2))
    ok = True
    if "csv" in out:
        ok &= not out["csv"]["readback_mismatches"]
    if "ink" in out:
        ok &= out["ink"]["readback_payload_ok"] and not out["ink"]["readback_mismatches"]
    if "hardcoded" in out:
        ok &= (out["hardcoded"]["returncode"] == 0
               and out["hardcoded"]["all_diffs_ok"]
               and not out["hardcoded"]["targets_missing_from_tree"]
               and not out["hardcoded"]["targets_still_present"])
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
