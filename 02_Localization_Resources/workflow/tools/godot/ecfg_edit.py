#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""ecfg_edit.py -- Godot 工程配置二进制（`project.binary`，magic `ECFG`）读/改/写工具。

格式（`core/config/project_settings.cpp::_load_settings_binary/_save_settings_binary`）：

    "ECFG" + u32 record_count
    per record: [u32 key_len][key UTF-8（不填充）][u32 value_len][value_blob]
    value_blob = marshalls `encode_variant`（`core/io/marshalls.cpp`）

实测（本包 36 条、结束位置 = 文件长度 2,819 B）编码口径：
    STRING : u32 type=4  + u32 字节长度 + UTF-8 字节 + 0 填充至 4B 对齐
    INT    : u32 type=2  + i32
    BOOL   : u32 type=1  + u32
（字符串编码与 `godot_res._decode_string` / `gdc_replace_strings.encode_string` 完全一致，
对原文件 `application/config/name` 逐字节复现验证通过。）

未改动的记录原样搬运其 `value_blob`（不做重编码），因此写回是「最小差分」。

用法：
    python tools/ecfg_edit.py dump  <project.binary> [--report out.json]
    python tools/ecfg_edit.py get   <project.binary> <key>
    python tools/ecfg_edit.py set   <project.binary> <key> <value>
                                    [--type string|int|bool] [--out OUT] [--report out.json]
    python tools/ecfg_edit.py del   <project.binary> <key> [--out OUT]

`set` 默认就地覆盖原文件；`--out` 可写到别处再自行搬运。新增键按 key 的字典序插入
（与引擎 `_save_settings_binary` 的排序落盘一致），已有键原位替换。
`--report` 落一份 JSON（记录数前后、目标键的新旧值、自校验结果），便于构建留证。
"""

from __future__ import annotations

import argparse
import json
import os
import struct
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import godot_res as G  # noqa: E402

MAGIC = b"ECFG"
TYPE_NAME = {"STRING": 4, "INT": 2, "BOOL": 1}
NAME_OF_TYPE = {v: k for k, v in TYPE_NAME.items()}


def encode_string(value: str) -> bytes:
    raw = value.encode("utf-8")
    return struct.pack("<I", len(raw)) + raw + b"\x00" * ((-len(raw)) % 4)


def encode_variant(type_name: str, value) -> bytes:
    t = TYPE_NAME[type_name]
    if type_name == "STRING":
        return struct.pack("<I", t) + encode_string(str(value))
    if type_name == "INT":
        return struct.pack("<I", t) + struct.pack("<i", int(value))
    if type_name == "BOOL":
        return struct.pack("<I", t) + struct.pack("<I", 1 if value else 0)
    raise ValueError(f"unsupported type {type_name!r}")


def parse(data: bytes) -> dict:
    if data[:4] != MAGIC:
        raise ValueError(f"not an ECFG file (got {data[:4]!r})")
    count = struct.unpack_from("<I", data, 4)[0]
    p = 8
    records = []
    for i in range(count):
        key_len = struct.unpack_from("<I", data, p)[0]
        p += 4
        key = data[p:p + key_len].decode("utf-8")
        p += key_len
        val_len = struct.unpack_from("<I", data, p)[0]
        p += 4
        blob = data[p:p + val_len]
        p += val_len
        b = G.Buf(blob, 0)
        type_name, value = G.decode_variant_marshalls(b)
        if b.p != len(blob):
            raise ValueError(f"record {i} ({key!r}): value blob not fully consumed "
                             f"({b.p} of {len(blob)})")
        records.append({"index": i, "key": key, "type": type_name,
                        "value": value, "blob": blob})
    if p != len(data):
        raise ValueError(f"trailing bytes: consumed {p} of {len(data)}")
    return {"count": count, "records": records, "end": p, "size": len(data)}


def build(records: list) -> bytes:
    out = bytearray(MAGIC + struct.pack("<I", len(records)))
    for r in records:
        key = r["key"].encode("utf-8")
        out += struct.pack("<I", len(key)) + key
        out += struct.pack("<I", len(r["blob"])) + r["blob"]
    return bytes(out)


def get_record(doc: dict, key: str):
    for r in doc["records"]:
        if r["key"] == key:
            return r
    return None


def apply_set(data: bytes, key: str, value, type_name: str | None) -> tuple:
    doc = parse(data)
    old = get_record(doc, key)
    if type_name is None:
        type_name = old["type"] if old else "STRING"
    blob = encode_variant(type_name, value)
    new_rec = {"key": key, "type": type_name, "value": value, "blob": blob}

    recs = [{"key": r["key"], "type": r["type"], "value": r["value"], "blob": r["blob"]}
            for r in doc["records"]]
    if old is not None:
        idx = old["index"]
        action = "replaced"
        recs[idx] = new_rec
    else:
        idx = 0
        while idx < len(recs) and recs[idx]["key"] < key:
            idx += 1
        recs.insert(idx, new_rec)
        action = "inserted"

    out = build(recs)
    return out, {
        "action": action,
        "index": idx,
        "key": key,
        "type": type_name,
        "old_value": old["value"] if old else None,
        "new_value": value,
        "count_in": doc["count"],
        "count_out": len(recs),
        "size_in": doc["size"],
        "size_out": len(out),
        "blob_len": len(blob),
    }


def apply_del(data: bytes, key: str) -> tuple:
    doc = parse(data)
    old = get_record(doc, key)
    if old is None:
        raise SystemExit(f"key {key!r} not present")
    recs = [r for r in doc["records"] if r["key"] != key]
    out = build([{"key": r["key"], "blob": r["blob"]} for r in recs])
    return out, {"action": "deleted", "key": key, "old_value": old["value"],
                 "count_in": doc["count"], "count_out": len(recs),
                 "size_in": doc["size"], "size_out": len(out)}


def selfcheck(path: str, report: dict) -> None:
    data = open(path, "rb").read()
    doc = parse(data)
    for r in doc["records"]:
        b = G.Buf(r["blob"], 0)
        tn, val = G.decode_variant_marshalls(b)
        if (tn, val) != (r["type"], r["value"]):
            raise SystemExit(f"selfcheck: {r['key']!r} type/value drift")
    report["selfcheck"] = {"records": doc["count"], "size": doc["size"],
                           "end_equals_size": doc["end"] == doc["size"],
                           "keys_lexicographic": all(doc["records"][i]["key"] <
                                                     doc["records"][i + 1]["key"]
                                                     for i in range(len(doc["records"]) - 1)),
                           "order_note": "ProjectSettings::props 是哈希表，_load_settings_binary "
                                         "逐条读入与顺序无关；原文件本身即非字典序（引擎落盘顺序）"}


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = ap.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("dump", help="print all records")
    p.add_argument("file")
    p.add_argument("--report", default="")

    p = sub.add_parser("get", help="print one record's value")
    p.add_argument("file")
    p.add_argument("key")

    p = sub.add_parser("set", help="insert or replace a record")
    p.add_argument("file")
    p.add_argument("key")
    p.add_argument("value")
    p.add_argument("--type", dest="type_name",
                   choices=["string", "int", "bool"], default=None)
    p.add_argument("--out", default="")
    p.add_argument("--report", default="")

    p = sub.add_parser("del", help="remove a record")
    p.add_argument("file")
    p.add_argument("key")
    p.add_argument("--out", default="")
    p.add_argument("--report", default="")

    a = ap.parse_args(argv)

    if a.cmd == "dump":
        doc = parse(open(a.file, "rb").read())
        out = {"count": doc["count"], "size": doc["size"], "end_equals_size":
               doc["end"] == doc["size"],
               "records": [{k: r[k] for k in ("index", "key", "type", "value")}
                           for r in doc["records"]]}
        print(json.dumps(out, ensure_ascii=False, indent=2))
        if a.report:
            with open(a.report, "w", encoding="utf-8", newline="\n") as fh:
                json.dump(out, fh, ensure_ascii=False, indent=2)
        return 0

    data = open(a.file, "rb").read()

    if a.cmd == "get":
        doc = parse(data)
        r = get_record(doc, a.key)
        if r is None:
            print(f"{a.key}\t<absent>")
            return 1
        print(json.dumps({k: r[k] for k in ("key", "type", "value")},
                         ensure_ascii=False))
        return 0

    if a.cmd == "set":
        value = a.value
        if a.type_name == "int":
            value = int(a.value)
        elif a.type_name == "bool":
            value = a.value.lower() in ("1", "true", "yes", "on")
        out, info = apply_set(data, a.key, value, a.type_name.upper() if a.type_name else None)
        dest = a.out or a.file
        with open(dest, "wb") as fh:
            fh.write(out)
        report = {"file": dest, **info}
        selfcheck(dest, report)
        print(json.dumps(report, ensure_ascii=False, indent=2))
        if a.report:
            with open(a.report, "w", encoding="utf-8", newline="\n") as fh:
                json.dump(report, fh, ensure_ascii=False, indent=2)
        return 0

    if a.cmd == "del":
        out, info = apply_del(data, a.key)
        dest = a.out or a.file
        with open(dest, "wb") as fh:
            fh.write(out)
        report = {"file": dest, **info}
        selfcheck(dest, report)
        print(json.dumps(report, ensure_ascii=False, indent=2))
        if a.report:
            with open(a.report, "w", encoding="utf-8", newline="\n") as fh:
                json.dump(report, fh, ensure_ascii=False, indent=2)
        return 0
    return 2


if __name__ == "__main__":
    sys.exit(main())