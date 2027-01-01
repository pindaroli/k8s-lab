#!/usr/bin/env bash
# Launcher interattivo per strata monitor verso Mac Studio o PVE3 CT 300 (via tunnel SSH)
set -euo pipefail
source "$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/_common.sh"

load_strata_api_key

choice=""
while [[ $# -gt 0 ]]; do
  case "$1" in
    -n|--node)
      choice="${2:-}"
      shift 2
      ;;
    1|mac-studio|mac-strata)
      choice="1"
      shift
      ;;
    2|lxc-strata|pve3-strata)
      choice="2"
      shift
      ;;
    -h|--help)
      echo "Uso: $(basename "$0") [--node mac-studio|lxc-strata]"
      exit 0
      ;;
    *)
      echo "❌ Argomento non riconosciuto: $1 (usa --node mac-studio|lxc-strata)" >&2
      exit 2
      ;;
  esac
done

case "$choice" in
  mac-studio|mac-strata) choice="1" ;;
  lxc-strata|pve3-strata) choice="2" ;;
esac

if [[ -z "$choice" ]]; then
  echo "Seleziona nodo da monitorare:"
  echo "  1) Mac Studio (127.0.0.1:8080)"
  echo "  2) PVE3 CT 300 lxc-strata (10.10.20.33:8080 via tunnel SSH :18080)"
  read -r -p "Scelta [1]: " choice
  choice="${choice:-1}"
fi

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
