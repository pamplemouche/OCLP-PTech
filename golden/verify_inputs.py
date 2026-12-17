#!/usr/bin/env python3
"""Vérification des rows d'inputs Golden Gate (golden/inputs.json).

Par défaut : validation structurelle offline (schéma, sha256, domaines
Apple, aucun hébergement PTech) — aucun réseau, aucun téléchargement.

Avec --online : en plus, une requête HEAD par row ayant une URL
directe (jamais de GET, jamais les ~25 Go de l'IPSW), pour vérifier
que l'origine répond et comparer Content-Length à la taille déclarée
quand les deux existent. Les rows sans URL directe (KDK, build local)
sont signalées comme non vérifiables en ligne, pas en échec.

Usage :
    python3 golden/verify_inputs.py [--online] [--inputs PATH]
"""

from __future__ import annotations

import argparse
import sys
import urllib.error
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import validate as golden_validate  # noqa: E402

GOLDEN_DIR = Path(__file__).resolve().parent


def head_check(row: dict, timeout: float = 30.0) -> tuple[bool, str]:
    """HEAD sur l'URL de la row. Retourne (ok, message)."""
    url = row["url"]
    request = urllib.request.Request(
        url, method="HEAD", headers={"User-Agent": "OCLP-PTech-golden/1"}
    )
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            status = response.status
            length = response.headers.get("Content-Length")
    except (urllib.error.URLError, OSError) as exc:
        return False, f"{row['id']} : HEAD {url} a échoué : {exc}"
    if status >= 400:
        return False, f"{row['id']} : HEAD {url} -> HTTP {status}"
    declared = row.get("size")
    if length and declared and int(length) != declared:
        return False, (
            f"{row['id']} : Content-Length {length} != taille déclarée "
            f"{declared} — row à re-vérifier"
        )
    suffix = f", {length} octets" if length else ""
    return True, f"{row['id']} : HEAD OK (HTTP {status}{suffix})"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--online",
        action="store_true",
        help="HEAD sur chaque URL directe (aucun téléchargement)",
    )
    parser.add_argument(
        "--inputs",
        type=Path,
        default=GOLDEN_DIR / "inputs.json",
        help="chemin de inputs.json",
    )
    args = parser.parse_args(argv)

    report = golden_validate.Report()
    rows = golden_validate.validate_inputs(
        args.inputs.parent, report, inputs_path=args.inputs
    )
    for msg in report.warnings:
        print(f"AVERTISSEMENT {msg}")
    if report.errors:
        for msg in report.errors:
            print(f"ERREUR {msg}", file=sys.stderr)
        return 1
    print(f"OK structurel : {len(rows)} rows valides")

    if not args.online:
        return 0

    failures = 0
    for row in rows:
        if not row.get("url"):
            print(f"{row['id']} : pas d'URL directe, HEAD sauté "
                  f"({row.get('url_note', 'sans note')})")
            continue
        ok, message = head_check(row)
        print(("OK " if ok else "ÉCHEC ") + message)
        failures += 0 if ok else 1
    return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(main())
