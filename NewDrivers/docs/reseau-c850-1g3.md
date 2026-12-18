# Réseau et audio — Toshiba Satellite C850-1G3 (recherche 2026-12-18)

Préparé sans allumer la machine, à confirmer par `lspci -nn` à la première session Fedora.
Rien de ceci n'est poussé sans l'accord de Noam.

## Ce qu'on sait

- Écran 15,6" 1366×768, HDMI + VGA, USB 3.0 présent sur ce modèle.
- Audio : un dump ALSA public du **C850-1G3 exact** (PSCBWE-09100REP) donne
  **Realtek ALC269VC**, subsystem `1179:fb31`, contrôleur Intel 7 Series `8086:1e20`.
  AppleALC connaît l'ALC269 (layout-id à tester, commencer par les layouts VC).
  Attention : AppleHDA a disparu de Tahoe, donc l'audio analogique AppleALC
  s'arrête avant Tahoe ; HDMI/USB audio restent possibles.
- Wi-Fi : le modèle frère **C850-1G2** est documenté en **Realtek RTL8188CE**.
  Le manuel C850 liste selon variantes : Realtek RTL8188CE / RTL8723AE,
  Atheros WB225 (AR5B225) / HB125 (AR5B125). Aucune de ces cartes n'a de
  driver macOS moderne : Dortania classe « any Realtek based WiFi » en
  non supporté du tout, et les vieilles Atheros 94xx/95xx ne revivent que
  par root-patch fragile.
- Ethernet filaire 10/100 : famille Realtek RTL810x probable,
  kext `RealtekRTL8100` (cartes 10/100) selon Dortania. À confirmer par lspci.
  Noam n'a pas d'Ethernet desservi dans la maison, donc ce port ne sert
  que branché directement à la box.

## Conséquence pour le plan

1. **Tout télécharger sous Fedora d'abord** : le Wi-Fi 1 Gb/s de la maison
   sert sous Linux, pas sous macOS. L'installation macOS se fait hors-ligne,
   avec tous les fichiers déjà sur le disque Toshiba USB.
2. Réseau sous macOS, par ordre de simplicité :
   - partage de connexion USB iPhone (à tester, driver type HoRNDIS) ;
   - câble Ethernet direct à la box le temps d'une session ;
   - dongle Wi-Fi USB Realtek avec driver communautaire (Chris1111,
     SIP désactivé, fiabilité moyenne) ;
   - remplacement définitif de la carte mini-PCIe par une Broadcom
     BCM94352HMB (vérifier d'abord l'absence de whitelist BIOS Toshiba).
3. Première session Fedora, une seule photo suffit :
   `lspci -nn | grep -iE 'network|ethernet|audio|vga'`
   Elle tranche Wi-Fi exact, Ethernet exact et confirme l'ALC269VC.

## Sources

- Dump ALSA C850-1G3 : https://www.alsa-project.org/db/?f=b5b58c982185512894ddf314a47edf44e5f19f86
- C850-1G2 RTL8188CE + ALC269Q : https://www.tonymacx86.com/threads/no-driver-after-installation-high-sierra.281497/
- Dortania, Wi-Fi Realtek non supporté : https://dortania.github.io/Anti-Hackintosh-Buyers-Guide/Wireless.html
- Dortania, kext Ethernet Realtek 10/100 : https://dortania.github.io/oc-laptop-guide-legacy/post-installation/setting-up-ethernet-adapters.html
