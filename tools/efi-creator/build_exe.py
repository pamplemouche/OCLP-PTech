#!/usr/bin/env python3
"""Construit PTech-EFI-Creator.exe (PyInstaller onefile, console + GUI).

Un seul exe console : lancé sans argument il ouvre la GUI Tkinter,
avec arguments il se comporte en CLI. La console reste visible pour
que les logs de génération soient lisibles.

L'exe embarque catalog.json, targets/mbp92.json et le module
`packaging` (importé par le builder OCLP que build-efi.py charge en
sous-processus via le mode caché --run-builder).
"""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent


def main() -> int:
    sep = ";" if sys.platform.startswith("win") else ":"
    command = [
        sys.executable, "-m", "PyInstaller",
        "--onefile",
        "--console",
        "--name", "PTech-EFI-Creator",
        "--add-data", f"{HERE / 'catalog.json'}{sep}.",
        "--add-data", f"{HERE / 'targets' / 'mbp92.json'}{sep}targets",
        "--hidden-import", "packaging",
        "--hidden-import", "packaging.version",
        "--distpath", str(HERE / "dist"),
        "--workpath", str(HERE / "build"),
        "--specpath", str(HERE / "build"),
        str(HERE / "efi_creator.py"),
    ]
    print(" ".join(command))
    return subprocess.run(command).returncode


if __name__ == "__main__":
    raise SystemExit(main())
