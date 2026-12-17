# Code x86_64 restant dans macOS 27 Golden Gate — cartographie

Date : 2026-12-17. Lecture seule, aucun binaire Apple téléchargé (métadonnées
publiques uniquement : catalogue sucatalog Apple interrogé en direct, sources
hao/OCLP-R via connecteur GitHub, docs publiques). Aucun push.

Contexte corrigé par Noam : il n'a pas l'installeur 27, il a repris le travail
OCLP-R en cours (constants 27) et veut récupérer les frameworks parce qu'il
reste du code x64 dans macOS 27. Ce rapport dit exactement où vit ce code,
dans quel contenant, et comment le récupérer proprement.

⚠️ Correction aux rapports précédents : `upstream-oclp-r-dortania.md` affirmait
« pas de kernel x86_64 27, hao réutilise le kernel Tahoe ». C'est faux, le
source hao le prouve (voir §2.3) : le kernel x86_64 de Golden Gate existe,
dans `filesystem.dmg` de l'IPSW. Le nom « Darwin 27 » de hao est un nom de
recette (macOS 27) ; l'échelle XNU d'OCLP met `golden_gate = 26`
(`os_data.py:34`, audit §2.1).

---

## 1. Où vit le code x64, par contenant

### 1.1 IPSW UniversalMac (la source complète)

`UniversalMac_27.2.1_26B131_Restore.ipsw` (~25,6 Go, sha256
`233e85a0…814f`, épinglé dans hao `docs/inputs.md` et confirmé par ipsw.me).
C'est un zip ; le `BuildManifest.plist` à la racine nomme, pour chaque
identité de restauration, les composants. hao choisit l'identité
« Customer Erase Install (IPSW) » du board `j293ap` — « every Apple silicon
Mac's identity names the same ones » (`producers/inputs/apple27/apple27.go`,
constante `Board`). Quatre images userspace + BaseSystem en sortent
(`release/host-tools/userspace-payload/README.md`, rôles dans
`apple27.go` : `filesystem`→`OS`, `os`→`Cryptex1,SystemOS`,
`app`→`Cryptex1,AppOS`, `rosetta`→`Cryptex1,RosettaOS`,
`basesystem`→`BaseSystem`) :

| Image IPSW | Contenu | x86_64 ? | Chiffrement |
|---|---|---|---|
| `filesystem.dmg` (composant `OS`) | Volume System complet : apps, daemons, `System/Library/Kernels/kernel`, frameworks sur disque | **Partiel** : kernel x86_64 (§2.3), slices x86_64 de Safari/CLI (§2.2), le reste ARM-only | Membre `.dmg.aea` dans l'IPSW 26B131 (à décoder) |
| `Cryptex1,SystemOS` | Cryptex OS : cache dyld **arm64e** (`dyld_shared_cache_arm64e` + sous-caches + AOT), DriverKit/ExclaveKit arm64e | Non, arm64e seulement | `.dmg.aea` chiffré |
| `Cryptex1,AppOS` | Cryptex App (apps système) | Non (ARM) | `.dmg.aea` selon build |
| **`Cryptex1,RosettaOS`** | **Le gros morceau x64** : `System/Library/dyld/dyld_shared_cache_x86_64` + 6 sous-caches (~6,4 Go), librairies Intel pour Rosetta | **Oui, c'est LE contenant frameworks x64** | **`.dmg` plain, non chiffré** (deflated dans le zip IPSW) |
| `BaseSystem` | Recovery | Non, arm64e seulement (tag catalogue `BaseSystem-arm64e`) | `.dmg.aea` |

Preuves : hao `userspace-payload` « extracts the filesystem, SystemOS, AppOS
and RosettaOS images of one Apple silicon restore identity… decodes the two
encrypted ones with `ipsw fw aea` » ; blacktop/ipsw : « Starting with macOS
27.0+, x86_64 shared caches are moved to the RosettaOS cryptex DMG »
(deepwiki blacktop/ipsw, `pkg/dyld/extract.go`) et flag
`ipsw extract --dmg rosetta` / `--dyld --dyld-arch x86_64`
(blacktop.github.io/ipsw/docs/cli/ipsw/extract). Le membre RosettaOS de
26B131 est un `.dmg` simple là où SystemOS est `.dmg.aea` (recoupé par
plusieurs sources indépendantes citant les noms de membres du manifest).

Ouverture :
- **macOS** : dézipper l'IPSW (ou extraction ciblée), décoder les `.aea`
  avec l'outil `ipsw` de blacktop (`ipsw fw aea -k` récupère la clé auprès
  du serveur de clés Apple, `/usr/bin/aea` déchiffre — c'est le chemin hao,
  `release/make-on-mac` : « one decrypt path: ipsw fw aea -k, /usr/bin/aea »),
  monter les DMG APFS en lecture seule (`hdiutil attach -readonly`).
  RosettaOS se monte directement, sans clé.
- **Linux/CI** : `ipsw` existe pour Linux (snap) et sait extraire en
  `--remote --ranged` (requêtes HTTP Range, sans télécharger les 25 Go) et
  déchiffrer l'AEA (`--pem-db`, `--fcs-key`). Les DMG APFS se lisent via les
  outils APFS de `ipsw` ou apfs-fuse ; pas de montage natif. C'est faisable
  en CI Linux pour l'inventaire, mais hao fait tout sur Mac (APFS clones,
  `kmutil`, `aa`, signature 4 KiB) — la reconstruction d'image, elle, exige
  macOS.

### 1.2 InstallAssistant.pkg (le contenant que visait le workflow de Noam)

Structure (prouvée sur Tahoe par hao `release/unpack/README.md`, et pour 27
par les métadonnées catalogue ci-dessous) :

```
InstallAssistant.pkg            (flat pkg, xar)
└─ SharedSupport.dmg            (dans le Payload du pkg)
   └─ com_apple_MobileAsset_MacSoftwareUpdate/<hash>.zip
      └─ AssetData/
         ├─ payloadv2/          chunks pbzx → payload.yaa (Apple Archive) = arbre System
         ├─ payloadv2/image_patches/   RIDIFF10 full-replacement → images cryptex
         ├─ payloadv2/basesystem_patches/
         ├─ boot/               (kernelcaches AS, firmware — pas d'Intel en 27)
         └─ *.bom               manifestes de vérification
```

Ce que contient la version 27, d'après le plist MobileAsset public du
catalogue Apple (interrogé le 2026-12-17, §4) — tags cryptex déclarés pour
27.0/27.2/27.2.1/27.3, identiques à chaque fois :

```
BaseSystem-arm64e, cryptex-app, cryptex-system-arm64e,
cryptex-system-arm64e.x1, cryptex-system-rosetta   (~6 184 Mio pour rosetta en 26B131)
```

Donc l'InstallAssistant 27 contient bien le code x64, sous le tag
**`cryptex-system-rosetta`** (l'équivalent du RosettaOS de l'IPSW), mais
**aucun** `cryptex-system-x86_64` (le tag Intel de Tahoe a disparu), aucun
BaseSystem Intel, et `SupportedDeviceModels` ne contient qu'un board Apple
silicon (`J180dAP` pour le produit universel) — pas de `VMM-x86_64`, ce qui
confirme le triple mur du downloader OCLP-R (audit §2.3) : même plafonds
relevés, le filtre VMM écarterait l'installeur 27.

Ouverture :
- **macOS** : `pkgutil --expand-full` (ou `xar` pour sortir juste
  SharedSupport.dmg, hao vérifie taille+SHA-1 contre la table du pkg),
  monter SharedSupport, dézipper l'asset, décoder les chunks pbzx en
  `payload.yaa`, `aa extract` pour l'arbre System, et reconstruire les
  cryptex depuis les patches RIDIFF10 (`ripatch` de hao, ou
  `ipsw ota patch rsr -c cryptex-system-rosetta`). C'est exactement
  `release/unpack/unpack-installer` de hao (prouvé sur Tahoe 25G342,
  ~60 Go de pic disque) ; les tags 27 diffèrent, l'outil est à adapter,
  pas à réécrire.
- **Linux/CI** : xar et zip OK, pbzx/yaa ont des lecteurs dans hao
  (`pbzx.py`, `yaa.py`, MIT), RIDIFF10 via `ripatch.c` (charge
  `libParallelCompression` — macOS seulement en l'état). Le montage APFS
  de SharedSupport reste le point dur hors Mac.

Point important pour Noam : son workflow cherchait un « DMG cryptex imbriqué »
à monter dans SharedSupport. Il n'y en a pas : les cryptex de l'installeur
sont des patches RIDIFF10 dans `AssetData/payloadv2/image_patches/`, à
reconstruire, pas des DMG à monter. C'est pour ça que la recherche
`find … -name "*.dmg"` ne pouvait rien donner d'utile.

### 1.3 KDK (Kernel Debug Kit)

Il existe un KDK macOS 27 (dortania/KdkSupportPkg publie les builds 27.x,
ex. 27.3 `26C62`, 27.2.1 `26B131` ; source Apple Developer downloads, compte
requis). Mais hao est explicite : « No Golden Gate KDK is needed »
(`docs/inputs.md`). Le KDK qui sert est celui de **Tahoe** (26.7.3
`25G342`) : c'est lui qui fournit les binaires Intel des kexts, superposés
à l'arbre d'extensions de l'installeur Tahoe. Le KDK 27 ne contient pas de
kexts Intel (ils ont été retirés dès la bêta 1, statement Dortania) : pour
récupérer du x64, c'est une impasse, sauf symboles/kernel debug arm64e.

### 1.4 Sur un Mac Apple silicon déjà installé (référence)

- Cache OS arm64e : `/System/Volumes/Preboot/Cryptexes/OS/System/Library/dyld/`
- **Cache Intel Rosetta : `/System/Volumes/Preboot/Cryptexes/Rosetta/System/Library/dyld/`**
- Cache DriverKit : `System/DriverKit/System/Library/dyld/` sous le cryptex OS

(docs.reflet.sh/re/features/dyld-shared-cache : macOS 27 supporté « including
the Rosetta, DriverKit and ExclaveKit caches », arm64e et x86_64.) C'est la
même matière que le RosettaOS de l'IPSW, déjà déchiffrée et montée — le
chemin le plus simple pour inventorier, si on a un Mac AS sous 27 sous la main.

---

## 2. Qu'est-ce qui est x86_64, qu'est-ce qui ne l'est pas

### 2.1 Le cache dyld Rosetta : les frameworks

`dyld_shared_cache_x86_64` + 6 sous-caches (~6,4 Go en 26B131) contient les
bibliothèques système Intel natives de Golden Gate — c'est de là que hao
tire ses « Native Intel frameworks » (`docs/architecture.md` : « Golden
Gate's Intel (Rosetta) shared cache, with targeted fixes ; cache rebuilt for
the machine at install »). Foundation, AppKit, CoreGraphics et consorts y
sont, puisque les programmes ARM traduits par hao-runtime appellent
directement ces frameworks x86_64 natifs, et que Rosetta 2 (plein support en
27) en a besoin pour les apps Intel. SkyLight (la bibliothèque) y est aussi :
hao ne remplace de SkyLight que l'exécutable `Resources/WindowServer` et les
`CursorAsset*`, pas le framework (`docs/base-layers.md`).

Conséquence directe pour le patchset hybride de Noam
(`payloads/Frameworks/26_0`, SkyLight/CoreGraphics en dossiers) : **il n'y a
pas de dossiers de frameworks x64 à copier**. Sur disque, les
`.framework` de 27 sont des coquilles (ressources, plists) ; le code vit
dans le cache. « Récupérer les frameworks » = récupérer le cache Rosetta
entier (ou en extraire des images une par une avec `ipsw dyld extract` /
Reflet `dsc extract`, pour l'analyse — pas pour les reposer comme fichiers,
dyld ne les chargera pas ainsi). Le modèle hao est le bon : fusionner
RosettaOS dans le cryptex OS reconstruit (`merge-rosetta` dans
`golden-gate-userspace`), re-signer le cache en pages 4 KiB (un Mac Intel
vérifie le code en pages 4 KiB, l'AS en 16 KiB — note explicite dans
`patches/system/golden-gate-userspace.patch.json`), et laisser un symlink
`Cryptexes/Rosetta/System/Library/dyld → OS/...` parce que dyld natif
cherche encore le cache côté Rosetta.

### 2.2 Binaires fat sur disque

Safari et les outils CLI gardent des slices x86_64 (statement Dortania :
userspace « almost entirely Apple silicon-only (aside from Safari and
command line tools, to retain compatibility with Rosetta) »). hao confirme
par l'autre bout : sa liste de racines Tahoe (§2.4) est courte, tout le
reste de l'arbre 27 a du code Intel « on disk or in its shared cache ».

### 2.3 Le kernel

`System/Library/Kernels/kernel` dans `filesystem.dmg` est le kernel x86_64
de Golden Gate, inchangé. hao le package tel quel (row `darwin27_kernel`,
« Apple's x86_64 Darwin 27 kernel taken from the 27.2.1 IPSW », sha256
épinglé par build ; `make-on-mac` le prend à
`root()/System/Library/Kernels/kernel` du filesystem monté) et relink
BootKC/SystemKC autour avec le `kmutil` de Tahoe. Ce qui n'existe pas, en
revanche : de kernelcache x86_64 prêt à booter, ni de `boot.efi` Intel
(hao prend Preboot/Recovery/boot de Tahoe).

### 2.4 Ce qui n'est PAS x86_64 et doit venir de Tahoe

Liste mesurée par hao sur 26B131 (`docs/base-layers.md`, 42 racines Tahoe
contre 8 racines 27 conservées) :

- **launchd / userspace système** : ARM-only (hao-runtime embarque un stub
  x86_64 dans chaque programme système ARM, launchd inclus).
- **WindowServer** (l'exécutable SkyLight) : aucun code Intel en 27 →
  celui de Tahoe, avec l'Info.plist de 27 greffé.
- **Finder et les apps système** : ARM-only, exécutées via hao-runtime.
- **Kexts Intel** : retirés de 27 → arbre d'extensions de l'installeur
  Tahoe + binaires du KDK Tahoe + remplacements OCLP.
- **boot.efi, PlatformSupport.plist, Preboot/Recovery Intel** : Tahoe.
- **DriverKit** (runtime + cache x86_64 générique) : Tahoe (27 n'a pas de
  cache DriverKit x86_64 ; attention, le cache générique x86_64, pas le
  x86_64h Haswell-only, pour Ivy Bridge).
- Divers : `airportd`, `diskimagesiod`, plugins HID (14/39 sans Intel),
  DriverExtensions (15/22 sans Intel), CoreWiFi (coupé du cache Tahoe),
  `usr/standalone`, etc. — liste complète dans `base-layers.md`.

Et les 8 racines que hao garde de 27 en 26B131 parce qu'elles ont du code
Intel : `Metal`, `OpenCL`, `AppleGVA`, `AppleGVACore`, `GPUCompiler`,
`MTLCompiler`, `IO80211`, `WiFiPeerToPeer` (en 26A428 il prenait celles de
Tahoe — ça bouge d'un build à l'autre, d'où l'inventaire par build, §5).

---

## 3. Comment hao récupère les pièces, et ce que PTech peut reprendre

Pipeline hao (source public, MIT pour le code original) :

1. **Rows d'inputs épinglées par sha256** (`release/inputs/…`) : IPSW
   27.2.1, InstallAssistant Tahoe (produit `142-54128`), KDK Tahoe,
   PatcherSupportPkg, OpenCore, outil `ipsw` 3.1.737. `hao fetch`
   télécharge depuis les serveurs d'origine (Apple pour les binaires
   Apple) et vérifie taille+sha256 ; rien d'Apple n'est hébergé ni commité.
2. **make-on-mac** : fabrique les rows « made-on-mac » sur le Mac de
   l'utilisateur — `ipsw-stream` extrait filesystem/os/app/rosetta (+
   basesystem) de l'IPSW en streaming (déchiffrement AEA au fil de l'eau,
   pas de copie intermédiaire des images chiffrées), `kernel-foundation`
   package le kernel, `unpack-installer`/`donor-inputs` extraient les
   donneurs Tahoe de l'installeur+KDK.
3. **Recettes déclaratives** (`patches/*.patch.json`) : chaque fichier
   installé déclare son origine (`apple`, `tahoe`, `hao`), les edits sont
   des ops nommées avec raison, `hao explain`/`hao verify` rendent le tout
   auditable. Le cryptex OS final est reconstruit (SystemOS + fusion
   Rosetta + DriverKit Tahoe + re-signature 4 KiB + scellé).

Reprenable tel quel dans OCLP-PTech, sans redistribuer de binaire Apple :
le modèle rows+sha256+fetch-depuis-Apple, l'extraction IPSW par rôles du
BuildManifest (board `j293ap`), l'unpack installeur, la discipline
« recettes + hash, jamais de payload Apple dans le repo ». C'est aussi ce
qui rend le projet défendable. À ne pas reprendre sans lire les licences
tierces (iPXE GPL-2.0 si NetBoot, etc. — voir rapport hao §3).

---

## 4. Le produit 062-38600, et comment résoudre les URL proprement

Le workflow de Noam téléchargeait
`swcdn.apple.com/content/downloads/12/32/062-38600-A_9E3K8S0C12/…/InstallAssistant.pkg`.
Vérifié le 2026-12-17 : **404 sur le CDN**, produit absent du catalogue
actuel, aucune trace publique de `062-38600`. Les produits `062-*` sont de
l'ère Monterey→Sequoia (ex. 062-40406 = Monterey, encore au catalogue ;
062-58676 = Sonoma 14.6.1) ; Tahoe et Golden Gate sont en `142-*`. Donc
062-38600 n'était **pas un installeur macOS 27** (ni Tahoe) — au mieux un
installeur d'une version antérieure, aujourd'hui retiré. Même si le
téléchargement avait marché, il n'aurait fourni aucun framework 27.

La résolution propre, sans URL codée en dur — c'est le sucatalog, et le code
d'OCLP-R sait déjà le lire (`oclp_r/sucatalog/`) ; il faut juste lever les
trois plafonds de l'audit §2.3. Catalogue public release :

```
https://swscan.apple.com/content/catalogs/others/index-27-26-15-14-13-12-10.16-10.15-10.14-10.13-10.12-10.11-10.10-10.9-mountainlion-lion-snowleopard-leopard.merged-1.sucatalog.gz
```

(`CatalogURL(version=CatalogVersion.GOLDEN_GATE)` génère exactement ça ;
défaut actuel = TAHOE.) Dans le catalogue, chaque produit InstallAssistant
a un `com_apple_MobileAsset_MacSoftwareUpdate.plist` public qui donne
`OSVersion`, `Build`, `SupportedDeviceModels`, `CryptexSizeInfo` — c'est
comme ça qu'on filtre « dernier 27.x universel » sans deviner. État au
2026-12-17 (interrogé en direct) :

| Produit | Version | Build | Note |
|---|---|---|---|
| 142-15488 | 27.0 | 26A428 | universel J180dAP |
| 142-27367 | 27.0.1 | 26A434 | |
| 142-50055 | 27.2 | 26B123 | |
| **142-52990** | **27.2.1** | **26B131** | build de référence hao |
| **142-81311** | **27.3** | **26C62** | dernier public au 17/12 |

(Plus des produits 27.2/27.2.1 par board spécifique, builds 26B7xxx/26B8xxx,
plus petits — à écarter, prendre le produit universel.) Aucun ne déclare
`VMM-x86_64` : le filtre `only_vmm_install_assistants` doit devenir
contournable pour 27, sinon la liste reste vide.

Pour l'IPSW, pas de sucatalog : catalogue public type ipsw.me / api.ipsw.me
(c'est ce qu'OCLP-R a ajouté le 2026-11-21, « add macOS IPSW download »).
L'IPSW est **universel** (`UniversalMac_…_Restore.ipsw`, même fichier pour
tous les Mac AS, même sha256 quel que soit le modèle choisi dans le
catalogue) : choisir n'importe quel identifiant Apple silicon récent
(ex. Mac14,5) pour obtenir l'URL `updates.cdn-apple.com`, puis épingler le
sha256. Le board ne sert qu'à l'intérieur : identité `j293ap` du
BuildManifest, comme hao.

---

## 5. Plan d'extraction recommandé pour PTech

**Source : l'IPSW, pas l'InstallAssistant.** Raisons : RosettaOS y est un
DMG plain (pas de RIDIFF10 à reconstruire), le kernel et le filesystem y
sont directs, les rôles sont nommés par le BuildManifest, et c'est la voie
prouvée par hao. L'InstallAssistant 27 ne sert que si on veut aussi
l'arbre System « installeur » ou si l'IPSW d'un build n'est plus signé —
même matière, plus de plomberie (pbzx/yaa/RIDIFF10).

Étapes (sur Mac, en local ou CI macos ; Linux seulement pour l'inventaire) :

1. **Résoudre** : catalogue ipsw.me → URL UniversalMac du build visé
   (commencer par 27.2.1/26B131, la référence hao, pas 27.3) ; épingler
   URL+sha256 dans une row d'input façon hao. Téléchargement par
   l'utilisateur/CI depuis Apple, jamais hébergé.
2. **Extraire les rôles** : BuildManifest → identité `j293ap` erase →
   `filesystem`, `os`, `app`, `rosetta` (+ `basesystem` si besoin) ;
   décoder les `.aea` via `ipsw fw aea` + `/usr/bin/aea`. Réutiliser
   `ipsw-stream`/`userspace-payload` de hao (MIT) plutôt que réécrire.
3. **Inventorier le x64** (le livrable qui remplace
   `payloads/Frameworks/26_0`) : monter filesystem + rosetta en lecture
   seule, produire un inventaire versionné par build : images du cache
   Rosetta (`ipsw dyld info`/Reflet `dsc list`), racines de l'arbre System
   avec/sans slice x86_64 (le check qui a donné les 42/8 de hao),
   kernel sha256. L'inventaire (texte) va dans le repo ; les binaires, non.
4. **Payload local** : cache Rosetta + kernel + racines 27 conservées,
   dans un dossier hors repo (type `store/` de hao), vérifiés par sha256
   contre les rows. Le patchset hybride doit pointer là, conditionné au
   GPU réel, et consommer le cache comme un tout (fusion cryptex +
   re-signature 4 KiB), pas des dossiers de frameworks.
5. **Donneurs Tahoe** en parallèle : InstallAssistant Tahoe résolu par
   sucatalog (produit type 142-54128) + KDK Tahoe, extraction par
   `unpack-installer`/`donor-inputs` de hao.

**Ne jamais commiter dans le repo public** : IPSW, InstallAssistant.pkg,
DMG filesystem/SystemOS/AppOS/RosettaOS/BaseSystem (chiffrés ou non),
caches dyld (arm64e, x86_64, AOT), kernel, kexts/frameworks/boot.efi
Apple, KDK, clés AEA/FCS, images cryptex reconstruites, payloads
`Frameworks/` extraits. Uniquement : recettes, scripts d'extraction,
rows (URL Apple + sha256 + taille), inventaires texte, et le code propre
à PTech. C'est la discipline hao, et c'est ce qui distingue « récupérer
les frameworks » (légalement tenable : l'utilisateur télécharge chez
Apple) de « redistribuer macOS ».

---

## Sources

- hao, architecture/building/inputs/base-layers : https://github.com/lythka/hao/tree/main/docs
- hao, extraction IPSW : `release/host-tools/userspace-payload/README.md`,
  `producers/inputs/apple27/apple27.go`, `release/make-on-mac`
- hao, unpack installeur : `release/unpack/README.md`
- hao, recette userspace (fusion Rosetta, re-signature 4 KiB) :
  `patches/system/golden-gate-userspace.patch.json`
- hao, kernel : `release/inputs/darwin27_kernel.json`,
  `patches/kernel/darwin27-kernel.patch.json`
- blacktop/ipsw, extract + RosettaOS : https://blacktop.github.io/ipsw/docs/cli/ipsw/extract/ ,
  https://deepwiki.com/blacktop/ipsw/6.5-dyld-shared-cache-extraction
- Reflet, caches macOS 27 : https://docs.reflet.sh/re/features/dyld-shared-cache/
- Catalogue Apple interrogé en direct le 2026-12-17 :
  https://swscan.apple.com/content/catalogs/others/index-27-26-15-14-13-12-10.16-10.15-10.14-10.13-10.12-10.11-10.10-10.9-mountainlion-lion-snowleopard-leopard.merged-1.sucatalog.gz
  (+ plists MobileAsset des produits 142-15488/50055/52990/81311)
- IPSW 26B131 (métadonnées) : https://ipsw.me/download/Mac14,5/26B131/
- KDK 27 (miroir) : https://github.com/dortania/KdkSupportPkg/releases
- Workflow de Noam à 2df62d12 : pamplemouche/OCLP-PTech
  `.github/workflows/extract-frameworks.yml` (URL 062-38600 → 404 vérifié)
- Rapports précédents : audit-repo.md, hao-et-communaute.md,
  upstream-oclp-r-dortania.md (même dossier)
