#!/usr/bin/env bash
# Diagnostica read-only TrueNAS (via homelab-executor RO o --local)
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ROOT_DIR="$(cd "$SCRIPT_DIR/../.." && pwd)"
cd "$ROOT_DIR" || exit 1

DEFAULT_EXECUTOR_URL="https://executor-internal.pindaroli.org/api/run/truenas_sync_flood_diag"
EXECUTOR_URL="${EXECUTOR_URL:-$DEFAULT_EXECUTOR_URL}"
TOKEN_SOPS="$ROOT_DIR/secrets-sops/homelab-executor-tokens.enc.yaml"

usage() {
    cat <<EOF
Uso: $(basename "$0") [--local] [--help]

Esegue il sensore diagnostico stateless read-only TrueNAS (Schema v2).
  (default)  Chiama homelab-executor RO via TLS:
             ${EXECUTOR_URL}
             (override con env EXECUTOR_URL; token estratto da SOPS via stdin)
  --local    Esegue collect_truenas_diag.py localmente su questa workstation
             (utile per debug pre-push; supporta TRUENAS_SSH_TARGET=...)
  --help     Mostra questo messaggio
EOF
}

LOCAL_MODE=false
while [[ $# -gt 0 ]]; do
    case "$1" in
        --local)
            LOCAL_MODE=true
            shift
            ;;
        --help|-h)
            usage
            exit 0
            ;;
        *)
            echo "[ERROR] Opzione non riconosciuta: $1" >&2
            usage >&2
            exit 1
            ;;
    esac
done

if [[ "$LOCAL_MODE" == "true" ]]; then
    exec python3 "$SCRIPT_DIR/collect_truenas_diag.py" --stateless --no-notify
fi

if [[ ! -f "$TOKEN_SOPS" ]]; then
    echo "[ERROR] File SOPS non trovato: $TOKEN_SOPS (suggerimento: usa --local per debug locale)" >&2
    exit 1
fi

if ! TOKEN="$(sops -d --extract '["stringData"]["EXECUTOR_RO_TOKEN"]' "$TOKEN_SOPS" 2>/dev/null)" || [[ -z "$TOKEN" ]]; then
    echo "[ERROR] Impossibile decifrare EXECUTOR_RO_TOKEN da $TOKEN_SOPS (verifica chiave Age SOPS; oppure usa --local)." >&2
    exit 1
fi

if ! RESP="$(printf 'header = "Authorization: Bearer %s"\n' "$TOKEN" \
    | curl -fsS --max-time 75 -X POST -H "Content-Type: application/json" -d '{}' -K - "$EXECUTOR_URL")"; then
    echo "[ERROR] Chiamata a ${EXECUTOR_URL} fallita (verifica raggiungibilità mcp-host/TLS; oppure usa --local)." >&2
    exit 1
fi
unset TOKEN

printf '%s' "$RESP" | python3 -c '
import json, sys
try:
    payload = json.load(sys.stdin)
except json.JSONDecodeError as exc:
    print(f"[ERROR] Risposta non-JSON da homelab-executor: {exc}", file=sys.stderr)
    raise SystemExit(1)

if payload.get("status") != "success" or payload.get("returncode") != 0:
    status = payload.get("status")
    rc = payload.get("returncode")
    err = payload.get("stderr") or payload.get("stdout") or "unknown error"
    print(f"[ERROR] Sensore fallito (status={status}, rc={rc}): {err}", file=sys.stderr)
    raise SystemExit(1)

stdout = payload.get("stdout", "")
if not stdout:
    print("[ERROR] Output stdout vuoto dal sensore", file=sys.stderr)
    raise SystemExit(1)
print(stdout, end="" if stdout.endswith("\n") else "\n")
'
