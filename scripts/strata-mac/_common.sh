# Helper condiviso (non eseguibile) per scripts/strata-mac/
if [[ "$(uname -s)" != "Darwin" ]]; then
  echo "❌ Errore: questo script è riservato esclusivamente a macOS (Darwin)." >&2
  exit 1
fi

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "${SCRIPT_DIR}/../.." && pwd)"
STRATA_BIN="${HOME}/.local/bin/strata"
PLIST_LABEL="org.pindaroli.strata"
PLIST_PATH="${HOME}/Library/LaunchAgents/${PLIST_LABEL}.plist"
SOPS_STRATA="${REPO_ROOT}/secrets-sops/strata-secrets.enc.yaml"

load_strata_api_key() {
  if [[ -n "${STRATA_API_KEY:-}" ]]; then
    return 0
  fi
  if [[ -f "$SOPS_STRATA" ]] && command -v sops >/dev/null 2>&1; then
    STRATA_API_KEY=$(sops -d "$SOPS_STRATA" | awk '/STRATA_API_KEY:/ {print $2}' | tr -d '"' | tr -d "'")
    export STRATA_API_KEY
  fi
}

query_strata_status() {
  local url="$1"
  load_strata_api_key
  if [[ -n "${STRATA_API_KEY:-}" ]]; then
    curl -fsS --connect-timeout 3 --max-time 8 -H "Authorization: Bearer ${STRATA_API_KEY}" "${url}/v1/status" 2>/dev/null
  else
    curl -fsS --connect-timeout 3 --max-time 8 "${url}/v1/status" 2>/dev/null
  fi
}
