---
title: "Workflow & Architettura: Raccolta Dati e Diagnosi Agentica TrueNAS su Hermes"
last_updated: "2026-12-27"
revision: 2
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
  - "#gitops"
  - "#backup"
provenance:
  - "wiki/plans/hermes-truenas-agentic-diagnostics.md"
  - "wiki/plans/hermes-truenas-sync-flood-monitor.md"
  - "wiki/incidents/2026-12-22-truenas-amd-data-fabric-sync-flood-reboots.md"
  - "scripts/truenas/collect_truenas_diag.py"
  - "scripts/hermes/hermes-backup.sh"
  - "scripts/mcp_tools.yaml"
  - "docker/homelab-executor/"
  - "docker/mcp/docker-compose.yaml"
  - "docker/mcp/bifrost/config.json"
---

# Architettura: Raccolta Dati e Diagnosi Agentica TrueNAS su Hermes

> [!NOTE]
> **Stato (`2026-12-27`, rev. 2):** **Design Target post Red-Team**, istanza TrueNAS del pattern [[hermes-external-monitor-pattern]] (`draft`). Implementazione in due piani sequenziali: **Piano A** [[hermes-external-monitor-foundation]] (**completato e archiviato il `2026-12-27`**) → **Piano B** [[hermes-truenas-agentic-diagnostics]] (rev. 3, funzionalità TrueNAS v2).
> - **Già attivo (post Piano A):** Strato 1 deterministico su `mcp-host` (`10.10.20.10`), `homelab-executor` 1.2 (`executor-ro`, `http_surface`, `tmpfs /home/executor-ro`), identità TrueNAS `diag-ro` senza password + wrapper root `/mnt/stripe/diag-bin/truenas-diag-root-probe`, `hermes-main` pinnato per `RepoDigest`, Profile Distribution GitOps `telegram-ro` (`deploy-telegram-ro.sh`, `diag/truenas/`, `diag/.diag.lock`, 16 `agent.disabled_toolsets`, `platform_toolsets.cron: []`), backup L1 su SATA `scsi1` + `vzdump` settimanale `local-sata-dump` senza `.env`.
> - **Target residuo (Piano B):** sensore Schema v2 con redazione (estensione wrapper a Docker + journal 35m), nuove regole v2, WARN streak + `signature.txt`, MCP `history`/`notes`, Strato 2 agentico (`anomaly-analyst`, `daily-analyst`, skill `lab-topology`/`truenas-diag`).
> Le sezioni marcate *(target)* descrivono lo stato a piano completato.

---

## 1. Principi Architetturali

1. **Modello ibrido disaccoppiato.**
   - **Strato 1 — Deterministico** (`--no-agent`, 0 LLM): raccoglie ogni 30 minuti, scrive lo storico, invia gli alert critici e il digest/dead-man switch delle `08:00` (Telegram + SMTP). Non dipende mai da un LLM.
   - **Strato 2 — Agentico** (LLM `big-chat` via [[Bifrost]]): lavora *a valle* dello Strato 1 (analisi anomalie, trend giornaliero, chat Telegram) e non può bloccare gli alert né scrivere file di sistema.
2. **Git come unica fonte di verità (GitOps).** Su `mcp-host` e TrueNAS esistono solo **proiezioni** di Git (immagine GHCR pinnata per digest, Hermes Profile Distribution, segreti SOPS, script provisionati con verifica hash) e **dati**. Nessuna logica vive solo a runtime.
3. **Una sola implementazione per responsabilità.**
   - `collect_truenas_diag.py` = **solo sensore** stateless (nessuna valutazione, nessuna notifica).
   - `truenas_flood_tick.py` = **unica** implementazione delle regole d'allerta.
4. **Minimo privilegio reale, non dichiarativo.**
   - Il processo HTTP dell'executor gira come `executor-ro` e non vede la chiave SSH master né la chiave age SOPS.
   - Su TrueNAS il sensore usa l'utente non-root e senza password `diag-ro`, con **un solo** comando `sudo` senza argomenti (`/mnt/stripe/diag-bin/truenas-diag-root-probe`, catena di directory tutta `root:root`).
   - Nei cron agentici il confine è `agent.disabled_toolsets` (non allargabile da `enabled_toolsets` per-job) + allowlist esplicita per job.
5. **Telemetria come dato non fidato.** Redazione dei soli segreti alla fonte; il resto (IP, hostname, codici HW, nomi) resta integro per la diagnosi. `SOUL.md` istruisce l'agente a trattare la telemetria come dato, mai come istruzione.
6. **Backup indipendente da TrueNAS.** Esiste sempre una copia dei dati ≤1h su un disco fisico diverso dall'NVMe di `pve-fw` e **non** su TrueNAS.

---

## 2. Schema Grafico End-to-End *(target)*

```mermaid
flowchart LR
    subgraph TN["TrueNAS Bare-Metal (10.10.20.50)"]
        DRO["Utente diag-ro (non-root, senza password)<br/>gruppo truenas_readonly_administrators<br/>sudo: solo truenas-diag-root-probe (no args)"]
        SEN["Sensore remoto Schema v2<br/>core: sync flood, HW, ZFS, EDAC, UPS<br/>best-effort: backup, Docker, OS<br/>deadline per sezione + redazione"]
        POST["POSTINIT id=5 (autonomo, da Git)<br/>/mnt/oliraid/bin/check-sync-flood.py"]
        DRO --> SEN
    end

    OPN["OPNsense Unbound (10.10.20.1)<br/>home-internal -> declared_mode"]

    subgraph MCPHOST["VM 101 mcp-host (10.10.20.10, pve-fw)"]
        subgraph EXEC["homelab-executor (GHCR digest)"]
            EXRO["uvicorn come executor-ro (:8000)<br/>HTTP: solo tool http_surface + Bearer RO<br/>chiave SSH diag-ro"]
            EXRW["go.py via SSH :2222 come executor<br/>chiave master + age (invisibili a executor-ro)"]
        end
        TR["mcp-traefik (:8100)<br/>/executor"]
        BIF["Bifrost (:4000)<br/>client MCP executor_ro<br/>LLM big-chat: Mac Studio -> DeepSeek H24"]

        subgraph HERMES["hermes-main (digest pinnato) — profilo telegram-ro = Profile Distribution"]
            subgraph L1["Strato 1: Deterministico (0 LLM)"]
                J1["truenas-sync-flood-tick<br/>:09 / :39"]
                J2["truenas-sync-flood-digest<br/>08:00"]
            end
            DIAG[("diag/SISTEMA/<br/>history-YYYY-MM.jsonl, state.json,<br/>signature.txt, field-notes.jsonl")]
            HMCP["MCP stdio history (RO, param system)<br/>confinato a diag/SISTEMA/ + skills/"]
            NMCP["MCP stdio notes<br/>solo add_field_note (append)"]
            subgraph L2["Strato 2: Agentico (LLM)"]
                J3["anomaly-analyst<br/>:11 / :41 (--monitor-script)"]
                J4["daily-analyst<br/>08:02 (--script + continuita)"]
                CHAT["Chat Telegram<br/>bifrost_ro + history + notes"]
            end
            KB["SOUL.md + skill lab-topology + truenas-diag<br/>(da Git, RO) - memory disattivata"]
        end
    end

    TG["Telegram Bot dedicato"]
    SMTP["Email SMTP (digest 08:00)"]

    J1 -->|"REST + Bearer RO"| TR --> EXRO
    EXRO -->|"SSH diag-ro (restrict, from=10.10.20.10)"| DRO
    EXRO -->|"dig home-internal"| OPN
    J1 -->|"flock + append JSONL + state + firma"| DIAG
    J1 -->|"alert CRITICAL"| TG
    J2 -->|"legge 24h"| DIAG
    J2 --> TG
    J2 --> SMTP
    DIAG --> HMCP
    NMCP -->|"append"| DIAG
    J3 -->|"firma invariata = 0 LLM"| DIAG
    J3 & J4 & CHAT --> HMCP
    CHAT --> NMCP
    CHAT -->|"MCP Streamable RO"| BIF --> TR
    J3 & J4 & CHAT -->|"inferenza"| BIF
    KB -.-> J3 & J4 & CHAT
    J3 & J4 --> TG
    CHAT <--> TG
```

---

## 3. Flusso Temporale & Regole di Attivazione *(target)*

```mermaid
flowchart TD
    T09["Ogni 30 min (:09 / :39)<br/>truenas-sync-flood-tick (--no-agent)"]
    T09 --> COLLECT["executor-ro -> SSH diag-ro -> sensore v2<br/>(core first, sezioni v2 best-effort)"]
    COLLECT --> LOCK["flock diag/.diag.lock"]
    LOCK --> SAVE["append JSONL + state.json atomico<br/>+ diag/SISTEMA/signature.txt (solo chiavi, max 4 cambi/6h)"]
    SAVE --> CHK1{"CRITICAL nuovo / nuovo boot /<br/>down >=2 tick (mode != OFF) /<br/>root_probe_sha256 errato?"}
    CHK1 -->|"Si"| ALERT1["Alert Telegram immediato (0 LLM)"]
    CHK1 -->|"No"| SIL1["Silenzio (stdout vuoto)"]

    T11["Ogni 30 min (:11 / :41)<br/>anomaly-analyst"]
    T11 --> HASH["monitor-script: firma combinata di tutti i diag/*/signature.txt"]
    HASH --> CHK2{"Firma cambiata?"}
    CHK2 -->|"No"| ZERO["0 chiamate LLM"]
    CHK2 -->|"Si"| LLM1["big-chat (reasoning medium)<br/>toolset: solo history"]
    LLM1 --> OUT1["Analisi post-mortem / correlazione su Telegram"]

    T0800["08:00 truenas-sync-flood-digest (--no-agent)"] --> OUT2["Tabella Telegram + email SMTP (dead-man switch)"]
    T0802["08:02 daily-analyst"] --> LLM2["big-chat (reasoning low)<br/>stats 24h/7g + report di ieri + field-notes"]
    LLM2 --> OUT3["Trend AI 5-8 righe su Telegram"]

    USER["Utente in chat Telegram"] -->|"es. 'oggi SOC a 1,025 V'"| NOTE["add_field_note -> diag/SISTEMA/field-notes.jsonl<br/>(append-only, timestamp, redatto)"]
```

### Regole deterministiche Schema v2 (tick)
| Segnale | Classe |
| :--- | :--- |
| Nuovo `boot_id` con `0x08000800` | CRITICAL (una volta per boot) |
| ZFS degradato, EDAC, UPS non OL, servizi core inattivi | CRITICAL |
| Backup task **abilitato** in `FAILED`/`ERROR` (disabilitato → ignorato) | CRITICAL |
| Container non `running`, `unhealthy`, `oom_killed` | CRITICAL |
| Restart-loop: ≥3 restart in 1h sullo **stesso** id (cambio id / reboot → nessun alert) | CRITICAL |
| `systemctl --failed` fuori baseline | CRITICAL |
| `root_probe_sha256` ≠ atteso (drift del wrapper su TrueNAS) | CRITICAL |
| TrueNAS giù ≥2 tick con `declared_mode ≠ OFF` | CRITICAL (ripetuto ogni 2h) |
| `/` ≥ 85%, soglie termiche, MemAvail < 12%, errori kernel HW | WARN (digest; analista se ≥3 tick) |

---

## 4. Modello di Deploy GitOps *(target)*

```mermaid
flowchart LR
    subgraph GIT["GitHub pindaroli/k8s-lab"]
        D1["scripts/hermes/telegram-ro/<br/>distribution.yaml, config.yaml, SOUL.md,<br/>skills/, scripts/, cron/jobs.json"]
        D2["scripts/truenas/collect_truenas_diag.py<br/>scripts/mcp_tools.yaml<br/>docker/homelab-executor/"]
        D3["scripts/truenas/diag-ro/<br/>provision_diag_ro.py + truenas-diag-root-probe<br/>scripts/truenas/postinit/check-sync-flood.py"]
        D4["secrets-sops/*.enc.yaml"]
        D5["ansible/playbooks/infrastructure/<br/>pve_fw_hermes_backup.yml"]
    end
    GHCR["GHCR homelab-executor@sha256"]
    D2 -->|"CI/CD"| GHCR
    GHCR -->|"compose pinnato"| EX["homelab-executor"]
    D1 -->|"deploy-telegram-ro.sh: rsync -> /opt/hermes/dist (ro)<br/>hermes profile update --force-config"| HP["profilo telegram-ro"]
    D3 -->|"provision --check / --apply (midclt)"| TNS["TrueNAS: diag-ro, gruppo RO, sudoers, wrapper"]
    D4 -->|"proiezione SOPS"| SEC["host-secrets, .env profilo"]
    D5 -->|"ansible-playbook"| PVE["pve-fw: disco SATA VM 101, vzdump<br/>mcp-host: hermes-backup"]
```

**Proprietà della Profile Distribution (Hermes `v1.0.8`, verificate nel codice):**
- File di proprietà della distribuzione: `SOUL.md`, `config.yaml` (sovrascritto **solo** con `--force-config`, sempre usato), `skills/`, `scripts/` (dichiarato in `distribution_owned`), `cron/jobs.json`, `distribution.yaml`.
- `cron/jobs.json` viene **fuso per id**: aggiorna i campi di definizione (`JOB_DEFINITION_FIELDS`) e preserva lo stato dello scheduler (`next_run_at`, `fire_claim`, `repeat.completed`, `last_*`).
- Mai toccati: `memories/`, `sessions/`, `workspace/`, `home/`, `backups/`, `cache/`, `.env`, `state.db`, `cron/executions.db`.
- Limiti gestiti: job/skill **orfani non rimossi** (contati da `deploy-telegram-ro.sh --check`); job **nuovi importati in pausa** (`hermes cron resume` esplicito).
- Id stabili: `2d3c6750ed00` (tick), `33b32262b297` (digest), `c0ffee000001` (anomaly-analyst), `c0ffee000002` (daily-analyst).

**Ricostruzione di `mcp-host` da zero:** `docker compose up -d` (immagini pinnate) → proiezione SOPS → `hermes profile install /opt/dist/telegram-ro --force -y` → restore di `diag/` e dei `*.db` da L1/L2 → `hermes cron resume` dei 4 id. RTO obiettivo **< 30 min**, verificato con un drill di restore.

---

## 5. Registro dei Punti di Persistenza

### 5.1 Git (`pindaroli/k8s-lab`)

| Artefatto | Percorso | Distribuzione |
| :--- | :--- | :--- |
| Sensore stateless TrueNAS (Schema v2) | `scripts/truenas/collect_truenas_diag.py` | Immagine `homelab-executor` (GHCR, digest) |
| Catalogo tool executor (`read_only`, `http_surface`) | `scripts/mcp_tools.yaml` | Immagine `homelab-executor` |
| Codice executor (utenti `executor`/`executor-ro`) | `docker/homelab-executor/` + `.github/workflows/docker-homelab-executor.yml` | GHCR multi-arch |
| Compose stack (executor e Hermes pinnati per digest) | `docker/mcp/docker-compose.yaml` | `/opt/mcp-fleet/docker-compose.yaml` |
| Configurazione Bifrost (`executor_ro`) | `docker/mcp/bifrost/config.json` | `/opt/mcp-fleet/bifrost/config.json` |
| **Distribuzione Hermes `telegram-ro`** | `scripts/hermes/telegram-ro/` (+ `tests/`, non distribuiti) | `deploy-telegram-ro.sh` → `hermes profile update` |
| Provisioning TrueNAS `diag-ro` + wrapper root | `scripts/truenas/diag-ro/` | `provision_diag_ro.py --apply` (API `midclt`) |
| Hook `POSTINIT` sync flood | `scripts/truenas/postinit/check-sync-flood.py` | Verifica hash in `provision_diag_ro.py --check` |
| Backup automation Hermes | `scripts/hermes/hermes-backup.sh` + `scripts/hermes/systemd/` | Playbook `pve_fw_hermes_backup.yml` |
| Backup infrastrutturale `pve-fw` | `ansible/playbooks/infrastructure/pve_fw_hermes_backup.yml` | Ansible |
| Segreti | `secrets-sops/homelab-executor-tokens.enc.yaml`, `hermes-telegram.enc.yaml`, `smtp-creds.enc.yaml`, **`truenas-diag-ro.enc.yaml`** (solo chiavi ed25519 di `diag-ro`, nessuna password) | Proiezione runtime ([[mcp-secret-projection-pattern]]) |

### 5.2 Runtime su `mcp-host` (VM 101, `local-zfs-nvme` di [[PVE_FW]])

| Percorso | Contenuto | Chi scrive | Classe |
| :--- | :--- | :--- | :--- |
| `/opt/hermes/dist/telegram-ro/` (montato `:ro` in `/opt/dist`) | Copia esatta della distribuzione Git | `deploy-telegram-ro.sh` | Proiezione |
| `profiles/telegram-ro/{config.yaml,SOUL.md,skills/,scripts/,distribution.yaml}` | Logica e configurazione | Solo `hermes profile update` | Proiezione (drift check = 0) |
| `profiles/telegram-ro/cron/jobs.json` | Definizioni (da Git) + stato scheduler | Distribuzione + scheduler | Misto, gestito da Hermes |
| `profiles/telegram-ro/.env` (`0600`) | `TELEGRAM_*`, `EXECUTOR_RO_TOKEN`, `BIFROST_API_KEY`, `SMTP_*` | Proiezione SOPS | Segreto (**escluso dai backup**) |
| `profiles/telegram-ro/diag/<sistema>/history-YYYY-MM.jsonl` | Storico (~5,4 KB/record, **~8 MB/mese**), retention 12 mesi | Solo tick | Dato |
| `profiles/telegram-ro/diag/<sistema>/state.json`, `signature.txt` | Stato dedupe/streak, firma per l'analista | Solo tick (sotto `flock`) | Dato |
| `profiles/telegram-ro/diag/<sistema>/field-notes.jsonl` | Diario test HW/BIOS (append-only) | Solo `add_field_note` (chat) | Dato |
| `profiles/telegram-ro/{state.db,cron/executions.db}` | Sessioni, esecuzioni cron, incidenti | Hermes | Dato (backup `sqlite3.backup()`) |
| `/opt/mcp-fleet/secrets/host-secrets/{executor_ro_token,diag_ro_id_ed25519}` (`0400`) | Token RO, chiave privata `diag-ro` | Proiezione SOPS | Segreto |
| `/opt/hermes-backup/` | L1: staging + 24 snapshot orari | `hermes-backup.timer` | Backup (disco `scsi1` su `local-zfs-sata`) |

### 5.3 Persistenza su TrueNAS (`10.10.20.50`)

| Elemento | Dettaglio | Gestione |
| :--- | :--- | :--- |
| Utente/gruppo `diag-ro` | Gruppo primario `diag-ro` + gruppo built-in `truenas_readonly_administrators` (`id 41`, gid `951`, abilita `midclt` in sola lettura); **`password_disabled: true`**, `ssh_password_enabled: false`, `smb: false`; `sshpubkey` con `restrict,from="10.10.20.10"`; home `/mnt/stripe/homes/diag-ro` (`0700`) | `provision_diag_ro.py` (DB middleware, persistente) |
| Privilegio | Nessuna modifica al privilegio built-in id `2`: l'accesso RO deriva dall'appartenenza al gruppo `truenas_readonly_administrators`. `systemd-journal` (gid `102`) **non è usabile**: built-in e immutabile su TrueNAS 27 | — |
| Sudoers | `sudo_commands_nopasswd: ["/mnt/stripe/diag-bin/truenas-diag-root-probe \"\""]` (nessun argomento) | `provision_diag_ro.py` |
| Wrapper root | `/mnt/stripe/diag-bin/truenas-diag-root-probe` (`root:root 0755`, catena `/` → `/mnt/stripe` → `diag-bin` tutta `0:0` senza bit `022`; mai sotto `/mnt/oliraid`, che è `0777`). Piano A: 4 letture `journalctl` v1; Piano B: + `docker_containers` (soli `name`, `id[:12]`, `state`, `health`, `restart_count`, `oom_killed`, `exit_code`, `started_at`) e `journal_err_35m` redatto | Da Git, `sha256` verificato da `provision_diag_ro.py --check` e riportato dal sensore |
| `POSTINIT` id `5` | `/mnt/oliraid/bin/check-sync-flood.py` → `sync-flood-check.log` (`0644`); notifica autonoma al boot | Da Git, verifica hash |
| Accessi senza root usati dal sensore | `zpool status` (`/dev/zfs` `0666`), `midclt` (gruppo RO), lettura di `sync-flood-check.log` (`0644`), `sensors`, `upsc`, sysfs EDAC, `systemctl`, `df`; il journal passa **solo** dal wrapper | — |

### 5.4 Catena di Backup & Disaster Recovery *(target)*

```mermaid
flowchart LR
    LIVE[("Dato live<br/>NVMe pve-fw (zfs-nvme)")]
    B1[("L1 orario :00<br/>/opt/hermes-backup<br/>SSD SATA pve-fw (zfs-sata)<br/>24 snapshot, .env esclusi")]
    B2[("L2 orario :15<br/>TrueNAS stripe/hermesAgent<br/>Snap #7 + Repl #3 oliraid")]
    B3[("L3 giornaliero 03:15<br/>PBS (VM su TrueNAS)<br/>pbs-store su oliraid")]
    B4[("L4 settimanale dom 04:00<br/>vzdump locale VM 101<br/>local-sata-dump su zfs-sata")]
    LIVE -->|"hermes-backup.sh (flock diag + sqlite backup)"| B1
    B1 -->|"Rsync Task #1 pull"| B2
    LIVE -->|"VM-level"| B3
    LIVE -->|"VM-level, indipendente da PBS/TrueNAS"| B4
```

| Livello | Dove | Dipende da TrueNAS | Protegge da |
| :--- | :--- | :--- | :--- |
| L1 orario | SSD SATA di `pve-fw` (disco `scsi1` di VM 101, `backup=0`) | No | Errori logici, guasto NVMe |
| L2 orario | `stripe/hermesAgent` → `oliraid/backup-stripe/hermesAgent` | Sì | Perdita totale di `pve-fw` |
| L3 giornaliero | PBS `10.10.10.100` (**VM ospitata da TrueNAS**), `pbs-store` | Sì (calcolo e storage) | Perdita di `pve-fw` (con TrueNAS acceso) |
| L4 settimanale | `vzdump` su `local-sata-dump` (`pve-fw`), `keep-last=4` | No | Guasto NVMe con TrueNAS giù; ricostruzione VM con `qmrestore` |

| Scenario | RPO | RTO |
| :--- | :--- | :--- |
| Errore logico / file corrotto | ≤ 1h (L1) | < 15 min |
| Guasto NVMe `pve-fw`, TrueNAS sano | ≤ 1h | < 1h (L4 + dati L1) |
| Guasto NVMe durante crash-loop TrueNAS | ≤ 1h (L1 SATA) | < 1h, senza TrueNAS |
| Perdita totale `pve-fw` | ≤ 1h (L2) | ore (nuovo host + PBS) |
| Perdita contemporanea `pve-fw` + TrueNAS | non coperto (off-site fuori perimetro) | — |

**Coerenza:** tick, lettori e `hermes-backup.sh` condividono `diag/.diag.lock` (`flock` su bind mount, stesso kernel); `state.json` è scritto in modo atomico; i lettori JSONL saltano un'eventuale ultima riga troncata; i `*.db` sono copiati con `sqlite3.backup()`. I `.env` non entrano nei backup e si ricostruiscono da SOPS.

### 5.5 Residui Esterni
- **Mac Studio (`10.10.20.100`):** storico pre-migrazione `scratch/truenas-sync-flood-history.jsonl` / `-state.json` (archivio). Il path legacy di valutazione/notifica di `collect_truenas_diag.py` viene **rimosso** (solo sensore).

---

## 6. Riepilogo Decisioni di Design

| # | Decisione | Valore |
| :- | :--- | :--- |
| D1 | Modello di integrazione | Ibrido: alert critici deterministici (`--no-agent`) + agente su anomalie, trend `08:02`, chat |
| D2 | Accesso allo storico | MCP locali `stdio` generici: `history` (RO, parametro `system`, confinato a `diag/<sistema>/` + `skills/`) e `notes` (solo append) |
| D3 | Job cron | 4 job disaccoppiati (tick, anomaly-analyst, digest, daily-analyst), definiti in `cron/jobs.json` della distribuzione |
| D5 | Routing LLM | `big-chat` (Mac Studio → fallback H24 `deepseek-flash`), reasoning `low`/`medium` |
| D6 | Trigger analista | Nuovo boot, CRITICAL nuovo, WARN ≥3 tick; firma su sole chiavi; ≤4 risvegli/6h |
| D7 | Perimetro dati Schema v2 | `backup_tasks` (campi selezionati, mai `arguments`), `docker_containers` (solo wrapper), `os_health` (journal aggregato per unit, max 10 righe da 300 caratteri) |
| R1 | GitOps Hermes | Hermes Profile Distribution nativa |
| R2 | Backup | L1 su SSD SATA + `vzdump` settimanale locale; off-site fuori perimetro |
| R3 | Identità | `diag-ro` (TrueNAS, non-root, senza password, gruppo `truenas_readonly_administrators`, 1 wrapper sudo senza argomenti in `/mnt/stripe/diag-bin/`) + `executor-ro` (container, `tmpfs /home/executor-ro`); chiavi in SOPS; provisioning idempotente |
| R4 | Diario test HW | `diag/<sistema>/field-notes.jsonl` append-only via `add_field_note`; `memory` disattivata |
| R5 | LLM cloud | Ammesso, con redazione dei soli segreti alla fonte |
| R6 | Path legacy | Rimosso: `collect_truenas_diag.py` solo sensore |
| R7 | Segreti nei backup | `.env` esclusi, ricostruiti da SOPS |

### Rischi residui accettati
- Profilo Hermes `default` con pieni poteri e Bifrost `:4000/mcp` non autenticato in LAN (il filtro `x-bf-mcp-include-clients` è un header lato client).
- Il gateway `telegram-ro` gira come `hermes` (`uid=1000`) nello stesso container del profilo `default`, dove kubeconfig/talosconfig sono leggibili da quell'utente: mitigato da `agent.disabled_toolsets` (16 toolset), `platform_toolsets.cron: []` fino ai job agentici e MCP confinati per codice. Tutti i deploy `hermes profile|cron` si eseguono come `-u hermes`, mai come `root`.
- Telemetria non segreta (IP, hostname, nomi) verso LLM cloud.

---

## Relazioni Architetturali
- Pattern: [[hermes-external-monitor-pattern]]
- Piano A (fondazione): [[hermes-external-monitor-foundation]]
- Piano B (modulo TrueNAS v2): [[hermes-truenas-agentic-diagnostics]]
- Piano Strato 1 (attivo): [[hermes-truenas-sync-flood-monitor]]
- Incidente di riferimento: [[2026-12-22-truenas-amd-data-fabric-sync-flood-reboots]]
- Entità coinvolte: [[TrueNAS]], [[Bifrost]], [[PVE_FW]], [[MCP_Platform]], [[OPNsense]]
- Pattern adottati: [[hierarchical-automation-alerting-pattern]], [[script-to-mcp-tool-schema-pattern]], [[mcp-secret-projection-pattern]]
