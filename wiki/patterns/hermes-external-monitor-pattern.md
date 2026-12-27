---
id: hermes-external-monitor
title: "Hermes External System Monitor (monitoraggio e diagnosi agentica di sistemi esterni)"
type: pattern
status: draft
certified_for_ai: false
created_at: 2026-12-27
last_updated: 2026-12-27
in_use_by:
  - project: "k8s-lab"
    paths:
      - "scripts/hermes/telegram-ro/"
      - "scripts/truenas/collect_truenas_diag.py"
      - "schemas/hermes-monitor/"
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

> [!NOTE]
> **`draft`** — definito nella sessione `/grill-me` del `2026-12-27`. Diventa `active` + `certified_for_ai: true` al superamento del gate finale del piano TrueNAS (prima implementazione, [[hermes-truenas-agentic-diagnostics]]). La procedura operativa sarà la skill di workspace `hermes-monitor-onboarding` (estratta dal codice TrueNAS funzionante).

## 1. Ambito
Si applica **solo** quando Hermes (`hermes-main` su `mcp-host`) viene usato per **monitorare e diagnosticare un sistema esterno** del lab (TrueNAS, OPNsense, nodi Proxmox, UPS, …; massimo atteso 4–5 sistemi). Non si applica agli altri usi di Hermes.

## 2. Invarianti (obbligatorie)

### I1 — Profilo unico multi-modulo, deployato da Git
- Un solo profilo Hermes `telegram-ro` (un bot Telegram, un gateway) ospita **un modulo per sistema**.
- Il profilo è una **Hermes Profile Distribution** in `k8s-lab/scripts/hermes/telegram-ro/` (`distribution.yaml` con `distribution_owned` esplicito), deployata con `scripts/hermes/deploy-telegram-ro.sh` (`hermes profile update telegram-ro --force-config -y`).
- Sul runtime esistono solo proiezioni di Git e dati. `deploy-telegram-ro.sh --check` deve dare **0 drift e 0 job orfani**.
- Job cron definiti in `cron/jobs.json` della distribuzione con **id stabili**; i job nuovi arrivano in pausa e vanno ripresi esplicitamente.

### I2 — Sensore stateless nell'executor
- Il sensore di ogni sistema è `scripts/<sistema>/collect_<sistema>_diag.py`: **solo raccolta**, nessuna valutazione, nessuna notifica, nessuno stato.
- È un tool di `homelab-executor` con `read_only: true` e `http_surface: true` in `scripts/mcp_tools.yaml` ([[script-to-mcp-tool-schema-pattern]]), rilasciato via GHCR con digest pinnato.
- Hermes lo chiama via REST + Bearer RO. **Hermes non possiede mai credenziali dei sistemi monitorati.**
- Sezioni **core** (necessarie agli alert critici) emesse per prime; sezioni accessorie best-effort con deadline per sezione e `section_errors`.

### I3 — Envelope comune + motore generico + regole per sistema
- Ogni sensore emette l'envelope `schemas/hermes-monitor/sensor-envelope.schema.json`: `system`, `schema_version`, `collected_at`, `reachable`, `declared_mode`, `epoch_id` (boot id, uptime o equivalente), `sections{nome:{ok, ms, error, data}}`, `probe_hashes`.
- La meccanica d'allerta è scritta **una volta** in `scripts/common/engine.py`: dedupe per chiave+epoch, cooldown, "irraggiungibile solo dopo ≥2 tick con `declared_mode ≠ OFF`", recovery, WARN streak, firma per l'analista con rate-limit, raggruppamento degli alert dello stesso tick in un solo messaggio, `flock`, JSONL mensile, retention.
- Ogni sistema fornisce solo `scripts/<sistema>/rules.py` con `evaluate(record, prev, state) -> [{key, severity, message}]` e soglie in config. **Nessuna regola di dominio nel motore.**
- Una matrice di test con fixture per **ogni** sistema deve passare a ogni modifica del motore.

### I4 — Strato agentico unico e trasversale
- Alert critici e digest giornaliero sono **deterministici** (`--no-agent`, 0 LLM). Il digest per sistema fa da dead-man switch.
- **Un solo** `anomaly-analyst` (firma combinata di tutti i sistemi) e **un solo** `daily-analyst`, entrambi con `enabled_toolsets` esplicito e solo MCP in sola lettura.
- Skill comune `lab-topology` (dipendenze tra sistemi, derivata da `rete.json`/`storage.json`/entità wiki) sempre caricata; playbook `skills/<sistema>-diag/` caricati staticamente finché il totale resta ≤ **30 KB** (test), poi on-demand (`get_playbook(system)`).
- Tutti i tick girano agli **stessi minuti**, così i dati dei sistemi sono confrontabili.
- `agent.disabled_toolsets` (non allargabile da `enabled_toolsets` per-job) esclude almeno `terminal`, `file`, `code_execution`, `browser`, `delegation`, `skills`, `cronjob`, `memory`.
- Il diario di campo è `diag/<sistema>/field-notes.jsonl`, append-only via MCP dedicato `add_field_note` (solo chat). La memoria di Hermes non è usata come diario.

### I5 — Identità di sola lettura dedicata
- Ogni sistema ha un'identità RO **dedicata, mai condivisa, mai admin**.
- Ordine di preferenza:
  1. API con ruolo di sola lettura nativo (TrueNAS `READONLY_ADMIN`, OPNsense utente API con soli privilegi di lettura/diagnostica, Proxmox `PVEAuditor`);
  2. utente OS non-root + gruppi di lettura + **al massimo un** wrapper root senza argomenti, versionato e verificato per hash a ogni tick (`probe_hashes`);
  3. altro solo con eccezione approvata e documentata nel piano.
- Provisioning tramite script idempotente in Git (`scripts/<sistema>/diag-ro/provision_*.py --check|--apply|--remove`).
- Segreti in `secrets-sops/<sistema>-diag-ro.enc.yaml`, proiettati solo verso l'utente container `executor-ro` ([[mcp-secret-projection-pattern]]); `executor-ro` non può leggere la chiave SSH master né la chiave age.
- Redazione dei **soli segreti** nel sensore (password, token, chiavi, `Authorization`, credenziali in URL), con fixture di leak nei test. IP, hostname, nomi e codici restano integri.

### I6 — Backup & Recovery: "l'osservatore non dipende dall'osservato"
- Ogni artefatto del modulo è classificato: **proiezione da Git** / **segreto SOPS** / **dato**. Nei backup entrano solo i dati (`.env` esclusi).
- I dati di ogni modulo stanno in `diag/<sistema>/`.
- Esiste almeno una copia dei dati **≤ 1h** su un **disco fisico diverso** da quello del dato live e **non su un sistema monitorato**.
- Regole di restore (una sola fonte di verità per tipo di informazione):
  1. **dati** = la copia valida più recente tra quelle raggiungibili;
  2. **logica/config** = sempre ri-proiettate da Git dopo qualsiasi restore (anche di VM intera): `deploy-telegram-ro.sh --apply` → `--check` = 0 drift → `cron resume`.
- Aggiungere un modulo richiede un drill di restore superato.

## 3. Anti-pattern
- Logica o script che esistono solo sul runtime (non in Git).
- Valutazione/notifica duplicata nel sensore e nel tick.
- Credenziali admin o chiavi condivise per il sensore; "read-only" solo dichiarato.
- Un tick/digest completo copiato e adattato per ogni sistema.
- Un analista LLM per sistema (perde la correlazione tra sistemi).
- Backup dell'osservatore ospitato sul sistema osservato o sullo stesso disco del dato live.
- `memory` di Hermes come registro di test o fonte di verità.

## 4. Onboarding di un nuovo sistema (sintesi)
1. Identità RO secondo I5 + provisioning `--check` = 0 drift.
2. Sensore con envelope (I2, I3) + fixture + test di leak.
3. `rules.py` + soglie + estensione della matrice di test.
4. `skills/<sistema>-diag/SKILL.md` (≤ 6 KB) + aggiornamento `lab-topology`.
5. Job `<sistema>-tick` e `<sistema>-digest` in `cron/jobs.json`; analisti invariati.
6. Deploy + `--check`; drill di restore; aggiornamento `in_use_by`.

## 5. Implementazione di riferimento
- Fondazione: [[hermes-external-monitor-foundation]].
- Primo modulo: [[hermes-truenas-agentic-diagnostics]] (TrueNAS).
- Backup di riferimento: L1 orario su SSD SATA di `pve-fw` (`zfs-sata`), L2 orario su TrueNAS (`stripe/hermesAgent` → `oliraid`), PBS giornaliero (VM ospitata da TrueNAS), `vzdump` settimanale locale su `pve-fw`. Se si monitorerà `pve-fw` stesso, servirà una copia fuori da `pve-fw`.
- Architettura dettagliata: [[hermes-truenas-diagnostic-architecture]].
