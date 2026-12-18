#!/usr/bin/env python3
"""PTech EFI Creator — crée l'EFI de base Golden Gate (macOS 27) sous Windows.

Détecte le hardware et DÉCIDE SEUL de la cible : vrai Mac (SMBIOS,
ex. MacBookPro9,2 sous Boot Camp) = ce modèle ; PC/hackintosh =
cible Mac la plus proche par génération CPU + GPU, avec justification
affichée. Choisir un modèle à la main n'est qu'un override avancé
(--model), jamais l'étape par défaut. Télécharge ensuite les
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
  PTech-EFI-Creator.exe --prepare --out D:/kit
                                        kit d'installation complète :
                                        3 pièces Apple vérifiées + EFI
                                        + finish-on-mac.command
  PTech-EFI-Creator.exe --prepare --dry-run
                                        plan du kit, sans téléchargement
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
VERSION = "0.3.0"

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
                   "est prévue sous Windows (Boot Camp) : sans hardware détecté, "
                   "la décision automatique est impossible (override --model).",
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
#
# Décision automatique de la cible. L'utilisateur ne choisit PAS un
# vieux modèle dans une liste : l'app lit le hardware et décide.
#
# 1. Vrai Mac (SMBIOS = modèle Mac du catalogue) : cible = ce modèle.
#    Modèle bloqué (T2, non-Metal) ou absent du catalogue : dit
#    clairement, aucune génération automatique.
# 2. PC / hackintosh : cible Mac la plus proche par génération CPU
#    et famille GPU (table AUTO_TARGETS ci-dessous), justification
#    affichée, ex. "CPU Ivy Bridge + HD 4000 -> cible MacBookPro9,2".
#    Hors mbp92, la cible est générée et "untested" : point de départ
#    expérimental, jamais une promesse de boot.
# 3. Hardware non supporté (Sandy Bridge/non-Metal, CPU AMD, Intel
#    10e génération et +, GPU NVIDIA Maxwell/Pascal/RTX, Iris Xe) :
#    blocage explicite avec la raison, pas de cible inventée.
# 4. --model / "Avancé" dans la GUI : override manuel explicite,
#    secondaire, jamais le parcours par défaut.

# Génération CPU Intel d'après le nom commercial (heuristique affichée
# comme telle). L'ordre compte : 10xxx+ avant 1xxx, etc.
CPU_GENERATIONS = [
    (re.compile(r"i[3579]-1[0-4]\d{3}"), "trop-recent"),
    (re.compile(r"i[3579]-2\d{3}"), "sandy-bridge"),
    (re.compile(r"i[3579]-3\d{3}"), "ivy-bridge"),
    (re.compile(r"i[3579]-4\d{3}"), "haswell"),
    (re.compile(r"i[3579]-5\d{3}|Core M-5Y"), "broadwell"),
    (re.compile(r"i[3579]-6\d{3}|Core m[357]-6Y"), "skylake"),
    (re.compile(r"i[3579]-7\d{3}"), "kaby-lake"),
    (re.compile(r"i[3579]-[89]\d{3}"), "coffee-lake"),
]
CPU_LABELS = {
    "sandy-bridge": "Sandy Bridge", "ivy-bridge": "Ivy Bridge",
    "haswell": "Haswell", "broadwell": "Broadwell",
    "skylake": "Skylake", "kaby-lake": "Kaby Lake",
    "coffee-lake": "Coffee Lake", "trop-recent": "Intel récent (10e gén. +)",
}

# Famille GPU d'après le nom WMI. (motif, famille, libellé court)
GPU_FAMILIES = [
    (re.compile(r"HD Graphics 3000|HD Graphics 2000", re.I), "non-metal", "HD 3000 (non-Metal)"),
    (re.compile(r"HD Graphics 4000", re.I), "intel-ivb", "HD 4000"),
    (re.compile(r"Iris Pro Graphics 5200|Iris Graphics 5100|HD Graphics (4400|4600|5000)", re.I), "intel-haswell", "Iris/HD Haswell"),
    (re.compile(r"Iris Pro Graphics 6200|Iris Graphics 6100|HD Graphics (5300|5500|6000)", re.I), "intel-broadwell", "Iris/HD Broadwell"),
    (re.compile(r"Iris Graphics 5[45]0|HD Graphics (515|520|530)", re.I), "intel-skylake", "Iris/HD Skylake"),
    (re.compile(r"UHD Graphics 6(10|20|30)", re.I), "intel-coffee", "UHD 630"),
    (re.compile(r"Iris Plus Graphics 6[45]0|HD Graphics (615|620|630)", re.I), "intel-kaby", "Iris/HD Kaby Lake"),
    (re.compile(r"Iris Xe|UHD Graphics 7\d\d", re.I), "trop-recent", "Iris Xe / UHD 7xx"),
    (re.compile(r"GeForce (GT ?[67]\d\d|GTX ?[67]\d\d)", re.I), "kepler", "NVIDIA Kepler"),
    (re.compile(r"GeForce (GTX ?(9\d\d|1[0-9]\d\d)|RTX)", re.I), "nvidia-non-supporte", "NVIDIA Maxwell/Pascal/RTX"),
    (re.compile(r"Radeon (RX ?[45]\d\d|Pro (4[0-9][0-9]|5[0-9][0-9]))", re.I), "amd-polaris", "AMD Polaris"),
    (re.compile(r"Radeon (R[79]|HD ?[78]\d\d\d)", re.I), "amd-gcn", "AMD GCN"),
    (re.compile(r"Radeon RX ?[56]\d\d\d", re.I), "amd-rdna", "AMD RDNA"),
]

# Table de décision PC -> cible Mac la plus proche.
# (génération CPU, famille GPU) -> modèle du catalogue.
# Repli par génération seule dans AUTO_FALLBACK si le GPU est inconnu.
AUTO_TARGETS = {
    ("ivy-bridge", "intel-ivb"): "MacBookPro9,2",       # prouvée (hao)
    ("ivy-bridge", "kepler"): "MacBookPro9,1",
    ("haswell", "intel-haswell"): "MacBookPro11,1",
    ("haswell", "kepler"): "MacBookPro11,3",
    ("broadwell", "intel-broadwell"): "MacBookPro12,1",
    ("skylake", "intel-skylake"): "MacBookPro13,1",
    ("skylake", "amd-polaris"): "MacBookPro13,3",
    ("skylake", "amd-gcn"): "iMac17,1",
    ("kaby-lake", "intel-kaby"): "MacBookPro14,1",
    ("kaby-lake", "amd-polaris"): "MacBookPro14,3",
    ("coffee-lake", "intel-coffee"): "iMac19,1",
    ("coffee-lake", "amd-polaris"): "iMac19,1",
}
AUTO_FALLBACK = {
    "ivy-bridge": "MacBookPro9,2",
    "haswell": "MacBookPro11,1",
    "broadwell": "MacBookPro12,1",
    "skylake": "MacBookPro13,1",
    "kaby-lake": "MacBookPro14,1",
    "coffee-lake": "iMac19,1",
}
BLOCKED_CPU = {
    "sandy-bridge": "CPU Sandy Bridge / GPU non-Metal : hors périmètre "
                    "Golden Gate (Metal requis).",
    "trop-recent": "CPU Intel 10e génération ou plus récent : aucune cible "
                   "du catalogue (les Mac Intel récents sont T2, bloqués).",
}
BLOCKED_GPU = {
    "non-metal": "GPU Intel HD 2000/3000 non-Metal : Golden Gate exige Metal.",
    "trop-recent": "GPU Iris Xe / UHD 7xx : aucun driver Intel dans la "
                   "route Tahoe -> Golden Gate.",
    "nvidia-non-supporte": "GPU NVIDIA Maxwell/Pascal/RTX : pas de driver "
                           "macOS moderne (seul Kepler survit via Tahoe).",
    "amd-rdna": "GPU AMD RDNA : pas de cible au catalogue actuel.",
}


def cpu_generation(cpu_name: str) -> str | None:
    for pattern, family in CPU_GENERATIONS:
        if pattern.search(cpu_name or ""):
            return family
    return None


def gpu_family(gpus: list[str]) -> tuple[str | None, str]:
    """Première famille GPU reconnue, dGPU AMD/NVIDIA prioritaire sur
    l'iGPU quand les deux sont présents (c'est elle qui décide des
    kexts graphiques)."""
    found = []
    for gpu in gpus or []:
        for pattern, family, label in GPU_FAMILIES:
            if pattern.search(gpu):
                found.append((family, label))
                break
    for family, label in found:
        if family in ("amd-polaris", "amd-gcn", "kepler",
                      "nvidia-non-supporte", "amd-rdna"):
            return family, label
    return found[0] if found else (None, "")


@dataclass
class Proposal:
    entry: dict | None
    kind: str  # exact | proche | manuel | bloque | aucune
    warning: str = ""
    justification: str = ""

    @property
    def blocked(self) -> bool:
        return self.kind == "bloque"

    def decision_line(self) -> str:
        if self.entry:
            return (f"Cible décidée : {self.entry['model']} — "
                    f"{self.entry['name']} [{self.entry['status']}]")
        return "Cible décidée : aucune (hardware non supporté)"


def decide_target(hw: Hardware, catalog: dict,
                  override: str | None = None) -> Proposal:
    """Décision automatique par défaut ; override = modèle forcé."""
    models = catalog["models"]
    if override:
        entry = find_model(catalog, override)
        if entry is None:
            return Proposal(None, "aucune",
                            f"Modèle {override} absent du catalogue (--list-models).",
                            f"Override manuel {override} : introuvable.")
        warn = "" if entry["status"] == "proven" else (
            f"Cible {entry['status']} : boot macOS 27 non prouvé"
            + (f" ({entry.get('note', 'bloqué')})" if entry["status"] == "blocked" else "")
            + ".")
        return Proposal(entry, "manuel", warn,
                        f"Modèle forcé manuellement ({override}) : "
                        "décision automatique remplacée, à tes risques.")
    if hw.is_mac:
        for entry in models:
            if entry["model"] == hw.smbios_model:
                if entry["status"] == "blocked":
                    return Proposal(
                        entry, "bloque",
                        f"{entry['model']} est hors périmètre actuel "
                        f"({entry.get('note', 'bloqué')}). Aucune génération "
                        "automatique ; override manuel possible en "
                        "connaissance de cause (--model).",
                        f"SMBIOS = {hw.smbios_model} (vrai Mac), mais "
                        "modèle bloqué au catalogue.")
                warn = "" if entry["status"] == "proven" else (
                    f"{entry['model']} est au catalogue en statut untested : "
                    "l'EFI se génère, le boot macOS 27 n'est pas prouvé sur ce modèle.")
                return Proposal(entry, "exact", warn,
                                f"SMBIOS = {hw.smbios_model} (vrai Mac) "
                                f"→ cible {entry['model']}.")
        return Proposal(None, "bloque",
                        f"Modèle Mac {hw.smbios_model} absent du catalogue : "
                        "aucune cible automatique. Override manuel (--model) "
                        "si tu sais ce que tu fais.",
                        f"SMBIOS = {hw.smbios_model}, hors catalogue.")
    # PC / hackintosh : décision par génération CPU + famille GPU.
    family = cpu_generation(hw.cpu)
    gpu_fam, gpu_label = gpu_family(hw.gpus)
    if family in BLOCKED_CPU:
        return Proposal(None, "bloque", BLOCKED_CPU[family],
                        f"CPU {CPU_LABELS.get(family, family)} → non supporté.")
    if gpu_fam in BLOCKED_GPU:
        return Proposal(None, "bloque", BLOCKED_GPU[gpu_fam],
                        f"GPU {gpu_label} → non supporté.")
    if family is None:
        if re.search(r"AMD|Ryzen", hw.cpu or "", re.I):
            return Proposal(None, "bloque",
                            "CPU AMD : aucune cible du catalogue (route "
                            "Intel uniquement).",
                            "CPU AMD → non supporté.")
        return Proposal(None, "bloque",
                        "CPU non reconnu : impossible de décider seul. "
                        "Override manuel (--model) si tu sais ce que tu fais.",
                        f"CPU « {hw.cpu or 'inconnu'} » non reconnu.")
    model = AUTO_TARGETS.get((family, gpu_fam)) or AUTO_FALLBACK.get(family)
    entry = find_model(catalog, model) if model else None
    if entry is None:
        return Proposal(None, "bloque",
                        f"Aucune cible catalogue pour {family}/{gpu_fam}.",
                        f"CPU {CPU_LABELS[family]} → aucune cible.")
    gpu_part = f" + {gpu_label}" if gpu_label else " (GPU non reconnu, repli génération)"
    return Proposal(
        entry, "proche",
        "Ce n'est pas un Mac : rien ne prouve qu'un PC quelconque bootera "
        "macOS 27. Cible la plus proche décidée automatiquement, à titre "
        "expérimental uniquement"
        + ("" if entry["status"] == "proven" else
           " ; cible générée untested, boot non prouvé") + ".",
        f"CPU {CPU_LABELS[family]}{gpu_part} → cible {entry['model']}.")


def propose_target(hw: Hardware, catalog: dict) -> Proposal:
    """Compatibilité : décision automatique sans override."""
    return decide_target(hw, catalog)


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


def generate_efi(entry: dict, hw: Hardware, out_dir: Path, log=print,
                 proposal: Proposal | None = None) -> dict:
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
    decision = ""
    if proposal is not None:
        decision = (f"\n{proposal.decision_line()}\n"
                    f"Justification : {proposal.justification}\n")
    (out_dir / "hardware.txt").write_text(
        hw.report() + decision
        + f"Cible : {entry['model']} ({entry['status']})\n",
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


# ------------------------------------------------------- préparation kit

# Les 3 pièces Apple de l'installation complète (golden/inputs.json).
# Windows les télécharge et les vérifie ; la construction de l'image
# APFS finale exige macOS (kmutil, imagerie APFS, cryptex) et se
# finit sur le Mac via finish-on-mac.command. Jamais l'inverse.
KIT_PIECES = [
    {
        "id": "ipsw_27_0",
        "file": "UniversalMac_27.2.1_26B131_Restore.ipsw",
        "role": "System/Data Golden Gate 27.2.1 + kernel x86_64 + cryptex Rosetta",
        "url": "https://updates.cdn-apple.com/2026FallFCS/"
               "c202a724-db7e-4d56-917b-110aa0226507/"
               "UniversalMac_27.2.1_26B131_Restore.ipsw",
        "sha256": "233e85a09887579d47d0b195e7db72be7f204261059c6946f719acf6b300814f",
        "size": 25595954706,
    },
    {
        "id": "installer",
        "file": "InstallAssistant.pkg",
        "role": "Installeur Tahoe donneur 26.7.3 (25G342) : kexts/boot Intel, WindowServer, Finder",
        "url": "https://swcdn.apple.com/content/downloads/02/21/"
               "142-54128-A_OWMUBNYT6S/xlorkwl2msc8dgn34ayr8dk2jm8xka68z3/"
               "InstallAssistant.pkg",
        "sha256": "3d9551b7a18c1fa2f86e7002a132ec3db34d7915fa842cb1e890480b51be4ef3",
        "size": 18388869343,
    },
    {
        "id": "kdk",
        "file": "Kernel_Debug_Kit_26.7.3_build_25G342.dmg",
        "role": "KDK Tahoe 25G342 : relink des kexts Intel autour du kernel 27 (kmutil, sur Mac)",
        "url": "https://github.com/dortania/KdkSupportPkg/releases/download/"
               "25G342/Kernel_Debug_Kit_26.7.3_build_25G342.dmg",
        "sha256": "219f27c7e039b6ab3426496e0d5852d55a31d00b3d3984d855cba04377c5dba0",
        "size": 1181028172,
    },
]
KIT_MIN_FREE = 200 * 1024 ** 3  # kit + image 80 Gio + workspace, marge comprise


def human_size(size: int | None) -> str:
    if not size:
        return "taille inconnue"
    value = float(size)
    for unit in ("o", "Kio", "Mio", "Gio", "Tio"):
        if value < 1024 or unit == "Tio":
            return f"{value:.1f} {unit}"
        value /= 1024
    return f"{value:.1f} Tio"


def download_resumable(url: str, dest: Path, sha256: str, size: int | None,
                       log=print) -> Path:
    """Télécharge avec reprise (.part + Range), progression, sha256
    obligatoire : mismatch = rejet, jamais d'usage d'une pièce fausse."""
    if dest.is_file() and sha256_file(dest) == sha256:
        log(f"Déjà présent et vérifié : {dest.name}")
        return dest
    dest.parent.mkdir(parents=True, exist_ok=True)
    part = dest.with_suffix(dest.suffix + ".part")
    offset = part.stat().st_size if part.is_file() else 0
    if size and offset > size:
        part.unlink()
        offset = 0
    request = urllib.request.Request(url)
    if offset:
        request.add_header("Range", f"bytes={offset}-")
        log(f"Reprise de {dest.name} à {human_size(offset)}")
    else:
        log(f"Téléchargement : {dest.name} ({human_size(size)})")
    with urllib.request.urlopen(request) as response:
        append = offset > 0 and getattr(response, "status", 200) == 206
        if offset and not append:
            log("Serveur sans reprise : repart de zéro")
            offset = 0
        done = offset
        next_report = done + 256 * 1024 ** 2
        with part.open("ab" if append else "wb") as handle:
            while True:
                chunk = response.read(1024 * 1024)
                if not chunk:
                    break
                handle.write(chunk)
                done += len(chunk)
                if done >= next_report:
                    pct = f" ({done * 100 // size} %)" if size else ""
                    log(f"  {dest.name} : {human_size(done)}{pct}")
                    next_report = done + 256 * 1024 ** 2
    actual = sha256_file(part)
    if actual != sha256:
        part.unlink(missing_ok=True)
        raise RuntimeError(
            f"sha256 incorrect pour {dest.name} (obtenu {actual}), pièce rejetée")
    part.replace(dest)
    log(f"Vérifié sha256 : {dest.name}")
    return dest


def _link_or_copy(src: Path, dest: Path) -> None:
    if dest.exists():
        return
    dest.parent.mkdir(parents=True, exist_ok=True)
    try:
        os.link(src, dest)
    except OSError:
        shutil.copyfile(src, dest)


def fetch_piece(piece: dict, pieces_dir: Path, log=print) -> Path:
    """Cache partagé avec l'EFI : une pièce vérifiée dans le cache est
    réutilisée (lien dur si possible), et inversement."""
    dest = pieces_dir / piece["file"]
    cached = cache_dir() / "pieces" / piece["file"]
    if not dest.is_file() and cached.is_file() \
            and sha256_file(cached) == piece["sha256"]:
        log(f"Cache partagé : {piece['file']}")
        _link_or_copy(cached, dest)
        return dest
    download_resumable(piece["url"], dest, piece["sha256"], piece["size"], log)
    if not cached.is_file():
        try:
            _link_or_copy(dest, cached)
        except OSError:
            pass  # le cache est un confort, pas un prérequis
    return dest


def ipsw_inventory(ipsw: Path, info_dir: Path) -> dict:
    """IPSW = zip : liste les composants et extrait les manifests
    (petits), sans décompresser les ~25 Go. Le reste est pour le Mac."""
    import plistlib
    info_dir.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(ipsw) as archive:
        names = archive.namelist()
        result = {"members": len(names), "manifests": [], "components": []}
        for name in names:
            base = Path(name).name
            if base in ("BuildManifest.plist", "Restore.plist"):
                data = archive.read(name)
                (info_dir / base).write_bytes(data)
                result["manifests"].append(base)
                if base == "BuildManifest.plist":
                    try:
                        manifest = plistlib.loads(data)
                        result["product_version"] = manifest.get("ProductVersion")
                        result["product_build"] = manifest.get("ProductBuildVersion")
                        identities = manifest.get("BuildIdentities") or []
                        result["build_identities"] = len(identities)
                        components = set()
                        for identity in identities:
                            components.update((identity.get("Manifest") or {}).keys())
                        result["components"] = sorted(components)
                    except Exception as exc:  # manifest illisible : consigné
                        result["manifest_error"] = str(exc)
        result["dmg_members"] = [n for n in names if n.lower().endswith((".dmg", ".dmg.aea"))]
    (info_dir / "ipsw-inventory.json").write_text(
        json.dumps(result, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
    return result


def parse_xar_toc(header_and_toc: bytes) -> list[str]:
    """Table des matières d'un .pkg xar (en-tête + TOC zlib XML),
    en stdlib. Retourne les noms de fichiers de premier niveau."""
    import struct
    import xml.etree.ElementTree as element_tree
    import zlib
    if len(header_and_toc) < 28 or header_and_toc[:4] != b"xar!":
        raise ValueError("pas un fichier xar (magic absent)")
    header_size, _version, toc_compressed, _toc_plain, _cksum = struct.unpack(
        ">HHQQI", header_and_toc[4:28])
    toc = zlib.decompress(header_and_toc[header_size:header_size + toc_compressed])
    root = element_tree.fromstring(toc)
    names = []
    for file_el in root.iter("file"):
        name_el = file_el.find("name")
        if name_el is not None and name_el.text:
            names.append(name_el.text)
    return names


def pkg_inventory(pkg: Path, info_dir: Path) -> dict:
    """InstallAssistant.pkg = xar : liste le contenu depuis la TOC,
    sans extraire les ~18 Go. L'extraction utile se fait sur le Mac."""
    info_dir.mkdir(parents=True, exist_ok=True)
    with pkg.open("rb") as handle:
        head = handle.read(28)
        import struct
        if len(head) < 28 or head[:4] != b"xar!":
            raise ValueError("InstallAssistant.pkg : en-tête xar introuvable")
        header_size, _v, toc_compressed, _p, _c = struct.unpack(">HHQQI", head[4:28])
        handle.seek(0)
        blob = handle.read(header_size + toc_compressed)
    names = parse_xar_toc(blob)
    result = {"format": "xar", "entries": names}
    (info_dir / "pkg-inventory.json").write_text(
        json.dumps(result, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
    return result


def finish_script(entry: dict) -> str:
    """Script de finition Mac : vérifie, construit, guide la
    restauration. Aucun effacement sans confirmation tapée."""
    checks = "\n".join(
        f'check "{p["file"]}" "{p["sha256"]}"' for p in KIT_PIECES)
    return f"""#!/bin/bash
# PTech — finition sur Mac de l'installation Golden Gate préparée sous Windows.
# Windows a téléchargé et vérifié les pièces + généré l'EFI.
# Ici : construction de l'image hao (kmutil/APFS, macOS requis),
# puis restauration guidée. Aucun disque n'est effacé sans que tu
# tapes explicitement son identifiant et le mot EFFACER.
set -euo pipefail
cd "$(dirname "$0")"
KIT="$(pwd)"
MODEL="{entry['model']}"

check() {{
  local file="pieces/$1" expected="$2"
  [ -f "$file" ] || {{ echo "PIÈCE MANQUANTE : $file"; exit 1; }}
  local actual
  actual="$(shasum -a 256 "$file" | cut -d' ' -f1)"
  [ "$actual" = "$expected" ] || {{ echo "SHA256 INCORRECT : $file"; exit 1; }}
  echo "OK sha256 : $1"
}}
{checks}

command -v python3.14 >/dev/null || {{
  echo "python3.14 requis (brew install python@3.14)"; exit 1; }}
command -v git >/dev/null || {{ echo "git requis (xcode-select --install)"; exit 1; }}

if [ ! -d hao/.git ]; then
  git clone https://github.com/lythka/hao.git hao
fi
git -C hao fetch --quiet origin {HAO_PIN} || true
git -C hao checkout --quiet {HAO_PIN}
echo "hao épinglé : {HAO_PIN}"

echo
echo "Plan de construction pour $MODEL :"
(cd hao && python3.14 -I release/patches.py plan \\
  release/profiles/golden-gate-26B131.json \\
  "$KIT/target.json" 26B131/25G342 \\
  --locks release/inputs/golden/26B131:release/inputs/25G342:release/inputs/common)

echo
echo "Construction de l'image (long, ~80 Gio, workspace ~160 Gio)…"
echo "Les pièces préparées sont dans $KIT/pieces — place-les selon"
echo "les rows release/inputs/ de hao si le builder les réclame."
(cd hao && python3.14 -I tools/hao/hao build-image "$KIT/image" --model "$MODEL")

echo
echo "Image construite : $KIT/image"
echo "Disques présents :"
diskutil list
echo
echo "Restauration : choisis la partition cible (250 Go dédiée au test,"
echo "jamais le disque système qui marche). Tape son identifiant"
echo "(ex. disk4s2), ou Entrée pour t'arrêter ici sans rien effacer."
read -r TARGET_DISK
[ -n "$TARGET_DISK" ] || {{ echo "Arrêt avant restauration, rien effacé."; exit 0; }}
diskutil info "$TARGET_DISK" || {{ echo "Identifiant inconnu : $TARGET_DISK"; exit 1; }}
echo "Tu vas restaurer Golden Gate sur $TARGET_DISK. Son contenu sera effacé."
echo "Tape exactement : EFFACER $TARGET_DISK"
read -r CONFIRM
[ "$CONFIRM" = "EFFACER $TARGET_DISK" ] || {{ echo "Confirmation absente, rien effacé."; exit 1; }}
echo "Confirmation reçue. Restaure l'image avec l'outil hao/asr sur"
echo "$TARGET_DISK, pose l'EFI de $KIT/efi/esp sur la partition EFI du"
echo "disque externe, puis redémarre en choisissant ce disque dans le"
echo "picker OpenCore (touche Option au démarrage)."
"""


def lisez_moi(entry: dict) -> str:
    return f"""PTech — kit d'installation Golden Gate pour {entry['model']} [{entry['status']}]

Ce que Windows a préparé (90 % du travail) :
- pieces/ : les 3 pièces Apple téléchargées et vérifiées sha256
  (IPSW 27.2.1, InstallAssistant Tahoe, KDK Tahoe)
- efi/ : l'EFI OpenCore {OPENCORE_VERSION} adaptée au modèle
- target.json, hardware.txt, kit-manifest.json
- ipsw-info/ et pkg-info/ : inventaires des contenus

Ce qui reste sur le Mac, et pourquoi :
La construction de l'image finale exige des outils macOS
(kmutil pour relinker les kexts, imagerie APFS, cryptex signés).
Windows ne peut pas la faire, et ce kit ne prétend pas le contraire.

Sur le Mac :
1. Copie ce dossier entier sur le Mac (disque externe, réseau…).
2. Ouvre un Terminal et lance :  bash finish-on-mac.command
3. Le script revérifie les hash, clone hao au pin exact, construit
   l'image, puis te guide pour la restauration.
4. Aucun disque n'est effacé sans que tu tapes son identifiant
   et le mot EFFACER. Vérifie avec diskutil list avant de confirmer.

Rappels honnêtes :
- Seule cible prouvée : MacBookPro9,2. Statut de celle-ci : {entry['status']}.
- Pas de mise à jour macOS normale ensuite : chaque build 27.x
  demandera une nouvelle image préparée.
- Garde un système qui marche à côté (disque externe de test).
"""


def prepare_plan(entry: dict, out_dir: Path) -> dict:
    total = sum(p["size"] or 0 for p in KIT_PIECES)
    probe = out_dir
    while not probe.exists() and probe.parent != probe:
        probe = probe.parent
    free = shutil.disk_usage(probe).free
    return {
        "model": entry["model"],
        "status": entry["status"],
        "out_dir": str(out_dir),
        "pieces": [
            {"id": p["id"], "file": p["file"], "role": p["role"],
             "url": p["url"], "size": p["size"], "sha256": p["sha256"]}
            for p in KIT_PIECES
        ],
        "download_total": total,
        "free_space": free,
        "min_free_recommended": KIT_MIN_FREE,
        "space_warning": free < KIT_MIN_FREE,
        "mac_steps": [
            "revérifier les sha256 des pièces",
            f"cloner hao au pin {HAO_PIN}",
            "construire l'image hao (kmutil/APFS, macOS requis)",
            "restaurer sur la partition cible après confirmation tapée",
            "poser l'EFI et booter via le picker OpenCore",
        ],
    }


def print_plan(plan: dict, log=print) -> None:
    log(f"Kit d'installation complète pour {plan['model']} [{plan['status']}]")
    log(f"Dossier de sortie : {plan['out_dir']}")
    for piece in plan["pieces"]:
        log(f"  {piece['file']} ({human_size(piece['size'])})")
        log(f"    {piece['role']}")
        log(f"    {piece['url']}")
        log(f"    sha256 {piece['sha256']}")
    log(f"Téléchargement total : {human_size(plan['download_total'])}")
    log(f"Espace libre du dossier : {human_size(plan['free_space'])}")
    if plan["space_warning"]:
        log(f"AVERTISSEMENT : moins de {human_size(KIT_MIN_FREE)} libres. "
            "Le kit complet + l'image (80 Gio) + le workspace de "
            "construction (~160 Gio) risquent de ne pas tenir.")
    log("Ensuite, sur le Mac (finish-on-mac.command) :")
    for step in plan["mac_steps"]:
        log(f"  - {step}")


def prepare_kit(entry: dict, hw: Hardware, out_dir: Path,
                dry_run: bool = False, log=print,
                proposal: Proposal | None = None) -> dict:
    """Windows prépare tout ce qui est possible sans macOS et produit
    un kit prêt à finir en un clic sur Mac. Ne construit jamais
    l'image APFS finale : c'est le travail du Mac."""
    out_dir = out_dir.resolve()
    plan = prepare_plan(entry, out_dir)
    print_plan(plan, log)
    if dry_run:
        log("(dry-run : aucun téléchargement, aucune génération)")
        return {"dry_run": True, "plan": plan}
    out_dir.mkdir(parents=True, exist_ok=True)
    pieces_dir = out_dir / "pieces"
    pieces_dir.mkdir(exist_ok=True)
    fetched = []
    for piece in KIT_PIECES:
        path = fetch_piece(piece, pieces_dir, log)
        fetched.append({**piece, "path": str(path),
                        "verified": sha256_file(path) == piece["sha256"]})
    # Extraction faisable sous Windows : inventaires, pas les 45 Go.
    ipsw_info = ipsw_inventory(pieces_dir / KIT_PIECES[0]["file"],
                               out_dir / "ipsw-info")
    log(f"IPSW : {ipsw_info['members']} membres, "
        f"build {ipsw_info.get('product_build')}, "
        f"{len(ipsw_info['components'])} composants au manifest")
    pkg_info = pkg_inventory(pieces_dir / KIT_PIECES[1]["file"],
                             out_dir / "pkg-info")
    log(f"InstallAssistant.pkg (xar) : {len(pkg_info['entries'])} entrées listées")
    log("KDK : hash vérifié seulement, ouverture du dmg sur le Mac.")
    # EFI du modèle, target et hardware à la racine du kit.
    efi = generate_efi(entry, hw, out_dir / "efi", log=log, proposal=proposal)
    shutil.copyfile(out_dir / "efi" / "target.json", out_dir / "target.json")
    shutil.copyfile(out_dir / "efi" / "hardware.txt", out_dir / "hardware.txt")
    script = out_dir / "finish-on-mac.command"
    script.write_text(finish_script(entry), encoding="utf-8", newline="\n")
    script.chmod(0o755)
    (out_dir / "LISEZ-MOI.txt").write_text(lisez_moi(entry), encoding="utf-8")
    manifest = {
        "format": 1,
        "app": f"{APP_NAME} {VERSION}",
        "model": entry["model"],
        "status": entry["status"],
        "decision": {
            "kind": proposal.kind if proposal else "inconnue",
            "justification": proposal.justification if proposal else "",
        },
        "pieces": [
            {"id": p["id"], "file": f"pieces/{p['file']}", "size": p["size"],
             "sha256": p["sha256"], "verified": p["verified"], "role": p["role"]}
            for p in fetched
        ],
        "ipsw_inventory": {k: ipsw_info.get(k) for k in
                           ("members", "product_version", "product_build",
                            "build_identities", "components")},
        "pkg_entries": pkg_info["entries"],
        "efi": {"dir": "efi/esp", "zip": "efi/boot-efi.zip",
                "zip_sha256": efi["zip_sha256"]},
        "pins": {"hao": HAO_PIN, "opencore": OPENCORE_VERSION,
                 "oclp_revision": OCLP_REVISION},
        "mac_steps": plan["mac_steps"],
        "windows_done": [
            "téléchargement et vérification sha256 des 3 pièces",
            "inventaires IPSW (zip) et InstallAssistant.pkg (xar)",
            "EFI OpenCore générée pour le modèle",
            "script de finition Mac avec garde-fous disque",
        ],
        "mac_only": "construction de l'image APFS (kmutil, cryptex) : "
                    "impossible sous Windows, finish-on-mac.command s'en charge",
    }
    (out_dir / "kit-manifest.json").write_text(
        json.dumps(manifest, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
    log(f"Kit prêt : {out_dir}")
    log("Copie ce dossier sur le Mac et lance finish-on-mac.command.")
    return manifest


# ---------------------------------------------------------------------- GUI
#
# Écran principal : hardware détecté + cible DÉCIDÉE automatiquement
# + justification + statut, boutons d'action. La sélection manuelle
# d'un modèle est reléguée dans "Avancé : forcer un autre modèle",
# repliée par défaut : ce n'est jamais l'étape par défaut.

def run_gui(catalog: dict) -> int:
    import tkinter as tk
    from tkinter import filedialog, messagebox, ttk

    root = tk.Tk()
    root.title(f"{APP_NAME} {VERSION}")
    root.geometry("640x620")
    hw = detect_hardware()
    state = {"proposal": decide_target(hw, catalog)}

    tk.Label(root, text=APP_NAME, font=("Segoe UI", 16, "bold")).pack(pady=8)
    decision_box = tk.Text(root, height=11, wrap="word")
    decision_box.pack(fill="x", padx=12)

    def refresh() -> None:
        proposal = state["proposal"]
        text = hw.report() + "\n" + proposal.decision_line() + "\n"
        if proposal.justification:
            text += f"Justification : {proposal.justification}\n"
        if proposal.warning:
            text += f"Attention : {proposal.warning}\n"
        if proposal.blocked:
            text += ("\nHardware non supporté : les boutons sont "
                     "désactivés. L'override avancé ci-dessous reste "
                     "possible en connaissance de cause.\n")
        decision_box.configure(state="normal")
        decision_box.delete("1.0", "end")
        decision_box.insert("1.0", text)
        decision_box.configure(state="disabled")
        usable = proposal.entry is not None and not proposal.blocked
        for button in action_buttons:
            button.configure(state="normal" if usable else "disabled")

    out_var = tk.StringVar(value=str(Path.home() / "PTech-EFI"))
    frame = tk.Frame(root)
    frame.pack(fill="x", padx=12, pady=10)
    tk.Label(frame, text="Dossier de sortie :").pack(side="left")
    tk.Entry(frame, textvariable=out_var, width=44).pack(side="left", padx=6)
    tk.Button(frame, text="Parcourir…",
              command=lambda: out_var.set(
                  filedialog.askdirectory() or out_var.get())).pack(side="left")

    log_box = tk.Text(root, height=9, wrap="word")
    log_box.pack(fill="both", expand=True, padx=12, pady=6)

    def log(message: str) -> None:
        log_box.insert("end", str(message) + "\n")
        log_box.see("end")
        root.update_idletasks()

    def current_entry() -> dict | None:
        proposal = state["proposal"]
        entry = proposal.entry
        if entry is None or proposal.blocked:
            messagebox.showerror(APP_NAME, proposal.warning or
                                 "Aucune cible utilisable.")
            return None
        if entry["status"] == "blocked" and not messagebox.askyesno(
                APP_NAME,
                f"{entry['model']} est hors périmètre ({entry.get('note', 'bloqué')}).\n"
                "Continuer quand même, en connaissance de cause ?"):
            return None
        return entry

    def on_generate() -> None:
        entry = current_entry()
        if entry is None:
            return
        try:
            generate_efi(entry, hw, Path(out_var.get()), log=log,
                         proposal=state["proposal"])
            messagebox.showinfo(APP_NAME, "EFI de base générée.\n"
                                "Rappel : ce n'est pas macOS 27 installé, "
                                "et seule la cible MacBookPro9,2 est prouvée.")
        except Exception as exc:  # affiché à l'utilisateur, jamais avalé
            log(f"ERREUR : {exc}")
            messagebox.showerror(APP_NAME, str(exc))

    def on_prepare() -> None:
        entry = current_entry()
        if entry is None:
            return
        try:
            prepare_kit(entry, hw, Path(out_var.get()), log=log,
                        proposal=state["proposal"])
            messagebox.showinfo(
                APP_NAME,
                "Kit d'installation préparé : pièces vérifiées + EFI.\n"
                "Copie le dossier sur le Mac et lance finish-on-mac.command "
                "pour construire l'image (macOS requis pour cette étape).")
        except Exception as exc:
            log(f"ERREUR : {exc}")
            messagebox.showerror(APP_NAME, str(exc))

    buttons = tk.Frame(root)
    buttons.pack(pady=8)
    action_buttons = [
        tk.Button(buttons, text="Créer l'EFI", command=on_generate,
                  font=("Segoe UI", 12, "bold")),
        tk.Button(buttons, text="Préparer l'installation complète",
                  command=on_prepare, font=("Segoe UI", 12, "bold")),
    ]
    for button in action_buttons:
        button.pack(side="left", padx=6)

    # --- Avancé : override manuel, replié par défaut -----------------
    advanced = tk.Frame(root)
    labels = [f"{e['model']} — {e['name']} [{e['status']}]"
              for e in catalog["models"]]
    combo = ttk.Combobox(advanced, values=labels, state="readonly", width=72)
    if state["proposal"].entry:
        combo.current(catalog["models"].index(state["proposal"].entry))
    combo.pack(padx=12, fill="x", pady=4)
    adv_buttons = tk.Frame(advanced)
    adv_buttons.pack(pady=4)

    def on_force() -> None:
        entry = catalog["models"][combo.current()]
        state["proposal"] = decide_target(hw, catalog, override=entry["model"])
        refresh()
        log(f"Override manuel : cible forcée {entry['model']}.")

    def on_auto() -> None:
        state["proposal"] = decide_target(hw, catalog)
        refresh()
        log("Retour à la décision automatique.")

    tk.Button(adv_buttons, text="Forcer ce modèle",
              command=on_force).pack(side="left", padx=6)
    tk.Button(adv_buttons, text="Revenir à la décision automatique",
              command=on_auto).pack(side="left", padx=6)

    def toggle_advanced() -> None:
        if advanced.winfo_ismapped():
            advanced.pack_forget()
            toggle.configure(text="Avancé : forcer un autre modèle ▸")
        else:
            advanced.pack(fill="x", padx=12, pady=4)
            toggle.configure(text="Avancé : forcer un autre modèle ▾")

    toggle = tk.Button(root, text="Avancé : forcer un autre modèle ▸",
                       command=toggle_advanced)
    toggle.pack(pady=6)

    refresh()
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
        description="Détecte le hardware, décide seul de la cible Mac, "
                    "crée l'EFI de base Golden Gate.")
    parser.add_argument("--detect", action="store_true",
                        help="hardware détecté + cible décidée automatiquement, sans génération")
    parser.add_argument("--model",
                        help="AVANCÉ : forcer un modèle du catalogue "
                             "(override de la décision automatique)")
    parser.add_argument("--out", type=Path, help="dossier de sortie de l'EFI")
    parser.add_argument("--dry-run", action="store_true",
                        help="tout sauf téléchargement et génération")
    parser.add_argument("--prepare", action="store_true",
                        help="prépare le kit d'installation complète (3 pièces "
                             "Apple vérifiées + EFI + script de finition Mac)")
    parser.add_argument("--list-models", action="store_true",
                        help="liste les modèles du catalogue")
    parser.add_argument("--version", action="version", version=f"{APP_NAME} {VERSION}")
    args = parser.parse_args(argv)

    catalog = load_catalog()
    if args.list_models:
        for entry in catalog["models"]:
            print(f"{entry['model']:<16} {entry['status']:<9} {entry['name']}")
        return 0

    if not (args.detect or args.model or args.dry_run or args.prepare or args.out):
        return run_gui(catalog)

    hw = detect_hardware()
    print(hw.report(), end="")
    # Sans --model : décision automatique. Avec : override explicite.
    proposal = decide_target(hw, catalog, override=args.model)
    entry = proposal.entry
    print(proposal.decision_line())
    if proposal.justification:
        print(f"Justification : {proposal.justification}")
    if proposal.warning:
        print(f"Attention : {proposal.warning}")
    if proposal.blocked or entry is None:
        print("Aucune génération automatique pour ce hardware. "
              "Override avancé possible : --model <modèle> (--list-models).",
              file=sys.stderr)
        return 2
    if args.prepare:
        out_dir = args.out or Path.cwd() / "PTech-kit"
        try:
            prepare_kit(entry, hw, out_dir, dry_run=args.dry_run, proposal=proposal)
        except Exception as exc:
            print(f"ERREUR : {exc}", file=sys.stderr)
            return 1
        return 0
    if args.detect or args.dry_run:
        print("(dry-run : aucune génération)" if args.dry_run else "(détection seule)")
        return 0
    out_dir = args.out or Path.cwd() / "PTech-EFI"
    try:
        generate_efi(entry, hw, out_dir, proposal=proposal)
    except Exception as exc:
        print(f"ERREUR : {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
