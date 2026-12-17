# Audit repo — pamplemouche/OCLP-PTech (macOS 27 Golden Gate)

Date : 2026-12-17. Lecture seule, aucun push, aucune modification du repo.
Méthode : connecteur GitHub (lecture) sur `pamplemouche/OCLP-PTech@cd789fd`
(main, 2026-10-09) et `hackdoc/OCLP-R@14af4c48` (2026-11-21). Le clone local
`~/workspace/OCLP-PTech` était vide (aucun commit) et signalé à risque
d'exécution : il n'a pas été utilisé ni touché.

Numérotation, pour fixer les idées : macOS 26 Tahoe = Darwin/XNU 25,
macOS 27 Golden Gate = Darwin/XNU 26 (builds 26A…, 26B…).
Le code mélange les deux échelles, c'est une source de bugs ci-dessous.

---

## 1. Base exacte du fork

- Ce n'est pas un fork GitHub avec historique : le repo démarre le
  2026-10-03 par « Initial commit » + « Add files via upload »
  (`d74a48c1`, `99441b77`, `37fc2874`). 56 commits au total, tous de
  `pamplemouche` (+ 2 auto-builds `actions-user`). Aucun commit
  Dortania/hackdoc dans l'historique : c'est un snapshot uploadé.
- Snapshot pris entre `hackdoc/OCLP-R@7320b57f` (2026-10-03, « Add Intel
  Wi-Fi patch option ») et `18f083fc` (2026-10-05, « update on macos26 ») :
  le contenu correspond à l'état du 3 octobre, avant les commits des
  5-6 octobre.
- Version déclarée : `oclp_r/constants.py:25-26` →
  `patcher_version = "3.1.9"`, `patcher_support_pkg_version = "1.11.8"`.
  Le `CHANGELOG.md` (identique à l'upstream actuel) s'arrête à 3.0.0,
  dont « include 2.4.1 all changes » ; 2.4.1 = « Add macOS 26 constants /
  Allow macOS 26 Beta download ». Donc base = OCLP-R post-3.0.0, ère Tahoe,
  pas encore « Tahoe débloqué » (voir §5).
- README quasi identique à OCLP-R (seul le titre devient OCLP-PTech) ;
  il annonce encore « Support for macOS Big Sur…Sequoia » (`README.md:19`)
  et « officially supports patching… Big Sur through Sonoma » (`README.md:36`).

### Commits propres à Noam (2026-10-03 → 2026-10-09)

1. **ForceX86Exec.kext** (nouveau, ~15 commits le 2026-10-04) :
   `ForceX86Exec/ForceX86Exec.cpp/.hpp`, `Info.plist`
   (`com.pamplemouche.ForceX86Exec`), workflow
   `.github/workflows/ForceX86Exec.yml` qui compile en x86_64 sur
   macos-14 avec Lilu/MacKernelSDK et commit le zip dans
   `payloads/Kexts/Acidanthera/ForceX86Exec-v1.0.0-RELEASE.zip`
   (présent dans le repo). Activation dans l'EFI : `dbb80416`
   « Enable ForceX86Exec.kext for macOS Golden Gate », chemin corrigé
   `d45777df`.
2. **Patchset hybride Golden Gate** : `1f9f8c44`
   « Refactor clean_launchpad and add hybrid patch for macOS 27 »
   dans `oclp_r/sys_patch/sys_patch.py`.
3. **Plafond root-patch relevé** : `detect.py` `_max_os` passé de
   `tahoe` à `golden_gate` (voir §2).
4. **PTech background** : `5ed4ba08` « Implement PTech background
   injection » + `29c6a231`, `2df62d12` (imports) dans
   `oclp_r/efi_builder/build.py:60-92,134` : copie
   `payloads/OpenCore/Background.png|icns` dans le thème OpenCanopy
   actif (défaut `Acidanthera\GoldenGate` — c'est un nom de thème
   OpenCore, rien à voir avec macOS 27).
5. **extract-frameworks.yml** : ~20 commits les 2026-10-05/06 pour
   télécharger un InstallAssistant.pkg depuis le CDN Apple, monter
   SharedSupport.dmg puis le DMG cryptex imbriqué et extraire des
   frameworks x86_64 vers `payloads/Frameworks`. Le dernier état du
   workflow (à `2df62d12`) ne copiait en fait rien (« Placer ici les
   commandes cp pour les frameworks cibles »), et le workflow a été
   **supprimé** le 2026-10-09 (`cd789fdf`, HEAD). Il n'y a donc
   **aucun dossier `payloads/Frameworks/` dans le repo** : le payload
   du patchset hybride n'existe pas.

---

## 2. Tout ce qui concerne macOS 27 : où ça passe, où ça plafonne

### 2.1 Les « keys » déjà mises par le dev OCLP-R (pyquick)

Exactement trois endroits, identiques octet pour octet entre PTech et
l'upstream actuel :

| Fichier | Contenu |
|---|---|
| `oclp_r/datasets/os_data.py:33-36` | `tahoe = 25`, `golden_gate = 26`, `macos_next = 27`, `max_os = 99` (échelle XNU) |
| `oclp_r/sucatalog/constants.py:30-31` | `GOLDEN_GATE = "27"`, `TAHOE = "26"` (échelle marketing) |
| `ci_tooling/installer_backups/macOS_Installer_Backup.command` | dossier « 27 Golden Gate » dans la liste des OS sauvegardables |

Commit upstream : `48ee073b` (2026-06-12) « update constants for
macOS 27 ». Plus, dans la GUI, les tables d'affichage KDK/metallib
connaissent `"27": "Golden Gate"`
(`oclp_r/wx_gui/gui_KDK_download.py`, `gui_metallib_download.py`).
C'est tout : aucune logique de support derrière.

`kernel_to_os()` est correct pour 27 (`os_data.py:67-68` :
kernel ≥ 25 → kernel+1, donc 26 → "27"), mais **`os_to_kernel()`
est cassé pour Tahoe et Golden Gate** (`os_data.py:50-53` :
marketing + 9, donc "26" → 35 et "27" → 36 au lieu de 25/26).
Conséquences : tout code qui convertit une version marketing en XNU
surestime de 10 (flash installeur, KDK, metallib, Minimum Host OS).

### 2.2 Détection de l'OS hôte

`oclp_r/detections/os_probe.py:19-27` : `detected_os` = majeur de
`uname -r`, donc 26 sous Golden Gate. Correct. Mais `detected_os`
est l'OS **de la machine qui lance le patcher**, pas l'OS cible —
et c'est là que les deux ajouts de Noam se coincent (§2.5, §2.6).

### 2.3 Téléchargement de l'installeur : plafonné à Tahoe, trois fois

1. `oclp_r/sucatalog/url.py:32` : `CatalogURL(version=CatalogVersion.TAHOE)`
   par défaut, et l'appelant GUI ne passe pas de version
   (`oclp_r/wx_gui/gui_macos_installer_download.py:145`) → l'URL
   sucatalog générée est `index-26-15-14-…`, sans le segment 27.
2. `oclp_r/sucatalog/products.py:32,37` :
   `max_install_assistant_version = CatalogVersion.TAHOE` →
   `max_ia_version = 26.99.99` ; tout InstallAssistant 27.x est filtré.
   Appelants sans argument : `gui_macos_installer_download.py:150-151`.
3. `products.py:56-58` et `93-96` : seuls les produits déclarant
   `VMM-x86_64` dans `SupportedDeviceModels` sont listés
   (`only_vmm_install_assistants=True` par défaut). Si l'installeur
   Golden Gate ne déclare plus de modèle VMM-x86_64 (probable pour un
   OS Apple-silicon-only), il serait écarté même avec les plafonds 1-2 relevés.

Donc : **impossible de télécharger macOS 27 depuis l'app en l'état.**

### 2.4 Création de l'installeur USB : passe (si on a l'installeur)

`oclp_r/wx_gui/gui_macos_installer_flash.py:461-463` : seul contrôle =
kernel ≥ Big Sur. Avec le bug `os_to_kernel`, un installeur 27 donne
36 ≥ 20, ça passe. `macos_installer_handler.py:264-304` calcule
« Minimum Host OS » / « OS » avec la même conversion fausse (27 → 36),
ce qui peut marquer l'installeur « unsupported » côté hôte
(`gui_macos_installer_flash.py:110-122` compare à `detected_os`),
mais pas de plafond dur type « ≤ Tahoe » dans la création USB.
Le vrai mur à cette étape est `createinstallmedia`/l'installeur
lui-même (archi, board-id), pas OCLP-PTech.

### 2.5 Config OpenCore générée : ForceX86Exec jamais injecté au bon moment

`oclp_r/efi_builder/build.py:108-115` :

```python
if self.constants.detected_os >= os_data.golden_gate.value:  # 26
    enable_kext("ForceX86Exec.kext", "1.0.0",
        payloads/Kexts/Acidanthera/ForceX86Exec-v1.0.0-RELEASE.zip)
```

`detected_os` = OS hôte. Pour préparer un boot 27 depuis Tahoe/Sequoia
(le seul scénario réaliste), la condition est fausse : **le kext n'est
pas dans l'EFI**. Il ne s'activerait qu'en rebuildant l'EFI depuis une
machine déjà bootée sous Golden Gate — poule et œuf. Le zip payload,
lui, existe bien dans le repo.

Le reste de la génération EFI est agnostique à l'OS cible (SMBIOS,
SecureBootModel, AMFIPass si `Max OS Supported < sonoma`,
`efi_builder/security.py:95`) : rien ne plafonne à Tahoe, mais rien
ne prépare non plus 27 (pas de board-id/SMBIOS « compatible 27 » —
dans `datasets/smbios_data.py`, le max est `tahoe` pour 1 modèle,
`max_os` pour 42 modèles, le reste ≤ sequoia ; aucun `golden_gate`).

### 2.6 Root patches : plafond relevé, mais patchsets vides ou absents

- Plafond relevé par Noam : `oclp_r/sys_patch/patchsets/detect.py:164-168`
  `_max_os = os_data.golden_gate.value` (upstream actuel : `tahoe`).
  Le root patch sous Darwin 26 n'est donc plus rejeté d'emblée
  (sauf `~/.hackdoc_developer`, `detect.py:346-350`, qui bypass tout).
- Mais les patchsets graphiques se désactivent d'eux-mêmes dès Tahoe :
  ex. `patchsets/hardware/graphics/intel_ivy_bridge.py:49`
  `native_os() = xnu < monterey or xnu >= tahoe`, et
  `patches()` retourne `{}` si `native_os()` (`:111-113`). Même
  pattern pour Sandy/Haswell/Broadwell/Skylake, AMD GCN/Polaris/Vega,
  Nvidia Tesla/Kepler/webdriver, legacy wireless, T1, gmux, backlight…
  (30 fichiers matchent `os_data.tahoe`, presque tous en
  `>= tahoe → pas de patch`). Sur Darwin 26, ils restent donc vides.
- `constants.py:265-271` : `legacy_accel_support` = [big_sur … sequoia],
  sans tahoe ni golden_gate → les patchsets non-Metal qui testent
  l'appartenance à cette liste retournent `{}` (ou le minimum) sur 26.
- Le patchset hybride de Noam (`sys_patch.py:584-607`) ne s'ajoute que
  si `detected_os >= golden_gate` (donc déjà sous 27), et il pointe
  vers `payloads/Frameworks/26_0` (SkyLight/CoreGraphics) et
  `payloads/Kexts/Graphics` (HD4000/Capri) : **le premier dossier
  n'existe pas dans le repo** (extract-frameworks supprimé sans avoir
  produit de payload, §1.5). En l'état, l'appliquer échouerait sur
  fichiers manquants. Il est en plus codé en dur pour l'Ivy Bridge
  (HD4000/Capri), quel que soit le Mac.
- `support/validation.py` ne valide les fichiers de root patch que
  pour big_sur → sequoia.

### 2.7 ForceX86Exec : ce que le kext fait réellement

`ForceX86Exec/ForceX86Exec.cpp` (plugin Lilu, min/max kernel = 0) :

- Hook `_mac_execve` (`:16-23,70-77`) : appelle l'original, et si le
  retour vaut 86 (EBADARCH) ou 8 (ENOEXEC), **retourne 0**. Ça ne fait
  pas réussir l'exec : le processus n'a pas été chargé, dyld n'a pas
  tourné, retourner 0 à l'appelant ne crée pas d'image x86_64. Au
  mieux ça transforme un échec propre en comportement indéfini.
- Hook `_cs_validate_page` (`:25-29,79-85`) : force
  `*validated = TRUE`, `*tainted = FALSE` après l'original. Ça ne
  rajoute ni slice x86_64 dans un binaire ARM64, ni interpréteur :
  un userspace ARM-only reste inexécutable sur Intel, signature ou pas.
- Résolution par `solveSymbol(KernelPatcher::KernelID, "_mac_execve")`
  sans fallback : si le symbole n'est pas résolvable dans le kernel
  27 (strippé/renommé), le hook ne s'installe simplement pas, en silence
  (pas de log d'échec, `:71-77`).

Conclusion : même injecté au bon moment, ce kext ne peut pas faire
booter un userspace ARM64. C'est un placebo, pas un bypass.

---

## 3. Ce que « presque boot » peut signifier dans ce code

Chaîne complète, sans modification :

| Étape | État |
|---|---|
| Télécharger l'installeur 27 dans l'app | ❌ plafonné Tahoe (§2.3, triple mur) |
| Créer l'USB depuis un installeur obtenu ailleurs | ✅ probable (§2.4), sous réserve de `createinstallmedia` |
| Générer l'EFI OpenCore | ✅ mais **sans** ForceX86Exec (§2.5) ; config type Tahoe |
| Picker OpenCore | ✅ rien ne s'y oppose |
| boot.efi / kernel Darwin 26 | ⚠️ dépend du kernel : s'il garde un slice x86_64 et les kexts Intel de base, il peut démarrer ; le code PTech n'y change rien |
| Installeur / premier boot userspace | ❌ mur structurel si userspace ARM-only (§4b) ; aucun code du repo ne le contourne |
| Root patch sous 27 | ⚠️ non rejeté (plafond relevé) mais patchsets graphiques vides, hybride sans payload (§2.6) |

Le premier mur **certain et dans le code** est le téléchargement
(§2.3). Le premier mur **structurel** est l'userspace : « presque
boot » = vraisemblablement picker + début de chargement kernel/
installeur, puis arrêt avant un userspace fonctionnel — ce qui est
exactement ce que ce code permet, puisque les constantes 27 laissent
passer les contrôles de version sans fournir le support derrière.

---

## 4. Chantiers priorisés

### (a) Correctifs constants/détection faisables tout de suite

1. **Injecter ForceX86Exec (et tout kext « cible 27 ») selon l'OS
   cible, pas l'OS hôte** — ou inconditionnellement avec
   `MinKernel = 26.0.0` dans la config OpenCore. Même correction pour
   le patchset hybride : le déclencher sur le volume cible.
   C'est le chantier n°1 : sans lui, les deux ajouts de Noam sont
   du code mort dans le scénario réel.
2. **Relever les plafonds downloader** : `CatalogURL` défaut →
   `GOLDEN_GATE` (`sucatalog/url.py:32`), `max_install_assistant_version`
   → `GOLDEN_GATE` (`sucatalog/products.py:32`), et rendre le filtre
   VMM-x86_64 contournable pour 27 (`products.py:56,93`) — sinon
   l'installeur 27 ne sera jamais listé même s'il existe au catalogue.
3. **Corriger `os_to_kernel()`** (`os_data.py:50-53`) : marketing ≥ 26
   → marketing − 1 (26→25, 27→26) ; 11–15 → +9 ; 10.x → +4.
   Bug présent aussi dans l'upstream, il fausse KDK/metallib/flash.
4. **Resync upstream** avant tout le reste (§5) : la base a 2 mois de
   retard sur Tahoe, et tout travail 27 suppose un Tahoe qui marche.
5. Décider du sort du patchset hybride : soit produire réellement
   `payloads/Frameworks/26_0` (reprendre extract-frameworks, qui ne
   copiait rien), soit le retirer pour ne pas promettre un patch
   qui échoue sur fichiers manquants. Et le conditionner au GPU réel
   au lieu du HD4000 codé en dur.
6. Étendre `legacy_accel_support` / les `native_os() >= tahoe` de
   façon explicite pour Darwin 26, modèle par modèle, au lieu du
   vide actuel — en sachant que ça suppose des payloads Tahoe/27.

### (b) Mur structurel (pas un problème de constantes)

- Si l'userspace de Golden Gate est ARM64-only (position Dortania :
  pas de support prévu), aucun réglage OCLP ne le fera tourner sur
  Intel : il faut un userspace hybride (binaires x86_64 Tahoe +
  frameworks 27) ou une couche d'exécution ARM — c'est l'approche
  « layered » type hao, pas un patch de constantes.
- Kexts Intel retirés du kernel 27 (GPU, Wi-Fi, audio…) : les
  patchsets actuels réinjectent des kexts d'anciens macOS, mais ils
  sont désactivés ≥ Tahoe (§2.6) et leurs payloads datent d'avant ;
  compatibilité avec le kernel 26 à prouver kext par kext.
- ForceX86Exec ne contourne rien de tout ça (§2.7) : à abandonner
  ou à repenser entièrement (le vrai levier serait côté dyld/
  cryptex, pas `mac_execve`).

### (c) À demander à Noam

1. Modèle exact du Mac de test (et GPU) — le patchset hybride suppose
   un Ivy Bridge HD4000, est-ce le sien ?
2. Étape exacte où ça s'arrête : picker ? boot.efi ? kernel panic
   (photo) ? installeur qui refuse ? barre de progression ?
3. Comment l'installeur 27 a été obtenu (le downloader de l'app ne
   peut pas le fournir, §2.3) et quelle build exacte (26A/26B…) ?
4. L'EFI utilisée contenait-elle ForceX86Exec ? (Si buildée depuis
   Tahoe/Sequoia : non, §2.5.) Logs OpenCore / `-v` ?
5. Le « presque boot » était-il un boot de l'installeur ou d'un
   système déjà installé (et installé comment) ?

---

## 5. Retard sur hackdoc/OCLP-R actuel

Upstream actuel : `14af4c48` (2026-11-21), version 3.4.1 /
PatcherSupportPkg 2.0.1 (`constants.py:30-31`), contre 3.1.9 / 1.11.8
pour PTech. Commits upstream postérieurs au snapshot de Noam
(2026-10-03), tous absents de PTech :

| Commit | Date | Contenu |
|---|---|---|
| `18f083fc` | 2026-10-05 | update on macos26 |
| `3fecce8f` | 2026-10-05 | rebuild |
| `d10bff58` | 2026-10-06 | fix 3.0.0 bugs |
| `f83788cd` | 2026-10-24 | **unblock Tahoe** |
| `7e08e14f` | 2026-10-30 | update to 3.4.0 |
| `18437231` | 2026-10-31 | fixup old problems |
| `14af4c48` | 2026-11-21 | add macOS IPSW download |

Ce que ça change concrètement (diffs vérifiés) :

- **TahoeGraphics** : nouveau shared patchset
  (`sys_patch/patchsets/shared_patches/tahoe_graphics.py`,
  `_os_requires_patches = xnu >= tahoe`) branché dans Ivy/Haswell/
  Broadwell/Navi… — absent de PTech. (À noter : même upstream, les
  `native_os() >= tahoe` continuent de court-circuiter `patches()`
  sur certains modèles, ex. Ivy Bridge : le « unblock Tahoe » semble
  partiel/incohérent, à vérifier modèle par modèle avant de resync.)
- **AMFIPassH** remplace AMFIPass (`constants.py`, `detect.py`
  `_override_amfi_level` : `com.hackdoc.AMFIPass` ≥ 0.11.17).
- Payloads Tahoe : NoAVXFSCompressionTypeZlib-Tahoe, AppleKeyStore-Tahoe,
  AirPortAtheros40/BrcmNIC-Tahoe, AppleIntelPIIXATA-Monterey,
  AirPortBrcmFixup 2.2.1, AppleALC 1.6.3-Jazzzny.
- `legacy_accel_support` upstream inclut `tahoe` (PTech s'arrête à
  sequoia) ; en revanche upstream a **re-plafonné** le root patch à
  `tahoe` (`detect.py` `_max_os`), là où Noam l'a relevé à
  `golden_gate` : sur ce point précis, PTech est « en avance »,
  mais sans patchsets derrière.
- Téléchargement IPSW (api.ipsw.me + catalogue Apple) ajouté le
  2026-11-21 : pertinent pour récupérer un installeur 27 autrement
  que par sucatalog, même si un IPSW UniversalMac reste ARM.
- Aucun commit upstream macOS 27 depuis les constantes du
  2026-06-12 : `golden_gate` n'apparaît toujours que dans les
  3 fichiers du §2.1. Noam n'est donc en retard sur **rien** côté 27 ;
  son retard est sur Tahoe (octobre-novembre), et c'est lui qui
  conditionne tout le reste.

---

## Résumé en une phrase

Les « keys » 27 d'OCLP-R sont trois constantes sans logique derrière ;
les deux ajouts de Noam (ForceX86Exec, patchset hybride) ne se
déclenchent que depuis un hôte déjà sous macOS 27 et le second n'a
pas de payload — donc « presque boot » s'explique par les contrôles
de version qui laissent passer, et le premier vrai chantier est de
brancher ces ajouts sur l'OS cible (après resync Tahoe), en sachant
que le mur final est l'userspace ARM-only, qu'aucune constante ne
débloque.
