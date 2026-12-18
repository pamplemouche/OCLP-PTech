#!/bin/bash
# PTech netinst Golden Gate — a lancer depuis le Terminal du
# recovery Tahoe boote via OpenCore sur la cle netinst.
# Reprise exacte entre sessions: relancer ce script, rien de deja
# telecharge/construit n'est refait. Aucun disque efface sans
# taper EFFACER <identifiant> dans l'orchestrateur.
set -u
cd "$(dirname "$0")"

WORKDIR="${PTECH_WORKDIR:-}"
CACHE="${PTECH_CACHE:-}"
ARGS=()
while [ $# -gt 0 ]; do
  case "$1" in
    --workdir) WORKDIR="$2"; shift 2 ;;
    --cache) CACHE="$2"; shift 2 ;;
    *) ARGS+=("$1"); shift ;;
  esac
done

if [ -z "$WORKDIR" ]; then
  echo "Workspace sur disque requis (jamais le RAM disk recovery)."
  echo "Volumes montes:"
  ls /Volumes 2>/dev/null || true
  printf "Chemin workspace [/Volumes/PTech/PTech-GoldenGate-work]: "
  read -r WORKDIR
  WORKDIR="${WORKDIR:-/Volumes/PTech/PTech-GoldenGate-work}"
fi
mkdir -p "$WORKDIR" || { echo "Workspace inaccessible: $WORKDIR"; exit 1; }

# Anti-veille si l'outil existe dans le recovery.
if command -v caffeinate >/dev/null 2>&1; then
  caffeinate -dimsu -w $$ &
fi

if ! command -v python3 >/dev/null 2>&1; then
  echo "python3 absent du recovery Tahoe: inventaire a remonter,"
  echo "orchestrateur bloque honnetement, aucun contournement invente."
  exit 1
fi

# ${ARGS[@]+...}: compatible bash 3.2 du recovery, tableau vide + set -u.
if [ -n "$CACHE" ]; then
  exec python3 netinst.py run --workdir "$WORKDIR" --cache "$CACHE" ${ARGS[@]+"${ARGS[@]}"}
else
  exec python3 netinst.py run --workdir "$WORKDIR" ${ARGS[@]+"${ARGS[@]}"}
fi
