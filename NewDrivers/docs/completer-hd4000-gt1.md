# Compléter le driver HD 4000 sur Celeron GT1 — ce qui casse, quoi patcher

Date : 2026-12-18. Aucun push sans accord de Noam. Aucun binaire Apple
dans ce dossier : recettes et code PTech uniquement, les kexts Apple
viennent des root patches OCLP chez l'utilisateur.

## Le principe : un escalier, pas un interrupteur

Le spoof `0x0156 -> 0x0166` fait matcher framebuffer Capri et
accélérateur HD 4000, mais le silicium reste GT1 : 6 EU contre 16,
Quick Sync/MFX désactivé, fréquences 650–1000 MHz. Activer tout d'un
coup = panique sans coupable identifié. On monte donc par profils
(`tools/gt1_profiles.py`), une variable par boot :

| Profil | Activé | Bloqué | Question posée |
|---|---|---|---|
| A framebuffer seul | Capri | accélérateur + VA (`-igfxvesa`) | dalle native stable ? |
| B accélérateur GL | HD4000Graphics, `igfxgl=1` | VA, Metal | l'accélérateur tolère-t-il 6 EU ? |
| C + VA | B + AppleIntelIVBVA | Metal | MFX absent = panique ? |
| D + Metal | B + bundle MTL 3802 | VA | le compilateur MTL tolère-t-il GT1 ? |
| E complet | tout | rien | cible finale seulement si B+C+D verts |

## Matrice de casse, par sous-système

### 1. Quick Sync / MFX / VA — coupable n°1, à désactiver définitivement

Le Celeron n'a pas l'encodage vidéo matériel ; le HD 2500 Core i3
(GT1 aussi, mais Quick Sync présent) est la nuance qui explique les
rapports contradictoires de la communauté. Dortania classe d'ailleurs
le HD 2500 « QuickSync only », sans accélération d'affichage.
Conséquence : `AppleIntelIVBVA` / bundle VA ne doit jamais matcher.
Moyens, par ordre de propreté :

1. `Kernel.Block` OpenCore sur `com.apple.driver.AppleIntelIVBVA`
   (profils A/B/D) — réversible, sans toucher au système.
2. Ne pas appliquer le composant VA des root patches OCLP.
3. Patch Lilu/WhateverGreen futur : forcer l'échec propre de l'init VA
   si le blocage OpenCore ne suffit pas (voir `patches/README.md`).
Perte assumée : pas d'encode/décode H.264 matériel, CPU logiciel.
DRM/PAVP (`igfxpavp`) : sans objet, ne pas forcer.

### 2. EU count / topologie GT2 — le vrai inconnu de l'étape B

Le driver HD 4000 peut lire la topologie (slices/subslices/EU) depuis
les fusibles et s'adapter, ou supposer 16 EU en dur (tables
d'occupation, URB, thread dispatch). Linux i915/crocus prouve que le
matériel sait travailler à 6 EU ; rien ne prouve que le driver Apple
le tolère. Si B panique VA bloqué, la casse est ici ou en PM.
Pistes de patch, dans l'ordre :

1. Propriétés injectées lues par le driver (à inventorier par
   `ioreg` sur un vrai HD 4000, MacBookPro9,2 du père : comparer
   l'arbre IGPU complet GT2 vs GT1 spoofé, diff = notre liste).
2. Patch binaire ciblé via Lilu : constantes EU/slice, jamais
   d'offset inventé — désassemblage du kext restauré par OCLP chez
   l'utilisateur, motif + remplacement documentés dans `patches/`.
3. Réduction des files/threads si hang GPU plutôt que panique.

### 3. Device-id checks — déjà couverts par le spoof, à vérifier partout

Spoof `device-id 66010000` + `AAPL,ig-platform-id` Capri. Vérifier
que chaque personnalité matchée voit 0x0166 : framebuffer,
accélérateur, VA (bloqué), AGPM. Un seul composant qui relit le vrai
0x0156 peut refuser ou prendre un chemin GT1 inexistant chez Apple.
Inventaire : `ioreg -l | grep -i -E "device-id|0166|0156"` par profil.

### 4. Platform-id / connecteurs — étape A, déjà documentée

Voir `recherche-framebuffer.md` : 03 (1366, LVDS+3DP), 04 (1600+,
dual-link, LVDS seul), 09 (eDP). Dual-link `30020000`, fbmem 8 Mo si
corruption, DVMT BIOS aligné, IMEI série 6 si applicable.

### 5. Firmware GuC/HuC — faux problème en Gen7, ne pas y toucher

GuC/HuC n'existent qu'à partir de Gen9 (Skylake). Ivy Bridge Gen7
n'a ni GuC ni HuC, ni côté Linux i915 ni côté Apple. `igfxfw=2`
(Apple GuC, chipsets série 300) est sans objet ici et ne doit pas
être ajouté. Seul levier firmware pertinent : `-disablegfxfirmware`
en test B/C/D si boucle d'init graphique, à retirer dès que stable.

### 6. Power management / fréquences / RC6

Tables GT2 : fréquences max supérieures au Celeron (1000 MHz), RC6,
RPS. Risques : hang au changement de fréquence, écran noir au réveil,
AGPM sans profil pour ce couple SMBIOS/GPU. Leviers : SMBIOS portable
cohérent (MacBookPro9,2), SSDT-PLUG/CPUFriend pour le CPU, test
veille/réveil seulement après bureau stable, journal des fréquences
si outil dispo. Ne pas empiler de patch PM avant d'avoir un bureau B.

### 7. Metal — seulement après B stable

`igfxgl=1` + `disable-metal` d'abord (GL). Metal legacy 3802 ensuite
(profil D, VA toujours bloqué) : le bundle MTL suppose GT2, le
compilateur AIR->Gen7 peut émettre pour 16 EU. Échec D propre =
rester en GL, ce n'est pas un échec du chantier.

## Checklist panique (chaque boot de test)

1. EFI de secours intacte, un seul changement vs boot précédent.
2. Photo dernière ligne verbose + profil (A..E) noté au journal.
3. Si bureau : `ioreg` IGPU, résolution, transparence, vidéo test.
4. Coller log/panique dans `tools/analyze_panic.py`, noter la cause
   classée, appliquer l'action proposée, un seul changement.
5. Jamais réactiver VA après une panique C confirmée MFX.

## Ce qu'on ne fera pas

- Committer un kext/bundle Apple, patché ou non.
- Inventer offsets de patch binaire sans désassemblage vérifié.
- Promettre Quick Sync, DRM ou Metal : matériellement absents ou
  non prouvés sur GT1.

## Sources

- Dortania GPU Buyers Guide, Intel (GT1 exclu, HD 2500 QuickSync only) :
  https://dortania.github.io/GPU-Buyers-Guide/modern-gpus/intel-gpu.html
- WhateverGreen boot-args (`igfxgl`, `disable-metal`, `-igfxvesa`,
  `-disablegfxfirmware`, `igfxfw` série 300) :
  https://github.com/acidanthera/WhateverGreen
- Celeron 1017U/1037U communauté (framebuffer seul OK, kext HD4000
  panique) : voir `recherche-celeron.md`.
- GuC/HuC Gen9+ uniquement, i915 : voir `recherche-celeron.md` §2.
