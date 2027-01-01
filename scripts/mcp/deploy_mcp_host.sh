#!/usr/bin/env bash
set -euo pipefail

# Deploy idempotente dello stack MCP & Homelab Executor su VM 101 (mcp-host)
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "${SCRIPT_DIR}/../.." && pwd)"
TARGET_HOST="${MCP_HOST_SSH:-olindo@10.10.20.10}"
TARGET_DIR="/opt/mcp-fleet"

echo ">>> Sincronizzazione docker-compose.yaml, dynamic.yaml e bifrost/config.json su ${TARGET_HOST}:${TARGET_DIR}..."
rsync -av \
  "${REPO_ROOT}/docker/mcp/docker-compose.yaml" \
  "${REPO_ROOT}/docker/mcp/dynamic.yaml" \
  "${TARGET_HOST}:${TARGET_DIR}/"
rsync -av \
  "${REPO_ROOT}/docker/mcp/bifrost/config.json" \
  "${TARGET_HOST}:${TARGET_DIR}/bifrost/config.json"

echo ">>> Pull immagini GHCR e avvio stack mcp-fleet su ${TARGET_HOST}..."
ssh -o BatchMode=yes "${TARGET_HOST}" "cd ${TARGET_DIR} && docker compose pull && docker compose up -d --remove-orphans"

echo ">>> Stato container su ${TARGET_HOST}:"
ssh -o BatchMode=yes "${TARGET_HOST}" "cd ${TARGET_DIR} && docker compose ps"
