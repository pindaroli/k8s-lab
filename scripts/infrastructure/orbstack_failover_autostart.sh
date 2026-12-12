#!/usr/bin/env bash
set -euo pipefail

export PATH="/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin:/sbin:/usr/sbin"

FAILOVER_DIR="${HOME}/.homelab-failover"
MARKER_FILE="${FAILOVER_DIR}/.failover_active"
COMPOSE_FILE="${FAILOVER_DIR}/docker-compose.yaml"
ENV_FILE="${FAILOVER_DIR}/.env"

log() {
  printf '[%s] %s\n' "$(date '+%Y-%m-%d %H:%M:%S')" "$*"
}

if [ ! -f "${MARKER_FILE}" ]; then
  log "Marker ${MARKER_FILE} non presente: modalità off non attiva, nessuna azione."
  exit 0
fi

if [ ! -f "${COMPOSE_FILE}" ] || [ ! -f "${ENV_FILE}" ]; then
  log "ERRORE: file compose o .env mancanti in ${FAILOVER_DIR}."
  exit 1
fi

if ! orbctl status >/dev/null 2>&1; then
  log "Avvio motore OrbStack..."
  orbctl start
fi

wait_secs=60
until [ -S "${HOME}/.orbstack/run/docker.sock" ] && docker info >/dev/null 2>&1; do
  if [ "${wait_secs}" -le 0 ]; then
    log "ERRORE: timeout attesa daemon Docker su OrbStack."
    exit 1
  fi
  sleep 1
  wait_secs=$((wait_secs - 1))
done

log "Avvio stack Docker Compose di failover..."
docker compose --env-file "${ENV_FILE}" -f "${COMPOSE_FILE}" up -d --remove-orphans
log "Stack di failover avviato con successo."
