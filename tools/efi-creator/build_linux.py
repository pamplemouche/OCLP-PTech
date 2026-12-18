#!/usr/bin/env python3
"""Construit PTech-EFI-Creator pour Linux (PyInstaller onefile).

Même binaire console+GUI que sous Windows, sans extension :
dist/PTech-EFI-Creator, exécutable tel quel (chmod +x). Option
--appimage : emballe aussi dist/PTech-EFI-Creator-x86_64.AppImage
si appimagetool est dans le PATH (le workflow CI le télécharge).

Prérequis build : python3 + tkinter (python3-tk sous Debian/Ubuntu),
pip install pyinstaller packaging. Aucun droit root requis à
l'exécution : détection via /proc et sysfs, cache dans ~/.cache.
"""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from build_exe import build_command  # noqa: E402

DESKTOP = """[Desktop Entry]
Type=Application
Name=PTech EFI Creator
Comment=Crée l'EFI OpenCore adaptée au hardware détecté
Exec=PTech-EFI-Creator
Icon=ptech-efi-creator
Categories=Utility;System;
Terminal=false
"""


def build_appimage(binary: Path) -> Path | None:
    tool = shutil.which("appimagetool")
    if not tool:
        print("appimagetool absent du PATH : AppImage sautée "
              "(le binaire onefile suffit).")
        return None
    appdir = HERE / "build" / "PTech-EFI-Creator.AppDir"
    if appdir.exists():
        shutil.rmtree(appdir)
    (appdir / "usr" / "bin").mkdir(parents=True)
    shutil.copy2(binary, appdir / "usr" / "bin" / "PTech-EFI-Creator")
    (appdir / "PTech-EFI-Creator.desktop").write_text(DESKTOP,
                                                      encoding="utf-8")
    # Icône 1x1 transparente minimale : appimagetool exige le fichier.
    (appdir / "ptech-efi-creator.png").write_bytes(bytes.fromhex(
        "89504e470d0a1a0a0000000d4948445200000001000000010806000000"
        "1f15c4890000000a49444154789c6360000000020001e221bc33000000"
        "0049454e44ae426082"))
    apprun = appdir / "AppRun"
    apprun.write_text('#!/bin/sh\nexec "$(dirname "$0")/usr/bin/'
                      'PTech-EFI-Creator" "$@"\n', encoding="utf-8")
    apprun.chmod(0o755)
    out = HERE / "dist" / "PTech-EFI-Creator-x86_64.AppImage"
    env = dict(os.environ, ARCH="x86_64")
    proc = subprocess.run([tool, "--appimage-extract-and-run",
                           str(appdir), str(out)], env=env)
    return out if proc.returncode == 0 and out.is_file() else None


def main(argv: list[str] | None = None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    if not sys.platform.startswith("linux"):
        print("build_linux.py : à lancer sous Linux "
              "(le binaire PyInstaller n'est pas cross-compilé).",
              file=sys.stderr)
        return 2
    command = build_command()
    print(" ".join(command))
    code = subprocess.run(command).returncode
    if code != 0:
        return code
    binary = HERE / "dist" / "PTech-EFI-Creator"
    binary.chmod(0o755)
    print(f"Binaire Linux : {binary}")
    if "--appimage" in argv:
        appimage = build_appimage(binary)
        print(f"AppImage : {appimage or 'non produite'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
