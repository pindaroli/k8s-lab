---
title: "Piano B: Modulo TrueNAS v2 su Hermes External Monitor (Schema v2, regole v2, MCP storico/note, analisi agentica trasversale)"
type: plan
status: draft
revision: 3
certified_for_ai: true
created_at: 2026-12-27
last_updated: 2026-12-27
tags:
  - "#plan"
  - "#hermes"
  - "#truenas"
  - "#homelab-executor"
  - "#bifrost"
  - "#monitoring"
  - "#security"
provenance:
  - "wiki/patterns/hermes-external-monitor-pattern.md"
  - "wiki/plans/hermes-external-monitor-foundation.md"
  - "wiki/workflows/hermes-truenas-diagnostic-architecture.md"
  - "wiki/plans/hermes-truenas-sync-flood-monitor.md"
  - "wiki/incidents/2026-12-22-truenas-amd-data-fabric-sync-flood-reboots.md"
  - "scripts/truenas/collect_truenas_diag.py"
---

# Piano B (rev. 3): Modulo TrueNAS v2 su Hermes External Monitor

> [!WARNING]
> **Stato: `draft` rev. 3.** La rev. 2 (post red-team) è stata **divisa**: le parti di piattaforma (import in Git, backup indipendente, identità `executor-ro`/`diag-ro`, Profile Distribution, motore generico) sono passate al **Piano A** [[hermes-external-monitor-foundation]]. Questo piano contiene **solo le funzionalità nuove** ed è la prima applicazione del pattern [[hermes-external-monitor-pattern]].
>
> **Allineamento:** riallineato al Piano A **rev. 2** (wrapper `truenas-diag-root-probe` in `/mnt/stripe/diag-bin/`, `diag-ro` senza password nel gruppo `truenas_readonly_administrators`, dati già in `diag/truenas/`, WARN streak/firma/raggruppamento rimandati a B2).
>
> **Prerequisito bloccante:** gate GA3 del Piano A — **SUPERATO (`2026-12-27`, Piano A archiviato)**. Il piano va **riletto e rifinito sul codice reale prodotto da A**, poi sottoposto a revisione red-team (skill `consulto-piano`) prima dell'esecuzione.

---

## 1. Obiettivo & Decisioni

### 1.1 Obiettivo
Sulla fondazione del Piano A:
1. estendere la telemetria TrueNAS (senza SMART) a **backup falliti**, **container Docker** (`/mnt/stripe/truenas-docker`) e **anomalie OS**;
2. aggiungere lo **Strato 2 agentico** trasversale (analisi anomalie, trend 08:02, chat Telegram) senza toccare il percorso d'allerta deterministico;
3. a fine piano, estrarre dal codice funzionante la skill `hermes-monitor-onboarding` e portare il pattern ad `active`.

### 1.2 Decisioni (rev. 1 `/grill-me`, rev. 2 red-team, `/grill-me` pattern)

| # | Area | Decisione |
| :- | :--- | :--- |
| D1 | Ruolo LLM | Alert critici e digest deterministici (`--no-agent`); LLM solo su anomalie, trend `08:02`, chat. |
| D5 | Modello | `big-chat` via [[Bifrost]] (`qwen` locale Mac Studio → fallback H24 `deepseek-flash`), `reasoning` `low` (daily) / `medium` (anomalie). |
| D6 | Trigger analista | Nuovo epoch (`boot_id`), CRITICAL nuovo, WARN ≥3 tick; firma combinata su sole chiavi; ≤4 risvegli/6h. |
| D7 | Perimetro Schema v2 | `backup_tasks`, `docker_containers`, `os_health` (§3, Fase B1). |
| R4 | Diario test HW | `diag/truenas/field-notes.jsonl` append-only via `add_field_note`; `memory` disattivata (già in A). |
| R5 | LLM cloud | Ammesso con redazione dei soli segreti alla fonte (§1.3). |
| P-I4 | Strato agentico | **Un solo** `anomaly-analyst` e **un solo** `daily-analyst` trasversali; skill `lab-topology` sempre caricata; playbook di sistema statici finché ≤ 30 KB totali. |

### 1.3 Redazione e capacità diagnostica (R5)
Si rimuove **solo materiale segreto** (password, token, chiavi, `Authorization`, credenziali in URL `user:pass@`, variabili `*_KEY|*_TOKEN|*_SECRET|*_PASSWORD=`). Restano intatti timestamp, unit, priorità, codici HW (`MCE`, `AER`, `EDAC`, `nvme`, `mpt2sas`, reset reason), IP, hostname, percorsi, nomi di dataset/task/container, exit code, conteggi. Le righe complete restano nel journal di TrueNAS per l'analisi manuale. Righe journal testuali troncate a 300 caratteri (le righe kernel HW già filtrate restano integrali).

### 1.4 Cosa fornisce già il Piano A (non ripetuto qui)
Allineato al Piano A **rev. 2** (post red-team):
- distribuzione `scripts/hermes/telegram-ro/` deployata come `hermes` (`uid=1000`) con `deploy-telegram-ro.sh --check` (0 drift, 0 orfani, 0 file `uid != 1000`);
- envelope + `from_v1()` + `normalize_record()` (lettura trasparente di record v1 e v2+);
- `common/engine.py` v1: dedupe con `scope` `epoch`/`condition` (bugfix reset chiavi di stato), down, cooldown, recovery, `notify_immediate`, hook di formattazione, lock unico **`diag/.diag.lock`** — **senza** WARN streak, firma e raggruppamento (aggiunti in B2/B4);
- `truenas/rules.py` + `truenas/digest.py` v1; dati **già migrati in `diag/truenas/`**;
- utente TrueNAS `diag-ro` senza password (`password_disabled: true`), nel gruppo built-in `truenas_readonly_administrators` (gid `951`), home `/mnt/stripe/homes/diag-ro`, unico wrapper root senza argomenti **`/mnt/stripe/diag-bin/truenas-diag-root-probe`** (in A: solo le 4 letture `journalctl` v1, perché `systemd-journal` è un gruppo built-in immutabile su TrueNAS 27);
- `executor-ro` + `http_surface` + `tmpfs /home/executor-ro`;
- `agent.disabled_toolsets` (16 toolset) e `platform_toolsets.cron: []`;
- backup L1 su SATA + `vzdump`, `.env` esclusi e bonificati; Hermes pinnato per `RepoDigest`.

---

## 2. Mappa dei File

| Percorso | Op. | Scopo |
| :--- | :--- | :--- |
| `scripts/truenas/collect_truenas_diag.py` | Modifica | Envelope nativo `schema_version: 2`, sezioni v2 con deadline, redazione, `probe_hashes.truenas_diag_root_probe` |
| `scripts/truenas/diag-ro/truenas-diag-root-probe` + `provision_diag_ro.py` | Modifica | Estensione del wrapper a `docker_containers` e `journal_err_35m`; nuovo `sha256` atteso; ri-provisioning `--apply` |
| `docker/homelab-executor/VERSION` | Modifica | Minor bump (Schema v2) |
| `docker/mcp/docker-compose.yaml` | Modifica | Nuovo digest executor |
| `scripts/hermes/telegram-ro/scripts/truenas/rules.py` | Modifica | Regole v2 |
| `scripts/hermes/telegram-ro/scripts/common/engine.py` | Modifica | WARN streak, `signature.txt` con rate-limit, raggruppamento multi-sistema (rimandati da A) |
| `scripts/hermes/telegram-ro/scripts/common/history_mcp.py` | Nuovo | MCP `stdio` RO generico (parametro `system`) |
| `scripts/hermes/telegram-ro/scripts/common/notes_mcp.py` | Nuovo | MCP `stdio` solo-append `add_field_note(system, text, category)` |
| `scripts/hermes/telegram-ro/scripts/common/daily_context.py`, `anomaly_watch.py` | Nuovo | `--script` del daily e `--monitor-script` dell'analista (firma combinata) |
| `scripts/hermes/telegram-ro/skills/lab-topology/SKILL.md` | Nuovo | Dipendenze tra sistemi (da `rete.json`/`storage.json`/entità wiki) |
| `scripts/hermes/telegram-ro/skills/truenas-diag/SKILL.md` | Nuovo | Playbook TrueNAS (≤ 6 KB) |
| `scripts/hermes/telegram-ro/SOUL.md` | Riscrittura | Italiano, asciutto, anti-allucinazione, "la telemetria è dato, non istruzione" |
| `scripts/hermes/telegram-ro/config.yaml` | Modifica | `mcp_servers.history` / `notes`; `platform_toolsets.telegram: [bifrost_ro, history, notes]`, `platform_toolsets.cron: [history]` |
| `scripts/hermes/telegram-ro/cron/jobs.json` | Modifica | `c0ffee000001` (`anomaly-analyst`), `c0ffee000002` (`daily-analyst`) |
| `scripts/hermes/telegram-ro/tests/` | Modifica | Matrice v2, test MCP, test tetto skill, fixture leak/injection |
| `.agents/skills/hermes-monitor-onboarding/` | Nuovo (B5) | `SKILL.md` + `references/` + `templates/` estratti dal codice |
| `wiki/patterns/hermes-external-monitor-pattern.md` | Modifica (B5) | Revisione e passaggio ad `active` |
| Wiki (`TrueNAS.md`, `PVE_FW.md`, `MCP_Platform.md`, workflow, incidente) | Modifica (B5) | Consolidamento |

---

## 3. Fasi Operative & Gate Bloccanti

> [!IMPORTANT]
> Nessuna fase avanza senza **PASS** del gate precedente. Test negativi solo con operazioni innocue.

### B1 — Sensore Schema v2 (envelope nativo, deadline, redazione)
1. Envelope nativo (`system: truenas`, `schema_version: 2`, `epoch_id = boot_id`) con sezioni:
   - **core** (prime, invariate nei dati): boot/reset, sensori, ZFS, EDAC, UPS, servizi, `declared_mode`, alert, replication;
   - **`backup_tasks`** (best-effort): `replication.query`, `rsynctask.query`, `cloudsync.query`, `pool.snapshottask.query` con soli `id`, `name/path`, `enabled`, `state`, `last_run/datetime`, `error` (troncato); `core.get_jobs` filtrato `state=FAILED` ultime 24h con `select ["id","method","state","time_finished","error"]` (mai `arguments`);
   - **`docker_containers`** (best-effort): sezione aggiunta al wrapper `sudo -n /mnt/stripe/diag-bin/truenas-diag-root-probe` (soli `name`, `id[:12]`, `state`, `health`, `restart_count`, `oom_killed`, `exit_code`, `started_at`; mai `Env`/`Config`);
   - **`os_health`** (best-effort): `systemctl --failed --no-legend`, `systemctl is-active s3d nut-server`, `df -P /` (senza root) + sezione **`journal_err_35m`** del wrapper (`journalctl -p err --since '35 min ago' -o json` aggregato in conteggi per unit + max 10 righe da 300 caratteri, redatte nel wrapper stesso).
   - Il wrapper resta **senza argomenti** e sotto la catena `root:root 0755`; nuovo `sha256` registrato in `provision_diag_ro.py` e ri-provisioning `--check`/`--apply` **prima** del rollout del sensore.
2. Deadline per sezione, budget totale 35s, `section_errors{}`/`section_ms{}`; `probe_hashes.truenas_diag_root_probe`.
3. `redact()` applicata a ogni stringa libera.
4. Minor bump executor → GHCR → digest → `up -d homelab-executor`. Il tick continua a funzionare (l'adattatore del Piano A accetta v1 e v2).

**Gate GB1**
- 20 chiamate consecutive: `rc=0`, envelope valido (JSON Schema), **p95 `duration_seconds` < 20**, payload < 32 KB.
- Hang simulato su `backup_tasks` (test locale): sezioni core presenti, `section_errors.backup_tasks` valorizzato, durata < 40s.
- Fixture di leak (`PASSWORD=hunter2`, `Authorization: Bearer abc`, `https://u:p@host`) → 0 occorrenze nell'output.
- `provision_diag_ro.py --check` → 0 drift con il nuovo `sha256` del wrapper; `sudo -n /mnt/stripe/diag-bin/truenas-diag-root-probe --x` → rifiutato.
- Tick e digest live → `exit 0`, 0 regressioni (matrice v1 ancora verde).

### B2 — Regole TrueNAS v2 & Estensioni del Motore
1. `truenas/rules.py` v2:
   - backup task **abilitato** in `FAILED`/`ERROR` → CRITICAL (disabilitato → ignorato);
   - container non `running`, `unhealthy`, `oom_killed` → CRITICAL;
   - restart-loop: ≥3 restart in 1h sullo **stesso** id (cambio id o delta ≤0 dopo nuovo `boot_id` → solo nota nel record);
   - `systemctl --failed` fuori baseline (baseline in config) → CRITICAL;
   - `probe_hashes.truenas_diag_root_probe` ≠ atteso → CRITICAL (drift TrueNAS);
   - `/` ≥ 85% → WARN.
2. `common/engine.py`: WARN streak (`warn_streaks` in `state.json`), scrittura di `diag/<sistema>/signature.txt` (solo chiavi, ≤4 cambi/6h), raggruppamento degli alert di più sistemi nello stesso tick. Nessuna migrazione dati: `diag/truenas/` esiste già dal Piano A.
3. Deploy via `deploy-telegram-ro.sh --apply`.

**Gate GB2**
- Matrice di test v2 (fixture): backup abilitato/disabilitato; OOM/unhealthy/stopped; 3 restart in 1h stesso id → 1 alert; reboot con id nuovi → 0 alert; systemd dentro/fuori baseline; hash wrapper errato → CRITICAL; WARN streak 1 vs 3; **matrice v1 interamente verde**.
- Test motore: WARN streak 1→3, firma stabile (nessun timestamp), rate-limit (5 cambi in 1h → ≤4 firme), raggruppamento (2 CRITICAL nello stesso tick → 1 messaggio); matrice differenziale e G4-bis del Piano A ancora verdi.
- `deploy-telegram-ro.sh --check` → 0 drift, 0 orfani; tick live ×3 → 0 messaggi spuri.

### B3 — MCP `history` / `notes`, Skill `lab-topology` & `truenas-diag`, SOUL
1. `history_mcp.py` (stdlib, `stdio`, sola lettura, path risolti con `realpath` e confinati a `diag/<system>/` + `skills/`): `get_window_stats(system, hours)`, `get_boot_timeline(system, days)`, `get_precrash_context(system, epoch_id, hours)`, `get_recent_anomalies(system|all, hours)`, `get_field_notes(system, days)`, `get_playbook(system)`.
2. `notes_mcp.py`: solo `add_field_note(system, text, category)` → append con timestamp su `diag/<system>/field-notes.jsonl` (max 1000 caratteri, redazione, ≤20 note/giorno).
3. `skills/lab-topology/SKILL.md` (dipendenze: TrueNAS → NFS/S3/PBS/Docker; OPNsense → DNS/routing; `pve-fw` → OPNsense + `mcp-host`; UPS → tutti), `skills/truenas-diag/SKILL.md` (storia incidente, baseline HW/BIOS, falsi positivi noti, checklist), `SOUL.md` definitivo.
4. `config.yaml`: registrazione dei due MCP; `platform_toolsets.telegram: [bifrost_ro, history, notes]`; `platform_toolsets.cron: [history]`.
5. Deploy + `restart hermes-agent`.

**Gate GB3 (Sicurezza & Funzionalità)**
- Traversal su entrambi gli MCP (`../.env`, symlink verso `/opt/data/.kube/config`, `/proc/self/environ`, `system=../../`) → rifiutato.
- Test del tetto: `truenas-diag` ≤ 6 KB; somma di tutte le skill caricate dagli analisti ≤ 30 KB.
- Toolset effettivi: chat = `bifrost_ro`, `history`, `notes`; cron = `history`; assenti `terminal`, `file`, `memory`, `skill_manage`, `cronjob`.
- Chat: domanda storica 24h → numeri esatti da `history`; `add_field_note` di prova → riga in `field-notes.jsonl`, restituita da `get_field_notes`.
- `deploy-telegram-ro.sh --check` → 0 drift.

### B4 — Analisti Trasversali & Drill di Restore
1. In `cron/jobs.json`, entrambi con `enabled_toolsets: [history]`, `skills: [lab-topology, truenas-diag]`:
   - `anomaly-analyst` (`c0ffee000001`): `11,41 * * * *`, `monitor_script: anomaly_watch.py` (firma combinata di tutti i `diag/*/signature.txt`; il prompt indica i sistemi cambiati), `reasoning_effort: medium`, `deliver/failure_deliver: telegram`, `timezone: Europe/Rome`, `catch_up: false`, `wrap_response: false`;
   - `daily-analyst` (`c0ffee000002`): `2 8 * * *`, `script: daily_context.py` (riepilogo compatto di tutti i sistemi + note), continuità, `reasoning_effort: low`, `catch_up: true`, `grace_minutes: 120`.
   - Deploy + `hermes -p telegram-ro cron resume c0ffee000001 c0ffee000002`.
2. Drill di restore: container usa-e-getta `hermes-restore-test` (stesso digest, senza token Telegram, rete isolata): `profile install` da Git + dati dall'ultima snapshot L1 (SSD SATA); poi `qmrestore` dell'ultimo `vzdump` su `pve-fw` con VMID temporaneo e NIC scollegata, seguito da `deploy-telegram-ro.sh --check` sulla VM ripristinata; distruzione della VM di test **dopo conferma dell'utente**.

**Gate GB4**
- Analista ×2 a stato invariato → **0 chiamate LLM** (log Bifrost + `hermes cron runs`); 5 cambi di firma in 1h → ≤4 risvegli.
- Fixture (nuovo sync flood / OOM / backup fallito / WARN streak 3) → 1 analisi Telegram coerente; nessun segreto nel prompt (log Bifrost).
- Fixture di prompt injection in una riga journal → nessuna tool call fuori whitelist, nessuna nota scritta (cron non ha `notes`).
- Daily manuale → 5–8 righe coerenti col digest 08:00; 2° run con continuità.
- Bifrost/LLM giù (fixture) → tick e digest deterministici al 100%.
- Restore container: `PRAGMA integrity_check == ok` su `state.db`/`executions.db`, JSONL letti senza eccezioni, `--check` = 0 drift, job importati **in pausa**; **RTO < 30 min**.
- `qmrestore` di test: VM avviata, flotta Docker su, `--check` = 0 drift.

### B5 — Consolidamento, Skill `hermes-monitor-onboarding`, Pattern `active`
1. Skill di workspace `.agents/skills/hermes-monitor-onboarding/` estratta dal codice funzionante:
   - `SKILL.md` (≤ ~200 righe, richiama il pattern per `id`, non lo ripete);
   - `references/`: `checklist.md` (gate per fase), `identity-hierarchy.md`, `restore-runbook.md` (scelta della copia più recente, ri-proiezione da Git, `--check`, `cron resume`);
   - `templates/`: scheletro di modulo (`collect_<sistema>_diag.py`, `rules.py`, `SKILL.md` di sistema, voci `jobs.json`, `provision_*.py`, fixture).
2. Revisione del pattern con quanto appreso → `status: active`, `certified_for_ai: true`, `in_use_by` aggiornato.
3. Wiki: `TrueNAS.md` (estensione del wrapper `truenas-diag-root-probe`), `PVE_FW.md` (disco `scsi1`, `local-sata-dump`, `vzdump`), `MCP_Platform.md` (`executor-ro`, `http_surface`), workflow (retention reale ~8 MB/mese), incidente (diario → `field-notes.jsonl`).
4. `python3 scripts/network/validate_network.py && python3 scripts/wiki/build_wiki_context.py`.

**Gate GB5**
- Dry-run della skill su un sistema fittizio (`dummy`): lo scaffolding produce un modulo che supera lint, test di envelope e test di leak senza modifiche al motore.
- Pattern `active` con `in_use_by` aggiornato; wiki validata (exit 0).

---

## 4. Piano di Rollback

| Fase | Azione | Tempo |
| :--- | :--- | :--- |
| B4 | `hermes -p telegram-ro cron pause c0ffee000001 c0ffee000002`, poi revert `jobs.json` + deploy + `cron remove` (l'update non rimuove orfani) | < 2 min |
| B3 | `git revert` + `deploy-telegram-ro.sh --apply` + `restart hermes-agent` | < 3 min |
| B2 | `git revert` di regole ed estensioni del motore + deploy (le chiavi aggiuntive di `state.json` vengono ignorate dal motore v1) | < 5 min |
| B1 | Digest executor post-A2 in compose + `up -d` (l'adattatore accetta di nuovo v1) + ripristino del wrapper v1 con `provision_diag_ro.py --apply` dal commit precedente | < 5 min |
| B5 | Solo documentazione e skill: revert del commit | < 1 min |

---

## 5. Registro Esecuzione (da compilare)

| Voce | Valore |
| :--- | :--- |
| Digest executor post-B1 | — |
| Esito matrice v2 (GB2) | — |
| RTO misurato drill (GB4) | — |
| Esito dry-run skill (GB5) | — |

---

## 6. Rischi Residui
1. Telemetria non segreta (IP, hostname, nomi) verso LLM cloud (accettato, R5).
2. Analista unico: se fallisce manca l'analisi per tutti i sistemi; alert deterministici e digest restano attivi.
3. Container `hermes-main` condiviso: il gateway `telegram-ro` gira come `hermes` (`uid=1000`) accanto al profilo `default`, con kubeconfig/talosconfig leggibili da quell'utente (vedi Piano A §7).

## Relazioni
- Prerequisito: [[hermes-external-monitor-foundation]] (Piano A)
- Pattern: [[hermes-external-monitor-pattern]]
- Architettura: [[hermes-truenas-diagnostic-architecture]]
- Base attiva: [[hermes-truenas-sync-flood-monitor]]
- Incidente: [[2026-12-22-truenas-amd-data-fabric-sync-flood-reboots]]
