#!/usr/bin/env bash
# Spegnimento totale del rack Homelab: K8s, PVE e TrueNAS spenti + Failover OrbStack su Mac Studio
set -Eeuo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ROOT_DIR="$(cd "$SCRIPT_DIR/../.." && pwd)"
cd "$ROOT_DIR" || exit 1

source "$SCRIPT_DIR/procedure_scope.sh"
source "$SCRIPT_DIR/utils.sh"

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
echo "➡️  Stato Target: RACK DARK (K8s, Proxmox VE e TrueNAS Storage SPENTI | Failover OrbStack su Mac Studio ATTIVO)"
echo "📄 Log di sessione: $LOG_FILE"
echo ""

if is_root_procedure; then
    send_telegram "🛑 <b>Avvio ${PROCEDURE_NAME}</b>%0ASpegnimento totale Homelab: Core Network -> K8s -> PVE -> Sync Hermes -> TrueNAS -> Failover OrbStack -> Switch Extreme OFF..." "Homelab Mode"
fi

# PRE-FLIGHT: CORE NETWORK OOB & FIREWALL H24 (pve-fw + OPNsense)
echo "▶️  [Pre-Flight] Esecuzione: ensure_core_network_on..."
ansible-playbook -i ansible/inventory.ini ansible/playbooks/infrastructure/ensure_core_network_on.yml

# FASE 1: GARANTISCE COMPUTE LAYER OFFLINE (K8S + PVE) PRIMA DI TRUENAS
echo "▶️  [Fase 1/5] Esecuzione: ensure_compute_off..."
ansible-playbook -i ansible/inventory.ini ansible/playbooks/infrastructure/ensure_compute_off.yml

# FASE 2: SINCRONIZZAZIONE STATO HERMES E FILE .ENV PRIMA DELLO SPEGNIMENTO DI TRUENAS
echo "▶️  [Fase 2/5] Esecuzione: orbstack_failover.yml (sync_from_truenas)..."
ansible-playbook -i ansible/inventory.ini ansible/playbooks/infrastructure/orbstack_failover.yml -e failover_action=sync_from_truenas

# FASE 3: FLUSH E SPEGNIMENTO FISICO TRUENAS BARE METAL
echo "▶️  [Fase 3/5] Esecuzione: ensure_storage_off..."
ansible-playbook -i ansible/inventory.ini ansible/playbooks/infrastructure/ensure_storage_off.yml

# FASE 4: ATTIVAZIONE STACK ORBSTACK SU MAC STUDIO E SWITCHOVER DNS UNBOUND (10.10.20.100)
echo "▶️  [Fase 4/5] Esecuzione: orbstack_failover.yml (activate)..."
ansible-playbook -i ansible/inventory.ini ansible/playbooks/infrastructure/orbstack_failover.yml -e failover_action=activate

# SYNC BIFROST MCP GATEWAY -> OFF
echo "🔌 [Bifrost MCP] Sincronizzazione server MCP attivi -> OFF..."
python3 "${SCRIPT_DIR}/sync_bifrost_mcp_mode.py" --mode off

# FASE 5: SALVATAGGIO CONFIG EXOS & SPEGNIMENTO EXTREME (VIA ORBSTACK MCP)
echo "▶️  [Fase 5/5] Esecuzione: ensure_switch_off (verify_truenas_failover=false)..."
ansible-playbook -i ansible/inventory.ini ansible/playbooks/infrastructure/ensure_switch_off.yml -e verify_truenas_failover=false

# NOTIFICA FINALE RIASSUNTIVA DI SUCCESSO
if is_root_procedure; then
    send_telegram "🌙 <b>${PROCEDURE_NAME} Completato!</b>%0ATutti i nodi rack e Switch Extreme disattivati (pve-fw/OPNsense H24 attivi). Failover OrbStack attivo su Mac Studio (10.10.20.100)." "Homelab Mode"
    stop_table="<tr><td><b>Modalità:</b></td><td>RACK DARK (Zero Watt Standby + OrbStack Failover)</td></tr><tr><td><b>Core Firewall (pve-fw):</b></td><td>ONLINE H24 (192.168.100.2 + OPNsense 192.168.100.1 + VM 101 MCP/Bifrost 10.10.20.10)</td></tr><tr><td><b>Kubernetes:</b></td><td>OFFLINE (Cluster Talos disattivato)</td></tr><tr><td><b>Hypervisors:</b></td><td>OFFLINE (pve1, pve2 spenti; pve-fw H24 online)</td></tr><tr><td><b>Storage TrueNAS:</b></td><td>OFFLINE (Bare metal spento)</td></tr><tr><td><b>Switch Core Extreme:</b></td><td>OFFLINE (EXOS config salvata, alimentazione disattivata)</td></tr><tr><td><b>Failover Mac Studio:</b></td><td>ONLINE (OrbStack 10.10.20.100: Hermes :9119, Dozzle :8888, Homepage :3000)</td></tr>"
    stop_html="$(build_html_email_template "🌙" "Completato: ${PROCEDURE_NAME}" "Homelab Mode Orchestration" "SUCCESSO" "#10b981" "$stop_table")"
    send_summary_email "$DEFAULT_EMAIL_RECIPIENT" "✅ [SUCCESS] ${PROCEDURE_NAME}" "$stop_html" "${PROCEDURE_NAME} completato con successo"
    complete_procedure_scope
else
    echo "ℹ️ [NESTED] Procedura ${PROCEDURE_NAME} completata. Segnalazione finale delegata a ${HOMELAB_PARENT_PROCEDURE}."
fi
