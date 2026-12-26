#!/usr/bin/env bash
set -euo pipefail

NAMESPACE="ragflow-system"
CRONJOB_NAME="ragflow-snapshot-exporter"
VM101_SSH="${VM101_SSH:-olindo@10.10.20.10}"
DB_PATH="/opt/mcp-fleet/ragflow-ro/ragflow.db"
SIMULATE_NON_FULL=0

for arg in "$@"; do
  case "${arg}" in
    --simulate-non-full)
      SIMULATE_NON_FULL=1
      ;;
    -h|--help)
      echo "Uso: $0 [--simulate-non-full]"
      exit 0
      ;;
    *)
      echo "Argomento sconosciuto: ${arg}" >&2
      exit 1
      ;;
  esac
done

# Pre-check bloccante: modalità FULL richiesta
if [[ "${SIMULATE_NON_FULL}" -eq 1 ]]; then
  echo "ERRORE: il lab non è in modalità FULL. Attiva FULL prima di sincronizzare lo snapshot." >&2
  exit 2
fi

if ! READY_STATUS="$(kubectl get pod -n "${NAMESPACE}" ragflow-infinity-0 -o jsonpath='{.status.conditions[?(@.type=="Ready")].status}' 2>/dev/null)" || [[ "${READY_STATUS}" != "True" ]]; then
  echo "ERRORE: il lab non è in modalità FULL (ragflow-infinity-0 non Ready). Attiva FULL prima di sincronizzare lo snapshot." >&2
  exit 2
fi

JOB_NAME="ragflow-sync-$(date +%Y%m%d-%H%M%S)"
echo ">>> Avvio Job K8s ${JOB_NAME} da CronJob/${CRONJOB_NAME}..."
kubectl create job -n "${NAMESPACE}" --from="cronjob/${CRONJOB_NAME}" "${JOB_NAME}"

echo ">>> Attesa completamento Job ${JOB_NAME} (timeout 300s)..."
JOB_DONE=0
for _ in $(seq 1 150); do
  SUCCEEDED="$(kubectl get job -n "${NAMESPACE}" "${JOB_NAME}" -o jsonpath='{.status.succeeded}' 2>/dev/null || echo 0)"
  FAILED="$(kubectl get job -n "${NAMESPACE}" "${JOB_NAME}" -o jsonpath='{.status.failed}' 2>/dev/null || echo 0)"
  if [[ "${SUCCEEDED:-0}" -ge 1 ]]; then
    JOB_DONE=1
    echo ">>> Job ${JOB_NAME} completato con successo."
    break
  fi
  if [[ "${FAILED:-0}" -ge 1 ]]; then
    echo ">>> ERRORE: Job ${JOB_NAME} fallito. Log:" >&2
    kubectl logs -n "${NAMESPACE}" "job/${JOB_NAME}" --all-containers=true >&2 || true
    exit 1
  fi
  sleep 2
done
if [[ "${JOB_DONE}" -ne 1 ]]; then
  echo ">>> ERRORE: Timeout attesa Job ${JOB_NAME}. Log:" >&2
  kubectl logs -n "${NAMESPACE}" "job/${JOB_NAME}" --all-containers=true >&2 || true
  exit 1
fi

echo ">>> Log Job ${JOB_NAME}:"
kubectl logs -n "${NAMESPACE}" "job/${JOB_NAME}" --all-containers=true

echo ">>> Smoke-test snapshot su ${VM101_SSH}:${DB_PATH}..."
ssh -o BatchMode=yes "${VM101_SSH}" "ls -lh ${DB_PATH} && python3 -c \"
import sqlite3
c = sqlite3.connect('file:${DB_PATH}?mode=ro', uri=True)
print('PRAGMA integrity_check:', c.execute('PRAGMA integrity_check').fetchone()[0])
print('snapshot_meta:', dict(c.execute('SELECT key, value FROM snapshot_meta').fetchall()))
print('counts:', {
    'datasets': c.execute('SELECT count(*) FROM datasets').fetchone()[0],
    'documents': c.execute('SELECT count(*) FROM documents').fetchone()[0],
    'chunks': c.execute('SELECT count(*) FROM chunks').fetchone()[0],
})
\""
