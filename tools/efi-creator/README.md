# PTech EFI Creator

Crée l'**EFI de base Golden Gate** (macOS 27) depuis Windows **ou
Linux**, en fonction du hardware détecté, et **prépare
l'installation complète** en kit prêt à finir sur Mac. Un seul
fichier, sans installation : `PTech-EFI-Creator.exe` sous Windows,
`PTech-EFI-Creator` ou `PTech-EFI-Creator-x86_64.AppImage` sous Linux.

## Usage

- **Double-clic** : interface graphique sombre moderne, en cartes.
  L'app détecte le hardware et **décide seule de la cible**, avec
  justification et statut coloré (proven/untested/blocked). Tu
  choisis le dossier de sortie, ajustes les **options EFI** si tu
  veux (voir ci-dessous), puis « Créer l'EFI » ou « Préparer
  l'installation complète » — progression et journal en direct,
  l'interface ne gèle plus pendant le travail. Forcer un autre
  modèle existe en carte « Avancé », secondaire.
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
  - Options EFI (CLI et panneau GUI), appliquées en post-traitement
    au `config.plist` généré :
    `--verbose` / `--no-verbose` (-v), `--debug` / `--no-debug`
    (AppleDebug/Panic + `debug=0x100`), `--hide-verbose`,
    `--show-picker` / `--no-picker`, `--picker-timeout N`,
    `--sip unchanged|enabled|partial|disabled`,
    `--secure-boot-model Default|Disabled`,
    `--scan-policy all|internal|external`.
    Défauts : on ne touche pas aux réglages du builder, sauf
    `HideVerbose=false` sur les drivers UEFI (exigé par
    OpenCore 1.0.8).

Sortie dans le dossier choisi : `esp/` (l'arbre EFI), `boot-efi.zip`,
`base-efi.json` (enregistrement du build), `target.json`,
`hardware.txt`, `build-efi.log`.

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
   dans l'exe. Le builder importe la détection hôte macOS-only
   d'OCLP (`objc`, `CoreFoundation`, `Foundation`, `PyObjCTools`,
   `py_sip_xnu`, `packaging`) : l'app génère des **stubs magiques**
   dans le cache et les injecte via `PYTHONPATH` / `sys.path`
   (mode `--run-builder` inclus, jamais de `-I` qui les ignore) —
   c'était la cause de l'échec `build-efi.py` sous Windows.
   Log complet sauvegardé dans `build-efi.log` ; en cas d'échec,
   les 30 dernières lignes + le chemin du log sont affichés.
   Post-traitement : options EFI ci-dessus, retrait de
   `EFI/APPLE` et `System/.../CoreServices/boot.efi` (binaires
   Apple jamais redistribués), garde-fou final sur `boot.efi`.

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

## Version macOS, BaseSystem, kexts automatiques, injecteur (v0.5.1)

### Drivers UEFI + ACPI automatiques (v0.7.0)

Même principe que les kexts : décidés selon le hardware détecté
(châssis portable/desktop et entrées PS/2/USB via WMI) et la version
macOS, justifications affichées (cartes GUI « DRIVERS UEFI DÉCIDÉS »
et « ACPI / SSDT DÉCIDÉS », CLI, `hardware.txt`, manifest du kit),
désactivation en override avancé (`--no-drivers`,
`--disable-driver NOM`, `--no-acpi`, `--disable-ssdt NOM`).

**Drivers** (release OpenCore 1.0.8 épinglée, fusionnés avec
l'existant hao/OCLP dans `EFI/OC/Drivers` + `UEFI.Drivers`) :
OpenRuntime toujours (LoadEarly), HfsPlus (OcBinaryData épinglé
`c97da35`) pour les volumes HFS+ installeur/recovery,
HfsPlusLegacy sur Sandy Bridge / Ivy bas de gamme (Celeron, RDRAND
non fiable), OpenHfsPlus libre sur Golden Gate 27, OpenCanopy si
picker graphique, ResetNvramEntry + ToggleSipEntry toujours,
CrScreenshotDxe si debug, AudioDxe si audio détecté,
Ps2KeyboardDxe/Ps2MouseDxe si entrée PS/2 détectée, UsbMouseDxe
sur portable. Jamais deux drivers HFS ensemble.

**ACPI** (SSDT compilés Dortania épinglés `60029d4`, signature AML
vérifiée, `ACPI.Add`) : EC-USBX laptop/desktop, PNLF portable,
PLUG Intel, IMEI Ivy Bridge, AWAC Coffee Lake, PMC
Skylake/Kaby/Coffee, CPUR AMD desktop, UNC + RTC0-RANGE HEDT.
**Jamais de DSDT inventée** : HPET/RTC sur plateforme ancienne/AMD =
avertissement explicite (SSDT sur mesure depuis un dump DSDT de la
machine réelle, non fourni par le pin Dortania). Golden Gate 27 :
liste ACPI indicative, config hao conservée à la génération.

### Config exprès selon processeur (v0.6.0)

Intel et AMD ne reçoivent **pas** la même sélection. **Intel** : Lilu/VirtualSMC/WhateverGreen, AppleALC si audio, IntelMausi/AirportItlwm seulement si cartes Intel détectées, SMBIOS iMac/MacBookPro selon génération et portable/desktop, `alcid=1`, `igfxonln=1` portable, SSDT EC-USBX/PNLF/PLUG (+AWAC/PMC selon génération). **AMD Ryzen** : Lilu/VirtualSMC + AMDRyzenCPUPowerManagement + SMCAMDProcessor (0.7.2f1) + AppleMCEReporterDisabler codeless généré + RestrictEvents 1.1.6, WhateverGreen seulement si GPU AMD supporté (Polaris/Navi, `agdpmod=pikera` si Navi), RealtekRTL8111/LucyRTL8125/AtherosE2200/AirportBrcmFixup selon cartes détectées, jamais IntelMausi/AirportItlwm sans carte Intel réelle, SMBIOS iMacPro1,1/MacPro7,1, quirks `ProvideCurrentCpuInfo` + `CustomSMBIOSGuid`, **patches kernel AMD Vanilla épinglés** (AMD-OSX `eaf52ef`, nombre de cœurs WMI injecté dans le patch `cpuid_cores_per_package`) et SSDT EC-USBX/CPUR (desktop) ou EC-USBX-LAPTOP/PNLF (portable), SSDT Dortania épinglés (`60029d4`, signature AML vérifiée). NVIDIA Kepler = avertissement root patches OCLP, Pascal/RTX = aucun driver, WhateverGreen non ajouté à l'aveugle. Justifications affichées par kext et par config (GUI, CLI, `hardware.txt`). Golden Gate 27 : config hao conservée, profil non appliqué, AMD reste hors route hao (Intel uniquement).

Carte « VERSION macOS » dans la GUI, `--macos` en CLI :
13.7 Ventura, 14.8 Sonoma, 15.7 Sequoia, 26.7 Tahoe (dernier
Intel natif), 27.2.1 Golden Gate (expérimental, route hao).
`--list-macos` affiche statuts et avertissements.

- **BaseSystem.dmg** (`--download-basesystem`, bouton GUI) :
  téléchargé **depuis Apple uniquement** via le flux macrecovery
  public (cookie de session sur `osrecovery.apple.com`, POST
  `RecoveryImage` avec board-id de la version et MLB générique,
  réponse AU/AH/CU), reprise, sha256 vérifié quand Apple le
  fournit, `BaseSystem.chunklist` récupéré à côté. C'est
  l'environnement recovery/installation, pas macOS complet :
  l'installation télécharge ensuite le système. Golden Gate 27
  n'a pas de BaseSystem Intel (recovery arm64e) : refus explicite,
  route `--prepare`/hao. Aucune redistribution.
- **Kexts automatiques selon le hardware détecté** (défaut, GUI
  et CLI ; `--no-kexts` pour couper, `--disable-kext NOM`
  répétable en override avancé, `--kexts`/`--wifi`/`--injector`
  restent acceptés en forçage) : base Lilu/VirtualSMC/
  WhateverGreen toujours, AppleALC si audio détecté (WMI
  `Win32_SoundDevice`) et macOS compatible, IntelMausi si
  Ethernet Intel détecté, AirportItlwm/itlwm si Wi-Fi Intel
  détecté (`Win32_NetworkAdapter` physiques), injecteur GPU si
  GPU sans kext dédié. Justification affichée par kext
  (« Wi-Fi Intel détecté → AirportItlwm »). Audio/réseau
  inconnus : choix prudent AppleALC + IntelMausi (inertes si
  incompatibles), jamais de Wi-Fi deviné. Acidanthera épinglés
  téléchargés depuis leurs releases GitHub officielles (asset
  résolu via l'API du tag, jamais deviné) — Lilu 1.7.2,
  VirtualSMC 1.3.8, WhateverGreen 1.7.1, AppleALC 1.9.8
  (limité à Sequoia et avant, AppleHDA retiré de Tahoe),
  IntelMausi 1.0.8, AirportItlwm v2.3.0 jusqu'à Sonoma puis
  itlwm + HeliPort. Injection dans `EFI/OC/Kexts` +
  `Kernel.Add` avec MinKernel/MaxKernel par version, Lilu
  toujours premier. USB : mapper ses ports sur la machine
  réelle (USBToolBox/UTBMap), USBInjectAll obsolète non fourni.
  Golden Gate : kexts des packs hao, sélection non appliquée.
- **Injecteur kext codeless automatique** : si le hardware
  n'a pas de kext dédié, l'app crée `PTechIntelHDInjector.kext`
  (Info.plist seul, aucun code) depuis une base : matching PCI
  device-id, spoof vers un device-id supporté, propriétés
  framebuffer WhateverGreen. Cas concret : **Celeron 1000M**,
  Intel HD Graphics sans numéro (Ivy Bridge, device-id 0x0156)
  spoofé en HD 4000 0x0166, ig-platform-id 0x01660003. Le
  Celeron 1000M est maintenant reconnu par la décision
  automatique (cible Ivy untested + avertissement injecteur).
  **Limite honnête : un injecteur n'est pas un driver.** Il fait
  matcher un driver existant ; il ne crée ni accélération ni
  Metal (absent matériellement sur ce GPU). Patch framebuffer
  peut être nécessaire, cible réaliste Ventura/Sequoia via OCLP.

## Complément hackintosh complet

- **SMBIOS généré** (type GenSMBIOS) : série au format Apple par modèle,
  MLB, SystemUUID, ROM, écrits dans `PlatformInfo.Generic` à chaque
  génération ; bouton « Régénérer le SMBIOS » dans la GUI,
  `--smbios` / `--regenerate-smbios` en CLI. Série aléatoire, jamais
  copiée d'un vrai Mac : vérifier qu'elle n'est pas attribuée
  (checkcoverage.apple.com) avant iServices.
- **USB** : USBToolBox 1.2.0 + UTBDefault installés pour démarrer ;
  mapping UTBMap maison requis ensuite (outil USBToolBox sous Windows,
  limite 15 ports), avertissement explicite dans l'app et la vérification.
- **Bluetooth Intel** : IntelBluetoothFirmware + IntelBTPatcher 2.4.0 +
  BlueToolFixup 2.7.2 si carte Intel détectée.
- **Plugins** : NVMeFix 1.1.3, CPUFriend 1.3.0 + data provider basique
  généré (Intel), SMCProcessor/SMCSuperIO (plugins VirtualSMC),
  BrightnessKeys 1.0.3 (portable).
- **Config** : DeviceProperties iGPU (ig-platform-id par génération) et
  audio layout-id, Misc.Security Vault/SecureBootModel/ScanPolicy
  cohérents. Pas de renames ACPI génériques risqués sans DSDT réelle.
- **Vérification finale** : contrôle interne type ocvalidate (BOOT,
  drivers/kexts/SSDT référencés présents, Lilu premier, SMBIOS),
  rapport « prêt à booter / points à vérifier » dans le journal et
  `verification.txt`.

## Version Linux

Même app, même décision automatique, détection native Linux sans
dépendance et sans root : `/proc/cpuinfo` + `/proc/meminfo`, DMI
sysfs (`/sys/class/dmi/id`, modèle, carte mère, type de châssis),
PCI sysfs (`/sys/bus/pci/devices` : GPU/audio/réseau renommés en
libellés canoniques d'après les IDs PCI), entrées clavier/touchpad
PS/2 via `/proc/bus/input/devices`. `lspci`, `lsusb` et `dmidecode`,
s'ils sont installés, enrichissent le rapport brut mais ne sont
jamais requis. Cache dans `~/.cache/ptech-efi-creator`
(`XDG_CACHE_HOME` respecté).

Exemple, le portable Celeron 1000M (Ivy Bridge, Intel HD 0x0156,
8 Go) : détecté comme portable, cible MacBookPro9,2 décidée,
injecteur GPU codeless ajouté, kexts/drivers/ACPI assortis
(AppleALC, Realtek ou Intel selon la carte réelle, AirportItlwm/itlwm
si Wi-Fi Intel, Ps2KeyboardDxe, HfsPlusLegacy, SSDT-PNLF…). Rappel
honnête : l'injecteur n'est pas un driver, pas de Metal sur ce GPU,
cible réaliste Ventura/Sequoia via OCLP.

- **Lancer** : `./PTech-EFI-Creator` (GUI, session graphique requise)
  ou `./PTech-EFI-Creator-x86_64.AppImage` ; CLI identique à Windows
  (`--detect`, `--macos 15.7`, `--out ~/PTech-EFI`, `--prepare`…).
  Sans affichage (SSH, TTY), la GUI refuse proprement et renvoie
  vers la CLI.
- **Depuis les sources** : `python3 efi_creator.py --detect`
  (stdlib seule ; GUI = `python3-tk` sous Debian/Ubuntu).
- **Construire** : `python3 build_linux.py [--appimage]`
  (PyInstaller ; AppImage si `appimagetool` est dans le PATH).
  Workflow `.github/workflows/efi-creator-linux.yml` : build ubuntu,
  tests, smoke `--detect` réel sur le runner, génération EFI
  complète, artifact binaire + AppImage + sha256.
