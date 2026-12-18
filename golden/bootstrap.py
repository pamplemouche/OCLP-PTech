#!/usr/bin/env python3
"""Bootstrap des dépendances Golden Gate épinglées (golden/pins.json).

Pas de vrais submodules git : le connecteur GitHub utilisé pour pousser
ce repo ne crée pas de gitlinks. Ce script clone/fetch chaque repo
épinglé dans golden/vendor/<name>, checkout le commit exact du pin, et
refuse tout écart (HEAD != pin, arbre sale, dossier existant non-git).
Idempotent : relancer quand tout est aux pins ne change rien.

Usage :
    python3 golden/bootstrap.py           # clone/fetch + checkout + vérif
    python3 golden/bootstrap.py --check   # vérif seule, aucun réseau

Python 3 stdlib uniquement. Aucun code des repos clonés n'est exécuté.
"""

from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
from pathlib import Path

GOLDEN_DIR = Path(__file__).resolve().parent
SHA40 = re.compile(r"^[0-9a-f]{40}$")


class BootstrapError(RuntimeError):
    pass


def load_pins(pins_path: Path) -> list[dict]:
    try:
        data = json.loads(pins_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise BootstrapError(f"pins illisibles ({pins_path}) : {exc}") from exc
    pins = data.get("pins")
    if not isinstance(pins, list) or not pins:
        raise BootstrapError(f"{pins_path} : clé 'pins' absente ou vide")
    for pin in pins:
        for key in ("name", "url", "commit"):
            if not pin.get(key):
                raise BootstrapError(f"pin sans '{key}' : {pin!r}")
        if not SHA40.match(str(pin["commit"])):
            raise BootstrapError(
                f"pin {pin['name']} : commit non 40-hex : {pin['commit']!r}"
            )
    return pins


def git(args: list[str], cwd: Path | None = None) -> str:
    proc = subprocess.run(
        ["git", *args], cwd=cwd, capture_output=True, text=True
    )
    if proc.returncode != 0:
        raise BootstrapError(
            f"git {' '.join(args)} a échoué : {proc.stderr.strip()}"
        )
    return proc.stdout.strip()


def head_of(repo_dir: Path) -> str:
    return git(["rev-parse", "HEAD"], cwd=repo_dir)


def is_dirty(repo_dir: Path) -> bool:
    return bool(git(["status", "--porcelain"], cwd=repo_dir))


def check_pin(pin: dict, vendor_dir: Path) -> list[str]:
    """Vérifie un checkout existant contre son pin. Retourne les erreurs."""
    errors: list[str] = []
    dest = vendor_dir / pin["name"]
    if not dest.exists():
        return [f"{pin['name']} : absent ({dest}) — lancer bootstrap.py"]
    if not (dest / ".git").exists():
        return [f"{pin['name']} : {dest} existe mais n'est pas un repo git"]
    try:
        head = head_of(dest)
    except BootstrapError as exc:
        return [f"{pin['name']} : HEAD illisible : {exc}"]
    if head != pin["commit"]:
        errors.append(
            f"{pin['name']} : HEAD {head} != pin {pin['commit']} — écart refusé"
        )
    if is_dirty(dest):
        errors.append(
            f"{pin['name']} : arbre sale dans {dest} — vendor/ ne s'édite jamais"
        )
    return errors


def bootstrap_pin(pin: dict, vendor_dir: Path) -> str:
    """Clone/fetch + checkout du pin exact. Retourne un résumé."""
    dest = vendor_dir / pin["name"]
    vendor_dir.mkdir(parents=True, exist_ok=True)
    if dest.exists() and not (dest / ".git").exists():
        raise BootstrapError(
            f"{pin['name']} : {dest} existe mais n'est pas un repo git — "
            "refus d'écraser, déplacer le dossier puis relancer"
        )
    if not dest.exists():
        git(["clone", "--quiet", pin["url"], str(dest)])
        action = "cloné"
    else:
        if is_dirty(dest):
            raise BootstrapError(
                f"{pin['name']} : arbre sale dans {dest} — "
                "vendor/ ne s'édite jamais, nettoyer puis relancer"
            )
        git(["fetch", "--quiet", "origin"], cwd=dest)
        action = "fetché"
    # Le pin peut ne pas être ancêtre d'une branche (hao-runtime
    # 273ba98 : commit atteignable par SHA mais absent de main).
    # Fetch explicite du SHA avant checkout, sinon "unable to read tree".
    git(["fetch", "--quiet", "origin", pin["commit"]], cwd=dest)
    git(["checkout", "--quiet", pin["commit"]], cwd=dest)
    errors = check_pin(pin, vendor_dir)
    if errors:
        raise BootstrapError("; ".join(errors))
    return f"{pin['name']} : {action}, HEAD == pin {pin['commit'][:12]}"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--check",
        action="store_true",
        help="vérification seule des checkouts existants, aucun réseau",
    )
    parser.add_argument(
        "--pins",
        type=Path,
        default=GOLDEN_DIR / "pins.json",
        help="chemin de pins.json (défaut : à côté de ce script)",
    )
    parser.add_argument(
        "--vendor",
        type=Path,
        default=GOLDEN_DIR / "vendor",
        help="dossier des checkouts (défaut : golden/vendor)",
    )
    args = parser.parse_args(argv)

    try:
        pins = load_pins(args.pins)
        if args.check:
            errors: list[str] = []
            for pin in pins:
                errors.extend(check_pin(pin, args.vendor))
            if errors:
                for err in errors:
                    print(f"ERREUR {err}", file=sys.stderr)
                return 1
            for pin in pins:
                print(f"{pin['name']} : OK, HEAD == pin {pin['commit'][:12]}")
            return 0
        for pin in pins:
            print(bootstrap_pin(pin, args.vendor))
        return 0
    except BootstrapError as exc:
        print(f"ERREUR {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
