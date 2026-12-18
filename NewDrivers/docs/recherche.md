# Recherche — 0x0156 vs 0x0166, OCLP, WhateverGreen, i915

## Le GPU de Noam

- Celeron 1000M : Ivy Bridge-M 2 cœurs, 1,8 GHz, GPU Intel HD sans numéro,
  base HD 2500 réduite, 650–1000 MHz, device-id `0x0156`, GT1.
  Quick Sync, Turbo, VT-d désactivés.
- HD 4000 (`0x0166` mobile) : GT2, 16 EU contre 6 EU pour le GT1,
  fréquences supérieures, Quick Sync présent. Même génération Gen7,
  même famille de framebuffer Capri, mais pas le même silicium.
- Conséquence : le spoof `0x0156 -> 0x0166` peut faire matcher le
  framebuffer Capri, mais tout code qui suppose 16 EU, Quick Sync ou les
  tables de fréquences GT2 peut planter ou mal rendre.

## Dortania / WhateverGreen

- GPU Buyers Guide Dortania : iGPU Pentium/Celeron/Atom exclus, GT1 non
  supporté, Apple n'utilise que GT2+.
- ig-platform-id Ivy mobile : `0x01660003` (1366x768), `0x01660004`
  (1600x900+). Le premier test de Noam dépend de la résolution de sa dalle,
  à confirmer. Desktop : `0x01620005` et variantes, non pertinent ici.
- WhateverGreen : `framebuffer-patch-enable`, `framebuffer-stolenmem`,
  `framebuffer-fbmem`, patch connecteurs `framebuffer-conX-*`, boot-args
  de test `igfxframe=`, `-igfxfbdump` pour dumper les tables.
  DeviceProperties en little-endian.

## Root patches OCLP HD 4000

OCLP restaure pour Ivy Bridge (Metal legacy 3802, Ventura+) :
`AppleIntelFramebufferCapri.kext`, `AppleIntelHD4000Graphics.kext`,
bundles GL, MTL, VA, `AppleIntelGraphicsShared`, `AppleIntelIVBVA`.
SIP abaissé requis. C'est la brique de l'étape 2 : si ces kexts matchent
le GT1 spoofé sans paniquer, l'accélération partielle devient envisageable.
À vérifier en premier : IOPCIPrimaryMatch du kext HD4000 restauré et
comportement sur EU count.

## Registres i915 Linux (référence libre)

Le driver Linux i915 connaît le GT1 Ivy : `intel_device_info` gen7,
`IS_IVYBRIDGE`, tables de connecteurs, stolen memory, RC6, fréquences.
Sources à étudier pour les différences GT1/GT2 : `drivers/gpu/drm/i915`
(`i915_pci.c`, `intel_device_info.c`, `display/intel_display.c`).
Aucun code copié : référence de registres et de comportement uniquement,
licences respectées.

## Inconnues à lever sur la machine de Noam

1. Résolution native de la dalle, connecteur interne LVDS ou eDP.
2. DVMT / stolen memory réglable dans le BIOS ou figé.
3. Sorties physiques : HDMI, VGA, les deux.
4. Comportement actuel avec l'injecteur v1 : boot, résolution, panique.
