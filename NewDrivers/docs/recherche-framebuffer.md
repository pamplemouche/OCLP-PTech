# Recherche framebuffer Intel Ivy Bridge (Capri)

Cible : portable Celeron 1000M, Intel HD GT1 `0x0156`, spoofé HD 4000
`0x0166`. Objectif étape 1 : dalle interne à résolution native, stable,
avant toute accélération.

## Le mécanisme

- Le framebuffer Ivy vit dans `AppleIntelFramebufferCapri.kext`
  (support natif 10.8 → 11.x ; au-delà, root patches OCLP).
- `AAPL,ig-platform-id` choisit une table de connecteurs codée dans le
  kext : nombre de pipes/ports, mémoire stolen/fbmem, type et busId de
  chaque connecteur. Valeurs en little-endian dans DeviceProperties
  (`0x01660003` → `03006601`).
- WhateverGreen patche sémantiquement la table via
  `framebuffer-patch-enable` + `framebuffer-conX-*`
  (enable/index/busid/pipe/type/flags/alldata), sans modifier le kext.
  `igfxframe=0x...` en boot-arg écrase le platform-id pour tester vite.

## Les platform-id mobiles utiles

| ID | Ports | Stolen | Usage documenté |
|---|---|---|---|
| `0x01660003` | 4 (LVDS + 3 DP) | 64 Mo | dalles 1366×768, single-link |
| `0x01660004` | 1 (LVDS seul) | 32 Mo | dalles 1600×900+, dual-link |
| `0x01660009` | 3 (LVDS + 2 DP) | 64 Mo | eDP / autodétection, alternative |
| `0x01660001/02/08` | 4/1/3 | 96/64/64 Mo | variantes, tests secondaires |

Différence clé 03 vs 04 : le connecteur LVDS passe de
`05030000 02000000 30000000` (03) à `05030000 02000000 30020000` (04) ;
le `02` dans les flags = dual-link, requis au-delà de ~1366×768
(1600×900 écran noir sans lui, vérifié communauté). Le 04 n'a aucun
port externe ; on peut lui greffer les ports du 03 via
`framebuffer-con1-alldata` + portcount/memorycount alignés (recette
Dortania laptop Ivy).

## Connecteurs

Format 12 octets : index, busId, pipe, type, flags.
Types : LVDS/eDP `0x2` (eDP = même type que LVDS sous macOS),
DP `0x400`, HDMI `0x800`, DVI `0x4`, VGA `0x10`.
Table 03 : con0 LVDS busId 3 flags `0x30` ; con1 DP busId 5 ;
con2 DP busId 4 ; con3 DP busId 6. Convertir un port DP en HDMI =
`framebuffer-conX-type = 00080000`, nécessaire pour l'audio HDMI.
VGA : pas de type natif fiable sur Capri, patchs communautaires
fragiles, hors priorité.

## Pièges connus

- `framebuffer-fbmem` 16 Mo par défaut (03) peut corrompre l'image ;
  8 Mo (`00008000`) corrige certains portables.
- Injecter stolenmem/portcount identiques aux natifs : inutile.
- DVMT BIOS à aligner sur le stolen du platform-id (32/64/96 Mo).
- Chipset série 6 + CPU Ivy : spoof IMEI `3A1E0000` + SSDT-IMEI,
  sinon blocage boot.
- Écran noir après picker : mauvais dual-link ou platform-id ;
  glitchs : fbmem ou 09.
- Le spoof `device-id 66010000` fait matcher Capri, mais le GT1
  (6 EU) reste sans driver accélération : framebuffer d'abord.

## Profils à tester, par priorité

1. **P1 1366** : `03006601`, aucun patch connecteur. Attendu : dalle
   native si 1366×768.
2. **P2 1600** : `04006601` seul. Attendu : dalle native si ≥1600×900,
   pas d'externe.
3. **P3 1600+HDMI** : `04006601` + greffe ports du 03
   (con1-alldata Dortania) + con1-type HDMI.
4. **P4 eDP** : `09006601` si P1/P2 écran noir (dalle eDP probable).
5. **P5 fbmem** : P1 ou P2 + `framebuffer-fbmem 00008000` si
   corruption.
6. **P6 dual-link forcé** : `03006601` + con0 flags dual-link si
   dalle haute résolution mais besoin des ports externes.

Protocole : un changement par boot, `igfxframe=` pour balayer les ID
sans réécrire le config, photo + résolution obtenue notées au journal,
EFI de secours toujours prête.

## Sources

- WhateverGreen, FAQ Intel HD : https://github.com/acidanthera/WhateverGreen/blob/master/Manual/FAQ.IntelHD.en.md
- Dortania, laptop Ivy Bridge : https://dortania.github.io/OpenCore-Install-Guide/config-laptop.plist/ivy-bridge.html
- Dortania, GPU Buyers Guide Intel : https://dortania.github.io/GPU-Buyers-Guide/modern-gpus/intel-gpu.html
- OSxLatitude, guide connecteurs HD4000 : https://osxlatitude.com/forums/topic/2945-guide-for-enabling-vga-dvi-dp-and-hdmi-in-intel-hd4000-gpu/
- Communauté dual-link LVDS : https://www.tonymacx86.com/threads/lenovo-y50-with-clover.153390/page-16
