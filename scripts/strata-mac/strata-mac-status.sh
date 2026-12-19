#!/usr/bin/env bash
# Stato flotta Strata Mac Studio (launchd), CT 300 (lxc-strata) e LiteLLM
set -euo pipefail
source "$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/_common.sh"

echo "=== Strata Mac Studio (launchd) ==="
if launchctl print "gui/$(id -u)/${PLIST_LABEL}" >/dev/null 2>&1; then
  pid=$(launchctl list | awk -v lbl="${PLIST_LABEL}" '$3==lbl {print $1}')
  echo "  launchd: LOADED (PID: ${pid})"
else
  echo "  launchd: NOT LOADED"
fi

if mac_st=$(query_strata_status "http://127.0.0.1:8080"); then
  echo "$mac_st" | jq -r '"  Mac API: READY | model=\(.model) | loaded=\(.loaded) | vision=\(.vision.available) | ctx=\(.context.native)"'
else
  echo "  Mac API: UNREACHABLE (http://127.0.0.1:8080)"
fi

echo ""
echo "=== Strata PVE3 CT 300 (lxc-strata) ==="
if ct_st=$(query_strata_status "http://10.10.20.33:8080"); then
  echo "$ct_st" | jq -r '"  CT 300 API: READY | model=\(.model) | loaded=\(.loaded) | vision=\(.vision.available) | ctx=\(.context.native)"'
else
  echo "  CT 300 API: UNREACHABLE (http://10.10.20.33:8080 - probabile lab_mode_off o lxc-steam attivo)"
fi

echo ""
echo "=== LiteLLM Gateway (10.10.20.50:4000) ==="
if curl -fsS --connect-timeout 2 --max-time 5 "http://10.10.20.50:4000/health/liveliness" >/dev/null 2>&1; then
  echo "  LiteLLM TrueNAS: ALIVE"
elif curl -fsS --connect-timeout 2 --max-time 5 "http://127.0.0.1:4000/health/liveliness" >/dev/null 2>&1; then
  echo "  LiteLLM OrbStack: ALIVE"
else
  echo "  LiteLLM: UNREACHABLE"
fi
