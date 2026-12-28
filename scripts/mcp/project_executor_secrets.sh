#!/usr/bin/env bash
# Proiezione segreti SOPS profilo homelab-executor su mcp-host
# @requires: darwin
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "${SCRIPT_DIR}/../.." && pwd)"
TARGET_HOST="${MCP_HOST_SSH:-olindo@10.10.20.10}"
PROFILE="ro"
MODE="check"

usage() {
    cat <<EOF
Uso: $(basename "$0") [--profile ro] [--check | --apply]

Decifra i segreti SOPS del profilo indicato e verifica (--check, default) o
popola atomicamente (--apply) /opt/mcp-fleet/secrets/executor-<profilo>/ su mcp-host.
EOF
}

while [[ $# -gt 0 ]]; do
    case "$1" in
        --profile)
            PROFILE="${2:-}"
            shift 2
            ;;
        --check)
            MODE="check"
            shift
            ;;
        --apply)
            MODE="apply"
            shift
            ;;
        --help|-h)
            usage
            exit 0
            ;;
        *)
            echo "[ERROR] Argomento sconosciuto: $1" >&2
            usage >&2
            exit 1
            ;;
    esac
done

if [[ "$PROFILE" != "ro" ]]; then
    echo "[ERROR] Profilo non supportato al momento: '${PROFILE}' (supportato: ro)" >&2
    exit 1
fi

REMOTE_DIR="/opt/mcp-fleet/secrets/executor-${PROFILE}"
TOKEN_SOPS="${REPO_ROOT}/secrets-sops/homelab-executor-tokens.enc.yaml"
SSH_SOPS="${REPO_ROOT}/secrets-sops/truenas-diag-ro.enc.yaml"
VMAUTH_SOPS="${REPO_ROOT}/secrets-sops/pve-fw-monitoring-ro.enc.yaml"
LOCAL_KNOWN_HOSTS="${HOME}/.ssh/known_hosts"
TRUENAS_IP="10.10.20.50"

for req_file in "$TOKEN_SOPS" "$SSH_SOPS" "$VMAUTH_SOPS"; do
    if [[ ! -f "$req_file" ]]; then
        echo "[ERROR] File SOPS mancante: $req_file" >&2
        exit 1
    fi
done

TMPDIR_LOCAL="$(mktemp -d)"
trap 'rm -rf "$TMPDIR_LOCAL"' EXIT
chmod 0700 "$TMPDIR_LOCAL"

# 1. Estrai i segreti del profilo ro in tmpdir locale (permessi 0400/0600)
sops -d --extract '["stringData"]["EXECUTOR_RO_TOKEN"]' "$TOKEN_SOPS" > "$TMPDIR_LOCAL/bearer_token"
chmod 0400 "$TMPDIR_LOCAL/bearer_token"
if [[ ! -s "$TMPDIR_LOCAL/bearer_token" ]]; then
    echo "[ERROR] EXECUTOR_RO_TOKEN vuoto in $TOKEN_SOPS" >&2
    exit 1
fi

sops -d --extract '["stringData"]["vmauth_ro_bearer_token"]' "$VMAUTH_SOPS" > "$TMPDIR_LOCAL/vmauth_ro_token"
chmod 0400 "$TMPDIR_LOCAL/vmauth_ro_token"
if [[ ! -s "$TMPDIR_LOCAL/vmauth_ro_token" ]]; then
    echo "[ERROR] vmauth_ro_bearer_token vuoto in $VMAUTH_SOPS" >&2
    exit 1
fi

sops -d --extract '["stringData"]["DIAG_RO_SSH_PRIVATE_KEY"]' "$SSH_SOPS" > "$TMPDIR_LOCAL/id_ed25519"
chmod 0600 "$TMPDIR_LOCAL/id_ed25519"
if ! grep -q "BEGIN .*PRIVATE KEY" "$TMPDIR_LOCAL/id_ed25519"; then
    echo "[ERROR] DIAG_RO_SSH_PRIVATE_KEY non valida in $SSH_SOPS" >&2
    exit 1
fi

# 2. Costruisci known_hosts filtrato al solo 10.10.20.50 (sorgente primaria: Mac ~/.ssh/known_hosts)
if [[ -f "$LOCAL_KNOWN_HOSTS" ]]; then
    grep -E "(^|,)${TRUENAS_IP}([ ,]|$)" "$LOCAL_KNOWN_HOSTS" > "$TMPDIR_LOCAL/known_hosts" || true
fi
if [[ ! -s "$TMPDIR_LOCAL/known_hosts" ]]; then
    echo "[ERROR] Nessuna entry known_hosts trovata per ${TRUENAS_IP} in ${LOCAL_KNOWN_HOSTS}" >&2
    exit 1
fi
chmod 0644 "$TMPDIR_LOCAL/known_hosts"

sha_local() {
    shasum -a 256 "$1" | awk '{print $1}'
}

EXP_TOKEN_SHA="$(sha_local "$TMPDIR_LOCAL/bearer_token")"
EXP_VMAUTH_SHA="$(sha_local "$TMPDIR_LOCAL/vmauth_ro_token")"
EXP_KEY_SHA="$(sha_local "$TMPDIR_LOCAL/id_ed25519")"
EXP_KH_SHA="$(sha_local "$TMPDIR_LOCAL/known_hosts")"

if [[ "$MODE" == "apply" ]]; then
    echo ">>> Proiezione atomica segreti profilo '${PROFILE}' su ${TARGET_HOST}:${REMOTE_DIR}..."
    ssh -o BatchMode=yes "$TARGET_HOST" "install -d -m 0700 '${REMOTE_DIR}'"

    for fname in bearer_token vmauth_ro_token id_ed25519 known_hosts; do
        case "$fname" in
            bearer_token)    mode="0400" ;;
            vmauth_ro_token) mode="0400" ;;
            id_ed25519)      mode="0600" ;;
            known_hosts)     mode="0644" ;;
        esac
        tmp_remote="${REMOTE_DIR}/.${fname}.tmp.$$"
        ssh -o BatchMode=yes "$TARGET_HOST" \
            "umask 077 && cat > '${tmp_remote}' && chmod ${mode} '${tmp_remote}' && mv -f '${tmp_remote}' '${REMOTE_DIR}/${fname}'" \
            < "$TMPDIR_LOCAL/${fname}"
    done
    echo ">>> Proiezione completata."
fi

# 3. Verifica integrità, permessi e assenza drift/file orfani su mcp-host
REMOTE_CHECK="$(ssh -o BatchMode=yes "$TARGET_HOST" "REMOTE_DIR='${REMOTE_DIR}' EXP_TOKEN_SHA='${EXP_TOKEN_SHA}' EXP_VMAUTH_SHA='${EXP_VMAUTH_SHA}' EXP_KEY_SHA='${EXP_KEY_SHA}' EXP_KH_SHA='${EXP_KH_SHA}' python3 - <<'PY'
import hashlib, json, os, stat

remote_dir = os.environ['REMOTE_DIR']
expected = {
    'bearer_token': (os.environ['EXP_TOKEN_SHA'], 0o400),
    'vmauth_ro_token': (os.environ['EXP_VMAUTH_SHA'], 0o400),
    'id_ed25519': (os.environ['EXP_KEY_SHA'], 0o600),
    'known_hosts': (os.environ['EXP_KH_SHA'], 0o644),
}
drift = []
if not os.path.isdir(remote_dir):
    print(json.dumps({'ok': False, 'drift': ['missing_dir'], 'dir': remote_dir}))
    raise SystemExit(0)

dir_mode = stat.S_IMODE(os.stat(remote_dir).st_mode)
if dir_mode != 0o700:
    drift.append(f'dir_mode:{oct(dir_mode)}')

present = set(os.listdir(remote_dir))
extra = sorted(present - set(expected.keys()))
if extra:
    drift.append(f'extra_files:{extra}')

for fname, (exp_sha, exp_mode) in expected.items():
    p = os.path.join(remote_dir, fname)
    if not os.path.isfile(p):
        drift.append(f'missing:{fname}')
        continue
    actual_mode = stat.S_IMODE(os.stat(p).st_mode)
    if actual_mode != exp_mode:
        drift.append(f'mode:{fname}:{oct(actual_mode)}!={oct(exp_mode)}')
    actual_sha = hashlib.sha256(open(p, 'rb').read()).hexdigest()
    if actual_sha != exp_sha:
        drift.append(f'sha256:{fname}')

print(json.dumps({'ok': len(drift) == 0, 'drift': drift, 'dir': remote_dir, 'files': sorted(expected.keys())}))
PY")"

echo "$REMOTE_CHECK"
echo "$REMOTE_CHECK" | python3 -c "import json,sys; d=json.load(sys.stdin); sys.exit(0 if d.get('ok') else 1)"
