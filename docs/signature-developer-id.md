# Signature Developer ID + notarisation OCLP-PTech

Objectif : plus d'alerte « logiciel malveillant », ouverture normale sans mot
de passe admin. Aucun secret ne doit passer par le chat ni par le repo :
uniquement les secrets GitHub du dépôt.

## 1. Créer le certificat Developer ID Application

Sur un Mac, avec le compte Developer payant :

1. Ouvrir **Trousseaux d'accès** (Keychain Access).
2. Menu **Trousseaux d'accès > Assistant de certification > Demander un
   certificat à une autorité de certification**.
3. E-mail du compte Developer, nom, **Enregistrée sur le disque**, générer.
   On obtient un fichier `.certSigningRequest`.
4. Aller sur developer.apple.com > **Certificates, Identifiers & Profiles >
   Certificates > +**.
5. Choisir **Developer ID Application** (pas Apple Development, pas
   Mac App Distribution). Si Apple demande un profil, choisir le profil
   Developer ID par défaut.
6. Envoyer le `.certSigningRequest`, télécharger le certificat `.cer`.
7. Double-cliquer le `.cer` : il s'installe dans le trousseau **session**
   avec sa clé privée.

Vérifier dans Trousseaux d'accès, catégorie **Mes certificats** :
`Developer ID Application: Ton Nom (TEAMID)`. Le code entre parenthèses est
le **Team ID**.

## 2. Exporter en .p12

1. Dans **Mes certificats**, clic droit sur le certificat Developer ID
   Application > **Exporter**.
2. Format **Échange d'informations personnelles (.p12)**.
3. Choisir un mot de passe d'export fort, le noter : ce sera le secret
   `DEVELOPER_ID_CERT_PASSWORD`.
4. Enregistrer, par exemple `developer-id.p12` sur le bureau.

Ne jamais envoyer ce fichier à qui que ce soit, ni le commiter.

## 3. Encoder en base64

Dans Terminal, dans le dossier du fichier :

```bash
base64 -i developer-id.p12 | pbcopy
```

Le base64 est dans le presse-papiers, prêt à coller dans GitHub.
Supprimer ensuite le `.p12` du disque ou le ranger dans un coffre.

## 4. Mot de passe spécifique à l'app

1. Aller sur appleid.apple.com, se connecter.
2. **Connexion et sécurité > Mots de passe spécifiques aux apps > +**.
3. Nom : `OCLP-PTech notarisation`. Copier le mot de passe généré
   (format `xxxx-xxxx-xxxx-xxxx`) : secret `APPLE_APP_SPECIFIC_PASSWORD`.
   Ce n'est pas le mot de passe du compte Apple.

## 5. Secrets GitHub

Repo GitHub > **Settings > Secrets and variables > Actions >
New repository secret**, créer les cinq :

| Secret | Valeur |
|---|---|
| `DEVELOPER_ID_CERT_P12_BASE64` | le base64 collé depuis le presse-papiers |
| `DEVELOPER_ID_CERT_PASSWORD` | mot de passe d'export du .p12 |
| `APPLE_ID` | e-mail du compte Developer |
| `APPLE_TEAM_ID` | code 10 caractères entre parenthèses du certificat |
| `APPLE_APP_SPECIFIC_PASSWORD` | mot de passe spécifique à l'app |

## 6. Ce que fait le workflow

- Secrets présents : import du certificat dans un trousseau temporaire du
  runner, signature Hardened Runtime + timestamp + entitlements
  PyInstaller/wxPython, notarisation `notarytool --wait`, staple de l'app,
  DMG signé, notarisé et stapled. Ouverture normale chez l'utilisateur.
- Secrets absents : fallback signature ad-hoc, avertissement dans le log,
  Gatekeeper demandera clic droit > Ouvrir. Le build ne casse pas.
- Le `.pkg` reste non signé : le signer exigerait un second certificat
  **Developer ID Installer**. Le DMG notarisé est la voie principale,
  comme Dortania.

## Dépannage

- `Aucune identité Developer ID Application` : mauvais type de certificat
  exporté, refaire l'étape 1 avec Developer ID Application.
- Notarisation rejetée : le log `notarytool` donne l'ID de soumission,
  récupérer le détail avec
  `xcrun notarytool log <id> --apple-id ... --team-id ... --password ...`.
- Certificat expiré (5 ans) : refaire les étapes 1 à 5.
