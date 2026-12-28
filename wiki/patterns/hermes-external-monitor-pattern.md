---
id: hermes-external-monitor
title: "Hermes External System Monitor (monitoraggio e diagnosi agentica di sistemi esterni)"
type: pattern
status: active
revision: 5
certified_for_ai: true
created_at: 2026-12-27
last_updated: 2026-12-28
in_use_by:
  - "[[TrueNAS]]"
  - "[[hermes-truenas-agentic-diagnostics]]"
  - "[[PVE_FW]]"
  - "[[Monitoring]]"
tags:
  - "#pattern"
  - "#hermes"
  - "#monitoring"
  - "#gitops"
  - "#security"
  - "#backup"
provenance:
  - "wiki/plans/hermes-external-monitor-foundation.md"
  - "wiki/plans/hermes-truenas-agentic-diagnostics.md"
  - "wiki/workflows/hermes-truenas-diagnostic-architecture.md"
---

# Pattern: Hermes External System Monitor

> **`active` (rev. 5, `2026-12-28`)** — promosso ad `active` + `certified_for_ai: true` al completamento del Piano B rev. 5 ([[hermes-external-monitor-foundation]] + [[hermes-truenas-agentic-diagnostics]]). *Rev. 5: allineata invariante I2 a `profiles: ["ro", "mac_local"]` + `EXECUTOR_PROFILE=ro` post-migrazione `homelab-executor` `2.0.0` ([[homelab-executor-profiles-and-truenas-migration]]).* *Drill container L1 superato (`RTO=4s`) e integrità archivio L4 verificata (`zstd -t`); sub-gate boot VM `GB4-L4` schedulato post-upgrade 32 GB RAM di `pve-fw`.* Procedura operativa: `.agents/skills/hermes-monitor-onboarding/`.

## 1. Ambito
Si applica **solo** quando Hermes (`hermes-main` su `mcp-host`) viene usato per **monitorare e diagnosticare un sistema esterno** del lab (TrueNAS, OPNsense, nodi Proxmox, UPS, …; massimo atteso 4–5 sistemi). Non si applica agli altri usi di Hermes.

## 2. Invarianti (obbligatorie)

### I1 — Profilo unico multi-modulo, deployato da Git come utente runtime
- Un solo profilo Hermes `telegram-ro` (un bot Telegram, un gateway) ospita **un modulo per sistema**.
- Il profilo è una **Hermes Profile Distribution** in `k8s-lab/scripts/hermes/telegram-ro/` (`distribution.yaml` con `distribution_owned` esplicito), deployata con `scripts/hermes/deploy-telegram-ro.sh`.
- Ogni comando `hermes profile install|update` e `hermes cron` nel container **deve girare come utente runtime `hermes` (`uid=1000`, `docker exec -u hermes hermes-main …`)**, mai come `root` (`uid=0`), per non creare file `0600 root:root` (`config.yaml`, `cron/jobs.json`) illeggibili dal gateway e dal backup sull'host.
- Poiché Hermes fonde le directory top-level possedute (`scripts/`, `skills/`) senza rimuovere file ritirati (`_merge_dir`), `deploy-telegram-ro.sh --apply` rimuove esplicitamente gli entry top-level ritirati da `scripts/` e `skills/`.
- Sul runtime esistono solo proiezioni di Git e dati. `deploy-telegram-ro.sh --check` deve dare **0 drift SHA-256**, **0 diff normalizzato sui campi di definizione di `cron/jobs.json`**, **0 job/script/skill orfani** e **0 file con `uid != 1000`**.
- Job cron definiti in `cron/jobs.json` della distribuzione in **forma normalizzata Hermes** con **id stabili**; i job nuovi arrivano in pausa e vanno ripresi esplicitamente (`hermes -p telegram-ro cron resume <id>` uno alla volta).
- **`skills` deve figurare in `distribution_owned`** in `distribution.yaml`; `deploy-telegram-ro.sh` deve ignorare le cartelle categoria Hermes contenenti esclusivamente `DESCRIPTION.md` e potare anche file orfani annidati.
- Tutti gli entrypoint cron (`script`, `monitor_script`) e MCP `stdio` devono essere **wrapper piatti** in `HERMES_HOME/scripts/` (evita `ModuleNotFoundError` su `sys.path[0]`).

### I2 — Sensore stateless nell'executor isolato
- Il sensore di ogni sistema è `scripts/<sistema>/collect_<sistema>_diag.py`: **solo raccolta**, nessuna valutazione, nessuna notifica, nessuno stato.
- È un tool di `homelab-executor` con `read_only: true` e `profiles: ["ro", "mac_local"]` in `scripts/mcp_tools.yaml` ([[script-harness-integration-pattern]]), eseguito dal container `EXECUTOR_PROFILE=ro` rilasciato via GHCR con digest pinnato. Il processo HTTP (`uvicorn`) gira come utente dedicato `executor-ro` con proprio `tmpfs` `/home/executor-ro` su rootfs `read_only: true` e segreti proiettati `:ro` in `/run/profile-secrets/`.
- **Separazione dei ruoli (R8)**: la classificazione RO/Write per-tool e il collegamento verso `telegram-ro` valgono **esclusivamente** per `homelab-executor`. I Server MCP Dedicati della flotta (`opnsense`, `truenas-master-mcp`, `kubernetes`, `talos`, `arrstack-mcp`, …) restano strumenti interattivi/admin per Mac/LAN e non devono **mai** essere collegati al profilo `telegram-ro`.
- Hermes lo chiama via REST + Bearer RO. **Hermes non possiede mai credenziali dei sistemi monitorati.**
- Sezioni **core** (necessarie agli alert critici) emesse per prime; sezioni accessorie best-effort con deadline per sezione e `section_errors`.

### I3 — Envelope comune + motore generico + regole per sistema
- Ogni sensore emette (nativamente o tramite adattatore di migrazione in `scripts/common/envelope.py`) l'envelope `schemas/hermes-monitor/sensor-envelope.schema.json`: `system`, `schema_version`, `collected_at`, `reachable`, `declared_mode`, `epoch_id` (boot id, uptime o equivalente), `sections{nome:{ok, ms, error, data}}`, `probe_hashes`. I lettori dello storico usano sempre `envelope.normalize_record(raw)` per leggere in modo trasparente record storici v1 e record envelope v2+.
- La meccanica d'allerta è scritta **una volta** in `scripts/common/engine.py` + `diag_io.py`:
  - **dedupe distinguendo `epoch` vs `condition`**: le chiavi legate a `epoch_id` (`scope="epoch"`, es. `sync_flood:<boot_id>`, `reboot:<boot_id>`) restano deduplicate per l'intero epoch; le chiavi di stato non legate a `epoch_id` (`scope="condition"`, es. `service:docker:inactive`, `zpool:…`, `ups:…`) vengono **rimosse da `sent_anomaly_keys` appena la condizione torna sana** (`reachable == true` e chiave assente dalle anomalie correnti), evitando silenziamenti permanenti su incidenti futuri;
  - flag per anomalia `notify_immediate: bool` (default `severity == "CRITICAL"`) e hook di formattazione opzionali per modulo (`format_alert`, `format_down`, `format_recovery`) così che **nessuna regola o testo di dominio stia nel motore**;
  - cooldown, *"irraggiungibile solo dopo ≥2 tick con `declared_mode ≠ OFF`"* (`UNKNOWN` = non OFF), recovery, WARN streak, firma per l'analista con rate-limit, raggruppamento degli alert dello stesso tick in un solo messaggio, **lock unico di profilo `diag/.diag.lock`** (`flock -x` in scrittura, `flock -s` in lettura/backup), JSONL mensile, retention.
- Ogni sistema fornisce solo `scripts/<sistema>/rules.py` (+ `digest.py`) e soglie in config.
- Una matrice di test con fixture per **ogni** sistema (incluso il ciclo *anomalia di stato → rientro → nuova anomalia ⇒ nuovo alert*) deve passare a ogni modifica del motore.

### I4 — Strato agentico unico, trasversale e fail-closed
- Alert critici e digest giornaliero sono **deterministici** (`--no-agent`, 0 LLM). Il digest per sistema fa da dead-man switch.
- **Un solo** `anomaly-analyst` (firma combinata di tutti i sistemi) e **un solo** `daily-analyst`, entrambi con `enabled_toolsets` esplicito e solo MCP in sola lettura.
- Skill comune `lab-topology` (dipendenze tra sistemi, derivata da `rete.json`/`storage.json`/entità wiki) sempre caricata; playbook `skills/<sistema>-diag/` caricati staticamente finché il totale resta ≤ **30 KB** (test), poi on-demand (`get_playbook(system)`).
- Tutti i tick girano nella **stessa finestra di correlazione di 2 minuti** (es. `:08–:10` / `:38–:40`, oppure `:09/:39` con `jitter_seconds: 30`), completandosi tutti prima dell'analista (`:11/:41`) senza generare burst simultanei (*thundering herd*) su `hermes-main` e `homelab-executor`.
- **`daily-analyst`** usa `context_from: "self"` per la continuità; gli script pre-run (`daily_context.py`, `anomaly_watch.py`) non devono **mai** emettere log grezzi su `stdout` (prevenzione falsi positivi di `cron/prompt_scan.py:_CRON_SKILL_ASSEMBLED_PATTERNS`). Le descrizioni dei tool MCP devono evitare pseudo-tag XML come `<system>`.
- `agent.disabled_toolsets` (sottratto a livello di singolo tool e non allargabile da `enabled_toolsets` per-job) esclude almeno: `terminal`, `file`, `code_execution`, `browser`, `delegation`, `skills`, `cronjob`, `memory`, **`web`** (`web_search`/`web_extract`, prevenzione SSRF/exfil), `connections`, `computer_use`, `kanban`, `image_gen`, `video_gen`, `tts`, `session_search`. `platform_toolsets.cron` è `[]` finché non esistono job agentici, poi `[history]`.
- Il diario di campo è `diag/<sistema>/field-notes.jsonl`, append-only via MCP dedicato `add_field_note` (solo chat). La memoria di Hermes non è usata come diario.

### I5 — Identità di sola lettura dedicata e catena di path sicura
- Ogni sistema ha un'identità RO **dedicata, mai condivisa, mai admin**, senza password interattive ove supportato (`password_disabled: true`, `ssh_password_enabled: false`, `smb: false`) e con chiave SSH ristretta alla sorgente (`restrict,from="10.10.20.10"`).
- Ordine di preferenza:
  1. API con ruolo di sola lettura nativo (es. TrueNAS gruppo built-in `truenas_readonly_administrators` / `READONLY_ADMIN`, OPNsense utente API con soli privilegi di lettura/diagnostica, Proxmox `PVEAuditor`);
  2. utente OS non-root + **al massimo un** wrapper root senza argomenti (`sudo_commands_nopasswd: ["/path/wrapper \"\""]`), versionato e verificato per hash (`probe_hashes` o `--check`). **Vincolo anti-escalation obbligatorio:** ogni directory antenata da `/` fino al binario del wrapper (e fino al padre della home SSH dell'utente) **deve essere `root:root` e non scrivibile da group/other (`mode & 0o022 == 0`)** — mai collocare wrapper `sudo` o home SSH sotto mountpoint/dataset `0777` o non-root;
  3. altro solo con eccezione approvata e documentata nel piano.
- Provisioning tramite script idempotente in Git (`scripts/<sistema>/diag-ro/provision_*.py --check|--apply|--remove`) che verifica anche la catena `0:0` degli antenati.
- Segreti in `secrets-sops/<sistema>-diag-ro.enc.yaml`, proiettati solo verso l'utente container `executor-ro` ([[mcp-secret-projection-pattern]]); `executor-ro` non può leggere la chiave SSH master né la chiave age.
- Redazione dei **soli segreti** nel sensore (password, token, chiavi, `Authorization`, credenziali in URL), con fixture di leak nei test. IP, hostname, nomi e codici restano integri.

### I6 — Backup & Recovery: "l'osservatore non dipende dall'osservato"
- Ogni artefatto del modulo è classificato: **proiezione da Git** / **segreto SOPS** / **dato**. Nei backup entrano solo i dati (`.env` esclusi e attivamente rimossi dallo staging).
- I dati di ogni modulo stanno fin dalla fondazione in **`diag/<sistema>/`**, protetti dal lock condiviso `diag/.diag.lock`.
- Esiste almeno una copia dei dati **≤ 1h** su un **disco fisico diverso** dal dato live e non ospitata **esclusivamente** sul sistema monitorato (per i sistemi esterni a `pve-fw` risponde L1 su SSD SATA di `pve-fw`; per `pve-fw`/OPNsense risponde L2 su TrueNAS in `FULL`/`ECO`, con limite residuo documentato quando TrueNAS è in `OFF`).
- Regole di restore (una sola fonte di verità per tipo di informazione):
  1. **dati** = la copia valida più recente tra quelle raggiungibili;
  2. **logica/config** = sempre ri-proiettate da Git come utente `hermes` (`uid=1000`) dopo qualsiasi restore (anche di VM intera): `deploy-telegram-ro.sh --apply` → `--check` = 0 drift → `cron resume`.
- Aggiungere un modulo richiede un drill di restore superato.

## 3. Anti-pattern
- Logica o script che esistono solo sul runtime (non in Git), o deploy `docker exec` eseguiti come `root` sul profilo di un gateway `uid=1000`.
- Valutazione/notifica duplicata nel sensore e nel tick, o dedupe su chiavi di stato non azzerate al rientro dell'anomalia.
- Credenziali admin, password non necessarie, chiavi condivise o wrapper `sudo` posizionati sotto directory antenate `0777` / non-`root`.
- Un tick/digest completo copiato e adattato per ogni sistema, o un analista LLM per sistema (perde la correlazione tra sistemi).
- Toolset `web` (`web_extract`) lasciato attivo in profili che processano telemetria/log non fidati.
- Backup dell'osservatore ospitato esclusivamente sul sistema osservato o sullo stesso disco fisico del dato live.
- `memory` di Hermes come registro di test o fonte di verità.

## 4. Onboarding di un nuovo sistema (sintesi)
1. Identità RO secondo I5 + provisioning `--check` = 0 drift (inclusa verifica catena `root:root 0755`).
2. Sensore con envelope (I2, I3) + fixture + test di leak.
3. `rules.py` + soglie + estensione della matrice di test (incluso rientro chiavi `condition`).
4. `skills/<sistema>-diag/SKILL.md` (≤ 6 KB) + aggiornamento `lab-topology`.
5. Job `<sistema>-tick` (con jitter/finestra anti-burst) e `<sistema>-digest` in `cron/jobs.json`; analisti invariati.
6. Deploy come `hermes` (`uid=1000`) + `--check`; drill di restore; aggiornamento `in_use_by`.

## 5. Implementazione di riferimento
- Fondazione: [[hermes-external-monitor-foundation]].
- Primo modulo: [[hermes-truenas-agentic-diagnostics]] (TrueNAS).
- Backup di riferimento: L1 orario su SSD SATA di `pve-fw` (`zfs-sata`), L2 orario su TrueNAS (`stripe/hermesAgent` → `oliraid`), PBS giornaliero (VM ospitata da TrueNAS), `vzdump` settimanale locale su `pve-fw` (`is_mountpoint 1`).
- Architettura dettagliata: [[hermes-truenas-diagnostic-architecture]].
