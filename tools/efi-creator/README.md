# PTech EFI Creator

Crée l'**EFI de base Golden Gate** (macOS 27) depuis Windows, en
fonction du hardware détecté. Un seul fichier :
`PTech-EFI-Creator.exe`, sans installation.

## Usage

- **Double-clic** : interface graphique. Le hardware détecté et la
  cible proposée s'affichent, tu peux changer de modèle et de dossier
  de sortie, puis « Créer l'EFI ».
- **Ligne de commande** :
  - `PTech-EFI-Creator.exe --detect` — détection seule
  - `PTech-EFI-Creator.exe --model MacBookPro9,2 --out D:\EFI-test`
  - `PTech-EFI-Creator.exe --list-models` — catalogue
  - `--dry-run` — tout sauf téléchargement et génération

Sortie dans le dossier choisi : `esp/` (l'arbre EFI), `boot-efi.zip`,
`base-efi.json` (enregistrement du build), `target.json`,
`hardware.txt`.

## Comment ça marche

1. **Détection** (Windows, via CIM/PowerShell, aucune dépendance) :
   modèle SMBIOS, CPU, GPU, carte mère, RAM. Sous **Boot Camp**, le
   SMBIOS donne le vrai modèle Mac (`MacBookPro9,2`, etc.) : la cible
   est alors exacte.
2. **Mapping** : le modèle détecté est cherché dans `catalog.json`.
   Sur un PC non-Mac, la cible la plus proche par génération CPU est
   proposée, avec avertissement — voir limites.
3. **Génération** : téléchargement en cache local des pièces
   épinglées (OpenCore 1.0.8 RELEASE, sha256 vérifié ; source OCLP
   dortania au commit épinglé par hao ; hao au pin), puis
   `release/stages/build-efi.py` de hao lancé avec le Python embarqué
   dans l'exe. Garde-fou : si un `CoreServices/boot.efi` Apple
   apparaît dans la sortie, elle est refusée.

## Limites honnêtes

- **L'EFI de base n'est pas macOS 27 installé.** C'est la première
  couche (OpenCore configuré pour le modèle) ; l'image système se
  construit ensuite avec le kit hao. Ne mets pas cette EFI sur ton
  disque principal en espérant booter macOS 27 directement.
- **Une seule cible prouvée** : MacBookPro9,2 (bureau macOS 27.2.1
  atteint par le projet hao, preuve tierce). Tous les autres modèles
  du catalogue sont **untested** : l'EFI se génère via OCLP, le boot
  Golden Gate n'est pas prouvé. Modèles T2 et GPU non-Metal :
  **blocked**, hors périmètre actuel.
- **PC non-Mac** : rien ne prouve qu'un PC quelconque bootera
  macOS 27. La cible proche proposée est un point de départ
  expérimental pour les curieux, jamais une promesse. Le choix manuel
  reste toujours possible.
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
