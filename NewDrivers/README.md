# NewDrivers — GPU Celeron 1000M (Intel HD 0x0156)

Chantier long terme PTech : rendre le GPU intégré du Celeron 1000M de Noam
(Ivy Bridge GT1, device-id `0x0156`, 8 Go RAM) utilisable sous macOS.

## Plan honnête, par étapes

1. **Framebuffer propre** (réaliste, semaines) : résolution native de l'écran
   interne, rétroéclairage, sorties HDMI/VGA, via spoof `0x0166` +
   `AAPL,ig-platform-id` Capri + patchs WhateverGreen. C'est l'étape 1,
   rien d'autre ne compte avant.
2. **Accélération partielle** (difficile, mois) : faire matcher le driver
   HD 4000 restauré par les root patches OCLP (`AppleIntelHD4000Graphics`,
   GL/MTL/VA bundles) sur le GT1, en corrigeant ce qui suppose GT2
   (unités d'exécution, Quick Sync absent, fréquences). Résultat visé :
   interface utilisable, pas fluide comme un vrai HD 4000.
3. **Metal** (lointain, incertain) : le bundle MTL HD 4000 suppose GT2.
   Aucune promesse. Si l'étape 2 donne du GL stable, on réévaluera.

## Vérités de départ

- Dortania exclut les iGPU Pentium/Celeron/Atom : GT1, Apple n'a utilisé
  que GT2 et au-dessus. Aucun support natif, jamais.
- Un injecteur codeless ne crée pas de driver : il fait matcher l'existant.
  `PTechIntelHDInjector` (déjà dans l'EFI Creator) est le point de départ,
  pas la solution.
- Aucun binaire Apple dans ce dossier, jamais : recettes, profils, code
  PTech uniquement. Les kexts Apple viennent des root patches OCLP chez
  l'utilisateur.
- Cible réaliste d'abord : Ventura/Sequoia via OCLP. Golden Gate ensuite,
  une fois le boot prouvé sur le MacBookPro9,2.

## Contenu

- `docs/recherche.md` — HD 4000 OCLP, WhateverGreen, 0x0156 vs 0x0166, i915.
- `docs/checklist-test.md` — protocole de test sur le PC de Noam, sessions
  courtes, un changement à la fois.
- `docs/journal.md` — journal du chantier.
- `profiles/` — profils DeviceProperties testables (JSON + plist généré).
- `tools/make_injector.py` — générateur d'injecteur amélioré (variantes
  platform-id, stolenmem, connecteurs), stdlib, testé.
- `docs/completer-hd4000-gt1.md` — matrice de casse (MFX, EU, PM,
  Metal), escalier d'activation A..E, checklist panique.
- `tools/gt1_profiles.py` — fragments OpenCore par profil (spoof,
  `igfxgl=1`, blocage VA), une variable par boot.
- `tools/analyze_panic.py` — classification log/panique par cause.
- `patches/` — format de recette de patch, aucun binaire Apple.
- `tests/` — tests du générateur.

## Règle de travail

Un changement à la fois, résultat noté dans le journal, photo si échec.
Prévenir Noam avant tout push.
