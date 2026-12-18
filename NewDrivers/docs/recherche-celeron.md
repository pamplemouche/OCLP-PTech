# Recherche approfondie — Celeron 1000M, Intel HD GT1 0x0156

Date : 2026-12-18. Aucun push sans accord de Noam. Complète `recherche.md`.

## 1. Le silicium

- Celeron 1000M : Ivy Bridge 22 nm, 2 cœurs / 2 threads, 1,8 GHz,
  TDP 35 W, socket PGA988. GPU « Intel HD Graphics » sans numéro,
  GT1, 6 EU / 48 shading units, 650–1000 MHz, ~96 GFLOPS FP32,
  3 écrans max, mémoire partagée DDR3-1600 (25,6 Go/s).
  Source : https://www.cpu-monkey.com/en/cpu-intel_celeron_1000m
- Hiérarchie Ivy Bridge : HD (Celeron/Pentium, GT1, 6 EU),
  HD 2500 (Core i3, GT1, 6 EU), HD 4000 (GT2, 16 EU).
  HD 2500/4000 incluent l'encodage vidéo matériel (Quick Sync) et le
  post-traitement HD ; la variante Celeron/Pentium en est privée.
  Sources : https://www.cpu-world.com/info/Intel/Features_of_integrated_Intel_HD_graphics_units.html
  et https://forums.tomshardware.com/threads/what-is-the-series-number-for-intel-hd-graphics-ivy-bridge.3489354/
- Chaque EU Ivy est une machine vectorielle 16 voies, 2 MAD/cycle,
  threads multiples pour masquer les latences ; sampler, DataPort,
  URB et Message Gateway partagés entre EU (PRM Intel Gen7).
  Source : https://git.userevolt.app/intel-hard/intel-hard-lab/raw/commit/0bbe6b34e64751bc6f779829a9e5038cb0924844/docs/ivb_2012/ivb_ihd_os_vol4_part1.pdf

Conclusion : même architecture Gen7 que le HD 4000, mais 6 EU contre 16,
fréquences plus basses, Quick Sync désactivé. Tout code qui suppose
16 EU ou le moteur vidéo MFX complet est un risque de panique.

## 2. Linux : support complet et prouvé

- i915 connaît `8086:0156` depuis le kernel 3.0
  (`drivers/gpu/drm/i915/i915_pci.c`, `CONFIG_DRM_I915`), statut
  « works » sur de nombreuses machines réelles.
  Source : https://linux-hardware.org/?id=pci%3A8086-0156-1028-0597
- Userspace Mesa : OpenGL via `crocus` (Gen4–Gen7), OpenGL 4.6 annoncé
  pour crocus ; Vulkan Gen7 via `hasvk`, jamais officiellement
  conforme, support Ivy « garbage state » selon les devs Intel,
  séparé d'ANV pour ne plus gêner le driver moderne.
  Sources : https://wiki.archlinux.org/title/Mesa et
  https://www.phoronix.com/news/Intel-HASVK-Old-Vulkan-Gen7-8
- Exemple réel GT1 desktop 0x0152 : crocus, OpenGL 4.5, renderer
  « Mesa Intel HD Graphics 2500 (IVB GT1) ».
  Source : https://forums.linuxmint.com/viewtopic.php?t=465056&sid=48ce54bb544c3844755331c38f17e1af&view=print

Conclusion : sous Linux le GT1 est un GPU pleinement fonctionnel,
accélération 3D incluse. La référence libre pour les registres,
connecteurs, stolen memory et fréquences est i915 + crocus, pas de
code copié, licences respectées.

## 3. macOS : le mur GT1, et la nuance HD 2500

- Dortania : « low-end GT1 iGPUs found on Pentiums, Celerons and Atoms
  are not supported in macOS », Apple n'a livré que du GT2+.
  Celeron/Pentium/Atom mobiles non supportés, iGPU « rarely work ».
  Sources : https://dortania.github.io/Anti-Hackintosh-Buyers-Guide/CPU.html
  et https://raw.githubusercontent.com/meghan06/OpenCore-Install-Guide/master/macos-limits.md
- Nuance importante : les Info.plist d'origine
  `AppleIntelHD4000Graphics.kext` et `AppleIntelCapriFrameBuffer.kext`
  (10.9) incluent les PCI match HD 2500 **et** HD 4000
  (0156/0152 et 0166/0162). Avec le bon ig-platform-id
  (01660000–01660004 mobile), des HD 2500 Core i3 ont obtenu QE/CI
  complet, affichés comme HD 4000.
- Mais le Celeron n'est pas un HD 2500 : expérience directe
  1017U/1037U, le kext HD4000 charge et « can't cope », boot normal
  impossible ; en retirant `AppleIntelHD4000Graphics.kext` et en
  injectant le platform-id, framebuffer Capri seul = résolution
  native complète, sans accélération ni audio HDMI.
  Source : https://www.tonymacx86.com/threads/celeron-1017u-1037u-really-hd2500.129663/
- Tableau Yosemite de la communauté : 8086:0156 Mobile GT1,
  framebuffer Capri, kext HD4000, OpenCL « OOB » — à lire comme
  HD 2500 Core, pas comme promesse Celeron.
  Source : https://www.tonymacx86.com/threads/fix-intel-hd4200-hd4400-hd4600-mobile-on-yosemite.145427/

Conclusion actionnable : la frontière réelle est entre framebuffer
Capri (probable, résolution native) et kext graphique HD4000
(panique probable sur Celeron). Notre étape 1 doit prouver le
framebuffer seul ; l'étape 2 doit identifier précisément où le kext
graphique casse (EU count, MFX/Quick Sync, tables de fréquences).

## 4. Root patches OCLP Ivy Bridge

- OCLP restaure pour HD 4000 (Metal legacy « 3802 », Ventura+) :
  `AppleIntelFramebufferCapri.kext`, `AppleIntelHD4000Graphics.kext`,
  bundles GL/MTL/VA, `AppleIntelGraphicsShared`, `AppleIntelIVBVA`,
  SIP abaissé requis. Sequoia+ exige MetallibSupportPkg (format
  metallib V27 incompatible 3802).
  Sources : https://github.com/dortania/OpenCore-Legacy-Patcher/blob/main/docs/PATCHEXPLAIN.md
  et https://dortania.github.io/OpenCore-Legacy-Patcher/POST-INSTALL.html
- Ivy Bridge = première génération Intel Metal chez Apple
  (HD 4000 et plus récent : oui ; Sandy Bridge HD 3000 : non).
  Source : https://github.com/ant0071/opencore-legacy-patcher/blob/HEAD/docs/FAQ.md

Conclusion : si le kext HD4000 restauré peut être patché pour tolérer
6 EU et l'absence de Quick Sync, la chaîne Metal 3802 existe déjà.
C'est un problème de patch ciblé, pas d'écriture de driver complet —
à condition que la casse soit localisée et pas structurelle.

## 5. Plan d'attaque actionnable

1. **Framebuffer seul** : injecteur actuel, platform-id selon dalle
   (01660003 1366x768 / 01660004 1600x900+), vérifier résolution
   native, connecteurs, stolen memory. Critère : bureau stable.
2. **Kext graphique en observation** : boot verbose, un seul
   changement par boot, photo du point de panique exact. Comparer
   HD 2500 Core (QE/CI rapporté) vs Celeron (panique rapportée) :
   la différence est Quick Sync/MFX et les fusibles GT1.
3. **Patch ciblé** : si la panique est localisée (EU count, MFX),
   patch binaire via WhateverGreen/Lilu ou root patch, jamais de
   binaire Apple commité.
4. **Référence i915/crocus** pour chaque registre touché ; PRM Gen7
   pour l'architecture EU.
5. **Metal** : seulement après accélération OpenGL/QE-CI prouvée,
   via la chaîne 3802 OCLP existante.

## 6. Inconnues à lever sur la machine de Noam

1. Résolution native et type de dalle (LVDS/eDP).
2. DVMT/stolen memory BIOS réglable ou figé.
3. Sorties HDMI/VGA présentes.
4. Point de panique exact avec kext HD4000 chargé, photo verbose.
5. Comportement framebuffer seul avec l'injecteur actuel.
