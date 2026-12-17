#!/usr/bin/env python3
"""
Tests d'inventory_x64.py avec fixtures Mach-O synthétiques générées en code.
Aucun binaire réel n'est utilisé ni exécuté : juste des headers fabriqués.

Lancer : python3 -m unittest test_inventory_x64 -v
"""

import json
import struct
import tempfile
import unittest
from pathlib import Path

import inventory_x64 as inv

CPU_X86_64 = 0x01000007
CPU_ARM64 = 0x0100000C
SUBTYPE_ALL = 0
SUBTYPE_X86_64_ALL = 3
SUBTYPE_ARM64E = 2


def thin_macho(cputype: int, subtype: int, endian: str = "<", bits: int = 64) -> bytes:
    """Header Mach-O thin minimal + bourrage."""
    if bits == 64:
        magic = 0xFEEDFACF
        # magic, cputype, cpusubtype, filetype, ncmds, sizeofcmds, flags, reserved
        header = struct.pack(endian + "IIIIIIII", magic, cputype, subtype,
                             2, 0, 0, 0, 0)
    else:
        magic = 0xFEEDFACE
        header = struct.pack(endian + "IIIIIII", magic, cputype, subtype,
                             2, 0, 0, 0)
    return header + b"\x00" * 64


def fat_macho(slices: list[tuple[int, int]], endian: str = ">", bits: int = 32) -> bytes:
    """Header Mach-O fat minimal : fat_header + fat_arch[_64] par slice."""
    magic = 0xCAFEBABF if bits == 64 else 0xCAFEBABE
    out = struct.pack(endian + "II", magic, len(slices))
    offset = 8 + len(slices) * (32 if bits == 64 else 20)
    for cputype, subtype in slices:
        if bits == 64:
            out += struct.pack(endian + "IIQQII", cputype, subtype,
                               offset, 16, 0, 0)
        else:
            out += struct.pack(endian + "IIIII", cputype, subtype,
                               offset, 16, 0)
        offset += 16
    return out + b"\x00" * 64


def fake_dyld_cache(arch: str) -> bytes:
    magic = f"dyld_v1  {arch}".encode("ascii").ljust(16, b"\x00")
    return magic + b"\x00" * 256


class TestParseHeader(unittest.TestCase):
    def test_fat_x86_64_arm64e(self):
        data = fat_macho([(CPU_X86_64, SUBTYPE_X86_64_ALL),
                          (CPU_ARM64, SUBTYPE_ARM64E)])
        info = inv.parse_macho_header(data)
        self.assertEqual(info["format"], "fat")
        self.assertEqual(info["slices"], ["x86_64", "arm64e"])

    def test_fat_64_little_endian(self):
        data = fat_macho([(CPU_ARM64, SUBTYPE_ALL)], endian="<", bits=64)
        info = inv.parse_macho_header(data)
        self.assertEqual(info["bits"], 64)
        self.assertEqual(info["slices"], ["arm64"])

    def test_thin_arm64(self):
        info = inv.parse_macho_header(thin_macho(CPU_ARM64, SUBTYPE_ALL))
        self.assertEqual(info, {"format": "thin", "bits": 64,
                                "slices": ["arm64"]})

    def test_thin_x86_64_big_endian(self):
        info = inv.parse_macho_header(
            thin_macho(CPU_X86_64, SUBTYPE_X86_64_ALL, endian=">"))
        self.assertEqual(info["slices"], ["x86_64"])

    def test_thin_32_bits(self):
        info = inv.parse_macho_header(thin_macho(7, SUBTYPE_X86_64_ALL, bits=32))
        self.assertEqual(info["bits"], 32)
        self.assertEqual(info["slices"], ["i386"])

    def test_non_macho(self):
        self.assertIsNone(inv.parse_macho_header(b"#!/bin/sh\necho hi\n"))
        self.assertIsNone(inv.parse_macho_header(b""))
        self.assertIsNone(inv.parse_macho_header(b"\x7fELF" + b"\x00" * 60))

    def test_truncated_fat_raises(self):
        data = struct.pack(">II", 0xCAFEBABE, 4) + b"\x00" * 8
        with self.assertRaises(ValueError):
            inv.parse_macho_header(data)

    def test_absurd_nfat_raises(self):
        data = struct.pack(">II", 0xCAFEBABE, 9999) + b"\x00" * 64
        with self.assertRaises(ValueError):
            inv.parse_macho_header(data)

    def test_dyld_cache_by_magic_and_name(self):
        info = inv.parse_dyld_cache_header(
            fake_dyld_cache("x86_64"), "dyld_shared_cache_x86_64")
        self.assertEqual(info["arch"], "x86_64")
        # Nom seul, magic absent (cache factice tronqué, .1, etc.)
        info = inv.parse_dyld_cache_header(b"\x00" * 32,
                                           "dyld_shared_cache_arm64e.1")
        self.assertEqual(info["arch"], "arm64e")
        self.assertIsNone(inv.parse_dyld_cache_header(b"\x00" * 32, "foo"))


class TestInventoryTree(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name) / "System"
        (self.root / "Library/Frameworks/SkyLight.framework/Versions/A").mkdir(parents=True)
        (self.root / "Library/dyld").mkdir(parents=True)
        (self.root / "usr/libexec").mkdir(parents=True)

        # Framework fat x86_64 + arm64e (cas « il reste du x64 »)
        (self.root / "Library/Frameworks/SkyLight.framework/Versions/A/SkyLight").write_bytes(
            fat_macho([(CPU_X86_64, SUBTYPE_X86_64_ALL),
                       (CPU_ARM64, SUBTYPE_ARM64E)]))
        # Binaire thin arm64 seulement
        (self.root / "usr/libexec/WindowServer").write_bytes(
            thin_macho(CPU_ARM64, SUBTYPE_ARM64E))
        # Binaire thin x86_64 seulement
        (self.root / "usr/libexec/launchd").write_bytes(
            thin_macho(CPU_X86_64, SUBTYPE_X86_64_ALL))
        # Non-Mach-O
        (self.root / "usr/libexec/readme.txt").write_text("pas un binaire\n")
        # Shared caches factices
        (self.root / "Library/dyld/dyld_shared_cache_x86_64").write_bytes(
            fake_dyld_cache("x86_64"))
        (self.root / "Library/dyld/dyld_shared_cache_arm64e").write_bytes(
            fake_dyld_cache("arm64e"))
        # Header corrompu : doit finir en erreur, pas planter
        (self.root / "usr/libexec/casse").write_bytes(
            struct.pack(">II", 0xCAFEBABE, 3))

    def tearDown(self):
        self.tmp.cleanup()

    def test_inventory_counts(self):
        result = inv.build_inventory([self.root], do_hash=True)
        s = result["summary"]
        self.assertEqual(s["macho_files"], 3)
        self.assertEqual(s["macho_fat"], 1)
        self.assertEqual(s["macho_thin"], 2)
        self.assertEqual(s["dyld_shared_caches"], 2)
        self.assertEqual(s["x86_64_files"], 2)  # SkyLight + launchd
        self.assertEqual(s["files_by_arch"]["x86_64"], 3)  # + cache x86_64
        self.assertEqual(s["files_by_arch"]["arm64e"], 3)
        self.assertEqual(s["errors"], 1)

        x86_paths = [Path(e["path"]).name for e in result["x86_64_binaries"]]
        self.assertEqual(x86_paths, ["SkyLight", "launchd"])
        for entry in result["x86_64_binaries"]:
            self.assertEqual(len(entry["sha256"]), 64)
            self.assertGreater(entry["size"], 0)

    def test_focus(self):
        result = inv.build_inventory([self.root])
        focus = {f["target"]: f for f in result["focus_results"]}
        self.assertEqual(focus["SkyLight"]["found"], 1)
        self.assertEqual(focus["SkyLight"]["with_x86_64"], 1)
        self.assertEqual(focus["WindowServer"]["found"], 1)
        self.assertEqual(focus["WindowServer"]["with_x86_64"], 0)
        self.assertEqual(focus["launchd"]["with_x86_64"], 1)
        self.assertEqual(focus["Metal"]["found"], 0)

    def test_custom_focus_and_no_hash(self):
        result = inv.build_inventory([self.root], focus=["SkyLight"])
        self.assertEqual([f["target"] for f in result["focus_results"]],
                         ["SkyLight"])
        self.assertIsNone(result["x86_64_binaries"][0]["sha256"])

    def test_missing_root_is_error_not_crash(self):
        result = inv.build_inventory([Path(self.tmp.name) / "inexistant"])
        self.assertEqual(result["summary"]["errors"], 1)
        self.assertEqual(result["summary"]["files_scanned"], 0)

    def test_symlink_loop_safe(self):
        # Boucle de symlink : ne doit ni boucler ni doubler le comptage.
        try:
            (self.root / "boucle").symlink_to(self.root, target_is_directory=True)
            (self.root / "lien-skylight").symlink_to(
                self.root / "Library/Frameworks/SkyLight.framework/Versions/A/SkyLight")
        except (OSError, NotImplementedError):
            self.skipTest("symlinks non supportés ici")
        for follow in (False, True):
            result = inv.build_inventory([self.root], follow_symlinks=follow)
            self.assertEqual(result["summary"]["x86_64_files"], 2)

    def test_cli_writes_json_and_md(self):
        out = Path(self.tmp.name)
        rc = inv.main([str(self.root),
                       "--json", str(out / "inv.json"),
                       "--md", str(out / "inv.md"),
                       "--focus", "SkyLight,launchd"])
        self.assertEqual(rc, 0)
        data = json.loads((out / "inv.json").read_text(encoding="utf-8"))
        self.assertEqual(data["summary"]["x86_64_files"], 2)
        md = (out / "inv.md").read_text(encoding="utf-8")
        self.assertIn("SkyLight", md)
        self.assertIn("dyld shared caches", md)


if __name__ == "__main__":
    unittest.main()
