#!/usr/bin/env python3
"""Build OCLP-PTech.app like Dortania OCLP: PyInstaller + wxPython, Golden Gate included."""
import os, subprocess, sys
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
ENTRIES=["oclp_r/application_entry.py","OCLP-R-GUI.command","OpenCore-Patcher-GUI.command","oclp_r/__main__.py","main.py"]
entry=next((ROOT/e for e in ENTRIES if (ROOT/e).exists()),None)
if not entry: sys.exit(f"No GUI entry found among {ENTRIES}")
# .command wrappers often exec python -m oclp_r; prefer module entry if present
if entry.suffix==".command" and (ROOT/"oclp_r/__main__.py").exists(): entry=ROOT/"oclp_r/__main__.py"
cmd=[sys.executable,"-m","PyInstaller","--noconfirm","--windowed","--name","OCLP-PTech",
"--osx-bundle-identifier","com.pamplemouche.oclp-ptech",
"--collect-all","wx","--collect-all","objc","--collect-all","Foundation","--collect-all","AppKit","--hidden-import","oclp_r.wx_gui.gui_golden_gate","--hidden-import","oclp_r.wx_gui.gui_installer_overlay","--hidden-import","requests","--hidden-import","colorama","--hidden-import","termcolor","--hidden-import","markdown2","--hidden-import","applescript","--hidden-import","py_sip_xnu"]
for d in ["golden","payloads","oclp_r"]:
    if (ROOT/d).exists(): cmd += ["--add-data",f"{ROOT/d}:{d}"]
for f in ["requirements.txt","payloads.dmg","Universal-Binaries.dmg","payloads/Icon/AppIcons/Assets.car"]:
    if (ROOT/f).exists(): cmd += ["--add-data",f"{ROOT/f}:."]
cmd += ["--target-arch", __import__("os").environ.get("PTECH_TARGET_ARCH","x86_64")]
launcher=ROOT/"scripts"/"ptech_launcher.py"
launcher.write_text("from oclp_r.application_entry import *\n")
cmd.append(str(launcher))
print("+"," ".join(cmd)); subprocess.check_call(cmd,cwd=ROOT)
app=ROOT/"dist/OCLP-PTech.app"
assert (app/"Contents/MacOS/OCLP-PTech").exists(), "app binary missing"
# ad-hoc sign so Gatekeeper right-click Open works; no Apple binaries added
subprocess.check_call(["codesign","--force","--deep","--sign","-",str(app)])
print(app)
