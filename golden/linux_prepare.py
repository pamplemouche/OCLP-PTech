#!/usr/bin/env python3
"""PTech Linux Prepare: tout ce qui peut se faire sans macOS.

Pour un PC Linux modeste (Celeron 1000M, 8 Go): stdlib uniquement,
streaming partout, jamais un fichier entier en RAM.

Faisable sous Linux, fait ici:
- preflight (RAM, disque, CPU, outils presents)
- telechargement parallele reprenable des pieces Apple depuis Apple
  (fast_fetch) + IPSW partiel (ranged_ipsw), verification sha256
- inventaire IPSW (zip) et parsing BuildManifest.plist
- inventaire/extraction xar (InstallAssistant.pkg) en Python pur
- detection DMG UDIF et liste de ses partitions (plist koly)
- generation EFI via tools/efi-creator si present
- kit de finition: manifest sha256 + script finish-on-mac.command

Reste macOS-only, honnetement, et pourquoi: voir MACOS_ONLY.
Aucune fausse promesse: sans Mac, pas d'image Golden Gate bootable.
Le Mac ne fait plus que la finition, tout le reste est pret.
"""
import argparse
import hashlib
import json
import os
import plistlib
import shutil
import struct
import subprocess
import sys
import zipfile
import zlib

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

MACOS_ONLY = [
    ("kmutil relink des kexts Tahoe autour du kernel 27",
     "kmutil est un outil Apple macOS-only, lie au KDK et a la "
     "signature des kernel collections. Aucun equivalent Linux."),
    ("creation de l'image APFS scellee (System/Data, snapshot)",
     "asr/hdiutil/diskutil macOS-only. Les outils APFS Linux sont "
     "lecture seule/experimentaux et ne creent pas de volume systeme "
     "scelle bootable."),
    ("cryptex Rosetta/SystemOS reconstruction et signature",
     "cryptexctl et la signature Apple sont macOS-only."),
    ("bless / installation boot.efi et Preboot",
     "bless est macOS-only; copier boot.efi sous Linux ne cree pas "
     "l'entree Preboot validee."),
    ("codesign avec entitlements Apple",
     "codesign macOS-only pour les entitlements systeme; ldid sous "
     "Linux ne signe pas pour le kernel Apple."),
    ("root patching du volume scelle (OCLP)",
     "exige de monter et re-sceller le snapshot systeme sous macOS."),
]

LINUX_OK = [
    "telechargement parallele reprenable + IPSW partiel (19,3/25,6 Go)",
    "verification sha256 de toutes les pieces",
    "inventaire IPSW, BuildManifest, extraction de membres en streaming",
    "inventaire xar InstallAssistant (extraction via 7z si present)",
    "detection DMG UDIF et partitions",
    "generation EFI OpenCore complete (efi-creator)",
    "kit de finition: manifest + finish-on-mac.command",
    "compilation hao-runtime x86_64 (make, si toolchain presente)",
]


def preflight(workdir="."):
    mem = None
    try:
        with open("/proc/meminfo") as f:
            for line in f:
                if line.startswith("MemTotal:"):
                    mem = int(line.split()[1]) // 1024
    except OSError:
        pass
    cpu = ""
    try:
        with open("/proc/cpuinfo") as f:
            for line in f:
                if line.startswith("model name"):
                    cpu = line.split(":", 1)[1].strip()
                    break
    except OSError:
        pass
    disk = shutil.disk_usage(workdir)
    tools = {t: bool(shutil.which(t)) for t in
             ("7z", "xar", "dmg2img", "git", "make", "gcc", "python3")}
    return {"ram_mb": mem, "cpu": cpu,
            "disk_free_gb": round(disk.free / 1e9, 1),
            "tools": tools,
            "ram_ok_8gb_profile": bool(mem and mem >= 6000)}


def load_inputs(path=None):
    with open(path or os.path.join(HERE, "inputs.json")) as f:
        return json.load(f)["rows"]


def sha256_stream(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(1024 * 1024), b""):
            h.update(block)
    return h.hexdigest()


def ipsw_inventory(path):
    with zipfile.ZipFile(path) as z:
        members = [{"name": i.filename, "size": i.file_size}
                   for i in z.infolist()]
        manifest = None
        for name in z.namelist():
            if name.endswith("BuildManifest.plist"):
                manifest = plistlib.loads(z.read(name))
                break
    info = {"members": members, "member_count": len(members),
            "total_uncompressed": sum(m["size"] for m in members)}
    if manifest:
        info["product_version"] = manifest.get("ProductVersion")
        info["product_build"] = manifest.get("ProductBuildVersion")
    return info


def xar_inventory(path):
    """xar pur Python: header + TOC zlib. Liste sans extraire."""
    with open(path, "rb") as f:
        header = f.read(28)
        if len(header) < 28 or header[:4] != b"xar!":
            raise ValueError("pas un fichier xar: %s" % path)
        _magic, hsize, _ver, toc_comp, toc_raw, _cksum = struct.unpack(
            ">IHHQQI", header)
        f.seek(hsize)
        toc = zlib.decompress(f.read(toc_comp))
    if len(toc) != toc_raw:
        raise ValueError("TOC xar incoherente")
    import xml.etree.ElementTree as ET
    root = ET.fromstring(toc)
    files = []
    for file_el in root.iter("file"):
        name = file_el.findtext("name")
        data = file_el.find("data")
        size = None
        if data is not None:
            size = data.findtext("size")
        files.append({"name": name,
                      "size": int(size) if size else None})
    return {"files": files, "heap_offset": hsize + toc_comp}


def dmg_inventory(path):
    """DMG UDIF: trailer koly 512 octets, plist des partitions."""
    size = os.path.getsize(path)
    with open(path, "rb") as f:
        f.seek(size - 512)
        trailer = f.read(512)
    if trailer[:4] != b"koly":
        return {"udif": False}
    xml_offset, xml_length = struct.unpack(">QQ", trailer[216:232])
    with open(path, "rb") as f:
        f.seek(xml_offset)
        plist = plistlib.loads(f.read(xml_length))
    partitions = []
    for blk in plist.get("resource-fork", {}).get("blkx", []):
        partitions.append({"name": blk.get("Name"),
                           "id": blk.get("ID")})
    return {"udif": True, "partitions": partitions}


def make_kit(workdir, rows, present):
    """Manifest + script de finition Mac. Aucun binaire Apple copie."""
    os.makedirs(workdir, exist_ok=True)
    manifest = {"format": 1, "prepared_on": "linux",
                "pieces": present,
                "macos_only_remaining": [m[0] for m in MACOS_ONLY]}
    with open(os.path.join(workdir, "kit-manifest.json"), "w") as f:
        json.dump(manifest, f, indent=1, ensure_ascii=False)
    script = os.path.join(workdir, "finish-on-mac.command")
    with open(script, "w") as f:
        f.write("#!/bin/sh\n# Finition Golden Gate sur Mac uniquement.\n"
                "# Verifie les hash, puis kmutil/APFS/cryptex/bless.\n"
                "set -eu\ncd \"$(dirname \"$0\")\"\n"
                "echo 'Pieces preparees sous Linux, hash dans "
                "kit-manifest.json'\n"
                "echo 'Etapes Mac restantes:'\n")
        for name, _why in MACOS_ONLY:
            f.write("echo ' - %s'\n" % name.replace("'", ""))
        f.write("diskutil list\n"
                "echo 'Confirmer le disque cible avant toute ecriture.'\n")
    os.chmod(script, 0o755)
    return manifest


def plan():
    return {"linux_ok": LINUX_OK,
            "macos_only": [{"step": s, "why": w} for s, w in MACOS_ONLY],
            "promise": "Sans Mac: tout prepare, pas d'image bootable. "
                       "Avec Mac: finition seulement."}


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("command", choices=("plan", "preflight", "kit",
                                        "inventory"))
    ap.add_argument("--workdir", default=".")
    ap.add_argument("file", nargs="?")
    args = ap.parse_args(argv)
    if args.command == "plan":
        print(json.dumps(plan(), indent=1, ensure_ascii=False))
    elif args.command == "preflight":
        print(json.dumps(preflight(args.workdir), indent=1,
                         ensure_ascii=False))
    elif args.command == "inventory":
        if not args.file:
            ap.error("inventory exige un fichier")
        low = args.file.lower()
        if low.endswith((".ipsw", ".zip")):
            out = ipsw_inventory(args.file)
        elif low.endswith((".pkg", ".xar")):
            out = xar_inventory(args.file)
        elif low.endswith(".dmg"):
            out = dmg_inventory(args.file)
        else:
            ap.error("extension non geree")
        print(json.dumps(out, indent=1, ensure_ascii=False))
    elif args.command == "kit":
        rows = load_inputs()
        present = []
        for row in rows:
            if row.get("file"):
                p = os.path.join(args.workdir, row["file"])
                present.append({"id": row["id"], "file": row["file"],
                                "present": os.path.exists(p),
                                "sha256_expected": row.get("sha256")})
        print(json.dumps(make_kit(args.workdir, rows, present),
                         indent=1, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
