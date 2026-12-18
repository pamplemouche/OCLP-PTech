# Retours communauté — hao Golden Gate, limites, HD 4000

Recherche 2026-12-18 pour OCLP-PTech, cible MacBookPro9,2 (13" mi-2012,
HD 4000). « Démontré » = recoupé par tiers, « annoncé » = projet seul.

## État hao

- Cible prouvée unique : MacBookPro9,2, macOS 27.2.1 `26B131`, bureau
  atteint, Metal HD 4000 accéléré (argument buffers et ASTC ajoutés au
  compilateur legacy, décodage vidéo matériel, YouTube 1080p annoncé).
  Autres Mac/PC non testés, image `generic` expérimentale non démontrée.
- Adaptations tierces documentées : MacBookPro9,1 (HD 4000 + GT 650M,
  GPU switching, Wi-Fi/Bluetooth/audio/USB, Xcode 27.2 et Clang 21
  fonctionnels), X299/Radeon VII, RX 6900 XT, premier boot Penryn sans AVX.
- Aucune release publique téléchargeable vérifiée au 2026-12-17/18 malgré
  le README v0.0.1 : builder depuis le source épinglé, ou attendre.
  v0.0.2 annoncée : Metal27 natif au lieu du Metal OCLP, support élargi.
- Installation destructive : image ~80 Gio, workspace ~160 Gio,
  téléchargements ~44 Go (37,7 avec IPSW partiel PTech), disque cible
  entièrement écrasé, premier démarrage long (préparation des caches).

## Limites connues

- Sécurité réduite assumée : SIP abaissé, AMFI relaxé, kext non signé.
  Mac de test uniquement, jamais machine principale ni données sensibles.
- JIT guest non supporté : code ARM généré à l'exécution (MAP_JIT) ne
  tourne pas, Safari/JavaScriptCore pénalisés.
- En chantier selon les retours : Wi-Fi selon carte, Terminal, Xcode
  partiel, FAT/exFAT/NTFS, écrans externes, prise casque, Thunderbolt,
  deep sleep désactivé.
- Bus factor : projet jeune (2026-11-10), générateurs de tables
  d'interface non publiés, dépendance à lythka à chaque point release.

## Mises à jour 27.x

- Pas de mise à jour macOS normale : une update Apple reconstruit les
  kernel collections et casse l'assemblage hao. Updates bloquées par
  recette `golden-gate-update-policy`.
- macOS 27.3 `26C62` sorti le 2026-12-14, 27.4 beta le 2026-12-15 :
  **rester sur 27.2.1 `26B131`**, seules tables d'interface hao
  disponibles. Chaque 27.x = nouvelle image reconstruite, pas un update.
- Tahoe donneur : 26.7.3 `25G342` épinglé ; Tahoe 26.7.4 sorti aussi,
  ne pas changer de donneur sans revalidation complète.

## Root patches HD 4000 : Tahoe et Golden Gate

- Tahoe 26 : patchset OCLP « Intel Ivy Bridge Graphics », Legacy Metal
  3802, Monterey→Tahoe, 19 fichiers sur Tahoe, MetallibSupportPkg requis
  dès Sequoia (format metallib V27 incompatible 3802). Restaure
  AppleIntelFramebufferCapri, AppleIntelHD4000Graphics, bundles
  MTL/GLDriver, compilateurs shader rétrogradés 13.2.1.
- Golden Gate 27 : hao intègre les recettes OCLP `oclp-metal-3802` et
  `oclp-intel-hd4000` dans l'image (pas de root patch post-install :
  tout est préconstruit), plus réparations metallib et shims
  argument-buffers/ASTC propres à hao. En 26B131, Metal/OpenCL/
  AppleGVA/GPUCompiler de 27 sont conservés par-dessus les bases Tahoe.
- Conséquence boot 9,2 : si l'image est construite avec les recettes
  épinglées, l'accélération doit être là dès le premier bureau ; un
  bureau lent/non accéléré = overlay OCLP absent ou metallib non
  réparé, pas un problème de kernel.

## Ce qui aidera au boot MacBookPro9,2

1. Rester sur les pins exacts : hao `63b057b`, hao-runtime `273ba98`,
   IPSW 27.2.1 `26B131`, donneur Tahoe 26.7.3 `25G342`, OpenCore 1.0.8.
2. Disque externe GPT, EFI sur ESP, Sequoia interne intact, photo de
   `diskutil list` avant toute écriture, confirmation du disque cible.
3. Premier boot : patience (caches), verbose si écran noir, photo de
   l'écran de panique, ne pas lancer Software Update.
4. Vérifier au bureau : résolution native 1280×800, Metal (Maps 3D),
   Wi-Fi, audio, USB, batterie. Noter ce qui manque, un point à la fois.
5. Sessions courtes : téléchargements reprenables préparés en amont,
   construction fractionnée, aucun re-téléchargement d'une pièce vérifiée.

## Sources

- hao : https://github.com/lythka/hao-patcher
- hao-runtime : https://github.com/lythka/hao-runtime
- Adaptation 9,1 : https://www.insanelymac.com/forum/topic/363447-lythkas-hao-%E2%80%94-macos-golden-gate-27-on-intel-macbookpro91/
- Olarila, absence de release : https://olarila.com/topic/49615-hao-patcher-macos-27-golden-gate-on-the-2012-intel-macbook-pro/
- Root patches OCLP : https://oclp.dev/root-patching/
- Dortania post-install : https://dortania.github.io/OpenCore-Legacy-Patcher/POST-INSTALL.html
- macOS 27.3 : https://eclecticlight.co/2026/12/14/apple-has-just-released-updates-to-macos-golden-gate-27-3-tahoe-26-7-4-sequoia-15-8-4/
- Recherche interne 2026-12-17 : `hao-et-communaute.md`, `integration-hao.md`
