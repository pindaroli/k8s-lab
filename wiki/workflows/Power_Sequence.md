---
title: "Workflow: Safe Shutdown & Startup Sequence"
last_updated: "2027-01-01"
confidence: "High"
tags:
  - "#workflow"
  - "#maintenance"
  - "#automation"
  - "#power"
  - "#wol"
---

# Safe Shutdown & Startup (Rack Power Orchestration)

Questa procedura garantisce la coerenza dei dati e l'idempotenza assoluta durante lo spegnimento o l'accensione dell'intero rack Homelab, consentendo la transizione deterministica verso la modalità desiderata **partendo da qualsiasi configurazione iniziale** (Rack Spento, Modalità Eco o Full Mode).

---

## 🧭 Matrice delle Modalità Dichiarative Idempotenti (State-Driven)

L'infrastruttura è governata da tre entrypoint principali che eseguono la convergenza dichiarativa:

| Modalità Target | Script Eseguibile | Mattoni Atomici Eseguiti | Core (`pve-fw`) | Storage TrueNAS | Compute (PVE + K8s) | OrbStack Failover | Notifiche Start & Stop |
| :--- | :--- | :--- | :---: | :---: | :---: | :---: | :--- |
| **Full Lab (Tutto Attivo)** | [`lab_mode_full.sh`](../../scripts/infrastructure/lab_mode_full.sh) | 0. `ensure_core_network_on`<br>1. `ensure_storage_on`<br>2. `ensure_compute_on` (solo worker `talos-pve1`, `talos-pve2`)<br>3. `switch_failover_dns.py --target full` (VIP `.56` fisso)<br>4. `sync_bifrost_mcp_mode.py --mode full` | `pve-fw` **ONLINE**<br>`talos-fw` CP H24 **ONLINE**<br>`mcp-host` (`Bifrost` PG + `Hermes` + MCP) **H24** | **ONLINE** (ZFS sani, primario `pve2 P3`, failover `pve-fw nic3`) | **ONLINE** (`talos-fw` + worker `talos-pve1`, `talos-pve2` Ready) | **DISMESSO** (`2026-12-30`) | Start: Telegram<br>Stop: TG + Email HTML |
| **Eco Lab (Solo TrueNAS)** | [`lab_mode_eco.sh`](../../scripts/infrastructure/lab_mode_eco.sh) | 0. `ensure_core_network_on`<br>1. `ensure_storage_on` (TrueNAS `br20`, `s3d`, `VM pbs`, `talos-truenas` `Ready`)<br>2. `ensure_compute_off` (solo worker `talos-pve1`, `talos-pve2`)<br>3. Verifica `br20` + `enp1s0f1np1` UP<br>4. `switch_failover_dns.py --target eco` (VIP `.56` fisso)<br>5. `sync_bifrost_mcp_mode.py --mode eco`<br>6. `sync_homepage_mode.sh --mode eco` | `pve-fw` **ONLINE**<br>`talos-fw` CP H24 **ONLINE**<br>`mcp-host` **H24** | **ONLINE** (`br20` su `enp1s0f1np1` → `pve-fw` X710 P3, `talos-truenas` **ONLINE**) | **OFFLINE** (`pve1`/`pve2` e worker `FULL` spenti; `talos-fw` + `talos-truenas` **ONLINE**) | **DISMESSO** (`2026-12-30`) | Start: Telegram<br>Stop: TG + Email HTML |
| **Rack Dark (Tutto Spento)** | [`lab_mode_off.sh`](../../scripts/infrastructure/lab_mode_off.sh) | 0. `ensure_core_network_on`<br>1. `ensure_compute_off` (solo worker `talos-pve1`, `talos-pve2`)<br>2. `ensure_storage_off`<br>3. `switch_failover_dns.py --target off` (VIP `.56` fisso)<br>4. `sync_bifrost_mcp_mode.py --mode off` | `pve-fw` **ONLINE H24**<br>`talos-fw` CP H24 **ONLINE** (`.55`/`.56`/`.57`/`.12`/`10.10.10.32`)<br>`mcp-host` **H24** | **OFFLINE** (Bare metal spento) | **OFFLINE** (`pve1`/`pve2` e worker spenti; `talos-fw` **ONLINE**) | **DISMESSO** (`2026-12-30`, zero container) | Start: Telegram<br>Stop: TG + Email HTML |

---

## 1. Descrizione Dettagliata dei Comandi

### 1.1 Full Homelab (`lab_mode_full.sh`)
Porta l'intero rack a regime operativo completo.
```bash
./scripts/infrastructure/lab_mode_full.sh
```
**Regola di Sequenza & Checkpoint**:
1. **Hard Gate Storage (`ensure_storage_on.yml`)**:
   - Probe porta 22 su TrueNAS (`10.10.20.50`): invio WoL solo se spento (altrimenti `SKIP WoL`).
   - Attesa SSH (22) e WebUI (443).
   - Validazione ZFS (`zpool status -x`: `all pools are healthy`).
   - Verifica servizi (3000 Homepage, 8080 qBittorrent, 8096 Jellyfin) ed export NFS.
   - *Se TrueNAS fallisce o non è sano, la procedura scatta in errore immediato e NON sveglia Proxmox*.
2. **Gate Compute (`ensure_compute_on.yml`)**:
   - WoL mirato solo ai nodi Proxmox compute spenti (`pve1`, `pve2`; `pve-fw` è H24).
   - Verifica via SSH dello stato delle VM Talos (`1300` su `pve1`, `2300` e `2301` su `pve2`): se `stopped`, avvio automatico (`qm start`).
   - Attesa porte API Talos (50000) e API Server K8s (VIP `10.10.20.55:6443`).
   - **Sync Barrier**: attesa contemporanea `Ready=True` su tutti e 3 i nodi Talos + 10s stabilizzazione CNI Flannel.
   - **Uncordon Atomico Parallelo**: apertura bilanciata dello scheduling (preservando taint protettivo su `cp-03`).
   - Health-Check Ingress Traefik (VIP `10.10.20.56:443`) e cluster PostgreSQL CNPG.

---

### 1.2 Modalità Eco (`lab_mode_eco.sh`)
Mantiene attivo solo lo storage server TrueNAS SCALE per i carichi leggeri (Servarr, download qBittorrent, streaming Jellyfin), spegnendo gli hypervisor di calcolo Proxmox VE e Kubernetes per ridurre consumi e usura.
```bash
./scripts/infrastructure/lab_mode_eco.sh
```
**Regola di Sequenza**:
1. Esegue `ensure_storage_on.yml` per garantire che TrueNAS sia operativo e sano (WoL solo se era spento).
2. Esegue `ensure_compute_off.yml` per disattivare K8s Talos e gli hypervisor PVE (se già spenti, skip immediato in pochi secondi).

---

### 1.3 Spegnimento Totale del Rack (`lab_mode_off.sh`)
Arresta l'intero rack in sicurezza per portare l'assorbimento a standby / zero watt (safe per manutenzione PDU o spegnimento prolungato).
```bash
./scripts/infrastructure/lab_mode_off.sh
```
**Regola di Sequenza**:
1. Esegue prima `ensure_compute_off.yml`:
   - Cordon K8s e checkpoint database PostgreSQL CNPG (`CHECKPOINT;`).
   - `talosctl shutdown` e verifica porte chiuse.
   - Shutdown ACPI satellite Proxmox (`pve2`) e successivamente del master (`pve1`). **`pve-fw` (`10.10.10.31`, `quorum_votes=3`) è ESCLUSO da qualsiasi shutdown.**
   - Attesa porte 22 e 8006 PVE STOPPED (tutti i client NFS rilasciano i lock in modo pulito).
2. Solo a Compute spento, esegue `ensure_storage_off.yml`:
   - Hard-check `postgres-main` Primary ≠ `talos-truenas`; cordon, `CHECKPOINT;` DB, `kubectl drain --disable-eviction`, graceful `talosctl shutdown` su `talos-truenas` + attesa `VM STOPPED`.
   - Stop `VM pbs` (`sync && shutdown -h now`, `VIRTIO` video; fallback `vm.poweroff` solo se `:22`/`:8007` chiuse dopo 40s).
   - Flush preventivo I/O ZFS (`sync`) e shutdown controllato TrueNAS (`shutdown -h now`).
   - Verifica chiusura porta SSH 22 STOPPED.
   - *(Riaccensione WoL di TrueNAS via relay raw L2 `0x0842` su `pve-fw vmbr0` implementato in `wake_node.py`.)*

### 1.4 Bifrost & Hermes H24 + Sincronizzazione MCP Mode-Aware (`sync_bifrost_mcp_mode.py`)
`bifrost` (`:4000`), `hermes-main` (`:9119`, backup orario locale + Rsync PULL orario da TrueNAS) e i 13 server MCP girano **H24** su `pve-fw` → `VM 101 mcp-host` (`10.10.20.10`) e non vengono mai spenti nelle transizioni `FULL` / `ECO` / `OFF`. Gli embedding `bge-m3` girano su Mac Studio Metal (`:8081`, solo per RAGFlow in `FULL`).
- Al termine di ogni `lab_mode_{full,eco,off}.sh`, lo script idempotente [`sync_bifrost_mcp_mode.py`](../../scripts/infrastructure/sync_bifrost_mcp_mode.py) (`--mode full|eco|off`) legge le credenziali UI da `secrets-sops/bifrost-secrets.enc.yaml` e aggiorna via API (`PUT /api/mcp/client/{id}`) solo i client MCP il cui stato `disabled` differisce dalla matrice della modalità target (dal `2027-01-01`: `kubernetes`, `talos`, `victorialogs`, `victoriametrics`, `ragflow` e `arrstack` sono in gruppo **`h24`** sempre attivi; solo `truenas` viene spento in `OFF`).
- Riferimento architetturale: [[Bifrost]] e [[bifrost-h24-mcp-gateway-mode-aware]].

---

## 🛡️ Gestione Errori e Notifiche
- **Pattern Architetturale**: [[hierarchical-automation-alerting-pattern]] (Zero start emails, single summary success report per procedure root, fail-fast incondizionato su tutti gli errori).
- **Gestore Scope Gerarchico**: [`scripts/infrastructure/procedure_scope.sh`](../../scripts/infrastructure/procedure_scope.sh) (Governa il ciclo di vita e la variabile d'ambiente `HOMELAB_PARENT_PROCEDURE`).
- **Libreria Notifiche & I/O**: [`scripts/infrastructure/utils.sh`](../../scripts/infrastructure/utils.sh) (Invio Telegram bot e Email HTML via Gmail SMTP con caricamento credenziali protette da SOPS).
- **Zero Plaintext Secrets**: tutte le credenziali (Telegram bot/chat ID e credenziali SMTP Gmail) vengono caricate dinamicamente in memoria tramite `sops` dai file cifrati in `secrets-sops/`.
- **Trap di Errore**: in caso di fallimento di qualsiasi comando o checkpoint, lo script bash intercetta l'uscita anomala (`trap ERR`), invia un alert immediato su Telegram e inoltra un'email HTML con **allegato il file di log completo della sessione** salvato in `logs/automation/`.

---

## 🔗 Relazioni & Riferimenti
- Piano Operativo: [[homelab-idempotent-mode-scripts]]
- Pattern Notifiche: [[hierarchical-automation-alerting-pattern]]
- Pattern Launcher CLI: [[script-harness-integration-pattern]]
- Launcher Interattivo: [`scripts/go.py`](../../scripts/go.py)
- Utilità WoL: [`wake_node.py`](../../scripts/network/wake_node.py)
- Componenti: [[TrueNAS]], [[Talos_Cluster]], [[OPNsense]], [[Bifrost]], [[sops-secret-sovereignty]]
