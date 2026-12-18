#!/usr/bin/env python3
"""Profils d'activation progressive HD4000 sur Celeron GT1 0x0156.

Chaque profil n'ajoute qu'UNE variable par rapport au précédent, pour
localiser la casse (framebuffer, accélérateur, VA/MFX, Metal, PM).
Génère un fragment de config OpenCore (JSON) : DeviceProperties,
boot-args, Kernel.Block. Aucun binaire Apple, aucune écriture système.
"""
import argparse
import json

IGPU_PATH = "PciRoot(0x0)/Pci(0x2,0x0)"

# Ordre = escalier de test. Ne jamais sauter une marche.
PROFILES = {
    "A-framebuffer-seul": {
        "but": "Résolution native, aucun accélérateur (référence stable)",
        "boot_args": ["-igfxvesa"],
        "block": ["com.apple.driver.AppleIntelHD4000Graphics",
                  "com.apple.driver.AppleIntelIVBVA"],
        "props": {},
        "attendu": "Bureau lent mais stable, résolution native",
        "si_panique": "Problème framebuffer/platform-id/DVMT, pas EU/MFX",
    },
    "B-accel-sans-metal-sans-va": {
        "but": "Accélérateur HD4000 seul : GL, pas Metal, pas QuickSync",
        "boot_args": ["igfxgl=1", "-disablegfxfirmware"],
        "block": ["com.apple.driver.AppleIntelIVBVA"],
        "props": {"disable-metal": 1},
        "attendu": "QE/CI ou panique localisée accélérateur",
        "si_panique": "EU count / tables GT2 / PM, pas MFX (VA bloqué)",
    },
    "C-accel-avec-va": {
        "but": "Ajouter VA/QuickSync (MFX) par-dessus B stable",
        "boot_args": ["igfxgl=1", "-disablegfxfirmware"],
        "block": [],
        "props": {"disable-metal": 1},
        "attendu": "Panique probable Celeron : MFX/QuickSync absent",
        "si_panique": "MFX confirmé coupable, rester sur B",
    },
    "D-accel-metal": {
        "but": "Metal legacy 3802 par-dessus B stable, VA toujours bloqué",
        "boot_args": ["-disablegfxfirmware"],
        "block": ["com.apple.driver.AppleIntelIVBVA"],
        "props": {},
        "attendu": "Bureau Metal ou échec compilateur/topologie EU",
        "si_panique": "Bundle MTL suppose GT2, revenir B (GL)",
    },
    "E-complet": {
        "but": "Tout activé (cible finale, seulement si B+C+D stables)",
        "boot_args": [],
        "block": [],
        "props": {},
        "attendu": "Équivalent HD4000 dégradé 6 EU",
        "si_panique": "Régression, revenir au dernier profil stable",
    },
}

BASE_PROPS = {
    "device-id": "66010000",
    "AAPL,ig-platform-id": "03006601",
    "framebuffer-patch-enable": "01000000",
    "framebuffer-stolenmem": "00003001",
    "framebuffer-fbmem": "00009000",
    "hda-gfx": "onboard-1",
    "model": "Intel HD Graphics (Celeron GT1, spoof HD 4000)",
}


def fragment(profile_id, platform_id="03006601"):
    p = PROFILES[profile_id]
    props = dict(BASE_PROPS)
    props["AAPL,ig-platform-id"] = platform_id
    for k, v in p["props"].items():
        props[k] = v.to_bytes(4, "little").hex() if isinstance(v, int) else v
    return {
        "profil": profile_id,
        "but": p["but"],
        "attendu": p["attendu"],
        "si_panique": p["si_panique"],
        "DeviceProperties": {"Add": {IGPU_PATH: props}},
        "NVRAM": {"Add": {"7C436110-AB2A-4BBB-A880-FE41995C9F82": {
            "boot-args": " ".join(p["boot_args"])}}},
        "Kernel": {"Block": [
            {"Arch": "Any", "Comment": f"GT1 {profile_id}",
             "Enabled": True, "Identifier": ident,
             "MaxKernel": "", "MinKernel": "", "Strategy": "Disable"}
            for ident in p["block"]]},
        "notes": [
            "Valeurs DeviceProperties en hex little-endian, à convertir "
            "en <data> dans config.plist.",
            "Kernel.Block Strategy=Disable : vérifier le comportement "
            "sur la version OpenCore utilisée avant test.",
            "GuC/HuC : inexistants en Gen7 (Gen9+), igfxfw sans objet ici.",
        ],
    }


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--profile", choices=sorted(PROFILES))
    ap.add_argument("--platform", default="03006601",
                    help="ig-platform-id hex LE (03006601 ou 04006601)")
    ap.add_argument("--list", action="store_true")
    args = ap.parse_args()
    if args.list or not args.profile:
        for k, v in PROFILES.items():
            print(f"{k}: {v['but']}")
        return
    print(json.dumps(fragment(args.profile, args.platform),
                     indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()
