#!/bin/bash
set -euo pipefail

PROFILE="${EXECUTOR_PROFILE:-ro}"
PROFILE_SECRETS_DIR="/run/profile-secrets"
RUNTIME_HOME="/home/executor-ro"

echo "========================================================"
echo "Starting Homelab Executor Container (profile=${PROFILE})"
echo "========================================================"

# 1. Prepare runtime home & SSH directory inside tmpfs
mkdir -p "${RUNTIME_HOME}/.ssh"
chown -R executor-ro:executor-ro "${RUNTIME_HOME}"
chmod 0700 "${RUNTIME_HOME}" "${RUNTIME_HOME}/.ssh"

# 2. Stage profile-scoped secrets from /run/profile-secrets (read-only bind mount)
if [ -d "${PROFILE_SECRETS_DIR}" ]; then
    echo "[INFO] Staging profile secrets from ${PROFILE_SECRETS_DIR}..."

    if [ -f "${PROFILE_SECRETS_DIR}/bearer_token" ]; then
        install -o executor-ro -g executor-ro -m 0400 "${PROFILE_SECRETS_DIR}/bearer_token" "${RUNTIME_HOME}/.executor_token"
        echo "  -> Installed bearer_token -> .executor_token (0400)"
    elif [ -f "${PROFILE_SECRETS_DIR}/executor_ro_token" ]; then
        install -o executor-ro -g executor-ro -m 0400 "${PROFILE_SECRETS_DIR}/executor_ro_token" "${RUNTIME_HOME}/.executor_token"
        echo "  -> Installed executor_ro_token -> .executor_token (0400)"
    fi

    if [ -f "${PROFILE_SECRETS_DIR}/id_ed25519" ]; then
        install -o executor-ro -g executor-ro -m 0600 "${PROFILE_SECRETS_DIR}/id_ed25519" "${RUNTIME_HOME}/.ssh/id_ed25519"
        echo "  -> Installed id_ed25519 (0600)"
    elif [ -f "${PROFILE_SECRETS_DIR}/diag_ro_id_ed25519" ]; then
        install -o executor-ro -g executor-ro -m 0600 "${PROFILE_SECRETS_DIR}/diag_ro_id_ed25519" "${RUNTIME_HOME}/.ssh/id_ed25519"
        echo "  -> Installed diag_ro_id_ed25519 -> id_ed25519 (0600)"
    fi

    if [ -f "${PROFILE_SECRETS_DIR}/known_hosts" ]; then
        install -o executor-ro -g executor-ro -m 0644 "${PROFILE_SECRETS_DIR}/known_hosts" "${RUNTIME_HOME}/.ssh/known_hosts"
        echo "  -> Installed pre-filtered known_hosts (0644)"
    fi

    if [ -f "${PROFILE_SECRETS_DIR}/ssh_config" ]; then
        install -o executor-ro -g executor-ro -m 0600 "${PROFILE_SECRETS_DIR}/ssh_config" "${RUNTIME_HOME}/.ssh/config"
        echo "  -> Installed custom profile ssh_config (0600)"
    fi

    if [ -f "${PROFILE_SECRETS_DIR}/vmauth_ro_token" ]; then
        install -o executor-ro -g executor-ro -m 0400 "${PROFILE_SECRETS_DIR}/vmauth_ro_token" "${RUNTIME_HOME}/.vmauth_ro_token"
        echo "  -> Installed vmauth_ro_token -> .vmauth_ro_token (0400)"
    fi
else
    echo "[WARN] Profile secrets directory ${PROFILE_SECRETS_DIR} does not exist. HTTP requests will fail closed (401)."
fi

# Fallback to baked hardened ssh_config_ro when profile does not supply one
if [ ! -f "${RUNTIME_HOME}/.ssh/config" ] && [ -f /etc/ssh/ssh_config_ro ]; then
    install -o executor-ro -g executor-ro -m 0600 /etc/ssh/ssh_config_ro "${RUNTIME_HOME}/.ssh/config"
    echo "  -> Installed default /etc/ssh/ssh_config_ro (0600)"
fi

if [ ! -f "${RUNTIME_HOME}/.ssh/known_hosts" ]; then
    touch "${RUNTIME_HOME}/.ssh/known_hosts"
    chown executor-ro:executor-ro "${RUNTIME_HOME}/.ssh/known_hosts"
    chmod 0644 "${RUNTIME_HOME}/.ssh/known_hosts"
fi

# 3. Drop privileges permanently and exec Uvicorn (PID 1 child under tini)
echo "[INFO] Exec FastMCP + FastAPI Uvicorn server as user executor-ro (profile=${PROFILE})..."
cd /app
exec gosu executor-ro uvicorn server.main:app --host 0.0.0.0 --port 8000 --timeout-graceful-shutdown 90
