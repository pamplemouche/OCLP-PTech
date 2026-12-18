# Patches GT1 — recettes, jamais de binaire Apple

Chaque patch futur suit le même format, rempli seulement après
désassemblage vérifié du kext restauré par OCLP chez l'utilisateur :

```text
Cible        : com.apple.driver.AppleIntelHD4000Graphics (version OCLP)
Symptôme     : panique profil B, dernière ligne verbose, photo journal
Fonction     : symbole/adresse relative, preuve désassemblage
Motif        : octets cherchés (hex), unicité vérifiée dans le binaire
Remplacement : octets patchés, justification registre i915/PRM Gen7
Véhicule     : Kernel.Patch OpenCore ou plugin Lilu, réversible
Validation   : boot profil B, un changement, résultat journal
```

## Patches envisagés, par priorité (aucun offset inventé)

1. **VA/MFX neutralisé** — d'abord `Kernel.Block` (profils A/B/D).
   Patch seulement si VA matche malgré le blocage : forcer retour
   d'erreur propre dans l'init AppleIntelIVBVA.
2. **EU/topologie** — si panique B VA bloqué : localiser constantes
   16 EU / slices, tester 6 EU. Référence : i915 `intel_device_info`
   Gen7 GT1, PRM Gen7 vol. architecture EU.
3. **Fréquences/PM** — si hang changement fréquence : plafonner à
   1000 MHz, tables RPS. Référence i915 fréquences GT1 Celeron.
4. **Metal MTL** — seulement après B stable et échec D documenté.

## Squelette plugin Lilu (à écrire après localisation)

Un plugin type WhateverGreen ne se justifie que si Kernel.Patch ne
suffit pas (patch conditionnel au device-id réel 0x0156, hook de
fonction). Structure visée : détection IGPU 0x0156, patchs déclarés
dans un tableau motif/remplacement versionné par build macOS, journal
`-ptechgt1dbg`, désactivation `-ptechgt1off`. Aucun code tant que la
casse B n'est pas localisée sur la machine de Noam.
