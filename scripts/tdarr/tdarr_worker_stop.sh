#!/usr/bin/env bash
# Ferma il worker Tdarr sul Mac Studio e mette in pausa l'auto-start
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
mkdir -p "${HOME}/.local/state/tdarr-node"
touch "${HOME}/.local/state/tdarr-node/paused"
/usr/bin/python3 "${SCRIPT_DIR}/tdarr_watcher.py" --force-stop
echo "✅ Tdarr MacStudio-Node fermo e auto-start in pausa."
