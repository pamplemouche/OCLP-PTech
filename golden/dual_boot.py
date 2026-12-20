"""Double boot picker OCLP Classic / PTech-Golden Gate.

Structure générée sur l'ESP (chaque OpenCore reste séparé) :
  EFI/BOOT/BOOTx64.efi      bootstrap -> EFI/OC/OpenCore.efi
  EFI/OC/                   premier picker OpenCore minimal (Entries)
  EFI/OCLP/OpenCore.efi     OCLP Classic (copie, jamais modifié)
  EFI/PTech/OpenCore.efi    PTech / Golden Gate

Le premier picker est OpenCore lui-même : Misc>Entries chainloade les
deux autres OpenCore.efi (doc OpenCore : Entries = device paths).
Aucun binaire tiers, aucun binaire Apple. Sécurité : sauvegarde de
l'EFI existant avant toute écriture, confirmation explicite du
volume ESP, rollback complet, vérification des fichiers.
"""
from __future__ import annotations
import hashlib, json, plistlib, shutil
from pathlib import Path

CONFIRM = "DOUBLE-PICKER"
ENTRIES = (("OCLP Classic (Sequoia)", r"\EFI\OCLP\OpenCore.efi"),
           ("PTech — Golden Gate", r"\EFI\PTech\OpenCore.efi"))

def picker_config(device_prefix: str = "") -> dict:
    """Config du premier picker. device_prefix = device path UEFI de
    l'ESP (ex. PciRoot(...)/HD(1,GPT,<guid>,...)) si connu ; sinon
    chemin relatif, à valider au premier boot sur clé USB."""
    return {
        "Misc": {"Boot": {"ShowPicker": True, "Timeout": 5,
                          "PickerMode": "Builtin", "HideAuxiliary": False},
                 "Entries": [{"Name": n, "Enabled": True, "Auxiliary": False,
                              "Path": device_prefix + p, "Arguments": "",
                              "Comment": "chainload OpenCore séparé",
                              "Flavour": "OpenCore", "TextMode": False}
                             for n, p in ENTRIES],
                 "Security": {"ScanPolicy": 0, "Vault": "Optional",
                              "AllowSetDefault": False}},
        "UEFI": {"Drivers": []},
        "PlatformInfo": {"Generic": {}},
    }

def _sha(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()

def verify_tree(root: Path) -> dict:
    root = Path(root)
    checks = {}
    for rel in ("EFI/BOOT/BOOTx64.efi", "EFI/OC/OpenCore.efi",
                "EFI/OC/config.plist", "EFI/OCLP/OpenCore.efi",
                "EFI/OCLP/config.plist", "EFI/PTech/OpenCore.efi",
                "EFI/PTech/config.plist"):
        f = root / rel
        checks[rel] = f.is_file() and f.stat().st_size > 0
    if checks["EFI/OC/config.plist"]:
        cfg = plistlib.loads((root / "EFI/OC/config.plist").read_bytes())
        names = [e["Name"] for e in cfg["Misc"]["Entries"]]
        checks["entries"] = names == [n for n, _ in ENTRIES]
    return {"ok": all(checks.values()), "checks": checks}

def build_tree(dest: Path, classic_oc: Path, ptech_oc: Path,
               bootx64: Path, picker_opencore: Path,
               device_prefix: str = "") -> dict:
    """Assemble l'arbre dans dest (temp/clé), sans toucher l'ESP."""
    dest, classic_oc, ptech_oc = Path(dest), Path(classic_oc), Path(ptech_oc)
    for src, name in ((classic_oc, "OCLP Classic"), (ptech_oc, "PTech")):
        if not (src / "OpenCore.efi").is_file() or not (src / "config.plist").is_file():
            raise FileNotFoundError(f"{name}: OpenCore.efi/config.plist introuvable dans {src}")
    for f, name in ((bootx64, "BOOTx64.efi"), (picker_opencore, "OpenCore picker")):
        if not Path(f).is_file():
            raise FileNotFoundError(f"{name} introuvable: {f}")
    if (dest / "EFI").exists():
        raise FileExistsError(f"{dest}/EFI existe déjà, refus d'écraser")
    (dest / "EFI/BOOT").mkdir(parents=True)
    (dest / "EFI/OC").mkdir(parents=True)
    shutil.copy2(bootx64, dest / "EFI/BOOT/BOOTx64.efi")
    shutil.copy2(picker_opencore, dest / "EFI/OC/OpenCore.efi")
    (dest / "EFI/OC/config.plist").write_bytes(
        plistlib.dumps(picker_config(device_prefix)))
    shutil.copytree(classic_oc, dest / "EFI/OCLP")
    shutil.copytree(ptech_oc, dest / "EFI/PTech")
    result = verify_tree(dest)
    manifest = {"entries": [n for n, _ in ENTRIES],
                "classic_sha256": _sha(dest / "EFI/OCLP/OpenCore.efi"),
                "ptech_sha256": _sha(dest / "EFI/PTech/OpenCore.efi"),
                "verify": result}
    (dest / "EFI/dual-boot-manifest.json").write_text(
        json.dumps(manifest, indent=2), encoding="utf-8")
    if not result["ok"]:
        raise RuntimeError(f"vérification échouée: {result['checks']}")
    return manifest

def backup_esp(esp_root: Path, backup_dir: Path) -> Path:
    src = Path(esp_root) / "EFI"
    if not src.is_dir():
        raise FileNotFoundError(f"EFI existant introuvable: {src}")
    dest = Path(backup_dir) / "EFI-backup"
    if dest.exists():
        raise FileExistsError(f"sauvegarde déjà présente: {dest}")
    shutil.copytree(src, dest)
    return dest

def install(esp_root: Path, built: Path, backup_dir: Path,
            confirm: str) -> dict:
    """Installe sur l'ESP après sauvegarde. confirm doit valoir
    'DOUBLE-PICKER <nom du volume ESP>' tapé explicitement."""
    esp_root, built = Path(esp_root), Path(built)
    if confirm != f"{CONFIRM} {esp_root.name}":
        raise PermissionError(
            f"confirmation requise: taper exactement '{CONFIRM} {esp_root.name}'")
    if not verify_tree(built)["ok"]:
        raise RuntimeError("arbre construit non vérifié, installation refusée")
    # Toutes les préconditions AVANT la sauvegarde : un refus ne doit
    # pas laisser un EFI-backup qui bloquerait la tentative suivante.
    for sub in ("OCLP", "PTech"):
        if (esp_root / "EFI" / sub).exists():
            raise FileExistsError(f"EFI/{sub} existe déjà sur l'ESP, refus")
    if not (esp_root / "EFI/OC").is_dir():
        raise FileNotFoundError("EFI/OC existant introuvable sur l'ESP, refus")
    if (Path(backup_dir) / "EFI-backup").exists():
        raise FileExistsError(
            f"sauvegarde déjà présente: {Path(backup_dir) / 'EFI-backup'}")
    backup = backup_esp(esp_root, backup_dir)
    # OCLP Classic d'abord copié tel quel, jamais modifié ensuite.
    for sub in ("OCLP", "PTech"):
        shutil.copytree(built / "EFI" / sub, esp_root / "EFI" / sub)
    shutil.copytree(built / "EFI/OC", esp_root / "EFI/OC-picker-new")
    shutil.rmtree(esp_root / "EFI/OC")
    (esp_root / "EFI/OC-picker-new").rename(esp_root / "EFI/OC")
    (esp_root / "EFI/BOOT").mkdir(exist_ok=True)
    shutil.copy2(built / "EFI/BOOT/BOOTx64.efi",
                 esp_root / "EFI/BOOT/BOOTx64.efi")
    result = verify_tree(esp_root)
    return {"backup": str(backup), "verify": result}

def rollback(esp_root: Path, backup_dir: Path, confirm: str) -> dict:
    esp_root = Path(esp_root)
    if confirm != f"ROLLBACK {esp_root.name}":
        raise PermissionError(
            f"confirmation requise: taper exactement 'ROLLBACK {esp_root.name}'")
    backup = Path(backup_dir) / "EFI-backup"
    if not backup.is_dir():
        raise FileNotFoundError(f"sauvegarde introuvable: {backup}")
    shutil.rmtree(esp_root / "EFI")
    shutil.copytree(backup, esp_root / "EFI")
    return {"restored": str(esp_root / "EFI"),
            "classic_present": (esp_root / "EFI/OC/OpenCore.efi").is_file()}
