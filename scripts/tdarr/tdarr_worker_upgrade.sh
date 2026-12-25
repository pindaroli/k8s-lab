#!/usr/bin/env bash
# Aggiorna Tdarr_Node sul Mac Studio alla versione del server K8s
set -euo pipefail

export PATH="/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin:/sbin:/usr/sbin:${PATH:-}"

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
SERVER_STATUS_URL="http://tdarr-api.pindaroli.org:8266/api/v2/status"
NODE_DIR="${HOME}/Applications/tdarr-node"
STATE_DIR="${HOME}/.local/state/tdarr-node"
VERSION_FILE="${STATE_DIR}/installed_version"
NODE_LOG="${HOME}/Library/Logs/tdarr-node.log"
PATCH_JS_NAME="patch_axios_errors.js"

TARGET_VER=""
FORCE=0

while [[ $# -gt 0 ]]; do
    case "$1" in
        --force)
            FORCE=1
            shift
            ;;
        -h|--help)
            echo "Uso: $(basename "$0") [versione_target] [--force]"
            exit 0
            ;;
        -*)
            echo "❌ Opzione sconosciuta: $1" >&2
            exit 1
            ;;
        *)
            if [[ -n "${TARGET_VER}" ]]; then
                echo "❌ Argomento inatteso: $1 (versione già impostata a ${TARGET_VER})" >&2
                exit 1
            fi
            TARGET_VER="$1"
            shift
            ;;
    esac
done

if [[ -z "${TARGET_VER}" ]]; then
    echo "🔎 Rilevamento versione server da ${SERVER_STATUS_URL}..."
    STATUS_JSON="$(curl -fsS --max-time 10 "${SERVER_STATUS_URL}")" || {
        echo "❌ Impossibile interrogare ${SERVER_STATUS_URL}" >&2
        exit 1
    }
    TARGET_VER="$(printf '%s' "${STATUS_JSON}" | /usr/bin/python3 -c 'import json, sys; data = json.load(sys.stdin); print(data.get("version", ""))')"
    if [[ -z "${TARGET_VER}" ]]; then
        echo "❌ Campo 'version' mancante nella risposta di ${SERVER_STATUS_URL}" >&2
        exit 1
    fi
fi

echo "🎯 Versione target: ${TARGET_VER}"

mkdir -p "${STATE_DIR}"
INSTALLED_VER=""
if [[ -f "${VERSION_FILE}" ]]; then
    INSTALLED_VER="$(tr -d '[:space:]' < "${VERSION_FILE}")"
fi

if [[ "${FORCE}" -eq 0 && "${INSTALLED_VER}" == "${TARGET_VER}" ]]; then
    echo "✅ Tdarr_Node già aggiornato a ${TARGET_VER} (usa --force per reinstallare)."
    exit 0
fi

ZIP_URL="https://storage.tdarr.io/versions/${TARGET_VER}/darwin_arm64/Tdarr_Node.zip"
echo "🔎 Verifica disponibilità pacchetto: ${ZIP_URL}"
if ! curl -fsI --max-time 15 "${ZIP_URL}" >/dev/null; then
    echo "❌ Pacchetto non disponibile (HTTP != 200): ${ZIP_URL}" >&2
    exit 1
fi

mkdir -p "${HOME}/Applications"
TMP_ROOT="$(mktemp -d "${HOME}/Applications/.tdarr-upgrade.XXXXXX")"
STAGE_DIR=""
cleanup() {
    if [[ -n "${TMP_ROOT}" && -d "${TMP_ROOT}" ]]; then
        rm -rf "${TMP_ROOT}"
    fi
}
trap cleanup EXIT

ZIP_PATH="${TMP_ROOT}/Tdarr_Node.zip"
UNPACK_DIR="${TMP_ROOT}/unpack"
mkdir -p "${UNPACK_DIR}"

echo "⬇️  Download Tdarr_Node ${TARGET_VER}..."
curl -fSL --retry 3 --retry-delay 2 -o "${ZIP_PATH}" "${ZIP_URL}"

echo "📦 Estrazione archivio..."
unzip -q "${ZIP_PATH}" -d "${UNPACK_DIR}"

if [[ -f "${UNPACK_DIR}/Tdarr_Node" ]]; then
    STAGE_DIR="${UNPACK_DIR}"
else
    CANDIDATE="$(find "${UNPACK_DIR}" -mindepth 2 -maxdepth 2 -type f -name "Tdarr_Node" | head -n 1 || true)"
    if [[ -z "${CANDIDATE}" ]]; then
        echo "❌ Binario Tdarr_Node non trovato dentro lo zip." >&2
        exit 1
    fi
    STAGE_DIR="$(dirname "${CANDIDATE}")"
fi

chmod +x "${STAGE_DIR}/Tdarr_Node"
if [[ -f "${STAGE_DIR}/Tdarr_Node_Tray" ]]; then
    chmod +x "${STAGE_DIR}/Tdarr_Node_Tray"
fi
xattr -dr com.apple.quarantine "${STAGE_DIR}" 2>/dev/null || true

if [[ ! -x "${STAGE_DIR}/Tdarr_Node" ]]; then
    echo "❌ Verifica eseguibilità fallita per ${STAGE_DIR}/Tdarr_Node" >&2
    exit 1
fi

if [[ -f "${NODE_DIR}/${PATCH_JS_NAME}" ]]; then
    echo "📎 Preservazione ${PATCH_JS_NAME}..."
    cp -p "${NODE_DIR}/${PATCH_JS_NAME}" "${STAGE_DIR}/${PATCH_JS_NAME}"
else
    echo "⚠️  ${PATCH_JS_NAME} non trovato in ${NODE_DIR}; proseguo senza copiarlo."
fi

# Registra posizione log attuale per verificare solo nuove righe post-avvio
LOG_INODE_BEFORE=""
LOG_SIZE_BEFORE=0
if [[ -f "${NODE_LOG}" ]]; then
    LOG_INODE_BEFORE="$(stat -f '%i' "${NODE_LOG}")"
    LOG_SIZE_BEFORE="$(stat -f '%z' "${NODE_LOG}")"
fi

echo "🛑 Arresto worker attuale..."
"${SCRIPT_DIR}/tdarr_worker_stop.sh"

TS="$(date +%Y%m%d-%H%M%S)"
BACKUP_DIR="${HOME}/Applications/tdarr-node.bak-${TS}"

echo "🔁 Swap atomico: ${NODE_DIR} -> ${BACKUP_DIR}"
if [[ -d "${NODE_DIR}" ]]; then
    mv "${NODE_DIR}" "${BACKUP_DIR}"
fi
mv "${STAGE_DIR}" "${NODE_DIR}"
STAGE_DIR=""

rollback() {
    echo "⏪ Rollback automatico verso ${BACKUP_DIR}..." >&2
    "${SCRIPT_DIR}/tdarr_worker_stop.sh" || true
    if [[ -d "${BACKUP_DIR}" ]]; then
        rm -rf "${NODE_DIR}"
        mv "${BACKUP_DIR}" "${NODE_DIR}"
        "${SCRIPT_DIR}/tdarr_worker_start.sh" || true
    fi
    exit 1
}

echo "🚀 Avvio nuovo Tdarr_Node ${TARGET_VER}..."
if ! "${SCRIPT_DIR}/tdarr_worker_start.sh"; then
    echo "❌ Avvio del nuovo Tdarr_Node fallito." >&2
    rollback
fi

MATCH_PATTERN="Node version ${TARGET_VER} matches Server version ${TARGET_VER}"
echo "⏳ Attesa conferma connessione nei nuovi log (${MATCH_PATTERN})..."

WAIT_SECONDS=60
ELAPSED=0
MATCHED=0

read_new_log_lines() {
    /usr/bin/python3 - "${NODE_LOG}" "${LOG_INODE_BEFORE}" "${LOG_SIZE_BEFORE}" <<'PY'
import os, sys

path, old_ino, old_size_s = sys.argv[1], sys.argv[2], sys.argv[3]
old_size = int(old_size_s)
if not os.path.isfile(path):
    sys.exit(0)
st = os.stat(path)
cur_ino = str(st.st_ino)
offset = 0
if old_ino and cur_ino == old_ino and st.st_size >= old_size:
    offset = old_size
with open(path, "rb") as f:
    f.seek(offset)
    sys.stdout.buffer.write(f.read())
PY
}

while [[ "${ELAPSED}" -lt "${WAIT_SECONDS}" ]]; do
    if ! pgrep -x "Tdarr_Node" >/dev/null 2>&1; then
        echo "❌ Processo Tdarr_Node non attivo durante l'attesa di connessione." >&2
        echo "--- Nuovi log ---" >&2
        read_new_log_lines | tail -n 30 >&2 || true
        rollback
    fi

    if read_new_log_lines | grep -Fq "${MATCH_PATTERN}"; then
        MATCHED=1
        break
    fi

    sleep 2
    ELAPSED=$((ELAPSED + 2))
done

if [[ "${MATCHED}" -ne 1 ]]; then
    echo "❌ Timeout (${WAIT_SECONDS}s) in attesa di '${MATCH_PATTERN}' nei nuovi log." >&2
    echo "--- Nuovi log ---" >&2
    read_new_log_lines | tail -n 30 >&2 || true
    rollback
fi

printf '%s\n' "${TARGET_VER}" > "${VERSION_FILE}"
echo "✅ Upgrade completato: Tdarr_Node ${TARGET_VER} connesso al server."
echo "💾 Backup precedente conservato in: ${BACKUP_DIR}"
