#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Offline unit tests for pck_tool.py (standalone v2/v3/v4 + embedded PE v4)."""
from __future__ import annotations

import hashlib
import json
import os
import struct
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import pck_tool as P  # noqa: E402


def _make_standalone_v2(path: str, entries: list[tuple[str, bytes | None]],
                        alignment: int = 16, engine=(4, 4, 1), flags: int = 0,
                        phys_order: list[int] | None = None,
                        encrypt_file_indices: set[int] | None = None) -> bytes:
    """Build a Godot 4.4-style standalone v2 PCK for testing."""
    encrypt_file_indices = encrypt_file_indices or set()
    active_idx = [i for i, (_p, b) in enumerate(entries) if b is not None]
    if phys_order is None:
        phys_order = active_idx

    ofs_map = {}
    pos = 0
    for idx in phys_order:
        blob = entries[idx][1]
        assert blob is not None
        ofs_map[idx] = pos
        pos = P.align_up(pos + len(blob), alignment)

    dir_buf = bytearray()
    dir_buf += struct.pack("<I", len(entries))
    for i, (epath, blob) in enumerate(entries):
        raw = epath.encode("utf-8")
        pad = (-len(raw)) % 4
        dir_buf += struct.pack("<I", len(raw) + pad) + raw + b"\0" * pad
        if blob is None:
            dir_buf += struct.pack("<QQ", pos, 0)
            dir_buf += bytes(16)
            dir_buf += struct.pack("<I", P.PACK_FILE_REMOVAL)
        else:
            eflags = P.PACK_FILE_ENCRYPTED if i in encrypt_file_indices else 0
            dir_buf += struct.pack("<QQ", ofs_map[i], len(blob))
            dir_buf += hashlib.md5(blob).digest()
            dir_buf += struct.pack("<I", eflags)

    file_base = P.align_up(P.PCK_HEADER_SIZE_V2 + len(dir_buf), alignment)
    out = bytearray()
    out += P.PCK_MAGIC
    out += struct.pack("<IIIII", P.PACK_FORMAT_VERSION_V2, engine[0], engine[1], engine[2], flags)
    out += struct.pack("<Q", file_base)
    out += bytes(64)
    out += dir_buf
    out += b"\0" * (file_base - len(out))
    for idx in phys_order:
        blob = entries[idx][1]
        assert blob is not None
        out += blob
        out += b"\0" * (P.align_up(len(blob), alignment) - len(blob))
    data = bytes(out)
    with open(path, "wb") as fh:
        fh.write(data)
    return data


def _make_embedded_pe_v4(path: str, entries: list[tuple[str, bytes]],
                         section_rawsize: int = 4096) -> bytes:
    """Build a minimal valid PE32+ executable with a trailing 'pck' section."""
    file_align = 512
    sec_align = 4096
    dos = bytearray(0x80)
    dos[0:2] = b"MZ"
    struct.pack_into("<I", dos, 0x3C, 0x80)

    # COFF header (20 B): 2 sections (.text, pck), OptionalHeader size = 240 (PE32+)
    coff = struct.pack("<HHIIIHH", 0x8664, 2, 0, 0, 0, 240, 0x22)
    opt = bytearray(240)
    struct.pack_into("<H", opt, 0, 0x20B)         # PE32+
    struct.pack_into("<I", opt, 32, sec_align)    # SectionAlignment
    struct.pack_into("<I", opt, 36, file_align)   # FileAlignment
    struct.pack_into("<I", opt, 56, sec_align * 3)  # SizeOfImage

    text_rawoff = file_align
    text_rawsize = file_align
    pck_rawoff = text_rawoff + text_rawsize

    sec_text = bytearray(40)
    sec_text[0:5] = b".text"
    struct.pack_into("<IIII", sec_text, 8, 16, sec_align, text_rawsize, text_rawoff)
    struct.pack_into("<I", sec_text, 36, 0x60000020)

    sec_pck = bytearray(40)
    sec_pck[0:3] = b"pck"
    struct.pack_into("<IIII", sec_pck, 8, 8, sec_align * 2, section_rawsize, pck_rawoff)
    struct.pack_into("<I", sec_pck, 36, 0x40000000)

    headers = bytes(dos) + b"PE\0\0" + coff + bytes(opt) + bytes(sec_text) + bytes(sec_pck)
    headers += b"\0" * (text_rawoff - len(headers))
    text_data = b"\x90" * text_rawsize

    hdr_src = {
        "pack_format_version": P.PACK_FORMAT_VERSION_V4,
        "engine_version": "4.7.2",
        "pack_flags": P.PACK_REL_FILEBASE,
    }
    region_len = section_rawsize - 12
    pck_blob = P.build_pck(hdr_src, entries, region_len, P.DEFAULT_ALIGNMENT)
    tail = struct.pack("<Q", region_len) + P.PCK_MAGIC
    full = headers + text_data + pck_blob + tail
    with open(path, "wb") as fh:
        fh.write(full)
    return full


class TestPckToolStandaloneV2(unittest.TestCase):
    def test_noop_byte_exact_with_nonsequential_phys_order(self):
        with tempfile.TemporaryDirectory(prefix="pck_test_") as tmp:
            pck = os.path.join(tmp, "orig.pck")
            entries = [
                ("alpha.txt", b"hello alpha"),          # len 11 (unaligned)
                ("sub/dir/beta_1234", b"B" * 33),       # path len 17, payload 33
                ("exact_len_12", b"C" * 16),            # path len 12 (no NUL!)
                ("z/last.bin", b"\x00\x01\x02\x03\x04"),
            ]
            # Deliberately scramble physical order relative to directory order
            orig_bytes = _make_standalone_v2(pck, entries, alignment=16, engine=(4, 4, 1),
                                             phys_order=[2, 0, 3, 1])
            self.assertTrue(P.is_standalone_pck(pck))

            chk = P.check(pck)
            self.assertEqual(chk["mode"], "standalone")
            self.assertEqual(chk["file_count"], 4)
            self.assertEqual(chk["md5_mismatches"], 0)
            self.assertEqual(chk["alignment"], 16)

            tree = os.path.join(tmp, "tree")
            man = P.unpack(pck, tree)
            self.assertEqual(man["md5_mismatches"], 0)
            self.assertEqual(man["alignment"], 16)

            rebuilt = os.path.join(tmp, "rebuilt.pck")
            rep = P.repack(pck, tree, rebuilt)
            self.assertEqual(rep["md5_mismatches_after_repack"], 0)
            self.assertEqual(rep["changed_sum"], 0)
            self.assertEqual(rep["alignment"], 16)
            with open(rebuilt, "rb") as fh:
                self.assertEqual(fh.read(), orig_bytes)

    def test_modify_add_and_removal_entries_and_extra_guard(self):
        with tempfile.TemporaryDirectory(prefix="pck_test_") as tmp:
            pck = os.path.join(tmp, "orig.pck")
            entries = [
                ("a.txt", b"old-a"),
                ("removed.txt", None),
                ("b.bin", b"1234567890"),
            ]
            _make_standalone_v2(pck, entries, alignment=32, engine=(4, 3, 0))
            tree = os.path.join(tmp, "tree")
            P.unpack(pck, tree)
            self.assertFalse(os.path.exists(os.path.join(tree, "removed.txt")))

            # Unlisted file triggers strict error by default
            with open(os.path.join(tree, "sneaky.txt"), "wb") as fh:
                fh.write(b"untracked")
            out_pck = os.path.join(tmp, "out.pck")
            with self.assertRaises(P.PckError):
                P.repack(pck, tree, out_pck)

            # Register sneaky.txt in manifest and modify a.txt
            with open(os.path.join(tree, "a.txt"), "wb") as fh:
                fh.write(b"new-a-longer-payload")
            man_path = os.path.join(tree, "_manifest.json")
            with open(man_path, encoding="utf-8") as fh:
                man = json.load(fh)
            man["files"].append({
                "path": "sneaky.txt", "rel_path": "sneaky.txt",
                "index": len(man["files"]), "flags": 0, "removal": False,
            })
            with open(man_path, "w", encoding="utf-8") as fh:
                json.dump(man, fh)

            rep = P.repack(pck, tree, out_pck)
            self.assertEqual(rep["file_count"], 4)
            self.assertEqual(rep["md5_mismatches_after_repack"], 0)
            self.assertEqual(rep["alignment"], 32)
            self.assertEqual(rep["changed_sum"], 2)  # a.txt modified + sneaky.txt added

            # Verify engine version preserved (4.3.0, not hardcoded 4.4.1)
            chk = P.check(out_pck)
            self.assertEqual(chk["header"]["engine_version"], "4.3.0")

            # Unpack again and verify contents
            tree2 = os.path.join(tmp, "tree2")
            P.unpack(out_pck, tree2)
            with open(os.path.join(tree2, "a.txt"), "rb") as fh:
                self.assertEqual(fh.read(), b"new-a-longer-payload")
            with open(os.path.join(tree2, "sneaky.txt"), "rb") as fh:
                self.assertEqual(fh.read(), b"untracked")
            self.assertFalse(os.path.exists(os.path.join(tree2, "removed.txt")))

    def test_rejects_encrypted_and_path_traversal(self):
        with tempfile.TemporaryDirectory(prefix="pck_test_") as tmp:
            pck_enc_dir = os.path.join(tmp, "enc_dir.pck")
            _make_standalone_v2(pck_enc_dir, [("a.txt", b"x")], flags=P.PACK_DIR_ENCRYPTED)
            with self.assertRaises(P.PckError):
                P.check(pck_enc_dir)

            pck_enc_file = os.path.join(tmp, "enc_file.pck")
            _make_standalone_v2(pck_enc_file, [("a.txt", b"x")], encrypt_file_indices={0})
            with self.assertRaises(P.PckError):
                P.unpack(pck_enc_file, os.path.join(tmp, "out1"))

            pck_trav = os.path.join(tmp, "trav.pck")
            _make_standalone_v2(pck_trav, [("../escape.txt", b"boom")])
            with self.assertRaises(P.PckError):
                P.unpack(pck_trav, os.path.join(tmp, "out2"))


class TestPckToolEmbeddedPEv4(unittest.TestCase):
    def test_embedded_unpack_repack_and_grow(self):
        with tempfile.TemporaryDirectory(prefix="pck_pe_test_") as tmp:
            exe = os.path.join(tmp, "game.exe")
            entries = [("res://hello.txt", b"hello world"), ("res://sub/a.dat", b"A" * 100)]
            _make_embedded_pe_v4(exe, entries, section_rawsize=4096)
            self.assertFalse(P.is_standalone_pck(exe))

            chk = P.check(exe)
            self.assertEqual(chk["file_count"], 2)
            self.assertEqual(chk["md5_mismatches"], 0)

            tree = os.path.join(tmp, "tree")
            P.unpack(exe, tree)
            # Grow payload beyond 4096-byte section
            with open(os.path.join(tree, "sub", "a.dat"), "wb") as fh:
                fh.write(b"Z" * 6000)
            out_exe = os.path.join(tmp, "game_out.exe")
            with self.assertRaises(P.PckError):
                P.repack(exe, tree, out_exe, grow=False)

            rep = P.repack(exe, tree, out_exe, grow=True, update_checksum=True)
            self.assertEqual(rep["md5_mismatches_after_repack"], 0)
            self.assertTrue(rep["trailing_magic_ok"])
            self.assertTrue(rep["trailing_size_consistent"])
            self.assertTrue(rep["section_at_eof"])
            self.assertIsNotNone(rep["grow"])


if __name__ == "__main__":
    unittest.main()
