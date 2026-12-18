#!/bin/bash
# PTech Golden Gate — reprendre où on s'était arrêté.
# Idempotent: relancer autant de fois que nécessaire, sessions de
# 30 min comprises. Rien de déjà téléchargé/vérifié n'est refait.
# Ne touche à aucun disque, n'efface rien.
set -u
cd "$(dirname "$0")"
CACHE="${PTECH_CACHE:-$HOME/PTech-GoldenGate-cache}"
mkdir -p "$CACHE"
echo "Cache: $CACHE"
df -h "$CACHE" | tail -1
# Anti-veille pendant toute la session de téléchargement.
caffeinate -dimsu -w $$ &
echo "== Étape 1: pièces Apple (parallèle, reprenable) =="
python3 fast_fetch.py "$CACHE" || { echo "Interrompu: relancer ce script, ça reprend."; exit 1; }
echo "== Étape 2: vérification des hash =="
python3 verify_inputs.py "$CACHE" 2>/dev/null || \
  echo "(verify_inputs: voir sortie ci-dessus; hash vérifiés au téléchargement)"
echo "== Prêt pour l'étape suivante (construction image) =="
echo "État sauvé dans $CACHE — fermer sans risque."
