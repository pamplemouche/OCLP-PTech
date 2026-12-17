#!/usr/bin/env python3
"""Tests de dsc_inventory.py — caches synthétiques, aucun binaire réel."""

import json
import struct
import tempfile
import unittest
import uuid as uuid_mod
from pathlib import Path

import dsc_inventory as dsc


def _set(buf: bytearray, name: str, value) -> None:
    off, kind = dsc.FIELD_OFFSETS[name]
    if kind == "uuid":
        buf[off:off + 16] = value
    elif kind == "u32":
        struct.pack_into("<I", buf, off, value)
    elif kind == "u64":
        struct.pack_into("<Q", buf, off, value)
    else:  # pragma: no cover
        raise AssertionError(kind)


def make_cache(
    path: Path,
    arch: str = "x86_64",
    images: list[str] | None = None,
    subcaches: list[tuple[bytes, int, str | None]] | None = None,
    header_size: int | None = None,
    use_old_images: bool = False,
    with_images_text: bool = True,
    cache_uuid: bytes | None = None,
) -> Path:
    """Fabrique un faux dyld shared cache minimal mais structurellement vrai."""
    images = images if images is not None else [
        "/System/Library/Frameworks/Foundation.framework/Versions/C/Foundation",
        "/System/Library/PrivateFrameworks/SkyLight.framework/Versions/A/SkyLight",
        "/usr/lib/libSystem.B.dylib",
    ]
    subcaches = subcaches or []
    header_size = header_size or dsc.KNOWN_HEADER_SIZE

    # Layout : en-tête | mappings | images | imagesText | sous-caches | chemins
    mapping_offset = header_size
    mapping_count = 1
    images_offset = mapping_offset + mapping_count * dsc.MAPPING_INFO.size
    images_text_offset = images_offset + len(images) * dsc.IMAGE_INFO.size
    subcache_offset = images_text_offset + (
        len(images) * dsc.IMAGE_TEXT_INFO.size if with_images_text else 0
    )
    entry_size = (
        dsc.SUBCACHE_SIZE
        if any(suffix for _u, _v, suffix in subcaches)
        else dsc.SUBCACHE_V1_SIZE
    )
    strings_offset = subcache_offset + len(subcaches) * entry_size

    strings = b""
    path_offsets = []
    for img in images:
        path_offsets.append(strings_offset + len(strings))
        strings += img.encode() + b"\x00"

    buf = bytearray(strings_offset + len(strings))
    magic = f"dyld_v1 {arch}".encode().ljust(15, b" ")[:15] + b"\x00"
    buf[0:16] = magic
    fields = {
        "mappingOffset": mapping_offset,
        "mappingCount": mapping_count,
        "dyldBaseAddress": 0x7FF800000000,
        "codeSignatureOffset": len(buf),
        "codeSignatureSize": 0,
        "uuid": cache_uuid or uuid_mod.UUID(
            "11111111-2222-3333-4444-555555555555").bytes,
        "cacheType": 2,
        "dyldInCacheMH": 0x7FF800001000,
        "imagesTextOffset": images_text_offset if with_images_text else 0,
        "imagesTextCount": len(images) if with_images_text else 0,
        "platform": 1,
        "formatVersionBits": 12 | (1 << 10),
        "sharedRegionStart": 0x7FF800000000,
        "sharedRegionSize": 0x100000000,
        "osVersion": (27 << 16) | (2 << 8) | 1,
        "subCacheArrayOffset": subcache_offset if subcaches else 0,
        "subCacheArrayCount": len(subcaches),
        "symbolFileUUID": uuid_mod.UUID(
            "AAAAAAAA-BBBB-CCCC-DDDD-EEEEEEEEEEEE").bytes,
        "cacheSubType": 1,
    }
    if use_old_images:
        fields["imagesOffsetOld"] = images_offset
        fields["imagesCountOld"] = len(images)
    else:
        fields["imagesOffset"] = images_offset
        fields["imagesCount"] = len(images)
    for name, value in fields.items():
        off, kind = dsc.FIELD_OFFSETS[name]
        if off + dsc._KIND_SIZE[kind] <= header_size:
            _set(buf, name, value)

    dsc.MAPPING_INFO.pack_into(
        buf, mapping_offset, 0x7FF800000000, 0x1000000, 0, 5, 5)
    for i, path_offset in enumerate(path_offsets):
        dsc.IMAGE_INFO.pack_into(
            buf, images_offset + i * dsc.IMAGE_INFO.size,
            0x7FF800010000 + i * 0x10000, 0, 0, path_offset, 0)
        if with_images_text:
            dsc.IMAGE_TEXT_INFO.pack_into(
                buf, images_text_offset + i * dsc.IMAGE_TEXT_INFO.size,
                uuid_mod.UUID(int=0xABC0 + i).bytes,
                0x7FF800010000 + i * 0x10000, 0x50000 + i, path_offset)
    for i, (sub_uuid, vm_offset, suffix) in enumerate(subcaches):
        base = subcache_offset + i * entry_size
        buf[base:base + 16] = sub_uuid
        struct.pack_into("<Q", buf, base + 16, vm_offset)
        if entry_size == dsc.SUBCACHE_SIZE and suffix:
            raw = suffix.encode()
            buf[base + 24:base + 24 + len(raw)] = raw
    buf[strings_offset:] = strings
    path.write_bytes(bytes(buf))
    return path


class DscInventoryTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def test_minimal_cache(self):
        cache = make_cache(self.dir / "dyld_shared_cache_x86_64")
        result = dsc.parse_cache(cache)
        self.assertEqual(result["arch"], "x86_64")
        self.assertEqual(result["uuid"], "11111111-2222-3333-4444-555555555555")
        self.assertEqual(result["cache_type"], "multi-cache")
        self.assertEqual(result["platform"], "macOS")
        self.assertEqual(result["os_version"], "27.2.1")
        self.assertEqual(result["format_version"], 12)
        self.assertTrue(result["flags"]["locally_built_cache"])
        self.assertEqual(result["images_count"], 3)
        self.assertEqual(result["images_source"], "imagesOffset")
        self.assertEqual(result["images_text_count"], 3)
        self.assertEqual(len(result["mappings"]), 1)
        paths = [i["path"] for i in result["images"]]
        self.assertEqual(paths, sorted(paths))
        skylight = next(i for i in result["images"] if "SkyLight" in i["path"])
        self.assertIn("uuid", skylight)  # fusionné depuis imagesText
        self.assertGreater(skylight["text_segment_size"], 0)
        self.assertEqual(result["warnings"], [])

    def test_focus(self):
        cache = make_cache(self.dir / "dyld_shared_cache_x86_64")
        report = dsc.build_report([cache])
        focus = {f["target"]: f["found"] for f in report["focus_results"]}
        self.assertEqual(focus["SkyLight"], 1)
        self.assertEqual(focus["Foundation"], 1)
        self.assertEqual(focus["Metal"], 0)
        self.assertEqual(focus["WindowServer"], 0)
        self.assertEqual(report["total_images"], 3)
        md = dsc.render_markdown(report)
        self.assertIn("SkyLight", md)
        json.dumps(report)  # sérialisable

    def test_subcache_with_suffix_followed(self):
        sub_uuid = uuid_mod.UUID("99999999-8888-7777-6666-555555555555").bytes
        main = make_cache(
            self.dir / "dyld_shared_cache_x86_64",
            subcaches=[(sub_uuid, 0x40000000, ".1")],
        )
        make_cache(
            self.dir / "dyld_shared_cache_x86_64.1",
            images=["/System/Library/Frameworks/Metal.framework/Versions/A/Metal"],
            cache_uuid=sub_uuid,
        )
        result = dsc.parse_cache(main)
        self.assertEqual(len(result["subcaches_declared"]), 1)
        self.assertEqual(result["subcaches_declared"][0]["file_suffix"], ".1")
        self.assertTrue(result["subcaches_declared"][0]["exists"])
        self.assertEqual(len(result["subcaches"]), 1)
        self.assertEqual(result["warnings"], [])
        images = dsc.all_images(result)
        self.assertEqual(len(images), 4)
        self.assertTrue(any("Metal" in i["path"] for i in images))

    def test_subcache_v1_and_missing(self):
        sub_uuid = uuid_mod.UUID(int=42).bytes
        main = make_cache(
            self.dir / "dyld_shared_cache_arm64e",
            arch="arm64e",
            subcaches=[(sub_uuid, 0x20000000, None)],  # v1, sans suffixe
        )
        result = dsc.parse_cache(main)
        entry = result["subcaches_declared"][0]
        self.assertEqual(entry["entry_size"], dsc.SUBCACHE_V1_SIZE)
        self.assertIsNone(entry["file_suffix"])
        self.assertFalse(entry["exists"])  # .1 supposé, absent
        self.assertTrue(any("absent" in w for w in result["warnings"]))

    def test_no_follow_subcaches(self):
        sub_uuid = uuid_mod.UUID(int=7).bytes
        main = make_cache(
            self.dir / "dyld_shared_cache_x86_64",
            subcaches=[(sub_uuid, 0, ".1")],
        )
        make_cache(self.dir / "dyld_shared_cache_x86_64.1",
                   cache_uuid=sub_uuid)
        result = dsc.parse_cache(main, follow_subcaches=False)
        self.assertEqual(result["subcaches"], [])
        self.assertNotIn("exists", result["subcaches_declared"][0])

    def test_old_images_table(self):
        cache = make_cache(self.dir / "dyld_shared_cache_x86_64",
                           use_old_images=True)
        result = dsc.parse_cache(cache)
        self.assertEqual(result["images_source"], "imagesOffsetOld")
        self.assertEqual(result["images_count"], 3)

    def test_truncated_header_partial(self):
        # En-tête coupé avant imagesOffset : inventaire partiel, pas de crash.
        cache = make_cache(self.dir / "dyld_shared_cache_x86_64",
                           header_size=200)
        result = dsc.parse_cache(cache)
        self.assertEqual(result["arch"], "x86_64")
        self.assertEqual(result["header_size"], 200)
        self.assertNotIn("imagesOffset", result["header_fields"])
        self.assertTrue(any("ancien ou tronqué" in w
                            for w in result["warnings"]))

    def test_truncated_file(self):
        cache = make_cache(self.dir / "dyld_shared_cache_x86_64")
        data = cache.read_bytes()
        cache.write_bytes(data[:300])  # coupé dans l'en-tête/tables
        result = dsc.parse_cache(cache)  # ne doit pas planter
        self.assertEqual(result["arch"], "x86_64")
        self.assertTrue(result["warnings"])

    def test_bad_magic(self):
        bogus = self.dir / "dyld_shared_cache_x86_64"
        bogus.write_bytes(b"\xcf\xfa\xed\xfe" + b"\x00" * 512)
        with self.assertRaises(dsc.DscError):
            dsc.parse_cache(bogus)
        report = dsc.build_report([bogus])
        self.assertEqual(len(report["errors"]), 1)
        self.assertEqual(report["total_images"], 0)

    def test_empty_file(self):
        empty = self.dir / "dyld_shared_cache_x86_64"
        empty.write_bytes(b"")
        with self.assertRaises(dsc.DscError):
            dsc.parse_cache(empty)

    def test_cli(self):
        cache = make_cache(self.dir / "dyld_shared_cache_x86_64")
        json_path = self.dir / "out.json"
        md_path = self.dir / "out.md"
        code = dsc.main([str(cache), "--json", str(json_path),
                         "--md", str(md_path), "--focus", "SkyLight,Metal"])
        self.assertEqual(code, 0)
        report = json.loads(json_path.read_text())
        self.assertEqual(report["total_images"], 3)
        self.assertIn("Inventaire dyld", md_path.read_text())

    def test_field_offsets(self):
        # Valeurs calculées à la main depuis dyld_cache_format.h.
        expected = {
            "mappingOffset": 16,
            "dyldBaseAddress": 32,
            "uuid": 88,
            "cacheType": 104,
            "dyldInCacheMH": 120,
            "imagesTextOffset": 136,
            "platform": 216,
            "sharedRegionStart": 224,
            "subCacheArrayOffset": 392,
            "symbolFileUUID": 400,
            "imagesOffset": 448,
            "objcOptsOffset": 464,  # padding après cacheSubType
        }
        for name, offset in expected.items():
            self.assertEqual(dsc.FIELD_OFFSETS[name][0], offset, name)
        self.assertEqual(dsc.KNOWN_HEADER_SIZE, 520)


if __name__ == "__main__":
    unittest.main()
