# Correctifs OCLP-PTech — préparation macOS 27 (Golden Gate)

Base : `pamplemouche/OCLP-PTech@cd789fd` (main, 2026-10-09), fichiers lus
via le connecteur GitHub. **Aucun push effectué** : ce dossier contient les
versions corrigées complètes, à copier dans le repo aux mêmes chemins
quand Noam donne le go.

```
patches/
├── PATCHES.md                                  (ce fichier)
├── oclp_r/
│   ├── constants.py                            (flag golden_gate_experimental)
│   ├── datasets/os_data.py                     (correctif 1)
│   ├── sucatalog/products.py                   (correctif 2)
│   ├── wx_gui/gui_macos_installer_download.py  (correctif 2, câblage GUI)
│   ├── efi_builder/build.py                    (correctif 3)
│   └── sys_patch/sys_patch.py                  (correctif 4)
├── payloads/Config/config.plist                (correctif 3, entrée template)
└── tests/test_patches.py                       (13 tests, sans Mac, sans réseau)
```

## Principe directeur : un mode expérimental explicite, défaut OFF

Tous les comportements macOS 27 sont derrière
`constants.golden_gate_experimental` (**défaut `False`**). Sans le flag,
le comportement Tahoe est strictement inchangé : catalogue Tahoe, plafond
26.99.99, filtre VMM actif, pas de ForceX86Exec dans l'EFI, pas de
patchset hybride.

⚠️ **Il n'y a pas encore d'interrupteur dans l'UI.** Pour tester, il faut
passer le flag à `True` dans `oclp_r/constants.py`, ou ajouter un toggle
dans `gui_settings.py` sur le modèle de `allow_usb_patch` (même pattern :
constante + case à cocher). C'est le branchement restant à faire avant un
test par Noam.

⚠️ **Rien ici ne rend macOS 27 bootable sur Intel.** L'userspace de Golden
Gate est ARM-only, les kexts Intel sont retirés, SkyLight/CoreGraphics
sur disque sont des coquilles (le code x86_64 vit dans le dyld shared
cache du cryptex Rosetta, voir `../code-x64-macos27.md`). Ces correctifs
débloquent la *préparation* (télécharger, générer une EFI cohérente,
ne plus planter sur des payloads absents), pas le boot. Les avertissements
sont aussi dans le code et dans les logs.

---

## Correctif 1 — `os_to_kernel()` cassé pour macOS 26/27

**Fichier :** `oclp_r/datasets/os_data.py`

Avant : `marketing + 9` pour tout ce qui n'est pas 10.x, donc
`"26" → 35` et `"27" → 36` au lieu de Darwin 25/26. Tout code convertissant
une version marketing en XNU surestimait de 10 (flash installeur, KDK,
metallib, Minimum Host OS).

Après : rupture de numérotation explicite — macOS ≥ 26 → `marketing − 1`
(26→25 Tahoe, 27→26 Golden Gate), 11–15 → `+9`, 10.x → `+4`. C'est
l'inverse exact de `kernel_to_os()` qui avait déjà le cas spécial.
Bug présent aussi dans l'upstream OCLP-R.

**Risque :** faible. Les appelants qui recevaient 35/36 recevront 25/26,
c'est le but ; vérifier qu'aucun ne compensait le bug en dur (aucun trouvé
dans l'audit).

## Correctif 2 — Downloader : mode « Golden Gate expérimental »

**Fichiers :** `oclp_r/sucatalog/products.py`,
`oclp_r/wx_gui/gui_macos_installer_download.py`, `oclp_r/constants.py`
(`url.py` inchangé : `CatalogURL(version=GOLDEN_GATE)` génère déjà
`index-27-26-15-…`.)

Le triple mur d'origine : catalogue Tahoe par défaut, plafond
`26.99.99`, filtre `VMM-x86_64` (l'installeur 27 ne déclare aucun modèle
VMM, boards Apple silicon uniquement — vérifié sur les métadonnées
MobileAsset, voir `../code-x64-macos27.md`).

Après : `CatalogProducts(..., golden_gate_experimental=True)` relève le
plafond à `27.99.99` et désactive le filtre VMM. La GUI passe le flag des
constants et demande le catalogue `GOLDEN_GATE` quand il est actif, avec
un `logging.warning` explicite. Sans flag : aucun changement.

**Risque :** moyen-faible. En mode expérimental, la liste inclura aussi
des installeurs Apple-silicon-only plus anciens éventuels du catalogue 27 ;
c'est assumé et signalé. Télécharger l'installeur 27 ≠ pouvoir
l'installer sur Intel (`createinstallmedia`/board-id restent un mur).

## Correctif 3 — ForceX86Exec injecté selon la cible, pas l'hôte

**Fichiers :** `oclp_r/efi_builder/build.py`,
`payloads/Config/config.plist`

Trois problèmes corrigés d'un coup :

1. **Condition sur l'OS hôte** (`detected_os >= golden_gate`) : en
   préparant l'EFI depuis Tahoe/Sequoia, le kext n'était jamais injecté.
   Désormais : injection si le mode expérimental est actif, et c'est
   **`MinKernel = 26.0.0`** dans la config OpenCore qui décide au boot —
   le kext ne se charge que sous Darwin 26, jamais sous Tahoe ou avant.
2. **Entrée absente du template** : `enable_kext()` cherche une entrée
   existante dans `Kernel>Add` et lève `IndexError` sinon ; ForceX86Exec
   n'était pas dans `payloads/Config/config.plist` (87 entrées vérifiées).
   L'entrée est ajoutée au template (juste après Lilu, `Enabled=false`,
   `MinKernel=26.0.0`), et `build.py` l'ajoute aussi à la volée si un
   vieux template est utilisé. Payload zip absent = warning + skip.
3. **Bugs latents du code d'origine** : `self.constants.payloads_path`
   n'existe pas (c'est `payload_path`) — l'injection du background PTech
   plantait donc en `AttributeError` à chaque build ; et
   `os_data.golden_gate` dans build.py visait le module au lieu de la
   classe `os_data.os_data`. Les deux sont corrigés/retirés.

**Avertissement placebo (dans le code et les logs) :** ForceX86Exec ne
débloque pas le boot. Retourner 0 après `EBADARCH` dans `_mac_execve` ne
charge aucun binaire ; forcer `*validated=TRUE` ne crée pas de slice
x86_64 dans l'userspace ARM64. Il reste derrière le flag, à des fins de
test, et ne se charge de toute façon que sous Darwin 26.

**Risque :** faible hors mode expérimental (entrée template désactivée).
En mode expérimental sous Darwin 26, un hook `mac_execve` qui masque
`EBADARCH` peut produire un comportement indéfini : Mac de test uniquement.

## Correctif 4 — Patchset hybride : garde-fous, volume cible, GPU réel

**Fichier :** `oclp_r/sys_patch/sys_patch.py`

L'ancien bloc s'ajoutait si l'**hôte** était déjà sous macOS 27, pointait
vers `payloads/Frameworks/26_0` (inexistant) et codait le HD4000 en dur
pour tous les Mac ; l'appliquer échouait sur fichiers manquants au
preflight. Nouveau comportement, méthode `_inject_golden_gate_hybrid()`
appelée **après montage du volume cible et sanity checks** :

1. Mode expérimental requis, sinon rien.
2. **Volume cible** : version lue dans le `SystemVersion.plist` du volume
   monté (`ProductVersion` → XNU via le `os_to_kernel` corrigé) ; cible
   < Darwin 26 = skip loggé.
3. **GPU réel** : Ivy Bridge (HD 4000/Capri) détecté dans
   `constants.computer.gpus` (`device_probe.Intel.Archs.Ivy_Bridge`,
   même détection que le patchset `intel_ivy_bridge`). Autre GPU ou
   matériel inconnu (custom model) = skip loggé.
4. **Payloads présents** : existence vérifiée aux chemins exacts que le
   preflight calculera
   (`payload_path/Frameworks/26_0/System/Library/.../SkyLight.framework`,
   etc.). Manquants = liste loggée et skip propre, jamais de patch
   partiel ni d'exception. En l'état du repo, c'est ce chemin qui se
   produira : le payload n'existe pas.

Détail de flux : si le dictionnaire de patchsets est vide mais que le
mode expérimental est actif, on ne sort plus avant le montage (sinon
l'hybride ne serait jamais évalué) ; après injection éventuelle, si
toujours vide, on démonte et on sort proprement.

**Risque :** faible. Hors mode expérimental, seul changement : aucun.
En mode expérimental, le root patch monte le volume même sans autre
patchset, puis démonte si l'hybride se skippe.

---

## Tester sans Mac

```bash
cd ~/workspace/oclp-ptech-research/patches
python3 -m unittest discover -s tests -v
```

13 tests, aucun réseau, aucun import du repo/clone : les fichiers corrigés
sont chargés par chemin, le sucatalog est monté en mini-package factice
avec `network_handler` stubbé et des fixtures plist synthétiques
(Tahoe VMM, Golden Gate AS-only sans VMM, Sequoia VMM).

Couverture :
- `os_to_kernel`/`kernel_to_os` : table 10.4→27 et aller-retour complet
  Darwin 8→26.
- Downloader : défaut inchangé (pas de 27, plafond 26.99.99, VMM actif),
  expérimental liste 27.3 (plafond 27.99.99, VMM off), URL catalogue
  `index-27-26-15` vs défaut `index-26-15`, `latest_products` contient 27.
- `config.plist` corrigé : entrée ForceX86Exec après Lilu,
  `MinKernel=26.0.0`, désactivée.
- Garde-fous statiques : plus de `payloads_path`, plus de condition sur
  l'hôte, avertissements placebo présents, flag défaut `False`.

Résultat au 2026-12-17 : **13/13 verts**. `py_compile` OK sur les 6
fichiers Python corrigés.

Ce que les tests ne prouvent pas (il faudra le Mac de Noam) : génération
EFI complète, `ocvalidate` sur la config produite, téléchargement réel
depuis le catalogue Apple, root patch sur volume réel.

## Reste à faire avant test réel

1. Toggle UI du flag (modèle `allow_usb_patch` dans `gui_settings.py`)
   ou passage manuel à `True` dans `constants.py`.
2. Resync upstream Tahoe (base 3.1.9 vs OCLP-R 3.4.1) — hors périmètre
   de ces correctifs, mais tout travail 27 suppose un Tahoe qui marche.
3. Décider du payload hybride : produire réellement
   `payloads/Frameworks/26_0` n'a pas de sens tel quel (coquilles sur
   disque, code dans le cache Rosetta) ; la vraie route est le modèle
   hao (cache Rosetta fusionné dans le cryptex OS reconstruit).
4. ForceX86Exec : à abandonner ou repenser (levier dyld/cryptex, pas
   `mac_execve`). Il est conservé ici uniquement, gardé et étiqueté.
