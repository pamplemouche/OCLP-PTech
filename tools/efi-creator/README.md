# PTech EFI Creator

Crée l'**EFI de base Golden Gate** (macOS 27) depuis Windows, en
fonction du hardware détecté, et **prépare l'installation complète**
en kit prêt à finir sur Mac. Un seul fichier :
`PTech-EFI-Creator.exe`, sans installation.

## Usage

- **Double-clic** : interface graphique. L'app détecte le hardware
  et **décide seule de la cible**, avec justification affichée.
  Tu choisis juste le dossier de sortie, puis « Créer l'EFI » ou
  « Préparer l'installation complète ». Forcer un autre modèle
  existe, mais relégué dans « Avancé », replié par défaut.
- **Ligne de commande** :
  - `PTech-EFI-Creator.exe --detect` — hardware + cible décidée
  - `PTech-EFI-Creator.exe --out D:\EFI-test` — EFI, cible automatique
  - `PTech-EFI-Creator.exe --model MacBookPro9,2 --out D:\EFI-test`
    — avancé : override manuel de la décision automatique
  - `PTech-EFI-Creator.exe --list-models` — catalogue
  - `--dry-run` — tout sauf téléchargement et génération
  - `PTech-EFI-Creator.exe --prepare --out D:\kit`
    — kit d'installation complète (voir ci-dessous)
  - `PTech-EFI-Creator.exe --prepare --dry-run` — plan du kit :
    URLs, tailles, espace requis, sans rien télécharger

Sortie dans le dossier choisi : `esp/` (l'arbre EFI), `boot-efi.zip`,
`base-efi.json` (enregistrement du build), `target.json`,
`hardware.txt`.

## Comment ça marche

1. **Détection** (Windows, via CIM/PowerShell, aucune dépendance) :
   modèle SMBIOS, CPU, GPU, carte mère, RAM. Sous **Boot Camp**, le
   SMBIOS donne le vrai modèle Mac (`MacBookPro9,2`, etc.) : la cible
   est alors exacte.
2. **Décision automatique** (jamais de choix manuel par défaut) :
   - **Vrai Mac** (SMBIOS = modèle du catalogue) : cible = ce modèle.
   - **PC / hackintosh** : cible Mac la plus proche par génération
     CPU + famille GPU, justification affichée, ex.
     « CPU Ivy Bridge + HD 4000 → cible MacBookPro9,2 » :

     | CPU + GPU | Cible décidée |
     |---|---|
     | Ivy Bridge + HD 4000 | MacBookPro9,2 (prouvée) |
     | Ivy Bridge + NVIDIA Kepler | MacBookPro9,1 |
     | Haswell + Iris/HD | MacBookPro11,1 |
     | Haswell + Kepler | MacBookPro11,3 |
     | Broadwell + Iris/HD | MacBookPro12,1 |
     | Skylake + Iris/HD | MacBookPro13,1 |
     | Skylake + AMD Polaris / GCN | MacBookPro13,3 / iMac17,1 |
     | Kaby Lake + Iris/HD 630 | MacBookPro14,1 |
     | Kaby Lake + AMD Polaris | MacBookPro14,3 |
     | Coffee Lake + UHD 630 / Polaris | iMac19,1 |

   - **Non supporté, dit clairement** : modèle T2 ou non-Metal,
     Sandy Bridge, CPU AMD, Intel 10e génération et +, GPU
     NVIDIA Maxwell/Pascal/RTX, Iris Xe. Aucune génération
     automatique, boutons GUI désactivés.
   - Hors MacBookPro9,2, la cible décidée est **générée et
     untested** : point de départ expérimental, pas une promesse.
   - `--model` / « Avancé » dans la GUI : override explicite,
     secondaire, en connaissance de cause.
3. **Génération** : téléchargement en cache local des pièces
   épinglées (OpenCore 1.0.8 RELEASE, sha256 vérifié ; source OCLP
   dortania au commit épinglé par hao ; hao au pin), puis
   `release/stages/build-efi.py` de hao lancé avec le Python embarqué
   dans l'exe. Garde-fou : si un `CoreServices/boot.efi` Apple
   apparaît dans la sortie, elle est refusée.

## Préparer l'installation complète (`--prepare`)

Windows fait tout ce qui est possible sans macOS — environ 90 % du
travail — et produit un **kit prêt à finir en un clic sur Mac** :

1. **Téléchargement avec reprise et progression** des 3 pièces Apple,
   sha256 vérifié, rejet si mismatch, cache partagé avec l'EFI :
   IPSW macOS 27.2.1 `26B131` (25,6 Go), InstallAssistant Tahoe
   `25G342` (18,4 Go), KDK Tahoe (1,2 Go, miroir Dortania).
2. **Extraction faisable sous Windows** : l'IPSW est un zip, ses
   manifests sont extraits et ses composants listés
   (`ipsw-info/`) sans décompresser les 25 Go ; l'InstallAssistant
   est un xar, son contenu est listé depuis la table des matières
   (`pkg-info/`) ; le KDK dmg est vérifié par hash seulement.
3. **EFI du modèle** générée comme ci-dessus, dans `efi/`.
4. **`kit-manifest.json`** : modèle, statut, pièces vérifiées, pins
   hao/OpenCore 1.0.8, étapes restantes côté Mac.
5. **`finish-on-mac.command`** + `LISEZ-MOI.txt` : sur le Mac, le
   script revérifie les hash, clone hao au pin exact, construit
   l'image, puis guide la restauration — aucun disque effacé sans
   identifiant tapé à la main et confirmation `EFFACER <disque>`.

Avertissement si moins de **200 Go libres** : kit (~42 Go) + image
(80 Gio) + workspace de construction (~160 Gio).

**Ce qui reste sur le Mac, et pourquoi** : la construction de
l'image APFS finale exige `kmutil` (relink des kexts Intel autour du
kernel 27), l'imagerie APFS et les cryptex signés — des outils
macOS sans équivalent Windows. L'app ne prétend jamais construire
l'image finale sous Windows ; elle prépare tout le reste.

## Limites honnêtes

- **Ni l'EFI ni le kit ne sont macOS 27 installé.** L'image système
  se construit sur le Mac avec `finish-on-mac.command`. Ne mets pas
  cette EFI sur ton disque principal en espérant booter macOS 27
  directement.
- **Une seule cible prouvée** : MacBookPro9,2 (bureau macOS 27.2.1
  atteint par le projet hao, preuve tierce). Tous les autres modèles
  du catalogue sont **untested** : l'EFI se génère via OCLP, le boot
  Golden Gate n'est pas prouvé. Modèles T2 et GPU non-Metal :
  **blocked**, hors périmètre actuel.
- **PC non-Mac** : rien ne prouve qu'un PC quelconque bootera
  macOS 27. La cible proche proposée est un point de départ
  expérimental pour les curieux, jamais une promesse. L'override
  manuel reste possible en avancé.
- Pour les modèles autres que MacBookPro9,2, la cible générée est
  minimale (modèle + réglages EFI). Le profil matériel complet doit
  être capturé sur le vrai Mac avant toute installation.
- Aucun binaire Apple n'est embarqué ni téléchargé par cet outil.
  Sécurité réduite assumée côté Golden Gate (SIP/AMFI relâchés) :
  Mac de test uniquement.

## Développement

- `efi_creator.py` — l'outil (stdlib + `packaging`, importé par le
  builder OCLP). GUI Tkinter sans argument, CLI sinon. En exe
  PyInstaller onefile, le mode caché `--run-builder` ré-exécute
  l'exe pour lancer `build-efi.py` avec le Python embarqué.
- `catalog.json` — modèles, statuts, GPU. `board_id` uniquement
  quand relevé d'une source vérifiée, sinon `null`.
- `targets/mbp92.json` — cible réelle prouvée, copie de
  `golden/targets/mbp92.json`.
- `build_exe.py` — build PyInstaller onefile console.
- `tests/` — mapping, parsing WMI simulé, catalogue, garde-fous.
- Workflow `.github/workflows/efi-creator-windows.yml` : build sur
  runner Windows, smoke tests, artifact exe + sha256.
