---
title: "Piano A: Fondazione Hermes External Monitor (Profile Distribution, motore generico, identità RO, backup indipendente)"
type: plan
status: draft
revision: 1
certified_for_ai: true
created_at: 2026-12-27
last_updated: 2026-12-27
tags:
  - "#plan"
  - "#hermes"
  - "#gitops"
  - "#homelab-executor"
  - "#truenas"
  - "#backup"
  - "#security"
provenance:
  - "wiki/patterns/hermes-external-monitor-pattern.md"
  - "wiki/plans/hermes-truenas-agentic-diagnostics.md"
  - "wiki/plans/hermes-truenas-sync-flood-monitor.md"
  - "wiki/workflows/hermes-truenas-diagnostic-architecture.md"
  - "scripts/truenas/collect_truenas_diag.py"
  - "scripts/hermes/hermes-backup.sh"
  - "scripts/mcp_tools.yaml"
  - "docker/homelab-executor/"
  - "docker/mcp/docker-compose.yaml"
---

# Piano A: Fondazione Hermes External Monitor

> [!WARNING]
> **Stato: `draft`** — in attesa di revisione red-team (skill `consulto-piano`, sessione separata) e di approvazione esplicita. Prerequisito del Piano B [[hermes-truenas-agentic-diagnostics]].

## 1. Obiettivo & Perimetro

Costruire la **piattaforma comune** definita dal pattern [[hermes-external-monitor-pattern]] (I1, I2, I3, I5, I6) partendo dallo Strato 1 TrueNAS già attivo ([[hermes-truenas-sync-flood-monitor]]).

> [!IMPORTANT]
> **Vincolo centrale: comportamento invariato.** A fine Piano A gli alert, il digest delle 08:00 e i dati raccolti sono **identici** a quelli di oggi. Cambia solo *come* il sistema è costruito, deployato, protetto e salvato. Ogni novità funzionale (Schema v2, nuove regole, MCP storico, analisti LLM) appartiene al Piano B.

**Dentro:** import in Git dello stato live, pin di Hermes per digest, backup indipendente da TrueNAS, identità `executor-ro`/`diag-ro` con sensore v1 non privilegiato, conversione di `telegram-ro` in Profile Distribution a moduli, envelope JSON, motore generico con regole TrueNAS v1, hardening dei toolset.

**Fuori:** Schema v2 del sensore, nuove regole, MCP `history`/`notes`, skill `lab-topology`/`truenas-diag`, analisti LLM, skill `hermes-monitor-onboarding` (tutto nel Piano B).

### Evidenze di partenza (red-team `2026-12-27`, verifiche read-only)
| Fatto | Fonte |
| :--- | :--- |
| `truenas_flood_tick.py` (12.966 B) e `truenas_flood_digest.py` (9.236 B) esistono solo su `mcp-host`; `check-sync-flood.py` solo su TrueNAS | `git ls-files`, `ls` live |
| Job live: tick `2d3c6750ed00` (`9,39 * * * *`), digest `33b32262b297` (`0 8 * * *`), `Europe/Rome`, `no_agent: true` | `cron/jobs.json` live |
| Hermes `v1.0.8` supporta `hermes profile install|update` con `cron/jobs.json` fuso per id e stato scheduler preservato; `config.yaml` sovrascritto solo con `--force-config`; job nuovi importati in pausa; orfani non rimossi | `hermes_cli/profile_distribution.py`, `cron/job_definition.py` |
| `enabled_toolsets` per-job scavalca `platform_toolsets.cron`; solo `agent.disabled_toolsets` non è allargabile | `cron/scheduler.py` |
| `olindo` su TrueNAS = `(ALL) NOPASSWD: ALL`; uvicorn dell'executor gira come `executor`, che possiede `id_ed25519` e `~/.config/sops/age/keys.txt` | `sudo -n -l`, `ps`/`ls` nel container |
| Senza root su TrueNAS: `journalctl` via gruppo `systemd-journal` (gid 102), `zpool status` (`/dev/zfs` `0666`), log `sync-flood-check.log` `0644`; `midclt` richiede privilegio (*Read-Only Administrator* id 2 esiste) | verifiche live |
| VM `pbs` ospitata da TrueNAS; `/opt/hermes-backup` sullo stesso `/dev/sda1` del dato live; `zfs-sata` su `pve-fw` vuoto (1,64 TiB) | `vm.query`, `df`/`lsblk`, [[PVE_FW]] |
| Hermes pinnato per tag (`v1.0.8`); Image ID `sha256:9e2becbb852d…` | compose, `docker inspect` |

---

## 2. Architettura Risultante

```mermaid
flowchart LR
    subgraph GIT["Git k8s-lab"]
        DIST["scripts/hermes/telegram-ro/<br/>distribution.yaml, config.yaml, SOUL.md,<br/>scripts/common/, scripts/truenas/, cron/jobs.json"]
        SCH["schemas/hermes-monitor/<br/>sensor-envelope.schema.json"]
        PROV["scripts/truenas/diag-ro/provision_diag_ro.py<br/>scripts/truenas/postinit/check-sync-flood.py"]
        EXI["docker/homelab-executor/ (executor-ro)<br/>scripts/mcp_tools.yaml (http_surface)"]
        ANS["ansible/playbooks/infrastructure/<br/>pve_fw_hermes_backup.yml"]
    end
    DIST -->|"deploy-telegram-ro.sh"| HER["hermes-main (digest)<br/>profilo telegram-ro"]
    EXI -->|"GHCR digest"| EXR["homelab-executor<br/>uvicorn come executor-ro"]
    PROV -->|"midclt"| TN["TrueNAS: diag-ro (non-root)"]
    ANS --> PVE["pve-fw: disco SATA VM 101 + vzdump"]
    HER -->|"REST + Bearer RO"| EXR -->|"SSH diag-ro"| TN
```

### Layout della distribuzione (`scripts/hermes/telegram-ro/`)
```
distribution.yaml        # name, version, hermes_requires, env_requires, distribution_owned
config.yaml              # nessun segreto; agent.disabled_toolsets; platform_toolsets
SOUL.md                  # importato as-is in A (riscritto nel Piano B)
cron/jobs.json           # solo campi di definizione; id 2d3c6750ed00, 33b32262b297
scripts/
  common/engine.py       # meccanica d'allerta generica (I3)
  common/envelope.py     # validazione envelope + adattatore v1 -> envelope
  common/diag_io.py      # flock, JSONL tollerante, state atomico, retention
  truenas/rules.py       # regole TrueNAS v1 (porting 1:1 dal tick attuale)
  truenas/digest.py      # contenuto del digest TrueNAS
  truenas_tick.py        # entrypoint job (wrapper sottile -> engine)
  truenas_digest.py      # entrypoint job (wrapper sottile -> engine)
tests/                   # fixture + test (non distribuiti)
```
Gli entrypoint restano file piatti in `scripts/` se Hermes non risolve sottocartelle per `script:` (da verificare in A0).

---

## 3. Mappa dei File

| Percorso | Op. | Scopo |
| :--- | :--- | :--- |
| `wiki/patterns/hermes-external-monitor-pattern.md` | Già creato (`draft`) | Invarianti |
| `scripts/hermes/telegram-ro/**` | Nuovo | Distribuzione (layout §2) |
| `scripts/hermes/telegram-ro/legacy/` | Nuovo (A0) | Copia **as-is** degli script live, base del test differenziale; rimossa a fine A |
| `scripts/hermes/deploy-telegram-ro.sh` | Nuovo | `--check` / `--apply` |
| `schemas/hermes-monitor/sensor-envelope.schema.json` | Nuovo | Envelope comune (I3) |
| `scripts/hermes/hermes-backup.sh` | Modifica | Esclusione `.env`; `flock -w 30` su `diag/<sistema>/.diag.lock` |
| `ansible/playbooks/infrastructure/pve_fw_hermes_backup.yml` | Nuovo | Disco `scsi1` VM 101 su `local-zfs-sata` (`backup=0`), storage `local-sata-dump`, `vzdump` settimanale VM 101, install `hermes-backup` |
| `scripts/truenas/collect_truenas_diag.py` | Modifica | Solo comandi non privilegiati, `SSH_TARGET=diag-ro@10.10.20.50`, rimozione path legacy di valutazione/notifica; **dati v1 invariati** |
| `scripts/truenas/diag-ro/provision_diag_ro.py` | Nuovo | Provisioning idempotente `diag-ro` (`--check`/`--apply`/`--remove`) |
| `scripts/truenas/diag-ro/diag-docker-state` | Nuovo | Wrapper root senza argomenti (installato in A, **usato solo dal Piano B**) |
| `scripts/truenas/postinit/check-sync-flood.py` | Nuovo (import) | Hook `POSTINIT` id 5 versionato |
| `secrets-sops/truenas-diag-ro.enc.yaml` | Nuovo (SOPS) | `DIAG_RO_PASSWORD`, `DIAG_RO_SSH_PRIVATE_KEY`, `DIAG_RO_SSH_PUBLIC_KEY` |
| `docker/homelab-executor/{Dockerfile,entrypoint.sh,ssh_config_ro,server/main.py,VERSION}` | Modifica | Utente `executor-ro`, staging chiave `diag-ro`, uvicorn come `executor-ro`, filtro `http_surface`, minor bump |
| `scripts/mcp_tools.yaml` | Modifica | `http_surface: true` solo su `truenas_sync_flood_diag` |
| `docker/mcp/docker-compose.yaml` | Modifica | Hermes per digest; nuovo digest executor; mount `/opt/hermes/dist:/opt/dist:ro` |

---

## 4. Fasi Operative & Gate Bloccanti

> [!IMPORTANT]
> Nessuna fase avanza senza **PASS** del gate precedente. Test negativi solo con operazioni innocue.

### A0 — Baseline, Import in Git, Pin per Digest
1. Backup manuale (`systemctl start hermes-backup.service`) + `tar` di `profiles/telegram-ro/` in `/opt/hermes-backup/manual-pre-A/`.
2. Annotare in §6: digest executor attuale, **RepoDigest** di `hermes-main`.
3. Import **as-is** in `scripts/hermes/telegram-ro/legacy/`: `truenas_flood_tick.py`, `truenas_flood_digest.py`, `config.yaml`, `SOUL.md`; `check-sync-flood.py` in `scripts/truenas/postinit/`.
4. Pin di `hermes-agent` per digest nel compose (stessa immagine).
5. Verifiche di capability Hermes (sola lettura, in un profilo di prova usa-e-getta): risoluzione di `script:` in sottocartelle; `hermes profile install` da directory locale montata `:ro`; seed dei job nuovi in pausa.
6. Registrare uno **snapshot di riferimento**: ultimi 100 record di `diag/history-2026-12.jsonl` + `state.json` (input del test differenziale in A3).

**Gate GA0**
- `diff` Git ↔ `mcp-host` per i 4 file Hermes = **0**; `sha256` di `check-sync-flood.py` Git = TrueNAS.
- Dopo `up -d hermes-agent`: Image ID **invariato** (`9e2becbb…`); `hermes cron list` → 2 job attivi.
- Esiti dei test di capability documentati in §6.

### A1 — Backup Indipendente da TrueNAS (I6)
1. Playbook `pve_fw_hermes_backup.yml` (`--check --diff`, poi apply):
   - `qm set 101 --scsi1 local-zfs-sata:20,discard=on,ssd=1,backup=0` (hot-plug);
   - in VM 101: filesystem sul nuovo disco, mount per UUID su `/opt/hermes-backup` (`nofail`), migrazione del contenuto;
   - dataset `zfs-sata/vzdump`, storage Proxmox `local-sata-dump` (`content backup`, nodo `pve-fw`);
   - job `vzdump` settimanale (dom `04:00`), VM 101, `mode snapshot`, `compress zstd`, `prune keep-last=4`;
   - install di `hermes-backup.sh` + unit systemd da Git.
2. `hermes-backup.sh`: `--exclude='.env'`; `flock -w 30` sul lock di ogni `diag/<sistema>/` durante l'rsync (con il layout attuale: `diag/.diag.lock`).
3. Nessuna modifica a PBS, Rsync Task `#1`, Snapshot `#7`, Replication `#3`.

**Gate GA1**
- `findmnt /opt/hermes-backup` → device diverso da `/`.
- `hermes-backup.service` exit 0; nuova snapshot in `hourly/`; `find /opt/hermes-backup -name .env` → 0.
- `vzdump 101 --storage local-sata-dump` manuale → `TASK OK`; `zstd -t` OK.
- Rsync Task `#1` al `:15` successivo → `SUCCESS`.
- Playbook rieseguito → `changed=0`.

### A2 — Identità `executor-ro` + `diag-ro`, Sensore v1 non Privilegiato (I5)
1. Segreti SOPS `truenas-diag-ro.enc.yaml`; proiezione della sola chiave privata in `/opt/mcp-fleet/secrets/host-secrets/diag_ro_id_ed25519` (`0400`). La password resta solo in SOPS (usata dal provisioning; break-glass Web UI in sola lettura).
2. `provision_diag_ro.py --check` → `--apply` (dal Mac, `sops -d`, solo `midclt`, persistente):
   - gruppo `diag-ro`; utente `diag-ro` (gruppi `diag-ro` + `systemd-journal`, home persistente su pool, shell `/usr/bin/bash`, password da SOPS, `ssh_password_enabled: false`, `smb: false`, `sshpubkey` con `restrict,from="10.10.20.10"`);
   - `sudo_commands: []`, `sudo_commands_nopasswd: ["/mnt/oliraid/bin/diag/diag-docker-state \"\""]`;
   - gruppo `diag-ro` nel privilegio id 2 (`READONLY_ADMIN`);
   - `/mnt/oliraid/bin/diag/` `root:root 0755` + wrapper `root:root 0755` (verifica `sha256`);
   - `--check` riporta drift anche sull'hash di `check-sync-flood.py`.
3. Executor (minor bump): utente `executor-ro` (UID 1001); `/home/executor` resta `0700`; staging chiave `diag-ro` (`0600`), `known_hosts` limitato a `10.10.20.50`, `ssh_config_ro` (`User diag-ro`, `IdentitiesOnly yes`), token RO di proprietà `executor-ro`; `gosu executor-ro uvicorn …`; `main.py` registra su HTTP solo `read_only && http_surface`.
4. Sensore v1: `SSH_TARGET=diag-ro@10.10.20.50`; `sudo journalctl` → `journalctl`; `sudo zpool` → `zpool`; `sudo midclt` → `midclt`; `sudo tail` → lettura diretta; rimozione di `evaluate_anomalies`/digest/notifiche/state locali (solo `--stateless`). **Nessun campo nuovo.**
5. Rollout: commit → GHCR → digest in compose → `up -d homelab-executor`.

**Gate GA2 (Sicurezza + Non-regressione)**
- `provision_diag_ro.py --check` → 0 drift; seconda `--apply` → nessuna modifica.
- Come `diag-ro`: `journalctl --list-boots`, `zpool status -x`, `midclt call alert.list`, `midclt call replication.query` → OK.
- Negativi innocui: `sudo -n true` → rifiutato; `sudo -n /mnt/oliraid/bin/diag/diag-docker-state --x` → rifiutato; `midclt call pool.dataset.delete __authz_probe__/x` → errore di **permesso**; login SSH con password → rifiutato; connessione da IP ≠ `10.10.20.10` → rifiutata.
- Nel container: `docker exec -u executor-ro homelab-executor cat /home/executor/.config/sops/age/keys.txt` e `…/.ssh/id_ed25519` → **Permission denied**; uvicorn gira come `executor-ro`.
- `GET /executor/api/tools` (token RO) → solo `truenas_sync_flood_diag`; `go.py` via `:2222` elenca ancora tutti i tool.
- **Non-regressione dati**: payload post-change vs pre-change (stesso momento ± 1 tick) → stesse chiavi e stessi valori per `ssh_ok`, `boot_id`, `reset_reasons`, `zpool_status_x`, `zpool_list`, `services`, `edac_ce`, `ups`, `replication`, `alerts`, `declared_mode` (tollerate solo le variazioni fisiche: temperature, memoria, uptime).
- `grep -c "send_telegram\|send_email\|evaluate_anomalies" collect_truenas_diag.py` → 0.
- Tick live ×3 → `exit 0`, 0 messaggi spuri.

### A3 — Profile Distribution a Moduli, Envelope & Motore Generico (I1, I3, I4-hardening)
1. `schemas/hermes-monitor/sensor-envelope.schema.json` (progettato per TrueNAS **e** OPNsense: `epoch_id` generico).
2. `scripts/common/envelope.py`: validazione + **adattatore v1 → envelope** (il sensore resta v1 fino al Piano B; l'adattatore garantisce anche il rollback del Piano B).
3. `scripts/common/engine.py` + `diag_io.py`: meccanica estratta dal tick legacy (dedupe per chiave+epoch, cooldown 2h, down ≥2 tick con `declared_mode ≠ OFF`, `UNKNOWN` = non OFF, recovery, `expected_off`, JSONL mensile, retention 12 mesi, `state.json` atomico) + `flock`; predisposti (scritti ma non consumati in A) WARN streak, `signature.txt` con rate-limit, raggruppamento multi-sistema.
4. `scripts/truenas/rules.py` e `truenas/digest.py`: porting **1:1** delle regole e del digest v1. Entrypoint `truenas_tick.py`/`truenas_digest.py` come wrapper.
5. Formato dati su disco: **invariato** in A (stesso `history-YYYY-MM.jsonl` e `state.json`, stesso percorso `diag/`). La migrazione a `diag/truenas/` avviene nel Piano B.
6. `config.yaml`: import del live + `agent.disabled_toolsets` (`terminal`, `file`, `code_execution`, `browser`, `delegation`, `skills`, `cronjob`, `memory`, nomi esatti validati con `hermes tools`/`hermes cron doctor`); `platform_toolsets.telegram: [bifrost_ro]` invariato.
7. `distribution.yaml` (`distribution_owned: [SOUL.md, config.yaml, cron, scripts, distribution.yaml]`), `cron/jobs.json` con gli **id live** e `script:` puntati ai nuovi entrypoint.
8. `deploy-telegram-ro.sh`: rsync `--delete --checksum` → `/opt/hermes/dist/telegram-ro/` (mount `:ro`); prima volta `hermes profile install /opt/dist/telegram-ro --force -y`; poi `hermes profile update telegram-ro --force-config -y`; `--check` = sha256 dei file distribuiti + `jq` dei campi di definizione di `cron/jobs.json` + conteggio orfani.
9. Rimozione di `legacy/` solo dopo GA3.

**Gate GA3 (Non-regressione differenziale)**
- **Test differenziale**: legacy tick/digest vs nuovo engine sugli stessi input (snapshot A0 + tutta la matrice G4 di [[hermes-truenas-sync-flood-monitor]]) → **stdout identico** e `state.json` equivalente (chiavi aggiuntive ammesse solo se predisposte: streak, firma) per ogni caso.
- Validazione JSON Schema dell'envelope prodotto dall'adattatore su 100 record reali → 0 errori.
- `deploy-telegram-ro.sh --check` → **0 drift, 0 orfani**; seconda `--apply` → nessuna modifica.
- `hermes cron list`: stessi id `2d3c6750ed00`/`33b32262b297`, `repeat.completed` **preservato**, stato `scheduled`.
- Hardening: job di prova **in pausa** con `enabled_toolsets: [terminal]` → toolset risolti senza `terminal`; job rimosso subito.
- Live: tick ×3 → 3 record identici per forma ai precedenti, 0 messaggi; digest forzato → stesso contenuto del digest legacy sugli stessi dati; chat Telegram ancora funzionante con `executor_ro`.

---

## 5. Piano di Rollback

| Fase | Azione | Tempo |
| :--- | :--- | :--- |
| A3 | Ripristino profilo dal backup `manual-pre-A` **oppure** `cron edit` dei 2 id verso gli script legacy (ancora presenti in `legacy/` fino a GA3) + `restart hermes-agent` | < 5 min |
| A2 | Digest executor pre-A2 (annotato in §6) + `up -d homelab-executor`; il sensore precedente usa ancora `olindo`; `provision_diag_ro.py --remove` | < 10 min |
| A1 | Revert `hermes-backup.sh`; job `vzdump` disabilitato; disco `scsi1` lasciato in posto (rimozione solo con conferma: distruttiva) | < 5 min |
| A0 | Nessun cambio runtime (pin della stessa immagine) | — |

---

## 6. Registro Esecuzione (da compilare)

| Voce | Valore |
| :--- | :--- |
| Digest executor pre-A2 | `ghcr.io/pindaroli/homelab-executor@sha256:5fd7fae4c1324c046997ca0b83fb235541ddd4d5c111531511f8143a207e47bd` (da riconfermare) |
| RepoDigest `hermes-main` | — (Image ID `sha256:9e2becbb852d515be0261ae813bffbfc5bd0389446e90e7518f93b4d58be90a0`) |
| Capability Hermes (sottocartelle `script:`, install da dir `:ro`, seed in pausa) | — |
| Digest executor post-A2 | — |
| Esito test differenziale GA3 | — |

---

## 7. Rischi Residui
1. Hermes come `root` nel container condiviso con kubeconfig/talosconfig admin (mitigato da `agent.disabled_toolsets`; isolamento kernel rimandato).
2. Profilo `default` e Bifrost `:4000/mcp` non autenticato (piano separato).
3. Password `diag-ro` abilita login Web UI in sola lettura (solo SOPS).
4. Off-site non coperto.

## Relazioni
- Pattern: [[hermes-external-monitor-pattern]]
- Piano successivo: [[hermes-truenas-agentic-diagnostics]] (Piano B)
- Base attiva: [[hermes-truenas-sync-flood-monitor]]
- Architettura: [[hermes-truenas-diagnostic-architecture]]
