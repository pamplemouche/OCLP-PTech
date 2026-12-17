#!/usr/bin/env python3
"""
dsc_inventory.py — inventaire du contenu d'un dyld shared cache.

Parse l'en-tête `dyld_cache_header`, la table des images
(`dyld_cache_image_info`), la table texte (`dyld_cache_image_text_info`),
les mappings et les sous-caches déclarés (`dyld_subcache_entry`), puis
produit un JSON + un résumé Markdown : architecture, UUID, nombre
d'images, chemins triés des librairies/frameworks, focus configurable.

Lecture seule, stdlib uniquement, aucun code du cache n'est exécuté ni
chargé : lectures bornées par `os.pread` (en-tête, tables, chaînes de
chemins), jamais le fichier entier — un cache Rosetta fait ~6 Go.

Format (offsets vérifiés contre deux sources, même ordre de champs) :
  - Apple, dyld open source, `dyld_cache_format.h` :
    https://github.com/apple-oss-distributions/dyld/blob/main/include/mach-o/dyld_cache_format.h
    (miroir consulté : https://git.jbjflab.top/admin/Filzajailed/raw/branch/main/XPF/external/ChOma/src/dyld_cache_format.h)
  - blacktop/ipsw, package Go `pkg/dyld`, type `CacheHeader` :
    https://pkg.go.dev/github.com/blacktop/ipsw/pkg/dyld

L'en-tête grandit à chaque OS : `mappingOffset` (première table après
l'en-tête) sert de taille d'en-tête, et seuls les champs entièrement
contenus dedans sont lus. Un cache ancien ou tronqué donne donc un
inventaire partiel avec avertissements, pas un crash.

Usage :
    python3 dsc_inventory.py dyld_shared_cache_x86_64 \\
        --json dsc.json --md dsc.md [--focus SkyLight,Metal] [--no-subcaches]
"""

from __future__ import annotations

import argparse
import json
import os
import struct
import sys
import uuid as uuid_mod
from datetime import datetime, timezone
from pathlib import Path

# --------------------------------------------------------------------------
# Format dyld_cache_header (dyld_cache_format.h)
#
# Champs dans l'ordre du struct C, avec leur type. Les offsets sont
# calculés en respectant l'alignement naturel (u64 aligné sur 8, etc.),
# comme le compilateur : ex. cacheSubType (u32) est suivi de 4 octets de
# padding avant objcOptsOffset (u64). Vérifié champ par champ contre
# l'en-tête Apple et contre CacheHeader de blacktop/ipsw.
# --------------------------------------------------------------------------

_FIELD_SPECS: list[tuple[str, str]] = [
    ("magic", "magic16"),
    ("mappingOffset", "u32"),
    ("mappingCount", "u32"),
    ("imagesOffsetOld", "u32"),
    ("imagesCountOld", "u32"),
    ("dyldBaseAddress", "u64"),
    ("codeSignatureOffset", "u64"),
    ("codeSignatureSize", "u64"),
    ("slideInfoOffsetUnused", "u64"),
    ("slideInfoSizeUnused", "u64"),
    ("localSymbolsOffset", "u64"),
    ("localSymbolsSize", "u64"),
    ("uuid", "uuid"),
    ("cacheType", "u64"),
    ("branchPoolsOffset", "u32"),
    ("branchPoolsCount", "u32"),
    ("dyldInCacheMH", "u64"),
    ("dyldInCacheEntry", "u64"),
    ("imagesTextOffset", "u64"),
    ("imagesTextCount", "u64"),
    ("patchInfoAddr", "u64"),
    ("patchInfoSize", "u64"),
    ("otherImageGroupAddrUnused", "u64"),
    ("otherImageGroupSizeUnused", "u64"),
    ("progClosuresAddr", "u64"),
    ("progClosuresSize", "u64"),
    ("progClosuresTrieAddr", "u64"),
    ("progClosuresTrieSize", "u64"),
    ("platform", "u32"),
    ("formatVersionBits", "u32"),  # bitfield: formatVersion:8 + drapeaux
    ("sharedRegionStart", "u64"),
    ("sharedRegionSize", "u64"),
    ("maxSlide", "u64"),
    ("dylibsImageArrayAddr", "u64"),
    ("dylibsImageArraySize", "u64"),
    ("dylibsTrieAddr", "u64"),
    ("dylibsTrieSize", "u64"),
    ("otherImageArrayAddr", "u64"),
    ("otherImageArraySize", "u64"),
    ("otherTrieAddr", "u64"),
    ("otherTrieSize", "u64"),
    ("mappingWithSlideOffset", "u32"),
    ("mappingWithSlideCount", "u32"),
    ("dylibsPBLStateArrayAddrUnused", "u64"),
    ("dylibsPBLSetAddr", "u64"),
    ("programsPBLSetPoolAddr", "u64"),
    ("programsPBLSetPoolSize", "u64"),
    ("programTrieAddr", "u64"),
    ("programTrieSize", "u32"),
    ("osVersion", "u32"),
    ("altPlatform", "u32"),
    ("altOsVersion", "u32"),
    ("swiftOptsOffset", "u64"),
    ("swiftOptsSize", "u64"),
    ("subCacheArrayOffset", "u32"),
    ("subCacheArrayCount", "u32"),
    ("symbolFileUUID", "uuid"),
    ("rosettaReadOnlyAddr", "u64"),
    ("rosettaReadOnlySize", "u64"),
    ("rosettaReadWriteAddr", "u64"),
    ("rosettaReadWriteSize", "u64"),
    ("imagesOffset", "u32"),
    ("imagesCount", "u32"),
    ("cacheSubType", "u32"),
    ("objcOptsOffset", "u64"),
    ("objcOptsSize", "u64"),
    ("cacheAtlasOffset", "u64"),
    ("cacheAtlasSize", "u64"),
    ("dynamicDataOffset", "u64"),
    ("dynamicDataMaxSize", "u64"),
    ("tproMappingsOffset", "u32"),
    ("tproMappingsCount", "u32"),
    # Champs plus récents (functionVariantInfo, prewarmingData,
    # imageNamesOffset… selon les builds) : non parsés, l'en-tête réel
    # peut donc être plus grand que KNOWN_HEADER_SIZE, c'est normal.
]

_KIND_SIZE = {"magic16": 16, "uuid": 16, "u32": 4, "u64": 8}
_KIND_ALIGN = {"magic16": 1, "uuid": 1, "u32": 4, "u64": 8}


def _compute_offsets() -> dict[str, tuple[int, str]]:
    offsets: dict[str, tuple[int, str]] = {}
    pos = 0
    for name, kind in _FIELD_SPECS:
        align = _KIND_ALIGN[kind]
        pos = (pos + align - 1) // align * align
        offsets[name] = (pos, kind)
        pos += _KIND_SIZE[kind]
    return offsets


FIELD_OFFSETS = _compute_offsets()
KNOWN_HEADER_SIZE = max(
    off + _KIND_SIZE[kind] for off, kind in FIELD_OFFSETS.values()
)

# dyld_cache_image_info : address, modTime, inode (u64×3),
# pathFileOffset, pad (u32×2) = 32 octets.
IMAGE_INFO = struct.Struct("<QQQII")
# dyld_cache_image_text_info : uuid[16], loadAddress u64,
# textSegmentSize u32, pathOffset u32 = 32 octets.
IMAGE_TEXT_INFO = struct.Struct("<16sQII")
# dyld_cache_mapping_info : address, size, fileOffset (u64×3),
# maxProt, initProt (u32×2) = 32 octets.
MAPPING_INFO = struct.Struct("<QQQII")
# dyld_subcache_entry_v1 : uuid[16] + cacheVMOffset u64 = 24 octets.
# dyld_subcache_entry    : + fileSuffix[32] = 56 octets.
SUBCACHE_V1_SIZE = 24
SUBCACHE_SIZE = 56

HEADER_READ_BYTES = 64 * 1024
MAX_PATH_BYTES = 4096
MAX_IMAGES = 1_000_000
MAX_MAPPINGS = 4096
MAX_SUBCACHES = 1024
MAX_DEPTH = 4

DEFAULT_FOCUS = [
    "SkyLight",
    "CoreGraphics",
    "Metal",
    "AppKit",
    "Foundation",
    "WindowServer",
]

CACHE_TYPES = {0: "development", 1: "production", 2: "multi-cache"}
PLATFORMS = {
    1: "macOS", 2: "iOS", 3: "tvOS", 4: "watchOS", 5: "bridgeOS",
    6: "Mac Catalyst", 7: "iOS Simulator", 8: "tvOS Simulator",
    9: "watchOS Simulator", 10: "DriverKit",
}


class DscError(Exception):
    """Fichier illisible comme dyld shared cache (mauvais magic, vide…)."""


def _fmt_uuid(raw: bytes) -> str:
    return str(uuid_mod.UUID(bytes=raw)).upper()


def _decode_os_version(raw: int) -> str | None:
    """osVersion est packé major<<16 | minor<<8 | patch (ex. 27.2.1)."""
    if raw == 0:
        return None
    major, minor, patch = raw >> 16, (raw >> 8) & 0xFF, raw & 0xFF
    if major == 0 or major > 99:
        return None
    return f"{major}.{minor}.{patch}" if patch else f"{major}.{minor}"


class _Reader:
    """Lectures bornées par pread : jamais tout le fichier en RAM."""

    def __init__(self, path: Path):
        self.path = path
        self.fd = os.open(path, os.O_RDONLY)
        self.size = os.fstat(self.fd).st_size

    def close(self) -> None:
        os.close(self.fd)

    def read_at(self, offset: int, length: int) -> bytes:
        if offset < 0 or length <= 0 or offset >= self.size:
            return b""
        length = min(length, self.size - offset)
        chunks = []
        got = 0
        while got < length:
            chunk = os.pread(self.fd, length - got, offset + got)
            if not chunk:
                break
            chunks.append(chunk)
            got += len(chunk)
        return b"".join(chunks)

    def read_cstring(self, offset: int, limit: int = MAX_PATH_BYTES) -> str | None:
        data = self.read_at(offset, limit)
        if not data:
            return None
        nul = data.find(b"\x00")
        if nul >= 0:
            data = data[:nul]
        if not data:
            return None
        return data.decode("utf-8", errors="replace")


def _parse_header(reader: _Reader, warnings: list[str]) -> dict:
    head = reader.read_at(0, min(HEADER_READ_BYTES, reader.size))
    if len(head) < 16 or not head[:7] == b"dyld_v1":
        raise DscError(
            f"magic dyld_v1 absent (début: {head[:16]!r}) — "
            "pas un dyld shared cache"
        )
    magic = head[:16].split(b"\x00")[0].decode("ascii", errors="replace")
    arch = magic[7:].strip() or None

    # Taille d'en-tête réelle : mappingOffset si cohérent, sinon ce qu'on a.
    header_len = len(head)
    mapping_offset = None
    if len(head) >= 20:
        (mapping_offset,) = struct.unpack_from("<I", head, 16)
        if 32 <= mapping_offset <= reader.size:
            header_len = mapping_offset
        else:
            warnings.append(
                f"mappingOffset incohérent ({mapping_offset}), "
                f"taille de fichier {reader.size} : en-tête lu au mieux"
            )
            mapping_offset = None
    if header_len < KNOWN_HEADER_SIZE:
        warnings.append(
            f"en-tête de {header_len} octets < {KNOWN_HEADER_SIZE} connus : "
            "cache ancien ou tronqué, champs manquants ignorés"
        )

    fields: dict = {}
    for name, (off, kind) in FIELD_OFFSETS.items():
        if name == "magic":
            continue
        size = _KIND_SIZE[kind]
        if off + size > header_len or off + size > len(head):
            continue  # champ absent de cette version d'en-tête
        raw = head[off:off + size]
        if kind == "uuid":
            fields[name] = _fmt_uuid(raw)
        elif kind == "u32":
            fields[name] = struct.unpack("<I", raw)[0]
        else:
            fields[name] = struct.unpack("<Q", raw)[0]

    header = {
        "magic": magic,
        "arch": arch,
        "header_size": header_len,
        "known_header_size": KNOWN_HEADER_SIZE,
        "fields": fields,
    }
    if "cacheType" in fields:
        header["cache_type"] = CACHE_TYPES.get(
            fields["cacheType"], f"inconnu ({fields['cacheType']})"
        )
    if "platform" in fields:
        header["platform"] = PLATFORMS.get(
            fields["platform"], f"inconnue ({fields['platform']})"
        )
    if "osVersion" in fields:
        header["os_version"] = _decode_os_version(fields["osVersion"])
    if "formatVersionBits" in fields:
        bits = fields["formatVersionBits"]
        header["format_version"] = bits & 0xFF
        header["flags"] = {
            "dylibs_expected_on_disk": bool(bits & (1 << 8)),
            "simulator": bool(bits & (1 << 9)),
            "locally_built_cache": bool(bits & (1 << 10)),
            "built_from_chained_fixups": bool(bits & (1 << 11)),
        }
    return header


def _read_table(reader, offset, count, entry_struct, label, warnings, cap):
    """Lit une table d'entrées de taille fixe, bornée et tolérante."""
    if not offset or not count:
        return []
    if count > cap:
        warnings.append(f"{label}: count incohérent ({count}), plafonné à {cap}")
        count = cap
    total = count * entry_struct.size
    data = reader.read_at(offset, total)
    if len(data) < total:
        warnings.append(
            f"{label}: table tronquée à l'offset {offset} "
            f"({len(data)}/{total} octets)"
        )
    whole = len(data) // entry_struct.size
    return [
        entry_struct.unpack_from(data, i * entry_struct.size)
        for i in range(whole)
    ]


def _parse_images(reader, fields, warnings) -> tuple[list[dict], str | None]:
    """Table des images : imagesOffset (récent) sinon imagesOffsetOld."""
    offset = fields.get("imagesOffset") or 0
    count = fields.get("imagesCount") or 0
    source = "imagesOffset"
    if not offset or not count:
        offset = fields.get("imagesOffsetOld") or 0
        count = fields.get("imagesCountOld") or 0
        source = "imagesOffsetOld"
    if not offset or not count:
        warnings.append("aucune table d'images (imagesOffset/Old vides)")
        return [], None
    rows = _read_table(
        reader, offset, count, IMAGE_INFO, "images", warnings, MAX_IMAGES
    )
    images = []
    for address, mod_time, inode, path_offset, _pad in rows:
        path = reader.read_cstring(path_offset) if path_offset else None
        images.append({
            "path": path,
            "address": address,
            "mod_time": mod_time,
            "inode": inode,
            "path_file_offset": path_offset,
        })
    return images, source


def _parse_images_text(reader, fields, warnings) -> list[dict]:
    offset = fields.get("imagesTextOffset") or 0
    count = fields.get("imagesTextCount") or 0
    if not offset or not count:
        return []
    rows = _read_table(
        reader, offset, count, IMAGE_TEXT_INFO, "imagesText",
        warnings, MAX_IMAGES,
    )
    out = []
    for raw_uuid, load_address, text_size, path_offset in rows:
        out.append({
            "path": reader.read_cstring(path_offset) if path_offset else None,
            "uuid": _fmt_uuid(raw_uuid),
            "load_address": load_address,
            "text_segment_size": text_size,
        })
    return out


def _parse_mappings(reader, fields, warnings) -> list[dict]:
    rows = _read_table(
        reader, fields.get("mappingOffset") or 0,
        fields.get("mappingCount") or 0, MAPPING_INFO, "mappings",
        warnings, MAX_MAPPINGS,
    )
    return [
        {
            "address": address, "size": size, "file_offset": file_offset,
            "max_prot": max_prot, "init_prot": init_prot,
        }
        for address, size, file_offset, max_prot, init_prot in rows
    ]


def _plausible_suffix(raw: bytes) -> str | None:
    """fileSuffix[32] : ex. ".1", ".25.data", ".03.development"."""
    text = raw.split(b"\x00")[0]
    if not text or not text.startswith(b"."):
        return None
    try:
        decoded = text.decode("ascii")
    except UnicodeDecodeError:
        return None
    if all(32 <= ord(c) < 127 for c in decoded):
        return decoded
    return None


def _parse_subcaches(reader, fields, warnings) -> list[dict]:
    offset = fields.get("subCacheArrayOffset") or 0
    count = fields.get("subCacheArrayCount") or 0
    if not offset or not count:
        return []
    if count > MAX_SUBCACHES:
        warnings.append(f"sous-caches: count incohérent ({count}), plafonné")
        count = MAX_SUBCACHES
    # v1 (24 octets, sans suffixe) ou actuel (56, avec fileSuffix) :
    # on tranche sur la plausibilité du suffixe de la première entrée.
    probe = reader.read_at(offset, SUBCACHE_SIZE)
    entry_size = SUBCACHE_V1_SIZE
    if len(probe) == SUBCACHE_SIZE and _plausible_suffix(
        probe[SUBCACHE_V1_SIZE:SUBCACHE_SIZE]
    ):
        entry_size = SUBCACHE_SIZE
    data = reader.read_at(offset, count * entry_size)
    if len(data) < count * entry_size:
        warnings.append("table des sous-caches tronquée")
    entries = []
    for i in range(len(data) // entry_size):
        chunk = data[i * entry_size:(i + 1) * entry_size]
        raw_uuid = chunk[:16]
        (vm_offset,) = struct.unpack_from("<Q", chunk, 16)
        suffix = None
        if entry_size == SUBCACHE_SIZE:
            suffix = _plausible_suffix(chunk[SUBCACHE_V1_SIZE:SUBCACHE_SIZE])
        entries.append({
            "index": i,
            "uuid": _fmt_uuid(raw_uuid),
            "cache_vm_offset": vm_offset,
            "file_suffix": suffix,
            "entry_size": entry_size,
        })
    return entries


def parse_cache(path, follow_subcaches: bool = True, _depth: int = 0,
                _seen: set | None = None) -> dict:
    """
    Inventorie un dyld shared cache (et ses sous-caches voisins).
    Lève DscError si ce n'est pas un cache ; sinon retourne toujours un
    dict, avec `warnings` pour tout ce qui est tronqué/incohérent.
    """
    path = Path(path)
    warnings: list[str] = []
    reader = _Reader(path)
    try:
        header = _parse_header(reader, warnings)
        fields = header["fields"]
        images, images_source = _parse_images(reader, fields, warnings)
        images_text = _parse_images_text(reader, fields, warnings)
        mappings = _parse_mappings(reader, fields, warnings)
        subcache_entries = _parse_subcaches(reader, fields, warnings)
        size = reader.size
    finally:
        reader.close()

    # Fusion imagesText -> images par chemin (uuid + taille __TEXT).
    text_by_path = {t["path"]: t for t in images_text if t["path"]}
    for img in images:
        text = text_by_path.get(img["path"])
        if text:
            img["uuid"] = text["uuid"]
            img["text_segment_size"] = text["text_segment_size"]

    name = path.name
    kind = "aot" if ".aot" in name else (
        "symbols" if name.endswith(".symbols") else "main-or-subcache"
    )

    result = {
        "path": str(path),
        "name": name,
        "kind": kind,
        "size": size,
        "arch": header["arch"],
        "uuid": fields.get("uuid"),
        "symbol_file_uuid": fields.get("symbolFileUUID"),
        "cache_type": header.get("cache_type"),
        "platform": header.get("platform"),
        "os_version": header.get("os_version"),
        "format_version": header.get("format_version"),
        "flags": header.get("flags"),
        "header_size": header["header_size"],
        "header_fields": fields,
        "mappings": mappings,
        "images_source": images_source,
        "images_count": len(images),
        "images": sorted(images, key=lambda i: (i["path"] or "", i["address"])),
        "images_text_count": len(images_text),
        "subcaches_declared": subcache_entries,
        "subcaches": [],
        "warnings": warnings,
    }

    if follow_subcaches and subcache_entries and _depth < MAX_DEPTH:
        seen = _seen if _seen is not None else set()
        seen.add(str(path.resolve()))
        for entry in subcache_entries:
            suffix = entry["file_suffix"] or f".{entry['index'] + 1}"
            sibling = Path(str(path) + suffix)
            entry["resolved_path"] = str(sibling)
            entry["exists"] = sibling.is_file()
            if not entry["exists"]:
                warnings.append(f"sous-cache absent à côté : {sibling.name}")
                continue
            if str(sibling.resolve()) in seen:
                warnings.append(f"sous-cache déjà visité : {sibling.name}")
                continue
            seen.add(str(sibling.resolve()))
            try:
                sub = parse_cache(sibling, follow_subcaches=True,
                                  _depth=_depth + 1, _seen=seen)
            except (DscError, OSError) as exc:
                warnings.append(f"sous-cache {sibling.name} illisible : {exc}")
                continue
            if entry["uuid"] and sub["uuid"] and entry["uuid"] != sub["uuid"]:
                warnings.append(
                    f"UUID sous-cache {sibling.name} différent de celui "
                    f"déclaré ({sub['uuid']} != {entry['uuid']})"
                )
            result["subcaches"].append(sub)
    return result


def all_images(cache: dict) -> list[dict]:
    """Images du cache + sous-caches, dédupliquées par (chemin, adresse)."""
    seen: dict[tuple, dict] = {}
    stack = [cache]
    while stack:
        current = stack.pop()
        for img in current["images"]:
            seen.setdefault((img["path"], img["address"]), img)
        stack.extend(current["subcaches"])
    return sorted(seen.values(), key=lambda i: (i["path"] or "", i["address"]))


def focus_results(images: list[dict], focus: list[str]) -> list[dict]:
    out = []
    for target in focus:
        t = target.lower()
        hits = [
            img for img in images
            if img["path"] and any(
                t in comp.lower() for comp in img["path"].split("/")
            )
        ]
        out.append({"target": target, "found": len(hits), "entries": hits})
    return out


def build_report(cache_paths, focus=None, follow_subcaches=True) -> dict:
    focus = list(focus) if focus else list(DEFAULT_FOCUS)
    caches = []
    errors = []
    for path in cache_paths:
        try:
            caches.append(parse_cache(path, follow_subcaches=follow_subcaches))
        except (DscError, OSError) as exc:
            errors.append({"path": str(path), "error": str(exc)})
    merged: dict[tuple, dict] = {}
    for cache in caches:
        for img in all_images(cache):
            merged.setdefault((img["path"], img["address"]), img)
    images = sorted(merged.values(),
                    key=lambda i: (i["path"] or "", i["address"]))
    return {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "focus": focus,
        "caches": caches,
        "errors": errors,
        "total_images": len(images),
        "image_paths": [i["path"] for i in images if i["path"]],
        "focus_results": focus_results(images, focus),
    }


# --------------------------------------------------------------------------
# Rendu Markdown
# --------------------------------------------------------------------------

def _fmt_size(n: int) -> str:
    value = float(n)
    for unit in ("o", "Kio", "Mio", "Gio", "Tio"):
        if value < 1024 or unit == "Tio":
            return f"{value:.1f} {unit}" if unit != "o" else f"{n} o"
        value /= 1024
    return f"{n} o"


def _cell(text) -> str:
    return str(text).replace("|", "\\|")


def _render_cache(lines: list[str], cache: dict, level: int) -> None:
    title = "#" * level
    lines += [
        f"{title} `{cache['name']}`",
        "",
        f"- Chemin : `{cache['path']}`",
        f"- Taille : {_fmt_size(cache['size'])}",
        f"- Architecture : {cache['arch'] or '?'}",
        f"- UUID : {cache['uuid'] or '?'}",
        f"- Type : {cache['cache_type'] or '?'}"
        + (f", plateforme {cache['platform']}" if cache["platform"] else "")
        + (f", OS {cache['os_version']}" if cache["os_version"] else ""),
        f"- En-tête : {cache['header_size']} octets "
        f"({len(cache['header_fields'])} champs connus lus)",
        f"- Images : {cache['images_count']}"
        + (f" (via {cache['images_source']})" if cache["images_source"] else "")
        + f", imagesText : {cache['images_text_count']}",
        f"- Mappings : {len(cache['mappings'])}",
    ]
    if cache["subcaches_declared"]:
        lines.append(
            f"- Sous-caches déclarés : {len(cache['subcaches_declared'])}"
        )
        for entry in cache["subcaches_declared"]:
            suffix = entry["file_suffix"] or f".{entry['index'] + 1} (supposé)"
            exists = entry.get("exists")
            state = "" if exists is None else (
                ", présent" if exists else ", ABSENT à côté"
            )
            lines.append(
                f"  - `{suffix}` UUID {entry['uuid']}, "
                f"VM offset {entry['cache_vm_offset']:#x}{state}"
            )
    for warning in cache["warnings"]:
        lines.append(f"- ⚠️ {warning}")
    lines.append("")
    for sub in cache["subcaches"]:
        _render_cache(lines, sub, min(level + 1, 6))


def render_markdown(report: dict) -> str:
    lines = [
        "# Inventaire dyld shared cache",
        "",
        f"- Généré : {report['generated_at']}",
        f"- Caches parsés : {len(report['caches'])}",
        f"- Images au total (dédupliquées, sous-caches inclus) : "
        f"{report['total_images']}",
        "",
        "## Focus",
        "",
        "| Cible | Images trouvées |",
        "|---|---:|",
    ]
    for fr in report["focus_results"]:
        lines.append(f"| {_cell(fr['target'])} | {fr['found']} |")
    for fr in report["focus_results"]:
        if not fr["entries"]:
            continue
        lines += ["", f"### {fr['target']}", ""]
        for img in fr["entries"]:
            extra = ""
            if img.get("text_segment_size"):
                extra = f" (__TEXT {_fmt_size(img['text_segment_size'])})"
            lines.append(f"- `{img['path']}`{extra}")
    lines.append("")
    for cache in report["caches"]:
        _render_cache(lines, cache, 2)
    lines += ["## Toutes les images", ""]
    if report["image_paths"]:
        lines += [f"- `{p}`" for p in report["image_paths"]]
    else:
        lines.append("Aucune image énumérée.")
    if report["errors"]:
        lines += ["", "## Erreurs", ""]
        lines += [f"- `{e['path']}` : {e['error']}" for e in report["errors"]]
    lines.append("")
    return "\n".join(lines)


# --------------------------------------------------------------------------
# CLI
# --------------------------------------------------------------------------

def parse_focus(values: list[str] | None) -> list[str]:
    if not values:
        return list(DEFAULT_FOCUS)
    focus: list[str] = []
    for value in values:
        for item in value.split(","):
            item = item.strip()
            if item and item not in focus:
                focus.append(item)
    return focus or list(DEFAULT_FOCUS)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Inventorie le contenu d'un dyld shared cache "
        "(en-tête, images, sous-caches ; rien n'est exécuté)."
    )
    parser.add_argument(
        "caches", nargs="+",
        help="Fichier(s) dyld_shared_cache_* à parser",
    )
    parser.add_argument("--json", default="dsc-inventory.json",
                        help="Rapport JSON (défaut: dsc-inventory.json)")
    parser.add_argument("--md", default="dsc-inventory.md",
                        help="Résumé Markdown (défaut: dsc-inventory.md)")
    parser.add_argument(
        "--focus", action="append", metavar="CIBLE[,CIBLE…]",
        help="Cibles à suivre (répétable). "
        f"Défaut: {', '.join(DEFAULT_FOCUS)}",
    )
    parser.add_argument(
        "--no-subcaches", action="store_true",
        help="Ne pas suivre les sous-caches déclarés présents à côté.",
    )
    args = parser.parse_args(argv)

    report = build_report(
        args.caches,
        focus=parse_focus(args.focus),
        follow_subcaches=not args.no_subcaches,
    )
    Path(args.json).write_text(
        json.dumps(report, indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )
    Path(args.md).write_text(render_markdown(report), encoding="utf-8")
    print(
        f"{len(report['caches'])} cache(s), "
        f"{report['total_images']} images, {len(report['errors'])} erreurs"
    )
    print(f"JSON : {args.json}")
    print(f"Markdown : {args.md}")
    return 1 if report["errors"] and not report["caches"] else 0


if __name__ == "__main__":
    sys.exit(main())
