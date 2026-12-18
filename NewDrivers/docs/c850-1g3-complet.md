# Toshiba Satellite C850-1G3 — fiche hackintosh complète (2026-12-18)

Machine de Noam : Celeron 1000M (GT1 0x0156), 8 Go RAM, 15,6" 1366×768,
HDMI + VGA, HDD, UEFI sans Secure Boot, Fedora XFCE. Préparé sans allumer
la machine ; chaque « à confirmer » se tranche par une photo `lspci -nn`
et un dump ACPI sous Fedora. Aucun push sans l'accord de Noam.

## Ce qu'un frère C850 a déjà prouvé

Un EFI OpenCore public existe pour le Satellite C850-B990 (i3-3120M,
HD 4000 GT2) : Ethernet 10/100, batterie, chargeur, webcam interne et
accélération graphique fonctionnent ; son, VGA externe, trackpad interne,
micro et touches Fn ne fonctionnaient pas chez lui. C'est notre carte des
probabilités : tout sauf GPU et trackpad devrait suivre sur le 1G3, le GPU
GT1 restant notre chantier NewDrivers.

## Par composant

- **CPU/GPU** : Celeron 1000M Ivy, HD GT1 0x0156, platform-id
  `0x01660003` (1366×768, pas de dual-link). Voir recherche-framebuffer.md
  et completer-hd4000-gt1.md. SMBIOS MacBookPro9,2.
- **Audio** : Realtek ALC269VC (dump ALSA du modèle exact, subsystem
  1179:fb31, contrôleur 8086:1e20). AppleALC, layouts VC à tester en
  priorité : 13, 14, 28, 29, 30, 33, 35, 40, 66, puis 6/7/9. Injection
  `layout-id` sur `PciRoot(0x0)/Pci(0x1F,0x3)`, test rapide par
  `alcid=X` + reset NVRAM entre essais. Tahoe a retiré AppleHDA :
  audio analogique limité à Sequoia et avant, HDMI/USB ensuite.
- **Wi-Fi** : probablement Realtek RTL8188CE/RTL8723AE ou Atheros
  AR5B125/225 selon variante, aucune supportée sous macOS moderne.
  Plan : tout télécharger sous Fedora, install hors-ligne, puis partage
  USB iPhone, câble box, ou carte mini-PCIe Broadcom BCM94352HMB
  (whitelist BIOS Toshiba à vérifier). Détail : reseau-c850-1g3.md.
- **Ethernet** : Realtek 10/100 famille RTL810x probable, kext
  RealtekRTL8100. Fonctionne chez le frère C850. À confirmer par lspci.
- **USB** : 2× USB 2.0 + 1× USB 3.0 (xHCI Intel 7 Series). Mapping
  UTBMap à faire sur la machine, limite 15 ports, webcam et Bluetooth
  internes à identifier dans le mapping.
- **Batterie** : 6 cellules 4400 mAh. SMCBatteryManager + VirtualSMC,
  fonctionne chez le frère ; si pourcentage figé, patch EC via SSDTTime
  sur la DSDT réelle, jamais de DSDT inventée.
- **Trackpad/clavier** : PS/2, Synaptics probable. VoodooPS2Controller
  (clavier + trackpad) ; le frère n'avait pas le trackpad, donc tester
  VoodooPS2 puis VoodooRMI/VoodooSMBus si SMBus détecté. Touches Fn
  luminosité : BrightnessKeys + SSDT-PNLF.
- **DSDT/SSDT** : dump sous Fedora (`acpidump`) ou OpenCore SysReport.
  SSDT attendus Ivy portable : EC-USBX, PNLF, PLUG (CPU PM), IMEI,
  HPET/RTC selon DSDT. Renames seulement si la DSDT réelle l'exige.
- **Sleep** : dépend GPU + USB mapping + CPU PM. Tester en dernier,
  `pmset` logs, hibernation désactivée (hibernatemode 0), pas de
  promesse avant QE/CI GT1.
- **Webcam** : USB interne, fonctionne chez le frère, vérifier qu'elle
  survit au mapping USB.
- **Lecteur SD** : Realtek probable, souvent mort sous macOS, non prioritaire.

## Première session Fedora, une photo

`lspci -nn` + `lsusb` + `cat /proc/asound/card0/codec#0 | head`
tranchent Wi-Fi, Ethernet, audio, trackpad USB/PS2 et webcam.

## Sources

- EFI frère C850-B990 : https://github.com/PeterSuh-Q3/Toshiba-Satellite-C850-OpenCore-Hackintosh
- Dump ALSA famille C850 ALC269VC : https://www.alsa-project.org/db/?f=2adf04d6478357ba0f6871e1e3af98b76c4cd485
- AppleALC layouts ALC269 : https://github.com/acidanthera/AppleALC/releases
- Specs C850-1G3 : https://devicehd.com/laptops/en/product/657f7ddd52e5be420719ae20/
