# Extraction / inventaire x86_64 — macOS 27

Objectif : savoir **ce qui reste de code x86_64 dans macOS 27** (shared
cache Rosetta, cryptexes, frameworks universels…) avant de décider quoi
récupérer pour OCLP-PTech. On inventorie d'abord, on ne copie rien.

## Règle de non-redistribution

Les binaires Apple (frameworks, cryptexes, shared caches, installeur)
ne sont **jamais** commités, uploadés en artifact, ni redistribués.
Seul le rapport d'inventaire (`inventory.json`, `inventory.md` : chemins,
architectures, tailles, sha256) peut circuler. C'est l'inverse de l'ancien
`extract-frameworks.yml`, qui commitait `payloads/` dans le repo public.

## L'outil

`inventory_x64.py` — Python 3, stdlib uniquement. Il parcourt une ou
plusieurs racines, lit uniquement les en-têtes des fichiers, détecte les
Mach-O fat/thin (32/64 bits, little/big endian) et les
`dyld_shared_cache_*`, et produit un JSON + un résumé Markdown : totaux
par architecture, liste des binaires contenant du x86_64, et un focus
configurable (défaut : SkyLight, CoreGraphics, Metal, AppKit, Foundation,
WindowServer, launchd, kernel). Aucun code analysé n'est exécuté.
Symlinks ignorés par défaut (anti-boucle, anti-doublons), erreurs par
fichier consignées sans planter, `--hash` pour les sha256 en streaming.

Tests (fixtures Mach-O synthétiques, aucun binaire réel) :

```sh
python3 -m unittest test_inventory_x64 -v
```

## Contenu des dyld shared caches : `dsc_inventory.py`

`inventory_x64.py` repère les caches ; `dsc_inventory.py` les ouvre.
Il parse l'en-tête `dyld_cache_header` (champs présents selon
`mappingOffset`, donc tolérant aux caches anciens/tronqués), la table
des images (`dyld_cache_image_info`, ou `imagesOffsetOld` sur les vieux
caches), la table `imagesText` (UUID + taille `__TEXT` par image,
fusionnée par chemin), les mappings, et les sous-caches déclarés
(`dyld_subcache_entry` v1 24 octets sans suffixe, ou actuel 56 octets
avec `fileSuffix` type `.1`, `.25.data`) suivis s'ils existent à côté.
Lectures bornées par `pread` : jamais les ~6 Go du cache Rosetta en RAM,
aucun code du cache exécuté. Sortie JSON + Markdown : archi, UUID, type,
plateforme, version d'OS, chemins triés de toutes les images, focus
(défaut : SkyLight, CoreGraphics, Metal, AppKit, Foundation,
WindowServer).

```sh
python3 dsc_inventory.py /chemin/dyld_shared_cache_x86_64 \
  --json dsc.json --md dsc.md
# ou intégré à l'inventaire d'arbre :
python3 inventory_x64.py /Volumes/Cryptex --dsc
```

Format vérifié contre deux sources (même ordre de champs, offsets
calculés par alignement C et testés) :

- Apple, dyld open source, `dyld_cache_format.h` :
  https://github.com/apple-oss-distributions/dyld/blob/main/include/mach-o/dyld_cache_format.h
- blacktop/ipsw, package Go `pkg/dyld`, type `CacheHeader` :
  https://pkg.go.dev/github.com/blacktop/ipsw/pkg/dyld

Tests (faux caches synthétiques : minimal, sous-cache suivi, v1 sans
suffixe, en-tête tronqué, mauvais magic) :

```sh
python3 -m unittest test_dsc_inventory -v
```

Limites : les sous-caches `.1`, `.2`… sont résolus par le `fileSuffix`
déclaré (à défaut `.N` supposé) et doivent être dans le même dossier ;
les caches AOT (`.aot`) et `.symbols` sont parsés comme des caches
ordinaires mais leur contenu propre (code traduit AOT, symboles locaux)
n'est pas interprété ; `imagesText` et `images` peuvent diverger
(images sans entrée texte ou l'inverse), la fusion se fait par chemin
exact ; les champs d'en-tête postérieurs à `tproMappingsCount`
(functionVariantInfo, prewarming, imageNames…) ne sont pas parsés.

## Usage local sur un Mac

Il faut un InstallAssistant macOS 27 récupéré depuis Apple (Noam ne l'a
pas encore : catalogue sucatalog ou `softwareupdate --fetch-full-installer`
sur un Mac compatible, selon ce qu'Apple expose). Ensuite :

```sh
# 1. Déplier le pkg et monter SharedSupport
pkgutil --expand-full InstallAssistant.pkg expanded
find expanded -iname 'SharedSupport.dmg'
hdiutil attach -readonly -nobrowse -mountpoint /tmp/shared \
  "$(find expanded -iname 'SharedSupport.dmg' | head -1)"

# 2. Regarder ce qu'il y a réellement avant de deviner les noms
find /tmp/shared -maxdepth 4 | head -100
find /tmp/shared \( -iname '*.zip' -o -iname '*.dmg' \)

# 3. Extraire l'asset MobileAsset et monter les cryptexes trouvés
#    (nom exact incertain selon la build : cryptex OS, Rosetta, app…)
mkdir -p assets
for z in $(find /tmp/shared -path '*com_apple_MobileAsset_MacSoftwareUpdate*' -iname '*.zip'); do
  unzip -q -o "$z" -d assets
done
find assets -iname '*cryptex*.dmg'
hdiutil attach -readonly -nobrowse -mountpoint /tmp/cryptex \
  "$(find assets -iname '*cryptex*.dmg' | head -1)"

# 4. Inventorier (ajouter chaque cryptex monté, et/ou un volume System)
python3 inventory_x64.py /tmp/shared /tmp/cryptex \
  --json inventory.json --md inventory.md
```

Sur un volume System déjà installé/monté, le shared cache Rosetta se
cherche typiquement sous `System/Library/dyld/dyld_shared_cache_x86_64*`
— à confirmer par l'inventaire plutôt qu'à supposer :

```sh
python3 inventory_x64.py /Volumes/System --hash
```

## Usage CI

`extract-frameworks.yml` est un brouillon GitHub Actions (runner macOS,
`workflow_dispatch` uniquement, aucun trigger push) : il résout
l'InstallAssistant depuis un catalogue sucatalog ou une URL directe
fournie en input, le télécharge depuis Apple sur le runner, monte
SharedSupport, extrait les assets MobileAsset, monte les cryptexes
trouvés (avec `find` de diagnostic qui listent ce qui existe réellement
avant d'échouer), lance l'inventaire et publie **uniquement le rapport**
en artifact. Pour l'activer : le placer dans `.github/workflows/` et
mettre `inventory_x64.py` dans le repo (localisé automatiquement).
