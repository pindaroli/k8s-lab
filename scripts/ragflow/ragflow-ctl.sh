#!/usr/bin/env bash
# Controllo on-demand RAGFlow K8s (up/down/status/sync).
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ROOT_DIR="$(cd "$SCRIPT_DIR/../.." && pwd)"
cd "$ROOT_DIR" || exit 1

export KUBECONFIG="${KUBECONFIG:-$HOME/.kube/config}"

NAMESPACE="ragflow-system"
CRONJOB_NAME="ragflow-snapshot-exporter"
CNPG_NS="cnpg-system"
CNPG_CLUSTER="postgres-main"
RAGFLOW_URL="https://ragflow-internal.pindaroli.org"
HEALTH_URL="${RAGFLOW_URL}/v1/system/healthz"
AUTO_SHUTDOWN_IDLE_SECONDS=7200

get_primary_pod() {
  kubectl get cluster "${CNPG_CLUSTER}" -n "${CNPG_NS}" -o jsonpath='{.status.currentPrimary}'
}

get_replicas() {
  local kind="$1"
  local name="$2"
  kubectl get "${kind}" "${name}" -n "${NAMESPACE}" -o jsonpath='{.spec.replicas}' 2>/dev/null || echo "0"
}

get_ready_replicas() {
  local kind="$1"
  local name="$2"
  local val
  val="$(kubectl get "${kind}" "${name}" -n "${NAMESPACE}" -o jsonpath='{.status.readyReplicas}' 2>/dev/null || echo "")"
  echo "${val:-0}"
}

get_cronjob_suspend() {
  kubectl get cronjob "${CRONJOB_NAME}" -n "${NAMESPACE}" -o jsonpath='{.spec.suspend}' 2>/dev/null || echo "unknown"
}

check_full_mode_ready() {
  local ready unsched
  ready="$(kubectl get node talos-pve2 -o jsonpath='{.status.conditions[?(@.type=="Ready")].status}' 2>/dev/null || echo "False")"
  unsched="$(kubectl get node talos-pve2 -o jsonpath='{.spec.unschedulable}' 2>/dev/null || echo "false")"
  if [[ "${ready}" != "True" || "${unsched}" == "true" ]]; then
    echo "ERRORE: talos-pve2 non è Ready e schedulabile (Ready=${ready}, unschedulable=${unsched})." >&2
    echo "        Il PV locale pv-ragflow-infinity è vincolato a talos-pve2. Attiva prima modalità FULL." >&2
    exit 2
  fi
  local full_nodes
  full_nodes="$(kubectl get nodes -l tier=full --no-headers 2>/dev/null | awk '$2 == "Ready" {c++} END {print c+0}')"
  if [[ "${full_nodes}" -lt 1 ]]; then
    echo "ERRORE: nessun nodo tier=full Ready e schedulabile trovato." >&2
    exit 2
  fi
}

wait_active_exporter_jobs() {
  local timeout="${1:-180}"
  local elapsed=0
  while true; do
    local active
    active="$(kubectl get jobs -n "${NAMESPACE}" -l app.kubernetes.io/component=snapshot-exporter \
      -o jsonpath='{range .items[?(@.status.active>0)]}{.metadata.name}{"\n"}{end}' 2>/dev/null | sed '/^$/d' || true)"
    if [[ -z "${active}" ]]; then
      return 0
    fi
    if [[ "${elapsed}" -ge "${timeout}" ]]; then
      echo "ERRORE: timeout (${timeout}s) in attesa dei Job exporter attivi: ${active}" >&2
      return 1
    fi
    echo ">>> Attesa completamento Job exporter attivo: $(echo "${active}" | tr '\n' ' ')"
    sleep 3
    elapsed=$((elapsed + 3))
  done
}

run_exporter_job() {
  local job_prefix="$1"
  local only_if_dirty="$2"
  local auto_shutdown_idle="$3"
  local fail_if_busy="$4"
  local job_name="${job_prefix}-$(date +%Y%m%d-%H%M%S)"

  echo ">>> Avvio Job K8s ${job_name} (ONLY_IF_DIRTY=${only_if_dirty}, AUTO_SHUTDOWN_IDLE=${auto_shutdown_idle}, FAIL_IF_BUSY=${fail_if_busy})..."
  kubectl create job -n "${NAMESPACE}" --from="cronjob/${CRONJOB_NAME}" "${job_name}" --dry-run=client -o yaml \
    | kubectl set env --local -f - -o yaml \
        SKIP_IF_DOWN=false \
        ONLY_IF_DIRTY="${only_if_dirty}" \
        AUTO_SHUTDOWN_IDLE="${auto_shutdown_idle}" \
        FAIL_IF_BUSY="${fail_if_busy}" \
    | kubectl create -f -

  echo ">>> Attesa completamento Job ${job_name} (timeout 300s)..."
  local done_ok=0
  for _ in $(seq 1 150); do
    local succeeded failed
    succeeded="$(kubectl get job -n "${NAMESPACE}" "${job_name}" -o jsonpath='{.status.succeeded}' 2>/dev/null || echo 0)"
    failed="$(kubectl get job -n "${NAMESPACE}" "${job_name}" -o jsonpath='{.status.failed}' 2>/dev/null || echo 0)"
    if [[ "${succeeded:-0}" -ge 1 ]]; then
      done_ok=1
      break
    fi
    if [[ "${failed:-0}" -ge 1 ]]; then
      echo ">>> ERRORE: Job ${job_name} fallito. Log:" >&2
      kubectl logs -n "${NAMESPACE}" "job/${job_name}" --all-containers=true >&2 || true
      local exit_code
      exit_code="$(kubectl get pods -n "${NAMESPACE}" -l "job-name=${job_name}" \
        -o jsonpath='{.items[0].status.containerStatuses[0].state.terminated.exitCode}' 2>/dev/null || echo 1)"
      if [[ "${exit_code}" == "3" ]]; then
        return 3
      fi
      return 1
    fi
    sleep 2
  done

  if [[ "${done_ok}" -ne 1 ]]; then
    echo ">>> ERRORE: Timeout attesa Job ${job_name}. Log:" >&2
    kubectl logs -n "${NAMESPACE}" "job/${job_name}" --all-containers=true >&2 || true
    return 1
  fi

  echo ">>> Log Job ${job_name}:"
  kubectl logs -n "${NAMESPACE}" "job/${job_name}" --all-containers=true
  return 0
}

smoke_test_ragflow_ro() {
  local primary_pod
  primary_pod="$(get_primary_pod)"
  echo ">>> Smoke-test snapshot PostgreSQL ragflow_ro su ${primary_pod}..."
  kubectl exec -n "${CNPG_NS}" -c postgres "${primary_pod}" -- psql -U postgres -d ragflow_ro \
    -c "SELECT key, value FROM snapshot_meta ORDER BY key;" \
    -c "SELECT 'datasets' AS tbl, count(*) FROM datasets UNION ALL SELECT 'documents', count(*) FROM documents UNION ALL SELECT 'chunks', count(*) FROM chunks;"
}

check_quiescence() {
  local primary_pod
  primary_pod="$(get_primary_pod)"
  local counts
  counts="$(kubectl exec -n "${CNPG_NS}" -c postgres "${primary_pod}" -- psql -U postgres -d rag_flow -t -A -F '|' -c "
    SELECT
      (SELECT count(*) FROM document WHERE status = '1' AND run IN ('1', '5')),
      (SELECT count(*) FROM task t JOIN document d ON d.id = t.doc_id
        WHERE d.status = '1' AND d.run IN ('1', '5') AND t.progress >= 0 AND t.progress < 1),
      (SELECT count(*) FROM document WHERE status = '1' AND run = '0'),
      (SELECT count(*) FROM document WHERE status = '1' AND run = '4');
  ")"
  local doc_run task_run unstart failed
  IFS='|' read -r doc_run task_run unstart failed <<< "${counts}"
  echo "${doc_run:-0}|${task_run:-0}|${unstart:-0}|${failed:-0}"
}

cmd_up() {
  local open_browser=0
  for arg in "$@"; do
    case "${arg}" in
      --open) open_browser=1 ;;
      -h|--help) echo "Uso: $0 up [--open]"; exit 0 ;;
      *) echo "Argomento sconosciuto per up: ${arg}" >&2; exit 1 ;;
    esac
  done

  check_full_mode_ready
  local t_start
  t_start="$(date +%s)"

  echo ">>> [1/4] Avvio statefulsets ragflow-redis e ragflow-infinity..."
  kubectl scale statefulset/ragflow-redis statefulset/ragflow-infinity -n "${NAMESPACE}" --replicas=1
  kubectl rollout status statefulset/ragflow-redis -n "${NAMESPACE}" --timeout=180s
  kubectl rollout status statefulset/ragflow-infinity -n "${NAMESPACE}" --timeout=180s

  echo ">>> [2/4] Avvio deployment ragflow..."
  kubectl scale deployment/ragflow -n "${NAMESPACE}" --replicas=1
  kubectl rollout status deployment/ragflow -n "${NAMESPACE}" --timeout=240s

  echo ">>> [3/4] Verifica endpoint API reale (${HEALTH_URL})..."
  local api_ok=0
  for _ in $(seq 1 30); do
    local code
    code="$(curl -sk -o /dev/null -w '%{http_code}' --max-time 5 "${HEALTH_URL}" 2>/dev/null || echo "000")"
    if [[ "${code}" == "200" ]]; then
      api_ok=1
      break
    fi
    sleep 2
  done
  if [[ "${api_ok}" -ne 1 ]]; then
    echo "ERRORE: endpoint ${HEALTH_URL} non ha risposto HTTP 200 entro 60s." >&2
    exit 1
  fi

  echo ">>> [4/4] Riattivazione CronJob/${CRONJOB_NAME} (suspend: false)..."
  kubectl patch cronjob "${CRONJOB_NAME}" -n "${NAMESPACE}" -p '{"spec":{"suspend":false}}'

  local elapsed=$(( $(date +%s) - t_start ))
  echo ""
  echo "✅ RAGFlow pronto in ${elapsed}s!"
  echo "   URL: ${RAGFLOW_URL}"
  echo "   Nota: auto-sync ogni 15m e auto-shutdown attivo dopo 2h di inattività."
  if [[ "${open_browser}" -eq 1 && "$(uname -s)" == "Darwin" ]]; then
    open "${RAGFLOW_URL}"
  fi
}

cmd_down() {
  local force=0
  local no_sync=0
  for arg in "$@"; do
    case "${arg}" in
      --force) force=1 ;;
      --no-sync) no_sync=1 ;;
      -h|--help) echo "Uso: $0 down [--force] [--no-sync]"; exit 0 ;;
      *) echo "Argomento sconosciuto per down: ${arg}" >&2; exit 1 ;;
    esac
  done

  echo ">>> [1/5] Sospensione immediata CronJob/${CRONJOB_NAME} (anti-race)..."
  kubectl patch cronjob "${CRONJOB_NAME}" -n "${NAMESPACE}" -p '{"spec":{"suspend":true}}' >/dev/null
  wait_active_exporter_jobs 180

  local r_rag r_inf r_red
  r_rag="$(get_replicas deployment ragflow)"
  r_inf="$(get_replicas statefulset ragflow-infinity)"
  r_red="$(get_replicas statefulset ragflow-redis)"
  if [[ "${r_rag}" -eq 0 && "${r_inf}" -eq 0 && "${r_red}" -eq 0 ]]; then
    echo "✅ RAGFlow è già spento (0/0/0, CronJob sospeso)."
    return 0
  fi

  echo ">>> [2/5] Verifica quiescenza parsing su rag_flow..."
  local q_line doc_run task_run unstart failed
  q_line="$(check_quiescence)"
  IFS='|' read -r doc_run task_run unstart failed <<< "${q_line}"
  if [[ "${doc_run}" -gt 0 || "${task_run}" -gt 0 ]]; then
    echo "⚠️  Parsing attivo rilevato (document=${doc_run}, task=${task_run}):" >&2
    local primary_pod
    primary_pod="$(get_primary_pod)"
    kubectl exec -n "${CNPG_NS}" -c postgres "${primary_pod}" -- psql -U postgres -d rag_flow \
      -c "SELECT id, name, run, progress FROM document WHERE status = '1' AND run IN ('1', '5') ORDER BY update_time DESC LIMIT 10;" >&2 || true
    if [[ "${force}" -ne 1 ]]; then
      kubectl patch cronjob "${CRONJOB_NAME}" -n "${NAMESPACE}" -p '{"spec":{"suspend":false}}' >/dev/null || true
      echo "ERRORE: spegnimento annullato per proteggere il parsing attivo (usa --force per ignorare)." >&2
      exit 3
    fi
    echo ">>> --force specificato: procedo nonostante il parsing attivo."
  fi
  if [[ "${unstart}" -gt 0 ]]; then
    echo "⚠️  Avviso UX: ${unstart} documento/i caricato/i ma non ancora parsato/i (run=0)."
  fi
  if [[ "${failed}" -gt 0 ]]; then
    echo "⚠️  Avviso UX: ${failed} documento/i con parsing fallito (run=4)."
  fi

  if [[ "${no_sync}" -ne 1 ]]; then
    echo ">>> [3/5] Sync finale garantito (dirty-check abilitato)..."
    local sync_rc=0
    run_exporter_job "ragflow-down-sync" "true" "0" "true" || sync_rc=$?
    if [[ "${sync_rc}" -ne 0 ]]; then
      if [[ "${force}" -ne 1 ]]; then
        kubectl patch cronjob "${CRONJOB_NAME}" -n "${NAMESPACE}" -p '{"spec":{"suspend":false}}' >/dev/null || true
        echo "ERRORE: sync finale fallito (exit=${sync_rc}); spegnimento interrotto (usa --force per ignorare)." >&2
        exit "${sync_rc}"
      fi
      echo ">>> --force specificato: procedo nonostante il fallimento del sync."
    fi
  else
    echo ">>> [3/5] Sync finale saltato (--no-sync)."
  fi

  echo ">>> [4/5] Arresto deployment/ragflow e attesa terminazione pod..."
  kubectl scale deployment/ragflow -n "${NAMESPACE}" --replicas=0
  kubectl wait --for=delete pod -n "${NAMESPACE}" -l app.kubernetes.io/component=ragflow --timeout=90s 2>/dev/null || true

  echo ">>> [5/5] Arresto statefulsets ragflow-infinity e ragflow-redis..."
  kubectl scale statefulset/ragflow-infinity statefulset/ragflow-redis -n "${NAMESPACE}" --replicas=0
  kubectl wait --for=delete pod -n "${NAMESPACE}" -l app.kubernetes.io/component=infinity --timeout=120s 2>/dev/null || true
  kubectl wait --for=delete pod -n "${NAMESPACE}" -l app.kubernetes.io/component=redis --timeout=60s 2>/dev/null || true

  echo "✅ RAGFlow spento in sicurezza (0/0/0, CronJob sospeso)."
}

cmd_sync() {
  local simulate_non_full=0
  for arg in "$@"; do
    case "${arg}" in
      --simulate-non-full) simulate_non_full=1 ;;
      -h|--help) echo "Uso: $0 sync [--simulate-non-full]"; exit 0 ;;
      *) echo "Argomento sconosciuto per sync: ${arg}" >&2; exit 1 ;;
    esac
  done

  if [[ "${simulate_non_full}" -eq 1 ]]; then
    echo "ERRORE: il lab non è in modalità FULL. Attiva FULL prima di sincronizzare lo snapshot." >&2
    exit 2
  fi

  local ready_status
  if ! ready_status="$(kubectl get pod -n "${NAMESPACE}" ragflow-infinity-0 -o jsonpath='{.status.conditions[?(@.type=="Ready")].status}' 2>/dev/null)" || [[ "${ready_status}" != "True" ]]; then
    echo "ERRORE: il lab non è in modalità FULL oppure RAGFlow è spento (ragflow-infinity-0 non Ready)." >&2
    exit 2
  fi

  run_exporter_job "ragflow-sync" "false" "0" "true"
  smoke_test_ragflow_ro
}

cmd_status() {
  local r_rag rr_rag r_inf rr_inf r_red rr_red suspend pod_start
  r_rag="$(get_replicas deployment ragflow)"
  rr_rag="$(get_ready_replicas deployment ragflow)"
  r_inf="$(get_replicas statefulset ragflow-infinity)"
  rr_inf="$(get_ready_replicas statefulset ragflow-infinity)"
  r_red="$(get_replicas statefulset ragflow-redis)"
  rr_red="$(get_ready_replicas statefulset ragflow-redis)"
  suspend="$(get_cronjob_suspend)"
  pod_start="$(kubectl get pods -n "${NAMESPACE}" -l app.kubernetes.io/component=ragflow -o jsonpath='{.items[0].status.startTime}' 2>/dev/null || echo "")"

  echo "=========================================="
  echo "  RAGFlow On-Demand Status (${NAMESPACE})"
  echo "=========================================="
  printf "  %-18s : %s/%s (Ready/Spec)\n" "deploy/ragflow" "${rr_rag}" "${r_rag}"
  printf "  %-18s : %s/%s (Ready/Spec)\n" "sts/infinity" "${rr_inf}" "${r_inf}"
  printf "  %-18s : %s/%s (Ready/Spec)\n" "sts/redis" "${rr_red}" "${r_red}"
  printf "  %-18s : suspend=%s\n" "cronjob/exporter" "${suspend}"
  if [[ -n "${pod_start}" ]]; then
    printf "  %-18s : %s\n" "ragflow pod start" "${pod_start}"
  else
    printf "  %-18s : (spento)\n" "ragflow pod start"
  fi

  local primary_pod
  primary_pod="$(get_primary_pod 2>/dev/null || echo "")"
  if [[ -n "${primary_pod}" ]]; then
    local q_line doc_run task_run unstart failed
    q_line="$(check_quiescence 2>/dev/null || echo "0|0|0|0")"
    IFS='|' read -r doc_run task_run unstart failed <<< "${q_line}"
    printf "  %-18s : doc=%s, task=%s\n" "active parsing" "${doc_run}" "${task_run}"
    printf "  %-18s : unstart(run=0)=%s, failed(run=4)=%s\n" "doc warnings" "${unstart}" "${failed}"

    local meta_line last_gen src_epoch
    meta_line="$(kubectl exec -n "${CNPG_NS}" -c postgres "${primary_pod}" -- psql -U postgres -d ragflow_ro -t -A -c \
      "SELECT COALESCE((SELECT value FROM snapshot_meta WHERE key='generated_at'), 'N/A') || '|' || COALESCE((SELECT value FROM snapshot_meta WHERE key='chunk_count'), '0');" 2>/dev/null || echo "N/A|0")"
    local gen_at chunk_cnt
    IFS='|' read -r gen_at chunk_cnt <<< "${meta_line}"
    printf "  %-18s : %s (%s chunks)\n" "ragflow_ro snap" "${gen_at}" "${chunk_cnt}"

    src_epoch="$(kubectl exec -n "${CNPG_NS}" -c postgres "${primary_pod}" -- psql -U postgres -d rag_flow -t -A -c \
      "SELECT GREATEST(
         COALESCE((SELECT max(update_time) FROM knowledgebase), 0),
         COALESCE((SELECT max(update_time) FROM document), 0),
         COALESCE((SELECT max(update_time) FROM task), 0),
         COALESCE((SELECT max(update_time) FROM file), 0),
         COALESCE((SELECT max(update_time) FROM conversation), 0)
       ) / 1000;" 2>/dev/null || echo "0")"
    if [[ -n "${pod_start}" && "${r_rag}" -gt 0 ]]; then
      local now_s pod_s eff_s rem_s
      now_s="$(date +%s)"
      pod_s="$(python3 -c "import datetime,sys; print(int(datetime.datetime.fromisoformat(sys.argv[1].replace('Z','+00:00')).timestamp()))" "${pod_start}" 2>/dev/null || echo "${now_s}")"
      eff_s="${src_epoch:-0}"
      if [[ "${pod_s}" -gt "${eff_s}" ]]; then eff_s="${pod_s}"; fi
      rem_s=$(( AUTO_SHUTDOWN_IDLE_SECONDS - (now_s - eff_s) ))
      if [[ "${rem_s}" -lt 0 ]]; then rem_s=0; fi
      printf "  %-18s : ~%dm %ds\n" "auto-shutdown in" "$((rem_s / 60))" "$((rem_s % 60))"
    fi

    # Calcolo stato dirty/in-sync rispetto a ragflow_ro
    local ro_fp
    ro_fp="$(kubectl exec -n "${CNPG_NS}" -c postgres "${primary_pod}" -- psql -U postgres -d ragflow_ro -t -A -c \
      "SELECT COALESCE((SELECT value FROM snapshot_meta WHERE key='source_fingerprint'), '');" 2>/dev/null || echo "")"
    if [[ -z "${ro_fp}" ]]; then
      printf "  %-18s : %s\n" "sync state" "unknown (nessun source_fingerprint ancora)"
    else
      local src_counts ro_counts
      src_counts="$(kubectl exec -n "${CNPG_NS}" -c postgres "${primary_pod}" -- psql -U postgres -d rag_flow -t -A -c \
        "SELECT count(*)::text || '|' || COALESCE(sum(chunk_num),0)::text FROM knowledgebase WHERE status='1';" 2>/dev/null || echo "")"
      ro_counts="$(kubectl exec -n "${CNPG_NS}" -c postgres "${primary_pod}" -- psql -U postgres -d ragflow_ro -t -A -c \
        "SELECT count(*)::text || '|' || COALESCE(sum(chunk_num),0)::text FROM datasets;" 2>/dev/null || echo "")"
      if [[ "${src_counts}" == "${ro_counts}" ]]; then
        printf "  %-18s : %s\n" "sync state" "in-sync (count match; fp=${ro_fp:0:12}...)"
      else
        printf "  %-18s : %s\n" "sync state" "dirty (src=${src_counts} vs ro=${ro_counts})"
      fi
    fi
  fi
  echo "=========================================="
}

show_menu() {
  echo "RAGFlow On-Demand Controller"
  echo "  [1] Status"
  echo "  [2] Avvia (up)"
  echo "  [3] Sync & Spegni (down)"
  echo "  [4] Solo Sync (sync)"
  read -r -p "Scelta [1-4]: " choice
  case "${choice}" in
    1) cmd_status ;;
    2) cmd_up ;;
    3) cmd_down ;;
    4) cmd_sync ;;
    *) echo "Scelta non valida." >&2; exit 1 ;;
  esac
}

if [[ $# -eq 0 ]]; then
  if [[ -t 0 ]]; then
    show_menu
  else
    cmd_status
  fi
  exit 0
fi

subcmd="$1"
shift
case "${subcmd}" in
  up) cmd_up "$@" ;;
  down) cmd_down "$@" ;;
  status) cmd_status "$@" ;;
  sync) cmd_sync "$@" ;;
  -h|--help)
    echo "Uso: $0 {up [--open]|down [--force] [--no-sync]|status|sync [--simulate-non-full]}"
    ;;
  *)
    echo "Comando sconosciuto: ${subcmd}" >&2
    echo "Uso: $0 {up|down|status|sync}" >&2
    exit 1
    ;;
esac
