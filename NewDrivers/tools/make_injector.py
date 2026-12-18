#!/usr/bin/env python3
"""Générateur d'injecteur PTechIntelHDInjector amélioré (codeless).

Variantes testables pour Celeron 1000M (0x0156) : platform-id Capri,
stolenmem/fbmem, connecteurs. Aucun code, aucun binaire Apple :
un Info.plist qui fait matcher AppleIntelFramebufferCapri.
"""
import argparse
import json
import plistlib
from pathlib import Path

PROFILES = {
    "celeron-1366": {
        "label": "Celeron 1000M dalle 1366x768",
        "device_id": 0x0156, "spoof_id": 0x0166,
        "ig_platform_id": 0x01660003,
        "stolenmem": 0x01300000, "fbmem": 0x00900000,
    },
    "celeron-1600": {
        "label": "Celeron 1000M dalle 1600x900+",
        "device_id": 0x0156, "spoof_id": 0x0166,
        "ig_platform_id": 0x01660004,
        "stolenmem": 0x01300000, "fbmem": 0x00900000,
    },
    "celeron-minimal": {
        "label": "Celeron 1000M minimal sans patch mémoire",
        "device_id": 0x0156, "spoof_id": 0x0166,
        "ig_platform_id": 0x01660003,
        "stolenmem": None, "fbmem": None,
    },
}


def device_properties(profile):
    props = {
        "device-id": profile["spoof_id"].to_bytes(4, "little"),
        "AAPL,ig-platform-id":
            profile["ig_platform_id"].to_bytes(4, "little"),
        "framebuffer-patch-enable": (1).to_bytes(4, "little"),
        "hda-gfx": "onboard-1",
        "model": "Intel HD Graphics (Celeron 1000M, spoof HD 4000)",
    }
    if profile.get("stolenmem"):
        props["framebuffer-stolenmem"] = \
            profile["stolenmem"].to_bytes(4, "little")
    if profile.get("fbmem"):
        props["framebuffer-fbmem"] = \
            profile["fbmem"].to_bytes(4, "little")
    return props


def make_injector(dest_dir, profile_id):
    profile = PROFILES[profile_id]
    bundle = Path(dest_dir) / "PTechIntelHDInjector.kext"
    contents = bundle / "Contents"
    contents.mkdir(parents=True, exist_ok=True)
    personality = {
        "CFBundleIdentifier":
            "com.apple.driver.AppleIntelFramebufferCapri",
        "IOClass": "AppleIntelFramebuffer",
        "IONameMatch": "display",
        "IOPCIPrimaryMatch": f"0x{profile['device_id']:04x}8086",
        "IOProbeScore": 2000,
        "IOProviderClass": "IOPCIDevice",
        **device_properties(profile),
    }
    info = {
        "CFBundleDevelopmentRegion": "en",
        "CFBundleIdentifier": "com.pamplemouche.PTechIntelHDInjector",
        "CFBundleInfoDictionaryVersion": "6.0",
        "CFBundleName": "PTechIntelHDInjector",
        "CFBundlePackageType": "KEXT",
        "CFBundleShortVersionString": "0.2.0",
        "CFBundleVersion": "0.2.0",
        "IOKitPersonalities": {"PTechIntelHD": personality},
        "OSBundleRequired": "Root",
    }
    with (contents / "Info.plist").open("wb") as handle:
        plistlib.dump(info, handle, sort_keys=False)
    return bundle


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--profile", default="celeron-1366",
                        choices=sorted(PROFILES))
    parser.add_argument("--out", default=".")
    parser.add_argument("--dump-profiles", action="store_true")
    args = parser.parse_args()
    if args.dump_profiles:
        print(json.dumps(
            {k: {kk: (hex(vv) if isinstance(vv, int) else vv)
                 for kk, vv in v.items()}
             for k, v in PROFILES.items()}, indent=2))
        return
    bundle = make_injector(args.out, args.profile)
    print(f"Injecteur créé : {bundle} ({PROFILES[args.profile]['label']})")
    print("Attention : injecteur codeless, pas un driver, "
          "accélération non garantie.")


if __name__ == "__main__":
    main()
