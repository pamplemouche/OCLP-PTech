"""Overlay installeur Golden Gate plein écran, style officiel-like.

Superposé au recovery Tahoe (dernier recovery Intel) : aucun binaire
Apple modifié, aucune signature cassée. Tant que le kernel macOS 27
n'est pas détecté dans le cache/workspace, l'écran dit honnêtement
« macOS Tahoe — préparation » ; dès qu'un manifest/fichier prouve le
kernel 27 (build 26B131 / Darwin 27), nom et icône basculent en
« Golden Gate ». Logique pure testable sans wx.
"""
from __future__ import annotations
import json, math, re
from pathlib import Path
try:
    import wx
except ImportError:
    wx = None

# Preuve forte uniquement : le build exact 26B131 lié au kernel.
# Une simple mention « Golden Gate » / « kernel » (doc, plan, manifest
# de kit) ne doit jamais faire basculer le branding avant le kernel.
KERNEL27_BUILD = "26b131"
KERNEL27_FILENAMES = re.compile(
    r"(kernelcache|kernel|boot\.efi).*26b131|26b131.*(kernelcache|kernel)",
    re.I)

def _manifest_proves_kernel27(text):
    t = str(text).lower()
    return KERNEL27_BUILD in t and ("kernel" in t or "darwin 27" in t
                                     or "darwin27" in t)

def detect_kernel27(paths=()):
    """True seulement sur preuve fichier/manifest, jamais deviné."""
    for raw in paths or ():
        p = Path(raw)
        candidates = [p] if not p.is_dir() else \
            [c for c in list(p.rglob("*"))[:2000] if c.is_file()]
        for child in candidates:
            if KERNEL27_FILENAMES.search(child.name):
                return {"detected": True, "source": str(child),
                        "kind": "filename"}
            if child.is_file() and child.suffix.lower() in (".json", ".plist"):
                try:
                    data = child.read_text(encoding="utf-8",
                                           errors="ignore")[:200000]
                except OSError:
                    continue
                if _manifest_proves_kernel27(data):
                    return {"detected": True, "source": str(child),
                            "kind": "manifest"}
    return {"detected": False, "source": None, "kind": None}

def branding(kernel27):
    """Nom/icône affichés selon l'état réel du kernel."""
    detected = bool(kernel27.get("detected")) if isinstance(kernel27, dict) \
        else bool(kernel27)
    if detected:
        return {"name": "Golden Gate", "version": "macOS 27",
                "title": "Golden Gate",
                "subtitle": "Golden Gate sera installé sur le disque cible confirmé.",
                "icon": "golden-gate-bridge", "accent": "#f5a623",
                "kernel27": True}
    return {"name": "macOS Tahoe", "version": "macOS 26",
            "title": "Préparation Golden Gate",
            "subtitle": "Préparation en cours. Kernel macOS 27 en attente.",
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


# Étapes précises uniquement : jamais « Téléchargement » tout court.
PHASE_LABELS = {
    "preflight": "Vérification du modèle Mac, de l’espace disque et de l’alimentation",
    "download_ipsw": "Téléchargement de l’IPSW macOS 27.2.1 (kernel 26B131)",
    "ipsw_27_0": "Téléchargement de l’IPSW macOS 27.2.1 (kernel 26B131)",
    "download_installer": "Téléchargement d’InstallAssistant Tahoe 26.7.3",
    "installer": "Téléchargement d’InstallAssistant Tahoe 26.7.3",
    "download_kdk": "Téléchargement du KDK Tahoe 26.7.3",
    "kdk": "Téléchargement du KDK Tahoe 26.7.3",
    "download_oclp_support": "Téléchargement du support OCLP pour les root patches",
    "oclp_support": "Téléchargement du support OCLP pour les root patches",
    "download_opencore": "Téléchargement d’OpenCore 1.0.8",
    "opencore": "Téléchargement d’OpenCore 1.0.8",
    "verify_ipsw_sha256": "Vérification SHA-256 de l’IPSW macOS 27.2.1",
    "verify_installer_sha256": "Vérification SHA-256 d’InstallAssistant Tahoe 26.7.3",
    "verify_kdk_sha256": "Vérification SHA-256 du KDK Tahoe 26.7.3",
    "extract_ipsw_kernel": "Extraction du kernel macOS 27 depuis l’IPSW",
    "relink_kexts": "Relink des kexts Tahoe autour du kernel macOS 27 (kmutil)",
    "build_image": "Construction de l’image système Golden Gate",
    "restore_volume": "Restauration de l’image Golden Gate sur le volume cible",
    "generate_efi": "Génération de l’EFI OpenCore PTech",
    "install_efi": "Installation de l’EFI OpenCore PTech sur la partition EFI",
    "dual_boot": "Installation du double boot picker OCLP Classic / PTech",
    "reboot": "Redémarrage vers le boot picker PTech",
}
_GENERIC_PHASE = re.compile(
    r"^(téléchargement|telechargement|download|construction|préparation|preparation|installation|restauration|vérification|verification|copie|traitement|chargement)(\s+(en cours|des pièces|des pieces|du fichier|de l’image|de l'image))?[.…]*$", re.I)

def precise_phase_label(phase):
    """Mappe une phase moteur vers un libellé FR précis.

    Rejette les libellés génériques : l’utilisateur doit savoir quelle
    pièce ou quelle action exacte est en cours.
    """
    raw = str(phase or "").strip()
    if not raw:
        return PHASE_LABELS["preflight"]
    key = raw.lower().replace("-", "_").replace(" ", "_")
    if key in PHASE_LABELS:
        return PHASE_LABELS[key]
    if _GENERIC_PHASE.match(raw):
        raise ValueError(f"Étape trop générique refusée : {raw!r}")
    return raw

def format_eta(seconds):
    """Temps restant précis mm:ss (h:mm:ss au-delà d'une heure)."""
    if seconds is None:
        return "Temps restant en calcul…"
    total = max(0, math.ceil(float(seconds)))
    h, rem = divmod(total, 3600)
    m, sec = divmod(rem, 60)
    clock = f"{h}:{m:02d}:{sec:02d}" if h else f"{m:02d}:{sec:02d}"
    return f"{clock} restantes"

def estimate_eta(remaining_bytes, rate_bps):
    """ETA seulement si débit réel mesuré > 0, jamais deviné."""
    if remaining_bytes is None or not rate_bps or rate_bps <= 0:
        return None
    return max(0.0, float(remaining_bytes) / float(rate_bps))

def progress_state(done_bytes=None, total_bytes=None, rate_bps=None,
                   phase_label="", phases=None, phase=None):
    """Progression réelle, sans faux pourcentage.

    - Téléchargements : done/total octets mesurés + débit mesuré.
    - Étapes : phases pondérées, chacune fraction 0..1 ou None.
    Si le total ou une fraction est inconnu : barre indéterminée,
    pourcentage None, ETA seulement si calculable depuis le débit.
    """
    percent = None
    remaining = None
    if total_bytes and float(total_bytes) > 0 and done_bytes is not None:
        done = min(max(0.0, float(done_bytes)), float(total_bytes))
        remaining = float(total_bytes) - done
        percent = round(100.0 * done / float(total_bytes), 1)
    elif phases:
        total_w = sum(float(ph.get("weight", 1)) for ph in phases)
        if total_w > 0 and all(ph.get("fraction") is not None for ph in phases):
            done_w = sum(float(ph.get("weight", 1)) *
                         min(1.0, max(0.0, float(ph["fraction"])))
                         for ph in phases)
            percent = round(100.0 * done_w / total_w, 1)
    eta = estimate_eta(remaining, rate_bps)
    step = precise_phase_label(phase or phase_label)
    if percent is None:
        percent_label = None
        under = step
    else:
        shown = int(percent) if float(percent).is_integer() else percent
        percent_label = f"{shown} %"
        under = f"{step} — {percent_label}"
    return {"phase_label": step, "percent": percent,
            "percent_label": percent_label,
            "indeterminate": percent is None,
            "done_bytes": done_bytes, "total_bytes": total_bytes,
            "remaining_bytes": remaining, "rate_bps": rate_bps,
            "eta_seconds": eta, "eta_label": format_eta(eta),  # interne, non affiché
            "step_label": step,
            "under_bar_label": under,
            "bar_color": "#0a84ff"}

def target_disk_state(target_disk=None):
    """Disque nommé déjà confirmé en amont, jamais deviné ici."""
    if isinstance(target_disk, dict):
        name = str(target_disk.get("name") or "").strip()
        disk_id = str(target_disk.get("id") or name)
    elif target_disk:
        name, disk_id = str(target_disk), str(target_disk)
    else:
        name, disk_id = "", None
    return {"id": disk_id, "name": name or None,
            "install_text": (f"Golden Gate sera installé sur le disque "
                             f"« {name} »." if name else
                             "Golden Gate sera installé sur le disque "
                             "cible confirmé."),
            "requires_explicit_disk_confirmation": True}

def installer_layout(width=1440, height=900):
    """Carré centré noir façon installeur officiel, barre de chargement."""
    width, height = max(640, int(width)), max(480, int(height))
    side = min(round(min(width, height) * 0.92), 820)
    return {"background": "#000000",
            "card": {"x": (width-side)//2, "y": (height-side)//2,
                     "width": side, "height": side,
                     "background": "#1c1c1e", "corner_radius": 8,
                     "square": True},
            "icon": {"shape": "circle", "diameter": 132, "align": "center"},
            "title_align": "center", "disk_selection": False,
            "disk_icon": True,
            "progress_bar": {"color": "#0a84ff", "height": 6},
            "under_bar": "current_step_percent",
            "buttons": ["Annuler"], "steps_style": "phase_label"}

def overlay_plan(mode="netinst", paths=(), target_disk=None, progress=None):
    kernel = detect_kernel27(paths)
    brand = branding(kernel)
    disk = target_disk_state(target_disk)
    if kernel["detected"]:
        brand = dict(brand, subtitle=disk["install_text"])
    prog = progress_state(**(progress or {}))
    return {"mode": mode, "kernel27": kernel, "branding": brand,
            "layout": installer_layout(), "target_disk": disk,
            "progress": prog,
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
    """Carré centré noir : icône, titre, disque nommé, barre, étape."""
    def __init__(self, parent=None, mode="netinst", paths=(), lang="fr",
                 target_disk=None, progress=None, on_cancel=None):
        if wx is None:
            raise RuntimeError("wxPython requis pour l'overlay Golden Gate")
        self.plan = overlay_plan(mode, paths, target_disk=target_disk,
                                 progress=progress)
        self.on_cancel = on_cancel
        brand = self.plan["branding"]
        self.frame = wx.Frame(parent, title=brand["title"],
                              style=wx.DEFAULT_FRAME_STYLE)
        root = wx.Panel(self.frame)
        root.SetBackgroundColour(wx.Colour(0, 0, 0))
        outer = wx.BoxSizer(wx.VERTICAL)
        outer.AddStretchSpacer(1)
        card = wx.Panel(root)
        card.SetBackgroundColour(wx.Colour(28, 28, 30))
        card.SetMinSize((720, 720))
        sizer = wx.BoxSizer(wx.VERTICAL)
        icon = wx.Panel(card, size=(132, 132))
        icon.SetBackgroundColour(wx.Colour(28, 28, 30))
        icon.Bind(wx.EVT_PAINT, lambda e: draw_golden_gate_icon(
            wx.PaintDC(icon), 2, 2, 128, brand["accent"]))
        sizer.Add(icon, 0, wx.ALIGN_CENTER | wx.TOP, 54)
        def label(text, size, bold=False, colour="white", top=10):
            item = wx.StaticText(card, label=text)
            item.SetForegroundColour(wx.Colour(colour))
            item.SetFont(wx.Font(size, wx.FONTFAMILY_DEFAULT,
                                 wx.FONTSTYLE_NORMAL,
                                 wx.FONTWEIGHT_BOLD if bold
                                 else wx.FONTWEIGHT_NORMAL))
            sizer.Add(item, 0, wx.ALIGN_CENTER | wx.TOP, top)
            return item
        label(brand["title"], 34, True, "white", 22)
        label(brand["subtitle"], 14, False, "#c7c7cc", 12)
        disk_name = self.plan["target_disk"]["name"] or "Disque cible"
        label("▣", 54, False, "#c7c7cc", 34)  # icône disque
        label(disk_name, 14, False, "white", 4)
        # Barre bleue réelle : largeur proportionnelle, indéterminée si
        # le total est inconnu (aucun faux pourcentage affiché).
        self.bar_bg = wx.Panel(card, size=(520, 6))
        self.bar_bg.SetBackgroundColour(wx.Colour(58, 58, 60))
        self.bar_fg = wx.Panel(self.bar_bg, size=(0, 6))
        self.bar_fg.SetBackgroundColour(wx.Colour(10, 132, 255))
        sizer.Add(self.bar_bg, 0, wx.ALIGN_CENTER | wx.TOP, 10)
        self.phase_label = label("", 13, False, "#c7c7cc", 12)
        cancel = wx.Button(card, label="Annuler")
        cancel.Bind(wx.EVT_BUTTON, self._cancel)
        sizer.Add(cancel, 0, wx.ALIGN_CENTER | wx.TOP | wx.BOTTOM, 30)
        card.SetSizer(sizer)
        outer.Add(card, 0, wx.ALIGN_CENTER)
        outer.AddStretchSpacer(1)
        root.SetSizer(outer)
        self.update_progress(self.plan["progress"])
        self.frame.ShowFullScreen(True)
        self.frame.Show()
    def update_progress(self, progress):
        """Appelé par le moteur avec octets/débit mesurés réels."""
        if not isinstance(progress, dict) or "eta_label" not in progress:
            progress = progress_state(**(progress or {}))
        self.plan["progress"] = progress
        percent = progress["percent"]
        width = 0 if percent is None else round(520 * percent / 100.0)
        self.bar_fg.SetSize((width, 6))
        self.phase_label.SetLabel(progress.get("under_bar_label") or progress.get("phase_label") or PHASE_LABELS["preflight"])
        return progress
    def _cancel(self, _event):
        if self.on_cancel:
            self.on_cancel()
        self.frame.Close()

def open_installer_overlay(parent=None, mode="netinst", paths=(),
                           target_disk=None, progress=None, on_cancel=None):
    return InstallerOverlayFrame(parent, mode=mode, paths=paths,
                                 target_disk=target_disk, progress=progress,
                                 on_cancel=on_cancel)
