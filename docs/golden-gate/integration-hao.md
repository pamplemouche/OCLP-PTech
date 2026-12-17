# Intégration hao dans OCLP-PTech — document d'exécution

Date : 2026-12-17. Carte blanche de Noam, sans Mac, il testera à la fin.
Aucun push dans ce document : c'est le plan que les étapes suivantes exécutent.
Base : `hao-et-communaute.md`, `code-x64-macos27.md`, `audit-repo.md`
(même dossier), re-vérifiés le 2026-12-17 via le connecteur GitHub.

## 0. État vérifié aujourd'hui (2026-12-17)

| Élément | État |
|---|---|
| `lythka/hao` HEAD | `63b057bdd84307c0dba9582d0945977cafe4d1f2` (2026-12-13, « golden-gate-metal-libraries ») |
| `lythka/hao-runtime` HEAD | `d25585f7d4ad1215953fc0ee2fe9876c339e5944` (2026-12-08) |
| Payload runtime épinglé par hao | commit `273ba98` (row `hao_runtime`, `docs/inputs.md`) — **pas** le HEAD runtime : on épingle ce que hao épingle, pas le dernier commit |
| Cibles hao existantes | `release/targets/mbp92.json`, `release/targets/generic.json` — rien d'autre |
| Profils | `profiles/mbp92-26B131.json` (image 80 Gio, workspace 160 Gio), `generic-26B131`, variantes beta/dev |
| Packs matériel | `patches/packs/` : `base`, `mbp92`, `intel-hd4000`, `metal-3802`, `metal-3802-extras`, `metal27`, `wifi-broadcom-modern`, `audio-modern`, `recovery`, `recovery-mbp92`, `generic`, `os-extras`, `dev`, `user-opencore` |
| Recettes EFI | `patches/efi/` : `hao-opencore`, `opencore-base`, `opencore-mbp92`, `opencore-generic`, `opencore-user` |
| Builder EFI | `release/stages/build-efi.py` : invoque uniquement le builder de configuration modèle d'OCLP, réglages explicites, modèle externe, ne sonde pas l'hôte |
| OCLP épinglé par hao | Dortania `e2107e05d9ce574e9ac3fd8b223e20a2edb7ba53` + patch d'intégration, PatcherSupportPkg **2.0.5**, OpenCore **1.0.5** |
| Release publique hao | toujours aucune au 2026-12-17 → build depuis source épinglé |
| OCLP-PTech | snapshot OCLP-R 3.1.9 / PatcherSupportPkg 1.11.8, 2 mois de retard Tahoe, ForceX86Exec et patchset hybride = code mort (audit §2.5-2.7) |

Décision structurante : **OCLP-PTech devient l'intégrateur** (catalogue de
modèles legacy + EFI/UX), **hao reste le moteur** (image en couches +
traducteur ARM), consommé en submodule épinglé. On ne réécrit ni le
traducteur, ni le pipeline d'image, ni les recettes système.

---

## 1. Architecture cible dans OCLP-PTech

### 1.1 Arborescence

```
OCLP-PTech/
├─ oclp_r/                  # existant : patcher Tahoe et antérieurs (inchangé de rôle)
├─ golden/                  # NOUVEAU : tout ce qui vise macOS 27
│  ├─ hao/                  # submodule lythka/hao @ 63b057b (épinglé, jamais édité)
│  ├─ hao-runtime/          # submodule lythka/hao-runtime @ 273ba98 (le pin de hao)
│  ├─ targets/              # cibles modèles PTech (format §2), une par modèle
│  │  ├─ mbp92.json         # copie de référence = cible hao, sert de test de non-régression
│  │  └─ <modele>.json
│  ├─ profiles/             # profils d'image PTech (miroir du format hao profiles/)
│  ├─ packs/                # packs matériel PTech supplémentaires (format hao patches/packs/)
│  ├─ inputs/               # rows d'inputs PTech (URL Apple + sha256 + taille, §1.2)
│  ├─ inventory/            # inventaires texte par build (26B131.json…) — texte seulement
│  └─ NOTICE-golden.md      # licences de la partie Golden Gate (§4)
├─ tools/golden/            # scripts PTech : capture profil, validation cible, kit
└─ .github/workflows/golden-*.yml
```

Règles :

- **Submodules épinglés par commit, jamais de branche flottante.** Mise à
  jour = commit explicite « bump hao to <sha> » avec re-validation (§5,
  étape 9). Le pin runtime suit le pin de hao (`273ba98`), pas le HEAD
  runtime : les tables d'interface sont générées pour un build macOS et un
  runtime donnés, mélanger les versions casse le contrat.
- **Aucun fichier du submodule n'est édité.** Toute adaptation PTech vit
  dans `golden/targets|profiles|packs|inputs` et est injectée au build
  (copie dans un arbre de travail éphémère, ou chemins passés en
  paramètres). Si un correctif hao est nécessaire : PR upstream chez
  lythka, ou patch porté dans `golden/patches-hao/` appliqué au checkout
  en CI, documenté, jamais silencieux.
- **ForceX86Exec et le patchset hybride sont retirés** de la route 27
  (audit : placebo + payload inexistant). Le kext peut rester dans le repo
  comme archive, mais plus rien ne l'injecte pour Golden Gate : HaoExec
  fait ce travail pour de vrai.
- La partie Tahoe d'OCLP-PTech continue de vivre sa vie (resync OCLP-R
  3.4.1 = chantier séparé, pas un prérequis de Golden Gate : hao épingle
  son propre OCLP Dortania + PatcherSupportPkg 2.0.5, indépendamment de
  la version d'OCLP-R dans PTech).

### 1.2 Rows d'inputs (le contrat de téléchargement)

Format hao repris tel quel : une row = URL d'origine + sha256 + taille,
téléchargement par l'utilisateur/CI depuis le serveur d'origine,
vérification avant tout usage, **rien n'est hébergé par PTech**.
Valeurs vérifiées le 2026-12-17 dans `docs/inputs.md` et
`release/release-classes.json` de hao @ `63b057b` :

| Row | Fichier | URL d'origine | SHA256 |
|---|---|---|---|
| `ipsw_27_0` | `UniversalMac_27.2.1_26B131_Restore.ipsw` (25 595 954 706 o) | `https://updates.cdn-apple.com/2026FallFCS/c202a724-db7e-4d56-917b-110aa0226507/UniversalMac_27.2.1_26B131_Restore.ipsw` | `233e85a09887579d47d0b195e7db72be7f204261059c6946f719acf6b300814f` |
| `installer` (Tahoe donneur) | `InstallAssistant.pkg` 26.7.3 (25G342), produit `142-54128` (18 388 869 343 o) | `https://swcdn.apple.com/content/downloads/02/21/142-54128-A_OWMUBNYT6S/xlorkwl2msc8dgn34ayr8dk2jm8xka68z3/InstallAssistant.pkg` | `3d9551b7a18c1fa2f86e7002a132ec3db34d7915fa842cb1e890480b51be4ef3` |
| `kdk` (Tahoe) | `Kernel_Debug_Kit_26.7.3_build_25G342.dmg` | miroir dortania/KdkSupportPkg `25G342`, ou Apple Developer downloads | `219f27c7e039b6ab3426496e0d5852d55a31d00b3d3984d855cba04377c5dba0` |
| `oclp_support` | PatcherSupportPkg **2.0.5** `Universal-Binaries.dmg` | `https://github.com/dortania/PatcherSupportPkg/releases/download/2.0.5/Universal-Binaries.dmg` | `1c290781bc726759ff37a110ffcb7182a6c6fd3d8ebce112d134d482c8de52a3` |
| `opencore` | OpenCore **1.0.5** RELEASE (DEBUG en option diagnostic) | `https://github.com/acidanthera/OpenCorePkg/releases/tag/1.0.5` | RELEASE `2608743afe81001114a85b6fba6555edbc43813b82538e1f70220aeb0662d8be`, DEBUG `db0720000455502b34ad5a0fc53114f7cd6d388bc6af7636e8a530276a6bf0a1` |
| `hao_runtime` | payload construit depuis hao-runtime @ `273ba98` | build local/CI (§3.2), pas de téléchargement | row répertoire, manifest vérifié fichier par fichier |
| `ipsw_tool` | blacktop/ipsw 3.1.737 | release GitHub blacktop | selon row hao `common/` |

Notes :

- On reste sur **27.2.1/26B131**, pas 27.3/26C62 : c'est le build pour
  lequel les tables d'interface hao-runtime existent. 27.3 = chantier de
  suivi quand lythka publie les tables (§5 risque R2).
- Le KDK utile est celui de **Tahoe**, pas de Golden Gate (aucun kext
  Intel dans le KDK 27).
- Les rows PTech ne dupliquent pas celles de hao : `golden/inputs/`
  contient un manifeste qui **référence** les rows du submodule et
  n'ajoute que ce qui est propre à PTech (ex. PatcherSupportPkg plus
  récent le jour où on le valide, jamais en silence).

### 1.3 ESP / EFI : la règle d'or

**Jamais d'EFI OCLP stock régénéré pour macOS 27.** L'ESP Golden Gate est
produite par la chaîne hao, augmentée des réglages modèle PTech :

1. `release/stages/build-efi.py` (hao) invoque le builder de
   configuration modèle d'OCLP épinglé (`e2107e05…`) avec le profil
   matériel de la cible (`oclp_hardware_profile` du target JSON, §2) —
   réglages explicites, aucun sondage de l'hôte, aucun réglage lu dans
   les préférences OCLP de la machine de build.
2. Les recettes `patches/efi/hao-opencore` + `opencore-<modele>`
   appliquent les ajouts hao : correctifs régénérés contre le BootKC du
   build, `auxKCAtBoot=false`, sécurité réduite (`csr-active-config
   0x803`, `amfi_get_out_of_my_way=1`, Secure Boot off), Lilu + plugins +
   kexts hao (HaoExec, IntelCommpage…).
3. Le build publie un `boot-efi.zip` apparié à l'image (même build, même
   BootKC) : c'est ce zip, et lui seul, que l'utilisateur installe sur
   l'ESP en fin de parcours. Le patcher PTech refuse explicitement de
   « régénérer l'EFI » pour une installation Golden Gate et explique
   pourquoi (perte des ajouts hao = boot cassé).
4. Le background PTech et le thème OpenCanopy peuvent s'appliquer dans
   cette chaîne (recette EFI PTech), jamais par-dessus après coup.

Conséquence pour le code existant : `oclp_r/efi_builder` reste l'outil
Tahoe et antérieurs. Pour 27, PTech pilote `build-efi.py` en sous-processus
avec le target JSON — pas de deuxième générateur de config.plist.

---

## 2. Format « cible modèle »

### 2.1 Le format hao, tel qu'il existe

`release/targets/mbp92.json` (vérifié) contient :

- `model`, `board_id` (`Mac-6F01561E16C75D06`), `gpu` en clair ;
- `facts` : ce contre quoi les `requires` des recettes sont vérifiés
  (`gpu: ["intel-ivb"]`, `firmware`, + flags CPU du profil) ;
- `oclp_hardware_profile` (format 1) : modèle, board_id, vendeur
  firmware, capteur de lumière, webcam PCIe, CPU (nom, flags, leafs),
  SSD SATA tiers, puce T1, inventaire PCI complet (nom, vendor/device,
  class, chemins ACPI et PCI), et `oclp_patch_sets_record` — les patch
  sets qu'OCLP sélectionne pour ce modèle sous Darwin 25, dans l'ordre
  (pour le 9,2 : Metal 3802 Common, Metallibs Tahoe, Big Sur GVA,
  Monterey/Big Sur OpenCL, Tahoe Graphics, Intel Ivy Bridge, Modern
  Wireless Common, Modern Audio), chaque champ avec sa source déclarée
  (`sources` : ioreg du vrai Mac, sysctl, datasets OCLP…) ;
- `esp` : archive ESP historique épinglée par sha256 (chemin retiré pour
  le runner Golden Gate, conservé pour les chemins Tahoe/Recovery).

Et côté packs, `patches/packs/mbp92.json` : `detect.board_ids`,
`oclp_patchsets`, `phase: installer`, `proven_on: ["MacBookPro9,2"]`,
`layer: platform`, `kind: model`, `platform: apple-intel`. Les packs
matériel (`intel-hd4000`, `metal-3802`, `wifi-broadcom-modern`,
`audio-modern`…) sont séparés du pack modèle : un modèle = une
combinaison de packs.

### 2.2 Le format PTech : même format, catalogue en plus

PTech ne crée pas un format concurrent. Une cible PTech = un fichier
`golden/targets/<id>.json` au format hao ci-dessus, **plus** un bloc
`ptech` purement descriptif (ignoré par hao) :

```json
{
  "model": "MacBookPro9,2",
  "board_id": "Mac-6F01561E16C75D06",
  "gpu": "Intel HD Graphics 4000 (Ivy Bridge)",
  "facts": { "gpu": ["intel-ivb"], "firmware": "none" },
  "oclp_hardware_profile": { "format": 1, "...": "capturé sur le vrai Mac" },
  "ptech": {
    "status": "proven | adapted | untested | blocked",
    "packs": ["mbp92", "intel-hd4000", "metal-3802", "wifi-broadcom-modern", "audio-modern"],
    "oclp_catalogue": { "gpu_family": "intel-ivb", "wifi": "broadcom-modern", "audio": "modern", "t1": false },
    "tested": { "build": "26B131", "by": "lythka", "date": "2026-11-15", "notes": "bureau, Metal, Wi-Fi, sleep OK" },
    "warnings": ["disque effacé à l'installation", "sécurité réduite"]
  }
}
```

Règles de catalogue :

- `status` ne passe à `proven` que sur preuve de boot bureau documentée
  (qui, quand, quel build). `adapted` = boot rapporté par un tiers ou
  adaptation en cours. `untested` = cible générée depuis le catalogue
  OCLP, jamais bootée. L'UX affiche le statut tel quel, sans embellir.
- Le profil matériel se **capture sur le vrai Mac** (script
  `tools/golden/capture-profile` : ioreg IODeviceTree, sysctl CPU,
  inventaire PCI, patch sets OCLP Darwin 25) — pas deviné depuis une
  fiche technique. Sans capture, la cible reste `untested` et le kit
  refuse l'installation destructive (diagnostic seulement).
- Chaque pack matériel nouveau suit le format `patches/packs/*.json` de
  hao (`detect`, `proven_on`, `layer`, `kind`) pour rester
  upstreamable.

### 2.3 Premier modèle, et matrice d'extension

**Premier modèle : MacBookPro9,2**, même si le Mac de Noam est inconnu.
Raisons : c'est la seule cible prouvée de bout en bout, elle sert de
test de non-régression de toute la chaîne PTech (si notre intégration
casse le 9,2, elle est fausse), et son patchset actuel suppose déjà
HD4000/Ivy Bridge. Le Mac de Noam devient la **deuxième** cible, dès
qu'il donne le modèle et lance la capture de profil — c'est aussi son
premier test réel.

Extension par famille GPU, du plus proche au plus loin du prouvé :

| Priorité | Famille GPU | Modèles types | Ce qui existe déjà | Risque principal |
|---|---|---|---|---|
| 0 | Intel HD 4000 (Ivy Bridge, 3802) | MacBookPro9,2 (prouvé), 9,1 (adapté tiers, GT 650M/GMUX) | packs `intel-hd4000`, `metal-3802`, fixes argbuf/ASTC hao | GMUX double GPU sur 9,1 et Retina |
| 1 | Intel HD 3000/4000 autres châssis Ivy/Sandy | MacBookAir5,x, iMac13,x, Mac mini6,x, MacBookPro8,x (HD3000) | même stack 3802, profils à capturer | Wi-Fi/audio par châssis, HD3000 = 3802 plus fragile |
| 2 | Intel Iris/HD 5000-6000 (Haswell/Broadwell, 3802) | MacBookPro11,x/12,1, MacBookAir6,x/7,x, iMac14,x/15,x | patch sets OCLP Tahoe Graphics | metallibs Tahoe par génération, T1 absent (bon), écrans Retina 5K |
| 3 | Intel HD 530/630 (Skylake/Kaby Lake, natif Tahoe) | MacBookPro13,x/14,x, iMac17,x/18,x | GPU natif donneur Tahoe, pas de 3802 | **T1** (Touch ID/Apple Pay), Wi-Fi moderne, barre Touch Bar |
| 4 | NVIDIA Kepler (3802) | iMac13,x/14,x dGPU, MacBookPro10,x/11,x dGPU | patch set Kepler OCLP | GMUX, metallibs, décodage vidéo |
| 5 | AMD GCN 1-4 / GCN 5 Vega (3802/31001) | Mac Pro 6,1, iMac15,1/17,1 dGPU, MacBookPro15,x (Vega) | interposer 31001 OCLP | flicker/crashes rapportés sur RX 6900 XT chez hao tiers, T2 sur 2018+ |
| 6 | AMD Polaris/Navi (natif Tahoe) | iMac18,x/19,x, Mac mini8,1 eGPU… | drivers natifs donneurs | **T2** sur la plupart : hors périmètre tant que T2 n'est pas traité |
| 7 | Non-Metal (Tesla/Fermi/Maxwell/Pascal, AMD TeraScale, Intel Gen1/2) | Mac Pro 3,1-5,1 dGPU anciens, iMac 2007-2011 | frameworks non-Metal OCLP (Sequoia) | pas de Metal du tout : WindowServer 27 + Liquid Glass sans GPU = probablement inutilisable, à prouver avant de promettre |

Hors périmètre explicite pour l'instant : Macs T2 (2018-2020), Fusion
Drive, Core 2 Duo (runtime sans SSE4.2/POPCNT — le profil Penryn tiers
existe mais n'est pas dans hao), tout ce qui exige le JIT guest
(Safari/JSC complet).

Wi-Fi et audio suivent la même logique de packs : `wifi-broadcom-modern`
existe ; legacy Broadcom (BCM94322/94328…), Atheros, Intel Wi-Fi et
audio legacy = packs à créer depuis les patch sets OCLP correspondants,
un par famille, prouvés un par un.

---

## 3. UX patcher et répartition du travail (CI vs Mac de Noam)

### 3.1 Parcours utilisateur

1. **Détection** : modèle + board_id lus sur la machine (ou choisis dans
   le catalogue pour préparer une clé depuis un autre Mac). Le statut de
   la cible (`proven/adapted/untested`) est affiché avant tout le reste.
2. **Avertissements, avant téléchargement** : sécurité réduite (SIP
   abaissé, AMFI off, Secure Boot off, programmes re-signés — texte
   repris de `docs/security.md` de hao, en français), disque interne
   **entièrement effacé** à l'installation (≥110 Go), aucune mise à jour
   macOS possible ensuite, Mac de test dédié, sauvegarde Time Machine
   exigée en case à cocher explicite.
3. **Téléchargements Apple vérifiés** : les 3 archives Apple (IPSW
   27.2.1, InstallAssistant Tahoe, KDK Tahoe, ~48 Go au total) +
   PatcherSupportPkg/OpenCore, depuis leurs serveurs d'origine,
   sha256 vérifiés contre les rows, reprise sur interruption. Rien
   n'est téléchargé depuis PTech.
4. **Préparation de la clé** : `hao create-installer` piloté par PTech
   avec le profil de la cible ; clé USB 64 Go+ effacée ; ~25 min après
   téléchargement. Le `boot-efi.zip` apparié est généré dans la même
   passe, jamais régénéré après.
5. **Installation** : boot sur la clé (Recovery Tahoe privée de hao),
   installation + reconstruction du shared cache sur la cible =
   plusieurs heures. Journal complet conservé (`hao report`).
6. **Premier boot et rapport** : checklist de test (bureau, Metal,
   Wi-Fi, audio, sleep, USB) remplie par l'utilisateur, rapport
   exportable qui fait passer la cible de `untested` à `adapted/proven`.
7. **Rollback** : avant installation, le kit propose une clé de secours
   Tahoe/OCLP classique et rappelle que le retour = réinstallation
   Tahoe depuis cette clé + restauration Time Machine. Il n'y a pas de
   désinstalleur hao, et le kit ne prétend pas le contraire. Les
   mises à jour macOS sont bloquées par la recette
   `golden-gate-update-policy`, avec explication dans l'UX.

### 3.2 Ce qui se fait sans Mac : la vérité sur GitHub Actions

Limites vérifiées le 2026-12-17 : runner macOS standard GitHub-hosted =
**14 Go de disque** (arm64 M1 : 3 vCPU/7 Go RAM, label `macos-26` ;
Intel : 4 vCPU/14 Go, `macos-26-intel` ; `macos-14` retiré le
2026-11-02), job plafonné à 6 h, quota artifact 500 Mo sur le plan Free
(partagé compte). Or un build d'image hao complet exige ~175 Go libres
(image 80 Gio + workspace 160 Gio sparse) et ~48 Go de téléchargements.

**Conclusion nette : l'image Golden Gate ne se construira jamais sur un
runner GitHub standard.** Ce qui s'y fait, et qui suffit à avancer sans
Mac :

| Job CI | Runner | Produit | Critère |
|---|---|---|---|
| `golden-validate` | ubuntu | validation des target/profile/pack JSON PTech contre le format hao, cohérence catalogue, lint des rows (URL+sha256 présents) | vert sur mbp92 + generic |
| `golden-plan` | ubuntu/macos | `release/patches.py plan` + `hao explain`/`hao verify` en mode sec sur le profil mbp92 : liste des rows et recettes requises | plan identique à celui de hao amont pour mbp92 |
| `golden-efi` | macos-26 | `build-efi.py` avec profil mbp92 externe → ESP de base + `base-efi.json` de provenance ; validation config.plist (ocvalidate) | EFI générée, hash stable entre deux runs |
| `golden-runtime` | macos-26 / xcode-27 | compilation hao-runtime @ `273ba98` (libhao, hao-stub, HaoExec) + tests unitaires du runtime qui ne demandent pas le root System | binaires produits, tests verts |
| `golden-inventory` | ubuntu | inventaire x86_64 par requêtes Range sur l'IPSW (outil `ipsw --remote --ranged`, aucun téléchargement complet) : images du cache Rosetta, racines avec/sans slice Intel | inventaire 26B131 commité en texte, diff vide vs attendu |
| `golden-kit` | macos-26 | assemblage du **kit testable** (ci-dessous) | artifact < 500 Mo, manifest + sha256 |

**L'artifact que Noam testera** n'est donc pas une image macOS (ce serait
redistribuer Apple, et ça ne tient ni sur le runner ni dans le quota) :
c'est un **kit d'installation** contenant le patcher PTech (app/CLI), le
submodule hao épinglé, les cibles/profils/packs, les rows d'inputs, le
payload hao-runtime compilé en CI, l'EFI de base de sa cible, et le
script de capture de profil. Sur son Mac, le kit télécharge les
archives Apple vérifiées et construit la clé localement — exactement le
modèle hao (« end users supply the three Apple archives »).

Ce qui exige son Mac, et lui seul : capture du profil matériel réel,
téléchargement des ~48 Go, création de la clé USB, installation
(destructive), reconstruction du cache, boot et checklist. Tout le
reste — code, validation, EFI, runtime, inventaire, kit — se fait sans
Mac, en CI et ici.

---

## 4. Licences et NOTICE

- **hao / hao-runtime : MIT** (code original). Submodule épinglé,
  copyright et licence conservés, mention dans `golden/NOTICE-golden.md`.
- **OCLP : BSD-4-Clause.** PTech en est déjà un dérivé (via OCLP-R) ;
  la partie Golden Gate consomme en plus l'OCLP Dortania épinglé par hao
  (`e2107e05…`) et PatcherSupportPkg 2.0.5 — leurs notices suivent.
- **Tierces parties hao** (NOTICE.md généré depuis
  `third_party/components.tsv`, submodules épinglés, fetch sparse à la
  reconstruction seulement) : LLVM 15/21 (Apache-2.0 WITH
  LLVM-exception), dyld/XNU/AvailabilityVersions/MacKernelSDK Apple open
  source (APSL 2.0), Lilu/OpenCorePkg/VirtualSMC (BSD-3), EDK II
  (BSD-2-Patent), frida-gum (wxWindows 3.1), Swift (Apache-2.0 +
  Runtime Exception), zstd (BSD-3 ou GPL-2.0 → choisir BSD-3 dans nos
  builds). Le NOTICE du kit est **généré** depuis celui de hao + celui
  de PTech, jamais écrit à la main de mémoire.
- **iPXE (GPL-2.0) : exclu.** Le NetBoot/Ethernet de hao n'est pas
  testé sur hardware et traîne une obligation de source GPL à côté du
  binaire. PTech ne livre que la voie USB tant que ce n'est pas prouvé ;
  si NetBoot entre un jour, c'est avec la source iPXE publiée à côté,
  dans un composant séparé et optionnel.
- **Binaires Apple : jamais commités, jamais hébergés, jamais en
  artifact.** IPSW, InstallAssistant, KDK, caches dyld, kernel, kexts,
  frameworks, boot.efi, cryptex reconstruits, clés AEA : téléchargés par
  l'utilisateur depuis Apple, vérifiés par sha256, écrits sur sa
  machine. Dans le repo : recettes, scripts, rows (URL+hash+taille),
  inventaires texte. C'est la discipline hao, reprise telle quelle.
- **Adaptations tierces** : GoldenGate-HAO (StefanAlMare) MIT mais
  politique non commerciale partielle et source incomplète — inspiration
  et preuves de boot oui, copie de code non sans relire son NOTICE.
  HAO-X299 : source publiée, adaptation invitée, SMBIOS à fournir.
  Stela : retiré, non endossé — on ne bâtit pas dessus.
- macOS sur matériel Apple uniquement : les cibles PTech sont de vrais
  Mac Intel, le cas le moins exposé des termes Apple, sans être
  « supporté » pour autant. Pas de cible PC/VM livrée par PTech
  (le `generic` de hao reste un outil de test interne).

---

## 5. Plan par étapes, critères vérifiables sans Mac

Chaque étape a un critère de réussite vérifiable **sans Mac** (CI ou
lecture de source), sauf la dernière qui est le test de Noam.

1. **Squelette `golden/` + submodules épinglés** (hao @ `63b057b`,
   hao-runtime @ `273ba98`), `NOTICE-golden.md`, retrait de
   ForceX86Exec/patchset hybride de la route 27.
   *Critère : checkout propre, `git submodule status` aux pins exacts,
   aucun fichier Apple dans l'arbre.*
2. **Cible de référence mbp92** copiée au format §2.2 (`status: proven`,
   preuve lythka citée) + validateur de cibles/profils/packs.
   *Critère : `golden-validate` vert sur mbp92 et generic, rouge sur un
   JSON volontairement cassé.*
3. **Rows d'inputs PTech** (§1.2) + vérificateur de rows (URL joignable
   en HEAD, sha256 et taille présents, aucun hébergement PTech).
   *Critère : les 7 rows du tableau passent ; l'IPSW et l'installeur
   répondent sur le CDN Apple sans les télécharger.*
4. **Plan sec hao** : `patches.py plan` + `hao explain` sur le profil
   mbp92 depuis l'arbre PTech.
   *Critère : même liste de rows/recettes que hao amont au même pin
   (diff vide), journal archivé en artifact texte.*
5. **EFI de base en CI** : `build-efi.py` + profil mbp92 externe,
   validation ocvalidate, provenance `base-efi.json`.
   *Critère : deux runs CI produisent la même EFI (hash identique),
   config.plist valide, aucun boot.efi Apple dans l'artifact.*
6. **Runtime compilé en CI** : hao-runtime @ `273ba98` sur runner
   macOS, tests unitaires.
   *Critère : libhao/hao-stub/HaoExec produits, tests verts, manifest
   du payload conforme au format de row hao.*
7. **Inventaire x64 26B131** par Range sur l'IPSW (cache Rosetta,
   racines 42/8, kernel) commité en texte dans `golden/inventory/`.
   *Critère : inventaire reproductible, cohérent avec
   `code-x64-macos27.md`, zéro binaire commité.*
8. **Kit testable** : assemblage patcher + submodule + cibles + rows +
   payload runtime + EFI de base + capture-profil, manifest sha256,
   NOTICE généré.
   *Critère : artifact CI < 500 Mo, installation du kit en VM/runner
   propre, `hao verify` sec vert, avertissements §3.1 affichés.*
9. **Procédure de bump hao** documentée et outillée (nouveau pin →
   étapes 2, 4, 5, 6, 8 re-validées automatiquement).
   *Critère : bump simulé vers un commit hao antérieur puis retour,
   CI verte dans les deux sens.*
10. **Deuxième cible = le Mac de Noam** : capture de profil par lui,
    cible générée `untested`, packs choisis selon la matrice §2.3,
    EFI de base CI pour ce modèle.
    *Critère sans Mac : cible valide, plan sec cohérent, EFI générée.
    Critère avec Mac : sa checklist de boot.*
11. **Test Noam** : kit → téléchargements vérifiés → clé USB →
    installation sur Mac de test → checklist §3.1 → rapport.
    *Critère : bureau atteint ou échec documenté avec journaux
    (`hao report`), statut de la cible mis à jour en conséquence.*

### Risques

- **R1 — Bus factor lythka.** Projet né le 2026-11-10, aucune release
  publique, rythme énorme mais une personne. Mitigation : pins stricts,
  procédure de bump, contributions upstream plutôt que fork silencieux,
  et le kit fonctionne avec le pin figé même si hao s'arrête demain.
- **R2 — Tables d'interface sans générateurs.** Chaque nouveau build
  macOS (27.3/26C62 est déjà public) exige des tables hao-runtime
  régénérées par des outils absents du dépôt. Mitigation : rester sur
  27.2.1/26B131 tant que lythka n'a pas publié pour 27.3 ; ne jamais
  promettre « dernier macOS » dans l'UX, promettre le build épinglé.
- **R3 — CI sans image.** 14 Go de disque runner contre ~175 Go requis :
  aucune preuve de boot ne sortira de GitHub Actions. Mitigation : tout
  ce qui est prouvable sans Mac l'est en CI (§5 étapes 1-9), le boot
  reste le test de Noam, et l'UX ne confond jamais les deux niveaux de
  preuve (`proven` exige un vrai Mac).
- **R4 — Sécurité réduite.** SIP/AMFI/Secure Boot abaissés, PAC non
  appliqué, pas d'updates : incompatible avec un Mac quotidien.
  Mitigation : avertissements §3.1 avant téléchargement, Mac de test
  dédié, aucune donnée à protéger dessus.
- **R5 — Modèle de Noam inconnu.** Si c'est un T2, un non-Metal ou un
  Core 2 Duo, la matrice §2.3 le met hors périmètre initial et son
  premier test devient le 9,2 de référence ou un diagnostic, pas une
  installation. À trancher dès qu'il donne le modèle.
- **R6 — Dérive OCLP amont.** hao épingle OCLP Dortania + PSP 2.0.5 ;
  PTech suit OCLP-R pour Tahoe. Deux OCLP dans un repo, assumés et
  séparés (`oclp_r/` vs submodule hao), jamais mélangés dans un même
  build.

## Sources

- Rapports internes : `hao-et-communaute.md`, `code-x64-macos27.md`,
  `audit-repo.md` (2026-12-17).
- hao @ `63b057b` : `docs/inputs.md`, `docs/architecture.md`,
  `docs/building.md`, `docs/security.md`, `NOTICE.md`,
  `release/targets/mbp92.json`, `release/targets/generic.json`,
  `profiles/mbp92-26B131.json`, `patches/packs/`, `patches/efi/`,
  `release/stages/build-efi.py`, `release/release-classes.json`
  (lus via connecteur GitHub le 2026-12-17).
- hao-runtime @ HEAD `d25585f`, payload épinglé `273ba98` par hao.
- GitHub Actions, runners hébergés (specs et limites, consultés
  2026-12-17) : https://docs.github.com/en/enterprise-cloud@latest/actions/reference/runners/github-hosted-runners
