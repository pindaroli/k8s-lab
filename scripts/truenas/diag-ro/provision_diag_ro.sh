#!/usr/bin/env bash
# Verifica/provisioning identità diag-ro TrueNAS (default --check)
# @requires: darwin
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ROOT_DIR="$(cd "$SCRIPT_DIR/../../.." && pwd)"
cd "$ROOT_DIR" || exit 1

if [[ $# -eq 0 ]]; then
    exec python3 "$SCRIPT_DIR/provision_diag_ro.py" --check
fi
exec python3 "$SCRIPT_DIR/provision_diag_ro.py" "$@"
