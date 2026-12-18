# Checklist test — PC Celeron 1000M de Noam

Sessions courtes, un changement à la fois, résultat dans `journal.md`.

## Avant tout

- [ ] EFI de secours bootable gardée intacte, jamais écrasée par un test.
- [ ] Photo BIOS : DVMT/stolen memory, mode graphique, Secure Boot.
- [ ] Résolution native de la dalle notée, sorties HDMI/VGA listées.
- [ ] macOS cible du test noté (Ventura/Sequoia d'abord).

## Test 1 — injecteur v1 (existant)

- [ ] Générer EFI avec PTech EFI Creator, profil Celeron, platform 0x01660003.
- [ ] Boot verbose, photo du dernier écran si blocage.
- [ ] Résolution obtenue, rétroéclairage, À propos de ce Mac > Graphismes.
- [ ] `ioreg` : device-id vu, ig-platform-id vu, framebuffer chargé ou non.

## Test 2 — variantes platform-id

- [ ] `0x01660004` si dalle 1600x900+, sinon rester 03.
- [ ] stolenmem/fbmem ajustés selon BIOS, un seul changement par boot.
- [ ] HDMI externe branché à froid puis à chaud, résultat noté.

## Test 3 — root patches OCLP HD 4000

- [ ] SIP abaissé, root patches Ivy Bridge appliqués, reboot.
- [ ] Panique ou bureau, accélération ressentie, transparence menu.
- [ ] Logs : `log show` erreurs AppleIntelHD4000, photo si panique.

## Règles

- Jamais deux changements dans le même boot.
- Échec = photo + dernière ligne verbose, pas de retest à l'aveugle.
- Retour arrière toujours possible via l'EFI de secours.
