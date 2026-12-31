#!/usr/bin/env bash
set -euo pipefail

NAMESPACE="ragflow-system"
CRONJOB_NAME="ragflow-snapshot-exporter"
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

echo ">>> Smoke-test snapshot PostgreSQL ragflow_ro su postgres-main-10..."
PRIMARY_POD="$(kubectl get cluster postgres-main -n cnpg-system -o jsonpath='{.status.currentPrimary}')"
kubectl exec -n cnpg-system -c postgres "${PRIMARY_POD}" -- psql -U postgres -d ragflow_ro \
  -c "SELECT key, value FROM snapshot_meta ORDER BY key;" \
  -c "SELECT 'datasets' AS tbl, count(*) FROM datasets UNION ALL SELECT 'documents', count(*) FROM documents UNION ALL SELECT 'chunks', count(*) FROM chunks;"
