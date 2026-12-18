#!/usr/bin/env python3
"""PTech EFI Creator — crée l'EFI de base Golden Gate (macOS 27) sous Windows.

Détecte le hardware (sous Boot Camp, le SMBIOS donne le modèle Mac,
ex. MacBookPro9,2), propose la cible du catalogue, télécharge les
pièces épinglées (OpenCore, source OCLP, hao) en vérifiant les
sha256 connus, puis lance le builder EFI de hao
(release/stages/build-efi.py) avec le Python embarqué.

Limites honnêtes :
- L'EFI de base n'est pas macOS 27 installé : c'est la première
  couche, l'image système se construit ensuite (kit hao).
- Seule cible prouvée (bureau macOS 27 atteint) : MacBookPro9,2.
  Les autres modèles du catalogue sont "untested" : l'EFI se génère,
  le boot n'est pas prouvé. Un PC non-Mac ne bootera pas macOS 27
  par magie : la cible proche proposée est un point de départ
  expérimental, jamais une promesse.
- Aucun binaire Apple n'est embarqué ni téléchargé par cet outil.

Usage :
  PTech-EFI-Creator.exe                 interface graphique
  PTech-EFI-Creator.exe --detect        détection hardware seule
  PTech-EFI-Creator.exe --model MacBookPro9,2 --out D:\\EFI-test
  PTech-EFI-Creator.exe --dry-run       tout sauf génération
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import platform
import re
import shutil
import subprocess
import sys
import tempfile
import urllib.request
import zipfile
from dataclasses import dataclass, field
from pathlib import Path

APP_NAME = "PTech EFI Creator"
VERSION = "0.1.0"

# Pièces épinglées (mêmes pins que golden/ du repo OCLP-PTech).
OPENCORE_VERSION = "1.0.8"
OPENCORE_ZIP = f"OpenCore-{OPENCORE_VERSION}-RELEASE.zip"  # nom versionné exigé par build-efi.py
OPENCORE_URL = (
    "https://github.com/acidanthera/OpenCorePkg/releases/download/"
    f"{OPENCORE_VERSION}/{OPENCORE_ZIP}"
)
OPENCORE_SHA256 = "2011e8b7216ecb2645d97ea710df965947edd406846e92050b9bc4190be6d27b"
OCLP_REVISION = "e2107e05d9ce574e9ac3fd8b223e20a2edb7ba53"
OCLP_ZIP_URL = (
    "https://github.com/dortania/OpenCore-Legacy-Patcher/archive/"
    f"{OCLP_REVISION}.zip"
)
HAO_PIN = "63b057bdd84307c0dba9582d0945977cafe4d1f2"
HAO_ZIP_URL = f"https://github.com/lythka/hao/archive/{HAO_PIN}.zip"

# Réglages EFI de la cible prouvée, repris pour les cibles générées.
DEFAULT_EFI_SETTINGS = {
    "sip_status": False,
    "secure_status": False,
    "serial_settings": "None",
    "opencore_debug": False,
    "showpicker": False,
    "oc_timeout": 0,
    "disable_mediaanalysisd": True,
    "boot_efi": False,
}

MAC_MODEL_RE = re.compile(
    r"^(MacBookPro|MacBookAir|MacBook|Macmini|MacPro|iMacPro|iMac|Xserve)\d+,\d+$"
)


def resource_dir() -> Path:
    """Dossier des ressources embarquées (PyInstaller onefile ou source)."""
    meipass = getattr(sys, "_MEIPASS", None)
    if meipass:
        return Path(meipass)
    return Path(__file__).resolve().parent


def load_catalog(path: Path | None = None) -> dict:
    path = path or resource_dir() / "catalog.json"
    return json.loads(path.read_text(encoding="utf-8"))


# ---------------------------------------------------------------- hardware

@dataclass
class Hardware:
    available: bool
    reason: str = ""
    smbios_model: str = ""
    manufacturer: str = ""
    cpu: str = ""
    gpus: list[str] = field(default_factory=list)
    motherboard: str = ""
    ram_gb: float | None = None
    raw: dict = field(default_factory=dict)

    @property
    def is_mac(self) -> bool:
        return bool(MAC_MODEL_RE.match(self.smbios_model or ""))

    def report(self) -> str:
        lines = [f"{APP_NAME} {VERSION} — rapport hardware", ""]
        if not self.available:
            lines.append(f"Détection indisponible : {self.reason}")
            return "\n".join(lines) + "\n"
        lines += [
            f"Modèle SMBIOS : {self.smbios_model or 'inconnu'}"
            + ("  (Mac détecté)" if self.is_mac else "  (pas un modèle Mac)"),
            f"Fabricant     : {self.manufacturer or 'inconnu'}",
            f"CPU           : {self.cpu or 'inconnu'}",
            "GPU           : " + (", ".join(self.gpus) if self.gpus else "inconnu"),
            f"Carte mère    : {self.motherboard or 'inconnue'}",
            f"RAM           : {self.ram_gb:.1f} Gio" if self.ram_gb else "RAM           : inconnue",
        ]
        return "\n".join(lines) + "\n"


# Script PowerShell : une seule requête CIM, sortie JSON sur stdout.
PS_DETECT = r"""
$ErrorActionPreference = 'SilentlyContinue'
$product = Get-CimInstance Win32_ComputerSystemProduct
$system  = Get-CimInstance Win32_ComputerSystem
$cpu     = Get-CimInstance Win32_Processor | Select-Object -First 1
$gpus    = Get-CimInstance Win32_VideoController | ForEach-Object { $_.Name }
$board   = Get-CimInstance Win32_BaseBoard
[ordered]@{
  smbios_name    = $product.Name
  smbios_version = $product.Version
  manufacturer   = $system.Manufacturer
  model          = $system.Model
  cpu            = $cpu.Name
  gpus           = @($gpus)
  motherboard    = ($board.Manufacturer + ' ' + $board.Product).Trim()
  ram_bytes      = [int64]$system.TotalPhysicalMemory
} | ConvertTo-Json -Compress
"""


def parse_wmi_json(text: str) -> Hardware:
    """Parse la sortie JSON du script de détection (testable hors Windows)."""
    data = json.loads(text)
    # Sous Boot Camp, Win32_ComputerSystemProduct.Name donne le modèle
    # Mac (ex. MacBookPro9,2) ; Version peut aussi le porter selon les
    # firmwares. On prend le premier champ qui ressemble à un modèle Mac.
    candidates = [data.get("smbios_name") or "", data.get("smbios_version") or "",
                  data.get("model") or ""]
    smbios = next((c.strip() for c in candidates if MAC_MODEL_RE.match(c.strip())),
                  (candidates[0] or "").strip())
    gpus = data.get("gpus") or []
    if isinstance(gpus, str):
        gpus = [gpus]
    ram = data.get("ram_bytes")
    return Hardware(
        available=True,
        smbios_model=smbios,
        manufacturer=(data.get("manufacturer") or "").strip(),
        cpu=(data.get("cpu") or "").strip(),
        gpus=[g.strip() for g in gpus if g and g.strip()],
        motherboard=(data.get("motherboard") or "").strip(),
        ram_gb=(ram / (1024 ** 3)) if ram else None,
        raw=data,
    )


def detect_hardware() -> Hardware:
    if platform.system() != "Windows":
        return Hardware(
            available=False,
            reason=f"système {platform.system()} : la détection automatique "
                   "est prévue sous Windows (Boot Camp). Choix manuel du modèle.",
        )
    try:
        proc = subprocess.run(
            ["powershell", "-NoProfile", "-NonInteractive", "-Command", PS_DETECT],
            capture_output=True, text=True, timeout=60,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        return Hardware(available=False, reason=f"PowerShell/CIM injoignable : {exc}")
    if proc.returncode != 0 or not proc.stdout.strip():
        return Hardware(
            available=False,
            reason="requête CIM sans résultat"
                   + (f" : {proc.stderr.strip()[:200]}" if proc.stderr.strip() else ""),
        )
    try:
        return parse_wmi_json(proc.stdout)
    except (json.JSONDecodeError, AttributeError) as exc:
        return Hardware(available=False, reason=f"sortie CIM illisible : {exc}")


# ----------------------------------------------------------------- mapping

# Génération CPU Intel d'après le nom commercial (heuristique affichée
# comme telle ; sert uniquement à proposer une cible proche).
CPU_GENERATIONS = [
    (re.compile(r"i[3579]-[23]\d{3}"), "ivy-bridge"),
    (re.compile(r"i[3579]-4\d{3}"), "haswell"),
    (re.compile(r"i[3579]-5\d{3}|Core M-5Y"), "broadwell"),
    (re.compile(r"i[3579]-6\d{3}|Core m[357]-6Y"), "skylake"),
    (re.compile(r"i[3579]-7\d{3}"), "kaby-lake"),
    (re.compile(r"i[3579]-8\d{3}|i[3579]-9\d{3}"), "coffee-lake"),
]


def cpu_generation(cpu_name: str) -> str | None:
    for pattern, family in CPU_GENERATIONS:
        if pattern.search(cpu_name or ""):
            return family
    return None


@dataclass
class Proposal:
    entry: dict | None
    kind: str  # exact | proche | aucune
    warning: str = ""


def propose_target(hw: Hardware, catalog: dict) -> Proposal:
    models = catalog["models"]
    if hw.is_mac:
        for entry in models:
            if entry["model"] == hw.smbios_model:
                if entry["status"] == "blocked":
                    return Proposal(entry, "exact",
                                    f"{entry['model']} est hors périmètre actuel "
                                    f"({entry.get('note', 'bloqué')}). EFI non générée "
                                    "automatiquement ; choix manuel possible en connaissance de cause.")
                warn = "" if entry["status"] == "proven" else (
                    f"{entry['model']} est au catalogue en statut untested : "
                    "l'EFI se génère, le boot macOS 27 n'est pas prouvé sur ce modèle.")
                return Proposal(entry, "exact", warn)
        return Proposal(None, "aucune",
                        f"Modèle Mac {hw.smbios_model} absent du catalogue : "
                        "choisis manuellement le modèle le plus proche.")
    # PC non-Mac ou détection indisponible : cible proche par génération.
    family = cpu_generation(hw.cpu)
    if family:
        for entry in models:
            if entry["family"] == family and entry["status"] != "blocked":
                return Proposal(entry, "proche",
                                "Ce n'est pas un Mac : rien ne prouve qu'un PC "
                                "quelconque bootera macOS 27. Cible la plus proche "
                                f"par génération CPU ({family}) proposée à titre "
                                "expérimental uniquement.")
    return Proposal(None, "aucune",
                    "Hardware non reconnu : choix manuel du modèle requis. "
                    "Sans Mac Intel du catalogue, aucun boot n'est promis.")


def find_model(catalog: dict, model: str) -> dict | None:
    for entry in catalog["models"]:
        if entry["model"].lower() == model.strip().lower():
            return entry
    return None


def target_json_for(entry: dict) -> dict:
    """Target JSON pour build-efi.py : réel embarqué si présent, sinon
    minimal généré (model + efi_build.settings, ce que le builder lit),
    marqué untested. Le profil matériel complet reste à capturer sur
    le vrai Mac avant toute installation."""
    target_file = entry.get("target_file")
    if target_file:
        path = resource_dir() / target_file
        if path.is_file():
            return json.loads(path.read_text(encoding="utf-8"))
    return {
        "model": entry["model"],
        "gpu": entry.get("gpu", ""),
        "facts": {"gpu": [entry.get("gpu_family", "")], "firmware": "none"},
        "efi_build": {
            "source": "PTech EFI Creator : cible minimale générée depuis le catalogue",
            "settings": dict(DEFAULT_EFI_SETTINGS),
        },
        "ptech": {
            "status": entry["status"],
            "source": "Cible générée par PTech EFI Creator, aucun profil matériel capturé",
            "warnings": [
                "Boot macOS 27 non prouvé sur ce modèle",
                "Profil matériel à capturer sur le vrai Mac avant installation",
            ],
        },
    }


# -------------------------------------------------------------- génération

def cache_dir() -> Path:
    base = os.environ.get("LOCALAPPDATA") or tempfile.gettempdir()
    path = Path(base) / "PTech-EFI-Creator" / "cache"
    path.mkdir(parents=True, exist_ok=True)
    return path


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def download(url: str, dest: Path, sha256: str | None, log) -> Path:
    if dest.is_file() and (sha256 is None or sha256_file(dest) == sha256):
        log(f"Cache : {dest.name}")
        return dest
    log(f"Téléchargement : {url}")
    tmp = dest.with_suffix(dest.suffix + ".part")
    with urllib.request.urlopen(url) as response, tmp.open("wb") as handle:
        shutil.copyfileobj(response, handle, length=1024 * 1024)
    if sha256 and sha256_file(tmp) != sha256:
        tmp.unlink(missing_ok=True)
        raise RuntimeError(f"sha256 incorrect pour {dest.name}, téléchargement rejeté")
    tmp.replace(dest)
    return dest


def extract_zip(zip_path: Path, dest: Path, log) -> Path:
    """Extrait un zip GitHub (un dossier racine) et retourne ce dossier."""
    if dest.is_dir() and any(dest.iterdir()):
        log(f"Cache : {dest.name}/ déjà extrait")
        roots = [p for p in dest.iterdir() if p.is_dir()]
        return roots[0] if len(roots) == 1 else dest
    dest.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(zip_path) as archive:
        # Garde-fou anti zip-slip.
        for name in archive.namelist():
            target = (dest / name).resolve()
            if not str(target).startswith(str(dest.resolve())):
                raise RuntimeError(f"chemin suspect dans {zip_path.name} : {name}")
        archive.extractall(dest)
    roots = [p for p in dest.iterdir() if p.is_dir()]
    return roots[0] if len(roots) == 1 else dest


def check_no_apple_boot_efi(esp: Path) -> None:
    for path in esp.rglob("boot.efi"):
        if "CoreServices" in path.parts:
            raise RuntimeError(
                f"boot.efi Apple présent dans l'EFI générée ({path}) : sortie refusée")


def generate_efi(entry: dict, hw: Hardware, out_dir: Path, log=print) -> dict:
    """Télécharge les pièces épinglées et lance build-efi.py de hao."""
    out_dir = out_dir.resolve()
    out_dir.mkdir(parents=True, exist_ok=True)
    esp = out_dir / "esp"
    if esp.exists():
        raise RuntimeError(f"{esp} existe déjà : choisis un dossier de sortie neuf")
    cache = cache_dir()
    opencore = download(OPENCORE_URL, cache / OPENCORE_ZIP, OPENCORE_SHA256, log)
    oclp_zip = download(OCLP_ZIP_URL, cache / f"oclp-{OCLP_REVISION[:12]}.zip", None, log)
    hao_zip = download(HAO_ZIP_URL, cache / f"hao-{HAO_PIN[:12]}.zip", None, log)
    oclp_src = extract_zip(oclp_zip, cache / f"oclp-{OCLP_REVISION[:12]}", log)
    hao_src = extract_zip(hao_zip, cache / f"hao-{HAO_PIN[:12]}", log)

    target_path = out_dir / "target.json"
    target_path.write_text(
        json.dumps(target_json_for(entry), indent=1, ensure_ascii=False) + "\n",
        encoding="utf-8")
    (out_dir / "hardware.txt").write_text(
        hw.report() + f"\nCible : {entry['model']} ({entry['status']})\n",
        encoding="utf-8")

    builder = hao_src / "release" / "stages" / "build-efi.py"
    if not builder.is_file():
        raise RuntimeError(f"build-efi.py introuvable dans l'archive hao : {builder}")
    # En exe PyInstaller onefile, sys.executable est l'exe lui-même :
    # on se ré-exécute en mode caché --run-builder (voir main()).
    if getattr(sys, "frozen", False):
        command = [sys.executable, "--run-builder", str(builder)]
    else:
        command = [sys.executable, "-I", str(builder)]
    command += [
        "--source", str(oclp_src),
        "--target", str(target_path),
        "--opencore", str(opencore),
        "--out", str(esp),
        "--record", str(out_dir / "base-efi.json"),
        "--revision", OCLP_REVISION,
    ]
    log("Génération de l'EFI (build-efi.py de hao)…")
    proc = subprocess.run(command, capture_output=True, text=True)
    if proc.stdout.strip():
        log(proc.stdout.strip())
    if proc.returncode != 0:
        raise RuntimeError(
            "build-efi.py a échoué :\n" + (proc.stderr.strip() or proc.stdout.strip()))
    check_no_apple_boot_efi(esp)

    zip_path = out_dir / "boot-efi.zip"
    with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED) as archive:
        for path in sorted(esp.rglob("*")):
            if path.is_file():
                archive.write(path, path.relative_to(esp))
    result = {
        "model": entry["model"],
        "status": entry["status"],
        "esp": str(esp),
        "zip": str(zip_path),
        "zip_sha256": sha256_file(zip_path),
        "record": str(out_dir / "base-efi.json"),
    }
    log(f"EFI générée : {esp}")
    log(f"Archive     : {zip_path} (sha256 {result['zip_sha256']})")
    if entry["status"] != "proven":
        log("Rappel : cible untested, boot macOS 27 non prouvé sur ce modèle.")
    return result


# ---------------------------------------------------------------------- GUI

def run_gui(catalog: dict) -> int:
    import tkinter as tk
    from tkinter import filedialog, messagebox, ttk

    root = tk.Tk()
    root.title(f"{APP_NAME} {VERSION}")
    root.geometry("640x560")
    hw = detect_hardware()
    proposal = propose_target(hw, catalog)

    tk.Label(root, text=APP_NAME, font=("Segoe UI", 16, "bold")).pack(pady=8)
    info = tk.Text(root, height=9, wrap="word")
    info.insert("1.0", hw.report()
                + (f"\nProposition : {proposal.entry['model']} "
                   f"({proposal.entry['status']})\n" if proposal.entry else
                   "\nProposition : aucune, choix manuel\n")
                + (proposal.warning + "\n" if proposal.warning else ""))
    info.configure(state="disabled")
    info.pack(fill="x", padx=12)

    tk.Label(root, text="Modèle cible :").pack(anchor="w", padx=12, pady=(10, 0))
    labels = [f"{e['model']} — {e['name']} [{e['status']}]" for e in catalog["models"]]
    combo = ttk.Combobox(root, values=labels, state="readonly", width=72)
    if proposal.entry:
        combo.current(catalog["models"].index(proposal.entry))
    combo.pack(padx=12, fill="x")

    out_var = tk.StringVar(value=str(Path.home() / "PTech-EFI"))
    frame = tk.Frame(root)
    frame.pack(fill="x", padx=12, pady=10)
    tk.Label(frame, text="Dossier de sortie :").pack(side="left")
    tk.Entry(frame, textvariable=out_var, width=44).pack(side="left", padx=6)
    tk.Button(frame, text="Parcourir…",
              command=lambda: out_var.set(
                  filedialog.askdirectory() or out_var.get())).pack(side="left")

    log_box = tk.Text(root, height=10, wrap="word")
    log_box.pack(fill="both", expand=True, padx=12, pady=6)

    def log(message: str) -> None:
        log_box.insert("end", str(message) + "\n")
        log_box.see("end")
        root.update_idletasks()

    def on_generate() -> None:
        entry = catalog["models"][combo.current()]
        if entry["status"] == "blocked" and not messagebox.askyesno(
                APP_NAME,
                f"{entry['model']} est hors périmètre ({entry.get('note', 'bloqué')}).\n"
                "Générer quand même, en connaissance de cause ?"):
            return
        try:
            generate_efi(entry, hw, Path(out_var.get()), log=log)
            messagebox.showinfo(APP_NAME, "EFI de base générée.\n"
                                "Rappel : ce n'est pas macOS 27 installé, "
                                "et seule la cible MacBookPro9,2 est prouvée.")
        except Exception as exc:  # affiché à l'utilisateur, jamais avalé
            log(f"ERREUR : {exc}")
            messagebox.showerror(APP_NAME, str(exc))

    tk.Button(root, text="Créer l'EFI", command=on_generate,
              font=("Segoe UI", 12, "bold")).pack(pady=10)
    root.mainloop()
    return 0


# ---------------------------------------------------------------------- CLI

def main(argv: list[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    if argv[:1] == ["--run-builder"]:
        # Mode caché de l'exe onefile : exécute build-efi.py de hao
        # avec le Python embarqué, arguments transmis tels quels.
        import runpy
        script, rest = argv[1], argv[2:]
        sys.argv = [script] + rest
        runpy.run_path(script, run_name="__main__")
        return 0
    parser = argparse.ArgumentParser(
        prog="PTech-EFI-Creator",
        description="Crée l'EFI de base Golden Gate selon le hardware détecté.")
    parser.add_argument("--detect", action="store_true",
                        help="détection hardware et proposition de cible, sans génération")
    parser.add_argument("--model", help="modèle cible du catalogue (ex. MacBookPro9,2)")
    parser.add_argument("--out", type=Path, help="dossier de sortie de l'EFI")
    parser.add_argument("--dry-run", action="store_true",
                        help="tout sauf téléchargement et génération")
    parser.add_argument("--list-models", action="store_true",
                        help="liste les modèles du catalogue")
    parser.add_argument("--version", action="version", version=f"{APP_NAME} {VERSION}")
    args = parser.parse_args(argv)

    catalog = load_catalog()
    if args.list_models:
        for entry in catalog["models"]:
            print(f"{entry['model']:<16} {entry['status']:<9} {entry['name']}")
        return 0

    if not (args.detect or args.model or args.dry_run):
        return run_gui(catalog)

    hw = detect_hardware()
    print(hw.report(), end="")
    if args.model:
        entry = find_model(catalog, args.model)
        if entry is None:
            print(f"Modèle {args.model} absent du catalogue (--list-models).",
                  file=sys.stderr)
            return 2
        proposal = Proposal(entry, "exact",
                            "" if entry["status"] == "proven" else
                            f"Cible {entry['status']} : boot macOS 27 non prouvé.")
    else:
        proposal = propose_target(hw, catalog)
        entry = proposal.entry
    if proposal.warning:
        print(f"Attention : {proposal.warning}")
    if entry is None:
        print("Aucune cible proposée : relance avec --model <modèle>.", file=sys.stderr)
        return 2
    print(f"Cible : {entry['model']} — {entry['name']} [{entry['status']}]")
    if args.detect or args.dry_run:
        print("(dry-run : aucune génération)" if args.dry_run else "(détection seule)")
        return 0
    out_dir = args.out or Path.cwd() / "PTech-EFI"
    try:
        generate_efi(entry, hw, out_dir)
    except Exception as exc:
        print(f"ERREUR : {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
