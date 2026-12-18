# Netinst Golden Gate — analyse et architecture

Date : 2026-12-18. Statut : orchestrateur implémenté localement (netinst.py/.command, tests), aucun push. Reste l'inventaire réel du recovery Tahoe booté et le test MacBookPro9,2.
Question de Noam : faire de notre image un netinst complet comme le
`BaseSystem.dmg` d'Apple — petit support de boot qui télécharge les
pièces, construit/restaure, configure.

## Verdict court

**Oui, faisable, mais pas en fabriquant notre propre BaseSystem.**
La voie intelligente réutilise le BaseSystem **Tahoe** d'Apple,
téléchargé par l'utilisateur depuis Apple (macrecovery, déjà
implémenté dans l'EFI Creator), comme environnement d'exécution,
et y ajoute notre orchestrateur. On obtient l'expérience netinst
complète : clé de quelques Go, boot, téléchargement des pièces,
construction de l'image Golden Gate, restauration, configuration.
Ce qu'on ne peut pas faire : redistribuer un BaseSystem modifié,
ni booter un recovery macOS 27 Intel (il n'existe pas, BaseSystem
27 est arm64e uniquement).

## Comment marche le BaseSystem d'Apple

- recoveryOS vit entièrement dans `BaseSystem.dmg`, accompagné de
  `BaseSystem.chunklist` : hashes de chunks de 10 Mo, signature
  vérifiée par le firmware UEFI, montage en RAM disk, lancement de
  `boot.efi` interne (doc sécurité Apple).
- Internet Recovery : le firmware télécharge ces deux fichiers
  depuis `osrecovery.apple.com` (cookie de session puis POST
  `RecoveryImage` avec board-id/MLB), intégrité par chunklist,
  transport HTTP assumé.
- Le recovery contient kernel, kexts de base, Disk Utility,
  Terminal, Safari minimal et l'installeur « Réinstaller macOS »
  qui, lui, télécharge le payload complet depuis Apple. C'est
  exactement le modèle netinst : petit environnement, gros payload
  en réseau.
- Côté hackintosh, macrecovery télécharge les mêmes fichiers et
  OpenCore les boote depuis `com.apple.recovery.boot/` sur une
  partition FAT32 de clé USB (guide Dortania). BaseSystem récents
  font de l'ordre de 600 Mo à quelques Go selon version.

## Pourquoi pas notre propre BaseSystem Golden Gate

1. **Redistribution** : un BaseSystem modifié contient du code
   Apple ; l'héberger ou le committer est interdit par nos règles
   et tuerait le projet. Même privé.
2. **Signature/chunklist** : le firmware et OpenCore vérifient
   l'intégrité ; un DMG reconstruit casse la chaîne, et de toute
   façon le contenu 27 est arm64e, inutilisable sur Intel.
3. **Inutile** : tout ce qu'il nous faut d'un environnement de
   construction macOS (kmutil, asr, hdiutil, diskutil, shell,
   réseau) existe déjà dans le recovery **Tahoe Intel**, le dernier
   recovery x86_64 d'Apple. C'est notre hôte de construction
   naturel, exactement comme Sequoia/Tahoe installé l'est
   aujourd'hui, mais bootable depuis une clé sans OS installé.

## Architecture netinst PTech proposée

Support : clé USB 4 Go suffit (Noam en a trois), FAT32 ou ESP.

```
Clé USB
├─ EFI/                     OpenCore 1.0.8 + config cible
│                           (générée par EFI Creator, auto-décidée)
├─ com.apple.recovery.boot/
│   ├─ BaseSystem.dmg       Tahoe, téléchargé par l'utilisateur
│   └─ BaseSystem.chunklist depuis Apple, jamais hébergé chez nous
└─ PTech/
    ├─ netinst.command      orchestrateur (shell + Python embarqué
    │                       dans le recovery)
    ├─ golden/              recettes, pins, inputs.json, scripts
    │                       (fast_fetch, ranged_ipsw, verify)
    └─ LISEZ-MOI.txt
```

Déroulé utilisateur, calqué sur l'expérience Apple :

1. Boot clé, picker OpenCore, entrée recovery Tahoe.
2. Dans le recovery : Wi-Fi (menu Apple) ou Ethernet, puis
   Terminal, lancer `/Volumes/<clé>/PTech/netinst.command`.
   Limite honnête : pas d'auto-lancement propre dans le recovery
   Apple sans modifier le DMG ; une commande à taper, ou un alias
   documenté, reste le prix. Alternative : notre propre mini
   environnement Linux (voir plus bas) pour une vraie GUI.
3. Préflight : modèle détecté, cible (mbp92 prouvée, generic
   honnête), espace disque, secteur, anti-veille.
4. Téléchargements parallèles reprenables des 3 pièces Apple
   (IPSW partiel 19,33 Go, InstallAssistant Tahoe 18,4 Go, KDK),
   sha256 systématique, cache sur le disque cible ou externe —
   jamais en RAM disk, le recovery vit en mémoire.
5. Construction de l'image Golden Gate (~80 Go, workspace
   ~160 Go) avec kmutil/asr du recovery Tahoe.
6. Restauration sur la partition cible après confirmation
   explicite du disque (identifiant tapé, jamais d'effacement
   silencieux), EFI installée, SMBIOS généré.
7. Redémarrage, picker, premier boot Golden Gate, configuration.

Temps honnête sur MacBookPro9,2 à 20 Mo/s : téléchargements
~31 min fractionnables, construction 1-3 h, restauration
20-40 min. Le netinst ne rend pas ça plus rapide ; il rend ça
**autonome** : plus besoin d'un macOS installé au préalable,
juste la clé et le réseau.

## Points durs à valider

- **Outils présents dans le recovery Tahoe** : kmutil, asr,
  hdiutil, diskutil, python3 ? Le recovery est amaigri ; chaque
  outil manquant doit être soit embarqué par nous (binaires
  libres uniquement), soit contourné. À inventorier en bootant
  réellement le recovery Tahoe — première expérience à faire.
- **Réseau dans le recovery sur hardware cible** : Wi-Fi Intel
  via itlwm/AirportItlwm dans l'EFI, Ethernet Intel/Realtek via
  kexts ; Realtek Wi-Fi (cas C850-1G3 probable) = pas de réseau
  sous macOS, donc téléchargements préalables sous Linux ou
  partage USB iPhone. Le netinst suppose un réseau qui marche
  dans le recovery ; sinon mode « cache pré-rempli » sur disque
  externe, même orchestrateur.
- **Espace de travail** : le RAM disk du recovery ne peut pas
  héberger 160 Go ; tout le travail se fait sur le disque cible
  ou externe, partitions préparées par l'orchestrateur.
- **KDK sans URL directe** : row actuelle sans URL publique
  stable ; le netinst doit résoudre le miroir Dortania ou
  demander le fichier à l'utilisateur, hash faisant foi.
- **Signature et SIP** : construction sous SIP abaissé et AMFI
  relaxé, comme la route hao actuelle ; avertissements explicites.
- **Sessions courtes** : reprise exacte par chunk déjà acquise
  (fast_fetch), état sauvé sur disque, relancer netinst reprend.

## Alternative : netinst Linux

Un live Linux minimal (notre version Linux de l'EFI Creator y
tourne) donne GUI, réseau large (Realtek Wi-Fi inclus) et
téléchargements, mais pas kmutil/asr : la finition macOS-only
exige toujours le recovery Tahoe ou un macOS installé. Le Linux
netinst est donc un **préparateur**, le recovery Tahoe est le
**constructeur**. Les deux se chaînent : Linux télécharge et
prépare le cache, recovery Tahoe construit et restaure. C'est
exactement le « d'une pierre deux coups » du Celeron de Noam.

## Étapes d'implémentation proposées

1. Inventaire réel du recovery Tahoe booté via OpenCore
   (outils, python, réseau, espace) — expérience, pas de code.
2. `netinst.command` v1 : préflight + téléchargements reprenables
   + vérification, sans écriture disque cible.
3. Branchement construction image (recettes golden existantes)
   derrière confirmation explicite du disque.
4. Génération de la clé netinst depuis l'EFI Creator
   (Windows/Linux/macOS) : EFI + recovery téléchargé + PTech/.
5. Test complet MacBookPro9,2, journal, puis generic honnête.

## Sources

- Apple, « recoveryOS and diagnostics environments for an
  Intel-based Mac » : BaseSystem.dmg, chunklist 10 Mo, RAM disk,
  Internet Recovery HTTP + intégrité.
  https://support.apple.com/en-ie/guide/security/sec2512a0c09/web
- The iPhone Wiki, RecoveryOS : flux osrecovery.apple.com,
  réponse AU/AH/CU.
- Dortania, OpenCore Install Guide, installer Linux :
  macrecovery, `com.apple.recovery.boot/`, clé 4 Go.
  https://dortania.github.io/OpenCore-Install-Guide/installer-guide/linux-install.html
- Interne : `golden/inputs.json` (3 pièces, hash, tailles),
  `golden/fast_fetch.py`, `golden/ranged_ipsw.py`,
  `golden/linux_prepare.py`, mémoire projet 2026-12-18.
