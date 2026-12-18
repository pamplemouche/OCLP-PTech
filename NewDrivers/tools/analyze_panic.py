#!/usr/bin/env python3
"""Classifie un log/panique macOS GT1 : MFX, EU, PM, framebuffer, Metal.

Entrée : texte collé (verbose, panic report, log show). Sortie : causes
probables classées + prochain profil à tester. Heuristique documentée,
pas un verdict : la photo/dernière ligne reste la preuve.
"""
import argparse
import re
import sys

RULES = [
    ("MFX/VA (QuickSync absent)",
     r"AppleIntelIVBVA|AppleIntelHD4000GraphicsVA|MFX|VADriver|"
     r"QuickSync|h264.*(encode|decode)|VDADecoder",
     "Bloquer AppleIntelIVBVA (profil B), ne jamais réactiver VA"),
    ("Accélérateur / EU count GT2 supposé",
     r"AppleIntelHD4000Graphics|IntelAccelerator|IOAccelerator|"
     r"GPU.*(hang|reset|timeout)|ring.*(hang|stuck)|EU|slice|subslice",
     "Profil B déjà sans VA : patch ciblé EU/topologie ou rester A"),
    ("Framebuffer / platform-id / DVMT",
     r"AppleIntelFramebufferCapri|AppleIntelFramebuffer|"
     r"ig-platform|stolen|DVMT|connector|LVDS|eDP|backlight",
     "Revenir profil A, changer platform-id un par un (P1..P6)"),
    ("Metal / compilateur shaders",
     r"Metal|MTLDevice|GPUBundles|metallib|shader.*compil|"
     r"AppleIntelHD4000GraphicsMTLDriver",
     "igfxgl=1 + disable-metal (profil B), GL d'abord"),
    ("Power management / fréquences / RC6",
     r"AppleIntelCPUPowerManagement|AGPM|RC6|RPS|frequency|"
     r"power.*gat|sleep|wake.*(gpu|display)|AppleGraphicsPowerManagement",
     "Tester -disablegfxfirmware, SMBIOS portable, CPUFriend/SSDT-PLUG"),
    ("IMEI / chipset série 6",
     r"IMEI|MEI|Heci|AppleIntelMEIDriver",
     "Spoof IMEI 3A1E0000 + SSDT-IMEI si chipset série 6"),
]


def analyze(text):
    hits = []
    for cause, pattern, action in RULES:
        found = sorted(set(m.group(0) for m in
                           re.finditer(pattern, text, re.I)))
        if found:
            hits.append({"cause": cause, "indices": found[:6],
                         "action": action})
    return hits


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("file", nargs="?", help="fichier log, sinon stdin")
    args = ap.parse_args()
    text = (open(args.file, encoding="utf-8", errors="replace").read()
            if args.file else sys.stdin.read())
    hits = analyze(text)
    if not hits:
        print("Aucun indice connu. Garder le texte complet + photo "
              "dernière ligne verbose, noter le profil testé.")
        return
    for h in hits:
        print(f"- {h['cause']}\n  indices: {', '.join(h['indices'])}\n"
              f"  action: {h['action']}")


if __name__ == "__main__":
    main()
