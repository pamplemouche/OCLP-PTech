#!/usr/bin/env python3
"""Validation de l'arbre golden/ (cibles, profils, packs, inputs, pins).

Contrôles :
- pins.json : commits 40-hex, URL https, noms uniques ;
- inputs.json : ids uniques, sha256 64-hex ou absence justifiée,
  binaires Apple uniquement depuis un domaine Apple, rien d'hébergé
  par PTech ;
- targets/*.json : format hao + bloc ptech, statut dans
  {proven, adapted, untested, blocked}, `proven` exige une preuve
  (tested.build/by/date), packs listés ;
- profiles/*.json, packs/*.json : schéma minimal du format hao ;
- aucun binaire Apple dans golden/ (hors vendor/ et inputs-cache/) :
  .ipsw/.pkg/.dmg/.aea/.kext, dyld_shared_cache_*, boot.efi…

Usage : python3 golden/validate.py [--golden DIR]
Code de sortie 0 si aucune erreur (les avertissements n'échouent pas).
Python 3 stdlib uniquement, aucun réseau.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path
from urllib.parse import urlparse

GOLDEN_DIR = Path(__file__).resolve().parent
SHA40 = re.compile(r"^[0-9a-f]{40}$")
SHA256 = re.compile(r"^[0-9a-f]{64}$")
STATUSES = {"proven", "adapted", "untested", "blocked"}
APPLE_HOSTS = {
    "updates.cdn-apple.com",
    "swcdn.apple.com",
    "developer.apple.com",
    "download.developer.apple.com",
    "mesu.apple.com",
    "gdmf.apple.com",
}
APPLE_BINARY_SUFFIXES = {".ipsw", ".pkg", ".dmg", ".aea", ".kext"}
APPLE_BINARY_NAMES = {"boot.efi", "kernel", "kernelcache"}
SKIP_DIRS = {"vendor", "inputs-cache", "__pycache__"}


class Report:
    def __init__(self) -> None:
        self.errors: list[str] = []
        self.warnings: list[str] = []

    def error(self, msg: str) -> None:
        self.errors.append(msg)

    def warn(self, msg: str) -> None:
        self.warnings.append(msg)


def load_json(path: Path, report: Report) -> dict | None:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        report.error(f"{path.name} : JSON illisible : {exc}")
        return None
    if not isinstance(data, dict):
        report.error(f"{path.name} : racine JSON non-objet")
        return None
    return data


def validate_pins(golden: Path, report: Report) -> None:
    path = golden / "pins.json"
    if not path.exists():
        report.error("pins.json absent")
        return
    data = load_json(path, report)
    if data is None:
        return
    pins = data.get("pins")
    if not isinstance(pins, list) or not pins:
        report.error("pins.json : 'pins' absent ou vide")
        return
    seen: set[str] = set()
    for pin in pins:
        name = pin.get("name", "?")
        if name in seen:
            report.error(f"pins.json : nom dupliqué {name}")
        seen.add(name)
        if not SHA40.match(str(pin.get("commit", ""))):
            report.error(f"pins.json : {name} commit non 40-hex")
        url = str(pin.get("url", ""))
        if not url.startswith("https://"):
            report.error(f"pins.json : {name} URL non https : {url!r}")
        if not pin.get("role"):
            report.warn(f"pins.json : {name} sans rôle documenté")


def validate_inputs(
    golden: Path, report: Report, inputs_path: Path | None = None
) -> list[dict]:
    path = inputs_path or (golden / "inputs.json")
    if not path.exists():
        report.error("inputs.json absent")
        return []
    data = load_json(path, report)
    if data is None:
        return []
    rows = data.get("rows")
    if not isinstance(rows, list) or not rows:
        report.error("inputs.json : 'rows' absent ou vide")
        return []
    seen: set[str] = set()
    for row in rows:
        rid = row.get("id", "?")
        if rid in seen:
            report.error(f"inputs.json : id dupliqué {rid}")
        seen.add(rid)
        kind = row.get("kind")
        if kind not in {"apple-binary", "third-party-binary", "local-build"}:
            report.error(f"inputs.json : {rid} kind inconnu {kind!r}")
        url = row.get("url")
        if url:
            host = urlparse(url).hostname or ""
            if kind == "apple-binary" and host not in APPLE_HOSTS:
                report.error(
                    f"inputs.json : {rid} binaire Apple depuis un domaine "
                    f"non-Apple ({host}) — téléchargement depuis Apple uniquement"
                )
            if "pamplemouche" in host:
                report.error(
                    f"inputs.json : {rid} hébergé par PTech ({host}) — interdit"
                )
        elif not row.get("url_note"):
            report.error(f"inputs.json : {rid} sans URL ni url_note")
        sha = row.get("sha256")
        if sha:
            if not SHA256.match(str(sha)):
                report.error(f"inputs.json : {rid} sha256 non 64-hex")
        elif not row.get("sha256_note"):
            report.error(f"inputs.json : {rid} sans sha256 ni sha256_note")
        else:
            report.warn(f"inputs.json : {rid} sha256 à compléter ({row['sha256_note']})")
        size = row.get("size")
        if size is not None and (not isinstance(size, int) or size <= 0):
            report.error(f"inputs.json : {rid} taille invalide {size!r}")
        elif size is None and not row.get("size_note"):
            report.error(f"inputs.json : {rid} sans taille ni size_note")
        for variant in row.get("variants", []):
            if not SHA256.match(str(variant.get("sha256", ""))):
                report.error(
                    f"inputs.json : {rid} variante {variant.get('name')} "
                    "sha256 non 64-hex"
                )
    return rows


def validate_target(path: Path, report: Report) -> None:
    data = load_json(path, report)
    if data is None:
        return
    label = f"targets/{path.name}"
    if not data.get("model"):
        report.error(f"{label} : 'model' absent")
    if not isinstance(data.get("facts"), dict):
        report.error(f"{label} : 'facts' absent ou non-objet")
    ptech = data.get("ptech")
    if not isinstance(ptech, dict):
        report.error(f"{label} : bloc 'ptech' absent")
        return
    status = ptech.get("status")
    if status not in STATUSES:
        report.error(f"{label} : statut inconnu {status!r}")
    if status == "proven":
        tested = ptech.get("tested") or {}
        for key in ("build", "by", "date"):
            if not tested.get(key):
                report.error(
                    f"{label} : statut proven sans preuve tested.{key}"
                )
    packs = ptech.get("packs")
    if not isinstance(packs, list) or not packs:
        report.error(f"{label} : ptech.packs absent ou vide")
    if status != "untested" and not data.get("oclp_hardware_profile"):
        report.warn(
            f"{label} : statut {status} sans oclp_hardware_profile capturé"
        )
    if not ptech.get("warnings"):
        report.warn(f"{label} : aucun avertissement ptech.warnings")


def validate_profile(path: Path, report: Report) -> None:
    data = load_json(path, report)
    if data is None:
        return
    label = f"profiles/{path.name}"
    if not data.get("model") and not data.get("target"):
        report.error(f"{label} : ni 'model' ni 'target'")


def validate_pack(path: Path, report: Report) -> None:
    data = load_json(path, report)
    if data is None:
        return
    label = f"packs/{path.name}"
    for key in ("detect", "layer", "kind"):
        if key not in data:
            report.error(f"{label} : '{key}' absent (format hao patches/packs)")
    if "proven_on" not in data:
        report.warn(f"{label} : 'proven_on' absent")


def validate_tree_no_apple_binaries(golden: Path, report: Report) -> None:
    for path in sorted(golden.rglob("*")):
        if any(part in SKIP_DIRS for part in path.relative_to(golden).parts):
            continue
        if not path.is_file():
            continue
        name = path.name.lower()
        if (
            path.suffix.lower() in APPLE_BINARY_SUFFIXES
            or name in APPLE_BINARY_NAMES
            or name.startswith("dyld_shared_cache_")
        ):
            report.error(
                f"binaire Apple dans l'arbre : {path.relative_to(golden)} "
                "— jamais commité (voir inputs.json)"
            )


def validate(golden: Path) -> Report:
    report = Report()
    validate_pins(golden, report)
    validate_inputs(golden, report)
    targets = sorted((golden / "targets").glob("*.json"))
    if not targets:
        report.error("targets/ : aucune cible")
    for path in targets:
        validate_target(path, report)
    for path in sorted((golden / "profiles").glob("*.json")):
        validate_profile(path, report)
    for path in sorted((golden / "packs").glob("*.json")):
        validate_pack(path, report)
    validate_tree_no_apple_binaries(golden, report)
    return report


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--golden", type=Path, default=GOLDEN_DIR)
    args = parser.parse_args(argv)
    report = validate(args.golden)
    for msg in report.warnings:
        print(f"AVERTISSEMENT {msg}")
    for msg in report.errors:
        print(f"ERREUR {msg}", file=sys.stderr)
    if report.errors:
        print(f"ÉCHEC : {len(report.errors)} erreur(s)", file=sys.stderr)
        return 1
    print(
        f"OK : arbre golden valide "
        f"({len(report.warnings)} avertissement(s))"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
