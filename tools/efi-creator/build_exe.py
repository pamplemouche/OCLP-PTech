#!/usr/bin/env python3
"""Construit PTech-EFI-Creator (PyInstaller onefile, console + GUI).

Windows : PTech-EFI-Creator.exe. Linux : voir build_linux.py, même
commande sans extension. Un seul binaire console : lancé sans
argument il ouvre la GUI Tkinter, avec arguments il se comporte en
CLI. La console reste visible pour que les logs soient lisibles.

Le binaire embarque catalog.json, targets/mbp92.json et le module
`packaging` (importé par le builder OCLP que build-efi.py charge en
sous-processus via le mode caché --run-builder).
"""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent

# build-efi.py/OCLP tournent dans l'interpreteur gele : embarquer
# largement la stdlib qu'ils peuvent importer (uuid, curses...)
HIDDEN_IMPORTS = (
    "packaging", "packaging.version",
    "uuid", "plistlib", "hashlib", "hmac", "secrets", "shutil",
    "tempfile", "zipfile", "tarfile", "gzip", "bz2", "lzma",
    "struct", "binascii", "base64", "datetime", "calendar",
    "random", "string", "textwrap", "collections", "itertools",
    "functools", "operator", "platform", "socket", "ssl",
    "urllib", "urllib.request", "urllib.parse", "http.client",
    "email", "xml.etree.ElementTree", "html", "csv",
    "configparser", "logging", "threading", "queue", "ctypes",
    "mmap", "array", "math", "decimal", "unicodedata", "codecs",
    "locale", "argparse", "getpass", "glob", "fnmatch",
    "traceback", "inspect", "ast", "pickle", "sqlite3", "zlib",
    "subprocess", "signal", "errno", "stat", "filecmp", "difflib",
    "pprint", "reprlib", "weakref", "types", "typing", "enum",
    "dataclasses", "contextlib", "abc", "copy", "heapq", "bisect",
    "tkinter", "tkinter.ttk", "tkinter.filedialog", "tkinter.messagebox",
)


def build_command() -> list[str]:
    sep = ";" if sys.platform.startswith("win") else ":"
    return [
        sys.executable, "-m", "PyInstaller",
        "--onefile",
        "--console",
        "--name", "PTech-EFI-Creator",
        "--add-data", f"{HERE / 'catalog.json'}{sep}.",
        "--add-data", f"{HERE / 'targets' / 'mbp92.json'}{sep}targets",
        *[arg for mod in HIDDEN_IMPORTS
          for arg in ("--hidden-import", mod)],
        "--collect-submodules", "encodings",
        "--collect-submodules", "tkinter",
        "--distpath", str(HERE / "dist"),
        "--workpath", str(HERE / "build"),
        "--specpath", str(HERE / "build"),
        str(HERE / "efi_creator.py"),
    ]


def main() -> int:
    command = build_command()
    print(" ".join(command))
    return subprocess.run(command).returncode


if __name__ == "__main__":
    raise SystemExit(main())
