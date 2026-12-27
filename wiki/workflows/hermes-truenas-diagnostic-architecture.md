---
title: "Workflow & Architettura: Raccolta Dati e Diagnosi Agentica TrueNAS su Hermes"
last_updated: "2026-12-27"
confidence: "High"
tags:
  - "#workflow"
  - "#hermes"
  - "#truenas"
  - "#monitoring"
  - "#mcp"
  - "#bifrost"
  - "#security"
  - "#persistence"
provenance:
  - "wiki/plans/hermes-truenas-sync-flood-monitor.md"
  - "wiki/incidents/2026-12-22-truenas-amd-data-fabric-sync-flood-reboots.md"
  - "scripts/truenas/collect_truenas_diag.py"
  - "scripts/hermes/hermes-backup.sh"
  - "docker/mcp/docker-compose.yaml"
  - "docker/mcp/bifrost/config.json"
---

# Architettura: Raccolta Dati e Diagnosi Agentica TrueNAS su Hermes

> [!NOTE]
> **Stato (`2026-12-27`):** **Design Target Concordato** (sessione `/grill-me`, pre-piano operativo).
> Lo **Strato 1 deterministico** (`homelab-executor` RO, Bifrost `executor_ro`, profilo `telegram-ro` con i 2 cron `--no-agent`) è già attivo su `mcp-host` (`10.10.20.10`, [[hermes-truenas-sync-flood-monitor]]).
> Lo **Schema v2 del sensore** (backup tasks, Docker container/restart, anomalie OS) e lo **Strato 2 agentico** (mini MCP `truenas_history`, `SOUL.md`/`SKILL.md`/`MEMORY.md`, 2 cron agentici, lock `platform_toolsets.cron`) saranno implementati con il piano operativo dedicato.

---

## 1. Principio Architetturale: Modello Ibrido Disaccoppiato

La soluzione separa nettamente **chi raccoglie/allerta** da **chi interpreta/correla**, dentro il profilo isolato in sola lettura **`telegram-ro`** di `hermes-main` (`nousresearch/hermes-agent:v1.0.8` su `VM 101 mcp-host`, [[PVE_FW]]):

1. **Strato 1 — Deterministico (`--no-agent`, 0 LLM):** raccoglie telemetria ogni 30 minuti, scrive lo storico JSONL, invia alert immediati su eventi critici e garantisce il digest/dead-man switch delle `08:00` (Telegram + email SMTP). Non dipende mai dalla disponibilità o latenza di un LLM.
2. **Strato 2 — Agentico (LLM via [[Bifrost]] `big-chat`):** lavora *a valle* dello Strato 1 per correlare dati pre-crash, cogliere trend multi-giorno e rispondere in chat Telegram, senza poter mai bloccare gli alert critici né scrivere file di sistema.

---

## 2. Schema Grafico End-to-End (Componenti, Protocolli & Isolamento)

```mermaid
flowchart LR
    subgraph TN["TrueNAS Bare-Metal (10.10.20.50 / OOB 192.168.100.50)"]
        SEN["Sensore SSH Read-Only (Schema v2)<br/>Sync flood + HW/ZFS/UPS/EDAC<br/>+ Backup: repl/rsync/cloud/snap/jobs<br/>+ Docker: status/health/restarts/OOM<br/>+ OS: systemd failed, /, journal err"]
        POST["POSTINIT id=5 (autonomo)<br/>/mnt/oliraid/bin/check-sync-flood.py"]
    end

    OPN["OPNsense Unbound (10.10.20.1)<br/>home-internal.pindaroli.org -> declared_mode"]

    subgraph MCPHOST["VM 101 mcp-host (10.10.20.10 — H24 su pve-fw)"]
        EXEC["homelab-executor (:8000)<br/>HTTP: solo tool read_only + Bearer RO<br/>SSH :2222: go.py completo"]
        TR["mcp-traefik (:8100)<br/>/executor"]
        BIF["Bifrost (:4000)<br/>Client MCP: executor_ro<br/>LLM big-chat: Mac Studio -> DeepSeek H24"]

        subgraph HERMES["hermes-main (v1.0.8) — Profilo telegram-ro (platform_toolsets.cron bloccato)"]
            subgraph L1["Strato 1: Deterministico (--no-agent, 0 LLM)"]
                J1["truenas-sync-flood-tick<br/>:09 e :39 (Europe/Rome)"]
                J2["truenas-sync-flood-digest<br/>08:00 (Europe/Rome)"]
            end

            DIAG[("diag/<br/>history-YYYY-MM.jsonl (12 mesi)<br/>state.json")]
            HMCP["Mini MCP locale stdio (RO)<br/>truenas_history<br/>confinato a diag/ + playbook"]

            subgraph L2["Strato 2: Agentico (LLM)"]
                J3["truenas-anomaly-analyst<br/>:11 e :41 (--monitor-script)<br/>reasoning: medium"]
                J4["truenas-daily-analyst<br/>08:02 (--script + --continuity)<br/>reasoning: low"]
                CHAT["Chat Telegram interattiva<br/>executor_ro + truenas_history<br/>+ memory (scrivibile solo da chat)"]
            end

            KB["Conoscenza Hermes<br/>SOUL.md + SKILL.md (Git, RO)<br/>MEMORY.md (diario da chat)"]
        end
    end

    TG["Telegram Bot dedicato (telegram-ro)"]
    SMTP["Email SMTP (digest completo 08:00)"]

    J1 -->|"REST + Bearer RO"| TR --> EXEC
    EXEC -->|"SSH BatchMode olindo@10.10.20.50"| SEN
    EXEC -->|"dig home-internal"| OPN
    J1 -->|"append JSONL + update state"| DIAG
    J1 -->|"alert immediato CRITICAL"| TG
    J2 -->|"legge 24h"| DIAG
    J2 -->|"tabella numerica"| TG
    J2 -->|"report completo"| SMTP

    DIAG --> HMCP
    J3 -->|"hash deterministico su state.json (0 LLM se invariato)"| DIAG
    J3 & J4 & CHAT -->|"query aggregate RO"| HMCP
    CHAT -->|"MCP Streamable RO"| BIF -->|"Bearer RO"| TR
    J3 & J4 & CHAT -->|"inferenza big-chat"| BIF
    KB -.->|"SOUL + --skill + MEMORY RO"| J3 & J4
    KB <-->|"MEMORY RW solo in chat"| CHAT
    J3 -->|"analisi post-mortem / correlazione"| TG
    J4 -->|"trend AI 5-8 righe"| TG
    CHAT <--> TG
```

---

## 3. Flusso Temporale & Regole di Attivazione

```mermaid
flowchart TD
    T09["Ogni 30 min (:09 / :39)<br/>truenas-sync-flood-tick (--no-agent)"]
    T09 --> COLLECT["Chiama executor RO -> TrueNAS SSH + OPNsense DNS"]
    COLLECT --> SAVE["Scrive diag/history-YYYY-MM.jsonl + aggiorna diag/state.json"]
    SAVE --> CHK1{"Evento CRITICAL / nuovo boot /<br/>down >=2 tick (mode != OFF)?"}
    CHK1 -->|"Sì"| ALERT1["Alert Telegram immediato (<2s, zero LLM)"]
    CHK1 -->|"No"| SIL1["Silenzio (stdout vuoto)"]

    T11["Ogni 30 min (:11 / :41)<br/>truenas-anomaly-analyst (--monitor-script)"]
    T11 --> HASH["Calcola firma stabile da state.json (no timestamp)"]
    HASH --> CHK2{"Firma cambiata?<br/>(nuovo boot, CRITICAL o WARN >=3 tick)"}
    CHK2 -->|"No (stesso hash)"| ZERO["0 chiamate LLM — costo zero, silenzio"]
    CHK2 -->|"Sì (diff rilevato)"| LLM1["Sveglia LLM (big-chat, reasoning: medium)<br/>--skill truenas-sync-flood-diag"]
    LLM1 --> TOOLS1["Interroga truenas_history (pre-crash, stats, Docker/Backup/OS)"]
    TOOLS1 --> OUT1["Invia analisi post-mortem / correlazione su Telegram"]

    T0800["Ogni giorno 08:00<br/>truenas-sync-flood-digest (--no-agent)"]
    T0800 --> OUT2["Invia tabella numerica Telegram + Email SMTP (dead-man switch)"]

    T0802["Ogni giorno 08:02<br/>truenas-daily-analyst (--script + --continuity)"]
    T0802 --> LLM2["LLM (big-chat, reasoning: low)<br/>confronta stats 24h/7g + report di ieri + MEMORY.md"]
    LLM2 --> OUT3["Invia lettura trend AI (5-8 righe) su Telegram"]
```

---

## 4. Mappa Grafica di Persistenza, Repository & Catena di Backup

```mermaid
flowchart LR
    subgraph GIT["Piano 1 — Git SSoT & Registry Immutabili"]
        REPO["GitHub: pindaroli/k8s-lab<br/>- scripts/truenas/collect_truenas_diag.py<br/>- scripts/mcp_tools.yaml<br/>- docker/homelab-executor/<br/>- docker/mcp/{docker-compose,bifrost/config}<br/>- scripts/hermes/telegram-ro/ (target)<br/>- secrets-sops/*.enc.yaml (SOPS+Age)<br/>- wiki/"]
        GHCR["GHCR (CI/CD GitHub Actions)<br/>ghcr.io/pindaroli/homelab-executor@sha256:..."]
        REPO -->|"docker-homelab-executor.yml"| GHCR
    end

    subgraph RT["Piano 2 — Runtime Live su mcp-host (VM 101, pve-fw ZFS local-zfs-nvme)"]
        MCPF["/opt/mcp-fleet/<br/>docker-compose.yaml, bifrost/config.json,<br/>.env, secrets/host-secrets/executor_ro_token"]
        HPRO["/opt/hermes/HermesMain/profiles/telegram-ro/<br/>config.yaml, .env (600), SOUL.md, skills/,<br/>scripts/, diag/*.jsonl, diag/state.json,<br/>memories/MEMORY.md, cron/, state.db"]
    end

    subgraph BK["Piano 3 — Backup Multi-Livello H24 (3 livelli indipendenti)"]
        B1["Livello 1: Locale orario (:00)<br/>hermes-backup.timer -> /opt/hermes-backup/<br/>staging/ + 24 snapshot hardlink (SQLite safe)"]
        B2["Livello 2: TrueNAS ZFS orario (:15)<br/>Rsync Task #1 -> stripe/hermesAgent<br/>Snap #7 (1W) -> Repl #3 oliraid/backup-stripe"]
        B3["Livello 3: PBS giornaliero (03:15)<br/>backup-mcp-host-daily (intera VM 101)<br/>PBS 10.10.10.100 -> /mnt/oliraid/pbs-store"]
    end

    GHCR -->|"docker compose pull/up"| MCPF
    REPO -->|"sync config + SOPS decrypt"| MCPF
    REPO -->|"sync script/SOUL/SKILL"| HPRO
    HPRO --> B1 --> B2
    RT --> B3
```

---

## 5. Registro Completo dei Punti di Persistenza & Repository

### 5.1 Piano 1 — Codice, Configurazioni e Segreti (Repository Git `pindaroli/k8s-lab`)

| Artefatto | Percorso nel Repository (`k8s-lab`) | Stato | Meccanismo di Distribuzione |
| :--- | :--- | :--- | :--- |
| **Sensore diagnostico TrueNAS** | `scripts/truenas/collect_truenas_diag.py` | Attivo (v1) → estensione v2 | Impacchettato nell'immagine `homelab-executor` via CI/CD |
| **Catalogo tool MCP/REST executor** | `scripts/mcp_tools.yaml` | Attivo | Impacchettato in `homelab-executor` (`read_only: true`) |
| **Codice & Dockerfile executor RO** | `docker/homelab-executor/` + `.github/workflows/docker-homelab-executor.yml` | Attivo | Build multi-arch → `ghcr.io/pindaroli/homelab-executor@sha256:...` |
| **Compose stack MCP & Hermes** | `docker/mcp/docker-compose.yaml` | Attivo | Sincronizzato in `/opt/mcp-fleet/docker-compose.yaml` su `mcp-host` |
| **Configurazione Bifrost (`executor_ro`)** | `docker/mcp/bifrost/config.json` + `scripts/infrastructure/sync_bifrost_mcp_mode.py` | Attivo | Sincronizzato in `/opt/mcp-fleet/bifrost/config.json` |
| **Artefatti Hermes `telegram-ro`** *(tick, digest, watcher, mini MCP `truenas_history`, `SOUL.md`, `SKILL.md`, script sync)* | `scripts/hermes/telegram-ro/` *(da creare)* | **Gap da colmare col piano** *(oggi `truenas_flood_tick.py` e `truenas_flood_digest.py` vivono solo su `mcp-host`)* | Sync dichiarativo verso `/opt/hermes/HermesMain/profiles/telegram-ro/` |
| **Backup automation Hermes** | `scripts/hermes/hermes-backup.sh` + `scripts/hermes/systemd/hermes-backup.{service,timer}` | Attivo | Installato su `mcp-host` in `/opt/hermes/bin/` e `/etc/systemd/system/` |
| **Segreti cifrati (SOPS + Age)** | `secrets-sops/homelab-executor-tokens.enc.yaml`, `secrets-sops/hermes-telegram.enc.yaml`, `secrets-sops/smtp-creds.enc.yaml` | Attivo | Proiezione runtime ([[mcp-secret-projection-pattern]]) in `/opt/mcp-fleet/` e `telegram-ro/.env` (`0600`) |
| **Documentazione & Wiki** | `wiki/workflows/hermes-truenas-diagnostic-architecture.md`, `wiki/plans/hermes-truenas-sync-flood-monitor.md`, `wiki/incidents/2026-12-22-truenas-amd-data-fabric-sync-flood-reboots.md` | Attivo | Compilato in `wiki/wiki_context.md` da `scripts/wiki/build_wiki_context.py` |

### 5.2 Piano 2 — Stato Runtime Live su `mcp-host` (`10.10.20.10`, VM `101` su `pve-fw`)

Tutto il runtime vive su storage ZFS NVMe (`local-zfs-nvme` di [[PVE_FW]]):

| Percorso su `mcp-host` | Contenuto | Chi scrive | Note di Sicurezza / Retention |
| :--- | :--- | :--- | :--- |
| `/opt/hermes/HermesMain/profiles/telegram-ro/config.yaml` | Modello `big-chat`, MCP `bifrost_ro` + `truenas_history`, `platform_toolsets.telegram` e `platform_toolsets.cron` | Deploy manuale/sync da Git | Permessi `0600`; blocca `terminal`, `file`, `skills` |
| `/opt/hermes/HermesMain/profiles/telegram-ro/.env` | `TELEGRAM_*`, `EXECUTOR_RO_TOKEN`, credenziali SMTP | Proiezione SOPS | Permessi `0600`; inaccessibile all'LLM (niente `file`/`terminal`) |
| `/opt/hermes/HermesMain/profiles/telegram-ro/SOUL.md` | Identità, lingua italiana, stile asciutto, regole anti-allucinazione | Sync da Git | Sola lettura a runtime; prefix stabile per prompt caching |
| `/opt/hermes/HermesMain/profiles/telegram-ro/skills/truenas-sync-flood-diag/SKILL.md` | Playbook diagnostico, baseline HW, false positive note (`AUXTIN0 90°C`, `expected_off`) | Sync da Git | Caricata nei cron via `--skill`; zero `skill_manage` |
| `/opt/hermes/HermesMain/profiles/telegram-ro/scripts/` | `truenas_flood_tick.py`, `truenas_flood_digest.py`, `truenas_anomaly_watch.py`, `truenas_history_mcp.py` | Sync da Git | Eseguibili solo da cron/Hermes, non modificabili dall'LLM |
| `/opt/hermes/HermesMain/profiles/telegram-ro/diag/` | `history-YYYY-MM.jsonl` + `state.json` | Solo `truenas_flood_tick.py` (`--no-agent`) | Rotazione mensile, retention **12 mesi** (~2–3 MB/mese); letto dall'LLM solo via `truenas_history` |
| `/opt/hermes/HermesMain/profiles/telegram-ro/memories/MEMORY.md` | Diario operativo di campo (test BIOS/RAM/interventi) | **Solo chat Telegram** (tool `memory`); cron in sola lettura | Stato runtime fuori da Git, protetto dai 3 livelli di backup |
| `/opt/hermes/HermesMain/profiles/telegram-ro/cron/` + `state.db` | Definizione dei 4 job cron, storico esecuzioni (`hermes cron runs`), `--continuity` e sessioni | Hermes scheduler/gateway | Database SQLite (`journal_mode: delete`), backup consistente via SQLite `.backup()` |
| `/opt/mcp-fleet/secrets/host-secrets/executor_ro_token` | Token Bearer RO montato in `homelab-executor` | Proiezione SOPS | Permessi `0400`, owner `executor` in container |

### 5.3 Piano 3 — Catena di Backup & Disaster Recovery (3 livelli già attivi)

1. **Livello 1 — Backup orario locale consistente (`mcp-host`):** `hermes-backup.timer` gira a ogni ora (`:00`) eseguendo `scripts/hermes/hermes-backup.sh`: rsync completo di `/opt/hermes/{HermesMain,common}` (inclusi `diag/`, `memories/`, `cron/`, `scripts/`), copia consistente di tutti i `*.db` tramite API Python `sqlite3.backup()`, e rotazione di **24 snapshot orari** con hardlink in `/opt/hermes-backup/hourly/`.
2. **Livello 2 — Replica oraria off-host su TrueNAS ZFS:** TrueNAS Rsync Task `#1` (minuto `:15`, pull SSH) copia `/opt/hermes-backup/staging/` sul dataset `stripe/hermesAgent` (`/mnt/stripe/hermesAgent`), protetto da Snapshot Task `#7` orario ricorsivo (`1WEEK`) e replicato su RAID-Z2 in `oliraid/backup-stripe/hermesAgent` (Replication Task `#3`).
3. **Livello 3 — Backup VM-level su Proxmox Backup Server:** job `backup-mcp-host-daily` (`03:15`) verso `pbs` (`10.10.10.100`, datastore `pbs-store` su `/mnt/oliraid/pbs-store`) dell'intera VM `101` (`mcp-host`).

### 5.4 Piano 4 — Persistenza Esterna & Residui

- **TrueNAS (`10.10.20.50`):** hook nativo `POSTINIT` `id=5` (`/mnt/oliraid/bin/check-sync-flood.py` → log `/mnt/oliraid/bin/sync-flood-check.log`). Resta sempre attivo e completamente indipendente da Hermes per la notifica immediata al boot di un `0x08000800`.
- **Mac Studio (`10.10.20.100`):** storico pre-migrazione in `scratch/truenas-sync-flood-history.jsonl` e `scratch/truenas-sync-flood-state.json` (fallback/archivio locale fino al cutover G5 del piano [[hermes-truenas-sync-flood-monitor]]).

---

## 6. Riepilogo Decisioni di Design & Perimetro Dati

| # | Decisione | Valore Confermato |
| :- | :--- | :--- |
| D1 | Modello di integrazione | **Ibrido completo:** raccolta/alert critici deterministici (`--no-agent`) + agente su anomalie, trend `08:02` e chat Telegram |
| D2 | Accesso storico & sicurezza | Mini MCP locale `stdio` RO (`truenas_history`, confinato a `diag/`) + blocco esplicito `platform_toolsets.cron` |
| D3 | Job Cron (4 disaccoppiati) | `truenas-sync-flood-tick` (`:09`/`:39`, `--no-agent`), `truenas-anomaly-analyst` (`:11`/`:41`, `--monitor-script`), `truenas-sync-flood-digest` (`08:00`, `--no-agent` + SMTP), `truenas-daily-analyst` (`08:02`, `--script` + `--continuity`) |
| D4 | Conoscenza & Memoria | `SOUL.md` + `SKILL.md` da Git (RO, zero `skill_manage`); `MEMORY.md` scrivibile **solo** da chat Telegram, RO nei cron |
| D5 | Routing LLM & Reasoning | `big-chat` via Bifrost (locale Mac Studio `qwen4-35b` → fallback H24 `deepseek-flash`), `--reasoning-effort low` (`08:02`) / `medium` (anomalie) |
| D6 | Trigger Analista Anomalie | Nuovo `boot_id`, evento CRITICAL (ZFS, servizi/systemd failed, EDAC, UPS, TrueNAS down ≥2 tick con `declared_mode ≠ OFF`, backup falliti abilitati, Docker down/OOM/restart-loop), oppure WARN persistente ≥3 tick (~1,5h) |
| D7 | Perimetro Dati (Schema v2, no SMART) | Oltre ai dati sync-flood/HW/ZFS/UPS già presenti: `backup_tasks` (`replication`, `rsync`, `cloudsync`, `snapshot`, `core.get_jobs` falliti 24h), `docker_containers` (`status`, `health`, `restart_count` + delta, `oom_killed`, `exit_code`), `os_health` (`systemctl --failed`, `s3d`/`nut-server`, uso `/`, `journalctl -p err` filtrati) |

---

## Relazioni Architetturali
- Piano Strato 1 (attivo): [[hermes-truenas-sync-flood-monitor]]
- Incidente di riferimento: [[2026-12-22-truenas-amd-data-fabric-sync-flood-reboots]]
- Entità coinvolte: [[TrueNAS]], [[Bifrost]], [[PVE_FW]], [[MCP_Platform]], [[OPNsense]]
- Pattern adottati: [[hierarchical-automation-alerting-pattern]], [[script-to-mcp-tool-schema-pattern]], [[mcp-secret-projection-pattern]]
