# Golden Gate — macOS 27 sur Mac Intel

Tout ce qui vise macOS 27 Golden Gate dans OCLP-PTech vit ici.
La partie Tahoe et antérieurs (`oclp_r/`) continue sa vie séparément.

## Route retenue

OCLP-PTech est l'**intégrateur** (catalogue de modèles legacy + EFI/UX),
**hao** (`lythka/hao` + `lythka/hao-runtime`, MIT) est le **moteur** :
image macOS 27 en couches (System/Data 27.2.1 + kernel x86_64 de l'IPSW
+ kexts/boot Intel donneurs Tahoe relinkés + cache dyld x86_64 du
cryptex Rosetta fusionné) et traducteur binaire ARM64/arm64e → x86_64
pour le userspace Apple silicon. On ne réécrit ni le traducteur, ni le
pipeline d'image, ni les recettes système.

Cible de référence : **MacBookPro9,2** (HD 4000), seule cible prouvée
de bout en bout par hao, sert de test de non-régression. On reste sur
**27.2.1 / 26B131** : c'est le build pour lequel les tables d'interface
hao-runtime existent.

Hors route 27, définitivement : `ForceX86Exec` (placebo — retourner 0
après `EBADARCH` ne charge aucun binaire) et le patchset hybride
(payload `payloads/Frameworks/26_0` inexistant : les frameworks x64
sont dans le dyld shared cache, pas dans des dossiers copiables).
Plus rien ne les injecte pour Golden Gate.

## Règle absolue : aucun binaire Apple

Jamais commités, jamais hébergés, jamais en artifact : IPSW,
InstallAssistant, KDK, caches dyld, kernel, kexts, frameworks,
`boot.efi`, cryptex reconstruits, clés AEA. Ils sont téléchargés par
l'utilisateur/CI **depuis Apple**, vérifiés par sha256 (`inputs.json`),
et écrits sur sa machine. Dans le repo : recettes, scripts, rows
(URL + hash + taille), inventaires texte.

## Arborescence

```
golden/
├─ pins.json        # dépendances épinglées par commit exact (voir ci-dessous)
├─ bootstrap.py     # clone/fetch les pins dans vendor/, vérifie HEAD == pin
├─ vendor/          # checkouts hao / hao-runtime (ignoré par git, jamais édité)
├─ targets/         # cibles modèles, format hao + bloc ptech descriptif
├─ profiles/        # profils d'image PTech (miroir du format hao)
├─ packs/           # packs matériel PTech supplémentaires (format hao)
├─ inputs.json      # rows de téléchargement (URL d'origine + sha256 + taille)
├─ verify_inputs.py # validation des rows (offline, --online pour HEAD)
├─ validate.py      # validation targets/profiles/packs/inputs/pins + arbre
├─ inventory/       # inventaires texte par build (26B131.md…)
├─ tests/           # tests unitaires (fixtures locales, pas de réseau)
└─ NOTICE-golden.md # licences de la partie Golden Gate
```

## Pins, pas submodules (écart assumé)

Le plan prévoyait des submodules git épinglés. Le connecteur GitHub
utilisé pour pousser ce repo ne sait pas créer de gitlinks, donc :
`pins.json` déclare les commits exacts, `bootstrap.py` clone/fetch
chaque repo dans `vendor/<name>`, checkout le pin, et **refuse tout
écart** (HEAD ≠ pin, arbre sale, dossier non-git). Idempotent :
relancer ne change rien si tout est déjà aux pins.

```sh
python3 golden/bootstrap.py            # clone/fetch + checkout + vérification
python3 golden/bootstrap.py --check    # vérification seule, aucun réseau
```

Conversion en vrais submodules plus tard, depuis un clone local :

```sh
git submodule add https://github.com/lythka/hao.git golden/vendor/hao
git -C golden/vendor/hao checkout 63b057bdd84307c0dba9582d0945977cafe4d1f2
git submodule add https://github.com/lythka/hao-runtime.git golden/vendor/hao-runtime
git -C golden/vendor/hao-runtime checkout 273ba980b82912a52013d152a79e675662eb261e
```

`pins.json` reste alors la source de vérité lisible des pins.
Mise à jour d'un pin = commit explicite « bump hao to <sha> » +
re-validation complète. Le pin runtime suit le pin de hao
(`273ba98…`), **pas** le HEAD de hao-runtime.

Aucun fichier de `vendor/` n'est édité. Les adaptations PTech vivent
dans `targets/`, `profiles/`, `packs/` et sont injectées au build.
Correctif hao nécessaire = PR upstream chez lythka, ou patch porté
documenté, jamais silencieux.

## Validation

```sh
python3 golden/validate.py             # tout l'arbre golden/
python3 golden/verify_inputs.py        # rows, validation structurelle offline
python3 golden/verify_inputs.py --online   # + HEAD sur les URL (pas de téléchargement)
python3 -m unittest discover -s golden/tests
```

Statuts de cible : `proven` (boot bureau documenté : qui, quand, quel
build — jamais sans preuve), `adapted`, `untested`, `blocked`.
Sans profil matériel capturé sur le vrai Mac, une cible reste
`untested` et l'installation destructive est refusée.

## État

- Inventaire x86_64 réel de 26B131 : fait (run Actions #27),
  résumé dans `inventory/26B131.md` — 3 945 images Intel natives
  dans le cache Rosetta, SkyLight/CoreGraphics/Metal présents.
- Squelette, pins, cibles de référence, rows, validateurs : ici.
- Suite : plan sec hao, EFI de base en CI, runtime compilé en CI,
  kit testable. Détail : `docs/golden-gate/integration-hao.md`.

## Interface OCLP

L'interface mythique d'OCLP est conservée. Le bouton « Golden Gate
(expérimental) » (`oclp_r/wx_gui/gui_golden_gate.py`,
`add_golden_gate_button(parent, constants)` à poser dans le menu
principal, déjà branché dans la fenêtre installeur) ouvre une fenêtre
concise : pas d'installation classique, uniquement la configuration
(image préconstruite, disque cible externe, 3 pièces Apple vérifiées,
EFI, restauration, boot picker). Aucune écriture disque depuis la
fenêtre : la restauration exige la confirmation explicite du disque.

La fenêtre fait gagner du temps dès l'ouverture : préflight instantané
(modèle/cible, espace libre, disque externe, secteur/batterie,
anti-veille caffeinate), reprise visible (%, restant, ETA à 20 Mo/s,
cache vérifié sauté sans re-hash), et bouton Télécharger/Reprendre qui
lance ensemble l'IPSW partiel `ranged_ipsw.py` (19,33 Go au lieu de
25,60, membres reprenables par chunks), l'InstallAssistant Tahoe et le
support OCLP via `fast_fetch.py` en parallèle, avec jauge, débit, ETA,
journal et pause propre (état conservé, reprise exacte). Écritures
limitées au cache `~/PTech-GoldenGate-cache` ; KDK et asset OpenCore
restent signalés manuels, aucun disque effacé sans confirmation
explicite de son identifiant.

## Netinst

`netinst.py` + `netinst.command` : orchestrateur recovery Tahoe.
Cle OpenCore + BaseSystem Tahoe telecharge par l'utilisateur depuis
Apple (`make-key`, sans formatage), inventaire reel des outils du
recovery, preflight, telechargements reprenables ou cache pre-rempli
sous Linux reutilise sans reseau, construction hao (kmutil/asr)
bloquee honnetement si un outil manque, restauration asr uniquement
apres confirmation tapee `EFFACER <identifiant>` sur partition
externe d'une cible prouvee. Etat persistant par etape: sessions
courtes, relancer reprend. Detail : `docs/netinst.md`.
