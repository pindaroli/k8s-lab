---
title: "Piano A: Fondazione Hermes External Monitor (Profile Distribution, motore generico, identità RO, backup indipendente)"
type: plan
status: archived
revision: 2
certified_for_ai: false
completed_at: "2026-12-27"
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

# Piano A (rev. 2): Fondazione Hermes External Monitor

> [!NOTE]
> **Revisione 2 (`2026-12-27`, post red-team `consulto-piano`)**: recepisce le 4 correzioni P0 e le decisioni architetturali approvate dall'utente:
> 1. **Wrapper root unificato su path `root:root 0755`** (`/mnt/stripe/diag-bin/truenas-diag-root-probe`) per le 4 letture `journalctl` v1 in A2 (poiché `systemd-journal` gid `102` è `builtin` + `immutable` su TrueNAS 27 e `/mnt/oliraid` è `0777 olindo:k8s`), con home `diag-ro` sotto `/mnt/stripe/homes/diag-ro`.
> 2. **Zero password per `diag-ro`** (`password_disabled: true`, `smb: false`, solo chiave SSH con `restrict,from="10.10.20.10"`) e iscrizione diretta al gruppo built-in `truenas_readonly_administrators` (`id: 41`, `gid: 951`) senza modificare il privilegio built-in id `2`.
> 3. **Fix immediato in A3 del bug di dedupe permanente** su chiavi di stato non legate a `boot_id` (`service:*`, `zpool:*`, `edac:*`, `ups:*` rimosse da `sent_anomaly_keys` al rientro dell'anomalia, sanando `"service:docker:inactive"` oggi bloccato in `diag/state.json`), più hardening di `homelab-executor` (`tmpfs: /home/executor-ro`, `EXECUTOR_RO_TOKEN_FILE`, `~/.ssh/...`) e `docker exec -u hermes` in `deploy-telegram-ro.sh`.
> 4. **Anticipo in A3 del layout definitivo `diag/truenas/`** con lock unico di profilo **`diag/.diag.lock`** e rimozione da A3 del codice inattivo di Piano B (`WARN streak`, `signature.txt`, grouping multi-sistema).
>
> Prerequisito bloccante del Piano B [[hermes-truenas-agentic-diagnostics]].

## 1. Obiettivo & Perimetro

Costruire la **piattaforma comune** definita dal pattern [[hermes-external-monitor-pattern]] (rev. 2: I1, I2, I3, I4-hardening, I5, I6) partendo dallo Strato 1 TrueNAS già attivo ([[hermes-truenas-sync-flood-monitor]]).

> [!IMPORTANT]
> **Vincolo centrale: comportamento invariato (salvo 1 bugfix approvato).** A fine Piano A gli alert, il digest delle `08:00` e i dati raccolti sono **identici** a quelli attuali, con **una sola differenza migliorativa dichiarata**: le chiavi d'allerta di stato non legate a `boot_id` (`scope="condition"`, es. `service:docker:inactive`) vengono rimosse da `sent_anomaly_keys` appena la condizione torna sana, anziché restare silenziate per sempre. Ogni nuova funzionalità (Schema v2, nuove regole, `WARN streak`, `signature.txt`, MCP storico/note, analisti LLM) appartiene al Piano B.

**Dentro:** import in Git dello stato live, pin di Hermes per `RepoDigest`, backup indipendente da TrueNAS con migrazione zero-gap e bonifica `.env`, identità `executor-ro`/`diag-ro` (`password_disabled: true`, `truenas_readonly_administrators`, wrapper `root:root 0755` `/mnt/stripe/diag-bin/truenas-diag-root-probe` per le sole query `journalctl` v1), conversione di `telegram-ro` in Profile Distribution a moduli (deployata come `hermes` `uid=1000` con pulizia orfani in `scripts/`), migrazione immediata dei dati in **`diag/truenas/`** sotto lock unico `diag/.diag.lock`, envelope JSON + normalizzatore `v1`/`v2`, motore generico v1 + fix reset chiavi `condition`, hardening completo `agent.disabled_toolsets` + `platform_toolsets.cron: []`, consolidamento Wiki delle entità toccate da A.

**Fuori (Piano B):** Schema v2 del sensore (estensione di `truenas-diag-root-probe` a `docker_containers` e `journal_err_35m`, `backup_tasks`, `os_health`, redazione), nuove regole v2, `WARN streak`, `signature.txt` rate-limited e raggruppamento multi-sistema, MCP `history`/`notes`, skill `lab-topology`/`truenas-diag`, riscrittura `SOUL.md`, analisti LLM, skill `hermes-monitor-onboarding` e promozione del pattern ad `active`.

### Evidenze di partenza (verifiche read-only + red-team `2026-12-27`)
| Fatto verificato | Fonte |
| :--- | :--- |
| `truenas_flood_tick.py` (12.966 B, con `--now`) e `truenas_flood_digest.py` (9.236 B, **senza** `--now`) esistono solo su `mcp-host`; `check-sync-flood.py` (3.113 B) solo su TrueNAS | `git ls-files`, `ls` live |
| Job live: tick `2d3c6750ed00` (`9,39 * * * *`), digest `33b32262b297` (`0 8 * * *`, `grace_minutes: 120`, `catch_up: true`), `Europe/Rome`, `no_agent: true` | `cron/jobs.json` live |
| Bug attivo in `diag/state.json`: `"service:docker:inactive"` presente permanentemente in `sent_anomaly_keys` (non viene mai rimosso al rientro di `docker`); `reboot:<boot_id>` è `WARN` ma notificato subito tramite eccezione `startswith("reboot:")` | `diag/state.json` e `truenas_flood_tick.py` live |
| `hermes-main` (`RepoDigest`: `nousresearch/hermes-agent@sha256:9e2becbb852d515be0261ae813bffbfc5bd0389446e90e7518f93b4d58be90a0`): PID 1 `s6-svscan` gira come `root`, ma `gateway-telegram-ro` gira come **`hermes` (`uid=1000`)** = `olindo` sull'host (`config.yaml` e `jobs.json` sono `0600 1000:1000`) | `docker image inspect`, `s6` run script, `ls -la` |
| Codice Hermes `v1.0.8`: `install --force` / `update --force-config` funzionano da mount `:ro` e fondono `cron/jobs.json` per id preservando `repeat.completed` e `scheduled`; `_merge_dir` su `scripts/` **non** cancella file top-level rimossi; `script:` accetta sottocartelle ma con `sys.path[0]` nella sottocartella; `agent.disabled_toolsets` è sottratto a granularità di singolo tool dopo `enabled_toolsets` | `profile_distribution.py`, `job_definition.py`, `scheduler.py`, `scheduler_script.py`, `toolsets.py` |
| TrueNAS `27.0.1`: `systemd-journal` (`id: 70`, `gid: 102`) è `builtin: true, immutable: true` (**vietato** in `user.create`/`group.update`); `truenas_readonly_administrators` (`id: 41`, `gid: 951`) è in `ALLOWED_BUILTIN_GIDS`; `password_disabled: true` consente SSH pubkey (`restrict,from=`) e `midclt` via socket UNIX (`truenas-unix` PAM); `validate_sudo_commands` accetta `"/path/cmd \"\""` ma richiede che il binario esista già con `+x` | `midclt call *.query` live, sorgenti `truenas/middleware` (`constants.py`, `user_validate.py`, `utils.py`, `sudoers.mako`, `truenas-unix.mako`) |
| Path TrueNAS: `/mnt/oliraid` è `0777 olindo:k8s` senza sticky bit (inidoneo a wrapper `sudo` e home SSH), mentre `/mnt/stripe` è **`0755 root:root`** (`/`, `/mnt`, `/mnt/stripe` tutti `0:0 0755`) | `ls -ld` live |
| `homelab-executor`: rootfs `read_only: true` con `tmpfs` oggi solo su `/tmp`, `/run`, `/home/executor`; `main.py` legge `/home/executor/.executor_ro_token` e `/etc/ssh/ssh_config` cabla `/home/executor/.ssh/...`; nessuno degli altri 14 tool `read_only: true` ha consumer HTTP/MCP attivi | `docker-compose.yaml`, `main.py`, `ssh_config`, `bifrost/config.json`, `mcp_config.json` |
| Backup: VM `pbs` ospitata da TrueNAS; `/opt/hermes-backup` oggi su `/dev/sda1` (54% usato) contiene già file `.env`; TrueNAS Rsync Task `#1` fa `PULL` da `/opt/hermes-backup/staging/` a `:15` con **`delete: true`**; `zfs-sata` su `pve-fw` libero (1,64 TiB, MX500 `UDMA_CRC=3852` storico stabile) | `rsynctask.query`, `lsblk`/`df`, [[PVE_FW]] |

---

## 2. Architettura Risultante

```mermaid
flowchart LR
    subgraph GIT["Git k8s-lab"]
        DIST["scripts/hermes/telegram-ro/<br/>distribution.yaml, config.yaml, SOUL.md,<br/>scripts/common/, scripts/truenas/, cron/jobs.json"]
        SCH["schemas/hermes-monitor/<br/>sensor-envelope.schema.json"]
        PROV["scripts/truenas/diag-ro/provision_diag_ro.py<br/>scripts/truenas/diag-ro/truenas-diag-root-probe<br/>scripts/truenas/postinit/check-sync-flood.py"]
        EXI["docker/homelab-executor/ (executor-ro)<br/>scripts/mcp_tools.yaml (http_surface)"]
        ANS["ansible/playbooks/infrastructure/<br/>pve_fw_hermes_backup.yml"]
    end
    DIST -->|"deploy-telegram-ro.sh (-u hermes)"| HER["hermes-main (RepoDigest)<br/>profilo telegram-ro + diag/truenas/"]
    EXI -->|"GHCR digest + tmpfs /home/executor-ro"| EXR["homelab-executor<br/>uvicorn come executor-ro"]
    PROV -->|"midclt + /mnt/stripe/diag-bin (0:0 0755)"| TN["TrueNAS: diag-ro (no-passwd, RO admin)"]
    ANS --> PVE["pve-fw: scsi1 SATA VM 101 + vzdump"]
    HER -->|"REST + Bearer RO"| EXR -->|"SSH diag-ro (restrict,from=10.10.20.10)"| TN
```

### Layout della distribuzione (`scripts/hermes/telegram-ro/`)
```
distribution.yaml        # name, version, hermes_requires, env_requires, distribution_owned
config.yaml              # zero segreti; agent.disabled_toolsets (16 toolset); platform_toolsets.{telegram,cron}
SOUL.md                  # importato as-is in A (riscritto nel Piano B)
cron/jobs.json           # forma normalizzata Hermes; id 2d3c6750ed00, 33b32262b297
scripts/
  common/engine.py       # meccanica d'allerta v1 + reset chiavi scope="condition" (I3)
  common/envelope.py     # validazione envelope + from_v1() + normalize_record() (v1/v2)
  common/diag_io.py      # flock su diag/.diag.lock, JSONL tollerante, state atomico, retention
  truenas/rules.py       # regole TrueNAS v1 (scope epoch vs condition, notify_immediate, format hooks)
  truenas/digest.py      # contenuto e invio SMTP del digest TrueNAS (con supporto --now)
  truenas_tick.py        # entrypoint piatto job (sys.path[0] = scripts/ -> engine su diag/truenas/)
  truenas_digest.py      # entrypoint piatto job (sys.path[0] = scripts/ -> digest su diag/truenas/)
tests/                   # fixture + test differenziali e di regressione (non distribuiti)
```

---

## 3. Mappa dei File

| Percorso | Op. | Scopo |
| :--- | :--- | :--- |
| `wiki/patterns/hermes-external-monitor-pattern.md` | Aggiornato (`draft` rev. 2) | Invarianti I1–I6 allineate al red-team (`in_use_by: []` fino a B5) |
| `scripts/hermes/telegram-ro/**` | Nuovo | Distribuzione (layout §2) |
| `scripts/hermes/telegram-ro/legacy/` | Nuovo (A0, locale Git) | Copia **as-is** degli script live per il test differenziale; rimossa a fine A3 |
| `scripts/hermes/deploy-telegram-ro.sh` | Nuovo | `--check` / `--apply` (forza `docker exec -u hermes`, pota orfani in `scripts/` e `skills/`) |
| `schemas/hermes-monitor/sensor-envelope.schema.json` | Nuovo | JSON Schema envelope comune (`epoch_id` generico TrueNAS/OPNsense) |
| `scripts/hermes/hermes-backup.sh` | Modifica | `--exclude='.env'`, bonifica `.env` in `staging/`, `flock -s -w 30` su `diag/.diag.lock` |
| `ansible/playbooks/infrastructure/pve_fw_hermes_backup.yml` | Nuovo | Disco `scsi1` VM 101 su `local-zfs-sata` (`backup=0`), migrazione zero-gap con `-aHAX` e pulizia `.env`, storage `local-sata-dump` (`is_mountpoint 1`), `vzdump` settimanale VM 101, install `hermes-backup` |
| `scripts/truenas/collect_truenas_diag.py` | Modifica | `SSH_TARGET` default `diag-ro@10.10.20.50` (override env `TRUENAS_SSH_TARGET`), `journalctl` via `sudo -n /mnt/stripe/diag-bin/truenas-diag-root-probe`, `zpool`/`midclt`/lettura log senza `sudo`, rimozione codice legacy; **payload v1 invariato** |
| `scripts/truenas/diag-ro/provision_diag_ro.py` | Nuovo | Provisioning idempotente `diag-ro` + wrapper (`--check`/`--apply`/`--remove`) + verifica catena `0:0 0755` |
| `scripts/truenas/diag-ro/truenas-diag-root-probe` | Nuovo | Unico wrapper root senza argomenti in `/mnt/stripe/diag-bin/` (in A2: 4 letture `journalctl` v1; esteso a Docker in B1) |
| `scripts/truenas/postinit/check-sync-flood.py` | Nuovo (import) | Hook `POSTINIT` id `5` versionato (hash verificato da `provision_diag_ro.py --check`) |
| `secrets-sops/truenas-diag-ro.enc.yaml` | Nuovo (SOPS) | Solo `DIAG_RO_SSH_PRIVATE_KEY` e `DIAG_RO_SSH_PUBLIC_KEY` (nessuna password) |
| `docker/homelab-executor/{Dockerfile,entrypoint.sh,ssh_config,ssh_config_ro,server/main.py,VERSION}` | Modifica | Utente `executor-ro` (`UID 1001`), staging in `/home/executor-ro`, `EXECUTOR_RO_TOKEN_FILE`, `~/.ssh/...` in `ssh_config`, `gosu executor-ro uvicorn`, filtro `read_only && http_surface`, minor bump |
| `scripts/mcp_tools.yaml` | Modifica | `http_surface: true` solo su `truenas_sync_flood_diag` |
| `docker/mcp/docker-compose.yaml` | Modifica | `hermes-agent` per `RepoDigest` + mount `/opt/hermes/dist:/opt/dist:ro`; `homelab-executor` nuovo digest + `tmpfs: /home/executor-ro` |
| `wiki/entities/{PVE_FW.md,TrueNAS.md,MCP_Platform.md}` | Modifica (fine A3) | Consolidamento stato reale prodotto da Piano A (`GEMINI.md` §5.5) |

---

## 4. Fasi Operative & Gate Bloccanti

> [!IMPORTANT]
> Nessuna fase avanza senza **PASS** oggettivo del gate precedente. Test negativi solo con operazioni innocue.

### A0 — Baseline, Import in Git, Pin di Hermes per RepoDigest
1. Backup manuale su `mcp-host`: `sudo systemctl start hermes-backup.service` + archivio `tar --numeric-owner -czf /opt/hermes-backup/manual-pre-A/telegram-ro-pre-A.tgz -C /opt/hermes/HermesMain/profiles telegram-ro`.
2. Confermare i digest in §6 (`homelab-executor` `sha256:5fd7fae4…`, `hermes-main` `nousresearch/hermes-agent@sha256:9e2becbb852d515be0261ae813bffbfc5bd0389446e90e7518f93b4d58be90a0`).
3. Import **as-is** in `scripts/hermes/telegram-ro/legacy/`: `truenas_flood_tick.py`, `truenas_flood_digest.py`, `config.yaml`, `SOUL.md`, `jobs.json`; import di `/mnt/oliraid/bin/check-sync-flood.py` in `scripts/truenas/postinit/check-sync-flood.py`.
4. Pin di `hermes-agent` per `RepoDigest` in `docker/mcp/docker-compose.yaml` (stessa immagine) + sync compose su `mcp-host` e `docker compose up -d hermes-agent`.
5. Registrare lo **snapshot di riferimento** (in `scratch/hermes-A0-snapshot/`, fuori Git): ultimi 100 record di `diag/history-2026-12.jsonl` + `diag/state.json` (input del test differenziale in A3).

**Gate GA0**
- `diff -u` Git (`legacy/`) ↔ `mcp-host` per `truenas_flood_tick.py`, `truenas_flood_digest.py`, `config.yaml`, `SOUL.md` = **0**; `sha256sum` di `check-sync-flood.py` Git = TrueNAS.
- Dopo `up -d hermes-agent`: Image ID invariato (`sha256:9e2becbb852d…`); `docker exec -u hermes hermes-main hermes -p telegram-ro cron list` → 2 job `scheduled`.
- Tar `manual-pre-A/telegram-ro-pre-A.tgz` leggibile (`tar -tzf` exit 0) e snapshot A0 salvato.

---

### A1 — Backup Indipendente da TrueNAS senza Finestre Vuote (I6)
1. Aggiornare `scripts/hermes/hermes-backup.sh`:
   - aggiungere `--exclude='.env'` all'`rsync` verso `staging/`;
   - rimuovere attivamente eventuali `.env` preesistenti in `staging/`: `find "${STAGING_DIR}" -name '.env' -type f -delete`;
   - acquisire lock condiviso `flock -s -w 30` su `${SRC_ROOT}/HermesMain/profiles/telegram-ro/diag/.diag.lock` attorno allo step `rsync` di `HermesMain` (creando il lock file come `olindo:olindo` se assente).
2. Playbook `ansible/playbooks/infrastructure/pve_fw_hermes_backup.yml` (`--check --diff`, poi apply **fuori dalla finestra `:12`–`:18`** di Rsync Task `#1`):
   - su `pve-fw`: hot-plug `qm set 101 --scsi1 local-zfs-sata:20,discard=on,ssd=1,backup=0` (idempotente se `scsi1` già presente);
   - su `pve-fw`: dataset `zfs-sata/vzdump`, storage Proxmox `local-sata-dump` (`pvesm add dir local-sata-dump --path /zfs-sata/vzdump --content backup --nodes pve-fw --is_mountpoint 1`), job `vzdump` settimanale (dom `04:00`, VM `101`, `mode snapshot`, `compress zstd`, `prune-backups keep-last=4`);
   - su `mcp-host` (migrazione zero-gap che preserva hardlink e non espone mai `staging/` vuota a TrueNAS `delete: true`):
     1. `systemctl stop hermes-backup.timer`;
     2. filesystem `ext4` (`-L hermes-backup`) sul nuovo disco VirtIO SCSI, mount temporaneo su `/mnt/hermes-backup-new`, `chown olindo:olindo`;
     3. `rsync -aHAX --numeric-ids --exclude='.env' /opt/hermes-backup/ /mnt/hermes-backup-new/` + `find /mnt/hermes-backup-new -name '.env' -type f -delete`;
     4. `umount /mnt/hermes-backup-new`, voce `/etc/fstab` per `UUID=... /opt/hermes-backup ext4 defaults,noatime,nofail 0 2`, switch `mv /opt/hermes-backup /opt/hermes-backup.old && mkdir -p /opt/hermes-backup && mount /opt/hermes-backup`;
     5. verifica presenza `/opt/hermes-backup/staging/HermesMain/state.db` → `rm -rf /opt/hermes-backup.old` (libera spazio su `/dev/sda1`);
     6. installazione di `hermes-backup.sh` + unit systemd da Git e `systemctl enable --now hermes-backup.timer`.
3. Nessuna modifica a PBS, Rsync Task `#1`, Snapshot `#7`, Replication `#3`.

**Gate GA1**
- `findmnt -n -o SOURCE,TARGET,FSTYPE /opt/hermes-backup` → device diverso da `/dev/sda1` (`ext4`); spazio su `/` (`/dev/sda1`) diminuito della quota precedentemente occupata da `/opt/hermes-backup`.
- `systemctl start hermes-backup.service` → exit 0; nuova snapshot in `hourly/`; **`find /opt/hermes-backup -name '.env'` → 0 risultati**.
- Su `pve-fw`: `grep -A4 '^dir: local-sata-dump' /etc/pve/storage.cfg` contiene `is_mountpoint 1`; `vzdump 101 --storage local-sata-dump --mode snapshot --compress zstd` manuale → `TASK OK` + `zstd -t` OK; `zpool status -x zfs-sata` → `all pools are healthy` e `UDMA_CRC_Error_Count` invariato (`3852`).
- Su TrueNAS, dopo il `:15` successivo: Rsync Task `#1` → `state == "SUCCESS"` e `find /mnt/stripe/hermesAgent -name '.env'` → `0`.
- Riesecuzione playbook Ansible → `changed=0, failed=0`.

---

### A2 — Identità `executor-ro` + `diag-ro` e Sensore v1 non Privilegiato (I2, I5)
1. Segreti SOPS `secrets-sops/truenas-diag-ro.enc.yaml` con **soli** `DIAG_RO_SSH_PRIVATE_KEY` e `DIAG_RO_SSH_PUBLIC_KEY` (ed25519 dedicata); proiezione della chiave privata in `/opt/mcp-fleet/secrets/host-secrets/diag_ro_id_ed25519` (`0400`, owner `root` o `1000`).
2. `scripts/truenas/diag-ro/truenas-diag-root-probe` (Python stdlib, zero argomenti: se `len(sys.argv) != 1` esce con `rc=2`): esegue in sola lettura le 4 estrazioni `journalctl` v1 (`recent_boots`, `reset_reasons`, `kernel_hw_errors`, `prev_boot_tail`) con gli stessi identici filtri/limiti di `collect_truenas_diag.py` ed emette un singolo JSON su stdout.
3. `scripts/truenas/diag-ro/provision_diag_ro.py` (`--check` → `--apply`, dal Mac):
   - **Passo 1 (filesystem root-owned prima del DB utenti)**: crea `/mnt/stripe/diag-bin` (`root:root 0755`), `/mnt/stripe/homes` (`root:root 0755`) e installa `/mnt/stripe/diag-bin/truenas-diag-root-probe` (`root:root 0755`, verifica `sha256`). Verifica che **ogni** componente da `/` a `/mnt/stripe/diag-bin/truenas-diag-root-probe` e `/mnt/stripe/homes` abbia `uid=0, gid=0` e `mode & 0o022 == 0`.
   - **Passo 2 (`midclt` persistente, dopo che il wrapper esiste ed è eseguibile)**:
     - gruppo locale `diag-ro` (`smb: false`);
     - utente `diag-ro`: gruppo primario `diag-ro`, gruppo ausiliario **`truenas_readonly_administrators` (`id: 41`, `gid: 951`)**, `home: "/mnt/stripe/homes/diag-ro"` (`home_create: true`, `home_mode: "700"`), `shell: "/usr/bin/bash"`, **`password_disabled: true`**, `ssh_password_enabled: false`, `smb: false`, `sshpubkey: 'restrict,from="10.10.20.10" ssh-ed25519 AAAA...'`, `sudo_commands: []`, `sudo_commands_nopasswd: ["/mnt/stripe/diag-bin/truenas-diag-root-probe \"\""]`. Nessuna modifica al privilegio built-in id `2`.
   - `--check` verifica assenza di drift su gruppo, utente, pubkey, sudoers, catena `0:0` degli antenati, `sha256` di `truenas-diag-root-probe` e `sha256` di `/mnt/oliraid/bin/check-sync-flood.py`.
   - **Pre-test disaccoppiato prima del build container**: da `mcp-host` (`10.10.20.10`) verificare login SSH di `diag-ro` e output di `sudo -n /mnt/stripe/diag-bin/truenas-diag-root-probe`, `zpool status -x`, `midclt call alert.list`.
4. `homelab-executor` (minor bump `VERSION` `1.1` → `1.2`) + `docker-compose.yaml`:
   - `Dockerfile`: creare gruppo/utente `executor-ro` (`UID 1001`, `GID 1001`, home `/home/executor-ro`, shell `/usr/sbin/nologin`); `ENV EXECUTOR_RO_TOKEN_FILE=/home/executor-ro/.executor_ro_token`;
   - `ssh_config` (`/etc/ssh/ssh_config`): sostituire `/home/executor/.ssh/...` con `~/.ssh/...` così da non interferire con `executor-ro`;
   - `docker-compose.yaml`: aggiungere `- /home/executor-ro` a `homelab-executor.tmpfs` (obbligatorio su `read_only: true`);
   - `entrypoint.sh`: `/home/executor` resta `0700 executor:executor`; creare `/home/executor-ro/.ssh` (`0700 executor-ro:executor-ro`), installare `/run/host-secrets/diag_ro_id_ed25519` → `/home/executor-ro/.ssh/id_ed25519` (`0600`), `known_hosts` limitato alla chiave host di `10.10.20.50` (`0644`), `/home/executor-ro/.ssh/config` (`Host 10.10.20.50`, `User diag-ro`, `IdentityFile ~/.ssh/id_ed25519`, `IdentitiesOnly yes`, `0600`) e `/home/executor-ro/.executor_ro_token` (`0400 executor-ro:executor-ro`); avviare `gosu executor-ro uvicorn …`;
   - `server/main.py`: registrare sulle superfici HTTP/MCP solo i tool con `bool(read_only) is True and bool(http_surface) is True` (in `scripts/mcp_tools.yaml`: `http_surface: true` solo su `truenas_sync_flood_diag`).
5. Sensore v1 (`scripts/truenas/collect_truenas_diag.py`):
   - `SSH_TARGET = os.environ.get("TRUENAS_SSH_TARGET", f"diag-ro@{LAN_IP}")` (consente override manuale da Mac);
   - sostituire i 4 `sudo journalctl` con `sudo -n /mnt/stripe/diag-bin/truenas-diag-root-probe`; `sudo zpool` → `zpool`; `sudo midclt` → `midclt`; `sudo tail` → lettura diretta Python di `/mnt/oliraid/bin/sync-flood-check.log`;
   - rimuovere `evaluate_anomalies`, `build_daily_digest`, `send_telegram`, `send_email`, `load_sops_json` e gestione stato/history locale (solo sensore stateless; `--stateless` accettato come no-op di compatibilità CLI con `mcp_tools.yaml`). **Nessun campo nuovo o rinominato.**
6. Rollout: commit/push su branch/repo → build GHCR → nuovo digest in `docker/mcp/docker-compose.yaml` → `docker compose up -d homelab-executor`.

**Gate GA2 (Sicurezza + Non-regressione)**
- `provision_diag_ro.py --check` → 0 drift; seconda `--apply` → 0 modifiche.
- Catena path sicura su TrueNAS: `stat -c '%u:%g %a %n' / /mnt /mnt/stripe /mnt/stripe/diag-bin /mnt/stripe/diag-bin/truenas-diag-root-probe /mnt/stripe/homes` → tutti `0:0` e nessun bit `022` attivo.
- Come `diag-ro` (da `10.10.20.10`): `sudo -n /mnt/stripe/diag-bin/truenas-diag-root-probe | jq -e 'has("recent_boots","reset_reasons","kernel_hw_errors","prev_boot_tail")'`, `zpool status -x`, `midclt call alert.list`, `midclt call replication.query` → OK.
- Negativi innocui: `sudo -n true` → rifiutato; `sudo -n /mnt/stripe/diag-bin/truenas-diag-root-probe --x` → rifiutato; `midclt call system.general.update '{}'` → errore di permesso (`[EACCES]`); login SSH con password → rifiutato; connessione SSH come `diag-ro` da Mac Studio (`10.10.20.100`) → rifiutata.
- Nel container `homelab-executor`: `ps -o user=,comm= -C uvicorn` (o `/proc/$PID/status`) → `executor-ro`; `docker exec -u executor-ro homelab-executor cat /home/executor/.config/sops/age/keys.txt` e `…/.ssh/id_ed25519` → **Permission denied**.
- `GET /executor/api/tools` (con Bearer RO) → HTTP `200`, `count == 1`, solo `truenas_sync_flood_diag`; senza token → `401`; `go.py` via SSH `:2222` (come `executor`) elenca ancora tutti i 24 tool.
- **Non-regressione dati**: payload `POST /executor/api/run/truenas_sync_flood_diag` post-change vs pre-change (±1 tick) → stesse chiavi top-level e valori coerenti per `ssh_ok`, `boot_id`, `reset_reasons`, `zpool_status_x`, **`pools`**, `services`, `edac_ce`, `edac_ue`, `ups`, **`replications`**, `alerts`, `declared_mode`, `sync_flood_log_tail` (tollerate solo variazioni fisiche: temperature, memoria, load, uptime, `collector_duration_ms`).
- `grep -cE "send_telegram|send_email|evaluate_anomalies|load_sops_json" scripts/truenas/collect_truenas_diag.py` → `0`.
- Tick live ×3 → `exit 0`, 0 messaggi spuri.

---

### A3 — Profile Distribution, Layout `diag/truenas/`, Envelope & Motore Generico (I1, I3, I4-hardening, I6)
1. `schemas/hermes-monitor/sensor-envelope.schema.json` (`epoch_id` generico per TrueNAS e OPNsense) + `scripts/common/envelope.py`: validazione schema, `from_v1(rec)` (adattatore sensore v1 → envelope in memoria) e **`normalize_record(raw)`** (legge indifferentemente record JSONL v1 piatti ed envelope v2+, garantendo continuità storica al Piano B).
2. `scripts/common/engine.py` + `diag_io.py`:
   - meccanica deterministica v1 estratta dal tick legacy: dedupe per chiave, cooldown `7200s`, down ≥2 tick con `declared_mode ≠ OFF` (`UNKNOWN` = non OFF), recovery, `expected_off`, JSONL mensile, retention 12 mesi, `state.json` atomico;
   - **lock unico di profilo `diag/.diag.lock`** (`flock -x` nei tick, `flock -s` in lettura);
   - **bugfix approvato sulle chiavi di stato (`scope="condition"`)**: quando `reachable == true`, le chiavi `scope="condition"` presenti in `sent_anomaly_keys` ma **assenti** dalle anomalie del tick corrente vengono rimosse da `sent_anomaly_keys` (mentre le chiavi `scope="epoch"` come `sync_flood:<boot_id>` e `reboot:<boot_id>` restano conservate negli ultimi 200 elementi);
   - supporto a `notify_immediate: bool` per anomalia e hook di rendering per sistema; **nessun codice inattivo** di Piano B (`WARN streak`, `signature.txt`, multi-sistema rimandati a B2/B4).
3. `scripts/truenas/rules.py` e `scripts/truenas/digest.py`: porting 1:1 delle regole v1 (`reboot:<boot_id>` con `severity="WARN", scope="epoch", notify_immediate=True`; `sync_flood:<boot_id>` con `scope="epoch"`; `zpool:*`, `service:*`, `edac:*`, `ups:*` con `scope="condition"`) e del digest 24h (con parametro **`--now <ISO>`** aggiunto anche al digest per test deterministici). Wrapper piatti `scripts/truenas_tick.py` e `scripts/truenas_digest.py` puntati a **`HERMES_HOME/diag/truenas/`**.
4. Formato record su disco in `diag/truenas/history-YYYY-MM.jsonl`: record v1 piatto invariato in A (il passaggio alla scrittura di envelope v2 nativo avviene in Piano B1/B2, letto tramite `normalize_record`).
5. `config.yaml`: import del live + `agent.disabled_toolsets` completo (**16 toolset**: `terminal`, `file`, `code_execution`, `browser`, `delegation`, `skills`, `cronjob`, `memory`, `web`, `connections`, `computer_use`, `kanban`, `image_gen`, `video_gen`, `tts`, `session_search`) + **`platform_toolsets.cron: []`** (fail-closed) + `platform_toolsets.telegram: [bifrost_ro]`.
6. `distribution.yaml` (`distribution_owned: [SOUL.md, config.yaml, cron, scripts, distribution.yaml]`) e `cron/jobs.json` in **forma normalizzata Hermes** (`schedule` oggetto, esatti `JOB_DEFINITION_FIELDS` live) con id `2d3c6750ed00` (`script: "truenas_tick.py"`) e `33b32262b297` (`script: "truenas_digest.py"`).
7. Mount `/opt/hermes/dist:/opt/dist:ro` su `hermes-agent` in `docker/mcp/docker-compose.yaml` (`docker compose up -d hermes-agent`).
8. `scripts/hermes/deploy-telegram-ro.sh`:
   - `rsync -a --delete --checksum --chmod=Du=rwx,Dg=rx,Do=rx,Fu=rw,Fg=r,Fo=r` verso `/opt/hermes/dist/telegram-ro/`;
   - esecuzione **obbligatoria come `-u hermes` (`uid=1000`)**: prima installazione `docker exec -u hermes hermes-main hermes profile install /opt/dist/telegram-ro --force -y`, successive `docker exec -u hermes hermes-main hermes profile update telegram-ro --force-config -y`;
   - potatura esplicita dei file top-level orfani in `profiles/telegram-ro/scripts/` (rimuove i vecchi `truenas_flood_tick.py` e `truenas_flood_digest.py`, preservando `__pycache__`) e `skills/` (esclusi dotfile);
   - migrazione idempotente una tantum (in finestra tra due tick, con `cron pause` → `mv` → `cron resume` se `diag/history-*.jsonl` o `diag/state.json` esistono ancora nella root `diag/`): spostamento atomico in **`diag/truenas/`** lasciando il lock condiviso in `diag/.diag.lock`;
   - `--check`: SHA-256 di tutti i file distribuiti, confronto `jq` normalizzato dei `JOB_DEFINITION_FIELDS` in `cron/jobs.json`, conteggio orfani in `cron/jobs.json` + `scripts/` + `skills/` = `0`, `find profiles/telegram-ro ! -user olindo` = `0`.
9. Dopo PASS di GA3: rimozione di `scripts/hermes/telegram-ro/legacy/`, consolidamento Wiki (`PVE_FW.md`, `TrueNAS.md`, `MCP_Platform.md`, allineamento riferimenti confine A/B in `hermes-truenas-agentic-diagnostics.md` e `hermes-truenas-diagnostic-architecture.md`) ed esecuzione di `python3 scripts/network/validate_network.py && python3 scripts/wiki/build_wiki_context.py`.

**Gate GA3 (Non-regressione differenziale, Sicurezza & Migrazione `diag/truenas/`)**
- **Test differenziale**:
  - tick legacy vs nuovo engine su snapshot A0 + intera matrice G4 di [[hermes-truenas-sync-flood-monitor]] → **`stdout` byte-identico** su tutti i 10 casi G4 e `state.json` equivalente (unica differenza ammessa e verificata con test dedicato: **caso G4-bis** `service:docker:inactive` → tick sano → nuovo `service:docker:inactive` emette **2** alert col nuovo engine contro 1 col legacy);
  - digest legacy vs nuovo digest sugli stessi dati (snapshot A0 in `--state-dir` temporanea con `--no-email` e clock congelato nello stesso minuto) → **`stdout` e corpo email identici** (vietato usare `--force` contro `diag/truenas/state.json` live prima delle `08:00`).
- Validazione JSON Schema dell'envelope prodotto da `from_v1()` e round-trip `normalize_record()` su 100 record reali → 0 errori.
- `deploy-telegram-ro.sh --check` → **0 drift, 0 orfani, 0 file con `uid != 1000`**; seconda `--apply` → nessuna modifica.
- `docker exec -u hermes hermes-main hermes -p telegram-ro cron list`: stessi id `2d3c6750ed00`/`33b32262b297`, `repeat.completed` preservato, stato `scheduled`.
- **Hardening toolset** (verifica in sola lettura come `hermes` su `cron.scheduler._resolve_cron_enabled_toolsets` + `tools.toolsets._select_tool_names` senza sporcare `jobs.json` live): un job con `enabled_toolsets: ["terminal", "web", "file"]` e un job con `enabled_toolsets: null` risolvono **0 tool proibiti** (`terminal`, `process_manage`, `web_extract`, `web_search`, `read_file`, `write_file`, `execute_code`, `delegate_task`, `cronjob_manage`, `memory` tutti assenti).
- **Live**:
  - storico completo presente in `diag/truenas/` (conteggio righe invariato + nuovi tick) e `"service:docker:inactive"` **rimosso** automaticamente da `diag/truenas/state.json` al primo tick sano;
  - tick ×3 → 3 record validi in `diag/truenas/history-YYYY-MM.jsonl`, 0 messaggi spuri;
  - `systemctl start hermes-backup.service` → exit 0 con lock `diag/.diag.lock` e `diag/truenas/` presente in `staging/`;
  - chat Telegram `telegram-ro` funzionante con `executor_ro`;
  - `validate_network.py` e `build_wiki_context.py` exit 0.

---

## 5. Piano di Rollback

| Fase | Azione | Tempo |
| :--- | :--- | :--- |
| **A3** | Ripristino profilo come `olindo` (`uid=1000`) da `/opt/hermes-backup/manual-pre-A/telegram-ro-pre-A.tgz` (riportando eventuali nuovi record da `diag/truenas/` a `diag/`) + `docker compose restart hermes-agent` | < 5 min |
| **A2** | (1) Ripristino digest executor pre-A2 (§6) e rimozione `tmpfs: /home/executor-ro` se necessario → `docker compose up -d homelab-executor` (torna subito a `olindo@10.10.20.50`); (2) verifica 1 tick OK; (3) `provision_diag_ro.py --remove` | < 10 min |
| **A1** | Revert `hermes-backup.sh` + `vzdump` job disabilitato; `scsi1` lasciato montato su `/opt/hermes-backup` (se si dovesse mai smontare, **prima** sincronizzare a ritroso `staging/` sulla directory sottostante fuori finestra `:12`–`:18` per non far svuotare TrueNAS da Rsync Task `#1` `delete: true`; rimozione disco `scsi1` solo su conferma utente) | < 5 min |
| **A0** | Nessun cambio runtime (pin per digest della stessa immagine già in esecuzione) | — |

---

## 6. Registro Esecuzione (da compilare)

| Voce | Valore |
| :--- | :--- |
| Digest executor pre-A2 | `ghcr.io/pindaroli/homelab-executor@sha256:5fd7fae4c1324c046997ca0b83fb235541ddd4d5c111531511f8143a207e47bd` (verificato live `2026-12-27`) |
| RepoDigest `hermes-main` | `nousresearch/hermes-agent@sha256:9e2becbb852d515be0261ae813bffbfc5bd0389446e90e7518f93b4d58be90a0` (verificato live `2026-12-27`) |
| Capability Hermes `v1.0.8` | Verificate su codice (`2026-12-27`): `script:` risolve sottocartelle ma con `sys.path[0]` locale (scelti wrapper piatti); `install`/`update` da `:ro` OK (richiede `-u hermes`); `_merge_dir` su `scripts/` non rimuove orfani (gestito in `deploy-telegram-ro.sh`); job noti preservati `scheduled`, nuovi `paused` |
| Digest executor post-A2 | `ghcr.io/pindaroli/homelab-executor@sha256:916c58d274eed9c7859577c6d1bccc682317a1a8553553efb4483824aed33a6d` (`1.2.38`, commit `7f005a7`, verificato live `2026-12-27`) |
| Esito test differenziale + G4-bis (GA3) | **13/13 PASS** (`2026-12-27`): tutti i 10 casi G4 byte-identici (`stdout` + `state.json`); caso **G4-bis** (`service:docker:inactive` → rientro → nuovo alert) emette 2 alert vs 1 legacy e rimuove `"service:docker:inactive"` da `diag/truenas/state.json` live al 1° tick sano preservando `reboot:*`/`sync_flood:*`; digest `stdout` + subject/body email byte-identici su snapshot A0; JSON Schema Draft 2020-12 validato su 100/100 record A0 reali (`0` errori); `deploy-telegram-ro.sh --check` = 0 drift, 0 orfani, 0 `uid != 1000` |
| Deviazioni minori annotate | (1) `schemas/mcp-tools.schema.json`: aggiunta proprietà `http_surface` (necessaria per `additionalProperties: false`); (2) `ansible/inventory.ini`: aggiunto gruppo `[mcp_host]` (`10.10.20.10`); (3) `provision_diag_ro.py`: `user.create` con `home_create: true` passa la directory padre `/mnt/stripe/homes` come richiesto da TrueNAS 27; (4) `deploy-telegram-ro.sh --check`: confronto semantico YAML su `distribution.yaml` (poiché Hermes `write_manifest` aggiunge il timestamp runtime `installed_at`), mantenendo SHA-256 stretto su tutti gli altri file distribuiti; (5) Rsync Task `#1` su TrueNAS verificato tramite trigger manuale (`run_rsync_task` id `1` → `SUCCESS`, 0 `.env`) previa conferma utente |

---

## 7. Rischi Residui
1. **Container `hermes-main` condiviso**: `gateway-telegram-ro` gira come `hermes` (`uid=1000`, PID 1 `s6-svscan` come `root`) nello stesso container del profilo `default`, dove `/opt/data/.{kube,talos}/config` sono leggibili da `uid=1000` (mitigato da `agent.disabled_toolsets` a 16 toolset + `platform_toolsets.cron: []`; isolamento container/kernel separato rimandato).
2. **Profilo `default` e Bifrost `:4000/mcp` non autenticato in LAN**: fuori perimetro, piano dedicato.
3. **Copie storiche di `.env` negli snapshot ZFS su TrueNAS**: dopo la bonifica di A1 spariscono da `mcp-host` e dal dataset live `stripe/hermesAgent`, ma restano negli snapshot ZFS preesistenti (`stripe/hermesAgent` e `oliraid/backup-stripe/hermesAgent`) fino alla scadenza naturale della retention di `1WEEK` (in caso di dismissione anticipata, revocare i token).
4. **Path legacy `/mnt/oliraid/bin/check-sync-flood.py` (`POSTINIT` id `5`)**: risiede ancora sotto `/mnt/oliraid` (`0777` per schema NFS K8s); in A2 è monitorato tramite SHA-256 in `provision_diag_ro.py --check`, con eventuale migrazione a `/mnt/stripe/diag-bin/` da pianificare con aggiornamento dell'hook `POSTINIT` id `5`.
5. **Backup off-site**: non coperto.

## Relazioni
- Pattern: [[hermes-external-monitor-pattern]]
- Piano successivo: [[hermes-truenas-agentic-diagnostics]] (Piano B — da riallineare in B2 sulla migrazione `diag/truenas/` già eseguita in A3 e sul wrapper `truenas-diag-root-probe` già presente in `/mnt/stripe/diag-bin/`)
- Base attiva: [[hermes-truenas-sync-flood-monitor]]
- Architettura: [[hermes-truenas-diagnostic-architecture]]
