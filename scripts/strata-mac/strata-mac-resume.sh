#!/usr/bin/env bash
# Ripristina servizio launchd Strata su Mac Studio e verifica readiness + 1-token smoke test
set -euo pipefail
source "$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/_common.sh"

if lsof -i :8080 >/dev/null 2>&1; then
  echo "❌ Porta :8080 già occupata su Mac (probabile Strata.app GUI ancora aperta):"
  lsof -i :8080
  echo "   Chiudi Strata.app prima di eseguire resume."
  exit 1
fi

uid="$(id -u)"
if [[ ! -f "$PLIST_PATH" ]]; then
  echo "❌ Plist non trovato: ${PLIST_PATH}. Esegui ansible/playbooks/infrastructure/configure_strata_fleet.yml"
  exit 1
fi

echo "🚀 Avvio servizio launchd ${PLIST_LABEL}..."
launchctl bootstrap "gui/${uid}" "$PLIST_PATH"

echo "⏳ Attesa readiness http://127.0.0.1:8080/v1/status..."
ready=false
for _ in $(seq 1 30); do
  if st=$(query_strata_status "http://127.0.0.1:8080"); then
    echo "✅ Status OK: $(echo "$st" | jq -c '{model, loaded, vision: .vision.available}')"
    ready=true
    break
  fi
  sleep 2
done

if [[ "$ready" != "true" ]]; then
  echo "❌ Timeout attesa readiness Strata su :8080"
  exit 1
fi

echo "🧪 Smoke test 1-token su /v1/chat/completions..."
load_strata_api_key
model=$(query_strata_status "http://127.0.0.1:8080" | jq -r '.model')
resp=$(curl -fsS --max-time 60 \
  -H "Content-Type: application/json" \
  -H "Authorization: Bearer ${STRATA_API_KEY}" \
  -d "{\"model\":\"${model}\",\"messages\":[{\"role\":\"user\",\"content\":\"Hi\"}],\"max_tokens\":1}" \
  "http://127.0.0.1:8080/v1/chat/completions")
echo "✅ Smoke test OK: $(echo "$resp" | jq -c '.usage')"
