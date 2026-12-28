#!/bin/bash
set -euo pipefail

# ==============================================================================
# Script: update_homelab_executor.sh
# Purpose: Safe rollout of homelab-executor container on mcp-host (VM 101)
# Security Constraint: Executable EXCLUSIVELY from Mac Studio CLI
# ==============================================================================

# 1. Guardrail di Contesto
if [[ -f /.dockerenv ]] || [[ -f /run/.containerenv ]]; then
    echo "[FATAL] update_homelab_executor.sh cannot be executed inside a container!"
    echo "This operation must be executed exclusively from Mac Studio CLI."
    exit 1
fi

FORCE=false
while [[ $# -gt 0 ]]; do
    case "$1" in
        --force|-f)
            FORCE=true
            shift
            ;;
        *)
            echo "Unknown argument: $1"
            echo "Usage: $0 [--force]"
            exit 1
            ;;
    esac
done

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
MCP_HOST="10.10.20.10"
MCP_USER="olindo"
REMOTE_MCP_DIR="/opt/mcp-fleet"

echo "========================================================"
echo "🚀 Starting Homelab Executor Rollout"
echo "   Target Host: ${MCP_HOST}"
echo "   Compose Dir: ${REMOTE_MCP_DIR}"
echo "========================================================"

# 2. Synchronize declarative Compose and Dynamic routing
echo "[INFO] Syncing docker-compose.yaml and dynamic.yaml to mcp-host..."
scp -o BatchMode=yes "${REPO_ROOT}/docker/mcp/docker-compose.yaml" "${MCP_USER}@${MCP_HOST}:${REMOTE_MCP_DIR}/docker-compose.yaml"
scp -o BatchMode=yes "${REPO_ROOT}/docker/mcp/dynamic.yaml" "${MCP_USER}@${MCP_HOST}:${REMOTE_MCP_DIR}/dynamic.yaml"

# 3. Pre-flight Drain Check via /health (.active_jobs == 0)
RUNNING_CONTAINER=$(ssh -o BatchMode=yes "${MCP_USER}@${MCP_HOST}" "docker ps -q -f name=^homelab-executor$")

if [[ -n "$RUNNING_CONTAINER" ]] && [[ "$FORCE" != "true" ]]; then
    echo "[INFO] homelab-executor is currently active. Polling /health for active_jobs == 0..."
    DRAIN_TIMEOUT=180
    START_TIME=$(date +%s)

    while true; do
        HEALTH_POLL=$(ssh -o BatchMode=yes "${MCP_USER}@${MCP_HOST}" "docker exec homelab-executor curl -fs --max-time 3 http://127.0.0.1:8000/health 2>/dev/null" || true)

        if [[ -z "$HEALTH_POLL" ]]; then
            echo "[WARN] Unable to reach /health inside homelab-executor; proceeding after wait check..."
            break
        fi

        ACTIVE_JOBS=$(echo "$HEALTH_POLL" | jq -r '.active_jobs // 0' 2>/dev/null || echo "0")

        if [[ "$ACTIVE_JOBS" == "0" ]]; then
            echo "[INFO] No active jobs running (active_jobs=0). Proceeding with rollout."
            break
        fi

        CURRENT_TIME=$(date +%s)
        ELAPSED=$(( CURRENT_TIME - START_TIME ))

        if [[ $ELAPSED -ge $DRAIN_TIMEOUT ]]; then
            echo "[ERROR] Drain timeout ($DRAIN_TIMEOUT s) reached. active_jobs=${ACTIVE_JOBS}."
            echo "Aborting rollout. Use --force to proceed regardless."
            exit 1
        fi

        echo "[INFO] active_jobs=${ACTIVE_JOBS} (${ELAPSED}/${DRAIN_TIMEOUT} s elapsed). Waiting..."
        sleep 5
    done
elif [[ "$FORCE" == "true" ]]; then
    echo "[WARN] --force flag enabled. Skipping pre-flight drain check."
fi

# 4. Pull Container Image (pinned digest or tag in docker-compose.yaml)
echo "[INFO] Pulling homelab-executor image on mcp-host..."
ssh -o BatchMode=yes "${MCP_USER}@${MCP_HOST}" "cd ${REMOTE_MCP_DIR} && docker compose pull homelab-executor"

# 5. Rollout with nohup
echo "[INFO] Launching decoupled rollout with nohup..."
ssh -o BatchMode=yes "${MCP_USER}@${MCP_HOST}" "cd ${REMOTE_MCP_DIR} && nohup docker compose up -d homelab-executor > /tmp/homelab-executor-rollout.log 2>&1 &"

# 6. Readiness and Health Verification
echo "[INFO] Waiting for service to become healthy..."
READY=false
for i in {1..30}; do
    HEALTH_RESP=$(curl -fs --max-time 3 "http://${MCP_HOST}:8100/executor/health" 2>/dev/null || true)

    if [[ -z "$HEALTH_RESP" ]]; then
        # Fallback check directly via docker exec in case Traefik is reloading
        HEALTH_RESP=$(ssh -o BatchMode=yes "${MCP_USER}@${MCP_HOST}" "docker exec homelab-executor curl -fs http://127.0.0.1:8000/health 2>/dev/null" || true)
    fi

    if [[ -n "$HEALTH_RESP" ]] && echo "$HEALTH_RESP" | jq -e '.status == "healthy" and .profile != null' >/dev/null 2>&1; then
        VERSION=$(echo "$HEALTH_RESP" | jq -r '.version // "unknown"')
        PROFILE=$(echo "$HEALTH_RESP" | jq -r '.profile // "unknown"')
        echo "========================================================"
        echo "✅ Homelab Executor successfully updated and healthy!"
        echo "   Version: ${VERSION}"
        echo "   Profile: ${PROFILE}"
        echo "   HTTP Health: http://${MCP_HOST}:8100/executor/health"
        echo "========================================================"
        READY=true
        break
    fi

    echo "  -> Waiting for readiness (attempt ${i}/30)..."
    sleep 3
done

if [[ "$READY" != "true" ]]; then
    echo "[ERROR] Health check failed after 90 seconds. Dumping container logs:"
    ssh -o BatchMode=yes "${MCP_USER}@${MCP_HOST}" "docker logs --tail 40 homelab-executor"
    exit 1
fi
