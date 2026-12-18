#!/usr/bin/env python3
"""PTech EFI Creator — crée l'EFI de base Golden Gate (macOS 27).

Windows (.exe) et Linux (binaire/AppImage) : même code, détection
hardware native par OS (WMI/PowerShell sous Windows, /proc + sysfs
PCI/DMI sous Linux, lspci/lsusb/dmidecode en enrichissement optionnel).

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

Usage (Windows .exe, Linux ./PTech-EFI-Creator ou AppImage) :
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
  Versions macOS : --macos 13.7|14.8|15.7|26.7|27.2.1,
  --download-basesystem (macrecovery, depuis Apple), --list-macos
  Kexts : choisis AUTOMATIQUEMENT selon le hardware détecté
  (audio/réseau/GPU) et --macos ; --no-kexts pour couper,
  --disable-kext NOM (répétable, avancé) pour en retirer un.
  --kexts/--wifi/--injector gpu restent acceptés (forçage).
  Drivers UEFI + ACPI/SSDT : décidés AUTOMATIQUEMENT aussi ;
  --no-drivers/--disable-driver NOM, --no-acpi/--disable-ssdt NOM.
  Options EFI : --verbose, --debug, --hide-verbose,
  --show-picker/--no-picker, --picker-timeout N, --sip NIVEAU,
  --secure-boot-model MODELE, --scan-policy all|internal|external
"""
from __future__ import annotations

import argparse
import fnmatch
import hashlib
import json
import os
import platform
import re
import shutil
import subprocess
import sys
import tempfile
import urllib.error
import urllib.parse
import urllib.request
import zipfile
from dataclasses import asdict, dataclass, field
from pathlib import Path

APP_NAME = "PTech EFI Creator"
VERSION = "1.0.0"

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

# ------------------------------------------------------------- options EFI

SIP_VALUES = {
    "unchanged": None,
    "enabled": 0x000,
    "partial": 0x803,    # kexts non signés + FS non restreint + root non authentifié
    "disabled": 0xFFF,
}
# Masques OpenCore ScanPolicy : systèmes de fichiers utiles + familles
# de périphériques. 0 = tout scanner (défaut OpenCore).
_SCAN_FS = 0x100 | 0x200 | 0x400          # APFS + HFS + ESP
_SCAN_INTERNAL = 0x10000 | 0x20000 | 0x40000 | 0x80000 | 0x100000
_SCAN_EXTERNAL = 0x200000 | 0x400000 | 0x800000 | 0x1000000
SCAN_POLICIES = {
    "all": 0,
    "internal": _SCAN_FS | _SCAN_INTERNAL,
    "external": _SCAN_FS | _SCAN_EXTERNAL,
}


@dataclass
class EfiOptions:
    """Options appliquées en post-traitement au config.plist généré.

    None = ne pas toucher au réglage du builder (défaut sûr pour SIP,
    SecureBootModel, picker…). La décision automatique de cible
    n'est jamais affectée par ces options.
    """
    verbose: bool | None = None
    debug: bool | None = None
    hide_verbose: bool = False
    show_picker: bool | None = None
    picker_timeout: int | None = None
    sip: str = "unchanged"
    secure_boot_model: str | None = None
    scan_policy: str = "all"

    def validate(self) -> "EfiOptions":
        if self.sip not in SIP_VALUES:
            raise ValueError(f"SIP inconnu : {self.sip} (choix : {', '.join(SIP_VALUES)})")
        if self.scan_policy not in SCAN_POLICIES:
            raise ValueError(
                f"ScanPolicy inconnue : {self.scan_policy} "
                f"(choix : {', '.join(SCAN_POLICIES)})")
        if self.picker_timeout is not None and not 0 <= self.picker_timeout <= 600:
            raise ValueError("Timeout picker hors limites (0 à 600 secondes)")
        return self

    def to_dict(self) -> dict:
        return asdict(self)


# ------------------------------------------------- stubs builder (Windows)
#
# Cause de l'échec build-efi.py sous Windows : le builder hao importe
# la source OCLP, dont la chaîne de détection hôte est macOS-only :
#   build-efi.py -> opencore_legacy_patcher.constants
#     -> detections.device_probe -> detections.ioreg
#     -> import objc / CoreFoundation / Foundation / PyObjCTools
#   + py_sip_xnu (detections.sip) et packaging (constants).
# Cette détection hôte est inutilisée ici (le modèle vient du profil
# cible), donc des stubs "magiques" suffisent : tout attribut ou
# appel retourne un dummy. Même correctif que la CI ubuntu.

MAGIC_STUB = '''# Stub magique PTech : remplace un module macOS-only sous Windows.
# La detection hote OCLP (objc/CoreFoundation/Foundation/PyObjCTools,
# py_sip_xnu) est inutilisee par le builder EFI : le modele vient du
# profil cible. Tout attribut/appel retourne un dummy inoffensif.
class _Dummy:
    def __call__(self, *args, **kwargs):
        return _Dummy()
    def __getattr__(self, name):
        return _Dummy()
    def __iter__(self):
        return iter(())
    def __bool__(self):
        return False

def __getattr__(name):
    return _Dummy()
'''

PACKAGING_VERSION_STUB = '''# Fallback minimal packaging.version (parse/compare simples).
# Suffisant pour les comparaisons de versions d'OCLP quand le vrai
# paquet packaging est absent de l'environnement du builder.
import re

class InvalidVersion(ValueError):
    pass

def _key(text):
    parts = re.split(r"[.+!_-]", str(text).strip().lstrip("vV"))
    key = []
    for part in parts:
        if part == "":
            continue
        key.append((0, int(part), "") if part.isdigit() else (1, 0, part.lower()))
    if not key:
        raise InvalidVersion(str(text))
    return key

class Version:
    def __init__(self, text):
        self._text = str(text)
        self._key = _key(text)
    @property
    def release(self):
        return tuple(item[1] for item in self._key if item[0] == 0)
    def _cmp(self, other):
        if not isinstance(other, Version):
            return NotImplemented
        size = max(len(self._key), len(other._key))
        pad = (0, 0, "")
        mine = self._key + [pad] * (size - len(self._key))
        theirs = other._key + [pad] * (size - len(other._key))
        return (mine > theirs) - (mine < theirs)
    def __eq__(self, other):
        result = self._cmp(other)
        return result if result is NotImplemented else result == 0
    def __lt__(self, other):
        result = self._cmp(other)
        return result if result is NotImplemented else result < 0
    def __le__(self, other):
        result = self._cmp(other)
        return result if result is NotImplemented else result <= 0
    def __gt__(self, other):
        result = self._cmp(other)
        return result if result is NotImplemented else result > 0
    def __ge__(self, other):
        result = self._cmp(other)
        return result if result is NotImplemented else result >= 0
    def __hash__(self):
        return hash(tuple(self._key))
    def __str__(self):
        return self._text
    __repr__ = __str__

def parse(text):
    return Version(text)
'''

STUB_MODULES = ("objc", "CoreFoundation", "Foundation", "py_sip_xnu")
# curses est absent de Python Windows (erreur reelle 2026-12-18 :
# datasets/os_data.py -> from curses.ascii import isdigit)


def ensure_builder_stubs(base: Path | None = None,
                         force_packaging: bool = False) -> Path:
    """Génère le dossier stubs dans le cache et retourne son chemin.

    À placer en tête de sys.path / PYTHONPATH du sous-processus
    builder. Le fallback packaging n'est écrit que si le vrai paquet
    est absent (jamais d'ombre portée sur un packaging installé),
    sauf force_packaging (tests).
    """
    import importlib.util
    stubs = (base or cache_dir()) / "builder-stubs"
    (stubs / "PyObjCTools").mkdir(parents=True, exist_ok=True)
    for module in STUB_MODULES:
        (stubs / f"{module}.py").write_text(MAGIC_STUB, encoding="utf-8")
    (stubs / "PyObjCTools" / "__init__.py").write_text(MAGIC_STUB, encoding="utf-8")
    (stubs / "PyObjCTools" / "Conversion.py").write_text(MAGIC_STUB, encoding="utf-8")
    # curses : absent de Python Windows (bug terrain v0.3.0), présent
    # sous Linux. Stub seulement si le vrai module est absent, sinon
    # on retire un éventuel stub périmé qui lui ferait de l'ombre.
    if importlib.util.find_spec("curses") is None:
        (stubs / "curses").mkdir(exist_ok=True)
        (stubs / "curses" / "__init__.py").write_text(MAGIC_STUB, encoding="utf-8")
        (stubs / "curses" / "ascii.py").write_text(
            "def isdigit(c):\n    return str(c).isdigit()\n"
            "def isalpha(c):\n    return str(c).isalpha()\n"
            "def isalnum(c):\n    return str(c).isalnum()\n", encoding="utf-8")
    elif (stubs / "curses").is_dir():
        shutil.rmtree(stubs / "curses", ignore_errors=True)
    if force_packaging or importlib.util.find_spec("packaging") is None:
        package = stubs / "packaging"
        package.mkdir(exist_ok=True)
        (package / "__init__.py").write_text(
            "# Fallback packaging minimal (voir version.py).\n", encoding="utf-8")
        (package / "version.py").write_text(PACKAGING_VERSION_STUB, encoding="utf-8")
    return stubs


def builder_environment(stubs: Path) -> dict:
    """Environnement du sous-processus builder : stubs en tête de
    PYTHONPATH. Le mode isolé -I est proscrit : il ignore PYTHONPATH
    (c'est ce qui cassait la CI ubuntu, et Windows avec)."""
    env = dict(os.environ)
    existing = env.get("PYTHONPATH", "")
    env["PYTHONPATH"] = str(stubs) + (os.pathsep + existing if existing else "")
    return env


def install_builder_stubs() -> Path:
    """Côté --run-builder : stubs du cache + PYTHONPATH hérité en
    tête de sys.path, avant d'exécuter build-efi.py."""
    stubs = ensure_builder_stubs()
    for entry in [str(stubs)] + [
            p for p in os.environ.get("PYTHONPATH", "").split(os.pathsep) if p]:
        if entry not in sys.path:
            sys.path.insert(0, entry)
    return stubs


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
    cpu_cores: int | None = None
    # None = inconnu (détection absente/ancienne), [] = détecté : aucun.
    audio_devices: list[str] | None = None
    network_devices: list[str] | None = None
    # ChassisTypes WMI (8/9/10/14/30/31/32 = portable) et périphériques
    # d'entrée (clavier/souris, PS/2 ou USB) pour drivers/ACPI auto.
    chassis_types: list[int] | None = None
    input_devices: list[str] | None = None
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
            "Audio         : " + (", ".join(self.audio_devices)
                                   if self.audio_devices else
                                   "aucun détecté" if self.audio_devices == []
                                   else "inconnu"),
            "Réseau        : " + (", ".join(self.network_devices)
                                   if self.network_devices else
                                   "aucun détecté" if self.network_devices == []
                                   else "inconnu"),
            "Entrées       : " + (", ".join(self.input_devices)
                                   if self.input_devices else
                                   "aucune détectée" if self.input_devices == []
                                   else "inconnues"),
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
$audio   = Get-CimInstance Win32_SoundDevice | ForEach-Object { $_.Name }
$network = Get-CimInstance Win32_NetworkAdapter |
  Where-Object { $_.PhysicalAdapter } | ForEach-Object { $_.Name }
$chassis = Get-CimInstance Win32_SystemEnclosure | Select-Object -First 1
$keyboards = Get-CimInstance Win32_Keyboard | ForEach-Object { $_.Description }
$mice = Get-CimInstance Win32_PointingDevice | ForEach-Object { $_.Description }
[ordered]@{
  smbios_name    = $product.Name
  smbios_version = $product.Version
  manufacturer   = $system.Manufacturer
  model          = $system.Model
  cpu            = $cpu.Name
  cpu_cores      = $cpu.NumberOfCores
  gpus           = @($gpus)
  motherboard    = ($board.Manufacturer + ' ' + $board.Product).Trim()
  ram_bytes      = [int64]$system.TotalPhysicalMemory
  audio_devices  = @($audio)
  network_devices = @($network)
  chassis_types  = @($chassis.ChassisTypes)
  input_devices  = @($keyboards) + @($mice)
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
    def _names(*keys):
        for key in keys:
            if key in data:
                value = data.get(key) or []
                if isinstance(value, str):
                    value = [value]
                return [str(v).strip() for v in value if v and str(v).strip()]
        return None
    return Hardware(
        available=True,
        smbios_model=smbios,
        manufacturer=(data.get("manufacturer") or "").strip(),
        cpu=(data.get("cpu") or "").strip(),
        gpus=[g.strip() for g in gpus if g and g.strip()],
        motherboard=(data.get("motherboard") or "").strip(),
        ram_gb=(ram / (1024 ** 3)) if ram else None,
        cpu_cores=(int(data["cpu_cores"]) if data.get("cpu_cores") else None),
        audio_devices=_names("audio_devices", "audio"),
        network_devices=_names("network_devices", "network", "networks"),
        chassis_types=([int(c) for c in data["chassis_types"]
                        if str(c).isdigit()]
                       if isinstance(data.get("chassis_types"), list)
                       else [int(data["chassis_types"])]
                       if str(data.get("chassis_types", "")).isdigit()
                       else None),
        input_devices=_names("input_devices", "inputs"),
        raw=data,
    )


# ------------------------------------------------------- détection Linux
#
# Aucune dépendance : /proc/cpuinfo + /proc/meminfo + DMI sysfs
# (/sys/class/dmi/id) + PCI sysfs (/sys/bus/pci/devices, vendor/device/
# class) + /proc/bus/input/devices. lspci/lsusb/dmidecode, s'ils sont
# installés, enrichissent le rapport brut mais ne sont jamais requis
# (le PC Celeron 1000M de Noam peut tourner une distro minimale).
# Les périphériques PCI sont renommés en libellés canoniques que les
# tables de décision connaissent déjà (mêmes noms que WMI) : c'est
# l'ID PCI qui décide, pas le nom marketing de la distro.

# iGPU Intel par device-id -> libellé canonique (familles GPU_FAMILIES).
LINUX_INTEL_IGPU = {
    0x0102: "Intel(R) HD Graphics 2000", 0x0112: "Intel(R) HD Graphics 3000",
    0x0122: "Intel(R) HD Graphics 3000", 0x0106: "Intel(R) HD Graphics 2000",
    0x0116: "Intel(R) HD Graphics 3000", 0x0126: "Intel(R) HD Graphics 3000",
    # Ivy Bridge GT1 : HD 2500 desktop / HD sans numéro mobile
    # (Celeron 1000M = 0x0156, injecteur codeless déjà géré).
    0x0152: "Intel(R) HD Graphics", 0x0156: "Intel(R) HD Graphics",
    0x015A: "Intel(R) HD Graphics",
    0x0162: "Intel(R) HD Graphics 4000", 0x0166: "Intel(R) HD Graphics 4000",
    0x016A: "Intel(R) HD Graphics 4000",
    0x0412: "Intel(R) HD Graphics 4600", 0x0416: "Intel(R) HD Graphics 4600",
    0x0402: "Intel(R) HD Graphics 4200", 0x0406: "Intel(R) HD Graphics 4200",
    0x0A16: "Intel(R) HD Graphics 4400", 0x0A26: "Intel(R) Iris Graphics 5100",
    0x0D26: "Intel(R) Iris Pro Graphics 5200",
    0x1616: "Intel(R) HD Graphics 5500", 0x161E: "Intel(R) HD Graphics 5300",
    0x1626: "Intel(R) Iris Graphics 6100", 0x162B: "Intel(R) Iris Pro Graphics 6200",
    0x1912: "Intel(R) HD Graphics 530", 0x1916: "Intel(R) HD Graphics 520",
    0x1926: "Intel(R) Iris Graphics 540", 0x1927: "Intel(R) Iris Graphics 550",
    0x5912: "Intel(R) HD Graphics 630", 0x5916: "Intel(R) HD Graphics 620",
    0x5926: "Intel(R) Iris Plus Graphics 640",
    0x3E92: "Intel(R) UHD Graphics 630", 0x3E9B: "Intel(R) UHD Graphics 630",
    0x3EA5: "Intel(R) Iris Plus Graphics 655",
    0x9BC5: "Intel(R) UHD Graphics 630", 0x9BC8: "Intel(R) UHD Graphics 630",
    0xA7A0: "Intel(R) Iris Xe Graphics", 0x46A6: "Intel(R) Iris Xe Graphics",
}
PCI_VENDORS = {0x8086: "Intel", 0x10EC: "Realtek", 0x168C: "Atheros",
               0x14E4: "Broadcom", 0x10DE: "NVIDIA", 0x1002: "AMD",
               0x1B21: "ASMedia", 0x1969: "Atheros"}


def _pci_canonical(vendor: int, device: int, pci_class: int) -> str | None:
    """Libellé canonique d'un périphérique PCI, ou None si hors sujet.

    Classes PCI : 0x03xxxx affichage, 0x02xxxx réseau (0200 Ethernet,
    0280 sans-fil), 0x0403 audio HD. Les noms produits sont ceux que
    decide_kexts/gpu_family reconnaissent déjà côté Windows.
    """
    base, sub = (pci_class >> 16) & 0xFF, (pci_class >> 8) & 0xFF
    tag = f"({vendor:04x}:{device:04x})"
    if base == 0x03:  # affichage
        if vendor == 0x8086 and device in LINUX_INTEL_IGPU:
            return f"{LINUX_INTEL_IGPU[device]} {tag}"
        name = PCI_VENDORS.get(vendor, f"PCI {vendor:04x}")
        return f"{name} VGA compatible controller {tag}"
    if base == 0x02:  # réseau
        wireless = sub == 0x80
        if vendor == 0x8086:
            return (f"Intel Wireless {tag}" if wireless
                    else f"Intel Ethernet Connection {tag}")
        if vendor == 0x10EC:
            if wireless:
                return f"Realtek Wireless {tag}"
            model = "RTL8125 2.5GbE" if device in (0x8125, 0x3000) \
                else "RTL8111/8168"
            return f"Realtek {model} Gigabit Ethernet {tag}"
        if vendor in (0x168C, 0x1969):
            return (f"Atheros Wireless {tag}" if wireless
                    else f"Atheros Ethernet {tag}")
        if vendor == 0x14E4:
            return (f"Broadcom 802.11 Wireless {tag}" if wireless
                    else f"Broadcom Gigabit Ethernet {tag}")
        name = PCI_VENDORS.get(vendor, f"PCI {vendor:04x}")
        return f"{name} {'Wireless' if wireless else 'Ethernet'} {tag}"
    if base == 0x04 and sub == 0x03:  # audio HD
        name = PCI_VENDORS.get(vendor, f"PCI {vendor:04x}")
        return f"{name} High Definition Audio {tag}"
    return None


def parse_linux_hardware(cpuinfo: str, meminfo: str, dmi: dict,
                         pci_devices: list[dict],
                         input_devices_text: str = "") -> Hardware:
    """Parse les sources Linux (testable hors machine réelle).

    dmi : {product_name, sys_vendor, board_vendor, board_name,
    chassis_type, ...} lus dans /sys/class/dmi/id.
    pci_devices : [{vendor, device, class}] entiers, depuis sysfs.
    """
    cpu, cores_seen, processors = "", set(), 0
    physical = core = None
    for line in (cpuinfo or "").splitlines():
        key, _, value = line.partition(":")
        key, value = key.strip().lower(), value.strip()
        if key == "model name" and not cpu:
            cpu = value
        elif key == "processor":
            processors += 1
            physical = core = None
        elif key == "physical id":
            physical = value
        elif key == "core id":
            core = value
            if physical is not None:
                cores_seen.add((physical, core))
    ram_gb = None
    match = re.search(r"^MemTotal:\s+(\d+)\s*kB", meminfo or "", re.M)
    if match:
        ram_gb = int(match.group(1)) * 1024 / (1024 ** 3)

    gpus, audio, network = [], [], []
    for dev in pci_devices or []:
        label = _pci_canonical(dev["vendor"], dev["device"], dev["class"])
        if not label:
            continue
        base, sub = (dev["class"] >> 16) & 0xFF, (dev["class"] >> 8) & 0xFF
        if base == 0x03:
            gpus.append(label)
        elif base == 0x02:
            network.append(label)
        elif base == 0x04 and sub == 0x03:
            audio.append(label)

    inputs = []
    for block in re.split(r"\n\s*\n", input_devices_text or ""):
        name = re.search(r'^N: Name="([^"]+)"', block, re.M)
        if not name:
            continue
        label = name.group(1).strip()
        if re.search(r"ps/2|isa0060|i8042", block, re.I) \
                and "ps/2" not in label.lower():
            label += " (PS/2)"
        if re.search(r"keyboard|mouse|touchpad|trackpoint", label, re.I):
            inputs.append(label)

    product = (dmi.get("product_name") or "").strip()
    smbios = product if MAC_MODEL_RE.match(product) else product
    board = " ".join(p for p in ((dmi.get("board_vendor") or "").strip(),
                                 (dmi.get("board_name") or "").strip()) if p)
    chassis = dmi.get("chassis_type")
    return Hardware(
        available=True,
        smbios_model=smbios,
        manufacturer=(dmi.get("sys_vendor") or "").strip(),
        cpu=cpu,
        gpus=gpus,
        motherboard=board,
        ram_gb=ram_gb,
        cpu_cores=len(cores_seen) or processors or None,
        audio_devices=audio,
        network_devices=network,
        # Type châssis SMBIOS : mêmes numéros que WMI ChassisTypes.
        chassis_types=[int(chassis)] if str(chassis or "").strip().isdigit()
                      else None,
        input_devices=inputs,
        raw={"source": "linux /proc + sysfs", "dmi": dmi,
             "pci": [f"{d['vendor']:04x}:{d['device']:04x} "
                     f"class {d['class']:06x}" for d in pci_devices or []]},
    )


def _read_text(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ""


def detect_hardware_linux() -> Hardware:
    dmi_dir = Path("/sys/class/dmi/id")
    dmi = {name: _read_text(dmi_dir / name).strip()
           for name in ("product_name", "product_version", "sys_vendor",
                        "board_vendor", "board_name", "chassis_type",
                        "bios_vendor", "bios_version")}
    pci = []
    for dev_dir in sorted(Path("/sys/bus/pci/devices").glob("*")):
        try:
            pci.append({
                "vendor": int(_read_text(dev_dir / "vendor").strip(), 16),
                "device": int(_read_text(dev_dir / "device").strip(), 16),
                "class": int(_read_text(dev_dir / "class").strip(), 16),
            })
        except (ValueError, OSError):
            continue
    hw = parse_linux_hardware(
        _read_text(Path("/proc/cpuinfo")),
        _read_text(Path("/proc/meminfo")),
        dmi, pci, _read_text(Path("/proc/bus/input/devices")))
    # Enrichissement optionnel, jamais requis : noms marketing lspci,
    # USB (lsusb), DMI complet (dmidecode, souvent root) dans le brut.
    for tool, args in (("lspci", ["-nn"]), ("lsusb", []),
                       ("dmidecode", ["-t", "system", "-t", "baseboard",
                                      "-t", "chassis"])):
        exe = shutil.which(tool)
        if not exe:
            continue
        try:
            proc = subprocess.run([exe, *args], capture_output=True,
                                  text=True, timeout=15)
            if proc.stdout.strip():
                hw.raw[tool] = proc.stdout.strip()[:8000]
        except (OSError, subprocess.TimeoutExpired):
            pass
    if not hw.cpu and not hw.gpus:
        return Hardware(available=False,
                        reason="Linux : /proc/cpuinfo et PCI sysfs illisibles, "
                               "décision automatique impossible "
                               "(override --model).")
    return hw


def detect_hardware() -> Hardware:
    system = platform.system()
    if system == "Linux":
        return detect_hardware_linux()
    if system != "Windows":
        return Hardware(
            available=False,
            reason=f"système {system} : la détection automatique est prévue "
                   "sous Windows (Boot Camp) et Linux (/proc + sysfs) : "
                   "sans hardware détecté, la décision automatique est "
                   "impossible (override --model).",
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
    (re.compile(r"Celeron[^0-9]*1000M", re.I), "ivy-bridge"),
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
    (re.compile(r"Intel\(R\) HD Graphics(?!\s*\d)|HD Graphics(?!\s*\d)", re.I), "intel-hd-ivy", "Intel HD sans numéro (Celeron 1000M)"),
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
    ("ivy-bridge", "intel-hd-ivy"): "MacBookPro9,2",    # Celeron 1000M + injecteur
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
           " ; cible générée untested, boot non prouvé")
        + (" Celeron 1000M détecté : injecteur GPU codeless ajouté "
           "automatiquement, pas de Metal, accélération non garantie."
           if re.search(r"Celeron[^0-9]*1000M", hw.cpu or "", re.I) else "")
        + ".",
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
    if platform.system() == "Windows":
        base = Path(os.environ.get("LOCALAPPDATA") or tempfile.gettempdir())
        path = base / "PTech-EFI-Creator" / "cache"
    else:  # Linux : XDG, ~/.cache par défaut
        base = Path(os.environ.get("XDG_CACHE_HOME")
                    or Path.home() / ".cache")
        path = base / "ptech-efi-creator"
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


def strip_apple_binaries(esp: Path) -> list[str]:
    """Retire les binaires Apple de l'ESP pristine (EFI/APPLE :
    Firmware.scap, boot.efi ; System/CoreServices/boot.efi).
    Jamais redistribués. Retourne les chemins retirés."""
    removed = []
    for relative in (Path("EFI") / "APPLE",):
        target = esp / relative
        if target.is_dir():
            shutil.rmtree(target)
            removed.append(str(relative))
    boot_efi = esp / "System" / "Library" / "CoreServices" / "boot.efi"
    alt_boot = esp / "System" / "CoreServices" / "boot.efi"
    for candidate in (boot_efi, alt_boot):
        if candidate.is_file():
            candidate.unlink()
            removed.append(str(candidate.relative_to(esp)))
    # Élaguer les dossiers System devenus vides.
    for folder in (esp / "System" / "Library" / "CoreServices",
                   esp / "System" / "Library", esp / "System" / "CoreServices",
                   esp / "System"):
        try:
            folder.rmdir()
        except OSError:
            pass
    return removed


def _set_boot_arg(args: list[str], token: str, enabled: bool) -> list[str]:
    args = [a for a in args if a != token]
    if enabled:
        args.append(token)
    return args


def apply_efi_options(esp: Path, options: EfiOptions | None = None) -> dict:
    """Post-traitement du config.plist généré : HideVerbose (exigé
    par OpenCore 1.0.8 sur chaque driver UEFI), boot-args verbose /
    debug, picker, SIP, SecureBootModel, ScanPolicy."""
    import plistlib
    options = (options or EfiOptions()).validate()
    config_path = esp / "EFI" / "OC" / "config.plist"
    if not config_path.is_file():
        raise RuntimeError(f"config.plist introuvable après génération : {config_path}")
    with config_path.open("rb") as handle:
        config = plistlib.load(handle)

    for driver in config.setdefault("UEFI", {}).setdefault("Drivers", []):
        if isinstance(driver, dict):
            driver["HideVerbose"] = bool(options.hide_verbose)

    misc = config.setdefault("Misc", {})
    boot = misc.setdefault("Boot", {})
    if options.show_picker is not None:
        boot["ShowPicker"] = bool(options.show_picker)
    if options.picker_timeout is not None:
        boot["Timeout"] = int(options.picker_timeout)
    if options.debug is not None:
        debug = misc.setdefault("Debug", {})
        debug["AppleDebug"] = bool(options.debug)
        debug["ApplePanic"] = bool(options.debug)
        debug["Target"] = 67 if options.debug else 0
    security = misc.setdefault("Security", {})
    if options.secure_boot_model:
        security["SecureBootModel"] = options.secure_boot_model
    security["ScanPolicy"] = SCAN_POLICIES[options.scan_policy]

    nvram = (config.setdefault("NVRAM", {}).setdefault("Add", {})
             .setdefault("7C436110-AB2A-4BBB-A880-FE41995C9F82", {}))
    args = str(nvram.get("boot-args", "")).split()
    if options.verbose is not None:
        args = _set_boot_arg(args, "-v", bool(options.verbose))
    if options.debug is not None:
        args = _set_boot_arg(args, "debug=0x100", bool(options.debug))
        args = _set_boot_arg(args, "keepsyms=1", bool(options.debug))
    nvram["boot-args"] = " ".join(args)
    sip_value = SIP_VALUES[options.sip]
    if sip_value is not None:
        nvram["csr-active-config"] = sip_value.to_bytes(4, "little")

    with config_path.open("wb") as handle:
        plistlib.dump(config, handle, sort_keys=False)
    return {"config": str(config_path), "options": options.to_dict(),
            "boot_args": nvram["boot-args"]}


def ensure_boot_efi(esp: Path, opencore_zip: Path, log=print) -> None:
    """Garantit EFI/BOOT/BOOTx64.efi (chemin de secours UEFI).

    Le builder hao ne produit que EFI/OC : sans BOOT, le firmware ne
    trouve rien a demarrer sur un disque externe. On extrait le
    BOOTx64.efi de la release OpenCore épinglée.
    """
    boot = esp / "EFI" / "BOOT" / "BOOTx64.efi"
    if boot.is_file():
        return
    with zipfile.ZipFile(opencore_zip) as archive:
        names = [n for n in archive.namelist()
                 if n.endswith("EFI/BOOT/BOOTx64.efi")]
        if not names:
            raise RuntimeError("BOOTx64.efi introuvable dans la release OpenCore")
        boot.parent.mkdir(parents=True, exist_ok=True)
        boot.write_bytes(archive.read(names[0]))
    log("EFI/BOOT/BOOTx64.efi ajoute depuis la release OpenCore")


def generate_efi(entry: dict, hw: Hardware, out_dir: Path, log=print,
                 proposal: Proposal | None = None,
                 options: EfiOptions | None = None,
                 macos: dict | None = None, with_kexts: bool = True,
                 wifi: bool = False, injector: str | None = None,
                 disabled_kexts=None, with_drivers: bool = True,
                 disabled_drivers=None, with_acpi: bool = True,
                 disabled_ssdt=None,
                 smbios: dict | None = None) -> dict:
    """Télécharge les pièces épinglées et lance build-efi.py de hao.

    Stubs macOS-only injectés avant le builder (cause de l'échec
    Windows), log complet sauvegardé, post-traitement config.plist
    (HideVerbose 1.0.8 + options) et retrait des binaires Apple.
    """
    options = (options or EfiOptions()).validate()
    macos = macos or find_macos("27.2.1")
    # Kexts AUTOMATIQUES selon hardware détecté (défaut) ; --no-kexts
    # coupe tout, disabled_kexts = override avancé par nom.
    decisions = (decide_kexts(hw, macos, disabled=disabled_kexts,
                              force_wifi=wifi,
                              force_injector=(injector == "celeron-1000m"))
                 if with_kexts else [])
    if injector == "none":
        decisions = [d for d in decisions if not d.injector]
    driver_decisions = (decide_drivers(hw, macos, options,
                                       disabled=disabled_drivers)
                        if with_drivers else [])
    acpi_decisions = (decide_acpi(hw, macos, disabled=disabled_ssdt)
                      if with_acpi else [])
    profile = decide_config(hw, macos)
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
    kext_lines = "".join(f"Kext décidé : {d.line()}\n" for d in decisions)
    kext_lines += "".join(f"Driver décidé : {d.line()}\n"
                          for d in driver_decisions)
    kext_lines += "".join(f"ACPI décidé : {d.line()}\n"
                          for d in acpi_decisions)
    kext_lines += "".join(line + "\n" for line in profile.lines())
    (out_dir / "hardware.txt").write_text(
        hw.report() + decision
        + f"Cible : {entry['model']} ({entry['status']})\n"
        + f"macOS cible : {macos_label(macos)}\n" + kext_lines,
        encoding="utf-8")
    for d in decisions:
        log(f"Kext décidé automatiquement : {d.line()}")
    for d in driver_decisions:
        log(f"Driver décidé automatiquement : {d.line()}")
    if not with_drivers:
        log("Drivers UEFI : désactivés (--no-drivers).")
    for d in acpi_decisions:
        log(f"ACPI décidé automatiquement : {d.line()}")
    if not with_acpi:
        log("ACPI/SSDT : désactivés (--no-acpi).")
    if with_kexts and not decisions:
        log("Kexts : aucun Acidanthera (Golden Gate = packs hao).")

    builder = hao_src / "release" / "stages" / "build-efi.py"
    if not builder.is_file():
        raise RuntimeError(f"build-efi.py introuvable dans l'archive hao : {builder}")
    # Stubs des modules macOS-only importés par OCLP (objc & co) :
    # sans eux, build-efi.py meurt sous Windows sur import objc.
    stubs = ensure_builder_stubs(cache)
    # En exe PyInstaller onefile, sys.executable est l'exe lui-même :
    # on se ré-exécute en mode caché --run-builder (voir main()).
    # Jamais de -I : le mode isolé ignore PYTHONPATH et les stubs.
    if getattr(sys, "frozen", False):
        command = [sys.executable, "--run-builder", str(builder)]
    else:
        command = [sys.executable, str(builder)]
    command += [
        "--source", str(oclp_src),
        "--target", str(target_path),
        "--opencore", str(opencore),
        "--out", str(esp),
        "--record", str(out_dir / "base-efi.json"),
        "--revision", OCLP_REVISION,
    ]
    log("Génération de l'EFI (build-efi.py de hao)…")
    proc = subprocess.run(command, capture_output=True, text=True,
                          env=builder_environment(stubs))
    log_path = out_dir / "build-efi.log"
    log_path.write_text(
        "$ " + " ".join(command) + "\n\n--- stdout ---\n" + proc.stdout
        + "\n--- stderr ---\n" + proc.stderr
        + f"\n--- exit {proc.returncode} ---\n", encoding="utf-8")
    if proc.stdout.strip():
        log(proc.stdout.strip())
    if proc.returncode != 0:
        tail = "\n".join(
            (proc.stderr.strip() or proc.stdout.strip()).splitlines()[-30:])
        raise RuntimeError(
            "build-efi.py a échoué (30 dernières lignes) :\n" + tail
            + f"\nLog complet : {log_path}")
    ensure_boot_efi(esp, opencore, log)
    removed = strip_apple_binaries(esp)
    if removed:
        log("Binaires Apple retirés de la sortie : " + ", ".join(removed))
    applied = apply_efi_options(esp, options)
    if macos["id"].startswith("27"):
        # Golden Gate : config hao/OCLP prouvée, on ne la reecrit pas.
        log("Config Golden Gate : profil hao conservé, config "
            "automatique non appliquée.")
        config_applied = {"skipped": "golden-gate-hao"}
    else:
        config_applied = apply_config_profile(
            esp, profile, hw, log, acpi_decisions=acpi_decisions)
    log(f"Options appliquées au config.plist : boot-args "
        f"« {applied['boot_args']} », HideVerbose={options.hide_verbose}")
    if with_drivers:
        install_drivers(esp, driver_decisions, opencore, log,
                        disabled=disabled_drivers,
                        hide_verbose=options.hide_verbose)
    if with_kexts:
        install_kexts(esp, macos, log, decisions=decisions)
        for d in decisions:
            if d.injector:
                install_injector(esp, d.injector, log)
    check_no_apple_boot_efi(esp)
    smbios = smbios or generate_smbios(profile.smbios)
    apply_smbios(esp, smbios, log)
    report = verify_efi(esp)
    for line in verification_lines(report):
        log(line)
    (out_dir / "verification.txt").write_text(
        "\n".join(verification_lines(report)) + "\n", encoding="utf-8")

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
        "log": str(log_path),
        "options": options.to_dict(),
        "macos": macos["id"],
        "kexts": [{"name": d.name, "reason": d.reason} for d in decisions],
        "drivers": [{"name": d.name, "reason": d.reason,
                     "source": d.source} for d in driver_decisions],
        "acpi": [{"name": d.name, "reason": d.reason,
                  "warning": d.warning} for d in acpi_decisions],
        "config_profile": profile.to_dict(),
        "config_applied": config_applied,
        "smbios": smbios,
        "verification": report,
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
                proposal: Proposal | None = None,
                options: EfiOptions | None = None) -> dict:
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
    efi = generate_efi(entry, hw, out_dir / "efi", log=log, proposal=proposal,
                       options=options)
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
        "efi_options": (options or EfiOptions()).to_dict(),
        "kexts": efi.get("kexts", []),
        "drivers": efi.get("drivers", []),
        "acpi": efi.get("acpi", []),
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


# ------------------------------------------------- versions macOS / kexts
#
# Sélecteur de version macOS, BaseSystem.dmg via macrecovery (serveurs
# recovery Apple publics, téléchargement depuis Apple uniquement,
# aucune redistribution), kexts Acidanthera épinglés assortis à la
# version, et générateur d'injecteur kext codeless pour le hardware
# sans kext dédié.
#
# Limites honnêtes :
# - BaseSystem.dmg est l'environnement recovery/installation, pas
#   macOS complet : l'installation télécharge ensuite le système.
# - macOS 27 Golden Gate n'a pas de BaseSystem Intel (recovery
#   arm64e) : route hao uniquement, voir --prepare.
# - Un injecteur codeless n'est PAS un driver : il fait matcher un
#   driver existant sur un device-id voisin et injecte des
#   propriétés. Accélération non garantie, Metal impossible si le
#   GPU ne le supporté pas matériellement.

MACOS_VERSIONS = [
    {"id": "13.7", "name": "Ventura", "kernel": "22.0.0",
     "status": "intel-natif", "board_id": "Mac-B4831CEBD52A0C4C",
     "os_type": "default", "basesystem": True,
     "warning": "Dernier macOS pour beaucoup de Mac 2017 ; Metal requis."},
    {"id": "14.8", "name": "Sonoma", "kernel": "23.0.0",
     "status": "intel-natif", "board_id": "Mac-827FAC58A8FDFA22",
     "os_type": "default", "basesystem": True,
     "warning": "Wi-Fi Broadcom legacy : root patches OCLP souvent requis."},
    {"id": "15.7", "name": "Sequoia", "kernel": "24.0.0",
     "status": "intel-natif", "board_id": "Mac-7BA5B2D9E42DDD94",
     "os_type": "default", "basesystem": True,
     "warning": "AirportItlwm officiel arrêté à Sonoma : itlwm + HeliPort."},
    {"id": "26.7", "name": "Tahoe", "kernel": "25.0.0",
     "status": "intel-natif-dernier", "board_id": "Mac-CFF7D910A743CAAF",
     "os_type": "latest", "basesystem": True,
     "warning": "Dernier macOS Intel natif. AppleHDA retiré : AppleALC "
                "seul ne donne plus l'audio analogique."},
    {"id": "27.2.1", "name": "Golden Gate", "kernel": "26.0.0",
     "status": "experimental-hao", "board_id": None,
     "os_type": None, "basesystem": False,
     "warning": "Aucun BaseSystem Intel : image reconstruite via hao "
                "(voir --prepare), Mac de test uniquement."},
]


def find_macos(version_id: str) -> dict | None:
    wanted = (version_id or "").strip().lower()
    for entry in MACOS_VERSIONS:
        if wanted in (entry["id"], entry["name"].lower(),
                      entry["id"].split(".")[0]):
            return entry
    return None


def macos_label(entry: dict) -> str:
    return (f"macOS {entry['id']} {entry['name']} "
            f"[{entry['status']}]")


# --- macrecovery : flux documenté des serveurs recovery Apple -------
# 1. GET http://osrecovery.apple.com/ -> cookie de session
# 2. POST /InstallationPayload/RecoveryImage (cid, sn=MLB générique,
#    bid=board-id, k, os=latest|default) -> lignes AU/AH/CU/CH
# 3. GET AU = BaseSystem.dmg, CU = BaseSystem.chunklist, AH = sha256
# Le serveur ne valide que le board-id pour RecoveryImage ; le MLB
# générique ci-dessous est celui des outils publics (macrecovery.py
# d'OpenCorePkg). Aucun binaire Apple n'est redistribué : tout est
# téléchargé depuis Apple par l'utilisateur.

MACRECOVERY_HOST = "http://osrecovery.apple.com"
MACRECOVERY_MLB = "00000000000000000"


def _macrecovery_id(length: int) -> str:
    import random
    import string
    return "".join(random.choices(string.hexdigits[:16].upper(), k=length))


def macrecovery_request(entry: dict, cid: str | None = None,
                        mlb: str = MACRECOVERY_MLB,
                        os_type: str | None = None) -> dict:
    """Construit la requête macrecovery (testable en dry-run).

    Conforme à macrecovery.py d'OpenCorePkg : cid aléatoire 16 hex,
    k et fg aléatoires 64 hex (fg manquait : erreur 400 Tahoe),
    Content-Type text/plain, cookie de session requis.
    """
    if not entry.get("basesystem") or not entry.get("board_id"):
        raise ValueError(
            f"macOS {entry['id']} {entry['name']} : pas de BaseSystem "
            "Intel téléchargeable (route hao, voir --prepare).")
    return {
        "session_url": MACRECOVERY_HOST + "/",
        "url": MACRECOVERY_HOST + "/InstallationPayload/RecoveryImage",
        "headers": {"Host": "osrecovery.apple.com",
                    "Connection": "close",
                    "User-Agent": "InternetRecovery/1.0",
                    "Content-Type": "text/plain"},
        "body": {"cid": cid or _macrecovery_id(16), "sn": mlb,
                 "bid": entry["board_id"], "k": _macrecovery_id(64),
                 "fg": _macrecovery_id(64),
                 "os": os_type or entry["os_type"]},
    }


def parse_macrecovery_response(text: str) -> dict:
    """Réponse macrecovery : lignes 'AU: url', 'AH: sha256', etc."""
    info = {}
    for line in (text or "").splitlines():
        if ":" in line:
            key, value = line.split(":", 1)
            info[key.strip()] = value.strip()
    if "AU" not in info:
        raise RuntimeError(
            "Réponse macrecovery sans URL BaseSystem (AU) : "
            + (text or "")[:200])
    return {"dmg_url": info["AU"], "dmg_sha256": info.get("AH", "").lower(),
            "chunklist_url": info.get("CU", ""),
            "product": info.get("AP", "")}


def download_basesystem(entry: dict, out_dir: Path, log=print,
                        dry_run: bool = False) -> dict:
    """Télécharge BaseSystem.dmg + chunklist depuis Apple (reprise,
    sha256 vérifié quand Apple le fournit dans la réponse)."""
    import http.cookiejar
    import urllib.parse
    request = macrecovery_request(entry)
    log(f"BaseSystem macOS {entry['id']} {entry['name']} via "
        f"macrecovery (board-id {entry['board_id']}, os={entry['os_type']})")
    log(f"  POST {request['url']} bid={request['body']['bid']}")
    if dry_run:
        log("  (dry-run : aucune requête réseau)")
        return {"dry_run": True, "request": request}
    jar = http.cookiejar.CookieJar()
    opener = urllib.request.build_opener(
        urllib.request.HTTPCookieProcessor(jar))
    session_req = urllib.request.Request(
        request["session_url"],
        headers={"Host": "osrecovery.apple.com", "Connection": "close",
                 "User-Agent": "InternetRecovery/1.0"})
    opener.open(session_req, timeout=30).read()
    info = None
    last_error = ""
    for os_type in dict.fromkeys(
            [entry["os_type"], "latest", "default"]):
        attempt = macrecovery_request(entry, os_type=os_type)
        data = urllib.parse.urlencode(attempt["body"]).encode()
        req = urllib.request.Request(attempt["url"], data=data,
                                     headers=attempt["headers"])
        try:
            with opener.open(req, timeout=30) as response:
                info = parse_macrecovery_response(
                    response.read().decode("utf-8", "replace"))
            if os_type != entry["os_type"]:
                log(f"  os={entry['os_type']} refuse, os={os_type} accepte")
            break
        except urllib.error.HTTPError as exc:
            body = exc.read().decode("utf-8", "replace")[:500]
            last_error = f"HTTP {exc.code} os={os_type} : {body}"
            log(f"  macrecovery {last_error}")
            if exc.code not in (400, 403):
                raise RuntimeError(f"macrecovery a refuse : {last_error}")
    if info is None:
        raise RuntimeError(
            "macrecovery a refuse toutes les variantes "
            f"(board-id {entry['board_id']}) : {last_error}")
    log(f"  Produit Apple {info['product'] or '?'} : {info['dmg_url']}")
    out_dir.mkdir(parents=True, exist_ok=True)
    dmg = out_dir / "BaseSystem.dmg"
    sha = info["dmg_sha256"] if len(info["dmg_sha256"]) == 64 else None
    if sha:
        download_resumable(info["dmg_url"], dmg, sha, None, log)
    else:
        _download_unverified(info["dmg_url"], dmg, log)
        log(f"  sha256 calculé : {sha256_file(dmg)} (non fourni par Apple)")
    chunklist = None
    if info["chunklist_url"]:
        chunklist = out_dir / "BaseSystem.chunklist"
        _download_unverified(info["chunklist_url"], chunklist, log)
    return {"dmg": str(dmg), "chunklist": str(chunklist) if chunklist else None,
            "product": info["product"], "sha256": sha256_file(dmg)}


def _download_unverified(url: str, dest: Path, log=print) -> Path:
    """Téléchargement avec reprise sans sha256 connu (chunklist)."""
    dest.parent.mkdir(parents=True, exist_ok=True)
    part = dest.with_suffix(dest.suffix + ".part")
    offset = part.stat().st_size if part.is_file() else 0
    request = urllib.request.Request(url)
    if offset:
        request.add_header("Range", f"bytes={offset}-")
    log(f"Téléchargement : {dest.name}")
    try:
        response_ctx = urllib.request.urlopen(request)
    except urllib.error.HTTPError as exc:
        raise RuntimeError(
            f"Téléchargement {dest.name} : HTTP {exc.code} "
            f"{exc.reason} sur {url}") from exc
    with response_ctx as response:
        append = offset > 0 and getattr(response, "status", 200) == 206
        with part.open("ab" if append else "wb") as handle:
            shutil.copyfileobj(response, handle, length=1024 * 1024)
    part.replace(dest)
    return dest


# --- kexts Acidanthera épinglés, assortis à la version macOS --------
# Versions relevées sur les releases officielles (2026-12-18).
# L'URL d'asset exacte est résolue via l'API GitHub du tag épinglé,
# jamais devinée. Ordre de chargement : Lilu d'abord, toujours.

KEXT_CATALOG = [
    {"name": "Lilu", "repo": "acidanthera/Lilu", "version": "1.7.2",
     "asset_pattern": "Lilu-*-RELEASE.zip",
     "role": "framework de patching (premier, toujours)",
     "min_kernel": "8.0.0", "max_kernel": ""},
    {"name": "VirtualSMC", "repo": "acidanthera/VirtualSMC",
     "asset_pattern": "VirtualSMC-*-RELEASE.zip",
     "version": "1.3.8", "role": "émulation SMC",
     "min_kernel": "8.0.0", "max_kernel": ""},
    {"name": "WhateverGreen", "repo": "acidanthera/WhateverGreen",
     "asset_pattern": "WhateverGreen-*-RELEASE.zip",
     "version": "1.7.1", "role": "patches GPU Intel/AMD/NVIDIA",
     "min_kernel": "10.0.0", "max_kernel": ""},
    {"name": "AppleALC", "repo": "acidanthera/AppleALC",
     "asset_pattern": "AppleALC-*-RELEASE.zip",
     "version": "1.9.8", "role": "audio HD (codec layout via alcid)",
     "min_kernel": "8.0.0", "max_kernel": "24.99.99",
     "note": "Tahoe a retiré AppleHDA : AppleALC limité à Sequoia et "
             "avant, audio Tahoe = autre route."},
    {"name": "IntelMausi", "repo": "acidanthera/IntelMausi",
     "asset_pattern": "IntelMausi-*-RELEASE.zip",
     "version": "1.0.8", "role": "Ethernet Intel",
     "min_kernel": "13.0.0", "max_kernel": ""},
    {"name": "AirportItlwm", "repo": "OpenIntelWireless/itlwm",
     "asset_patterns_by_macos": {
         "13": "AirportItlwm_v2.3.0_stable_Ventura.kext.zip",
         "14": "AirportItlwm_v2.3.0_stable_Sonoma14.4.kext.zip"},
     "version": "v2.3.0", "role": "Wi-Fi Intel natif (build par macOS)",
     "min_kernel": "19.0.0", "max_kernel": "23.99.99",
     "note": "Builds officiels arrêtés à Sonoma ; Sequoia/Tahoe = "
             "itlwm + HeliPort ou fork expérimental."},
    {"name": "itlwm", "repo": "OpenIntelWireless/itlwm",
     "asset_pattern": "itlwm_v2.3.0_stable.kext.zip",
     "version": "v2.3.0", "role": "Wi-Fi Intel via HeliPort",
     "min_kernel": "19.0.0", "max_kernel": "25.99.99"},
    {"name": "RestrictEvents", "repo": "acidanthera/RestrictEvents",
     "asset_pattern": "RestrictEvents-*-RELEASE.zip",
     "version": "1.1.6", "role": "CPU AMD / SMBIOS MacPro7,1, sbvmm",
     "min_kernel": "18.0.0", "max_kernel": ""},
    {"name": "AMDRyzenCPUPowerManagement",
     "asset_pattern": ["*SMCAMDProcessor*RELEASE*.zip", "*SMCAMDProcessor*.zip"],
     "repo": "trulyspinach/SMCAMDProcessor", "version": "0.7.2f1",
     "role": "power management CPU AMD Ryzen",
     "min_kernel": "18.0.0", "max_kernel": ""},
    {"name": "SMCAMDProcessor",
     "asset_pattern": ["*SMCAMDProcessor*RELEASE*.zip", "*SMCAMDProcessor*.zip"],
     "repo": "trulyspinach/SMCAMDProcessor", "version": "0.7.2f1",
     "role": "capteurs CPU AMD (plugin VirtualSMC, après AMDRyzenCPUPowerManagement)",
     "min_kernel": "18.0.0", "max_kernel": ""},
    {"name": "RealtekRTL8111", "repo": "Mieze/RTL8111_driver_for_OS_X",
     "asset_pattern": "*RealtekRTL8111*.zip",
     "version": "v3.0.0", "role": "Ethernet Realtek RTL8111/8168",
     "min_kernel": "18.0.0", "max_kernel": ""},
    {"name": "LucyRTL8125Ethernet", "repo": "Mieze/LucyRTL8125Ethernet",
     "asset_pattern": "*LucyRTL8125*.zip",
     "version": "v1.2.4", "role": "Ethernet Realtek RTL8125 2.5GbE",
     "min_kernel": "18.0.0", "max_kernel": ""},
    {"name": "AtherosE2200Ethernet", "repo": "Mieze/AtherosE2200Ethernet",
     "asset_pattern": "*AtherosE2200*.zip",
     "version": "v2.4.0", "role": "Ethernet Atheros/Killer E220x",
     "min_kernel": "18.0.0", "max_kernel": ""},
    {"name": "AirportBrcmFixup", "repo": "acidanthera/AirportBrcmFixup",
     "asset_pattern": "AirportBrcmFixup-*-RELEASE.zip",
     "version": "2.2.1", "role": "Wi-Fi Broadcom (fixup, root patch OCLP souvent requis Sonoma+)",
     "min_kernel": "14.0.0", "max_kernel": ""},
    {"name": "NVMeFix", "repo": "acidanthera/NVMeFix",
     "asset_pattern": "NVMeFix-*-RELEASE.zip", "version": "1.1.3",
     "role": "NVMe non-Apple (power management, ASPM)",
     "min_kernel": "18.0.0", "max_kernel": ""},
    {"name": "CPUFriend", "repo": "acidanthera/CPUFriend",
     "asset_pattern": "CPUFriend-*-RELEASE.zip", "version": "1.3.0",
     "role": "power management CPU Intel (avec data provider)",
     "min_kernel": "10.0.0", "max_kernel": ""},
    {"name": "BrightnessKeys", "repo": "acidanthera/BrightnessKeys",
     "asset_pattern": "BrightnessKeys-*-RELEASE.zip", "version": "1.0.3",
     "role": "touches luminosite portable",
     "min_kernel": "10.0.0", "max_kernel": ""},
    {"name": "SMCProcessor", "repo": "acidanthera/VirtualSMC",
     "asset_pattern": "VirtualSMC-*-RELEASE.zip", "version": "1.3.8",
     "role": "capteurs CPU Intel (plugin VirtualSMC)",
     "min_kernel": "10.0.0", "max_kernel": ""},
    {"name": "SMCSuperIO", "repo": "acidanthera/VirtualSMC",
     "asset_pattern": "VirtualSMC-*-RELEASE.zip", "version": "1.3.8",
     "role": "ventilateurs/temperatures carte mere (plugin VirtualSMC)",
     "min_kernel": "10.0.0", "max_kernel": ""},
    {"name": "IntelBluetoothFirmware",
     "repo": "OpenIntelWireless/IntelBluetoothFirmware",
     "asset_pattern": "IntelBluetooth-v2.4.0.zip", "version": "v2.4.0",
     "role": "firmware Bluetooth Intel",
     "min_kernel": "19.0.0", "max_kernel": ""},
    {"name": "IntelBTPatcher",
     "repo": "OpenIntelWireless/IntelBluetoothFirmware",
     "asset_pattern": "IntelBluetooth-v2.4.0.zip", "version": "v2.4.0",
     "role": "patch Bluetooth Intel (apres firmware)",
     "min_kernel": "19.0.0", "max_kernel": ""},
    {"name": "BlueToolFixup", "repo": "acidanthera/BrcmPatchRAM",
     "asset_pattern": "BrcmPatchRAM-2.7.2-RELEASE.zip", "version": "2.7.2",
     "role": "stack Bluetooth Monterey+ (BlueTool)",
     "min_kernel": "21.0.0", "max_kernel": ""},
    {"name": "USBToolBox", "repo": "USBToolBox/kext",
     "asset_pattern": ["*USBToolBox*RELEASE*.zip", "*USBToolBox*.zip"],
     "version": "1.2.0", "role": "framework mapping USB",
     "min_kernel": "19.0.0", "max_kernel": ""},
    {"name": "UTBDefault", "repo": "USBToolBox/kext",
     "asset_pattern": ["*USBToolBox*RELEASE*.zip", "*USBToolBox*.zip"],
     "version": "1.2.0",
     "role": "map USB par defaut (a remplacer par UTBMap maison)",
     "min_kernel": "19.0.0", "max_kernel": ""},
]
KEXT_NOTES = [
    "USB : USBToolBox + UTBDefault installés pour démarrer, mais le "
    "mapping des ports (UTBMap via USBToolBox sous Windows ou USBMap sous Linux, "
    "limite 15 ports) reste à faire sur la machine réelle ; "
    "USBInjectAll est obsolète, non téléchargé.",
    "Golden Gate 27 : les kexts viennent des packs hao/OCLP de "
    "l'image reconstruite, pas de cette sélection.",
]


def _kernel_tuple(text: str) -> tuple:
    return tuple(int(p) for p in (text or "0").split(".") if p.isdigit())


def kexts_for_macos(entry: dict, wifi: bool = False,
                    ethernet: bool = True) -> list[dict]:
    """Sélection assortie : cœur toujours, AppleALC/AirportItlwm
    bornés par MaxKernel, Wi-Fi selon version."""
    kernel = _kernel_tuple(entry["kernel"])
    selected = []
    for kext in KEXT_CATALOG:
        name = kext["name"]
        if name == "IntelMausi" and not ethernet:
            continue
        if name in ("AirportItlwm", "itlwm"):
            if not wifi:
                continue
            # AirportItlwm natif jusqu'à Sonoma, itlwm ensuite.
            if name == "AirportItlwm" and kernel > (23, 99, 99):
                continue
            if name == "itlwm" and kernel <= (23, 99, 99):
                continue
        if kext["max_kernel"] and kernel > _kernel_tuple(kext["max_kernel"]):
            continue
        if kernel < _kernel_tuple(kext["min_kernel"]):
            continue
        selected.append(kext)
    return selected


@dataclass
class KextDecision:
    """Un kext décidé automatiquement, avec sa justification."""
    name: str
    reason: str
    kext: dict | None = None        # entrée KEXT_CATALOG, si kext téléchargé
    injector: str | None = None     # profil injecteur codeless, si généré
    warning: bool = False           # avertissement, rien a installer

    def line(self) -> str:
        return f"{'⚠ ' if self.warning else ''}{self.name} — {self.reason}"


def _is_intel_wifi(name: str) -> bool:
    return bool(re.search(r"intel", name or "", re.I) and re.search(
        r"wireless|wi-?fi|802\.11|dual band|\bAX\d{3}\b|\bAC \d{4}\b|centrino",
        name or "", re.I))


def _is_intel_ethernet(name: str) -> bool:
    return bool(re.search(r"intel", name or "", re.I)
                and not _is_intel_wifi(name)
                and re.search(r"ethernet|gigabit|\bI2\d\d\b|825\d\d|"
                              r"connection", name or "", re.I))


def cpu_vendor(cpu: str) -> str:
    """Vendeur CPU d'après le nom WMI : amd | intel | inconnu."""
    name = cpu or ""
    if re.search(r"\bAMD\b|Ryzen|Threadripper|EPYC|Athlon", name, re.I):
        return "amd"
    if re.search(r"Intel|Core\(TM\)|Celeron|Pentium|Xeon", name, re.I):
        return "intel"
    return "inconnu"


def _gpu_flags(gpus: list[str]) -> dict:
    """Familles GPU presentes (toutes, pas seulement la prioritaire)."""
    text = " | ".join(gpus or [])
    return {
        "text": text,
        "intel_igpu": bool(re.search(
            r"Intel.*(HD|UHD|Iris) Graphics|Intel\(R\) HD Graphics", text, re.I)),
        "amd_supportéd": bool(re.search(
            r"Radeon (RX ?[45]\d\d|RX ?[56]\d{3}|Pro (W|Vega|[45]\d\d)|"
            r"VII|Vega (56|64|Frontier))", text, re.I)),
        "amd_navi": bool(re.search(r"Radeon RX ?[56]\d{3}", text, re.I)),
        "amd_apu": bool(re.search(
            r"Radeon (Vega [0-9]+ Graphics|Graphics$)|AMD Radeon\(TM\) Graphics",
            text, re.I)) and not re.search(r"Radeon RX", text, re.I),
        "amd_legacy": bool(re.search(
            r"Radeon (HD ?[5-8]\d{3}|R[579] \d{3})", text, re.I)),
        "amd_rx7000": bool(re.search(r"Radeon RX ?7\d{3}", text, re.I)),
        "kepler": bool(re.search(r"GeForce (GT ?[67]\d\d|GTX ?[67]\d\d)", text, re.I)),
        "nvidia_unsupported": bool(re.search(
            r"GeForce (GTX ?(9\d\d|1[0-9]\d\d)|RTX)", text, re.I)),
    }


def _is_realtek_ethernet(name: str) -> bool:
    return bool(re.search(r"realtek", name or "", re.I) and re.search(
        r"gbe|ethernet|gigabit|rtl81|family controller", name or "", re.I))


def _is_atheros_ethernet(name: str) -> bool:
    return bool(re.search(r"atheros|killer e2", name or "", re.I)
                and not re.search(r"wireless|wi-?fi|802\.11", name or "", re.I))


def _is_broadcom_wifi(name: str) -> bool:
    return bool(re.search(r"broadcom", name or "", re.I) and re.search(
        r"802\.11|wireless|wi-?fi|airport", name or "", re.I))


def decide_kexts(hw: Hardware, entry: dict,
                 disabled=None, force_wifi: bool = False,
                 force_injector: bool = False) -> list[KextDecision]:
    """Choix AUTOMATIQUE des kexts selon le hardware REEL détecté.

    Intel et AMD ne recoivent PAS la meme selection :
    - Intel : Lilu/VirtualSMC/WhateverGreen (iGPU ou dGPU supporté),
      AppleALC si audio, IntelMausi/AirportItlwm seulement si cartes
      Intel détectées, injecteur GPU orphelin (Celeron 1000M).
    - AMD : Lilu/VirtualSMC + AMDRyzenCPUPowerManagement +
      SMCAMDProcessor + AppleMCEReporterDisabler (codeless généré) +
      RestrictEvents ; WhateverGreen seulement si GPU AMD supporté ;
      jamais IntelMausi/AirportItlwm sans carte Intel détectée ;
      Realtek/Atheros/Broadcom selon cartes détectées ; avertissement
      patches kernel AMD Vanilla (Kernel.Patch, voir decide_config).
    - NVIDIA Kepler/Pascal/RTX : avertissement par version macOS,
      pas de WhateverGreen aveugle.
    Inconnu (detection absente, CPU inconnu) : choix prudent
    documente AppleALC + IntelMausi, jamais de Wi-Fi devine.
    `disabled` = override avance, noms a retirer.
    """
    if entry["id"].startswith("27"):
        return []  # Golden Gate : kexts des packs hao, pas Acidanthera
    kernel = _kernel_tuple(entry["kernel"])
    by_name = {k["name"]: k for k in KEXT_CATALOG}
    decisions: list[KextDecision] = []
    vendor = cpu_vendor(hw.cpu)
    gpu = _gpu_flags(hw.gpus)
    gpu_fam, gpu_label = gpu_family(hw.gpus)

    def add(name: str, reason: str) -> None:
        kext = by_name[name]
        if kernel < _kernel_tuple(kext["min_kernel"]):
            return
        if kext["max_kernel"] and kernel > _kernel_tuple(kext["max_kernel"]):
            return
        decisions.append(KextDecision(name, reason, kext=kext))

    def warn(name: str, reason: str) -> None:
        decisions.append(KextDecision(name, reason, warning=True))

    cpu_label = hw.cpu or "CPU inconnu"
    add("Lilu", f"base ({cpu_label}) : framework de patching, premier")
    add("VirtualSMC", "base : émulation SMC"
        + (" (plugins AMD ci-dessous)" if vendor == "amd" else ""))

    if vendor == "amd":
        add("AMDRyzenCPUPowerManagement",
            f"CPU AMD détecté ({cpu_label}) -> power management Ryzen")
        add("SMCAMDProcessor",
            "CPU AMD -> capteurs VirtualSMC (après AMDRyzenCPUPowerManagement)")
        decisions.append(KextDecision(
            "AppleMCEReporterDisabler",
            "CPU AMD -> désactive AppleIntelMCEReporter (panic AMD), "
            "codeless généré par l'app", injector="apple-mce-disabler"))
        add("RestrictEvents",
            "CPU AMD -> nom CPU / SMBIOS MacPro7,1-iMacPro1,1, sbvmm")
        warn("Patches kernel AMD Vanilla",
             "OBLIGATOIRES sur AMD : Kernel.Patch (AMD-OSX/AMD_Vanilla "
             "épinglé, cœur ajusté) appliqués par la config automatique "
             "(decide_config), les kexts seuls ne suffisent pas")
        if gpu["amd_supportéd"]:
            add("WhateverGreen",
                f"GPU AMD supporté détecté ({gpu['text']}) -> WhateverGreen")
        elif gpu["amd_apu"]:
            warn("GPU AMD APU",
                 f"iGPU AMD détecté ({gpu['text']}) : pas de driver natif, "
                 "NootedRed requis (non épinglé ici), WhateverGreen non ajouté")
        elif gpu["amd_rx7000"] or gpu["amd_legacy"]:
            warn("GPU AMD non supporté",
                 f"GPU détecté ({gpu['text']}) : aucun driver macOS "
                 f"{entry['id']} (RX 7000 / GCN legacy), WhateverGreen non ajouté")
        elif not hw.gpus:
            warn("GPU inconnu",
                 "CPU AMD sans GPU détecté : WhateverGreen non ajouté "
                 "à l'aveugle, GPU AMD supporté (Polaris/Navi) requis")
    else:
        # Intel ou inconnu : WhateverGreen si GPU patchable ou inconnu,
        # jamais pour du NVIDIA non supporté seul.
        if gpu["intel_igpu"] or gpu["amd_supportéd"] or gpu["kepler"]:
            add("WhateverGreen",
                f"GPU détecté ({gpu['text']}) -> patches WhateverGreen")
        elif gpu["nvidia_unsupported"]:
            warn("WhateverGreen non ajouté",
                 f"GPU NVIDIA non supporté seul ({gpu['text']}) : "
                 "WhateverGreen ne crée pas de driver")
        elif not hw.gpus:
            add("WhateverGreen", "GPU inconnu -> WhateverGreen par défaut "
                                 "prudent (inerte sans GPU compatible)")

    if gpu["kepler"]:
        warn("NVIDIA Kepler",
             f"GPU Kepler détecté ({gpu['text']}) : natif jusqu'à Big Sur, "
             f"macOS {entry['id']} = root patches OCLP requis, "
             "acceleration non garantie")
    if gpu["nvidia_unsupported"]:
        warn("NVIDIA Maxwell/Pascal/RTX",
             f"GPU détecté ({gpu['text']}) : aucun driver macOS "
             f"{entry['id']} (Pascal = web drivers High Sierra seulement, "
             "RTX = jamais), utiliser iGPU/GPU AMD")
    if vendor != "amd" and gpu["amd_rx7000"]:
        warn("GPU AMD RX 7000",
             f"GPU détecté ({gpu['text']}) : aucun driver macOS, "
             "WhateverGreen ne suffit pas")

    if hw.audio_devices:
        add("AppleALC", f"audio détecté ({hw.audio_devices[0]}) -> AppleALC "
                        "(alcid à ajuster au codec)")
    elif hw.audio_devices is None and vendor != "amd":
        add("AppleALC", "audio inconnu -> AppleALC par défaut prudent "
                        "(inerte si codec incompatible)")
    elif hw.audio_devices is None:
        warn("Audio inconnu",
             "CPU AMD, audio non détecté : AppleALC non devine, "
             "verifier le codec puis --disable-kext/ajout manuel")

    networks = hw.network_devices
    wifi_dev = next((n for n in networks or [] if _is_intel_wifi(n)), None)
    eth_dev = next((n for n in networks or [] if _is_intel_ethernet(n)), None)
    realtek_dev = next((n for n in networks or [] if _is_realtek_ethernet(n)), None)
    atheros_dev = next((n for n in networks or [] if _is_atheros_ethernet(n)), None)
    brcm_wifi = next((n for n in networks or [] if _is_broadcom_wifi(n)), None)
    if eth_dev:
        add("IntelMausi", f"Ethernet Intel détecté ({eth_dev}) -> IntelMausi")
    elif networks is None and vendor != "amd":
        add("IntelMausi", "réseau inconnu -> IntelMausi par défaut prudent "
                          "(inerte si Ethernet non Intel)")
    if realtek_dev:
        if re.search(r"8125|2\.5", realtek_dev, re.I):
            add("LucyRTL8125Ethernet",
                f"Ethernet Realtek 2.5GbE détecté ({realtek_dev}) "
                "-> LucyRTL8125Ethernet")
        else:
            add("RealtekRTL8111",
                f"Ethernet Realtek détecté ({realtek_dev}) -> RealtekRTL8111")
    if atheros_dev:
        add("AtherosE2200Ethernet",
            f"Ethernet Atheros/Killer détecté ({atheros_dev}) "
            "-> AtherosE2200Ethernet")
    if brcm_wifi:
        add("AirportBrcmFixup",
            f"Wi-Fi Broadcom détecté ({brcm_wifi}) -> AirportBrcmFixup "
            "(Sonoma+ : root patches OCLP souvent requis)")
    for dev in networks or []:
        if re.search(r"broadcom", dev, re.I) and re.search(
                r"ethernet|gigabit|netlink", dev, re.I):
            warn("Ethernet Broadcom",
                 f"carte détectée ({dev}) : pas de kext épinglé fiable "
                 "(BCM5722D legacy / natif selon modele), à vérifier")
        if re.search(r"realtek", dev, re.I) and re.search(
                r"wireless|wi-?fi|802\.11|8821|8822|8852", dev, re.I):
            warn("Wi-Fi Realtek",
                 f"carte détectée ({dev}) : aucun kext Wi-Fi Realtek "
                 "macOS fiable, remplacer par Intel/Broadcom")
    wifi_name = "AirportItlwm" if kernel <= (23, 99, 99) else "itlwm"
    if wifi_dev:
        add(wifi_name, f"Wi-Fi Intel détecté ({wifi_dev}) -> {wifi_name}")
    elif force_wifi:
        add(wifi_name, f"Wi-Fi Intel forcé (--wifi) -> {wifi_name}")

    if force_injector or gpu_fam == "intel-hd-ivy" or re.search(
            r"Celeron[^0-9]*1000M", hw.cpu or "", re.I):
        reason = ("injecteur forcé (--injector gpu)" if force_injector else
                  f"GPU sans kext dédié ({gpu_label or 'Intel HD Celeron 1000M'})"
                  " -> injecteur codeless automatique")
        decisions.append(KextDecision(
            "PTechIntelHDInjector", reason, injector="celeron-1000m"))

    # --- complement hackintosh complet ---
    add("NVMeFix", "base : NVMe non-Apple (inerte sans SSD NVMe)")
    add("USBToolBox", "base : framework mapping USB")
    add("UTBDefault", "map USB par defaut pour demarrer ; mapping "
                      "UTBMap maison requis ensuite (15 ports max)")
    warn("Mapping USB requis",
         "UTBDefault est temporaire : mapper les ports avec l'outil "
         "USBToolBox (Windows) ou USBMap (Linux) puis remplacer par UTBMap.kext, "
         "sinon ports USB 3/Bluetooth interne aleatoires")
    if vendor != "amd":
        add("CPUFriend", f"CPU Intel ({cpu_label}) -> CPUFriend")
        decisions.append(KextDecision(
            "CPUFriendDataProvider",
            "data provider basique genere (frequence vectors generiques, "
            "a affiner avec CPUFriendFriend)", injector="cpufriend-data"))
        add("SMCProcessor", "CPU Intel -> capteurs VirtualSMC")
    if not _is_laptop(hw):
        add("SMCSuperIO", "desktop -> ventilateurs/temperatures VirtualSMC")
    if _is_laptop(hw):
        add("BrightnessKeys", "portable -> touches luminosite Fn")
    if wifi_dev or force_wifi:
        add("IntelBluetoothFirmware",
            "carte Intel Wi-Fi/Bluetooth -> firmware Bluetooth")
        add("IntelBTPatcher", "Bluetooth Intel -> patch (apres firmware)")
        add("BlueToolFixup", "Bluetooth Monterey+ -> BlueToolFixup")

    off = {str(d).strip().lower() for d in (disabled or [])}
    if off:
        decisions = [d for d in decisions
                     if d.name.lower() not in off
                     and not (d.injector and "injector" in off)]
    return decisions




# --- drivers UEFI + ACPI décidés automatiquement ---------------------
# Même principe que les kexts : l'app décide selon le hardware et la
# version macOS, justifications affichées, désactivation = override
# avancé. Drivers : release OpenCore épinglée, sauf HfsPlus/HfsPlusLegacy
# (OcBinaryData épinglé, driver Apple redistribué par Acidanthera,
# jamais mélangé à OpenHfsPlus). ACPI : SSDT compilés Dortania
# épinglés uniquement, jamais de DSDT inventée ; HPET/RTC exigent un
# dump DSDT de la machine réelle, donc avertissement, pas d'invention.

OCBINARYDATA_PIN = "c97da35bc2e0f3905c70a99c9e0ff22435cbf0a7"
OCBINARYDATA_URL = (
    "https://raw.githubusercontent.com/acidanthera/OcBinaryData/"
    f"{OCBINARYDATA_PIN}/Drivers/")


@dataclass
class DriverDecision:
    """Un driver UEFI décidé automatiquement, avec justification."""
    name: str                       # fichier .efi
    reason: str
    source: str = "opencore"        # opencore | ocbinarydata
    load_early: bool = False
    warning: bool = False

    def line(self) -> str:
        return f"{'⚠ ' if self.warning else ''}{self.name} — {self.reason}"


@dataclass
class AcpiDecision:
    """Un SSDT décidé automatiquement, avec justification."""
    name: str                       # fichier .aml (ou sujet d'avertissement)
    reason: str
    warning: bool = False

    def line(self) -> str:
        return f"{'⚠ ' if self.warning else ''}{self.name} — {self.reason}"


def _is_laptop(hw: Hardware) -> bool:
    # ChassisTypes WMI d'abord (8 Portable, 9 Laptop, 10 Notebook,
    # 14 Sub Notebook, 30 Tablet, 31 Convertible, 32 Detachable),
    # heuristique nom CPU en repli (détection ancienne/incomplète).
    if hw.chassis_types:
        return any(c in (8, 9, 10, 14, 30, 31, 32)
                   for c in hw.chassis_types)
    return bool(re.search(r"\d(U|M|H|HQ|Y|G[147])\b|1000M|Mobile",
                          hw.cpu or "", re.I))


def _ps2_input(hw: Hardware) -> str | None:
    return next((d for d in hw.input_devices or []
                 if re.search(r"ps/2|ps2", d, re.I)), None)


def decide_drivers(hw: Hardware, entry: dict,
                   options: EfiOptions | None = None,
                   disabled=None) -> list[DriverDecision]:
    """Drivers UEFI automatiques selon hardware + macOS + options."""
    options = options or EfiOptions()
    decisions: list[DriverDecision] = []
    family = cpu_generation(hw.cpu)
    laptop = _is_laptop(hw)
    golden = entry["id"].startswith("27")

    def add(name, reason, source="opencore", load_early=False):
        decisions.append(DriverDecision(name, reason, source, load_early))

    add("OpenRuntime.efi",
        "toujours : runtime OpenCore (NVRAM, mémoire, slide)",
        load_early=True)
    # HFS+ : volumes installeur/recovery. HfsPlusLegacy pour Sandy
    # Bridge et Ivy bas de gamme (Celeron/i3, pas de RDRAND fiable),
    # OpenHfsPlus libre sur Golden Gate (config hao, pas de binaire
    # Apple ajouté), HfsPlus sinon. Jamais deux drivers HFS ensemble.
    if golden:
        add("OpenHfsPlus.efi",
            "macOS 27 Golden Gate → OpenHfsPlus libre (route hao, "
            "aucun binaire Apple ajouté)")
    elif family == "sandy-bridge" or re.search(
            r"Celeron|Pentium|i3-", hw.cpu or "", re.I) and family == "ivy-bridge":
        add("HfsPlusLegacy.efi",
            f"CPU {hw.cpu or 'ancien'} (RDRAND non fiable) → "
            "HfsPlusLegacy pour les volumes HFS+ installeur/recovery",
            source="ocbinarydata")
    else:
        add("HfsPlus.efi",
            f"macOS {entry['id']} → HfsPlus pour les volumes HFS+ "
            "installeur/recovery (OcBinaryData épinglé)",
            source="ocbinarydata")
    if options.show_picker:
        add("OpenCanopy.efi",
            "picker graphique affiché → OpenCanopy (thème du picker)")
    add("ResetNvramEntry.efi",
        "toujours : entrée Reset NVRAM dans le picker (dépannage)")
    add("ToggleSipEntry.efi",
        "toujours : entrée Toggle SIP dans le picker (root patches OCLP)")
    if options.debug:
        add("CrScreenshotDxe.efi",
            "debug OpenCore activé → captures d'écran du picker/boot")
    if hw.audio_devices:
        add("AudioDxe.efi",
            f"audio détecté ({hw.audio_devices[0]}) → AudioDxe "
            "(son de boot / VoiceOver picker)")
    ps2 = _ps2_input(hw)
    if ps2:
        add("Ps2KeyboardDxe.efi",
            f"clavier PS/2 détecté ({ps2}) → Ps2KeyboardDxe (picker)")
        add("Ps2MouseDxe.efi",
            "entrée PS/2 détectée → Ps2MouseDxe (souris/trackpad picker)")
    if laptop:
        add("UsbMouseDxe.efi",
            "portable détecté → UsbMouseDxe (trackpad/souris USB au picker)")
    off = {str(d).strip().lower().removesuffix(".efi")
           for d in (disabled or [])}
    if off:
        decisions = [d for d in decisions
                     if d.name.lower().removesuffix(".efi") not in off]
    return decisions


def decide_acpi(hw: Hardware, entry: dict,
                disabled=None) -> list[AcpiDecision]:
    """SSDT automatiques selon plateforme. Dortania épinglé seulement,
    jamais de DSDT inventée : HPET/RTC = avertissement (dump requis)."""
    decisions: list[AcpiDecision] = []
    vendor = cpu_vendor(hw.cpu)
    family = cpu_generation(hw.cpu)
    laptop = _is_laptop(hw)
    hedt = bool(re.search(r"Xeon.*E5|X79|X99|X299", hw.cpu + " " + hw.motherboard,
                          re.I))

    def add(name, reason):
        decisions.append(AcpiDecision(name, reason))

    def warn(name, reason):
        decisions.append(AcpiDecision(name, reason, warning=True))

    if vendor == "amd":
        if laptop:
            add("SSDT-EC-USBX-LAPTOP.aml",
                "AMD portable → EC + USBX (alimentation USB, EC factice)")
            add("SSDT-PNLF.aml",
                "AMD portable → rétroéclairage écran (PNLF)")
        else:
            add("SSDT-EC-USBX-DESKTOP.aml",
                "AMD desktop → EC + USBX (alimentation USB, EC factice)")
            add("SSDT-CPUR.aml",
                "AMD desktop (B550/A520…) → CPUR (déclaration CPU)")
    else:
        if laptop:
            add("SSDT-EC-USBX-LAPTOP.aml",
                "Intel portable → EC + USBX (alimentation USB, EC factice)")
            add("SSDT-PNLF.aml",
                "Intel portable → rétroéclairage écran (PNLF)")
        else:
            add("SSDT-EC-USBX-DESKTOP.aml",
                "Intel desktop → EC + USBX (alimentation USB, EC factice)")
        add("SSDT-PLUG-DRTNIA.aml",
            "Intel → PLUG (power management CPU, plugin-type=1)")
        if family == "ivy-bridge":
            add("SSDT-IMEI.aml",
                "Ivy Bridge → IMEI (iGPU HD 4000 reconnu par macOS)")
        if family == "coffee-lake":
            add("SSDT-AWAC.aml",
                "Coffee Lake → AWAC (horloge système, RTC legacy absent)")
        if family in ("skylake", "kaby-lake", "coffee-lake"):
            add("SSDT-PMC.aml",
                f"{CPU_LABELS.get(family, family)} → PMC (NVRAM native)")
        if hedt:
            add("SSDT-UNC.aml", "HEDT (Xeon E5/X79/X99) → UNC (bridge)")
            add("SSDT-RTC0-RANGE-HEDT.aml",
                "HEDT → RTC0-RANGE (plage RTC)")
    if family in ("ivy-bridge", "haswell") or vendor == "amd":
        warn("SSDT-HPET / SSDT-RTC0",
             "plateforme ancienne/AMD : HPET/RTC peuvent exiger un "
             "SSDT sur mesure depuis un dump DSDT de CETTE machine "
             "(Dortania épinglé n'en fournit pas de générique fiable) "
             "— non inventé, à générer si IRQ/timer posent problème")
    off = {str(d).strip().lower().removesuffix(".aml")
           for d in (disabled or [])}
    if off:
        decisions = [d for d in decisions
                     if d.name.lower().removesuffix(".aml") not in off]
    return decisions


def install_drivers(esp: Path, decisions: list[DriverDecision],
                    opencore_zip: Path, log=print, fetcher=None,
                    disabled=None, hide_verbose: bool = False) -> list[dict]:
    """Installe les drivers décidés dans EFI/OC/Drivers + UEFI.Drivers.

    Fusion avec l'existant (builder hao/OCLP) : on ajoute/remplace les
    décidés, on retire les désactivés, on ne supprime pas le reste.
    fetcher injectable pour les tests (HfsPlus OcBinaryData).
    """
    import plistlib
    fetch = fetcher or _fetch_bytes
    drivers_dir = esp / "EFI" / "OC" / "Drivers"
    drivers_dir.mkdir(parents=True, exist_ok=True)
    installed = []
    with zipfile.ZipFile(opencore_zip) as archive:
        names = archive.namelist()
        for d in decisions:
            if d.warning:
                continue
            if d.source == "ocbinarydata":
                data = fetch(OCBINARYDATA_URL + d.name)
            else:
                match = [n for n in names
                         if n.endswith(f"EFI/OC/Drivers/{d.name}")]
                if not match:
                    raise RuntimeError(
                        f"{d.name} introuvable dans la release OpenCore "
                        f"{OPENCORE_VERSION}")
                data = archive.read(match[0])
            if not data.startswith(b"MZ"):
                raise RuntimeError(f"Driver invalide (en-tête MZ absent) : {d.name}")
            (drivers_dir / d.name).write_bytes(data)
            installed.append({"name": d.name, "reason": d.reason,
                              "source": d.source})
            log(f"Driver installé : {d.line()}")
    config_path = esp / "EFI" / "OC" / "config.plist"
    with config_path.open("rb") as handle:
        config = plistlib.load(handle)
    entries = config.setdefault("UEFI", {}).setdefault("Drivers", [])
    # Normaliser les entrées chaîne éventuelles en dicts 1.0.8.
    entries[:] = [{"Path": e, "Enabled": True} if isinstance(e, str) else e
                  for e in entries]
    off = {str(x).strip().lower().removesuffix(".efi")
           for x in (disabled or [])}
    if off:
        entries[:] = [e for e in entries
                      if str(e.get("Path", "")).lower()
                      .removesuffix(".efi") not in off]
        for name in off:
            for path in drivers_dir.glob("*.efi"):
                if path.name.lower().removesuffix(".efi") == name:
                    path.unlink()
    for d in decisions:
        if d.warning:
            continue
        entries[:] = [e for e in entries if e.get("Path") != d.name]
        entries.append({
            "Arguments": "", "Comment": "PTech driver automatique",
            "Enabled": True, "HideVerbose": bool(hide_verbose),
            "LoadEarly": bool(d.load_early), "Path": d.name})
    # OpenRuntime en premier (LoadEarly).
    entries.sort(key=lambda e: 0 if e.get("Path") == "OpenRuntime.efi" else 1)
    with config_path.open("wb") as handle:
        plistlib.dump(config, handle, sort_keys=False)
    return installed


# --- config exprès complète selon processeur / plateforme ------------
# Pas seulement les kexts : SMBIOS, boot-args, quirks Kernel/Booter,
# patches kernel AMD Vanilla et SSDT de base, décidés depuis le
# hardware détecté, justifications affichées. Intel et AMD n'ont
# volontairement PAS la même config.

AMD_VANILLA_PIN = "eaf52ef292abf4ebec899df6d48626569ba50cc6"
AMD_VANILLA_PATCHES_URL = (
    "https://raw.githubusercontent.com/AMD-OSX/AMD_Vanilla/"
    f"{AMD_VANILLA_PIN}/patches.plist")
DORTANIA_ACPI_PIN = "60029d4fff6d56e210e5f682f6dd6508c4bb3343"
DORTANIA_ACPI_URL = (
    "https://raw.githubusercontent.com/dortania/Getting-Started-With-ACPI/"
    f"{DORTANIA_ACPI_PIN}/extra-files/compiled/")


@dataclass
class ConfigProfile:
    """Config OpenCore décidée automatiquement pour ce hardware."""
    vendor: str                     # amd | intel | inconnu
    smbios: str
    boot_args: list[str] = field(default_factory=list)
    kernel_quirks: dict = field(default_factory=dict)
    booter_quirks: dict = field(default_factory=dict)
    uefi_quirks: dict = field(default_factory=dict)
    ssdt: list[str] = field(default_factory=list)
    amd_kernel_patches: bool = False
    justifications: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)

    def lines(self) -> list[str]:
        out = [f"Config {self.vendor.upper()} — SMBIOS {self.smbios}"]
        out += [f"  {j}" for j in self.justifications]
        out += [f"  ⚠ {w}" for w in self.warnings]
        return out

    def to_dict(self) -> dict:
        return asdict(self)




def decide_config(hw: Hardware, entry: dict) -> ConfigProfile:
    """SMBIOS + boot-args + quirks + SSDT selon CPU/GPU détectés."""
    vendor = cpu_vendor(hw.cpu)
    gpu = _gpu_flags(hw.gpus)
    laptop = _is_laptop(hw)
    kernel = _kernel_tuple(entry["kernel"])
    just: list[str] = []
    warn: list[str] = []
    boot_args: list[str] = []
    if hw.audio_devices:
        boot_args.append("alcid=1")
        just.append(f"audio détecté ({hw.audio_devices[0]}) → alcid=1 "
                    "(layout à ajuster au codec exact)")
    booter = {"AvoidRuntimeDefrag": True, "EnableSafeModeSlide": True,
              "EnableWriteUnprotector": False, "ProtectUefiServices": True,
              "ProvideCustomSlide": True, "RebuildAppleMemoryMap": True,
              "SetupVirtualMap": True, "SyncRuntimePermissions": True}
    uefi = {"ReleaseUsbOwnership": True, "RequestBootVarRouting": True}

    if vendor == "amd":
        if gpu["amd_navi"]:
            boot_args.append("agdpmod=pikera")
            just.append(f"GPU Navi détecté ({gpu['text']}) → agdpmod=pikera "
                        "(écran noir sans)")
        if gpu["nvidia_unsupported"] and (gpu["amd_supportéd"] or gpu["amd_apu"]):
            boot_args.append("-wegnoegpu")
            just.append("NVIDIA non supporté à côté d'un GPU utilisable "
                        "→ -wegnoegpu")
        smbios = "MacPro7,1" if kernel >= (24, 0, 0) else "iMacPro1,1"
        if gpu["amd_apu"] and laptop:
            smbios = "MacBookPro16,2"
            warn.append("APU AMD portable : NootedRed requis pour "
                        "l'accélération iGPU (non épinglé ici)")
        just.append(f"CPU AMD ({hw.cpu}) + GPU dédié/APU → SMBIOS {smbios} "
                    "(pas d'iGPU Intel à émuler)")
        if not hw.cpu_cores:
            warn.append("nombre de cœurs inconnu : patch "
                        "cpuid_cores_per_package AMD Vanilla à régler "
                        "à la main (Replace, 2e octet = cœurs)")
        warn.append("patches kernel AMD Vanilla obligatoires "
                    "(Kernel.Patch épinglé AMD-OSX, appliqués à la "
                    "génération) + SSDT-EC-USBX/CPUR selon plateforme ; "
                    "Above4G Decoding / Resizable BAR à vérifier au BIOS")
        return ConfigProfile(
            vendor="amd", smbios=smbios, boot_args=boot_args,
            kernel_quirks={
                "AppleCpuPmCfgLock": False, "AppleXcpmCfgLock": False,
                "CustomSMBIOSGuid": True, "DisableIoMapper": False,
                "PanicNoKextDump": True, "PowerTimeoutKernelPanic": True,
                "ProvideCurrentCpuInfo": True, "XhciPortLimit": False},
            booter_quirks={**booter, "DevirtualiseMmio": False},
            uefi_quirks=uefi,
            ssdt=[d.name for d in decide_acpi(hw, entry) if not d.warning],
            amd_kernel_patches=True, justifications=just, warnings=warn)

    # Intel (ou inconnu : profil Intel prudent, dit comme tel)
    family = cpu_generation(hw.cpu) or "inconnu"
    desktop_smbios = {"ivy-bridge": "iMac13,2", "haswell": "iMac14,2",
                      "broadwell": "iMac16,2", "skylake": "iMac17,1",
                      "kaby-lake": "iMac18,3", "coffee-lake": "iMac19,1"}
    laptop_smbios = {"ivy-bridge": "MacBookPro9,2", "haswell": "MacBookPro11,1",
                     "broadwell": "MacBookPro12,1", "skylake": "MacBookPro13,1",
                     "kaby-lake": "MacBookPro14,1", "coffee-lake": "MacBookPro15,2"}
    table = laptop_smbios if laptop else desktop_smbios
    smbios = table.get(family, "iMac19,1")
    if hw.is_mac:
        smbios = hw.smbios_model
        just.append(f"vrai Mac détecté ({smbios}) → SMBIOS conservé")
    else:
        just.append(f"CPU Intel {family} {'portable' if laptop else 'desktop'} "
                    f"({hw.cpu or 'inconnu'}) → SMBIOS {smbios}")
    if gpu["intel_igpu"] and laptop:
        boot_args.append("igfxonln=1")
        just.append("iGPU Intel portable → igfxonln=1 (réveil écran)")
    if gpu["amd_navi"]:
        boot_args.append("agdpmod=pikera")
        just.append(f"GPU Navi détecté ({gpu['text']}) → agdpmod=pikera")
    if gpu["nvidia_unsupported"] and gpu["intel_igpu"]:
        boot_args.append("-wegnoegpu")
        just.append("NVIDIA non supporté + iGPU Intel → -wegnoegpu, "
                    "affichage sur iGPU")
    if family in ("ivy-bridge", "haswell"):
        warn.append("plateforme ancienne : framebuffer iGPU et "
                    "root patches OCLP probablement requis selon macOS")
    ssdt = [d.name for d in decide_acpi(hw, entry) if not d.warning]
    return ConfigProfile(
        vendor=vendor, smbios=smbios, boot_args=boot_args,
        kernel_quirks={
            "AppleCpuPmCfgLock": family in ("ivy-bridge", "haswell"),
            "AppleXcpmCfgLock": family not in ("ivy-bridge",),
            "CustomSMBIOSGuid": False, "DisableIoMapper": True,
            "PanicNoKextDump": True, "PowerTimeoutKernelPanic": True,
            "ProvideCurrentCpuInfo": False, "XhciPortLimit": False},
        booter_quirks=booter, uefi_quirks=uefi, ssdt=ssdt,
        amd_kernel_patches=False, justifications=just, warnings=warn)


def _fetch_bytes(url: str) -> bytes:
    request = urllib.request.Request(
        url, headers={"User-Agent": "PTech-EFI-Creator"})
    with urllib.request.urlopen(request) as response:
        return response.read()


def apply_config_profile(esp: Path, profile: ConfigProfile, hw: Hardware,
                         log=print, fetcher=None,
                         acpi_decisions=None) -> dict:
    """Applique SMBIOS/boot-args/quirks/SSDT/patches AMD au config.plist.

    SSDT compilés Dortania épinglés (signature AML vérifiée), patches
    AMD Vanilla épinglés avec nombre de cœurs injecté. fetcher
    injectable pour les tests (aucun réseau).
    """
    import plistlib
    fetch = fetcher or _fetch_bytes
    config_path = esp / "EFI" / "OC" / "config.plist"
    with config_path.open("rb") as handle:
        config = plistlib.load(handle)
    for line in profile.lines():
        log(line)
    generic = (config.setdefault("PlatformInfo", {})
               .setdefault("Generic", {}))
    generic["SystemProductName"] = profile.smbios
    if profile.vendor == "amd":
        config["PlatformInfo"]["UpdateSMBIOSMode"] = "Custom"
    kernel_cfg = config.setdefault("Kernel", {})
    kernel_cfg.setdefault("Quirks", {}).update(profile.kernel_quirks)
    config.setdefault("Booter", {}).setdefault("Quirks", {}).update(
        profile.booter_quirks)
    config.setdefault("UEFI", {}).setdefault("Quirks", {}).update(
        profile.uefi_quirks)
    nvram = (config.setdefault("NVRAM", {}).setdefault("Add", {})
             .setdefault("7C436110-AB2A-4BBB-A880-FE41995C9F82", {}))
    args = [a for a in str(nvram.get("boot-args", "")).split()
            if not a.startswith(("alcid=", "agdpmod="))]
    for token in profile.boot_args:
        if token not in args:
            args.append(token)
    nvram["boot-args"] = " ".join(args)

    installed_ssdt = []
    acpi_dir = esp / "EFI" / "OC" / "ACPI"
    acpi_dir.mkdir(parents=True, exist_ok=True)
    adds = config.setdefault("ACPI", {}).setdefault("Add", [])
    if acpi_decisions is not None:
        for d in acpi_decisions:
            log(f"ACPI décidé automatiquement : {d.line()}")
        ssdt_names = [d.name for d in acpi_decisions if not d.warning]
        # Retirer du config les SSDT désactivés/non décidés par PTech.
        adds[:] = [a for a in adds
                   if a.get("Comment") != "PTech config automatique"
                   or a.get("Path") in ssdt_names]
    else:
        ssdt_names = profile.ssdt
    for name in ssdt_names:
        data = fetch(DORTANIA_ACPI_URL + name)
        if not data.startswith(b"SSDT"):
            raise RuntimeError(f"SSDT invalide (signature AML absente) : {name}")
        (acpi_dir / name).write_bytes(data)
        adds[:] = [a for a in adds if a.get("Path") != name]
        adds.append({"Comment": "PTech config automatique", "Enabled": True,
                     "Path": name})
        installed_ssdt.append(name)
        log(f"SSDT installé : {name} (Dortania épinglé)")

    # DeviceProperties : iGPU + audio layout, Misc.Security coherent.
    devprops = config.setdefault("DeviceProperties", {}).setdefault("Add", {})
    gpu = _gpu_flags(hw.gpus)
    if gpu["intel_igpu"]:
        family = cpu_generation(hw.cpu) or ""
        platform_ids = {"ivy-bridge": 0x01660003, "haswell": 0x0D220003,
                        "broadwell": 0x16260006, "skylake": 0x19120000,
                        "kaby-lake": 0x59120000, "coffee-lake": 0x3E9B0007}
        pid = platform_ids.get(family)
        if pid:
            devprops.setdefault("PciRoot(0x0)/Pci(0x2,0x0)", {}).update({
                "AAPL,ig-platform-id": pid.to_bytes(4, "little"),
                "framebuffer-patch-enable": (1).to_bytes(4, "little")})
            log(f"DeviceProperties iGPU {family} : "
                f"ig-platform-id 0x{pid:08x}")
    if hw.audio_devices:
        devprops.setdefault("PciRoot(0x0)/Pci(0x1f,0x3)", {}).update({
            "layout-id": (1).to_bytes(4, "little")})
    security = config.setdefault("Misc", {}).setdefault("Security", {})
    security.setdefault("Vault", "Optional")
    security.setdefault("SecureBootModel",
                        "Disabled" if profile.vendor == "amd" else "Default")
    security.setdefault("ScanPolicy", 0)
    security.setdefault("AllowSetDefault", True)
    patches_applied = 0
    if profile.amd_kernel_patches:
        raw = fetch(AMD_VANILLA_PATCHES_URL)
        amd = plistlib.loads(raw)["Kernel"]["Patch"]
        existing = kernel_cfg.setdefault("Patch", [])
        existing[:] = [p for p in existing
                       if not str(p.get("Comment", "")).startswith("algrey")]
        for patch in amd:
            patch = dict(patch)
            if "cpuid_cores_per_package" in str(patch.get("Comment", "")):
                if not hw.cpu_cores:
                    log("⚠ patch cœurs AMD Vanilla ignoré : nombre de "
                        "cœurs inconnu, à régler à la main")
                    continue
                replace = bytearray(patch["Replace"])
                replace[1] = hw.cpu_cores
                patch["Replace"] = bytes(replace)
            existing.append(patch)
            patches_applied += 1
        log(f"Patches kernel AMD Vanilla appliqués : {patches_applied} "
            f"(pin {AMD_VANILLA_PIN[:12]}, cœurs={hw.cpu_cores})")
    with config_path.open("wb") as handle:
        plistlib.dump(config, handle, sort_keys=False)
    return {"smbios": profile.smbios, "boot_args": nvram["boot-args"],
            "ssdt": installed_ssdt, "amd_patches": patches_applied}

def _kext_asset_patterns(kext: dict, macos: dict | None) -> list[str]:
    by_macos = kext.get("asset_patterns_by_macos") or {}
    if by_macos:
        if macos is None:
            raise RuntimeError(
                f"{kext['name']} : asset dépend de la version macOS, "
                "version non fournie")
        major = str(macos.get("id", "")).split(".")[0]
        pattern = by_macos.get(str(macos.get("id"))) or by_macos.get(major)
        if not pattern:
            raise RuntimeError(
                f"{kext['name']} : aucun asset officiel pour macOS "
                f"{macos.get('id')} (versions connues : "
                f"{', '.join(sorted(by_macos))})")
        return [pattern]
    pattern = kext.get("asset_pattern")
    if pattern:
        return [pattern] if isinstance(pattern, str) else list(pattern)
    return [f"{kext['name']}-*-RELEASE.zip", f"*{kext['name']}*.zip"]


def resolve_kext_asset(kext: dict, macos: dict | None = None,
                       opener=None) -> str:
    """URL de l'asset exact du tag épinglé, via l'API GitHub officielle.

    Sélection par motif exact (asset_pattern du catalogue, par version
    macOS si besoin) : jamais le zip source, jamais un DEBUG, jamais
    le premier asset venu (bug itlwm-v2.3.0.zip sans kext dedans).
    """
    api = (f"https://api.github.com/repos/{kext['repo']}/releases/"
           f"tags/{kext['version']}")
    request = urllib.request.Request(
        api, headers={"Accept": "application/vnd.github+json",
                      "User-Agent": "PTech-EFI-Creator"})
    open_fn = opener or urllib.request.urlopen
    try:
        with open_fn(request) as response:
            release = json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        raise RuntimeError(
            f"{kext['name']} {kext['version']} : HTTP {exc.code} "
            f"{exc.reason} sur {api} (tag/asset introuvable, "
            f"motif {_kext_asset_patterns(kext, macos)})") from exc
    assets = [a for a in release.get("assets", [])
              if a["name"].lower().endswith(".zip")
              and "debug" not in a["name"].lower()
              and "source" not in a["name"].lower()]
    for pattern in _kext_asset_patterns(kext, macos):
        for asset in assets:
            if fnmatch.fnmatch(asset["name"].lower(), pattern.lower()):
                return asset["browser_download_url"]
    available = ", ".join(a["name"] for a in assets) or "aucun"
    raise RuntimeError(
        f"Aucun asset correspondant au motif pour {kext['name']} "
        f"{kext['version']} (assets : {available})")

def _find_kext_bundles(root: Path, name: str) -> list[Path]:
    return sorted(p for p in root.rglob(f"{name}.kext") if p.is_dir())


def add_kext_to_config(esp: Path, bundle_name: str,
                       min_kernel: str = "", max_kernel: str = "") -> dict:
    """Ajoute/remplace l'entrée Kernel.Add du kext dans config.plist."""
    import plistlib
    config_path = esp / "EFI" / "OC" / "config.plist"
    with config_path.open("rb") as handle:
        config = plistlib.load(handle)
    bundle = esp / "EFI" / "OC" / "Kexts" / bundle_name
    executable = bundle_name.removesuffix(".kext")
    has_exec = (bundle / "Contents" / "MacOS" / executable).is_file()
    entry = {
        "Arch": "Any", "BundlePath": bundle_name, "Comment": "PTech",
        "Enabled": True,
        "ExecutablePath": f"Contents/MacOS/{executable}" if has_exec else "",
        "MaxKernel": max_kernel, "MinKernel": min_kernel,
        "PlistPath": "Contents/Info.plist",
    }
    adds = config.setdefault("Kernel", {}).setdefault("Add", [])
    adds[:] = [a for a in adds if a.get("BundlePath") != bundle_name]
    # Lilu toujours en premier.
    if bundle_name == "Lilu.kext":
        adds.insert(0, entry)
    else:
        adds.append(entry)
    with config_path.open("wb") as handle:
        plistlib.dump(config, handle, sort_keys=False)
    return entry


def install_kexts(esp: Path, entry: dict, log=print, wifi: bool = False,
                  ethernet: bool = True,
                  decisions: list[KextDecision] | None = None) -> list[dict]:
    """Télécharge les kexts décidés et les injecte dans l'EFI."""
    if entry["id"].startswith("27"):
        log("Golden Gate : kexts fournis par les packs hao de l'image, "
            "sélection Acidanthera non appliquée.")
        return []
    cache = cache_dir() / "kexts"
    cache.mkdir(parents=True, exist_ok=True)
    installed = []
    if decisions is None:
        decisions = [KextDecision(k["name"], k["role"], kext=k)
                     for k in kexts_for_macos(entry, wifi=wifi,
                                              ethernet=ethernet)]
    asset_cache: dict[tuple, str] = {}
    for decision in decisions:
        if decision.kext is None:
            continue
        kext = decision.kext
        log(f"Kext décidé : {decision.line()}")
        cache_key = (kext["repo"], kext["version"],
                     tuple(_kext_asset_patterns(kext, entry)))
        url = asset_cache.get(cache_key)
        if url is None:
            url = resolve_kext_asset(kext, macos=entry)
            asset_cache[cache_key] = url
        else:
            log(f"Cache partagé : {Path(urllib.parse.urlparse(url).path).name} "
                f"(même asset que le kext précédent)")
        zip_path = cache / Path(urllib.parse.urlparse(url).path).name
        if not zip_path.is_file():
            _download_unverified(url, zip_path, log)
        extract_dir = cache / zip_path.name.removesuffix(".zip")
        if not extract_dir.is_dir():
            extract_zip(zip_path, extract_dir, log)
        bundles = _find_kext_bundles(extract_dir, kext["name"])
        if not bundles:
            raise RuntimeError(
                f"{kext['name']}.kext introuvable dans {zip_path.name}")
        dest = esp / "EFI" / "OC" / "Kexts" / f"{kext['name']}.kext"
        if dest.exists():
            shutil.rmtree(dest)
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copytree(bundles[0], dest)
        add_kext_to_config(esp, dest.name, kext["min_kernel"],
                           kext["max_kernel"])
        log(f"Kext installé : {kext['name']} {kext['version']} "
            f"({kext['role']})")
        installed.append({**kext, "reason": decision.reason})
    for note in KEXT_NOTES:
        log("Note : " + note)
    return installed


# --- générateur d'injecteur kext codeless ----------------------------
# Base : un Info.plist seul, sans code. Il fait matcher le driver
# Apple existant sur un device-id non reconnu et injecte les
# propriétés (spoof device-id, ig-platform-id, framebuffer).
# Ce n'est pas un driver : si le GPU n'a pas de driver compatible
# ou pas de Metal, l'injecteur ne créera ni l'un ni l'autre.

INJECTOR_PROFILES = {
    "celeron-1000m": {
        "label": "Intel HD Graphics (Celeron 1000M, Ivy Bridge, sans numéro)",
        "device_id": 0x0156, "spoof_id": 0x0166,
        "spoof_label": "HD 4000",
        "ig_platform_id": 0x01660003,
        "warning": "GPU Ivy Bridge bas de gamme : pas de Metal, "
                   "accélération non garantie, patch framebuffer "
                   "WhateverGreen peut être nécessaire. Cible "
                   "réaliste : Ventura/Sequoia via OCLP, pas Golden Gate.",
    },
}


def make_gpu_injector(dest_dir: Path, profile_id: str = "celeron-1000m",
                      log=print) -> Path:
    """Crée PTechIntelHDInjector.kext (codeless) depuis la base."""
    import plistlib
    profile = INJECTOR_PROFILES[profile_id]
    bundle = dest_dir / "PTechIntelHDInjector.kext"
    contents = bundle / "Contents"
    contents.mkdir(parents=True, exist_ok=True)
    device_id = profile["device_id"]
    spoof = profile["spoof_id"]
    info = {
        "CFBundleDevelopmentRegion": "en",
        "CFBundleIdentifier": "com.pamplemouche.PTechIntelHDInjector",
        "CFBundleInfoDictionaryVersion": "6.0",
        "CFBundleName": "PTechIntelHDInjector",
        "CFBundlePackageType": "KEXT",
        "CFBundleShortVersionString": "1.0.0",
        "CFBundleVersion": "1.0.0",
        "IOKitPersonalities": {
            "PTechIntelHD": {
                "CFBundleIdentifier": "com.apple.driver.AppleIntelFramebufferCapri",
                "IOClass": "AppleIntelFramebuffer",
                "IONameMatch": "display",
                "IOPCIPrimaryMatch": f"0x{device_id:04x}8086",
                "IOProbeScore": 2000,
                "IOProviderClass": "IOPCIDevice",
                "model": profile["label"],
                "device-id": spoof.to_bytes(4, "little"),
                "AAPL,ig-platform-id": profile["ig_platform_id"].to_bytes(4, "little"),
                "framebuffer-patch-enable": (1).to_bytes(4, "little"),
                "framebuffer-stolenmem": (0x01300000).to_bytes(4, "little"),
                "framebuffer-fbmem": (0x00900000).to_bytes(4, "little"),
                "hda-gfx": "onboard-1",
            },
        },
        "OSBundleRequired": "Root",
    }
    with (contents / "Info.plist").open("wb") as handle:
        plistlib.dump(info, handle, sort_keys=False)
    log(f"Injecteur créé : {bundle.name} — {profile['label']}, "
        f"device-id 0x{device_id:04x} spoofé en 0x{spoof:04x} "
        f"({profile['spoof_label']})")
    log("Attention : " + profile["warning"])
    return bundle


def make_mce_disabler(dest_dir: Path, log=print) -> Path:
    """AppleMCEReporterDisabler.kext codeless (CPU AMD) : personalities
    IOService qui prennent la categorie de matching de
    AppleIntelMCEReporter, sans code."""
    import plistlib
    bundle = dest_dir / "AppleMCEReporterDisabler.kext"
    contents = bundle / "Contents"
    contents.mkdir(parents=True, exist_ok=True)
    def personality(category):
        return {"CFBundleIdentifier": "com.apple.driver.AppleIntelMCEReporter",
                "IOClass": "IOService", "IOMatchCategory": category,
                "IOProbeScore": 5000, "IOProviderClass": "IOResources",
                "IOResourceMatch": "IOKit"}
    info = {
        "CFBundleDevelopmentRegion": "en",
        "CFBundleIdentifier": "org.xlnc.disabler.MCEReporter",
        "CFBundleInfoDictionaryVersion": "6.0",
        "CFBundleName": "AppleMCEReporterDisabler",
        "CFBundlePackageType": "KEXT",
        "CFBundleShortVersionString": "1.2", "CFBundleVersion": "1.2",
        "IOKitPersonalities": {
            "DisableMCEInterruptController":
                personality("AppleIntelMCEInterruptController"),
            "DisableMCEReporter": personality("AppleIntelMCEReporter"),
        },
        "OSBundleRequired": "Root",
    }
    with (contents / "Info.plist").open("wb") as handle:
        plistlib.dump(info, handle, sort_keys=False)
    log("Injecteur créé : AppleMCEReporterDisabler.kext (codeless, CPU AMD)")
    return bundle


def install_injector(esp: Path, profile_id: str = "celeron-1000m",
                     log=print) -> Path:
    kexts_dir = esp / "EFI" / "OC" / "Kexts"
    if profile_id == "apple-mce-disabler":
        bundle = make_mce_disabler(kexts_dir, log)
        add_kext_to_config(esp, bundle.name, min_kernel="19.0.0")
        return bundle
    if profile_id == "cpufriend-data":
        bundle = make_cpufriend_data(kexts_dir, log)
        add_kext_to_config(esp, bundle.name)
        return bundle
    bundle = make_gpu_injector(kexts_dir, profile_id, log)
    add_kext_to_config(esp, bundle.name)
    return bundle


# --- SMBIOS / verification finale ------------------------------------
# Serie generee au format Apple (jamais copiee d'un vrai Mac) :
# lieu + annee + semaine + unite + code modele. A verifier comme
# non attribuee (checkcoverage) avant iServices.

SMBIOS_MODEL_CODES = {
    "MacBookPro9,2": "DTY3", "MacBookPro11,1": "FR9R",
    "MacBookPro12,1": "FVH3", "MacBookPro13,1": "GTDY",
    "MacBookPro14,1": "HV2F", "MacBookPro15,2": "L4N3",
    "MacBookPro16,2": "M9N3", "iMac13,2": "DNHJ", "iMac14,2": "F8J2",
    "iMac16,2": "GG7F", "iMac17,1": "GG7L", "iMac18,3": "J1G8",
    "iMac19,1": "JV3Q", "iMacPro1,1": "HX87", "MacPro7,1": "P7QM",
    "Macmini8,1": "JYVX",
}
_SERIAL_CHARS = "0123456789ABCDEFGHJKLMNPQRSTUVWXYZ"


def generate_smbios(model: str, rng=None) -> dict:
    """SMBIOS complet genere : serie, MLB, UUID, ROM."""
    import random as _random
    import uuid as _uuid
    r = rng or _random.SystemRandom()
    code = SMBIOS_MODEL_CODES.get(model, "XXXX")
    year = r.choice("CDFGHJKLMNPQRSTVWXYZ")
    week = r.choice(_SERIAL_CHARS)
    unit = "".join(r.choice(_SERIAL_CHARS) for _ in range(3))
    serial = f"C02{year}{week}{unit}{code}"[:12].ljust(12, "0")
    mlb = serial[:5] + "".join(r.choice(_SERIAL_CHARS) for _ in range(8)) + code
    rom = bytes([0x02] + [r.randrange(256) for _ in range(5)])
    return {"model": model, "serial": serial, "mlb": mlb[:17],
            "uuid": str(_uuid.UUID(int=r.getrandbits(128), version=4)).upper(),
            "rom": rom.hex(),
            "warning": "Serie generee aleatoirement, jamais copiee d'un "
                       "vrai Mac : verifier qu'elle n'est pas attribuee "
                       "(checkcoverage.apple.com) avant iServices, "
                       "regenerer si elle l'est."}


def apply_smbios(esp: Path, smbios: dict, log=print) -> dict:
    import plistlib
    config_path = esp / "EFI" / "OC" / "config.plist"
    with config_path.open("rb") as handle:
        config = plistlib.load(handle)
    generic = (config.setdefault("PlatformInfo", {})
               .setdefault("Generic", {}))
    generic.update({
        "SystemProductName": smbios["model"],
        "SystemSerialNumber": smbios["serial"],
        "MLB": smbios["mlb"],
        "SystemUUID": smbios["uuid"],
        "ROM": bytes.fromhex(smbios["rom"]),
        "SpoofVendor": True,
    })
    with config_path.open("wb") as handle:
        plistlib.dump(config, handle, sort_keys=False)
    log(f"SMBIOS genere : {smbios['model']} serie {smbios['serial']} "
        f"MLB {smbios['mlb']}")
    log("Attention : " + smbios["warning"])
    return smbios


def make_cpufriend_data(dest_dir: Path, log=print) -> Path:
    """CPUFriendDataProvider codeless basique (vectors generiques)."""
    import plistlib
    bundle = dest_dir / "CPUFriendDataProvider.kext"
    contents = bundle / "Contents"
    contents.mkdir(parents=True, exist_ok=True)
    info = {
        "CFBundleDevelopmentRegion": "en",
        "CFBundleIdentifier": "org.vanilla.driver.CPUFriendDataProvider",
        "CFBundleInfoDictionaryVersion": "6.0",
        "CFBundleName": "CPUFriendDataProvider",
        "CFBundlePackageType": "KEXT",
        "CFBundleShortVersionString": "1.0.0",
        "CFBundleVersion": "1.0.0",
        "IOKitPersonalities": {
            "CPUFriendDataProvider": {
                "CFBundleIdentifier": "com.apple.driver.AppleACPIPlatform",
                "IOClass": "AppleACPICPU",
                "IONameMatch": "processor",
                "IOProbeScore": 1100,
                "IOProviderClass": "IOACPIPlatformDevice",
                "cf-frequency-data": b"<?xml version=\"1.0\"?>"
                                     b"<plist><dict/></plist>",
            },
        },
        "OSBundleRequired": "Root",
    }
    with (contents / "Info.plist").open("wb") as handle:
        plistlib.dump(info, handle, sort_keys=False)
    log("CPUFriendDataProvider basique genere (a affiner)")
    return bundle


def verify_efi(esp: Path) -> dict:
    """Verification interne type ocvalidate : fichiers references
    presents, ordre Lilu, SMBIOS, BOOT. Rapport pret/a verifier."""
    import plistlib
    errors, warnings, oks = [], [], []
    oc = esp / "EFI" / "OC"
    if (esp / "EFI" / "BOOT" / "BOOTx64.efi").is_file():
        oks.append("EFI/BOOT/BOOTx64.efi present")
    else:
        errors.append("EFI/BOOT/BOOTx64.efi absent : firmware sans cible")
    if (oc / "OpenCore.efi").is_file():
        oks.append("OpenCore.efi present")
    else:
        errors.append("OpenCore.efi absent")
    config_path = oc / "config.plist"
    if not config_path.is_file():
        errors.append("config.plist absent")
        return {"ready": False, "errors": errors, "warnings": warnings,
                "ok": oks}
    try:
        with config_path.open("rb") as handle:
            config = plistlib.load(handle)
        oks.append("config.plist lisible")
    except Exception as exc:
        errors.append(f"config.plist illisible : {exc}")
        return {"ready": False, "errors": errors, "warnings": warnings,
                "ok": oks}
    for drv in config.get("UEFI", {}).get("Drivers", []):
        path = drv.get("Path", "") if isinstance(drv, dict) else str(drv)
        if path and not (oc / "Drivers" / path).is_file():
            errors.append(f"driver reference absent : {path}")
    adds = [a for a in config.get("Kernel", {}).get("Add", [])
            if a.get("Enabled", True)]
    for add in adds:
        bundle = oc / "Kexts" / add.get("BundlePath", "")
        if not bundle.is_dir():
            errors.append(f"kext reference absent : {add.get('BundlePath')}")
        elif not (bundle / "Contents" / "Info.plist").is_file():
            errors.append(f"kext sans Info.plist : {add.get('BundlePath')}")
    names = [a.get("BundlePath", "") for a in adds]
    if "Lilu.kext" in names and names.index("Lilu.kext") != 0:
        warnings.append("Lilu n'est pas le premier kext")
    elif "Lilu.kext" in names:
        oks.append("Lilu en premier")
    if "VirtualSMC.kext" in names:
        for plugin in ("SMCProcessor.kext", "SMCSuperIO.kext",
                       "SMCAMDProcessor.kext"):
            if plugin in names and names.index(plugin) < names.index(
                    "VirtualSMC.kext"):
                warnings.append(f"{plugin} avant VirtualSMC")
    for add in config.get("ACPI", {}).get("Add", []):
        if add.get("Enabled", True) and not (
                oc / "ACPI" / add.get("Path", "")).is_file():
            errors.append(f"SSDT reference absent : {add.get('Path')}")
    generic = config.get("PlatformInfo", {}).get("Generic", {})
    if generic.get("SystemSerialNumber"):
        oks.append(f"SMBIOS {generic.get('SystemProductName')} "
                   f"serie {generic['SystemSerialNumber']}")
    else:
        warnings.append("SMBIOS sans numero de serie (iServices KO)")
    if any("UTBDefault" in n for n in names):
        warnings.append("USB : UTBDefault temporaire, mapping UTBMap "
                        "a faire sur la machine reelle")
    return {"ready": not errors, "errors": errors,
            "warnings": warnings, "ok": oks}


def verification_lines(report: dict) -> list[str]:
    lines = ["=== Verification EFI ==="]
    lines += [f"OK : {o}" for o in report["ok"]]
    lines += [f"ERREUR : {e}" for e in report["errors"]]
    lines += [f"A verifier : {w}" for w in report["warnings"]]
    lines.append("Pret a booter" if report["ready"] else
                 "PAS pret : corriger les erreurs ci-dessus")
    return lines


# ---------------------------------------------------------------------- GUI
#
# Interface sombre moderne, cartes : hardware, cible DÉCIDÉE
# automatiquement, options EFI visibles mais secondaires, journal
# + progression. Override modèle en carte Avancé, jamais par défaut.

def run_gui(catalog: dict) -> int:
    """Interface moderne sombre : cartes hardware / cible décidée /
    options / journal, progression, travail en thread (l'UI ne gèle
    plus pendant téléchargements et génération). La décision
    automatique reste le parcours par défaut ; les options et
    l'override modèle sont secondaires mais visibles."""
    import queue
    import threading
    import tkinter as tk
    from tkinter import filedialog, messagebox, ttk

    BG, CARD, CARD2 = "#0a0d12", "#141a22", "#1d2530"
    SIDEBAR, BORDER = "#0e1219", "#26313f"
    TEXT, MUTED, ACCENT = "#eef3f8", "#93a3b5", "#5b8cff"
    ACCENT2 = "#8b5cf6"
    GREEN, AMBER, RED = "#34d399", "#fbbf24", "#f87171"
    FONT = "Segoe UI" if platform.system() == "Windows" else "DejaVu Sans"

    if platform.system() == "Linux" and not (
            os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY")):
        print("ERREUR : pas d'affichage graphique (DISPLAY absent). "
              "Utilise la CLI, ex. PTech-EFI-Creator --detect, "
              "ou lance depuis ta session graphique.", file=sys.stderr)
        return 2
    root = tk.Tk()
    root.title(f"{APP_NAME} {VERSION}")
    root.geometry("1060x820")
    root.minsize(940, 720)
    root.configure(bg=BG)

    style = ttk.Style(root)
    try:
        style.theme_use("clam")
    except tk.TclError:
        pass
    style.configure("TCombobox", fieldbackground=CARD2, background=CARD2,
                    foreground=TEXT, arrowcolor=TEXT)
    style.configure("TSpinbox", fieldbackground=CARD2, background=CARD2,
                    foreground=TEXT, arrowcolor=TEXT)
    style.configure("Horizontal.TProgressbar", background=ACCENT,
                    troughcolor=CARD2, bordercolor=BORDER, thickness=8)
    for wname in ("TCombobox", "TSpinbox"):
        style.map(wname, fieldbackground=[("readonly", CARD2)],
                  foreground=[("readonly", TEXT)])
        style.configure(wname, bordercolor=BORDER, relief="flat",
                        padding=6, font=(FONT, 10))
    style.configure("Vertical.TScrollbar", background=CARD2,
                    troughcolor=BG, bordercolor=BG, arrowcolor=MUTED)
    root.option_add("*TCombobox*Listbox.background", CARD2)
    root.option_add("*TCombobox*Listbox.foreground", TEXT)
    root.option_add("*TCombobox*Listbox.selectBackground", ACCENT)

    hw = detect_hardware()
    state = {"proposal": decide_target(hw, catalog), "busy": False}
    events: queue.Queue = queue.Queue()

    def card(parent, title):
        outer = tk.Frame(parent, bg=BORDER, padx=1, pady=1)
        frame = tk.Frame(outer, bg=CARD, padx=16, pady=12)
        frame.pack(fill="both", expand=True)
        head = tk.Frame(frame, bg=CARD)
        head.pack(fill="x", pady=(0, 8))
        tk.Frame(head, bg=ACCENT, width=3, height=14).pack(side="left",
                                                           padx=(0, 8))
        tk.Label(head, text=title, bg=CARD, fg=TEXT,
                 font=(FONT, 9, "bold")).pack(side="left")
        # les enfants se packent dans frame ; outer porte la bordure fine
        frame.outer = outer  # type: ignore[attr-defined]
        return frame

    def pack_card(frame, **kw):
        frame.outer.pack(**kw)

    def label(parent, text, size=10, color=TEXT, bold=False, **kw):
        return tk.Label(parent, text=text, bg=parent["bg"], fg=color,
                        font=(FONT, size, "bold" if bold else "normal"),
                        justify="left", anchor="w", **kw)

    def button(parent, text, command, primary=False):
        btn = tk.Button(
            parent, text=text, command=command, relief="flat", cursor="hand2",
            borderwidth=0, highlightthickness=0,
            font=(FONT, 11, "bold" if primary else "normal"),
            bg=ACCENT if primary else CARD2,
            fg="#ffffff" if primary else TEXT,
            activebackground=ACCENT2 if primary else "#283444",
            activeforeground="#ffffff", padx=18, pady=10,
            disabledforeground=MUTED)
        base = ACCENT if primary else CARD2
        hover = ACCENT2 if primary else "#283444"
        btn.bind("<Enter>", lambda _e: btn.configure(bg=hover)
                 if str(btn["state"]) == "normal" else None)
        btn.bind("<Leave>", lambda _e: btn.configure(bg=base))
        return btn

    def check(parent, text, variable):
        return tk.Checkbutton(
            parent, text=text, variable=variable, bg=CARD, fg=TEXT,
            selectcolor=ACCENT, activebackground=CARD, activeforeground=TEXT,
            font=(FONT, 10), anchor="w", pady=3, cursor="hand2")

    # --- sidebar -------------------------------------------------------
    sidebar = tk.Frame(root, bg=SIDEBAR, width=196)
    sidebar.pack(side="left", fill="y")
    sidebar.pack_propagate(False)
    logo = tk.Canvas(sidebar, width=52, height=52, bg=SIDEBAR,
                     highlightthickness=0)
    logo.pack(anchor="w", padx=20, pady=(22, 6))
    logo.create_oval(2, 2, 50, 50, fill=ACCENT, outline="")
    logo.create_text(26, 27, text="P", fill="#ffffff",
                     font=(FONT, 24, "bold"))
    label(sidebar, "PTech", size=19, bold=True).pack(anchor="w", padx=20)
    label(sidebar, "EFI Creator", size=11, color=MUTED).pack(
        anchor="w", padx=20, pady=(0, 4))
    label(sidebar, f"v{VERSION}", size=9, color=ACCENT).pack(
        anchor="w", padx=20, pady=(0, 22))
    for nav in ("Hardware", "Cible", "macOS", "Kexts décidés",
                "Drivers décidés", "ACPI décidés", "Options", "Journal"):
        item = label(sidebar, nav, size=10, color=MUTED)
        item.pack(anchor="w", padx=20, pady=5)
    label(sidebar, f"OpenCore {OPENCORE_VERSION}\nGolden Gate",
          size=9, color=MUTED).pack(side="bottom", anchor="w",
                                     padx=20, pady=20)

    main_area = tk.Frame(root, bg=BG)
    main_area.pack(side="left", fill="both", expand=True)
    header = tk.Frame(main_area, bg=BG)
    header.pack(fill="x", padx=22, pady=(18, 10))
    label(header, "Créer ton EFI", size=20, bold=True).pack(side="left")
    label(header, "  décision automatique, kexts automatiques",
          size=10, color=MUTED).pack(side="left", pady=(8, 0))

    body = tk.Frame(main_area, bg=BG)
    body.pack(fill="both", expand=True, padx=22, pady=(0, 16))
    left = tk.Frame(body, bg=BG)
    left.pack(side="left", fill="both", expand=True, padx=(0, 8))
    right_wrap = tk.Frame(body, bg=BG, width=356)
    right_wrap.pack(side="right", fill="y", padx=(8, 0))
    right_wrap.pack_propagate(False)
    right_canvas = tk.Canvas(right_wrap, bg=BG, highlightthickness=0,
                             width=340)
    right_scroll = ttk.Scrollbar(right_wrap, orient="vertical",
                                 command=right_canvas.yview,
                                 style="Vertical.TScrollbar")
    right_canvas.configure(yscrollcommand=right_scroll.set)
    right_canvas.pack(side="left", fill="both", expand=True)
    right_scroll.pack(side="right", fill="y")
    right = tk.Frame(right_canvas, bg=BG, width=340)
    right_window = right_canvas.create_window((0, 0), window=right,
                                              anchor="nw", width=340)
    right.bind("<Configure>", lambda _e: right_canvas.configure(
        scrollregion=right_canvas.bbox("all")))
    right_canvas.bind("<Configure>", lambda e: right_canvas.itemconfigure(
        right_window, width=e.width))

    # --- carte hardware ----------------------------------------------
    hw_card = card(left, "HARDWARE DÉTECTÉ")
    pack_card(hw_card, fill="x", pady=(0, 10))
    if hw.available:
        rows = [("Modèle SMBIOS", hw.smbios_model or "inconnu"),
                ("Fabricant", hw.manufacturer or "inconnu"),
                ("CPU", hw.cpu or "inconnu"),
                ("GPU", ", ".join(hw.gpus) or "inconnu"),
                ("Carte mère", hw.motherboard or "inconnue"),
                ("RAM", f"{hw.ram_gb:.1f} Gio" if hw.ram_gb else "inconnue"),
                ("Audio", ", ".join(hw.audio_devices or []) or "inconnu"),
                ("Réseau", ", ".join(hw.network_devices or []) or "inconnu")]
    else:
        rows = [("Détection", hw.reason)]
    for name, value in rows:
        row = tk.Frame(hw_card, bg=CARD)
        row.pack(fill="x", pady=1)
        label(row, name, size=9, color=MUTED).pack(side="left")
        label(row, value, size=10).pack(side="right")

    # --- carte cible décidée ------------------------------------------
    target_card = card(left, "CIBLE DÉCIDÉE AUTOMATIQUEMENT")
    pack_card(target_card, fill="x", pady=(0, 10))
    target_title = label(target_card, "", size=15, bold=True)
    target_title.pack(anchor="w")
    status_label = label(target_card, "", size=10, bold=True)
    status_label.pack(anchor="w", pady=(2, 4))
    justification_label = label(target_card, "", size=10, color=MUTED,
                                wraplength=460)
    justification_label.pack(anchor="w", fill="x")
    warning_label = label(target_card, "", size=10, color=AMBER,
                          wraplength=460)
    warning_label.pack(anchor="w", fill="x", pady=(4, 0))

    # --- sortie + actions ---------------------------------------------
    out_card = card(left, "DOSSIER DE SORTIE")
    pack_card(out_card, fill="x", pady=(0, 10))
    out_var = tk.StringVar(value=str(Path.home() / "PTech-EFI"))
    out_row = tk.Frame(out_card, bg=CARD)
    out_row.pack(fill="x")
    tk.Entry(out_row, textvariable=out_var, bg=CARD2, fg=TEXT,
             insertbackground=TEXT, relief="flat", highlightthickness=1,
             highlightbackground=BORDER, highlightcolor=ACCENT,
             font=(FONT, 10)).pack(side="left", fill="x", expand=True,
                                    ipady=6, padx=(0, 8))
    button(out_row, "Parcourir…",
           lambda: out_var.set(filedialog.askdirectory() or out_var.get())
           ).pack(side="right")

    actions = tk.Frame(left, bg=BG)
    actions.pack(fill="x", pady=(2, 10))

    # --- journal + progression ----------------------------------------
    log_card = card(left, "JOURNAL")
    pack_card(log_card, fill="both", expand=True)
    log_wrap = tk.Frame(log_card, bg=CARD)
    log_wrap.pack(fill="both", expand=True)
    log_box = tk.Text(log_wrap, height=8, wrap="word", bg="#070a0e",
                      fg="#c9d4df", relief="flat", font=("Consolas", 9),
                      padx=10, pady=8, insertbackground=TEXT)
    log_scroll = ttk.Scrollbar(log_wrap, orient="vertical",
                               command=log_box.yview,
                               style="Vertical.TScrollbar")
    log_box.configure(yscrollcommand=log_scroll.set)
    log_box.pack(side="left", fill="both", expand=True)
    log_scroll.pack(side="right", fill="y")
    progress = ttk.Progressbar(log_card, mode="indeterminate",
                               style="Horizontal.TProgressbar")
    progress.pack(fill="x", pady=(8, 0))

    # --- version macOS + kexts + BaseSystem ---------------------------
    mac_card = card(right, "VERSION macOS")
    pack_card(mac_card, fill="x", pady=(0, 10))
    macos_var = tk.StringVar(value=macos_label(MACOS_VERSIONS[-1]))
    ttk.Combobox(mac_card, textvariable=macos_var, state="readonly",
                 values=[macos_label(e) for e in MACOS_VERSIONS]
                 ).pack(fill="x", pady=(0, 4))
    macos_warn = label(mac_card, MACOS_VERSIONS[-1]["warning"], size=8,
                       color=AMBER, wraplength=300)
    macos_warn.pack(anchor="w", fill="x", pady=(0, 6))
    label(mac_card, "Kexts décidés automatiquement (hardware détecté) :",
          size=9, bold=True).pack(anchor="w", pady=(2, 2))
    kext_list = tk.Frame(mac_card, bg=CARD)
    kext_list.pack(fill="x")
    disabled_vars: dict[str, tk.BooleanVar] = {}
    driver_card = card(right, "DRIVERS UEFI DÉCIDÉS")
    pack_card(driver_card, fill="x", pady=(0, 10))
    driver_list = tk.Frame(driver_card, bg=CARD)
    driver_list.pack(fill="x")
    disabled_driver_vars: dict[str, tk.BooleanVar] = {}
    acpi_card = card(right, "ACPI / SSDT DÉCIDÉS")
    pack_card(acpi_card, fill="x", pady=(0, 10))
    acpi_list = tk.Frame(acpi_card, bg=CARD)
    acpi_list.pack(fill="x")
    disabled_ssdt_vars: dict[str, tk.BooleanVar] = {}

    def current_macos() -> dict:
        for entry in MACOS_VERSIONS:
            if macos_label(entry) == macos_var.get():
                return entry
        return MACOS_VERSIONS[-1]

    def _fill_decisions(frame, decisions, vars_dict, empty_text):
        for child in frame.winfo_children():
            child.destroy()
        vars_dict.clear()
        if not decisions:
            label(frame, empty_text, size=9, color=MUTED,
                  wraplength=300).pack(anchor="w")
            return
        for d in decisions:
            label(frame, f"• {d.line()}", size=9,
                  color=AMBER if d.warning else TEXT,
                  wraplength=300).pack(anchor="w")
            if d.warning:
                continue
            var = tk.BooleanVar(value=False)
            vars_dict[d.name] = var
            check(frame, f"  avancé : désactiver {d.name}",
                  var).pack(fill="x")

    def refresh_kexts() -> None:
        for child in kext_list.winfo_children():
            child.destroy()
        disabled_vars.clear()
        decisions = decide_kexts(hw, current_macos())
        if not decisions:
            label(kext_list, "• aucun Acidanthera (Golden Gate : packs hao)",
                  size=9, color=MUTED, wraplength=300).pack(anchor="w")
        else:
            for line in decide_config(hw, current_macos()).lines():
                label(kext_list, line, size=9, color=ACCENT,
                      wraplength=300).pack(anchor="w")
            for d in decisions:
                label(kext_list, f"• {d.line()}", size=9,
                      color=AMBER if d.warning else TEXT,
                      wraplength=300).pack(anchor="w")
                if d.warning:
                    continue
                var = tk.BooleanVar(value=False)
                disabled_vars[d.name] = var
                check(kext_list, f"  avancé : désactiver {d.name}",
                      var).pack(fill="x")
        try:
            gui_options = current_options()
        except Exception:
            gui_options = EfiOptions(show_picker=True)
        _fill_decisions(driver_list,
                        decide_drivers(hw, current_macos(), gui_options),
                        disabled_driver_vars, "• aucun driver décidé")
        _fill_decisions(acpi_list,
                        decide_acpi(hw, current_macos()),
                        disabled_ssdt_vars, "• aucun SSDT décidé")

    def on_macos_change(*_args) -> None:
        macos_warn.configure(text=current_macos()["warning"])
        refresh_kexts()

    macos_var.trace_add("write", on_macos_change)
    refresh_kexts()

    # --- options (visibles, secondaires) ------------------------------
    opt_card = card(right, "OPTIONS EFI")
    pack_card(opt_card, fill="x", pady=(0, 10))
    verbose_var = tk.BooleanVar(value=False)
    debug_var = tk.BooleanVar(value=False)
    hide_verbose_var = tk.BooleanVar(value=False)
    show_picker_var = tk.BooleanVar(value=True)
    check(opt_card, "Boot verbose (-v)", verbose_var).pack(fill="x")
    check(opt_card, "Debug OpenCore", debug_var).pack(fill="x")
    check(opt_card, "HideVerbose (drivers UEFI)", hide_verbose_var).pack(fill="x")
    check(opt_card, "Afficher le picker", show_picker_var).pack(fill="x")
    show_picker_var.trace_add("write", lambda *_a: refresh_kexts())
    debug_var.trace_add("write", lambda *_a: refresh_kexts())

    def option_row(text):
        row = tk.Frame(opt_card, bg=CARD)
        row.pack(fill="x", pady=(6, 0))
        label(row, text, size=9, color=MUTED).pack(anchor="w")
        return row

    timeout_var = tk.IntVar(value=5)
    ttk.Spinbox(option_row("Timeout picker (secondes)"),
                from_=0, to=600, textvariable=timeout_var,
                width=10).pack(anchor="w", pady=(2, 0))
    sip_var = tk.StringVar(value="unchanged")
    ttk.Combobox(option_row("SIP (csr-active-config)"), textvariable=sip_var,
                 values=["unchanged", "enabled", "partial", "disabled"],
                 state="readonly").pack(fill="x", pady=(2, 0))
    secure_var = tk.StringVar(value="unchanged")
    ttk.Combobox(option_row("SecureBootModel"), textvariable=secure_var,
                 values=["unchanged", "Default", "Disabled"],
                 state="readonly").pack(fill="x", pady=(2, 0))
    scan_var = tk.StringVar(value="all")
    ttk.Combobox(option_row("ScanPolicy (volumes du picker)"),
                 textvariable=scan_var,
                 values=["all", "internal", "external"],
                 state="readonly").pack(fill="x", pady=(2, 0))
    label(opt_card, "Appliquées au config.plist après génération.",
          size=8, color=MUTED).pack(anchor="w", pady=(8, 0))
    smbios_state = {"value": None}
    smbios_label = label(opt_card, "SMBIOS : généré à la génération "
                                   "(série/MLB/UUID/ROM)",
                         size=8, color=MUTED)
    smbios_label.pack(anchor="w", pady=(8, 4))

    def regenerate_smbios() -> None:
        model = decide_config(hw, current_macos()).smbios
        smbios_state["value"] = generate_smbios(model)
        v = smbios_state["value"]
        smbios_label.configure(
            text=f"SMBIOS {v['model']} — série {v['serial']}\n"
                 f"MLB {v['mlb']} — vérifier série non attribuée")
    button(opt_card, "Régénérer le SMBIOS",
           regenerate_smbios).pack(anchor="w")

    def current_options() -> EfiOptions:
        return EfiOptions(
            verbose=bool(verbose_var.get()),
            debug=bool(debug_var.get()),
            hide_verbose=bool(hide_verbose_var.get()),
            show_picker=bool(show_picker_var.get()),
            picker_timeout=int(timeout_var.get()),
            sip=sip_var.get(),
            secure_boot_model=(None if secure_var.get() == "unchanged"
                               else secure_var.get()),
            scan_policy=scan_var.get(),
        ).validate()

    # --- avancé : override modèle --------------------------------------
    adv_card = card(right, "AVANCÉ — FORCER UN MODÈLE")
    pack_card(adv_card, fill="x")
    labels = [f"{e['model']} — {e['name']} [{e['status']}]"
              for e in catalog["models"]]
    combo = ttk.Combobox(adv_card, values=labels, state="readonly")
    if state["proposal"].entry:
        combo.current(catalog["models"].index(state["proposal"].entry))
    combo.pack(fill="x", pady=(0, 8))

    def log(message: str) -> None:
        log_box.insert("end", str(message) + "\n")
        log_box.see("end")

    def refresh() -> None:
        proposal = state["proposal"]
        if proposal.entry:
            target_title.configure(
                text=f"{proposal.entry['model']} — {proposal.entry['name']}")
            status = proposal.entry["status"]
            color = {"proven": GREEN, "untested": AMBER,
                     "blocked": RED}.get(status, MUTED)
            status_label.configure(
                text=f"● {status}" + (" · décision automatique"
                                       if proposal.kind != "manuel"
                                       else " · modèle forcé (avancé)"),
                fg=color)
        else:
            target_title.configure(text="Aucune cible")
            status_label.configure(text="● hardware non supporté", fg=RED)
        justification_label.configure(text=proposal.justification)
        warning_label.configure(text=proposal.warning)
        usable = (proposal.entry is not None and not proposal.blocked
                  and not state["busy"])
        for btn in action_buttons:
            btn.configure(state="normal" if usable else "disabled")

    def current_entry() -> dict | None:
        proposal = state["proposal"]
        entry = proposal.entry
        if entry is None or proposal.blocked:
            messagebox.showerror(APP_NAME, proposal.warning or
                                 "Aucune cible utilisable.")
            return None
        if entry["status"] == "blocked" and not messagebox.askyesno(
                APP_NAME,
                f"{entry['model']} est hors périmètre "
                f"({entry.get('note', 'bloqué')}).\n"
                "Continuer quand même, en connaissance de cause ?"):
            return None
        return entry

    def run_work(kind: str) -> None:
        entry = None if kind == "basesystem" else current_entry()
        if (entry is None and kind != "basesystem") or state["busy"]:
            return
        try:
            options = current_options()
        except (ValueError, tk.TclError) as exc:
            messagebox.showerror(APP_NAME, f"Options invalides : {exc}")
            return
        proposal, out_dir = state["proposal"], Path(out_var.get())
        macos = current_macos()
        state["busy"] = True
        refresh()
        progress.start(12)
        log(f"Options : verbose={options.verbose}, debug={options.debug}, "
            f"picker={options.show_picker}/{options.picker_timeout}s, "
            f"SIP={options.sip}, scan={options.scan_policy}")

        def worker() -> None:
            try:
                if kind == "basesystem":
                    result = download_basesystem(
                        macos, out_dir / "BaseSystem",
                        log=lambda m: events.put(("log", m)))
                    events.put(("done",
                                f"BaseSystem téléchargé depuis Apple :\n"
                                f"{result['dmg']}"))
                elif kind == "prepare":
                    prepare_kit(entry, hw, out_dir,
                                log=lambda m: events.put(("log", m)),
                                proposal=proposal, options=options)
                    events.put(("done",
                                "Kit d'installation préparé : pièces "
                                "vérifiées + EFI.\nCopie le dossier sur le "
                                "Mac et lance finish-on-mac.command."))
                else:
                    generate_efi(entry, hw, out_dir,
                                 log=lambda m: events.put(("log", m)),
                                 proposal=proposal, options=options,
                                 macos=macos, with_kexts=True,
                                 disabled_kexts=[n for n, v in
                                                 disabled_vars.items()
                                                 if v.get()],
                                 disabled_drivers=[n for n, v in
                                                   disabled_driver_vars.items()
                                                   if v.get()],
                                 disabled_ssdt=[n for n, v in
                                                disabled_ssdt_vars.items()
                                                if v.get()],
                                 smbios=smbios_state["value"])
                    events.put(("done",
                                "EFI de base générée.\nRappel : ce n'est pas "
                                "macOS 27 installé, et seule la cible "
                                "MacBookPro9,2 est prouvée."))
            except Exception as exc:  # remonté à l'UI, jamais avalé
                events.put(("error", str(exc)))

        threading.Thread(target=worker, daemon=True).start()

    action_buttons = [
        button(actions, "Créer l'EFI", lambda: run_work("efi"), primary=True),
        button(actions, "Préparer l'installation complète",
               lambda: run_work("prepare"), primary=True),
    ]
    action_buttons[0].pack(side="left", padx=(0, 8))
    action_buttons[1].pack(side="left", padx=(0, 8))
    basesystem_button = button(actions, "Télécharger BaseSystem.dmg",
                               lambda: run_work("basesystem"))
    basesystem_button.pack(side="left")
    action_buttons.append(basesystem_button)

    def on_force() -> None:
        entry = catalog["models"][combo.current()]
        state["proposal"] = decide_target(hw, catalog, override=entry["model"])
        refresh()
        log(f"Override manuel : cible forcée {entry['model']}.")

    def on_auto() -> None:
        state["proposal"] = decide_target(hw, catalog)
        refresh()
        log("Retour à la décision automatique.")

    button(adv_card, "Forcer ce modèle", on_force).pack(fill="x", pady=(0, 6))
    button(adv_card, "Décision automatique", on_auto).pack(fill="x")

    def poll_events() -> None:
        try:
            while True:
                kind, payload = events.get_nowait()
                if kind == "log":
                    log(payload)
                elif kind == "done":
                    state["busy"] = False
                    progress.stop()
                    refresh()
                    messagebox.showinfo(APP_NAME, payload)
                elif kind == "error":
                    state["busy"] = False
                    progress.stop()
                    refresh()
                    log(f"ERREUR : {payload}")
                    messagebox.showerror(APP_NAME, payload)
        except queue.Empty:
            pass
        root.after(120, poll_events)

    refresh()
    log("Prêt. La cible ci-dessus a été décidée automatiquement ; "
        "ajusté les options si besoin, puis lance.")
    root.after(120, poll_events)
    root.mainloop()
    return 0


# ---------------------------------------------------------------------- CLI

def build_parser() -> argparse.ArgumentParser:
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
    parser.add_argument("--macos", default="27.2.1",
                        help="version macOS cible : 13.7, 14.8, 15.7, "
                             "26.7 (Tahoe), 27.2.1 (Golden Gate, hao)")
    parser.add_argument("--list-macos", action="store_true",
                        help="liste les versions macOS et leurs statuts")
    parser.add_argument("--download-basesystem", action="store_true",
                        help="télécharge BaseSystem.dmg depuis Apple "
                             "(macrecovery) pour --macos, dans --out")
    parser.add_argument("--kexts", dest="kexts", action="store_true",
                        default=True,
                        help="kexts automatiques selon hardware détecté "
                             "(défaut, accepté pour compatibilité)")
    parser.add_argument("--no-kexts", dest="kexts", action="store_false",
                        help="ne pas installer de kexts Acidanthera/injecteur")
    parser.add_argument("--disable-kext", action="append", default=[],
                        metavar="NOM",
                        help="AVANCÉ : retirer un kext décidé "
                             "automatiquement (répétable)")
    parser.add_argument("--drivers", dest="drivers", action="store_true",
                        default=True,
                        help="drivers UEFI automatiques selon hardware "
                             "(défaut)")
    parser.add_argument("--no-drivers", dest="drivers",
                        action="store_false",
                        help="ne pas installer de drivers UEFI décidés")
    parser.add_argument("--disable-driver", action="append", default=[],
                        metavar="NOM",
                        help="AVANCÉ : retirer un driver décidé "
                             "(ex. OpenCanopy, répétable)")
    parser.add_argument("--acpi", dest="acpi", action="store_true",
                        default=True,
                        help="SSDT ACPI automatiques selon plateforme "
                             "(défaut)")
    parser.add_argument("--no-acpi", dest="acpi", action="store_false",
                        help="ne pas installer de SSDT décidés")
    parser.add_argument("--disable-ssdt", action="append", default=[],
                        metavar="NOM",
                        help="AVANCÉ : retirer un SSDT décidé "
                             "(ex. SSDT-PNLF, répétable)")
    parser.add_argument("--wifi", action="store_true",
                        help="forcer le kext Wi-Fi Intel (sinon automatique "
                             "si Wi-Fi Intel détecté)")
    parser.add_argument("--injector", choices=["gpu", "none"], default=None,
                        help="gpu = forcer l'injecteur codeless, none = le "
                             "désactiver (sinon automatique si GPU sans "
                             "kext dédié, ex. Celeron 1000M)")
    parser.add_argument("--smbios", action="store_true",
                        help="generer et afficher un SMBIOS complet "
                             "(serie/MLB/UUID/ROM) pour le modele decide")
    parser.add_argument("--regenerate-smbios", action="store_true",
                        help="regenerer le SMBIOS a la generation EFI "
                             "(defaut : genere a chaque generation)")
    parser.add_argument("--version", action="version", version=f"{APP_NAME} {VERSION}")
    parser.add_argument("--verbose", action="store_true", default=None,
                        help="boot verbose (-v dans boot-args)")
    parser.add_argument("--no-verbose", dest="verbose", action="store_false",
                        help="retirer -v des boot-args")
    parser.add_argument("--debug", action="store_true", default=None,
                        help="debug OpenCore (AppleDebug/Panic, debug=0x100)")
    parser.add_argument("--no-debug", dest="debug", action="store_false",
                        help="debug OpenCore désactivé")
    parser.add_argument("--hide-verbose", action="store_true",
                        help="HideVerbose=true sur les drivers UEFI")
    picker = parser.add_mutually_exclusive_group()
    picker.add_argument("--show-picker", dest="show_picker",
                        action="store_true", default=None,
                        help="afficher le picker OpenCore au boot")
    picker.add_argument("--no-picker", dest="show_picker",
                        action="store_false", help="masquer le picker")
    parser.add_argument("--picker-timeout", type=int, default=None,
                        help="timeout du picker en secondes (0-600)")
    parser.add_argument("--sip", choices=list(SIP_VALUES), default="unchanged",
                        help="niveau SIP (csr-active-config)")
    parser.add_argument("--secure-boot-model", default=None,
                        help="Misc.Security.SecureBootModel (ex. Default, Disabled)")
    parser.add_argument("--scan-policy", choices=list(SCAN_POLICIES),
                        default="all",
                        help="volumes scannés par le picker")
    return parser


def options_from_args(args) -> EfiOptions:
    """Options EFI depuis la CLI (défauts = ne pas toucher au builder,
    sauf HideVerbose=false exigé par OpenCore 1.0.8)."""
    return EfiOptions(
        verbose=args.verbose,
        debug=args.debug,
        hide_verbose=bool(args.hide_verbose),
        show_picker=args.show_picker,
        picker_timeout=args.picker_timeout,
        sip=args.sip,
        secure_boot_model=args.secure_boot_model,
        scan_policy=args.scan_policy,
    ).validate()



def _force_utf8():
    # Console Windows cp1252 : les accents et fleches plantaient print().
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass


def main(argv: list[str] | None = None) -> int:
    _force_utf8()
    argv = list(sys.argv[1:] if argv is None else argv)
    if argv[:1] == ["--run-builder"]:
        # Mode caché de l'exe onefile : exécute build-efi.py de hao
        # avec le Python embarqué, arguments transmis tels quels.
        import runpy
        install_builder_stubs()
        script, rest = argv[1], argv[2:]
        sys.argv = [script] + rest
        runpy.run_path(script, run_name="__main__")
        return 0
    args = build_parser().parse_args(argv)

    catalog = load_catalog()
    if args.list_macos:
        for entry in MACOS_VERSIONS:
            print(f"{macos_label(entry):<45} {entry['warning']}")
        return 0
    macos = find_macos(args.macos)
    if macos is None:
        print(f"ERREUR : version macOS inconnue {args.macos} (--list-macos)",
              file=sys.stderr)
        return 2
    if args.download_basesystem:
        out_dir = args.out or Path.cwd() / "PTech-BaseSystem"
        try:
            result = download_basesystem(macos, out_dir, dry_run=args.dry_run)
        except Exception as exc:
            print(f"ERREUR : {exc}", file=sys.stderr)
            return 1
        if not args.dry_run:
            print(f"BaseSystem prêt : {result['dmg']}")
        return 0
    if args.list_models:
        for entry in catalog["models"]:
            print(f"{entry['model']:<16} {entry['status']:<9} {entry['name']}")
        return 0

    # Sans action explicite : interface graphique (les défauts kexts
    # automatiques ne doivent pas forcer le mode terminal).
    if not argv:
        return run_gui(catalog)

    try:
        options = options_from_args(args)
    except ValueError as exc:
        print(f"ERREUR : {exc}", file=sys.stderr)
        return 2
    hw = detect_hardware()
    print(hw.report(), end="")
    # Sans --model : décision automatique. Avec : override explicite.
    proposal = decide_target(hw, catalog, override=args.model)
    entry = proposal.entry
    print(proposal.decision_line())
    print(f"macOS cible : {macos_label(macos)} — {macos['warning']}")
    if args.kexts:
        for d in decide_kexts(hw, macos, disabled=args.disable_kext,
                              force_wifi=args.wifi,
                              force_injector=(args.injector == "gpu")):
            if args.injector == "none" and d.injector:
                continue
            print(f"Kext décidé automatiquement : {d.line()}")
        if macos["id"].startswith("27"):
            print("Kexts : aucun Acidanthera (Golden Gate = packs hao).")
        for line in decide_config(hw, macos).lines():
            print(line)
    else:
        print("Kexts : désactivés (--no-kexts).")
    if args.drivers:
        for d in decide_drivers(hw, macos, options,
                                disabled=args.disable_driver):
            print(f"Driver décidé automatiquement : {d.line()}")
    else:
        print("Drivers UEFI : désactivés (--no-drivers).")
    if args.acpi:
        for d in decide_acpi(hw, macos, disabled=args.disable_ssdt):
            print(f"ACPI décidé automatiquement : {d.line()}")
        if macos["id"].startswith("27"):
            print("ACPI Golden Gate : liste indicative, config hao "
                  "conservée à la génération.")
    else:
        print("ACPI/SSDT : désactivés (--no-acpi).")
    if proposal.justification:
        print(f"Justification : {proposal.justification}")
    if proposal.warning:
        print(f"Attention : {proposal.warning}")
    if args.smbios:
        smbios = generate_smbios(decide_config(hw, macos).smbios)
        for key in ("model", "serial", "mlb", "uuid", "rom"):
            print(f"{key} : {smbios[key]}")
        print("Attention : " + smbios["warning"])
        return 0
    if proposal.blocked or entry is None:
        print("Aucune génération automatique pour ce hardware. "
              "Override avancé possible : --model <modèle> (--list-models).",
              file=sys.stderr)
        return 2
    if args.prepare:
        out_dir = args.out or Path.cwd() / "PTech-kit"
        try:
            prepare_kit(entry, hw, out_dir, dry_run=args.dry_run, proposal=proposal,
                        options=options)
        except Exception as exc:
            print(f"ERREUR : {exc}", file=sys.stderr)
            return 1
        return 0
    if args.detect or args.dry_run:
        print("(dry-run : aucune génération)" if args.dry_run else "(détection seule)")
        return 0
    out_dir = args.out or Path.cwd() / "PTech-EFI"
    try:
        generate_efi(entry, hw, out_dir, proposal=proposal, options=options,
                     macos=macos, with_kexts=args.kexts, wifi=args.wifi,
                     injector=("celeron-1000m" if args.injector == "gpu"
                               else "none" if args.injector == "none"
                               else None),
                     disabled_kexts=args.disable_kext,
                     with_drivers=args.drivers,
                     disabled_drivers=args.disable_driver,
                     with_acpi=args.acpi,
                     disabled_ssdt=args.disable_ssdt)
    except Exception as exc:
        print(f"ERREUR : {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
