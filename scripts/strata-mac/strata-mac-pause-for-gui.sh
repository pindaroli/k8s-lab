#!/usr/bin/env bash
# Sospende servizio launchd Strata su Mac per liberare porta :8080 e aprire Strata.app GUI
set -euo pipefail
source "$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/_common.sh"

NO_GUI=false
for arg in "$@"; do
  case "$arg" in
    --no-gui) NO_GUI=true ;;
  esac
done

echo "🔍 Verifica raggiungibilità failover PVE3 CT 300 (10.10.20.33:8080)..."
if query_strata_status "http://10.10.20.33:8080" >/dev/null; then
  echo "✅ CT 300 (lxc-strata) ONLINE: LiteLLM devierà automaticamente su Order 2."
else
  echo "⚠️  AVVISO: CT 300 (10.10.20.33:8080) NON raggiungibile (possibile lab_mode_off o lxc-steam attivo)."
  echo "   Fermando Strata su Mac, l'inferenza locale non avrà nodi di failover attivi."
fi

uid="$(id -u)"
if launchctl print "gui/${uid}/${PLIST_LABEL}" >/dev/null 2>&1; then
  echo "🛑 Arresto launchd ${PLIST_LABEL}..."
  launchctl bootout "gui/${uid}/${PLIST_LABEL}" || true
  for _ in $(seq 1 20); do
    if ! lsof -i :8080 >/dev/null 2>&1; then
      break
    fi
    sleep 1
  done
  echo "✅ Servizio launchd arrestato e porta :8080 liberata."
else
  echo "ℹ️  Servizio ${PLIST_LABEL} già fermo."
fi

if [[ "$NO_GUI" == "false" && -d "/Applications/Strata.app" ]]; then
  read -r -p "Vuoi avviare /Applications/Strata.app? [y/N]: " ans
  if [[ "$ans" =~ ^[Yy]$ ]]; then
    open -a "/Applications/Strata.app"
    echo "🚀 Strata.app avviata. Usa strata-mac-resume.sh quando hai finito."
  fi
fi
