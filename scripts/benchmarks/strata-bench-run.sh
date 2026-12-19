#!/usr/bin/env bash
# Benchmark inferenza Strata (serving-smoke / standard-v1) su Mac Studio o PVE3 lxc-strata
set -euo pipefail

if [[ "$(uname -s)" != "Darwin" ]]; then
  echo "❌ Errore: questo script è riservato esclusivamente a macOS (Darwin)." >&2
  exit 1
fi

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "${SCRIPT_DIR}/../.." && pwd)"
STRATA_BIN="${HOME}/.local/bin/strata"
DOC_FILE="${SCRIPT_DIR}/docs/strata-bench-run.md"
REPORTS_BASE="${REPO_ROOT}/reports/strata-bench"
SOPS_STRATA="${REPO_ROOT}/secrets-sops/strata-secrets.enc.yaml"

show_doc() {
  cat "$DOC_FILE"
}

NODE=""
SUITE="serving-smoke"
CONCURRENCY="1"
REPEAT="1"
CONDITION="baseline"

while [[ $# -gt 0 ]]; do
  case "$1" in
    --doc) show_doc; exit 0 ;;
    -n|--node) NODE="$2"; shift 2 ;;
    -s|--suite) SUITE="$2"; shift 2 ;;
    -c|--concurrency) CONCURRENCY="$2"; shift 2 ;;
    -r|--repeat) REPEAT="$2"; shift 2 ;;
    --condition) CONDITION="$2"; shift 2 ;;
    -h|--help)
      echo "Uso: $(basename "$0") [--node mac-studio|lxc-strata] [--suite serving-smoke|standard-v1|...] [--concurrency N] [--repeat N] [--condition LABEL] [--doc]"
      exit 0
      ;;
    *) echo "Argomento sconosciuto: $1" >&2; exit 2 ;;
  esac
done

if [[ -z "$NODE" ]]; then
  echo "=== Strata Benchmark Runner ==="
  echo "  1) mac-studio (127.0.0.1:8080 - Metal)"
  echo "  2) lxc-strata (10.10.20.33:8080 - ROCm HIP via SSH)"
  echo "  D) Mostra documentazione (--doc)"
  read -r -p "Scelta [1]: " choice
  choice="${choice:-1}"
  case "$choice" in
    1) NODE="mac-studio" ;;
    2) NODE="lxc-strata" ;;
    [Dd]) show_doc; exit 0 ;;
    *) echo "❌ Scelta non valida." >&2; exit 1 ;;
  esac
  read -r -p "Suite [serving-smoke]: " in_suite
  SUITE="${in_suite:-serving-smoke}"
  read -r -p "Concurrency [1]: " in_conc
  CONCURRENCY="${in_conc:-1}"
fi

STRATA_API_KEY=$(sops -d "$SOPS_STRATA" | awk '/STRATA_API_KEY:/ {print $2}' | tr -d '"' | tr -d "'")
export STRATA_API_KEY

TS=$(date +"%Y%m%d-%H%M%S")
mkdir -p "$REPORTS_BASE"

if [[ "$NODE" == "mac-studio" ]]; then
  MODEL=$(curl -fsS -H "Authorization: Bearer ${STRATA_API_KEY}" http://127.0.0.1:8080/v1/status | jq -r '.model')
  CLEAN_MODEL=$(echo "$MODEL" | tr '[:upper:]' '[:lower:]' | sed -E 's/[^a-z0-9._-]+/-/g')
  OUT_DIR="${REPORTS_BASE}/report-mac-studio-${CLEAN_MODEL}-${SUITE}-${TS}"
  echo "🚀 Avvio strata bench run (${SUITE}) su Mac Studio (${MODEL})..."
  "$STRATA_BIN" bench run \
    --url "http://127.0.0.1:8080" \
    --suite "$SUITE" \
    --concurrency "$CONCURRENCY" \
    --repeat "$REPEAT" \
    --condition "$CONDITION" \
    --credential-env STRATA_API_KEY \
    --out "$OUT_DIR"
  echo ""
  echo "=== Report Riepilogo ==="
  "$STRATA_BIN" bench report "$OUT_DIR" || true
  echo "✅ Report salvato in: ${OUT_DIR}"

elif [[ "$NODE" == "lxc-strata" ]]; then
  MODEL=$(curl -fsS -H "Authorization: Bearer ${STRATA_API_KEY}" http://10.10.20.33:8080/v1/status | jq -r '.model')
  CLEAN_MODEL=$(echo "$MODEL" | tr '[:upper:]' '[:lower:]' | sed -E 's/[^a-z0-9._-]+/-/g')
  REMOTE_TMP="/tmp/strata-bench-${TS}"
  OUT_DIR="${REPORTS_BASE}/report-lxc-strata-${CLEAN_MODEL}-${SUITE}-${TS}"
  echo "🚀 Avvio strata bench run (${SUITE}) su PVE3 lxc-strata (${MODEL}) via SSH..."
  ssh -o BatchMode=yes root@10.10.20.33 "
    set -euo pipefail
    set -a && source /etc/strata/strata.env && set +a
    /root/.local/bin/strata bench run \
      --url http://127.0.0.1:8080 \
      --suite '${SUITE}' \
      --concurrency '${CONCURRENCY}' \
      --repeat '${REPEAT}' \
      --condition '${CONDITION}' \
      --credential-env STRATA_API_KEY \
      --out '${REMOTE_TMP}'
  "
  echo "📥 Raccolta report in ${OUT_DIR}..."
  scp -q -o BatchMode=yes -r "root@10.10.20.33:${REMOTE_TMP}" "$OUT_DIR"
  ssh -o BatchMode=yes root@10.10.20.33 "rm -rf '${REMOTE_TMP}'"
  echo ""
  echo "=== Report Riepilogo ==="
  "$STRATA_BIN" bench report "$OUT_DIR" || true
  echo "✅ Report salvato in: ${OUT_DIR}"
else
  echo "❌ Nodo non riconosciuto: ${NODE} (usa mac-studio o lxc-strata)" >&2
  exit 1
fi
