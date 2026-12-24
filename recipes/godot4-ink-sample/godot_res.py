#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""godot_res.py -- Godot 4.4–4.7 二进制资源 / .gdc 字节码的只读解析库（供同目录脚本共用）。

依据官方源码（godotengine/godot, tag 4.4.1-stable / 4.7.2-stable）逐项对照实现：

* 资源容器：`core/io/resource_format_binary.cpp::ResourceLoaderBinary::open()`
    - magic `RSRC`（未压缩）或 `RSCC`（压缩，外包一层 `FileAccessCompressed`）
    - 之后：u32 big_endian / u32 use_real64 / u32 ver_major / u32 ver_minor / u32 ver_format
    - ustring type / u64 importmd_ofs / u32 flags / u64 uid / [ustring script_class] / u32 reserved[16]
    - u32 string_table_size + ustring[] / u32 ext_count + (ustring type, ustring path, u64 uid)[] /
      u32 int_count + (ustring path, u64 offset)[]
    - 内部资源位于 offset 处：ustring type / u32 prop_count / (string_id name, Variant value)[]
* `RSCC` 压缩块：`core/io/file_access_compressed.cpp::open_after_magic()`
    u32 cmode / u32 block_size / u32 uncompressed_size / u32 blocks[] / blocks 数据。
    cmode: 0=FastLZ 1=Deflate 2=Zstd。
* 变体编码：`core/io/marshalls.cpp::decode_variant()`（byte0 = Variant::Type，bit16 = 64 位标志等）。
* OptimizedTranslation：`core/string/optimized_translation.cpp`
    hash_table[i] = bucket_table 中的下标（0xFFFFFFFF = 无）；Bucket = {u32 size; u32 func;
    Elem{u32 key; u32 str_offset; u32 comp_size; u32 uncomp_size;}[size]}；
    命中判定：key_hash = hash(0, msgid_utf8) % hash_table.size() → bucket；
              h = hash(bucket.func, msgid_utf8) 与 elem.key 相等 → 取 strings[str_offset:...]；
    comp_size == uncomp_size → 明文 UTF-8，否则 smaz 解压（thirdparty/misc/smaz.c）；
    hash(d, s) = d==0 ? 0x1000193 : d；之后 d = (d * 0x1000193) ^ byte（FNV-1，质数 0x1000193）。
* `.gdc`：`modules/gdscript/gdscript_tokenizer_buffer.cpp::set_code_buffer()`
    `GDSC` + u32 TOKENIZER_VERSION + u32 decompressed_size（0 = 未压缩）+ zstd 数据；
    解压后：v100（Godot 4.4）为 5×u32（identifier_count / constant_count / token_line_count / unused / token_count，数据@20），
    v101+（Godot 4.5+）为 4×u32（identifier_count / constant_count / token_line_count / token_count，数据@16），
    随后 identifier[]（u32 字符数 + 每字符 4 字节，字节 XOR 0xb6），再 constant[]（decode_variant）。

本模块仅做只读解析与反压缩，不写回。
"""

from __future__ import annotations

import struct
import zlib

# --------------------------------------------------------------------- smaz

# thirdparty/misc/smaz.c : Smaz_rcb[254]
SMAZ_CODEBOOK = [
    ' ', 'the', 'e', 't', 'a', 'of', 'o', 'and', 'i', 'n', 's', 'e ', 'r', ' th', ' t', 'in',
    'he', 'th', 'h', 'he ', 'to', '\r\n', 'l', 's ', 'd', ' a', 'an', 'er', 'c', ' o', 'd ',
    'on', ' of', 're', 'of ', 't ', ', ', 'is', 'u', 'at', '   ', 'n ', 'or', 'which', 'f',
    'm', 'as', 'it', 'that', '\n', 'was', 'en', '  ', ' w', 'es', ' an', ' i', '\r', 'f ', 'g',
    'p', 'nd', ' s', 'nd ', 'ed ', 'w', 'ed', 'http://', 'for', 'te', 'ing', 'y ', 'The', ' c',
    'ti', 'r ', 'his', 'st', ' in', 'ar', 'nt', ',', ' to', 'y', 'ng', ' h', 'with', 'le',
    'al', 'to ', 'b', 'ou', 'be', 'were', ' b', 'se', 'o ', 'ent', 'ha', 'ng ', 'their', '"',
    'hi', 'from', ' f', 'in ', 'de', 'ion', 'me', 'v', '.', 've', 'all', 're ', 'ri', 'ro',
    'is ', 'co', 'f t', 'are', 'ea', '. ', 'her', ' m', 'er ', ' p', 'es ', 'by', 'they', 'di',
    'ra', 'ic', 'not', 's, ', 'd t', 'at ', 'ce', 'la', 'h ', 'ne', 'as ', 'tio', 'on ', 'n t',
    'io', 'we', ' a ', 'om', ', a', 's o', 'ur', 'li', 'll', 'ch', 'had', 'this', 'e t', 'g ',
    'e\r\n', ' wh', 'ere', ' co', 'e o', 'a ', 'us', ' d', 'ss', '\n\r\n', '\r\n\r', '="',
    ' be', ' e', 's a', 'ma', 'one', 't t', 'or ', 'but', 'el', 'so', 'l ', 'e s', 's,', 'no',
    'ter', ' wa', 'iv', 'ho', 'e a', ' r', 'hat', 's t', 'ns', 'ch ', 'wh', 'tr', 'ut', '/',
    'have', 'ly ', 'ta', ' ha', ' on', 'tha', '-', ' l', 'ati', 'en ', 'pe', ' re', 'there',
    'ass', 'si', ' fo', 'wa', 'ec', 'our', 'who', 'its', 'z', 'fo', 'rs', '>', 'ot', 'un', '<',
    'im', 'th ', 'nc', 'ate', '><', 'ver', 'ad', ' we', 'ly', 'ee', ' n', 'id', ' cl', 'ac',
    'il', '</', 'rt', ' wi', 'div', 'e, ', ' it', 'whi', ' ma', 'ge', 'x', 'e c', 'men',
    '.com',
]
assert len(SMAZ_CODEBOOK) == 254


def smaz_decompress(data: bytes, expected: int | None = None) -> bytes:
    """smaz_decompress(), thirdparty/misc/smaz.c（254 = 单字节逐字，255 = 逐字串）。"""
    out = bytearray()
    i = 0
    n = len(data)
    while i < n:
        c = data[i]
        if c == 254:
            out.append(data[i + 1])
            i += 2
        elif c == 255:
            ln = data[i + 1] + 1
            out += data[i + 2:i + 2 + ln]
            i += 2 + ln
        else:
            out += SMAZ_CODEBOOK[c].encode("utf-8")
            i += 1
    if expected is not None and len(out) != expected:
        raise ValueError(f"smaz: got {len(out)} bytes, expected {expected}")
    return bytes(out)


# --------------------------------------------------------------------- RSCC

def decompress_rscc(data: bytes) -> bytes:
    """解出 RSCC 容器内的逻辑流（FileAccessCompressed 格式）。"""
    if data[:4] != b"RSCC":
        raise ValueError("not an RSCC stream")
    cmode, block_size, total = struct.unpack_from("<III", data, 4)
    if block_size == 0:
        raise ValueError("RSCC block size 0")
    bc = total // block_size + 1
    sizes = struct.unpack_from("<%dI" % bc, data, 16)
    pos = 16 + bc * 4
    out = bytearray()
    for i, sz in enumerate(sizes):
        blk = data[pos:pos + sz]
        pos += sz
        want = block_size
        if i == bc - 1:
            want = total % block_size
            if want == 0 and i != 0:
                want = block_size  # 精确整除时引擎写出的最后一块为满块
        if cmode == 2:  # Zstd
            import zstandard
            d = zstandard.ZstdDecompressor()
            try:
                out += d.decompress(blk, max_output_size=max(want, 1))
            except Exception:
                # 末块可能为空或在流末尾无内容
                if sz == 0:
                    continue
                out += d.decompress(blk)
        elif cmode == 1:  # Deflate (zlib)
            out += zlib.decompress(blk)
        elif cmode == 3:  # GZip
            import gzip
            out += gzip.decompress(blk)
        else:
            raise ValueError(f"unsupported RSCC compression mode {cmode}")
    if len(out) < total:
        raise ValueError(f"RSCC short output {len(out)} < {total}")
    return bytes(out[:total])


def read_resource_stream(path: str) -> tuple[bytes, str, int]:
    """返回 (逻辑流, 容器类型, 流内起始位置)。

    RSRC：返回含 4 字节 magic 的整份文件；内部资源偏移是「文件内绝对偏移」
      （写端 `ResourceFormatSaverBinaryInstance::save()` 记录的是含 magic 的位置）。
    RSCC：返回解压后的逻辑流，偏移即该流内绝对偏移。
    """
    with open(path, "rb") as fh:
        data = fh.read()
    if data[:4] == b"RSRC":
        return data, "RSRC", 4
    if data[:4] == b"RSCC":
        return decompress_rscc(data), "RSCC", 0
    raise ValueError(f"not a Godot binary resource: {path}")


# ------------------------------------------------------------ variant decode

class Buf:
    """marshalls.cpp 风格的小端读取器（bit16 标志另行处理）。"""

    def __init__(self, data: bytes, pos: int = 0):
        self.d = data
        self.p = pos

    def byte(self) -> int:
        v = self.d[self.p]
        self.p += 1
        return v

    def u16(self) -> int:
        v = struct.unpack_from("<H", self.d, self.p)[0]
        self.p += 2
        return v

    def u32(self) -> int:
        v = struct.unpack_from("<I", self.d, self.p)[0]
        self.p += 4
        return v

    def u64(self) -> int:
        v = struct.unpack_from("<Q", self.d, self.p)[0]
        self.p += 8
        return v

    def f32(self) -> float:
        v = struct.unpack_from("<f", self.d, self.p)[0]
        self.p += 4
        return v

    def f64(self) -> float:
        v = struct.unpack_from("<d", self.d, self.p)[0]
        self.p += 8
        return v

    def take(self, n: int) -> bytes:
        v = self.d[self.p:self.p + n]
        if len(v) != n:
            raise ValueError("truncated")
        self.p += n
        return v

    def ustring(self) -> str:
        n = self.u32()
        return self.take(n).split(b"\0", 1)[0].decode("utf-8", "replace")


# Variant::Type 取值（core/variant/variant.h，连续编号）
VT = {
    "NIL": 0, "BOOL": 1, "INT": 2, "FLOAT": 3, "STRING": 4, "VECTOR2": 5, "VECTOR2I": 6,
    "RECT2": 7, "RECT2I": 8, "VECTOR3": 9, "VECTOR3I": 10, "TRANSFORM2D": 11, "VECTOR4": 12,
    "VECTOR4I": 13, "PLANE": 14, "QUATERNION": 15, "AABB": 16, "BASIS": 17, "TRANSFORM3D": 18,
    "PROJECTION": 19, "COLOR": 20, "STRING_NAME": 21, "NODE_PATH": 22, "RID": 23, "OBJECT": 24,
    "CALLABLE": 25, "SIGNAL": 26, "DICTIONARY": 27, "ARRAY": 28, "PACKED_BYTE_ARRAY": 29,
    "PACKED_INT32_ARRAY": 30, "PACKED_INT64_ARRAY": 31, "PACKED_FLOAT32_ARRAY": 32,
    "PACKED_FLOAT64_ARRAY": 33, "PACKED_STRING_ARRAY": 34, "PACKED_VECTOR2_ARRAY": 35,
    "PACKED_VECTOR3_ARRAY": 36, "PACKED_COLOR_ARRAY": 37, "PACKED_VECTOR4_ARRAY": 38,
}
VT_REV = {v: k for k, v in VT.items()}


def _decode_string(b: Buf) -> str:
    n = b.u32()
    raw = b.take(n)
    pad = (-n) % 4
    b.take(pad)
    return raw.decode("utf-8", "replace")


def decode_variant_marshalls(b: Buf, depth: int = 0) -> tuple:
    """marshalls.cpp::decode_variant()（Variant::Type 编号，连续）——用于 .gdc 常量池。"""
    header = b.u32()
    t = header & 0xFF
    is64 = bool(header & (1 << 16))

    def real():
        return b.f64() if is64 else b.f32()

    name = VT_REV.get(t, f"UNKNOWN_{t}")
    if t == VT["NIL"]:
        return name, None
    if t == VT["BOOL"]:
        return name, bool(b.u32())
    if t == VT["INT"]:
        return name, (struct.unpack("<q", b.take(8))[0] if is64 else struct.unpack("<i", b.take(4))[0])
    if t == VT["FLOAT"]:
        return name, real()
    if t == VT["STRING"]:
        return name, _decode_string(b)
    if t == VT["STRING_NAME"]:
        return name, _decode_string(b)
    if t in (VT["VECTOR2"], VT["VECTOR2I"]):
        return name, [real() if t == VT["VECTOR2"] else b.u32() for _ in range(2)]
    if t in (VT["RECT2"], VT["RECT2I"]):
        return name, [real() if t == VT["RECT2"] else b.u32() for _ in range(4)]
    if t in (VT["VECTOR3"], VT["VECTOR3I"]):
        return name, [real() if t == VT["VECTOR3"] else b.u32() for _ in range(3)]
    if t == VT["VECTOR4"]:
        return name, [real() for _ in range(4)]
    if t == VT["VECTOR4I"]:
        return name, [b.u32() for _ in range(4)]
    if t == VT["PLANE"]:
        return name, [real() for _ in range(4)]
    if t == VT["QUATERNION"]:
        return name, [real() for _ in range(4)]
    if t == VT["AABB"]:
        return name, [real() for _ in range(6)]
    if t == VT["BASIS"]:
        return name, [real() for _ in range(9)]
    if t == VT["TRANSFORM2D"]:
        return name, [real() for _ in range(6)]
    if t == VT["TRANSFORM3D"]:
        return name, [real() for _ in range(12)]
    if t == VT["PROJECTION"]:
        return name, [real() for _ in range(16)]
    if t == VT["COLOR"]:
        return name, [b.f32() for _ in range(4)]
    if t == VT["NODE_PATH"]:
        n = b.u32()
        if n & 0x80000000:
            names_n = n & 0x7FFFFFFF
            sub_n = b.u32()
            flags = b.u32()
            values = []
            for _ in range(names_n + (sub_n & 0x7FFF)):
                values.append(_decode_string(b))
        else:
            values = [_decode_string(b)]
        return name, values
    if t == VT["RID"]:
        return name, b.u32()
    if t == VT["OBJECT"]:
        objtype = b.u32()
        if objtype == 1:  # OBJECT_EXTERNAL_RESOURCE
            return name, ("external", _decode_string(b), _decode_string(b))
        if objtype in (2, 3):
            return name, ("resource", b.u32())
        return name, ("empty",)
    if t == VT["CALLABLE"]:
        return name, ("callable",)
    if t == VT["SIGNAL"]:
        return name, ("signal",)
    if t == VT["DICTIONARY"]:
        def _ctype(field_bit):
            kind = (header >> field_bit) & 0b11
            if kind == 1:
                bt = b.u32()
                return bt
            if kind in (2, 3):
                return _decode_string(b)
            return None
        _ctype(16)
        _ctype(18)
        cnt = b.u32() & 0x7FFFFFFF
        out = {}
        for _ in range(cnt):
            k = decode_variant_marshalls(b, depth + 1)[1]
            v = decode_variant_marshalls(b, depth + 1)[1]
            try:
                out[k] = v
            except TypeError:
                pass
        return name, out
    if t == VT["ARRAY"]:
        kind = (header >> 16) & 0b11
        if kind == 1:
            b.u32()
        elif kind in (2, 3):
            _decode_string(b)
        cnt = b.u32() & 0x7FFFFFFF
        return name, [decode_variant_marshalls(b, depth + 1)[1] for _ in range(cnt)]
    if t == VT["PACKED_BYTE_ARRAY"]:
        cnt = b.u32()
        raw = b.take(cnt)
        b.take((-cnt) % 4)
        return name, raw
    if t == VT["PACKED_INT32_ARRAY"]:
        cnt = b.u32()
        return name, list(struct.unpack_from("<%di" % cnt, b.take(cnt * 4), 0))
    if t == VT["PACKED_INT64_ARRAY"]:
        cnt = b.u32()
        return name, list(struct.unpack_from("<%dq" % cnt, b.take(cnt * 8), 0))
    if t == VT["PACKED_FLOAT32_ARRAY"]:
        cnt = b.u32()
        return name, list(struct.unpack_from("<%df" % cnt, b.take(cnt * 4), 0))
    if t == VT["PACKED_FLOAT64_ARRAY"]:
        cnt = b.u32()
        return name, list(struct.unpack_from("<%dd" % cnt, b.take(cnt * 8), 0))
    if t == VT["PACKED_STRING_ARRAY"]:
        cnt = b.u32()
        return name, [_decode_string(b) for _ in range(cnt)]
    if t in (VT["PACKED_VECTOR2_ARRAY"], VT["PACKED_VECTOR3_ARRAY"], VT["PACKED_COLOR_ARRAY"],
             VT["PACKED_VECTOR4_ARRAY"]):
        per = {VT["PACKED_VECTOR2_ARRAY"]: 2, VT["PACKED_VECTOR3_ARRAY"]: 3,
               VT["PACKED_COLOR_ARRAY"]: 4, VT["PACKED_VECTOR4_ARRAY"]: 4}[t]
        color = t == VT["PACKED_COLOR_ARRAY"]
        cnt = b.u32()
        if color:
            return name, list(struct.unpack_from("<%df" % (cnt * 4), b.take(cnt * 16), 0))
        vals = [real() for _ in range(cnt * per)]
        return name, vals
    raise ValueError(f"unsupported variant type {t}")


# ------------------------------------------------------- binary resource read

# 资源文件内的变体编号（resource_format_binary.cpp 顶部匿名 enum，与 Variant::Type 不同！）
RV = {
    "NIL": 1, "BOOL": 2, "INT": 3, "FLOAT": 4, "STRING": 5, "VECTOR2": 10, "RECT2": 11,
    "VECTOR3": 12, "PLANE": 13, "QUATERNION": 14, "AABB": 15, "BASIS": 16, "TRANSFORM3D": 17,
    "TRANSFORM2D": 18, "COLOR": 20, "NODE_PATH": 22, "RID": 23, "OBJECT": 24, "INPUT_EVENT": 25,
    "DICTIONARY": 26, "ARRAY": 30, "PACKED_BYTE_ARRAY": 31, "PACKED_INT32_ARRAY": 32,
    "PACKED_FLOAT32_ARRAY": 33, "PACKED_STRING_ARRAY": 34, "PACKED_VECTOR3_ARRAY": 35,
    "PACKED_COLOR_ARRAY": 36, "PACKED_VECTOR2_ARRAY": 37, "INT64": 40, "DOUBLE": 41,
    "CALLABLE": 42, "SIGNAL": 43, "STRING_NAME": 44, "VECTOR2I": 45, "RECT2I": 46, "VECTOR3I": 47,
    "PACKED_INT64_ARRAY": 48, "PACKED_FLOAT64_ARRAY": 49, "VECTOR4": 50, "VECTOR4I": 51,
    "PROJECTION": 52, "PACKED_VECTOR4_ARRAY": 53,
}
RV_REV = {v: k for k, v in RV.items()}


def decode_variant_resource(b: Buf, real_is_double: bool, string_table, ver_format: int,
                            using_named_scene_ids: bool = True, depth: int = 0) -> tuple:
    """resource_format_binary.cpp::ResourceLoaderBinary::parse_variant()。"""
    if depth > 64:
        raise ValueError("variant nesting too deep")
    t = b.u32()
    name = RV_REV.get(t, f"UNKNOWN_{t}")

    def real():
        return b.f64() if real_is_double else b.f32()

    def sid():
        v = b.u32()
        if v & 0x80000000:
            return b.take(v & 0x7FFFFFFF).decode("utf-8", "replace")
        return string_table[v]

    if t == RV["NIL"]:
        return name, None
    if t == RV["BOOL"]:
        return name, bool(b.u32())
    if t == RV["INT"]:
        return name, struct.unpack("<i", b.take(4))[0]
    if t == RV["INT64"]:
        return name, struct.unpack("<q", b.take(8))[0]
    if t == RV["FLOAT"]:
        return name, real()
    if t == RV["DOUBLE"]:
        return name, b.f64()
    if t in (RV["STRING"], RV["STRING_NAME"]):
        return name, b.ustring()
    if t in (RV["VECTOR2"], RV["VECTOR2I"]):
        return name, [real() if t == RV["VECTOR2"] else b.u32() for _ in range(2)]
    if t in (RV["RECT2"], RV["RECT2I"]):
        return name, [real() if t == RV["RECT2"] else b.u32() for _ in range(4)]
    if t in (RV["VECTOR3"], RV["VECTOR3I"]):
        return name, [real() if t == RV["VECTOR3"] else b.u32() for _ in range(3)]
    if t in (RV["VECTOR4"], RV["VECTOR4I"]):
        return name, [real() if t == RV["VECTOR4"] else b.u32() for _ in range(4)]
    if t == RV["PLANE"]:
        return name, [real() for _ in range(4)]
    if t == RV["QUATERNION"]:
        return name, [real() for _ in range(4)]
    if t == RV["AABB"]:
        return name, [real() for _ in range(6)]
    if t == RV["BASIS"]:
        return name, [real() for _ in range(9)]
    if t == RV["TRANSFORM2D"]:
        return name, [real() for _ in range(6)]
    if t == RV["TRANSFORM3D"]:
        return name, [real() for _ in range(12)]
    if t == RV["PROJECTION"]:
        return name, [real() for _ in range(16)]
    if t == RV["COLOR"]:
        return name, [b.f32() for _ in range(4)]
    if t == RV["NODE_PATH"]:
        name_count = b.u16()
        sub_count = b.u16()
        absolute = bool(sub_count & 0x8000)
        sub_count &= 0x7FFF
        if ver_format < 3:  # FORMAT_VERSION_NO_NODEPATH_PROPERTY
            sub_count += 1
        return name, {"names": [sid() for _ in range(name_count)],
                      "subnames": [sid() for _ in range(sub_count)],
                      "absolute": absolute}
    if t == RV["RID"]:
        return name, b.u32()
    if t == RV["OBJECT"]:
        objtype = b.u32()
        if objtype == 1:  # OBJECT_EXTERNAL_RESOURCE
            return name, ("external", b.ustring(), b.ustring())
        if objtype == 2:  # OBJECT_INTERNAL_RESOURCE
            return name, ("internal", b.u32())
        if objtype == 3:  # OBJECT_EXTERNAL_RESOURCE_INDEX
            return name, ("ext_index", b.u32())
        return name, ("empty",)
    if t in (RV["CALLABLE"], RV["SIGNAL"]):
        return name, ()
    if t == RV["DICTIONARY"]:
        cnt = b.u32() & 0x7FFFFFFF
        out = []
        for _ in range(cnt):
            k = decode_variant_resource(b, real_is_double, string_table, ver_format,
                                       using_named_scene_ids, depth + 1)[1]
            v = decode_variant_resource(b, real_is_double, string_table, ver_format,
                                       using_named_scene_ids, depth + 1)[1]
            out.append((k, v))
        return name, out
    if t == RV["ARRAY"]:
        cnt = b.u32() & 0x7FFFFFFF
        return name, [decode_variant_resource(b, real_is_double, string_table, ver_format,
                                              using_named_scene_ids, depth + 1)[1]
                      for _ in range(cnt)]
    if t == RV["PACKED_BYTE_ARRAY"]:
        cnt = b.u32()
        raw = b.take(cnt)
        b.take((-cnt) % 4)  # _advance_padding()
        return name, raw
    if t == RV["PACKED_INT32_ARRAY"]:
        cnt = b.u32()
        return name, list(struct.unpack_from("<%di" % cnt, b.take(cnt * 4), 0))
    if t == RV["PACKED_INT64_ARRAY"]:
        cnt = b.u32()
        return name, list(struct.unpack_from("<%dq" % cnt, b.take(cnt * 8), 0))
    if t == RV["PACKED_FLOAT32_ARRAY"]:
        cnt = b.u32()
        return name, list(struct.unpack_from("<%df" % cnt, b.take(cnt * 4), 0))
    if t == RV["PACKED_FLOAT64_ARRAY"]:
        cnt = b.u32()
        return name, list(struct.unpack_from("<%dd" % cnt, b.take(cnt * 8), 0))
    if t == RV["PACKED_STRING_ARRAY"]:
        cnt = b.u32()
        return name, [b.ustring() for _ in range(cnt)]
    if t == RV["PACKED_VECTOR2_ARRAY"]:
        cnt = b.u32()
        return name, [real() for _ in range(cnt * 2)]
    if t == RV["PACKED_VECTOR3_ARRAY"]:
        cnt = b.u32()
        return name, [real() for _ in range(cnt * 3)]
    if t == RV["PACKED_VECTOR4_ARRAY"]:
        cnt = b.u32()
        return name, [real() for _ in range(cnt * 4)]
    if t == RV["PACKED_COLOR_ARRAY"]:
        cnt = b.u32()
        return name, list(struct.unpack_from("<%df" % (cnt * 4), b.take(cnt * 16), 0))
    raise ValueError(f"unsupported resource variant type {t} ({name})")


def _looks_like_ustring(data: bytes, pos: int) -> bool:
    if pos < 0 or pos + 4 > len(data):
        return False
    n = struct.unpack_from("<I", data, pos)[0]
    if not (1 <= n <= 512) or pos + 4 + n > len(data):
        return False
    blob = data[pos + 4:pos + 4 + n]
    return blob[-1:] == b"\0" and all(32 <= c < 127 for c in blob[:-1])


def _resolve_internal_offset(data: bytes, offset: int) -> int:
    """内部资源偏移在 RSRC/RSCC 两种容器下基准可能差 4 字节，取可解析者。"""
    for cand in (offset, offset - 4, offset + 4):
        if _looks_like_ustring(data, cand):
            return cand
    return offset


def parse_resource_file(path: str) -> dict:
    """解析 .res/.translation，返回头信息 + 内部资源（含属性）。"""
    raw, container, start = read_resource_stream(path)
    b = Buf(raw, start)
    big_endian = b.u32()
    if big_endian:
        raise ValueError("big-endian binary resources are not supported")
    use_real64 = b.u32()
    ver_major, ver_minor, ver_format = b.u32(), b.u32(), b.u32()
    type_name = b.ustring()
    importmd_ofs = b.u64()
    flags = b.u32()
    using_uids = bool(flags & 2)
    using_named_scene_ids = bool(flags & 1)
    has_script_class = bool(flags & 8)
    uid = b.u64()
    script_class = b.ustring() if has_script_class else None
    # ResourceFormatSaverBinaryInstance::RESERVED_FIELDS == 11
    reserved = [b.u32() for _ in range(11)]

    string_table = [b.ustring() for _ in range(b.u32())]
    externals = []
    for _ in range(b.u32()):
        etype = b.ustring()
        epath = b.ustring()
        euid = b.u64() if using_uids else 0
        externals.append({"type": etype, "path": epath, "uid": euid})
    internals = []
    for _ in range(b.u32()):
        ipath = b.ustring()
        ioffset = b.u64()
        internals.append({"path": ipath, "offset": ioffset})

    resources = []
    for idx, ir in enumerate(internals):
        b.p = _resolve_internal_offset(raw, ir["offset"])
        rtype = b.ustring()
        props = {}
        for _ in range(b.u32()):
            sid = b.u32()
            if sid & 0x80000000:
                pname = b.take(sid & 0x7FFFFFFF).decode("utf-8", "replace")
            else:
                pname = string_table[sid]
            kind, value = decode_variant_resource(
                b, bool(use_real64), string_table, ver_format, using_named_scene_ids)
            props[pname] = (kind, value)
        resources.append({"index": idx, "path": ir["path"], "offset": ir["offset"],
                          "type": rtype, "props": props})

    return {
        "container": container,
        "use_real64": bool(use_real64),
        "engine_version": f"{ver_major}.{ver_minor}",
        "format_version": ver_format,
        "type": type_name,
        "script_class": script_class,
        "uid": uid,
        "importmd_ofs": importmd_ofs,
        "string_table": string_table,
        "externals": externals,
        "internals": internals,
        "resources": resources,
    }


# --------------------------------------------------- OptimizedTranslation view

def _decode_slot(strings: bytes, off: int, comp: int, unc: int) -> str:
    """OptimizedTranslation::strings 中一个槽位：comp == unc 为明文，否则 smaz。"""
    raw = strings[off:off + comp]
    text = raw.decode("utf-8", "replace") if comp == unc else smaz_decompress(raw, unc).decode("utf-8", "replace")
    return text[:-1] if text.endswith("\0") else text


def iter_ascii_runs(data: bytes, min_len: int = 3, max_len: int = 300):
    """产出 data 中可打印 ASCII 连续片段（用于回收 msgid 候选）。"""
    cur = bytearray()
    for byte in data:
        if 32 <= byte < 127:
            cur.append(byte)
            if len(cur) > max_len:
                del cur[0]
        else:
            if len(cur) >= min_len:
                yield cur.decode("ascii")
            cur.clear()
    if len(cur) >= min_len:
        yield cur.decode("ascii")


class OptimizedTranslation:
    """core/string/optimized_translation.cpp 的读取侧实现。"""

    def __init__(self, info: dict):
        res = next(r for r in info["resources"] if r["type"] == "OptimizedTranslation")
        self.hash_table = res["props"]["hash_table"][1]
        raw_bt = res["props"]["bucket_table"][1]
        self.bt = struct.pack("<%di" % len(raw_bt), *raw_bt)
        self.bt_u = list(struct.unpack("<%dI" % len(raw_bt), self.bt))
        self.strings = res["props"]["strings"][1]
        self.info = info
        self.hsize = len(self.hash_table)

    @staticmethod
    def hash(d: int, s: bytes) -> int:
        if d == 0:
            d = 0x1000193
        for c in s:
            d = ((d * 0x1000193) & 0xFFFFFFFF) ^ c
        return d

    def lookup(self, msgid: str) -> str | None:
        key = msgid.encode("utf-8")
        h = self.hash(0, key)
        p = self.hash_table[h % self.hsize] & 0xFFFFFFFF
        if p == 0xFFFFFFFF:
            return None
        size, func = self.bt_u[p], self.bt_u[p + 1]
        hh = self.hash(func, key)
        for i in range(size):
            base = p + 2 + i * 4
            if self.bt_u[base] == hh:
                off, comp, unc = self.bt_u[base + 1], self.bt_u[base + 2], self.bt_u[base + 3]
                return _decode_slot(self.strings, off, comp, unc)
        return None

    def enumerate_elements(self) -> list:
        """遍历桶表返回 [(bucket_pos, elem_index, key_hash, text)]（无 msgid）。"""
        out = []
        for i in range(self.hsize):
            p = self.hash_table[i] & 0xFFFFFFFF
            if p == 0xFFFFFFFF:
                continue
            size = self.bt_u[p]
            for j in range(size):
                base = p + 2 + j * 4
                kh, off, comp, unc = (self.bt_u[base], self.bt_u[base + 1],
                                      self.bt_u[base + 2], self.bt_u[base + 3])
                out.append((p, j, kh, _decode_slot(self.strings, off, comp, unc)))
        return out

    def element_count(self) -> int:
        return sum(self.bt_u[self.hash_table[i] & 0xFFFFFFFF]
                   for i in range(self.hsize)
                   if (self.hash_table[i] & 0xFFFFFFFF) != 0xFFFFFFFF)


# ------------------------------------------------------------------ .gdc read

def decode_gdc(data: bytes) -> dict:
    """解析 Godot 4 .gdc（GDScriptTokenizerBuffer，支持 v100 / v101+）。"""
    if data[:4] != b"GDSC":
        raise ValueError("not a GDSC buffer")
    version = struct.unpack_from("<I", data, 4)[0]
    decompressed_size = struct.unpack_from("<I", data, 8)[0]
    if decompressed_size == 0:
        contents = data[12:]
    else:
        import zstandard
        contents = zstandard.ZstdDecompressor().decompress(
            data[12:], max_output_size=decompressed_size)
    b = Buf(contents)
    ident_count, const_count, line_count = b.u32(), b.u32(), b.u32()
    if version == 100:
        b.u32()  # Godot 4.4 TOKENIZER_VERSION==100: 第 4 个 u32 为 unused（5×u32 头，数据@20）
    token_count = b.u32()
    identifiers = []
    for _ in range(ident_count):
        n = b.u32()
        cps = []
        for _ in range(n):
            raw = b.take(4)
            cps.append(int.from_bytes(bytes(c ^ 0xB6 for c in raw), "little"))
        identifiers.append("".join(chr(c) for c in cps))
    constants = []
    for _ in range(const_count):
        kind, value = decode_variant_marshalls(b)
        constants.append((kind, value))
    return {
        "version": version,
        "decompressed_size": decompressed_size,
        "identifier_count": ident_count,
        "constant_count": const_count,
        "token_line_count": line_count,
        "token_count": token_count,
        "identifiers": identifiers,
        "constants": constants,
        "consumed": b.p,
        "total": len(contents),
    }
