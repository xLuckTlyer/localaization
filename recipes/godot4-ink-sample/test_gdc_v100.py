#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Offline unit tests for Godot 4 .gdc v100 (4.4, 5×u32) & v101 (4.5+, 4×u32) support."""
from __future__ import annotations

import json
import os
import struct
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import gdc_replace_strings as R  # noqa: E402
import godot_res as G  # noqa: E402

try:
    import zstandard  # noqa: F401
    HAS_ZSTD = True
except ImportError:
    HAS_ZSTD = False


def _encode_ident(name: str) -> bytes:
    out = bytearray(struct.pack("<I", len(name)))
    for ch in name:
        raw = ord(ch).to_bytes(4, "little")
        out += bytes(b ^ 0xB6 for b in raw)
    return bytes(out)


def _encode_variant(kind: str, value) -> bytes:
    t = G.VT[kind]
    if kind == "NIL":
        return struct.pack("<I", t)
    if kind == "BOOL":
        return struct.pack("<II", t, 1 if value else 0)
    if kind == "INT":
        return struct.pack("<Ii", t, value)
    if kind == "FLOAT":
        return struct.pack("<If", t, value)
    if kind == "STRING":
        return struct.pack("<I", t) + R.encode_string(value)
    raise ValueError(f"unsupported synthetic variant kind: {kind}")


def _build_gdc(
    *,
    version: int,
    identifiers: list[str],
    constants: list[tuple[str, object]],
    line_pairs: list[tuple[int, int]] | None = None,
    col_pairs: list[tuple[int, int]] | None = None,
    tokens: list[bytes] | None = None,
    unused_u32: int = 0,
    compress: bool = False,
) -> bytes:
    """Build a synthetic GDSC buffer matching Godot 4.4 (v100) or 4.5+ (v101)."""
    if line_pairs is None:
        line_pairs = [(0, 1), (2, 2)]
    if col_pairs is None:
        col_pairs = [(0, 1), (2, 5)]
    assert len(line_pairs) == len(col_pairs)
    if tokens is None:
        # Mix 5-byte (high bit clear) and 8-byte (high bit set) tokens
        tokens = [
            b"\x01\x01\x00\x00\x00",
            b"\x82\x00\x00\x00\x01\x00\x00\x00",
            b"\x03\x02\x00\x00\x00",
        ]

    body = bytearray()
    if version == 100:
        body += struct.pack(
            "<IIIII",
            len(identifiers),
            len(constants),
            len(line_pairs),
            unused_u32,
            len(tokens),
        )
    else:
        body += struct.pack(
            "<IIII",
            len(identifiers),
            len(constants),
            len(line_pairs),
            len(tokens),
        )
    for ident in identifiers:
        body += _encode_ident(ident)
    for kind, val in constants:
        body += _encode_variant(kind, val)
    for idx, line in line_pairs:
        body += struct.pack("<II", idx, line)
    for idx, col in col_pairs:
        body += struct.pack("<II", idx, col)
    for tok in tokens:
        expected_len = 8 if (tok[0] & R.TOKEN_BYTE_MASK) else 5
        assert len(tok) == expected_len
        body += tok

    contents = bytes(body)
    if compress:
        import zstandard as zstd
        blob = zstd.ZstdCompressor(level=3).compress(contents)
        dsz = len(contents)
    else:
        blob = contents
        dsz = 0
    return b"GDSC" + struct.pack("<II", version, dsz) + blob


SAMPLE_IDENTIFIERS = ["ready", "hp_label", "中文标识"]
SAMPLE_CONSTANTS: list[tuple[str, object]] = [
    ("INT", 42),
    ("STRING", "Start Game"),
    ("STRING", "A"),           # len 1 -> 3B pad
    ("STRING", "AB"),          # len 2 -> 2B pad
    ("STRING", "ABC"),         # len 3 -> 1B pad
    ("STRING", "ABCD"),        # len 4 -> 0B pad
    ("BOOL", True),
    ("NIL", None),
    ("STRING", "Leave untouched"),
]


class TestGdcV100AndV101(unittest.TestCase):
    def _assert_roundtrip_and_patch(self, version: int, compress: bool, unused_u32: int = 0):
        buf = _build_gdc(
            version=version,
            identifiers=SAMPLE_IDENTIFIERS,
            constants=SAMPLE_CONSTANTS,
            unused_u32=unused_u32,
            compress=compress,
        )

        # 1. godot_res.decode_gdc
        dec = G.decode_gdc(buf)
        self.assertEqual(dec["version"], version)
        self.assertEqual(dec["identifier_count"], len(SAMPLE_IDENTIFIERS))
        self.assertEqual(dec["constant_count"], len(SAMPLE_CONSTANTS))
        self.assertEqual(dec["token_line_count"], 2)
        self.assertEqual(dec["token_count"], 3)
        self.assertEqual(dec["identifiers"], SAMPLE_IDENTIFIERS)
        self.assertEqual(dec["constants"], SAMPLE_CONSTANTS)
        if compress:
            self.assertGreater(dec["decompressed_size"], 0)
            self.assertEqual(dec["decompressed_size"], dec["total"])
        else:
            self.assertEqual(dec["decompressed_size"], 0)

        # 2. gdc_replace_strings.read_constants
        info = R.read_constants(buf)
        self.assertEqual(info["version"], version)
        self.assertEqual(info["identifiers"], len(SAMPLE_IDENTIFIERS))
        self.assertEqual(info["constant_count"], len(SAMPLE_CONSTANTS))
        self.assertEqual(info["token_line_count"], 2)
        self.assertEqual(info["token_count"], 3)
        self.assertEqual(info["constants"], SAMPLE_CONSTANTS)

        # 3. No-op patch must be byte-for-byte identical
        noop_buf, noop_applied = R.patch(buf, {"Start Game": "Start Game", "Missing": "无"})
        self.assertEqual(noop_applied, [])
        self.assertEqual(noop_buf, buf)

        # 4. Patch replaces target STRING constants cleanly and preserves everything else
        mapping = {
            "Start Game": "开始游戏",
            "A": "甲乙丙",
            "ABCD": "丁",
            "Leave untouched": "Leave untouched",
        }
        patched_buf, applied = R.patch(buf, mapping)
        self.assertEqual(
            [(a["index"], a["old"], a["new"]) for a in applied],
            [
                (1, "Start Game", "开始游戏"),
                (2, "A", "甲乙丙"),
                (5, "ABCD", "丁"),
            ],
        )

        # Verify patched contents via both decode_gdc and read_constants
        dec2 = G.decode_gdc(patched_buf)
        info2 = R.read_constants(patched_buf)
        expected_consts = [
            (k, mapping.get(v, v) if k == "STRING" else v)
            for k, v in SAMPLE_CONSTANTS
        ]
        self.assertEqual(dec2["identifiers"], SAMPLE_IDENTIFIERS)
        self.assertEqual(dec2["constants"], expected_consts)
        self.assertEqual(info2["constants"], expected_consts)
        self.assertEqual(info2["token_count"], 3)
        self.assertEqual(info2["token_line_count"], 2)

        # Verify v100 unused u32 field at offset 12 is preserved verbatim
        if version == 100:
            _v, _dsz, patched_contents = R.load_contents(patched_buf)
            self.assertEqual(struct.unpack_from("<I", patched_contents, 12)[0], unused_u32)

        # 5. Re-applying same mapping is idempotent (no further changes, byte-exact)
        repatched_buf, reapplied = R.patch(patched_buf, mapping)
        self.assertEqual(reapplied, [])
        self.assertEqual(repatched_buf, patched_buf)

    def test_v100_uncompressed(self):
        self._assert_roundtrip_and_patch(version=100, compress=False, unused_u32=0)

    def test_v100_uncompressed_preserves_nonzero_unused_u32(self):
        self._assert_roundtrip_and_patch(version=100, compress=False, unused_u32=0x12345678)

    def test_v101_uncompressed(self):
        self._assert_roundtrip_and_patch(version=101, compress=False)

    @unittest.skipUnless(HAS_ZSTD, "zstandard not installed")
    def test_v100_compressed(self):
        self._assert_roundtrip_and_patch(version=100, compress=True, unused_u32=0)

    @unittest.skipUnless(HAS_ZSTD, "zstandard not installed")
    def test_v100_compressed_preserves_nonzero_unused_u32(self):
        self._assert_roundtrip_and_patch(version=100, compress=True, unused_u32=0xCAFEBABE)

    @unittest.skipUnless(HAS_ZSTD, "zstandard not installed")
    def test_v101_compressed(self):
        self._assert_roundtrip_and_patch(version=101, compress=True)

    def test_validate_default_version_and_mismatch_rejection(self):
        v100_buf = _build_gdc(
            version=100, identifiers=SAMPLE_IDENTIFIERS, constants=SAMPLE_CONSTANTS
        )
        v101_buf = _build_gdc(
            version=101, identifiers=SAMPLE_IDENTIFIERS, constants=SAMPLE_CONSTANTS
        )
        _, _, v100_contents = R.load_contents(v100_buf)
        _, _, v101_contents = R.load_contents(v101_buf)

        # Backward-compatible default version=101 works on v101 without passing version
        R.validate(v101_contents)
        R.validate(v100_contents, version=100)

        # Cross-version validation must reject misaligned header
        with self.assertRaises(ValueError):
            R.validate(v100_contents)  # default version=101 misreads 5×u32 header
        with self.assertRaises(ValueError):
            R.validate(v101_contents, version=100)

    def test_validate_rejects_tampered_structures(self):
        for version in (100, 101):
            buf = _build_gdc(
                version=version, identifiers=SAMPLE_IDENTIFIERS, constants=SAMPLE_CONSTANTS
            )
            _, _, contents = R.load_contents(buf)

            # Trailing garbage byte
            with self.assertRaises(ValueError):
                R.validate(contents + b"\x00", version=version)

            # Truncated tail
            with self.assertRaises(ValueError):
                R.validate(contents[:-1], version=version)

            # Corrupted token_count (+1)
            tampered_tc = bytearray(contents)
            tc_ofs = 16 if version == 100 else 12
            struct.pack_into("<I", tampered_tc, tc_ofs, 4)
            with self.assertRaises(ValueError):
                R.validate(bytes(tampered_tc), version=version)

            # Corrupted token byte length flag (flip 0x80 on last 5B token -> asks for 8B, truncated)
            tampered_tok = bytearray(contents)
            tok_last_ofs = len(contents) - 5
            tampered_tok[tok_last_ofs] ^= R.TOKEN_BYTE_MASK
            with self.assertRaises(ValueError):
                R.validate(bytes(tampered_tok), version=version)

        # Invalid magic rejected
        with self.assertRaises(ValueError):
            G.decode_gdc(b"NOPE" + b"\x00" * 32)
        with self.assertRaises(ValueError):
            R.load_contents(b"NOPE" + b"\x00" * 32)

    def test_cli_end_to_end_mixed_v100_and_v101(self):
        with tempfile.TemporaryDirectory(prefix="gdc_v100_test_") as tmp:
            src_dir = os.path.join(tmp, "src")
            tree_dir = os.path.join(tmp, "tree")
            os.makedirs(os.path.join(src_dir, "scripts"), exist_ok=True)
            os.makedirs(os.path.join(tree_dir, "scripts"), exist_ok=True)

            v100_data = _build_gdc(
                version=100,
                identifiers=["boot"],
                constants=[("STRING", "Attack"), ("INT", 7)],
                compress=HAS_ZSTD,
            )
            v101_data = _build_gdc(
                version=101,
                identifiers=["menu"],
                constants=[("STRING", "Defend"), ("STRING", "Attack")],
                compress=HAS_ZSTD,
            )

            for root in (src_dir, tree_dir):
                with open(os.path.join(root, "scripts", "a_v100.gdc"), "wb") as fh:
                    fh.write(v100_data)
                with open(os.path.join(root, "scripts", "b_v101.gdc"), "wb") as fh:
                    fh.write(v101_data)

            tsv_path = os.path.join(tmp, "map.tsv")
            with open(tsv_path, "w", encoding="utf-8", newline="\n") as fh:
                fh.write("string\tzh\tnote\tfile\n")
                fh.write("Attack\t攻击\t\t\n")
                fh.write("Defend\t防御\t\tscripts/b_v101.gdc\n")

            report_path = os.path.join(tmp, "report.json")
            import io
            import contextlib
            with contextlib.redirect_stdout(io.StringIO()):
                rc = R.main(["--tree", tree_dir, "--source", src_dir,
                             "--tsv", tsv_path, "--report", report_path])
            self.assertEqual(rc, 0)
            with open(report_path, encoding="utf-8") as fh:
                rep = json.load(fh)
            self.assertTrue(rep["all_diffs_ok"])
            self.assertEqual(rep["files_patched"], 2)
            self.assertEqual(rep["entries_replaced_total"], 3)
            self.assertEqual(rep["targets_missing_from_tree"], [])
            self.assertEqual(rep["targets_still_present"], [])

            # Re-running is idempotent (0 replacements, still exit 0)
            with contextlib.redirect_stdout(io.StringIO()):
                rc2 = R.main(["--tree", tree_dir, "--source", src_dir,
                              "--tsv", tsv_path, "--report", report_path])
            self.assertEqual(rc2, 0)
            with open(report_path, encoding="utf-8") as fh:
                rep2 = json.load(fh)
            self.assertEqual(rep2["entries_replaced_total"], 0)
            self.assertTrue(rep2["all_diffs_ok"])


if __name__ == "__main__":
    unittest.main()
