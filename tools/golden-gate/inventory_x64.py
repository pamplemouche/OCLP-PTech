#!/usr/bin/env python3
"""
inventory_x64.py — inventaire du code x86_64 restant dans un arbre macOS.

Prend un ou plusieurs chemins racines (volume System monté, cryptex monté,
arbre extrait d'un IPSW, SharedSupport monté…) et produit :
  - un inventaire JSON ;
  - un résumé Markdown.

Principe : on ne lit que les en-têtes des fichiers (quelques Ko) pour
détecter les Mach-O (fat et thin, 32/64 bits, little/big endian) et relever
l'architecture de chaque slice. Aucun code des fichiers analysés n'est
exécuté, chargé ou importé : parsing manuel des headers, stdlib uniquement.

Les dyld shared caches (dyld_shared_cache_*) sont repérés par nom de fichier
et, quand c'est possible, par leur magic « dyld_v1 » qui nomme l'archi.

Usage :
    python3 inventory_x64.py /Volumes/System /Volumes/Cryptex \\
        --json inventory.json --md inventory.md [--hash] [--all]
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import struct
import sys
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

# --------------------------------------------------------------------------
# Constantes Mach-O (voir <mach-o/loader.h> et <mach/machine.h>)
# --------------------------------------------------------------------------

# Magics tels qu'ils apparaissent en octets au début du fichier.
THIN_MAGICS = {
    b"\xfe\xed\xfa\xce": (">", 32),  # MH_MAGIC    (big endian, 32 bits)
    b"\xce\xfa\xed\xfe": ("<", 32),  # MH_CIGAM    (little endian, 32 bits)
    b"\xfe\xed\xfa\xcf": (">", 64),  # MH_MAGIC_64 (big endian, 64 bits)
    b"\xcf\xfa\xed\xfe": ("<", 64),  # MH_CIGAM_64 (little endian, 64 bits)
}
FAT_MAGICS = {
    b"\xca\xfe\xba\xbe": (">", 32),  # FAT_MAGIC    (big endian)
    b"\xbe\xba\xfe\xca": ("<", 32),  # FAT_CIGAM    (little endian)
    b"\xca\xfe\xba\xbf": (">", 64),  # FAT_MAGIC_64 (big endian)
    b"\xbf\xba\xfe\xca": ("<", 64),  # FAT_CIGAM_64 (little endian)
}

CPU_ARCH_ABI64 = 0x01000000
CPU_ARCH_ABI64_32 = 0x02000000

CPU_TYPES = {
    7: "i386",
    CPU_ARCH_ABI64 | 7: "x86_64",
    12: "arm",
    CPU_ARCH_ABI64 | 12: "arm64",
    CPU_ARCH_ABI64_32 | 12: "arm64_32",
    18: "ppc",
    CPU_ARCH_ABI64 | 18: "ppc64",
}

# Sous-types notables : (cputype, subtype masqué) -> nom précis.
CPU_SUBTYPES = {
    (CPU_ARCH_ABI64 | 7, 8): "x86_64h",    # CPU_SUBTYPE_X86_64_H
    (CPU_ARCH_ABI64 | 12, 2): "arm64e",    # CPU_SUBTYPE_ARM64E
    (CPU_ARCH_ABI64 | 12, 1): "arm64_v8",  # CPU_SUBTYPE_ARM64_V8
}

MAX_FAT_SLICES = 64          # garde-fou contre les headers corrompus
HEADER_READ_BYTES = 8192     # largement assez pour fat_header + slices
HASH_CHUNK_BYTES = 1024 * 1024

DEFAULT_FOCUS = [
    "SkyLight",
    "CoreGraphics",
    "Metal",
    "AppKit",
    "Foundation",
    "WindowServer",
    "launchd",
    "kernel",
]


def arch_name(cputype: int, cpusubtype: int) -> str:
    """Nom lisible d'une slice à partir de cputype/cpusubtype bruts."""
    subtype = cpusubtype & 0x00FFFFFF  # retirer les bits de capacité
    precise = CPU_SUBTYPES.get((cputype, subtype))
    if precise:
        return precise
    base = CPU_TYPES.get(cputype)
    if base:
        return base
    return f"cpu-{cputype:#x}-{subtype}"


def is_x86_64(arch: str) -> bool:
    return arch.startswith("x86_64")


# --------------------------------------------------------------------------
# Parsing des en-têtes (lecture seule, aucun chargement de code)
# --------------------------------------------------------------------------

def parse_macho_header(data: bytes) -> dict | None:
    """
    Parse le début d'un fichier. Retourne None si ce n'est pas un Mach-O,
    sinon {"format": "fat"|"thin", "bits": 32|64, "slices": [arch, …]}.
    Lève ValueError si le magic dit Mach-O mais que le header est tronqué
    ou incohérent (l'appelant consigne l'erreur et continue).
    """
    if len(data) < 4:
        return None
    magic = data[:4]

    if magic in THIN_MAGICS:
        endian, bits = THIN_MAGICS[magic]
        # mach_header[_64] : magic, cputype, cpusubtype, filetype, …
        if len(data) < 12:
            raise ValueError("header Mach-O thin tronqué")
        cputype, cpusubtype = struct.unpack_from(endian + "II", data, 4)
        return {
            "format": "thin",
            "bits": bits,
            "slices": [arch_name(cputype, cpusubtype)],
        }

    if magic in FAT_MAGICS:
        endian, bits = FAT_MAGICS[magic]
        if len(data) < 8:
            raise ValueError("header Mach-O fat tronqué")
        (nfat,) = struct.unpack_from(endian + "I", data, 4)
        if nfat == 0 or nfat > MAX_FAT_SLICES:
            raise ValueError(f"nfat_arch incohérent: {nfat}")
        # fat_arch : cputype, cpusubtype, offset, size, align (20 octets)
        # fat_arch_64 : cputype, cpusubtype, offset(u64), size(u64),
        #               align, reserved (32 octets)
        entry_size = 32 if bits == 64 else 20
        needed = 8 + nfat * entry_size
        if len(data) < needed:
            raise ValueError(
                f"header fat tronqué: {nfat} slices annoncées, "
                f"{len(data)} octets lus"
            )
        slices = []
        for i in range(nfat):
            off = 8 + i * entry_size
            cputype, cpusubtype = struct.unpack_from(endian + "II", data, off)
            slices.append(arch_name(cputype, cpusubtype))
        return {"format": "fat", "bits": bits, "slices": slices}

    return None


def parse_dyld_cache_header(data: bytes, filename: str) -> dict | None:
    """
    Repère un dyld shared cache par son nom et/ou son magic.
    Le magic fait 16 octets : « dyld_v1 » + archi, ex. b"dyld_v1  x86_64\\0".
    """
    by_name = filename.startswith("dyld_shared_cache_")
    arch = None
    if data[:7] == b"dyld_v1":
        token = data[7:32].split(b"\x00")[0].strip()
        try:
            arch = token.decode("ascii") or None
        except UnicodeDecodeError:
            arch = None
    if arch is None and by_name:
        # dyld_shared_cache_x86_64, dyld_shared_cache_arm64e.1, …
        suffix = filename[len("dyld_shared_cache_"):]
        arch = suffix.split(".")[0] or None
    if by_name or arch is not None:
        return {"format": "dyld_shared_cache", "arch": arch}
    return None


def sha256_streaming(path: Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as fh:
        while True:
            chunk = fh.read(HASH_CHUNK_BYTES)
            if not chunk:
                break
            digest.update(chunk)
    return digest.hexdigest()


# --------------------------------------------------------------------------
# Parcours
# --------------------------------------------------------------------------

def iter_files(roots, follow_symlinks: bool, errors: list, stats: Counter):
    """
    Génère les chemins de fichiers réguliers sous chaque racine.
    Par défaut les symlinks ne sont pas suivis (ni dossiers, ni fichiers) :
    dans un volume macOS, Versions/Current et les liens de frameworks
    créeraient doublons et boucles. Avec follow_symlinks, un ensemble
    d'inodes visités (dossiers et fichiers) empêche toute boucle.
    """
    visited_dirs: set[tuple[int, int]] = set()
    visited_files: set[tuple[int, int]] = set()

    for root in roots:
        root = Path(root)
        if not root.exists():
            errors.append({"path": str(root), "error": "racine introuvable"})
            continue
        if root.is_file():
            yield root
            continue
        for dirpath, dirnames, filenames in os.walk(
            root, topdown=True, followlinks=follow_symlinks
        ):
            # Tri pour un inventaire déterministe.
            dirnames.sort()
            filenames.sort()

            kept_dirs = []
            for name in dirnames:
                full = Path(dirpath) / name
                if full.is_symlink() and not follow_symlinks:
                    stats["symlink_dirs_skipped"] += 1
                    continue
                if follow_symlinks:
                    try:
                        st = full.stat()
                    except OSError as exc:
                        errors.append({"path": str(full), "error": str(exc)})
                        continue
                    key = (st.st_dev, st.st_ino)
                    if key in visited_dirs:
                        stats["symlink_dirs_skipped"] += 1
                        continue
                    visited_dirs.add(key)
                kept_dirs.append(name)
            dirnames[:] = kept_dirs

            for name in filenames:
                full = Path(dirpath) / name
                if full.is_symlink() and not follow_symlinks:
                    stats["symlink_files_skipped"] += 1
                    continue
                if follow_symlinks:
                    try:
                        st = full.stat()
                    except OSError as exc:
                        errors.append({"path": str(full), "error": str(exc)})
                        continue
                    key = (st.st_dev, st.st_ino)
                    if key in visited_files:
                        stats["duplicate_files_skipped"] += 1
                        continue
                    visited_files.add(key)
                yield full


def inspect_file(path: Path) -> dict | None:
    """
    Lit uniquement le début du fichier et classe :
    Mach-O, dyld shared cache, ou autre (None).
    """
    with open(path, "rb") as fh:
        head = fh.read(HEADER_READ_BYTES)
    cache = parse_dyld_cache_header(head, path.name)
    if cache is not None:
        return cache
    return parse_macho_header(head)


def matches_focus(path: Path, focus: list[str]) -> list[str]:
    """Cibles focus présentes dans un composant du chemin (insensible casse)."""
    components = [c.lower() for c in path.parts]
    hits = []
    for target in focus:
        t = target.lower()
        if any(t in comp for comp in components):
            hits.append(target)
    return hits


def _dsc_summary(path: Path, focus: list[str]) -> dict:
    """Parse le contenu d'un dyld shared cache via dsc_inventory.py."""
    script_dir = str(Path(__file__).resolve().parent)
    if script_dir not in sys.path:
        sys.path.insert(0, script_dir)
    import dsc_inventory

    cache = dsc_inventory.parse_cache(path)
    images = dsc_inventory.all_images(cache)
    return {
        "arch": cache["arch"],
        "uuid": cache["uuid"],
        "cache_type": cache["cache_type"],
        "platform": cache["platform"],
        "os_version": cache["os_version"],
        "images_count": cache["images_count"],
        "total_images_with_subcaches": len(images),
        "subcaches_declared": len(cache["subcaches_declared"]),
        "subcaches_parsed": len(cache["subcaches"]),
        "image_paths": [i["path"] for i in images if i["path"]],
        "focus": {
            fr["target"]: fr["found"]
            for fr in dsc_inventory.focus_results(images, focus)
        },
        "warnings": cache["warnings"],
    }


def build_inventory(
    roots,
    focus: list[str] | None = None,
    do_hash: bool = False,
    follow_symlinks: bool = False,
    include_all: bool = False,
    parse_dsc: bool = False,
) -> dict:
    focus = list(focus) if focus else list(DEFAULT_FOCUS)
    errors: list[dict] = []
    stats: Counter = Counter()
    arch_files: Counter = Counter()    # fichiers contenant l'archi
    arch_slices: Counter = Counter()   # slices au total
    x86_entries: list[dict] = []
    cache_entries: list[dict] = []
    all_entries: list[dict] = []
    focus_hits: dict[str, list[dict]] = {t: [] for t in focus}

    for path in iter_files(roots, follow_symlinks, errors, stats):
        stats["files_scanned"] += 1
        try:
            size = path.stat().st_size
            info = inspect_file(path)
        except (OSError, ValueError) as exc:
            errors.append({"path": str(path), "error": str(exc)})
            continue
        if info is None:
            continue

        if info["format"] == "dyld_shared_cache":
            stats["dyld_shared_caches"] += 1
            entry = {
                "path": str(path),
                "arch": info["arch"],
                "size": size,
                "sha256": None,
            }
            if info["arch"]:
                arch_files[info["arch"]] += 1
                arch_slices[info["arch"]] += 1
            if do_hash:
                try:
                    entry["sha256"] = sha256_streaming(path)
                except OSError as exc:
                    errors.append({"path": str(path), "error": str(exc)})
            if parse_dsc and re.fullmatch(
                r"dyld_shared_cache_[A-Za-z0-9_]+", path.name
            ):
                # Cache principal uniquement : les sous-caches (.01, .02…)
                # sont suivis par dsc_inventory depuis le principal, les
                # parser aussi comme racines multiplierait les images.
                try:
                    entry["dsc"] = _dsc_summary(path, focus)
                    stats["dsc_images"] += entry["dsc"][
                        "total_images_with_subcaches"
                    ]
                except Exception as exc:  # cache illisible : on consigne
                    entry["dsc"] = None
                    errors.append({
                        "path": str(path),
                        "error": f"dsc_inventory: {exc}",
                    })
            cache_entries.append(entry)
            for target in matches_focus(path, focus):
                focus_hits[target].append(entry)
            continue

        stats["macho_files"] += 1
        stats[f"macho_{info['format']}"] += 1
        slices = info["slices"]
        for arch in set(slices):
            arch_files[arch] += 1
        for arch in slices:
            arch_slices[arch] += 1

        has_x86 = any(is_x86_64(a) for a in slices)
        entry = {
            "path": str(path),
            "format": info["format"],
            "bits": info["bits"],
            "archs": slices,
            "has_x86_64": has_x86,
            "size": size,
            "sha256": None,
        }
        if has_x86:
            stats["x86_64_files"] += 1
            stats["x86_64_bytes"] += size
            if do_hash:
                try:
                    entry["sha256"] = sha256_streaming(path)
                except OSError as exc:
                    errors.append({"path": str(path), "error": str(exc)})
            x86_entries.append(entry)
        if include_all:
            all_entries.append(entry)
        for target in matches_focus(path, focus):
            focus_hits[target].append(entry)

    x86_entries.sort(key=lambda e: e["path"])
    cache_entries.sort(key=lambda e: e["path"])

    focus_results = []
    for target in focus:
        hits = sorted(focus_hits[target], key=lambda e: e["path"])
        focus_results.append(
            {
                "target": target,
                "found": len(hits),
                "with_x86_64": sum(
                    1
                    for h in hits
                    if h.get("has_x86_64")
                    or (h.get("arch") and is_x86_64(h["arch"]))
                ),
                "entries": hits,
            }
        )

    inventory = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "roots": [str(r) for r in roots],
        "focus": focus,
        "hashed": do_hash,
        "summary": {
            "files_scanned": stats["files_scanned"],
            "macho_files": stats["macho_files"],
            "macho_fat": stats["macho_fat"],
            "macho_thin": stats["macho_thin"],
            "dyld_shared_caches": stats["dyld_shared_caches"],
            "dsc_images": stats["dsc_images"],
            "x86_64_files": stats["x86_64_files"],
            "x86_64_bytes": stats["x86_64_bytes"],
            "symlink_dirs_skipped": stats["symlink_dirs_skipped"],
            "symlink_files_skipped": stats["symlink_files_skipped"],
            "duplicate_files_skipped": stats["duplicate_files_skipped"],
            "errors": len(errors),
            "files_by_arch": dict(sorted(arch_files.items())),
            "slices_by_arch": dict(sorted(arch_slices.items())),
        },
        "x86_64_binaries": x86_entries,
        "dyld_shared_caches": cache_entries,
        "focus_results": focus_results,
        "errors": errors,
    }
    if include_all:
        inventory["all_macho"] = sorted(all_entries, key=lambda e: e["path"])
    return inventory


# --------------------------------------------------------------------------
# Rendu Markdown
# --------------------------------------------------------------------------

def _fmt_size(n: int) -> str:
    for unit in ("o", "Kio", "Mio", "Gio", "Tio"):
        if n < 1024 or unit == "Tio":
            return f"{n:.1f} {unit}" if unit != "o" else f"{n} o"
        n /= 1024
    return f"{n} o"


def _cell(text) -> str:
    return str(text).replace("|", "\\|")


def render_markdown(inv: dict) -> str:
    s = inv["summary"]
    lines = [
        "# Inventaire x86_64",
        "",
        f"- Généré : {inv['generated_at']}",
        "- Racines : " + ", ".join(f"`{r}`" for r in inv["roots"]),
        f"- Fichiers scannés : {s['files_scanned']}",
        f"- Mach-O : {s['macho_files']} "
        f"({s['macho_fat']} fat, {s['macho_thin']} thin)",
        f"- dyld shared caches : {s['dyld_shared_caches']}"
        + (f" ({s.get('dsc_images', 0)} images parsées avec --dsc)"
           if s.get("dsc_images") else ""),
        f"- Fichiers contenant du x86_64 : {s['x86_64_files']} "
        f"({_fmt_size(s['x86_64_bytes'])})",
        f"- Symlinks ignorés : {s['symlink_dirs_skipped']} dossiers, "
        f"{s['symlink_files_skipped']} fichiers",
        f"- Erreurs : {s['errors']}",
        "",
        "## Totaux par architecture",
        "",
        "| Architecture | Fichiers | Slices |",
        "|---|---:|---:|",
    ]
    archs = sorted(set(s["files_by_arch"]) | set(s["slices_by_arch"]))
    for arch in archs:
        lines.append(
            f"| {_cell(arch)} | {s['files_by_arch'].get(arch, 0)} "
            f"| {s['slices_by_arch'].get(arch, 0)} |"
        )
    if not archs:
        lines.append("| — | 0 | 0 |")

    lines += ["", "## Focus", ""]
    lines += ["| Cible | Trouvés | Avec x86_64 |", "|---|---:|---:|"]
    for fr in inv["focus_results"]:
        lines.append(
            f"| {_cell(fr['target'])} | {fr['found']} | {fr['with_x86_64']} |"
        )
    for fr in inv["focus_results"]:
        if not fr["entries"]:
            continue
        lines += ["", f"### {fr['target']}", ""]
        for e in fr["entries"]:
            archs_txt = ", ".join(e.get("archs") or [e.get("arch") or "?"])
            lines.append(f"- `{e['path']}` — {archs_txt} ({_fmt_size(e['size'])})")

    lines += ["", "## dyld shared caches", ""]
    if inv["dyld_shared_caches"]:
        lines += ["| Chemin | Archi | Taille | Images (DSC) | sha256 |",
                  "|---|---|---:|---:|---|"]
        for e in inv["dyld_shared_caches"]:
            dsc = e.get("dsc") or {}
            images = dsc.get("total_images_with_subcaches")
            lines.append(
                f"| `{_cell(e['path'])}` | {_cell(e['arch'] or '?')} "
                f"| {_fmt_size(e['size'])} "
                f"| {images if images is not None else '—'} "
                f"| {e['sha256'] or '—'} |"
            )
            if dsc.get("focus"):
                hits = ", ".join(
                    f"{t}={n}" for t, n in dsc["focus"].items() if n
                )
                if hits:
                    lines.append(f"  - focus dans le cache : {hits}")
    else:
        lines.append("Aucun dyld shared cache trouvé.")

    lines += ["", "## Binaires contenant du x86_64", ""]
    if inv["x86_64_binaries"]:
        lines += [
            "| Chemin | Archis | Taille | sha256 |",
            "|---|---|---:|---|",
        ]
        for e in inv["x86_64_binaries"]:
            lines.append(
                f"| `{_cell(e['path'])}` | {_cell(', '.join(e['archs']))} "
                f"| {_fmt_size(e['size'])} | {e['sha256'] or '—'} |"
            )
    else:
        lines.append("Aucun binaire x86_64 trouvé.")

    if inv["errors"]:
        lines += ["", "## Erreurs", ""]
        for err in inv["errors"][:200]:
            lines.append(f"- `{err['path']}` : {err['error']}")
        if len(inv["errors"]) > 200:
            lines.append(f"- … et {len(inv['errors']) - 200} autres (voir JSON).")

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
        description="Inventaire du code x86_64 restant dans un arbre macOS "
        "(headers Mach-O uniquement, rien n'est exécuté)."
    )
    parser.add_argument(
        "roots",
        nargs="+",
        help="Racine(s) à scanner : volume System monté, cryptex monté, "
        "arbre extrait d'IPSW…",
    )
    parser.add_argument("--json", default="inventory.json",
                        help="Chemin du rapport JSON (défaut: inventory.json)")
    parser.add_argument("--md", default="inventory.md",
                        help="Chemin du résumé Markdown (défaut: inventory.md)")
    parser.add_argument(
        "--focus",
        action="append",
        metavar="CIBLE[,CIBLE…]",
        help="Cibles à suivre (répétable, séparées par des virgules). "
        f"Défaut: {', '.join(DEFAULT_FOCUS)}",
    )
    parser.add_argument(
        "--hash",
        action="store_true",
        help="Calculer le sha256 (streaming) des fichiers x86_64 et des "
        "shared caches. Lent sur un gros volume, désactivé par défaut.",
    )
    parser.add_argument(
        "--follow-symlinks",
        action="store_true",
        help="Suivre les symlinks (protection anti-boucle par inodes). "
        "Par défaut ils sont ignorés pour éviter les doublons.",
    )
    parser.add_argument(
        "--all",
        action="store_true",
        help="Inclure aussi tous les Mach-O (pas seulement x86_64) dans le JSON.",
    )
    parser.add_argument(
        "--dsc",
        action="store_true",
        help="Parser aussi le contenu des dyld shared caches trouvés "
        "(images, sous-caches) via dsc_inventory.py, et l'embarquer "
        "dans le JSON sous la clé « dsc » de chaque cache.",
    )
    args = parser.parse_args(argv)

    inventory = build_inventory(
        args.roots,
        focus=parse_focus(args.focus),
        do_hash=args.hash,
        follow_symlinks=args.follow_symlinks,
        include_all=args.all,
        parse_dsc=args.dsc,
    )

    Path(args.json).write_text(
        json.dumps(inventory, indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )
    Path(args.md).write_text(render_markdown(inventory), encoding="utf-8")

    s = inventory["summary"]
    print(
        f"{s['files_scanned']} fichiers, {s['macho_files']} Mach-O, "
        f"{s['x86_64_files']} avec x86_64, "
        f"{s['dyld_shared_caches']} shared caches, {s['errors']} erreurs"
    )
    print(f"JSON : {args.json}")
    print(f"Markdown : {args.md}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
