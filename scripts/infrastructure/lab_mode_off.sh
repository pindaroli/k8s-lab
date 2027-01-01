#!/usr/bin/env bash
# Spegnimento totale del rack Homelab: worker K8s, PVE compute e TrueNAS spenti (Core H24 su pve-fw / talos-fw)
set -Eeuo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ROOT_DIR="$(cd "$SCRIPT_DIR/../.." && pwd)"
cd "$ROOT_DIR" || exit 1

source "$SCRIPT_DIR/procedure_scope.sh"
source "$SCRIPT_DIR/utils.sh"

SHUTDOWN_MAC=0
for arg in "$@"; do
    case "$arg" in
        --shutdown-mac) SHUTDOWN_MAC=1 ;;
        -h|--help)
            echo "Uso: $(basename "$0") [--shutdown-mac]"
            echo "  --shutdown-mac   Spegne il Mac al termine della procedura (solo se root)."
            exit 0
            ;;
        *)
            echo "❌ Opzione sconosciuta: $arg (usa --help)" >&2
            exit 1
            ;;
    esac
done

PROCEDURE_NAME="lab_mode_off"
init_procedure_scope "$PROCEDURE_NAME"

LOG_DIR="${ROOT_DIR}/logs/automation"
mkdir -p "$LOG_DIR"
LOG_FILE="${LOG_DIR}/${PROCEDURE_NAME}_$(date +%Y%m%d_%H%M%S).log"

exec > >(tee -a "$LOG_FILE") 2>&1

on_error() {
    local exit_code=$?
    local err_msg="Procedura ${PROCEDURE_NAME} fallita alla riga $1 (exit code: $exit_code)"
    echo "❌ $err_msg"

    if has_error_been_reported; then
        echo "ℹ️ [NESTED] Errore già segnalato. Uscita senza alert duplicato."
        exit "$exit_code"
    fi
    mark_error_reported

    send_telegram "❌ <b>ERRORE CRITICO HOMELAB</b>%0A${err_msg}%0AConsulta l'email per il log completo dell'errore." "Homelab Alert"

    local table="<tr><td><b>Procedura:</b></td><td>${PROCEDURE_NAME}</td></tr><tr><td><b>Errore:</b></td><td>Riga $1 (Exit Code: $exit_code)</td></tr><tr><td><b>Log Allegato:</b></td><td>$(basename "$LOG_FILE")</td></tr>"
    local html
    html="$(build_html_email_template "🚨" "Errore ${PROCEDURE_NAME}" "Homelab Mode Orchestration" "ERRORE" "#ef4444" "$table")"
    send_summary_email "$DEFAULT_EMAIL_RECIPIENT" "🚨 [ALERT] Errore in ${PROCEDURE_NAME}" "$html" "$err_msg" "$LOG_FILE"
    exit "$exit_code"
}
trap 'on_error $LINENO' ERR

echo "🛑 Avvio convergenza: ${PROCEDURE_NAME}..."
echo "➡️  Stato Target: RACK DARK (Worker K8s, PVE compute e TrueNAS SPENTI | Core H24 attivo su pve-fw / talos-fw)"
echo "📄 Log di sessione: $LOG_FILE"
echo ""

if is_root_procedure; then
    send_telegram "🛑 <b>Avvio ${PROCEDURE_NAME}</b>%0ASpegnimento rack Homelab: Core Network -> Worker K8s -> PVE1/2 -> TrueNAS -> DNS/Bifrost/Homepage OFF..." "Homelab Mode"
fi

# PRE-FLIGHT: CORE NETWORK OOB & FIREWALL H24 (pve-fw + OPNsense)
echo "▶️  [Pre-Flight] Esecuzione: ensure_core_network_on..."
ansible-playbook -i ansible/inventory.ini ansible/playbooks/infrastructure/ensure_core_network_on.yml

# PRE-SILENCE ANTI-RACE & DESCHEDULER SUSPEND (PRIMA DEGLI SPEGNIMENTI)
echo "🔕 [Alerting] Pre-silence Alertmanager -> OFF & suspend descheduler..."
python3 "${SCRIPT_DIR}/../monitoring/sync_alertmanager_silences.py" --mode off
export KUBECONFIG="${KUBECONFIG:-$HOME/.kube/config}"
kubectl patch cronjob descheduler -n kube-system -p '{"spec":{"suspend":true}}'
kubectl get jobs -n kube-system -o jsonpath='{range .items[?(@.metadata.ownerReferences[0].name=="descheduler")]}{.metadata.name}{" "}{.status.succeeded}{"\n"}{end}' \
    | awk '$2 != "1" {print $1}' | while read -r job; do [ -n "$job" ] && kubectl delete job "$job" -n kube-system --ignore-not-found; done

# RAGFLOW ON-DEMAND: SYNC FINALE + SHUTDOWN ORDINATO + SUSPEND CRONJOB
echo "🧠 [RAGFlow] Controllo stato ragflow-system prima dello spegnimento worker..."
RAGFLOW_SUM=$(( $(kubectl get deploy ragflow -n ragflow-system -o jsonpath='{.spec.replicas}' 2>/dev/null || echo 0) \
              + $(kubectl get sts ragflow-infinity -n ragflow-system -o jsonpath='{.spec.replicas}' 2>/dev/null || echo 0) \
              + $(kubectl get sts ragflow-redis -n ragflow-system -o jsonpath='{.spec.replicas}' 2>/dev/null || echo 0) ))
if [[ "${RAGFLOW_SUM}" -gt 0 ]]; then
    echo ">>> RAGFlow attivo (repliche totali=${RAGFLOW_SUM}): esecuzione ragflow-ctl.sh down..."
    "${SCRIPT_DIR}/../ragflow/ragflow-ctl.sh" down
fi
if kubectl get cronjob ragflow-snapshot-exporter -n ragflow-system >/dev/null 2>&1; then
    kubectl patch cronjob ragflow-snapshot-exporter -n ragflow-system -p '{"spec":{"suspend":true}}'
    kubectl get jobs -n ragflow-system -l app.kubernetes.io/component=snapshot-exporter \
        -o jsonpath='{range .items[*]}{.metadata.name}{" "}{.status.succeeded}{"\n"}{end}' \
        | awk '$2 != "1" {print $1}' | while read -r job; do [ -n "$job" ] && kubectl delete job "$job" -n ragflow-system --ignore-not-found; done
fi

# FASE 1: GARANTISCE WORKER COMPUTE OFFLINE (talos-pve1/2 + pve1/2; talos-fw H24 attivo)
echo "▶️  [Fase 1/3] Esecuzione: ensure_compute_off..."
ansible-playbook -i ansible/inventory.ini ansible/playbooks/infrastructure/ensure_compute_off.yml

# FASE 2: FLUSH E SPEGNIMENTO FISICO TRUENAS BARE METAL
echo "▶️  [Fase 2/3] Esecuzione: ensure_storage_off..."
ansible-playbook -i ansible/inventory.ini ansible/playbooks/infrastructure/ensure_storage_off.yml

# FASE 3: DNS UNIFICATO SU VIP H24 (10.10.20.56 — zero OrbStack failover)
echo "🌐 [Fase 3/3] Allineamento DNS Unbound -> OFF (VIP H24 10.10.20.56)..."
python3 "${SCRIPT_DIR}/../network/switch_failover_dns.py" --target off

# SYNC BIFROST MCP GATEWAY -> OFF
echo "🔌 [Bifrost MCP] Sincronizzazione server MCP attivi -> OFF..."
python3 "${SCRIPT_DIR}/sync_bifrost_mcp_mode.py" --mode off

# SYNC HOMEPAGE K8S H24 -> OFF
echo "🏠 [Homepage] Sincronizzazione dashboard homepage-local -> OFF..."
"${SCRIPT_DIR}/sync_homepage_mode.sh" --mode off

# NOTIFICA FINALE RIASSUNTIVA DI SUCCESSO
if is_root_procedure; then
    send_telegram "🌙 <b>${PROCEDURE_NAME} Completato!</b>%0ARack spento (pve1, pve2, TrueNAS off). Core H24 attivo su pve-fw/talos-fw (VIP 10.10.20.55/.56/.57, Monitoring .12/10.10.10.32)." "Homelab Mode"
    stop_table="<tr><td><b>Modalità:</b></td><td>OFF / H24 (Zero Rack Standby su pve-fw/talos-fw)</td></tr><tr><td><b>Core H24 (pve-fw):</b></td><td>ONLINE (OPNsense, VM 101 MCP/Bifrost/Hermes, talos-fw K8s/CNPG/Traefik/VLogs/VM-H24)</td></tr><tr><td><b>Worker K8s:</b></td><td>OFFLINE (talos-pve1, talos-pve2 spenti)</td></tr><tr><td><b>Hypervisors:</b></td><td>OFFLINE (pve1, pve2 spenti; pve-fw H24 online)</td></tr><tr><td><b>Storage TrueNAS:</b></td><td>OFFLINE (Bare metal spento)</td></tr><tr><td><b>Ingress VIP:</b></td><td>ONLINE H24 (https://10.10.20.56)</td></tr>"
    stop_html="$(build_html_email_template "🌙" "Completato: ${PROCEDURE_NAME}" "Homelab Mode Orchestration" "SUCCESSO" "#10b981" "$stop_table")"
    send_summary_email "$DEFAULT_EMAIL_RECIPIENT" "✅ [SUCCESS] ${PROCEDURE_NAME}" "$stop_html" "${PROCEDURE_NAME} completato con successo"
    complete_procedure_scope
    if [ "$SHUTDOWN_MAC" -eq 1 ]; then
        shutdown_mac_now
    fi
else
    echo "ℹ️ [NESTED] Procedura ${PROCEDURE_NAME} completata. Segnalazione finale delegata a ${HOMELAB_PARENT_PROCEDURE}."
fi
