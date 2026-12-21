"""
gui_golden_gate.py: Golden Gate (macOS 27) frame for OCLP-PTech

Garde l'interface mythique d'OCLP : un bouton "Golden Gate" dans le
menu principal ouvre cette fenêtre. Message central, concis :

    Pas d'installation classique à faire. Golden Gate arrive comme une
    image système préconstruite ; il ne reste que la configuration.

La logique pure (cible, plan, textes) est testable sans wxPython ;
wx n'est importé que si disponible. Aucune écriture disque ici :
la fenêtre prépare et explique, la construction/restauration reste
dans golden/ (bootstrap, verify_inputs) avec confirmation explicite.
"""

from __future__ import annotations

import importlib.util
import json
import logging
import os
import re
import shutil
import subprocess
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

try:
    import wx
except ImportError:  # tests / CI sans wxPython
    wx = None

# golden/ est à la racine du repo, oclp_r/wx_gui/ deux niveaux plus bas.
REPO_ROOT = Path(__file__).resolve().parents[2]
GOLDEN_DIR = REPO_ROOT / "golden"

# Les 3 pièces Apple (rows de golden/inputs.json), dans l'ordre.
APPLE_PIECES = ("ipsw_27_0", "installer", "kdk")

TEXTS = {
    "fr": {
        "title": "Golden Gate — macOS 27 (expérimental)",
        "headline": "Pas d'installation à faire : uniquement la configuration.",
        "body": (
            "Golden Gate n'utilise pas l'installeur classique d'Apple "
            "(il est ARM uniquement). OCLP-PTech construit à l'avance une "
            "image système complète, puis la restaure sur le disque cible. "
            "Vous configurez, l'app fait le reste."
        ),
        "steps": [
            "Modèle détecté et cible Golden Gate choisie automatiquement",
            "Disque cible externe choisi par vous (il sera effacé)",
            "Téléchargement des 3 pièces Apple, hash vérifiés",
            "Construction de l'image système préconstruite (~80 Go)",
            "Génération de l'EFI OpenCore adaptée à votre Mac",
            "Restauration de l'image sur le disque cible",
            "Redémarrage : choix de Golden Gate dans le boot picker",
        ],
        "warnings": [
            "Sauvegardez vos données : le disque cible sera effacé.",
            "Votre macOS actuel (ex. Sequoia) reste intact sur le disque interne.",
            "Expérimental : sécurité réduite, aucune mise à jour macOS normale.",
            "Mac de test recommandé ; ~160 Go d'espace de travail requis.",
        ],
        "button": "Golden Gate (expérimental)",
        "start": "Configurer Golden Gate",
        "close": "Retour au menu principal",
        "proven": "Cible prouvée (bureau atteint par le projet hao)",
        "untested": "Cible non testée : prudence, résultat non garanti",
        "unknown": "Modèle sans cible Golden Gate connue",
        "download": "Télécharger / Reprendre",
        "pause": "Pause (reprendre plus tard)",
        "preflight": "Vérifications instantanées",
        "cache_only": "Téléchargements dans le cache uniquement : "
                      "aucun disque effacé sans confirmation explicite.",
    },
    "en": {
        "title": "Golden Gate — macOS 27 (experimental)",
        "headline": "No installation to run: configuration only.",
        "body": (
            "Golden Gate does not use Apple's classic installer "
            "(it is ARM-only). OCLP-PTech builds a complete system image "
            "up front, then restores it to the target disk. "
            "You configure, the app does the rest."
        ),
        "steps": [
            "Detected model and Golden Gate target chosen automatically",
            "External target disk chosen by you (it will be erased)",
            "Download of the 3 Apple pieces, hashes verified",
            "Build of the prebuilt system image (~80 GB)",
            "OpenCore EFI generated for your Mac",
            "Image restored to the target disk",
            "Reboot: pick Golden Gate in the boot picker",
        ],
        "warnings": [
            "Back up your data: the target disk will be erased.",
            "Your current macOS (e.g. Sequoia) stays untouched on the internal disk.",
            "Experimental: reduced security, no normal macOS updates.",
            "Test Mac recommended; ~160 GB of workspace required.",
        ],
        "button": "Golden Gate (experimental)",
        "start": "Configure Golden Gate",
        "close": "Return to Main Menu",
        "proven": "Proven target (desktop reached by the hao project)",
        "untested": "Untested target: caution, result not guaranteed",
        "unknown": "Model with no known Golden Gate target",
        "download": "Download / Resume",
        "pause": "Pause (resume later)",
        "preflight": "Instant checks",
        "cache_only": "Downloads go to the cache only: no disk is "
                      "erased without explicit confirmation.",
    },
}

# Deux parcours au choix (demande Noam): netinst vs préinstallation.
MODES = {
 "netinst": {
  "fr": {"label": "Netinst — clé 4 Go, construit sur place",
         "desc": "Clé USB 4 Go : OpenCore + recovery Tahoe Apple. Boot sur la clé, le mini-macOS télécharge les pièces et construit Golden Gate sur place. Idéal sans macOS installé.",
         "steps": ["Préparer la clé 4 Go (OpenCore + BaseSystem Tahoe téléchargé chez Apple)",
                   "Booter sur la clé, ouvrir netinst.command dans le recovery",
                   "Téléchargement reprenable des 3 pièces Apple, hash vérifiés",
                   "Construction de l'image sur place (~80 Go, workspace ~160 Go)",
                   "Restauration seulement après avoir tapé EFFACER <disque>",
                   "Redémarrage : Golden Gate dans le boot picker"],
         "action": "Préparer la clé netinst"},
  "en": {"label": "Netinst — 4 GB key, built on site",
         "desc": "4 GB USB key: OpenCore + Apple Tahoe recovery. Boot the key, the mini-macOS downloads the pieces and builds Golden Gate on site.",
         "steps": ["Prepare the 4 GB key (OpenCore + Tahoe BaseSystem from Apple)",
                   "Boot the key, open netinst.command in recovery",
                   "Resumable download of the 3 Apple pieces, hashes verified",
                   "Image built on site (~80 GB, ~160 GB workspace)",
                   "Restore only after typing EFFACER <disk>",
                   "Reboot: Golden Gate in the boot picker"],
         "action": "Prepare netinst key"}},
 "preinst": {
  "fr": {"label": "Préinstallation — préparer sur ce Mac",
         "desc": "Télécharge et prépare tout sur le macOS actuel (reprenable, cache vérifié), construit l'image, puis la restaure ensuite sur le disque cible. Idéal si ce Mac marche déjà.",
         "steps": ["Téléchargement reprenable des 3 pièces Apple sur ce Mac",
                   "Construction de l'image préconstruite (~80 Go)",
                   "Génération de l'EFI OpenCore adaptée à votre Mac",
                   "Restauration seulement après confirmation explicite du disque",
                   "Redémarrage : Golden Gate dans le boot picker"],
         "action": "Télécharger / Reprendre"},
  "en": {"label": "Preinstall — prepare on this Mac",
         "desc": "Downloads and prepares everything on the current macOS (resumable, verified cache), builds the image, then restores it to the target disk.",
         "steps": ["Resumable download of the 3 Apple pieces on this Mac",
                   "Prebuilt image built (~80 GB)",
                   "OpenCore EFI generated for your Mac",
                   "Restore only after explicit disk confirmation",
                   "Reboot: Golden Gate in the boot picker"],
         "action": "Download / Resume"}},
}
DEFAULT_MODE = "preinst"
ALLOW_INTERNAL = {"label": "Autoriser une partition interne (--allow-internal)",
 "desc": "⚠ Cible interne : la partition choisie sur le SSD interne sera effacée. Vérifiez son identifiant diskXsY et son nom ; Sequoia ne doit pas être la cible. Confirmation EFFACER diskXsY toujours requise.",
 "flag": "--allow-internal", "confirmation": "EFFACER diskXsY"}
DUAL_BOOT = {"label": "Double boot picker : OCLP Classic / PTech",
 "desc": "Premier picker OpenCore, puis choix OCLP Classic (Sequoia) ou PTech Golden Gate, chacun son OpenCore séparé. Sauvegarde EFI et rollback avant toute écriture, confirmation explicite du volume ESP."}

def mode_info(mode, lang="fr"):
    mode = mode if mode in MODES else DEFAULT_MODE
    return {"mode": mode, **MODES[mode].get(lang, MODES[mode]["fr"])}

def mode_command(mode, golden_dir=GOLDEN_DIR, allow_internal=False):
    """Commande du parcours choisi; aucune n'efface de disque."""
    if mode == "netinst":
        cmd = ["python3", str(golden_dir / "netinst.py"), "make-key",
                "--key-dest", "<clé USB>", "--efi-dir", "<EFI OpenCore>",
                "--recovery-dir", "<BaseSystem Tahoe>"]
        return cmd + (["--allow-internal"] if allow_internal else [])
    return ["bash", str(golden_dir / "reprendre.command")]


def _load_json(path: Path) -> dict:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        logging.warning("Golden Gate: %s illisible (%s)", path, exc)
        return {}


def load_targets(golden_dir: Path = GOLDEN_DIR) -> dict:
    """Cibles golden/targets/*.json indexées par modèle."""
    targets = {}
    for path in sorted((golden_dir / "targets").glob("*.json")):
        data = _load_json(path)
        model = data.get("model")
        if model:
            targets[model] = {"name": path.stem, "data": data,
                              "status": (data.get("ptech") or {}).get("status", "unknown")}
    return targets


def load_apple_pieces(golden_dir: Path = GOLDEN_DIR) -> list:
    """Les 3 pièces Apple depuis golden/inputs.json (URL + sha256)."""
    rows = {r.get("id"): r for r in _load_json(golden_dir / "inputs.json").get("rows", [])}
    return [rows[i] for i in APPLE_PIECES if i in rows]


def load_pins(golden_dir: Path = GOLDEN_DIR) -> list:
    return _load_json(golden_dir / "pins.json").get("pins", [])


def decide_target(model: str | None, golden_dir: Path = GOLDEN_DIR) -> dict:
    """Cible pour le modèle détecté ; jamais de cible inventée."""
    targets = load_targets(golden_dir)
    if model and model in targets:
        t = targets[model]
        return {"model": model, "target": t["name"], "status": t["status"],
                "known": True}
    return {"model": model, "target": None, "status": "unknown", "known": False}


def _overlay_plan(mode):
    try:
        from .gui_installer_overlay import overlay_plan
    except Exception:
        import importlib.util
        spec=importlib.util.spec_from_file_location(
            "gui_installer_overlay", Path(__file__).with_name("gui_installer_overlay.py"))
        mod=importlib.util.module_from_spec(spec); spec.loader.exec_module(mod)
        overlay_plan=mod.overlay_plan
    return overlay_plan(mode, paths=[CACHE_DIR] if "CACHE_DIR" in globals() else [])

def build_plan(model: str | None, lang: str = "fr",
               golden_dir: Path = GOLDEN_DIR, mode: str = DEFAULT_MODE,
               allow_internal: bool = False) -> dict:
    """Plan de configuration affiché à l'utilisateur (aucune action)."""
    texts = TEXTS.get(lang, TEXTS["fr"])
    decision = decide_target(model, golden_dir)
    status_text = texts.get(decision["status"], texts["unknown"])
    return {
        "title": texts["title"],
        "headline": texts["headline"],
        "body": texts["body"],
        "steps": list(mode_info(mode, lang)["steps"]),
        "mode": mode_info(mode, lang)["mode"],
        "mode_label": mode_info(mode, lang)["label"],
        "mode_desc": mode_info(mode, lang)["desc"],
        "mode_action": mode_info(mode, lang)["action"],
        "mode_command": mode_command(mode, golden_dir, allow_internal),
        "modes": [mode_info(m, lang) for m in MODES],
        "warnings": list(texts["warnings"]) + ([ALLOW_INTERNAL["desc"]] if allow_internal else []),
        "decision": decision,
        "status_text": status_text,
        "apple_pieces": [p.get("id") for p in load_apple_pieces(golden_dir)],
        "pins": [(p.get("name"), p.get("commit")) for p in load_pins(golden_dir)],
        # La restauration efface un disque : jamais sans confirmation
        # explicite de l'identifiant du disque, hors de cette fenêtre.
        "requires_explicit_disk_confirmation": True,
        "dual_boot": dict(DUAL_BOOT),
        "allow_internal": {**ALLOW_INTERNAL, "enabled": bool(allow_internal)},
        "netinst_restore_command": ["python3", str(golden_dir / "netinst.py"), "restore", "--target", "diskXsY"] + (["--allow-internal"] if allow_internal else []),
        "classic_installer": False,
        "installer_overlay": _overlay_plan(mode),
    }


def detected_model(constants) -> str | None:
    """Modèle réel depuis les constantes OCLP.

    Dans OCLP-R, le modèle SMBIOS réel vit dans
    ``constants.computer.real_model`` (pas au premier niveau) :
    ne regarder que ``constants.real_model`` donnait « ? » sur un
    vrai MacBookPro9,2. ``custom_model`` reste prioritaire quand
    l'utilisateur a choisi explicitement un modèle cible.
    """
    computer = getattr(constants, "computer", None)
    candidates = (
        getattr(constants, "custom_model", None),
        getattr(computer, "real_model", None),
        getattr(constants, "real_model", None),
        getattr(computer, "model", None),
        getattr(constants, "host_model", None),
        getattr(constants, "model", None),
    )
    for value in candidates:
        if value:
            return str(value).strip()
    return None


def window_size_for_display(display_width=1280, display_height=800):
    """Taille fenêtre tenant sur un MacBookPro9,2 1280x800.

    Contenu défilant + pied de boutons fixe : la fenêtre ne dépasse
    jamais l'écran, même avec barre de menus et Dock.
    """
    width = max(420, min(560, int(display_width) - 40))
    height = max(480, min(720, int(display_height) - 90))
    return width, height

# ------------------------------------------------------------------
# Temps gagné: préflight instantané, reprise visible, téléchargements
# parallèles (fast_fetch 8 connexions + IPSW partiel ranged_ipsw,
# 19,33 Go au lieu de 25,60), cache vérifié sauté, anti-veille.
# Écritures limitées au cache; aucun disque touché ici.
# ------------------------------------------------------------------
CACHE_DIR = Path(os.environ.get(
    "PTECH_CACHE", Path.home() / "PTech-GoldenGate-cache"))
REQUIRED_WORKSPACE = 160_000_000_000
IPSW_PARTIAL_BYTES = 19_330_000_000   # mesuré 26B131, 4 membres utiles
IPSW_FULL_BYTES = 25_595_954_706
MEASURED_MB_S = 20                    # débit mesuré sur le Mac de test
DOWNLOAD_PLAN = ("ipsw_27_0", "installer", "oclp_support", "kdk",
                 "opencore")


def resolve_cache_dir(env=None, home=None,
                      volumes_root=Path("/Volumes"),
                      required=REQUIRED_WORKSPACE,
                      usage=None, writable=None,
                      same_device_ok=False):
    """Choisit le cache sans terminal ni variable à taper.

    Ordre : ``PTECH_CACHE`` explicite, cache maison déjà entamé
    (ne jamais orpheliner une reprise), volume externe inscriptible
    avec le plus d'espace libre au-dessus du requis, sinon maison.
    Les volumes Time Machine et le volume de démarrage (lien
    symbolique dans /Volumes, même device que le home) sont exclus.
    Aucune écriture : simple lecture des volumes montés.
    """
    env = os.environ if env is None else env
    home = Path.home() if home is None else Path(home)
    usage = shutil.disk_usage if usage is None else usage
    if writable is None:
        def writable(path):
            return os.access(path, os.W_OK)
    explicit = env.get("PTECH_CACHE")
    if explicit:
        return {"path": Path(explicit), "source": "PTECH_CACHE",
                "free": None}
    home_cache = home / "PTech-GoldenGate-cache"
    try:
        if home_cache.is_dir() and any(home_cache.iterdir()):
            return {"path": home_cache, "source": "reprise existante",
                    "free": None}
    except OSError:
        pass
    try:
        home_dev = home.stat().st_dev
    except OSError:
        home_dev = None
    best = None
    try:
        volumes = sorted(Path(volumes_root).iterdir())
    except OSError:
        volumes = []
    for volume in volumes:
        try:
            if (volume.name.startswith(".") or volume.is_symlink()
                    or not volume.is_dir() or not writable(volume)
                    or (volume / "Backups.backupdb").exists()):
                continue
            if (not same_device_ok and home_dev is not None
                    and volume.stat().st_dev == home_dev):
                continue
            free = usage(volume).free
        except OSError:
            continue
        if free >= required and (best is None or free > best[1]):
            best = (volume, free)
    if best is not None:
        return {"path": best[0] / "PTech-GoldenGate-cache",
                "source": f"disque externe {best[0].name}",
                "free": best[1]}
    return {"path": home_cache, "source": "disque interne (défaut)",
            "free": None}


def format_bytes(n):
    if n is None:
        return "?"
    for unit, div in (("Go", 1e9), ("Mo", 1e6), ("Ko", 1e3)):
        if abs(n) >= div:
            return f"{n / div:.1f} {unit}".replace(".", ",")
    return f"{int(n)} o"


def format_eta(seconds):
    if seconds is None or seconds != seconds or seconds == float("inf"):
        return "?"
    seconds = int(round(seconds))
    if seconds < 60:
        return f"{seconds} s"
    if seconds < 3600:
        return f"{seconds // 60} min {seconds % 60:02d} s"
    return f"{seconds // 3600} h {seconds % 3600 // 60:02d} min"


def load_rows(golden_dir: Path = GOLDEN_DIR) -> dict:
    return {r.get("id"): r
            for r in _load_json(golden_dir / "inputs.json").get("rows", [])}


def _part_done_bytes(path: Path, total, chunk=8 * 1024 * 1024):
    try:
        state = json.loads(Path(str(path) + ".part.json")
                           .read_text(encoding="utf-8"))
        if total is None or state.get("size", state.get("csize")) == total:
            return min(total or 0, len(state.get("done", [])) * chunk)
    except (OSError, ValueError):
        pass
    return 0


def piece_status(row: dict, cache: Path = CACHE_DIR) -> dict:
    """État d'une pièce sans réseau ni hash (instantané)."""
    pid, total = row.get("id"), row.get("size")
    if pid == "ipsw_27_0":
        total = IPSW_PARTIAL_BYTES
        members = cache / "ipsw-members"
        done = 0
        if members.is_dir():
            for f in members.iterdir():
                if f.suffix in (".dmg", ".img") and \
                        Path(str(f) + ".verified.json").exists():
                    done += f.stat().st_size
                elif f.name.endswith(".part.json"):
                    try:
                        st = json.loads(f.read_text(encoding="utf-8"))
                        done += min(st.get("csize", 0),
                                    len(st.get("done", []))
                                    * 8 * 1024 * 1024)
                    except (OSError, ValueError):
                        pass
        done = min(done, total)
    elif not row.get("url") or not row.get("file"):
        return {"id": pid, "state": "manual", "done": 0, "total": total,
                "percent": 0.0,
                "detail": row.get("url_note", "à résoudre au build")}
    elif pid == "opencore":
        return {"id": pid, "state": "manual", "done": 0, "total": total,
                "percent": 0.0,
                "detail": "asset RELEASE résolu au build"}
    else:
        path = cache / row["file"]
        if path.exists() and (total is None
                              or path.stat().st_size == total) and \
                Path(str(path) + ".verified.json").exists():
            done = total or path.stat().st_size
        else:
            done = _part_done_bytes(path, total)
    state = "cached" if total and done >= total else \
        "partial" if done else "missing"
    return {"id": pid, "state": state, "done": done, "total": total,
            "percent": 100.0 * done / total if total else 0.0,
            "detail": {"cached": "cache vérifié, sauté",
                       "partial": "reprise possible",
                       "missing": "à télécharger"}[state]}


def session_state(cache: Path = CACHE_DIR,
                  golden_dir: Path = GOLDEN_DIR,
                  mb_per_s: float = MEASURED_MB_S) -> dict:
    """Reprise visible dès l'ouverture: fait, restant, ETA à 20 Mo/s."""
    rows = load_rows(golden_dir)
    pieces = [piece_status(rows[i], cache)
              for i in DOWNLOAD_PLAN if i in rows]
    done = sum(p["done"] for p in pieces)
    total = sum(p["total"] or 0 for p in pieces)
    remaining = max(0, total - done)
    return {"pieces": pieces, "done": done, "total": total,
            "remaining": remaining,
            "percent": 100.0 * done / total if total else 0.0,
            "eta_seconds": remaining / (mb_per_s * 1e6),
            "resumable": any(p["state"] == "partial" for p in pieces),
            "saved_vs_full_ipsw": IPSW_FULL_BYTES - IPSW_PARTIAL_BYTES}


def parse_pmset(text: str) -> dict:
    """Sortie `pmset -g batt`: secteur ou batterie + pourcentage."""
    pct = re.search(r"(\d+)%", text or "")
    return {"ac": "AC Power" in (text or ""),
            "percent": int(pct.group(1)) if pct else None}


def parse_diskutil_external(text: str) -> list:
    """Disques externes physiques depuis `diskutil list`."""
    disks = []
    for line in (text or "").splitlines():
        m = re.match(r"(/dev/disk\d+)\s+\(external, physical\):", line)
        if m:
            disks.append(m.group(1))
        elif disks and line.strip().startswith("0:"):
            disks[-1] += " — " + " ".join(line.split()[1:4])
    return disks


def _run(cmd, runner):
    try:
        return runner(cmd)
    except Exception:
        return ""


def preflight(model, cache: Path = CACHE_DIR,
              golden_dir: Path = GOLDEN_DIR, runner=None,
              cache_source=None) -> list:
    """Vérifications instantanées, sans réseau ni hash complet.

    runner(cmd)->str injectable pour les tests; par défaut subprocess
    en lecture seule (pmset/diskutil). Aucune écriture disque."""
    if runner is None:
        def runner(cmd):
            return subprocess.run(cmd, capture_output=True, text=True,
                                  timeout=10).stdout
    checks = []
    decision = decide_target(model, golden_dir)
    checks.append({"name": "modèle", "ok": decision["known"],
                   "blocking": True,
                   "detail": f"{model or '?'} → "
                             f"{decision['target'] or 'aucune cible'}"})
    probe = cache
    while not probe.exists() and probe.parent != probe:
        probe = probe.parent
    free = shutil.disk_usage(probe).free
    checks.append({"name": "espace libre", "ok": free >= REQUIRED_WORKSPACE,
                   "blocking": False,
                   "detail": f"{format_bytes(free)} libres, "
                             f"~{format_bytes(REQUIRED_WORKSPACE)} requis"})
    checks.append({"name": "cache",
                   "ok": cache_source is None
                   or not cache_source.startswith("disque interne"),
                   "blocking": False,
                   "detail": f"{cache}"
                             + (f" ({cache_source})" if cache_source
                                else "")})
    disks = parse_diskutil_external(
        _run(["diskutil", "list"], runner)) if sys.platform == "darwin" \
        or runner is not None else []
    checks.append({"name": "disque externe", "ok": bool(disks),
                   "blocking": False,
                   "detail": (disks[0][:72] + ("…" if len(disks[0]) > 72 else "")
                              + (f" (+{len(disks)-1} autre(s))" if len(disks) > 1 else ""))
                   if disks else
                   "aucun détecté (à brancher avant restauration)"})
    power = parse_pmset(_run(["pmset", "-g", "batt"], runner))
    checks.append({"name": "alimentation",
                   "ok": power["ac"] or (power["percent"] or 0) >= 50,
                   "blocking": False,
                   "detail": "secteur" if power["ac"] else
                   f"batterie {power['percent']} % — brancher le secteur"})
    checks.append({"name": "anti-veille",
                   "ok": shutil.which("caffeinate") is not None,
                   "blocking": False,
                   "detail": "caffeinate pendant les téléchargements"
                   if shutil.which("caffeinate") else "caffeinate absent"})
    state = session_state(cache, golden_dir)
    checks.append({"name": "reprise", "ok": True, "blocking": False,
                   "detail": f"{state['percent']:.0f} % déjà là, "
                             f"reste {format_bytes(state['remaining'])} "
                             f"(~{format_eta(state['eta_seconds'])} "
                             f"à {MEASURED_MB_S} Mo/s)"})
    return checks


class AntiSleep:
    """caffeinate -dimsu pendant le travail; rien sur non-macOS."""

    def __init__(self):
        self.proc = None

    def start(self):
        if sys.platform == "darwin" and shutil.which("caffeinate"):
            self.proc = subprocess.Popen(["caffeinate", "-dimsu"])
        return self

    def stop(self):
        if self.proc:
            self.proc.terminate()
            self.proc = None

    __enter__ = start

    def __exit__(self, *_exc):
        self.stop()


def _load_golden_module(name, golden_dir: Path = GOLDEN_DIR):
    spec = importlib.util.spec_from_file_location(
        f"ptech_golden_{name}", golden_dir / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class DownloadEngine:
    """Étapes parallélisables lancées ensemble, cache uniquement.

    IPSW partiel (4 membres en parallèle) + InstallAssistant Tahoe
    (fast_fetch) + support OCLP en même temps; KDK/OpenCore signalés
    manuels, jamais inventés. Pause = état conservé, reprise exacte.
    """

    def __init__(self, cache: Path = CACHE_DIR,
                 golden_dir: Path = GOLDEN_DIR, log=print,
                 progress=None):
        self.cache, self.golden_dir = Path(cache), Path(golden_dir)
        self.log, self.progress = log, progress
        self.cancel = threading.Event()
        self._per_piece, self._lock = {}, threading.Lock()
        self._started = None
        self._done_at_start = 0

    def pause(self):
        self.cancel.set()
        self.log("Pause: état sauvé, reprise exacte au prochain lancement.")

    def _report(self, pid, done, total):
        with self._lock:
            self._per_piece[pid] = (done, total)
            done_all = sum(d for d, _t in self._per_piece.values())
            total_all = sum(t or 0 for _d, t in self._per_piece.values())
        if self.progress and total_all:
            elapsed = max(0.1, time.monotonic() - self._started)
            speed = max(0, done_all - self._done_at_start) / elapsed
            eta = (total_all - done_all) / speed if speed > 0 else None
            self.progress(done_all, total_all, speed, eta)
        self._save_session()

    def _save_session(self):
        try:
            self.cache.mkdir(parents=True, exist_ok=True)
            (self.cache / "session.json").write_text(json.dumps(
                {"pieces": {k: {"done": d, "total": t}
                            for k, (d, t) in self._per_piece.items()},
                 "updated": time.time()}), encoding="utf-8")
        except OSError:
            pass

    def run(self) -> dict:
        rows = load_rows(self.golden_dir)
        state = session_state(self.cache, self.golden_dir)
        self._done_at_start = state["done"]
        self._started = time.monotonic()
        for piece in state["pieces"]:
            self._per_piece[piece["id"]] = (piece["done"],
                                            piece["total"] or 0)
            self.log(f"{piece['id']}: {piece['detail']} "
                     f"({format_bytes(piece['done'])}/"
                     f"{format_bytes(piece['total'])})")
        self.log(f"IPSW partiel: {format_bytes(IPSW_PARTIAL_BYTES)} "
                 f"au lieu de {format_bytes(IPSW_FULL_BYTES)} "
                 f"(-{format_bytes(IPSW_FULL_BYTES - IPSW_PARTIAL_BYTES)})")
        fast = _load_golden_module("fast_fetch", self.golden_dir)
        ranged = _load_golden_module("ranged_ipsw", self.golden_dir)
        self.cache.mkdir(parents=True, exist_ok=True)
        results = {}

        def ipsw():
            row = rows["ipsw_27_0"]
            return ranged.download_wanted(
                row["url"], str(self.cache / "ipsw-members"),
                progress=lambda d, t: self._report("ipsw_27_0", d, t),
                cancel=self.cancel, log=self.log)

        def whole(pid, connections):
            row = rows[pid]
            return fast.download(
                row["url"], str(self.cache / row["file"]),
                size=row.get("size"), sha256=row.get("sha256"),
                connections=connections, log=self.log,
                progress=lambda d, t, pid=pid: self._report(pid, d, t),
                cancel=self.cancel)

        jobs = {"ipsw_27_0": ipsw,
                "installer": lambda: whole("installer", 4),
                "oclp_support": lambda: whole("oclp_support", 1)}
        with AntiSleep():
            with ThreadPoolExecutor(max_workers=len(jobs)) as pool:
                futures = {pool.submit(fn): pid
                           for pid, fn in jobs.items()}
                for future, pid in futures.items():
                    try:
                        results[pid] = future.result()
                        self.log(f"{pid}: terminé/vérifié")
                    except InterruptedError:
                        results[pid] = "paused"
                        self.log(f"{pid}: en pause, reprise possible")
                    except Exception as exc:  # journal clair, pas de crash
                        results[pid] = f"error: {exc}"
                        self.log(f"{pid}: ERREUR {exc}")
        for pid in ("kdk", "opencore"):
            if pid in rows:
                results[pid] = "manual"
                self.log(f"{pid}: manuel — "
                         f"{rows[pid].get('url_note', 'résolu au build')}")
        self._save_session()
        return results


def add_golden_gate_button(parent, constants, pos=(-1, -1), size=(220, 30),
                           lang: str = "fr"):
    """
    Bouton "Golden Gate" à poser dans la fenêtre principale OCLP
    (gui_main_menu) ou toute autre frame. Clairement expérimental ;
    n'active pas le flag golden_gate_experimental tout seul.
    """
    if wx is None:
        raise RuntimeError("wxPython requis pour le bouton Golden Gate")
    button = wx.Button(parent, label=TEXTS.get(lang, TEXTS["fr"])["button"],
                       pos=pos, size=size)
    button.Bind(wx.EVT_BUTTON,
                lambda _e: GoldenGateFrame(parent, constants, lang=lang))
    return button


class GoldenGateFrame:
    """Fenêtre Golden Gate, style OCLP : titre gras, boutons centrés."""

    def __init__(self, parent, constants, lang: str = "fr"):
        if wx is None:
            raise RuntimeError("wxPython requis pour la fenêtre Golden Gate")
        from . import gui_support  # import paresseux, comme les autres frames

        self.constants = constants
        self.lang = lang if lang in TEXTS else "fr"
        self.texts = TEXTS[self.lang]
        self.plan = build_plan(detected_model(constants), lang=self.lang)
        logging.info("Golden Gate: %s", self.plan["decision"])

        display_w, display_h = wx.GetDisplaySize()
        win_w, win_h = window_size_for_display(display_w, display_h)
        self.frame = wx.Dialog(
            parent, title=self.texts["title"], size=(win_w, win_h),
            style=wx.DEFAULT_DIALOG_STYLE | wx.RESIZE_BORDER)
        self.frame.SetMinSize((420, 480))
        # Contenu défilant : sur 1280x800 tout reste accessible,
        # les boutons du pied restent toujours visibles.
        panel = wx.ScrolledWindow(self.frame, style=wx.VSCROLL)
        panel.SetScrollRate(0, 12)
        footer = wx.Panel(self.frame)
        root = wx.BoxSizer(wx.VERTICAL)
        root.Add(panel, 1, wx.EXPAND)
        root.Add(footer, 0, wx.EXPAND)
        self.frame.SetSizer(root)
        content_w = win_w - 40
        y = 8
        title = wx.StaticText(panel, label=self.texts["title"], pos=(-1, y))
        title.SetFont(gui_support.font_factory(17, wx.FONTWEIGHT_BOLD))
        title.Centre(wx.HORIZONTAL)
        y += title.GetSize()[1] + 8

        headline = wx.StaticText(panel, label=self.texts["headline"], pos=(-1, y))
        headline.SetFont(gui_support.font_factory(13, wx.FONTWEIGHT_BOLD))
        headline.Centre(wx.HORIZONTAL)
        y += headline.GetSize()[1] + 6

        body = wx.StaticText(panel, label=self.texts["body"], pos=(20, y),
                             size=(420, -1))
        body.Wrap(420)
        y += body.GetSize()[1] + 10

        decision = self.plan["decision"]
        model_label = wx.StaticText(
            panel,
            label=f"{decision['model'] or '?'} — {self.plan['status_text']}",
            pos=(20, y), size=(420, -1))
        model_label.Wrap(420)
        y += model_label.GetSize()[1] + 10

        self.mode = DEFAULT_MODE
        self.mode_radio = wx.RadioBox(
            panel, label="Parcours Golden Gate",
            choices=[mode_info(m, self.lang)["label"] for m in MODES],
            pos=(20, y), size=(420, -1), majorDimension=1,
            style=wx.RA_SPECIFY_COLS)
        self.mode_radio.SetSelection(list(MODES).index(self.mode))
        self.mode_radio.Bind(wx.EVT_RADIOBOX, self.on_mode)
        y += self.mode_radio.GetSize()[1] + 4
        self.mode_desc = wx.StaticText(
            panel, label=mode_info(self.mode, self.lang)["desc"],
            pos=(20, y), size=(420, -1))
        self.mode_desc.Wrap(420)
        y += self.mode_desc.GetSize()[1] + 8
        self.step_labels = []
        for i, step in enumerate(mode_info(self.mode, self.lang)["steps"], 1):
            line = wx.StaticText(panel, label=f"{i}. {step}",
                                 pos=(30, y), size=(410, -1))
            line.Wrap(410)
            self.step_labels.append(line)
            y += line.GetSize()[1] + 3
        y += 7
        for warning in self.texts["warnings"]:
            line = wx.StaticText(panel, label=f"⚠ {warning}",
                                 pos=(20, y), size=(420, -1))
            line.Wrap(420)
            y += line.GetSize()[1] + 3

        # Préflight instantané + reprise visible dès l'ouverture.
        y += 10
        self.engine = None
        self._thread = None
        # Cache décidé par l'app : HDD externe s'il est branché et
        # assez grand, jamais le SSD système par surprise.
        self.cache_info = resolve_cache_dir()
        self.cache_dir = self.cache_info["path"]
        checks = preflight(decision["model"], cache=self.cache_dir,
                           cache_source=self.cache_info["source"])
        head = wx.StaticText(panel, label=self.texts["preflight"],
                             pos=(20, y))
        head.SetFont(gui_support.font_factory(12, wx.FONTWEIGHT_BOLD))
        y += head.GetSize()[1] + 4
        for check in checks:
            mark = "✓" if check["ok"] else "⚠"
            line = wx.StaticText(
                panel,
                label=f"{mark} {check['name']} : {check['detail']}",
                pos=(30, y), size=(410, -1))
            line.Wrap(410)
            y += line.GetSize()[1] + 2
        state = session_state(self.cache_dir)
        y += 6
        self.gauge = wx.Gauge(panel, range=1000, pos=(20, y),
                              size=(420, 18))
        self.gauge.SetValue(int(state["percent"] * 10))
        y += 22
        self.status = wx.StaticText(
            panel,
            label=f"{state['percent']:.0f} % — reste "
                  f"{format_bytes(state['remaining'])} "
                  f"(~{format_eta(state['eta_seconds'])} "
                  f"à {MEASURED_MB_S} Mo/s) · "
                  + self.texts["cache_only"],
            pos=(20, y), size=(420, -1))
        self.status.Wrap(420)
        y += self.status.GetSize()[1] + 6
        self.log_box = wx.TextCtrl(
            panel, pos=(20, y), size=(420, 64),
            style=wx.TE_MULTILINE | wx.TE_READONLY)
        y += 72

        self.dual_boot_box = wx.CheckBox(panel, label=DUAL_BOOT["label"], pos=(20, y), size=(420, 24))
        self.dual_boot_box.Bind(wx.EVT_CHECKBOX, lambda _e: self._log(DUAL_BOOT["desc"]))
        y += 28
        self.allow_internal_box = wx.CheckBox(panel, label=ALLOW_INTERNAL["label"], pos=(20, y), size=(420, 24))
        self.allow_internal_box.Bind(wx.EVT_CHECKBOX, self.on_allow_internal)
        y += 28
        fy = 8
        self.download_btn = wx.Button(
            footer, label=mode_info(self.mode, self.lang)["action"],
            pos=(20, fy), size=(205, 30))
        self.download_btn.Bind(wx.EVT_BUTTON, self.on_download)
        self.download_btn.Enable(bool(decision["known"]))
        self.pause_btn = wx.Button(
            footer, label=self.texts["pause"],
            pos=(235, fy), size=(205, 30))
        self.pause_btn.Bind(wx.EVT_BUTTON, self.on_pause)
        self.pause_btn.Enable(False)
        fy += 38
        overlay_btn = wx.Button(footer, label="Installeur Golden Gate (plein écran)", pos=(20, fy), size=(420, 30))
        overlay_btn.Bind(wx.EVT_BUTTON, self.on_overlay)
        fy += 38
        start = wx.Button(footer, label=self.texts["start"],
                          pos=(20, fy), size=(205, 30))
        start.Bind(wx.EVT_BUTTON, self.on_start)
        # Sans cible connue, on explique mais on ne lance rien.
        start.Enable(bool(decision["known"]))
        close = wx.Button(footer, label=self.texts["close"],
                          pos=(235, fy), size=(205, 30))
        close.Bind(wx.EVT_BUTTON, self.on_close)

        footer.SetMinSize((-1, fy + 42))
        panel.SetVirtualSize((content_w, y + 16))
        self.frame.Layout()
        self.frame.Centre()
        self.frame.ShowWindowModal()

    # -- téléchargements: cache uniquement, thread + CallAfter -------
    def _log(self, message):
        logging.info("Golden Gate: %s", message)
        wx.CallAfter(self.log_box.AppendText, str(message) + "\n")

    def _progress(self, done, total, speed, eta):
        def update():
            self.gauge.SetValue(int(1000 * done / total) if total else 0)
            self.status.SetLabel(
                f"{100.0 * done / total if total else 0:.1f} % — "
                f"{format_bytes(done)}/{format_bytes(total)} · "
                f"{format_bytes(speed)}/s · reste {format_eta(eta)}")
        wx.CallAfter(update)

    def on_overlay(self, _event):
        from .gui_installer_overlay import open_installer_overlay
        open_installer_overlay(self.frame, mode=getattr(self, "mode", DEFAULT_MODE), paths=[getattr(self, "cache_dir", CACHE_DIR)])

    def on_allow_internal(self, _event):
        enabled = self.allow_internal_box.IsChecked()
        self._log(ALLOW_INTERNAL["desc"] if enabled else "Cible interne désactivée : restauration externe uniquement.")
        if enabled:
            wx.MessageBox(ALLOW_INTERNAL["desc"], self.texts["title"], wx.OK | wx.ICON_WARNING, self.frame)

    def on_mode(self, _event):
        self.mode = list(MODES)[self.mode_radio.GetSelection()]
        info = mode_info(self.mode, self.lang)
        self.mode_desc.SetLabel(info["desc"]); self.mode_desc.Wrap(420)
        for i, line in enumerate(self.step_labels):
            line.SetLabel(f"{i+1}. {info['steps'][i]}" if i < len(info["steps"]) else "")
            line.Wrap(410)
        self.download_btn.SetLabel(info["action"])
        self._log(f"Parcours: {info['label']} — aucun effacement sans confirmation.")

    def on_download(self, _event):
        if getattr(self, "mode", DEFAULT_MODE) == "netinst":
            # Branchement netinst.py make-key: explique, n'efface rien,
            # la clé/disque sont choisis explicitement par l'utilisateur.
            cmd = " ".join(mode_command("netinst", allow_internal=self.allow_internal_box.IsChecked()))
            self._log("Netinst: préparez une clé 4 Go, puis : " + cmd)
            self._log("Ensuite bootez la clé et lancez golden/netinst.command "
                      "dans le recovery Tahoe. Restauration seulement "
                      "après EFFACER <disque> tapé exactement.")
            wx.MessageBox(mode_info("netinst", self.lang)["desc"] +
                          "\n\n" + cmd, self.texts["title"],
                          wx.OK | wx.ICON_INFORMATION, self.frame)
            return
        if self._thread and self._thread.is_alive():
            return
        self.constants.golden_gate_experimental = True
        self._log(f"Cache : {self.cache_dir} "
                  f"({self.cache_info['source']})")
        self.engine = DownloadEngine(cache=self.cache_dir,
                                     log=self._log,
                                     progress=self._progress)
        self.download_btn.Enable(False)
        self.pause_btn.Enable(True)

        def work():
            try:
                results = self.engine.run()
                self._log(f"Session terminée: {results}")
            finally:
                wx.CallAfter(self.download_btn.Enable, True)
                wx.CallAfter(self.pause_btn.Enable, False)
        self._thread = threading.Thread(target=work, daemon=True)
        self._thread.start()

    def on_pause(self, _event):
        if self.engine:
            self.engine.pause()

    def on_close(self, _event):
        # Fermer = pause propre: rien de téléchargé n'est perdu.
        if self.engine and self._thread and self._thread.is_alive():
            self.engine.pause()
        self.frame.Close()

    def on_start(self, _event):
        """
        Point d'entrée configuration. Volontairement sans écriture :
        active le mode expérimental et journalise le plan ; la
        construction (golden/bootstrap.py, verify_inputs.py) et la
        restauration exigent la confirmation explicite du disque.
        """
        self.constants.golden_gate_experimental = True
        logging.warning(
            "Golden Gate: configuration demandée pour %s (cible %s). "
            "Aucune écriture disque sans confirmation explicite.",
            self.plan["decision"]["model"], self.plan["decision"]["target"])
        wx.MessageBox(
            self.texts["headline"] + "\n\n" + "\n".join(
                f"{i}. {s}" for i, s in enumerate(mode_info(getattr(self,"mode",DEFAULT_MODE), self.lang)["steps"], 1)),
            self.texts["title"], wx.OK | wx.ICON_INFORMATION, self.frame)
