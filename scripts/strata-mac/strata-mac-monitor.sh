#!/usr/bin/env bash
# Launcher interattivo per strata monitor verso Mac Studio o PVE3 CT 300 (via tunnel SSH)
set -euo pipefail
source "$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/_common.sh"

load_strata_api_key

echo "Seleziona nodo da monitorare:"
echo "  1) Mac Studio (127.0.0.1:8080)"
echo "  2) PVE3 CT 300 lxc-strata (10.10.20.33:8080 via tunnel SSH :18080)"
read -r -p "Scelta [1]: " choice
choice="${choice:-1}"

if [[ "$choice" == "1" ]]; then
  exec "$STRATA_BIN" monitor --connection mac-strata
elif [[ "$choice" == "2" ]]; then
  ssh -f -N -L 18080:127.0.0.1:8080 -o ExitOnForwardFailure=yes root@10.10.20.33
  tunnel_pid=$(pgrep -f "18080:127.0.0.1:8080.*10.10.20.33" | head -n1 || true)
  cleanup() {
    [[ -n "${tunnel_pid:-}" ]] && kill "$tunnel_pid" 2>/dev/null || true
  }
  trap cleanup EXIT
  "$STRATA_BIN" monitor --connection pve3-strata
else
  echo "❌ Scelta non valida."
  exit 1
fi
