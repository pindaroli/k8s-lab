#!/usr/bin/env bash
# Homelab a pieno regime: Core H24, TrueNAS, Proxmox VE e worker K8s tutti attivi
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

PROCEDURE_NAME="lab_mode_full"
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

echo "🚀 Avvio convergenza: ${PROCEDURE_NAME}..."
echo "➡️  Stato Target: FULL LAB (Core H24 + TrueNAS + Proxmox VE + worker Talos ONLINE)"
echo "📄 Log di sessione: $LOG_FILE"
echo ""

if is_root_procedure; then
    send_telegram "🚀 <b>Avvio ${PROCEDURE_NAME}</b>%0AConvergenza verso Full Homelab: Core Network -> TrueNAS -> PVE1/2 -> Worker Talos -> DNS/Bifrost/Homepage FULL..." "Homelab Mode"
fi

# PRE-FLIGHT: CORE NETWORK OOB & FIREWALL H24 (pve-fw + OPNsense)
echo "▶️  [Pre-Flight] Esecuzione: ensure_core_network_on..."
ansible-playbook -i ansible/inventory.ini ansible/playbooks/infrastructure/ensure_core_network_on.yml

# FASE 1: HARD GATE STORAGE TRUENAS BARE METAL
echo "▶️  [Fase 1/3] Esecuzione: ensure_storage_on..."
ansible-playbook -i ansible/inventory.ini ansible/playbooks/infrastructure/ensure_storage_on.yml

# FASE 2: GATE LAYER COMPUTE (PROXMOX VE + WORKER TALOS tier=full)
echo "▶️  [Fase 2/3] Esecuzione: ensure_compute_on..."
ansible-playbook -i ansible/inventory.ini ansible/playbooks/infrastructure/ensure_compute_on.yml

# POST-BOOT: RIPRISTINO DESCHEDULER & RIMOZIONE SILENCE ALERTMANAGER
echo "🔔 [Alerting] Ripristino descheduler & rimozione silence Alertmanager -> FULL..."
export KUBECONFIG="${KUBECONFIG:-$HOME/.kube/config}"
kubectl patch cronjob descheduler -n kube-system -p '{"spec":{"suspend":false}}'
python3 "${SCRIPT_DIR}/../monitoring/sync_alertmanager_silences.py" --mode full

# FASE 3: ALLINEAMENTO DNS FULL (VIP H24 10.10.20.56)
echo "🌐 [Fase 3/3] Allineamento DNS Unbound -> FULL (K8s Ingress 10.10.20.56)..."
python3 "${SCRIPT_DIR}/../network/switch_failover_dns.py" --target full

# SYNC BIFROST MCP GATEWAY -> FULL
echo "🔌 [Bifrost MCP] Sincronizzazione server MCP attivi -> FULL..."
python3 "${SCRIPT_DIR}/sync_bifrost_mcp_mode.py" --mode full

# SYNC HOMEPAGE K8S H24 -> FULL
echo "🏠 [Homepage] Sincronizzazione dashboard homepage-local -> FULL..."
"${SCRIPT_DIR}/sync_homepage_mode.sh" --mode full

# NOTIFICA FINALE RIASSUNTIVA DI SUCCESSO
if is_root_procedure; then
    send_telegram "🎉 <b>${PROCEDURE_NAME} Completato!</b>%0AIntero Homelab pienamente operativo: pve-fw/OPNsense, TrueNAS, Proxmox VE (pve2 Hub 10G) e Kubernetes online al 100%." "Homelab Mode"
    stop_table="<tr><td><b>Modalità:</b></td><td>FULL LAB (100% Gates Superati)</td></tr><tr><td><b>Core H24 (pve-fw):</b></td><td>ONLINE (OPNsense, VM 101 MCP/Bifrost/Hermes, talos-fw K8s/CNPG/Traefik/VLogs/VM-H24)</td></tr><tr><td><b>Rete 10G Core:</b></td><td>pve2 Hub 10G (X710-DA4 NVM 9.59) + failover active-backup su pve-fw</td></tr><tr><td><b>Storage TrueNAS:</b></td><td>ONLINE (Pool stripe &amp; oliraid sani, DNS -&gt; 10.10.20.50)</td></tr><tr><td><b>Hypervisor PVE:</b></td><td>ONLINE (pve1, pve2; pve-fw H24)</td></tr><tr><td><b>Talos Cluster:</b></td><td>READY &amp; UNCORDONATI (talos-fw, talos-pve1, talos-pve2)</td></tr><tr><td><b>Ingress VIP:</b></td><td>ONLINE (https://10.10.20.56)</td></tr>"
    stop_html="$(build_html_email_template "🎉" "Completato: ${PROCEDURE_NAME}" "Homelab Mode Orchestration" "SUCCESSO" "#10b981" "$stop_table")"
    send_summary_email "$DEFAULT_EMAIL_RECIPIENT" "✅ [SUCCESS] ${PROCEDURE_NAME}" "$stop_html" "${PROCEDURE_NAME} completato con successo"
    complete_procedure_scope
    if [ "$SHUTDOWN_MAC" -eq 1 ]; then
        shutdown_mac_now
    fi
else
    echo "ℹ️ [NESTED] Procedura ${PROCEDURE_NAME} completata. Segnalazione finale delegata a ${HOMELAB_PARENT_PROCEDURE}."
fi
