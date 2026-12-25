#!/usr/bin/env bash
# Avvia il worker Tdarr sul Mac Studio e riabilita l'auto-start
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
rm -f "${HOME}/.local/state/tdarr-node/paused"
exec /usr/bin/python3 "${SCRIPT_DIR}/tdarr_watcher.py" --force-start
