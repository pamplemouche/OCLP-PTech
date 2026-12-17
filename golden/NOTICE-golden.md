# NOTICE — partie Golden Gate

Licences des composants consommés par `golden/`. Le NOTICE du kit
livré à l'utilisateur est **généré** depuis celui de hao + celui-ci,
jamais écrit de mémoire.

- **hao / hao-runtime** (`lythka/hao`, `lythka/hao-runtime`) : **MIT**,
  code original. Consommés épinglés par commit (voir `pins.json`),
  copyright et licence conservés dans leurs checkouts `vendor/`.
- **OpenCore Legacy Patcher** (Dortania, et OCLP-R dont PTech dérive) :
  **BSD-4-Clause**. La partie Golden Gate consomme en plus l'OCLP
  Dortania épinglé par hao et PatcherSupportPkg 2.0.5 ; leurs notices
  suivent dans le kit.
- **Tierces parties hao** (NOTICE généré depuis
  `third_party/components.tsv` de hao, fetch sparse à la
  reconstruction seulement) : LLVM (Apache-2.0 WITH LLVM-exception),
  dyld/XNU/AvailabilityVersions/MacKernelSDK Apple open source
  (APSL 2.0), Lilu/OpenCorePkg/VirtualSMC (BSD-3), EDK II
  (BSD-2-Patent), frida-gum (wxWindows 3.1), Swift (Apache-2.0 +
  Runtime Exception), zstd (BSD-3 choisi dans nos builds).
- **iPXE (GPL-2.0) : exclu.** Le NetBoot/Ethernet de hao n'est pas
  prouvé sur hardware et traîne une obligation de source GPL à côté
  du binaire. PTech ne livre que la voie USB tant que ce n'est pas
  prouvé ; si NetBoot entre un jour, ce sera avec la source iPXE
  publiée à côté, en composant séparé et optionnel.
- **Binaires Apple : jamais commités, jamais hébergés, jamais en
  artifact.** IPSW, InstallAssistant, KDK, caches dyld, kernel,
  kexts, frameworks, `boot.efi`, cryptex reconstruits, clés AEA :
  téléchargés par l'utilisateur depuis Apple, vérifiés par sha256
  (voir `inputs.json`). Dans le repo : recettes, scripts, rows,
  inventaires texte uniquement.
- **Adaptations tierces** : inspiration et preuves de boot oui, copie
  de code non sans relire leur NOTICE. Aucune adaptation tierce n'est
  copiée dans `golden/` à ce jour.
- macOS sur matériel Apple uniquement : les cibles PTech sont de
  vrais Mac Intel. Pas de cible PC/VM livrée ; la cible `generic`
  reste un outil de test interne.
