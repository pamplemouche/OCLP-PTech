"""Overlay installeur Golden Gate plein écran, style officiel-like.

Superposé au recovery Tahoe (dernier recovery Intel) : aucun binaire
Apple modifié, aucune signature cassée. Tant que le kernel macOS 27
n'est pas détecté dans le cache/workspace, l'écran dit honnêtement
« macOS Tahoe — préparation » ; dès qu'un manifest/fichier prouve le
kernel 27 (build 26B131 / Darwin 27), nom et icône basculent en
« Golden Gate ». Logique pure testable sans wx.
"""
from __future__ import annotations
import json, re
from pathlib import Path
try:
    import wx
except ImportError:
    wx = None

KERNEL27_MARKERS = ("26b131", "darwin 27", "darwin27", "macos 27",
                    "macos27", "golden gate", "golden-gate")
KERNEL27_FILENAMES = re.compile(
    r"(kernelcache|kernel|boot\.efi|buildmanifest).*27|27.*(kernel|26b131)",
    re.I)

def _text_has_marker(text):
    t = str(text).lower()
    return any(m in t for m in KERNEL27_MARKERS)

def detect_kernel27(paths=()):
    """True seulement sur preuve fichier/manifest, jamais deviné."""
    for raw in paths or ():
        p = Path(raw)
        if _text_has_marker(p.name) and KERNEL27_FILENAMES.search(p.name):
            return {"detected": True, "source": str(p), "kind": "filename"}
        if p.is_dir():
            for child in list(p.rglob("*"))[:2000]:
                if child.is_file() and _text_has_marker(child.name) \
                        and KERNEL27_FILENAMES.search(child.name):
                    return {"detected": True, "source": str(child),
                            "kind": "filename"}
            continue
        if p.is_file() and p.suffix.lower() in (".json", ".plist", ".txt", ".md"):
            try:
                data = p.read_text(encoding="utf-8", errors="ignore")[:200000]
            except OSError:
                continue
            if _text_has_marker(data) and ("kernel" in data.lower()
                                           or "26b131" in data.lower()):
                return {"detected": True, "source": str(p), "kind": "manifest"}
    return {"detected": False, "source": None, "kind": None}

def branding(kernel27):
    """Nom/icône affichés selon l'état réel du kernel."""
    detected = bool(kernel27.get("detected")) if isinstance(kernel27, dict) \
        else bool(kernel27)
    if detected:
        return {"name": "Golden Gate", "version": "macOS 27",
                "title": "Installer Golden Gate",
                "subtitle": "Kernel macOS 27 détecté — configuration",
                "icon": "golden-gate-bridge", "accent": "#f5a623",
                "kernel27": True}
    return {"name": "macOS Tahoe", "version": "macOS 26",
            "title": "Préparation Golden Gate",
            "subtitle": "Recovery Tahoe — en attente du kernel macOS 27",
            "icon": "tahoe-preparation", "accent": "#8e8e93",
            "kernel27": False}

def overlay_steps(mode="netinst", kernel27=False):
    steps = [
        ("Recovery Tahoe", "Atelier Intel : outils macOS réels", True),
        ("Téléchargement des pièces Apple",
         "IPSW 27 partiel, donneur Tahoe, KDK — reprenable, hash vérifiés",
         bool(kernel27)),
        ("Kernel macOS 27", "Détecté dans le workspace" if kernel27
         else "Pas encore détecté", bool(kernel27)),
        ("Construction de l'image Golden Gate",
         "Système 27 + kexts Tahoe relinkés + traducteur ARM", False),
        ("Configuration", "Disque cible confirmé explicitement, "
         "aucun effacement sans EFFACER <disque>", False),
        ("Redémarrage", "PTech puis Golden Gate dans les boot pickers", False),
    ]
    if mode == "preinst":
        steps[0] = ("Préinstallation sur ce Mac",
                    "Préparation sur le macOS actuel, cache reprenable", True)
    return [{"label": a, "detail": b, "done": c} for a, b, c in steps]

def overlay_plan(mode="netinst", paths=()):
    kernel = detect_kernel27(paths)
    brand = branding(kernel)
    return {"mode": mode, "kernel27": kernel, "branding": brand,
            "steps": overlay_steps(mode, kernel["detected"]),
            "fullscreen": True, "official_like": True,
            "modifies_apple_binaries": False,
            "requires_explicit_disk_confirmation": True,
            "netinst_command": ["python3", "golden/netinst.py", "make-key"]
            if mode == "netinst" else ["bash", "golden/reprendre.command"]}

def draw_golden_gate_icon(dc, x, y, size, accent="#f5a623"):
    """Icône vectorielle pont doré, aucun asset Apple."""
    if wx is None:
        return {"icon": "golden-gate-bridge", "size": size}
    pen = wx.Pen(wx.Colour(accent), max(2, size // 18))
    dc.SetPen(pen); dc.SetBrush(wx.TRANSPARENT_BRUSH)
    dc.DrawCircle(x + size // 2, y + size // 2, size // 2)
    for frac in (0.30, 0.70):  # pylônes
        px = x + int(size * frac)
        dc.DrawLine(px, y + int(size * .22), px, y + int(size * .78))
    dc.DrawLine(x + int(size * .14), y + int(size * .62),
                x + int(size * .86), y + int(size * .62))  # tablier
    for frac in (0.30, 0.45, 0.55, 0.70):  # suspentes
        px = x + int(size * frac)
        dc.DrawLine(px, y + int(size * .30), px, y + int(size * .62))
    return {"icon": "golden-gate-bridge", "size": size}

class InstallerOverlayFrame:
    """Fenêtre plein écran sombre, fondue dans le décor recovery."""
    def __init__(self, parent=None, mode="netinst", paths=(), lang="fr"):
        if wx is None:
            raise RuntimeError("wxPython requis pour l'overlay Golden Gate")
        self.plan = overlay_plan(mode, paths)
        brand = self.plan["branding"]
        self.frame = wx.Frame(parent, title=brand["title"],
                              style=wx.DEFAULT_FRAME_STYLE)
        panel = wx.Panel(self.frame)
        panel.SetBackgroundColour(wx.Colour(18, 18, 20))
        sizer = wx.BoxSizer(wx.VERTICAL)
        icon = wx.Panel(panel, size=(128, 128))
        icon.SetBackgroundColour(wx.Colour(18, 18, 20))
        icon.Bind(wx.EVT_PAINT, lambda e: draw_golden_gate_icon(
            wx.PaintDC(icon), 4, 4, 120, brand["accent"]))
        sizer.Add(icon, 0, wx.ALIGN_CENTER | wx.TOP, 48)
        for text, size, bold, colour in (
                (brand["title"], 34, True, "white"),
                (brand["subtitle"], 15, False, "#c7c7cc")):
            label = wx.StaticText(panel, label=text)
            label.SetForegroundColour(wx.Colour(colour))
            label.SetFont(wx.Font(size, wx.FONTFAMILY_DEFAULT,
                                  wx.FONTSTYLE_NORMAL,
                                  wx.FONTWEIGHT_BOLD if bold
                                  else wx.FONTWEIGHT_NORMAL))
            sizer.Add(label, 0, wx.ALIGN_CENTER | wx.TOP, 14)
        for step in self.plan["steps"]:
            mark = "✓" if step["done"] else "○"
            label = wx.StaticText(
                panel, label=f"{mark}  {step['label']} — {step['detail']}")
            label.SetForegroundColour(wx.Colour("white"))
            label.SetFont(wx.Font(14, wx.FONTFAMILY_DEFAULT,
                                  wx.FONTSTYLE_NORMAL, wx.FONTWEIGHT_NORMAL))
            sizer.Add(label, 0, wx.ALIGN_CENTER | wx.TOP, 10)
        note = wx.StaticText(panel, label=(
            "Aucun disque effacé sans confirmation explicite. "
            "Recovery Tahoe non modifié."))
        note.SetForegroundColour(wx.Colour("#8e8e93"))
        sizer.Add(note, 0, wx.ALIGN_CENTER | wx.TOP, 28)
        close = wx.Button(panel, label="Retour")
        close.Bind(wx.EVT_BUTTON, lambda _e: self.frame.Close())
        sizer.Add(close, 0, wx.ALIGN_CENTER | wx.TOP, 20)
        panel.SetSizer(sizer)
        self.frame.ShowFullScreen(True)
        self.frame.Show()

def open_installer_overlay(parent=None, mode="netinst", paths=()):
    return InstallerOverlayFrame(parent, mode=mode, paths=paths)
