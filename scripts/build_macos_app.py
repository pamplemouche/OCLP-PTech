#!/usr/bin/env python3
"""Build OCLP-PTech.app like Dortania OCLP: PyInstaller + wxPython, Golden Gate included."""
import os, shutil, subprocess, sys, tempfile, time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ENTRIES = ["oclp_r/application_entry.py", "OCLP-R-GUI.command",
           "OpenCore-Patcher-GUI.command", "oclp_r/__main__.py", "main.py"]


def clean_appledouble(app):
    """Remove AppleDouble metadata (__MACOSX dirs and ._* files) from a bundle.

    These files come from payload archives. If they are present when the app
    is code-signed they become sealed resources; copying/extracting the app
    through tools that strip AppleDouble then breaks the signature
    ("a sealed resource is missing or invalid") and macOS refuses to launch
    the app (icon bounces, no window). They must never be signed.
    Returns the list of removed paths (relative to the bundle).
    """
    app = Path(app)
    removed = []
    for path in sorted(app.rglob("*"), key=lambda p: len(p.parts), reverse=True):
        if not path.exists() and not path.is_symlink():
            continue
        if path.name == "__MACOSX" and path.is_dir() and not path.is_symlink():
            shutil.rmtree(path)
            removed.append(path.relative_to(app))
        elif path.name.startswith("._") and not path.is_dir():
            path.unlink()
            removed.append(path.relative_to(app))
    return removed


def find_appledouble(app):
    """List any remaining AppleDouble entries in a bundle (must be empty)."""
    app = Path(app)
    return [p.relative_to(app) for p in app.rglob("*")
            if p.name == "__MACOSX" or p.name.startswith("._")]


def sign_and_verify(app, identity="-"):
    """Clean AppleDouble, ad-hoc/identity sign, then strict-verify."""
    removed = clean_appledouble(app)
    if removed:
        print(f"Removed {len(removed)} AppleDouble entries before signing")
    subprocess.check_call(["codesign", "--force", "--deep", "--sign", identity, str(app)])
    leftover = find_appledouble(app)
    assert not leftover, f"AppleDouble entries remain after signing: {leftover}"
    subprocess.check_call(
        ["codesign", "--verify", "--deep", "--strict", "--verbose=2", str(app)])


def smoke_launch(app, seconds=8):
    """Fail if the app exits quickly or never reaches main().

    Regression: the generated launcher only did
    ``from oclp_r.application_entry import *`` and never called main(),
    so the app exited silently with code 0 and no window, while CI
    accepted that silent exit. A GUI app must still be alive
    after a few seconds and must have printed the launcher marker.
    """
    if sys.platform != "darwin" or os.environ.get("PTECH_SMOKE_LAUNCH") == "0":
        return
    binary = Path(app) / "Contents/MacOS/OCLP-PTech"
    with tempfile.TemporaryFile(mode="w+") as log:
        proc = subprocess.Popen([str(binary)], stdout=log, stderr=subprocess.STDOUT)
        deadline = time.time() + seconds
        while time.time() < deadline:
            if proc.poll() is not None:
                log.seek(0)
                raise RuntimeError(
                    f"smoke launch failed: app exited early code={proc.returncode} "
                    f"output={log.read()!r}")
            time.sleep(0.25)
        log.seek(0)
        output = log.read()
        proc.kill()
        proc.wait(timeout=10)
    assert "PTECH_MAIN_STARTED" in output, f"launcher marker missing: {output!r}"
    print("smoke launch OK: alive after", seconds, "s, marker seen")


def main():
    entry = next((ROOT / e for e in ENTRIES if (ROOT / e).exists()), None)
    if not entry:
        sys.exit(f"No GUI entry found among {ENTRIES}")
    # .command wrappers often exec python -m oclp_r; prefer module entry if present
    if entry.suffix == ".command" and (ROOT / "oclp_r/__main__.py").exists():
        entry = ROOT / "oclp_r/__main__.py"
    cmd = [sys.executable, "-m", "PyInstaller", "--noconfirm", "--windowed",
           "--name", "OCLP-PTech",
           "--osx-bundle-identifier", "com.pamplemouche.oclp-ptech",
           "--collect-all", "wx", "--collect-all", "objc",
           "--collect-all", "Foundation", "--collect-all", "AppKit",
           "--hidden-import", "oclp_r.wx_gui.gui_golden_gate",
           "--hidden-import", "oclp_r.wx_gui.gui_installer_overlay",
           "--hidden-import", "requests", "--hidden-import", "colorama",
           "--hidden-import", "termcolor", "--hidden-import", "markdown2",
           "--hidden-import", "applescript", "--hidden-import", "py_sip_xnu"]
    for d in ["golden", "payloads", "oclp_r"]:
        if (ROOT / d).exists():
            cmd += ["--add-data", f"{ROOT / d}:{d}"]
    for f in ["requirements.txt", "payloads.dmg", "Universal-Binaries.dmg",
              "payloads/Icon/AppIcons/Assets.car"]:
        if (ROOT / f).exists():
            cmd += ["--add-data", f"{ROOT / f}:."]
    cmd += ["--target-arch", os.environ.get("PTECH_TARGET_ARCH", "x86_64")]
    launcher = ROOT / "scripts" / "ptech_launcher.py"
    launcher.write_text(
        "import sys\n"
        "print('PTECH_MAIN_STARTED', flush=True)\n"
        "from oclp_r.application_entry import main\n"
        "if __name__ == '__main__':\n"
        "    sys.exit(main())\n")
    cmd.append(str(launcher))
    print("+", " ".join(cmd))
    subprocess.check_call(cmd, cwd=ROOT)
    app = ROOT / "dist/OCLP-PTech.app"
    assert (app / "Contents/MacOS/OCLP-PTech").exists(), "app binary missing"
    # ad-hoc sign so Gatekeeper right-click Open works; no Apple binaries added.
    # AppleDouble is stripped first and the signature strict-verified: signing
    # __MACOSX/._* files seals them, and their later disappearance at copy
    # time made the app unlaunchable on the test Mac.
    sign_and_verify(app)
    smoke_launch(app)
    print(app)


if __name__ == "__main__":
    main()
