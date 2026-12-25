---
title: "Piano: Adeguamento Procedure lab_mode* per pve-fw, Indipendenza Extreme e Automazione Presa Smart Meross"
type: plan
status: archived
certified_for_ai: false
created_at: 2026-11-27
last_updated: 2026-12-12
tags:
  - "#plan"
  - "#automation"
  - "#power"
  - "#proxmox"
  - "#extreme"
  - "#meross"
  - "#ansible"
  - "#network"
---

# Piano Operativo: Adeguamento Procedure `lab_mode*` per `pve-fw`, Indipendenza Extreme e Automazione Presa Smart Meross

> **Percorso Canonico Wiki**: `wiki/plans/lab-mode-pve-fw-and-extreme-power-automation.md` (alias: `[[lab-mode-pve-fw-and-extreme-power-automation]]`)
> **Comando di Ripresa Sessione**: `/resume [[lab-mode-pve-fw-and-extreme-power-automation]]`
> **Governance & Entità Collegate**: [[PVE_FW]], [[OPNsense]], [[TrueNAS]], [[Network_Registry]], [[Ansible_Extreme_EXOS]], [[Power_Sequence]], [[SCHEMA]].
> **Piani Correlati**: [[opnsense-proxmox-x710-migration]], [[homelab-idempotent-mode-scripts]], [[lab-mode-status-procedure]], [[wol-vlan99-oob-standardization]], [[meross-mcp-docker-validation]].
> **Pattern Adottati**: [[hierarchical-automation-alerting-pattern]], [[go-launcher-script-pattern]].

---

## 1. Contesto & Esito Audit del Codice Esistente

A seguito del completamento del piano [[opnsense-proxmox-x710-migration]], l'infrastruttura di rete è diventata pienamente **indipendente dallo Switch Core Extreme X620-10X**:
- Il firewall [[OPNsense]] 26.7 gira come VM `100` (`192.168.100.1`) sull'host Proxmox VE 9.3.1 stand-alone H24 [[PVE_FW]] (`192.168.100.2`, Intel X710-DA4).
- I gateway L3 (`10.10.10.1/24`, `10.10.20.1/24`) e Kea DHCPv4 risiedono nativamente su OPNsense.
- [[TrueNAS]] (`10.10.20.50`) e PBS (`10.10.10.100`) utilizzano `bond0` in modalità `FAILOVER active-backup`: link primario `enp1s0f0np0` su Extreme Porta 8, link failover automatico (`<1s`) `enp1s0f1np1` su `pve-fw` X710 Porta 3 (`nic3`).
- Il traffico Client, Wi-Fi (`ap11000`), KVM 4K (VLAN 40) e **Wake-on-LAN VLAN 99 OOB** (`192.168.100.0/24`) transita su `switch-25g-letto` (GoodTop) ↔ `switch-25g-server` (Horaco) ↔ `pve-fw` senza attraversare Extreme.

### Audit delle Procedure `lab_mode*` Attuali

| Componente / Script | Stato Attuale Verificato | Gap / Dipendenza Critica Rilevata |
| :--- | :--- | :--- |
| **`pve-fw` (`192.168.100.2`) & OPNsense (`192.168.100.1`)** | Esclusi da `[proxmox]` in `ansible/inventory.ini` e da `ensure_compute_off.yml`: **non vengono mai spenti**. | Nessuna verifica esplicita (pre-flight né diagnostica in `lab_mode_status.sh`) della loro operatività. |
| **WoL VLAN 99 (`scripts/network/wake_node.py`)** | Funziona già a **Extreme spento** (Magic Packet via Horaco P1/P2/P3/P5 su `192.168.100.255`). | Nessun gap su VLAN 99. |
| **`lab_mode_full.sh` + `ensure_compute_on.yml`** | Sospende su TrueNAS OK, fa failback da OrbStack e poi sveglia `pve1/2/3`. | **Dipendenza bloccante**: le porte 10G di produzione di `pve1/2/3` (`10.10.10.11/21/31` e `vmbr20` Talos) sono solo su **Extreme**. Se Extreme è spento, `ensure_compute_on.yml` sveglia `pve1/2/3` isolati e fallisce per timeout al Gate 1.1. |
| **`lab_mode_eco.sh` & `lab_mode_off.sh`** | Spengono correttamente K8s, `pve1/2/3` e (in `OFF`) TrueNAS, attivando OrbStack su Mac Studio. | **Non spengono Extreme**, non salvano la configurazione EXOS e non verificano il failover `bond0` di TrueNAS su X710 P3 in `ECO`. |
| **`lab_mode_status.sh`** | Controlla TrueNAS, PVE1/2/3, K8s VIP, OrbStack, DNS Unbound. | Non verifica `pve-fw`, `OPNsense` né `Extreme` (`192.168.2.1`). |
| **Hardware Extreme X620-10X (EXOS)** | Switch enterprise L2 gestito via Ansible (`extreme.exos`). | **Non supporta Wake-on-LAN (WoL)** e **non possiede comandi software `shutdown`/`poweroff`** (solo `reboot` e `save configuration`). Accensione/spegnimento automatico richiede una **presa smart AC dedicata** (es. Meross MSS310). Al 2026-11-27 su `meross-mcp` risulta censita **solo** la presa `ups` (`2303168327141751200348e1e9bf25d7`), **mai** da spegnere. |

---

## 2. Decisioni Architetturali Consolidate (Intervista `/grill-me`)

| # | Ambito | Decisione Approvata | Motivazione Tecnica |
| :- | :--- | :--- | :--- |
| **1** | **Controllo Alimentazione Extreme** | **Hook dichiarativo configurabile/opzionale pronto per presa smart Meross, gestione manuale fino all'installazione** | Lo switch X620-10X non ha WoL né ACPI shutdown. L'automazione viene predisposta subito end-to-end e attivabile in futuro con un solo flip (`enabled: true` + nome/UUID presa) senza riscrivere script o playbook. |
| **2** | **Comportamento in Modalità Manuale (`enabled: false`)** | **`FULL`: notifica + attesa (3–5 min) accensione manuale prima di svegliare PVE1/2/3; `ECO`/`OFF`: reminder non bloccante** | Impedisce in `FULL` di svegliare inutilmente `pve1/2/3` in stato isolato; in `ECO`/`OFF` consente il completamento pulito delle procedure senza falsi errori finché manca la presa smart. |
| **3** | **Perimetro `lab_mode_off`** | **Rack fisico: solo `pve-fw` (OPNsense) + Horaco/GoodTop accesi; Mac Studio: failover OrbStack resta ATTIVO** | Mantiene operativi in `OFF` Homepage OFF, Hermes, LiteLLM, Dozzle e **`meross-mcp`** su `10.10.20.100:8100/meross`, indispensabile per comandare la futura presa smart di Extreme anche in transizione `OFF -> FULL`. |
| **4** | **Valutazione Stato (`lab_mode_status.sh`)** | **Dinamica su `rete.json`**: `pve-fw` + `OPNsense` sempre obbligatori ON; `Extreme` obbligatorio ON in `FULL`, in `ECO`/`OFF` genera `INCONGRUENTE` solo se `power_control.enabled=true` | Garantisce zero falsi `INCONGRUENTE` sul widget Homepage durante la fase transitoria manuale, e coerenza stretta al 100% appena viene abilitata la presa smart. |
| **5** | **Sequenza & Guardrail EXOS/TrueNAS** | **Sequenziale pulito in `FULL`** (TrueNAS + sync Hermes → Extreme ON + Gate SSH → PVE1/2/3); **`save configuration` EXOS** prima di ogni spegnimento + **verifica failover TrueNAS** su `enp1s0f1np1` in `ECO` | Evita micro-switchover di `bond0` durante il sync rsync Hermes (`OFF -> FULL`), protegge la configurazione EXOS in flash prima del taglio AC e dimostra in `ECO` la tenuta del link failover su `pve-fw` X710 P3. |
| **6** | **Integrazione SSoT & API Meross** | **Blocco `power_control` su nodo `extreme` in `rete.json` + helper Python verso API REST di `meross-mcp`** | Riutilizza gli endpoint verificati live (`/api/v1/devices`, `POST /api/v1/devices/{id}/on`, `POST /api/v1/devices/{id}/off`) su `mcp.pindaroli.org:8100/meross` (con fallback `10.10.20.50:8100` / `10.10.20.100:8100`), senza duplicare credenziali SOPS né dipendenze `meross-iot`. |

---

## 3. Matrice Target degli Stati e Flussi Operativi

### Matrice Degli Stati Canonici

| Componente | `lab_mode_off` | `lab_mode_eco` | `lab_mode_full` |
| :--- | :---: | :---: | :---: |
| **`pve-fw` (`192.168.100.2:8006`) + `OPNsense` (`192.168.100.1:443`)** | **ONLINE** | **ONLINE** | **ONLINE** |
| **Switch Accesso (`Horaco` + `GoodTop`)** | **ONLINE** | **ONLINE** | **ONLINE** |
| **Switch Core `Extreme` (`192.168.2.1:22`)** | **OFFLINE** *(strict se smart plug attiva; avviso se manuale)* | **OFFLINE** *(strict se smart plug attiva; avviso se manuale)* | **ONLINE** *(Gate bloccante)* |
| **`TrueNAS` (`10.10.20.50`) + `PBS` (`10.10.10.100`)** | **OFFLINE** | **ONLINE** *(failover `enp1s0f1np1` → `pve-fw` X710 P3)* | **ONLINE** *(primary `enp1s0f0np0` → Extreme P8)* |
| **`pve1`, `pve2`, `pve3` + `Talos K8s`** | **OFFLINE** | **OFFLINE** | **ONLINE** |
| **Failover OrbStack Mac Studio (`10.10.20.100`)** | **ONLINE** | **STANDBY** | **STANDBY** |
| **DNS Unbound & `Active_Traefik_VIP`** | `10.10.20.100` | `10.10.20.50` | `home-internal/VIP -> 10.10.20.56`, `mcp/AI -> 10.10.20.50` |

### Flusso di Orchestrazione delle 3 Modalità

```mermaid
flowchart TD
    subgraph PRE["Pre-Flight Comune"]
        PF["Check pve-fw (192.168.100.2:8006) + OPNsense (192.168.100.1:443)"]
    end

    subgraph FULL["lab_mode_full.sh"]
        F1["1. ensure_storage_on (TrueNAS WoL V99 + ZFS)"]
        F2["2. orbstack_failover deactivate (target=eco, mcp-meross su TrueNAS)"]
        F3["3. ensure_switch_on (Extreme: smart plug ON o attesa manuale 3-5m + Gate 192.168.2.1:22)"]
        F4["4. ensure_compute_on (PVE1/2/3 WoL + Talos + Barrier + Uncordon)"]
        F5["5. orbstack_failover set_backend (target=full -> 10.10.20.56)"]
        F1 --> F2 --> F3 --> F4 --> F5
    end

    subgraph ECO["lab_mode_eco.sh"]
        E1["1. ensure_storage_on (TrueNAS ON)"]
        E2["2. orbstack_failover deactivate (target=eco, DNS -> 10.10.20.50)"]
        E3["3. ensure_compute_off (Talos + PVE1/2/3 OFF)"]
        E4["4. ensure_switch_off (EXOS save config + smart plug OFF o reminder + check bond0 TrueNAS)"]
        E1 --> E2 --> E3 --> E4
    end

    subgraph OFF["lab_mode_off.sh"]
        O1["1. ensure_compute_off (Talos + PVE1/2/3 OFF)"]
        O2["2. orbstack_failover sync_from_truenas"]
        O3["3. ensure_storage_off (TrueNAS + PBS OFF)"]
        O4["4. orbstack_failover activate (OrbStack + mcp-meross ON, DNS -> 10.10.20.100)"]
        O5["5. ensure_switch_off (EXOS save config + smart plug OFF via OrbStack o reminder)"]
        O1 --> O2 --> O3 --> O4 --> O5
    end

    PF --> F1
    PF --> E1
    PF --> O1
```

---

## 4. Specifiche Tecniche dei Nuovi Componenti

### 4.1 Schema SSoT `power_control` in `rete.json` (Nodo `extreme`)

```json
"power_control": {
  "type": "meross",
  "enabled": false,
  "device_name": "extreme",
  "device_uuid": "",
  "channel": 0,
  "save_config_before_off": true,
  "manual_wait_timeout_seconds": 300,
  "boot_timeout_seconds": 180,
  "stabilization_seconds": 10,
  "protected_device_names": ["ups"],
  "protected_device_uuids": ["2303168327141751200348e1e9bf25d7"]
}
```

> [!CAUTION]
> **Guardrail Anti-Disastro Presa `ups`**: lo script helper deve rifiutare tassativamente (hard-fail con exit code `2`) qualsiasi operazione `on`/`off` se il `device_name` risolto è `"ups"` o il `device_uuid` corrisponde a `"2303168327141751200348e1e9bf25d7"` (o a qualsiasi entry in `protected_device_*`), anche in caso di configurazione errata.

### 4.2 Helper Python `scripts/network/extreme_power.py`
- **Dipendenze**: solo Python 3 standard library (`urllib.request`, `json`, `argparse`, `socket`, `pathlib`) — compatibile sia su macOS che dentro il container `homelab-executor`.
- **Single Source of Truth**: legge la sezione `power_control` e `management_ip` (`192.168.2.1`) dal nodo `extreme` in `rete.json`.
- **Discovery endpoint `meross-mcp`**: prova in ordine `http://mcp.pindaroli.org:8100/meross`, `http://10.10.20.50:8100/meross`, `http://10.10.20.100:8100/meross` tramite `GET /healthz`.
- **Comandi CLI supportati**:
  - `--status`: stampa stato configurazione (`enabled`, `device_name`, reachability SSH `192.168.2.1:22`, stato presa Meross se abilitata) in formato umano o `--json`.
  - `--action on [--dry-run]`: risolve il `device_id` (da `device_uuid` oppure cercando `device_name` in `GET /api/v1/devices`), verifica guardrail anti-`ups`, invia `POST /api/v1/devices/{device_id}/on`. Se `enabled: false`, esce con codice dedicato (`10` = `MANUAL_MODE`) senza errori.
  - `--action off [--dry-run]`: stessa risoluzione + guardrail, invia `POST /api/v1/devices/{device_id}/off`. Se `enabled: false`, esce con codice `10` (`MANUAL_MODE`).

### 4.3 Playbook Atomici Ansible
1. **`ansible/playbooks/infrastructure/ensure_core_network_on.yml`** *(Pre-flight rapido comune)*:
   - Verifica porte `192.168.100.2:8006` (`pve-fw`) e `192.168.100.1:443` (`OPNsense`) con timeout breve (5s). Fallisce subito con diagnostica chiara se il piano di controllo firewall/OOB non è raggiungibile.
2. **`ansible/playbooks/infrastructure/ensure_switch_on.yml`**:
   - Probe porta `22` su `192.168.2.1` (timeout 2s). Se già UP → `SKIP` immediato.
   - Legge stato `power_control` da `scripts/network/extreme_power.py --status --json`.
   - **Se `enabled: true`**: invoca `extreme_power.py --action on`, attende porta `192.168.2.1:22` (`boot_timeout_seconds`, default `180s`), attende `stabilization_seconds` (`10s`) per convergenza porte L2 / failback `bond0` TrueNAS, invia notifica Telegram.
   - **Se `enabled: false`**: stampa istruzione chiara a terminale + invia notifica Telegram (*"⚠️ Azione manuale richiesta: accendi lo Switch Extreme X620-10X entro 5 minuti per avviare PVE1/2/3"*), e resta in attesa su `wait_for 192.168.2.1:22` fino a `manual_wait_timeout_seconds` (`300s`). Se scade il timeout, fallisce **prima** di `ensure_compute_on.yml` (nessun WoL inviato a `pve1/2/3`).
3. **`ansible/playbooks/infrastructure/ensure_switch_off.yml`** *(con variabile opzionale `verify_truenas_failover: true|false`)*:
   - Probe porta `22` su `192.168.2.1` (timeout 2s). Se già DOWN → `SKIP` immediato (se `enabled: true`, assicura comunque idempotentemente presa smart `off`).
   - **Se ONLINE**:
     - Esegue `save configuration` su Extreme tramite `extreme.exos.exos_command` (in conformità all'*Ansible Mandate* per Extreme EXOS), con breve pausa `5s` di flush su flash.
     - **Se `enabled: true`**: invoca `extreme_power.py --action off`, attende `wait_for 192.168.2.1:22 state=stopped` (`timeout: 30s`). Se `verify_truenas_failover` è `true` (modalità `ECO`), verifica via SSH `olindo@10.10.20.50` che `cat /proc/net/bonding/bond0` riporti `Currently Active Slave: enp1s0f1np1` (failover attivo su `pve-fw` X710 P3) e che `10.10.20.50:22` risponda. Invia notifica Telegram.
     - **Se `enabled: false`**: stampa reminder chiaro e non bloccante (*"ℹ️ Configurazione Extreme salvata su flash. Nessuna presa smart configurata: puoi spegnere manualmente lo Switch Extreme X620-10X"*).

### 4.4 Aggiornamento `scripts/infrastructure/lab_mode_status.sh`
- Aggiunta probe paralleli:
  - `PVE_FW_HOST="192.168.100.2"` (porta `8006` e `22`)
  - `OPNSENSE_HOST="192.168.100.1"` (porta `443`)
  - `EXTREME_HOST="192.168.2.1"` (porta `22`)
- Lettura leggera da `rete.json` del flag `EXTREME_POWER_CONTROL_ENABLED` (`true`/`false`).
- **Nuove regole di coerenza**:
  - Se `PVE_FW` offline → contraddizione bloccante (`INCONGRUENTE`).
  - Se `OPNSENSE` offline → contraddizione bloccante (`INCONGRUENTE`).
  - Se `PVE_STATE != ALL_DOWN` e `EXTREME` offline → contraddizione (`INCONGRUENTE`).
  - In `FULL`: `EXTREME` deve essere `ONLINE` (altrimenti `INCONGRUENTE`).
  - In `ECO` e `OFF`:
    - Se `EXTREME_POWER_CONTROL_ENABLED=true` e `EXTREME` è `ONLINE` → contraddizione (`INCONGRUENTE`: *"Switch Extreme ancora acceso in modalità ECO/OFF nonostante presa smart abilitata"*).
    - Se `EXTREME_POWER_CONTROL_ENABLED=false` e `EXTREME` è `ONLINE` → lo stato rimane `ECO`/`OFF`, e in `-v` appare la nota informativa: *"Switch Extreme ONLINE (gestione manuale: spegnibile per risparmio energetico)"*.

---

## 5. Fasi Operative di Implementazione (Protocollo Test-Driven)

> **Regola Operativa**: Ogni fase va eseguita una alla volta previa approvazione esplicita dell'utente e validata dal relativo test reale prima di passare alla successiva.

### Fase 1: Aggiornamento SSoT (`rete.json`) e Inventario Ansible (`ansible/inventory.ini`)
- [x] Aggiungere il blocco `"power_control"` (con `enabled: false` e guardrail `protected_device_*`) al nodo `extreme` in `rete.json`.
- [x] Aggiungere il gruppo dedicato `[proxmox_fw]` (`192.168.100.2 ansible_user=root`) in `ansible/inventory.ini` mantenendolo **rigorosamente separato** dal gruppo `[proxmox]` (`pve1/2/3`).
- [x] **Test di Verifica Fase 1**: eseguire `python3 scripts/network/validate_network.py` (exit `0`) e `ansible-inventory -i ansible/inventory.ini --list` verificando che `[proxmox]` contenga solo `pve1/2/3` e `[proxmox_fw]` contenga solo `192.168.100.2`.

### Fase 2: Sviluppo Helper `scripts/network/extreme_power.py`
- [x] Implementare `scripts/network/extreme_power.py` con lettura SSoT `rete.json`, discovery REST `tuya-mcp`/`meross-mcp`, supporto `--status`, `--action on/off`, `--dry-run`, `--json` e guardrail hard-fail contro spegnimento presa `ups`.
- [x] **Test di Verifica Fase 2**:
  - `python3 -m py_compile scripts/network/extreme_power.py`
  - `python3 scripts/network/extreme_power.py --status` e `--status --json`
  - `python3 scripts/network/extreme_power.py --action off --dry-run` / `MANUAL_MODE` exit `10`
  - Unit test dedicato sul guardrail anti-`ups` (verifica rifiuto categorico su nome `ups` o UUID `2303168327141751200348e1e9bf25d7`).

### Fase 3: Creazione Playbook Atomici (`ensure_core_network_on.yml`, `ensure_switch_on.yml`, `ensure_switch_off.yml`)
- [x] Creare `ansible/playbooks/infrastructure/ensure_core_network_on.yml`.
- [x] Creare `ansible/playbooks/infrastructure/ensure_switch_on.yml`.
- [x] Creare `ansible/playbooks/infrastructure/ensure_switch_off.yml` (con `save configuration` via `extreme.exos.exos_command` + verifica failover `bond0` TrueNAS opzionale).
- [x] **Test di Verifica Fase 3**:
  - `ansible-playbook -i ansible/inventory.ini --syntax-check` su tutti e 3 i playbook.
  - Esecuzione live sicura di `ensure_core_network_on.yml` (verifica `pve-fw` e `OPNsense` UP) e `ensure_switch_on.yml` (skip idempotente).

### Fase 4: Aggiornamento Script Orchestratori `lab_mode_full.sh`, `lab_mode_eco.sh`, `lab_mode_off.sh` e `lab_mode_status.sh`
- [x] Aggiornare `scripts/infrastructure/lab_mode_full.sh` integrando Pre-flight `ensure_core_network_on.yml`, `ensure_switch_on.yml` tra Fase 2 e `ensure_compute_on.yml`, e aggiornando messaggi/email riassuntive con `pve-fw` ed `Extreme`.
- [x] Aggiornare `scripts/infrastructure/lab_mode_eco.sh` integrando Pre-flight `ensure_core_network_on.yml`, `ensure_switch_off.yml` (`verify_truenas_failover=true`) dopo `ensure_compute_off.yml`, e aggiornando messaggi/email.
- [x] Aggiornare `scripts/infrastructure/lab_mode_off.sh` integrando Pre-flight `ensure_core_network_on.yml`, `ensure_switch_off.yml` (`verify_truenas_failover=false`) come Fase 5 (dopo attivazione OrbStack/`tuya-mcp`), e aggiornando messaggi/email.
- [x] Aggiornare `scripts/infrastructure/lab_mode_status.sh` con probe paralleli su `pve-fw`, `OPNsense`, `Extreme` e logica dinamica su `rete.json`.
- [x] **Test di Verifica Fase 4**:
  - `bash -n scripts/infrastructure/lab_mode_*.sh`
  - Esecuzione live `./scripts/infrastructure/lab_mode_status.sh -v` e `--raw` nello stato corrente.

### Fase 5: Aggiornamento Documentazione Wiki & Validazione Finale
- [x] Aggiornare `wiki/workflows/Power_Sequence.md` (nuova matrice con `pve-fw`, `Extreme`, `OrbStack`).
- [x] Aggiornare `scripts/mcp_tools.yaml` (descrizioni aggiornate di `set_lab_mode_*` e `get_lab_mode_status`).
- [x] Aggiornare status del presente piano ad `archived` al completamento.
- [x] Eseguire la validazione e rigenerazione obbligatoria:
  `python3 scripts/network/validate_network.py && python3 scripts/wiki/build_wiki_context.py`

---

## 6. Guida Rapida per Attivazione Futura della Presa Smart Meross (Post-Acquisto)

Quando installerai fisicamente la nuova presa smart **Meross MSS310** dedicata allo Switch Extreme:
1. Associala nell'app Meross con nome **`extreme`** (distinto da `ups`).
2. Verifica che `meross-mcp` la veda: `python3 scripts/network/extreme_power.py --status` (oppure tool MCP `meross_list_devices`) e annota il suo `uuid`.
3. Aggiorna nel nodo `extreme` di `rete.json`:
   - `"enabled": true`
   - `"device_name": "extreme"`
   - `"device_uuid": "<nuovo-uuid-presa-extreme>"`
4. Valida con `python3 scripts/network/validate_network.py && python3 scripts/network/extreme_power.py --status`. Da quel momento `lab_mode_full`, `lab_mode_eco`, `lab_mode_off` e `lab_mode_status` gestiranno Extreme automaticamente al 100%.

---

## 💾 Stato di Ripristino (AI Save-State)
- **Fase Attiva**: **COMPLETATO** (Fasi 1–5 concluse e validate, piano archiviato).
- **Ultima Azione Completata**: Configurate in LAN 100% locale entrambe le prese Tuya (`presa-extreme` `10.10.20.128` e `presa-ups` `10.10.20.129` con guardrail `protected: true`), deployato `tuya-mcp` su TrueNAS + OrbStack failover, collaudati live `lab_mode_eco.sh` e `lab_mode_off.sh`, e aggiunti i widget consumi su tutte e 4 le dashboard Homepage.
- **Prossimo Passo Operativo**: Collaudo live opzionale della transizione `OFF -> FULL` (`lab_mode_full.sh` / `ensure_switch_on.yml`) alla prossima accensione completa del rack (rimandato su richiesta dell'utente).
- **Blocchi/Decisioni Pendenti**: Nessuno.
