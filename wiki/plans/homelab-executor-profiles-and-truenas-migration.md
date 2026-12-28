---
title: "Piano 2: Migrazione Piattaforma homelab-executor (Multi-Profilo) & Sviluppi Hermes/TrueNAS"
type: plan
status: archived
certified_for_ai: false
created_at: 2026-12-28
last_updated: 2026-12-28
archived_at: 2026-12-28
tags:
  - "#plan"
  - "#homelab-executor"
  - "#truenas"
  - "#hermes"
  - "#go-launcher"
  - "#mcp"
  - "#security"
  - "#ci-cd"
provenance:
  - "wiki/plans/harness-script-integration-governance.md"
  - "scripts/mcp_tools.yaml"
  - "schemas/mcp-tools.schema.json"
  - "scripts/go.py"
  - "scripts/truenas/collect_truenas_diag.py"
  - "scripts/truenas/diag-ro/provision_diag_ro.py"
  - "scripts/truenas/diag-ro/truenas-diag-root-probe"
  - "scripts/truenas/postinit/check-sync-flood.py"
  - "docker/homelab-executor/server/main.py"
  - "docker/homelab-executor/Dockerfile"
  - "docker/homelab-executor/entrypoint.sh"
  - "docker/mcp/docker-compose.yaml"
  - ".github/workflows/docker-homelab-executor.yml"
---

# Piano 2: Migrazione Piattaforma `homelab-executor` (Multi-Profilo) & Sviluppi Hermes/TrueNAS

> [!IMPORTANT]
> **Prerequisito Bloccante**: questo piano si esegue **esclusivamente dopo** il completamento e la verifica di tutti i gate del **Piano 1** ([[harness-script-integration-governance]]) e l'attivazione del pattern `[[script-harness-integration-pattern]]`.
>
> **Attori UML e Requisiti di Riferimento**: vedere Sezioni 1 e 2 di [[harness-script-integration-governance]] (Requisiti R4–R9: YAML unificato multi-profilo, validazione automatica KISS senza runner locale extra, eliminazione `sshd :2222` e `secrets-sops/` baked, `1 profilo = 1 container`, separazione `homelab-executor` vs Server MCP Dedicati, wrapper `./go` per `scripts/truenas/` con descrizione in riga 2).

---

## 1. Stato di Partenza Rilevato (Audit Pre-Migrazione)

### 1.1 `scripts/mcp_tools.yaml` (25 tool totali)
- **1 tool attivo su HTTP RO**: `truenas_sync_flood_diag` (`read_only: true`, `http_surface: true`).
- **4 tool con path inesistente (rotti)**:
  1. `get_pve3_gpu_status` → `scripts/infrastructure/pve3-gpu-mode.sh`
  2. `set_pve3_gpu_eco` → `scripts/infrastructure/pve3-gpu-eco.sh`
  3. `set_pve3_gpu_turbo` → `scripts/infrastructure/pve3-gpu-turbo.sh`
  4. `exos_bounce_sfp_port10` → `ansible/playbooks/infrastructure/exos_port10_boot_recovery.yml`
- **Enum / mapping obsoleti**: `"pve3"` ancora presente in `wake_on_lan_node` e `audit_proxmox_smart_disks` (che cita anche *"sui tre nodi Proxmox VE"*); `check_docker_updates` dichiara il parametro `target` privo di `cli_mapping` (ignorato da `build_tool_command()`).
- **20 tool dormienti**: `http_surface: false`, scartati all'avvio da `main.py` ma utili come catalogo di tool locali Mac (`mac_local`) e candidati futuri per eventuali profili `ops` / `power`.
- **Validazione automatica e runtime test locale**: né `.pre-commit-config.yaml` né `.github/workflows/docker-homelab-executor.yml` validano oggi `scripts/mcp_tools.yaml` contro `schemas/mcp-tools.schema.json`. Sul Mac Studio `/opt/homebrew/bin/python3` non ha `pyyaml`/`jsonschema`/`pytest` installati globalmente, mentre è disponibile `uv` e la convenzione di test del repo è `unittest` (`scripts/unit-test/test_network_configs.py`, `scripts/hermes/telegram-ro/tests/test_sensor_v2.py`).

### 1.2 `homelab-executor` (v1.3, digest pinnato su `mcp-host`)
- Espone ancora `sshd` su porta `2222` (utente `executor` UID `1000`) con chiavi SSH master (`id_ed25519`, `id_rsa`, `id_rsa_extreme`) e chiave Age SOPS (`keys.txt`) proiettate via `/run/host-secrets` (nessun altro container in `docker/mcp/docker-compose.yaml` monta `host-secrets` o `host_keys`).
- Il `Dockerfile` include `COPY secrets-sops/ /app/secrets-sops/`, `COPY ansible/`, `RUN chmod -R 0755 /app`, e download non verificati per checksum di `sops`/`kubectl`/`talosctl`.
- `docker/homelab-executor/ssh_config` è copiato in `/etc/ssh/ssh_config` (config globale client) e fornisce a `ssh_config_ro` le direttive `Host *` (`BatchMode yes`, `StrictHostKeyChecking yes`, `UserKnownHostsFile ~/.ssh/known_hosts`, `ServerAliveInterval 30`): rimuovendolo senza migrare `Host *` in `ssh_config_ro` si avrebbe una regressione di sicurezza SSH client.
- `scripts/mcp/deploy_mcp_host.sh` sincronizza esclusivamente `docker-compose.yaml` e `dynamic.yaml` (non gestisce proiezione SOPS dei segreti di `homelab-executor`).
- `scripts/infrastructure/update_homelab_executor.sh` ha due bug critici: drain via `pgrep` (`ansible-playbook|go.py|sops`) che **non intercetta** `collect_truenas_diag.py`, e variabili non definite `${TRUENAS_HOST}` / `${TRUENAS_USER}` che causano `unbound variable` con `set -euo pipefail`.

### 1.3 `scripts/truenas/` (classificazione lanciabilità da Mac)
| File | Ruolo | Wrapper `./go` su Mac? |
| :--- | :--- | :--- |
| `scripts/truenas/collect_truenas_diag.py` | Sensore stateless Schema v2 (`diag-ro@10.10.20.50`, chiave ristretta `from="10.10.20.10"`) | **Sì** → `collect_truenas_diag.sh` (default: chiama `https://executor-internal.pindaroli.org/api/run/truenas_sync_flood_diag` via TLS con override `EXECUTOR_URL` e unwrap di `.stdout`, rispettando I5; `--local` opzionale per debug locale) |
| `scripts/truenas/diag-ro/provision_diag_ro.py` | Drift check / apply / remove `diag-ro` + verifica hash `POSTINIT` (`olindo@10.10.20.50` + SOPS) | **Sì** → `provision_diag_ro.sh` (default sicuro `--check`; pass-through `"$@"` per `--apply` / `--remove` / `--host`; `# @requires: darwin` come script workstation Mac) |
| `scripts/truenas/diag-ro/truenas-diag-root-probe` | Wrapper `sudo` eseguito localmente su TrueNAS | **No** (target-only) |
| `scripts/truenas/postinit/check-sync-flood.py` | Hook `POSTINIT` eseguito localmente su TrueNAS al boot | **No** (target-only) |

---

## 2. Mappa dei File da Creare, Modificare o Rimuovere

| File | Azione | Dettaglio |
| :--- | :--- | :--- |
| `schemas/mcp-tools.schema.json` | **Modifica** | Aggiunta `profiles` (richiesto su ogni tool, array non vuoto di slug `^[a-z0-9_-]+$`, es. `ro`, `mac_local`, futuri `ops`/`power`), rimozione netta di `http_surface` (major `2.0.0`). |
| `scripts/mcp_tools.yaml` | **Modifica** | Rimozione 4 tool rotti (`pve3-gpu-*`, `exos_port10_boot_recovery.yml`), rimozione `"pve3"` dagli enum e dal testo di `audit_proxmox_smart_disks`, aggiunta `cli_mapping` (`--target`) a `check_docker_updates`, migrazione a `profiles: [...]` (`truenas_sync_flood_diag`: `["ro", "mac_local"]`; altri 20: `["mac_local"]`). |
| `docker/homelab-executor/server/catalog.py` | **Creazione** | Modulo puro (solo `pyyaml` + stdlib) con `load_tools_catalog()`, guardia fail-closed per `EXECUTOR_PROFILE` e `build_tool_command()` — SSoT condivisa tra runtime `main.py`, validatore e unit test senza dipendenza FastAPI/FastMCP. |
| `scripts/mcp/validate_mcp_tools.py` | **Creazione** | Validatore statico standalone: JSON Schema + esistenza `path` + invariante `"ro" in profiles => read_only: true` + divieto `update_homelab_executor` in profili container + unicità `name` + verifica copertura `cli_mapping`/`ansible_mapping` per i parametri dichiarati. |
| `scripts/unit-test/test_mcp_tools_harness.py` | **Creazione** | Suite **`unittest`** (convenzione repo) su validatore, `catalog.py` (`ro`, profilo futuro fittizio `ops`, rifiuto `mac_local`, fail-closed `ro` + `read_only: false`, fail-fast se `profiles` manca) e `build_tool_command` (`cli_mapping`, `ansible_mapping`). |
| `.pre-commit-config.yaml` | **Modifica** | Hook locale `validate-mcp-tools` con `language: python` e `additional_dependencies: [pyyaml, jsonschema]` su modifiche a `scripts/mcp_tools.yaml` e `schemas/mcp-tools.schema.json`. |
| `.github/workflows/docker-homelab-executor.yml` | **Modifica** | Split in 2 job: `validate` su `push` e `pull_request` (`validate_mcp_tools.py` + `test_mcp_tools_harness.py` + `scripts/hermes/telegram-ro/tests/test_sensor_v2.py`) e `build-and-push` (`needs: validate`, solo su `push` a `main`), rimuovendo `ansible/**` e `secrets-sops/**` dai `paths` trigger. |
| `docker/homelab-executor/server/main.py` | **Modifica** | Import da `catalog.py`, transizione netta `EXECUTOR_PROFILE` (default `ro`, fail-fast se `profiles` manca o `EXECUTOR_PROFILE == "mac_local"`), token profile-agnostic (`EXECUTOR_TOKEN`/`EXECUTOR_TOKEN_FILE` con fallback `EXECUTOR_RO_TOKEN*` ed `env.pop` di entrambi dai subprocess), rimozione `SOPS_AGE_KEY_FILE`/`ANSIBLE_CONFIG` hardcoded, `/health` espone `"profile"`. |
| `docker/homelab-executor/Dockerfile` & `requirements.txt` | **Modifica** | Immagine snella `2.0.0`: rimozione `openssh-server`, `sshd_config`, `ssh_config`, utente `executor` (UID `1000`), `ENV SOPS_AGE_KEY_FILE`/`ANSIBLE_CONFIG` (allineando `EXECUTOR_RO_TOKEN_FILE` al modello profile-agnostic o rimuovendolo), `EXPOSE 22 8000` → `EXPOSE 8000`, `COPY secrets-sops/`, `COPY ansible/`, `sops`, `kubectl`, `talosctl`, `wakeonlan`, `rsync`, `socat`, `ansible-core`, `paramiko` (mantenendo obbligatoriamente `tini`, `gosu`, `openssh-client`, `dnsutils`, `iputils-ping`, `curl`, `ca-certificates`); permessi `chmod -R a+rX,go-w /app`. *(Trade-off R7: futuri tool `ansible`/`kubectl`/`talosctl` richiederanno bump minor `2.1.0` con verifica SHA-256).* |
| `docker/homelab-executor/ssh_config_ro` | **Modifica** | Integrare esplicitamente il blocco `Host *` hardened (`BatchMode yes`, `StrictHostKeyChecking yes`, `UserKnownHostsFile ~/.ssh/known_hosts`, `IdentitiesOnly yes`, `ConnectTimeout 10`, `ServerAliveInterval 30`, `ServerAliveCountMax 3`, `ForwardAgent no`, `ForwardX11 no`) prima di `Host 10.10.20.50` per prevenire regressioni dopo la rimozione di `ssh_config`. |
| `docker/homelab-executor/entrypoint.sh` | **Modifica** | Rimozione `sshd`, host keys, utente `executor` (UID `1000`), `trap`/`wait -n`; mantenimento staging `entrypoint.sh` + `gosu executor-ro` in forma **profile-agnostic** da `/run/profile-secrets` (`bearer_token` o fallback `executor_ro_token`, `id_ed25519` o `diag_ro_id_ed25519`, `known_hosts` già filtrato a monte, `ssh_config` opzionale con default `/etc/ssh/ssh_config_ro`) e chiusura con `exec gosu executor-ro uvicorn server.main:app --host 0.0.0.0 --port 8000 --timeout-graceful-shutdown 90`. |
| `docker/homelab-executor/sshd_config` & `ssh_config` | **Rimozione** | File legacy rimossi (dopo migrazione `Host *` in `ssh_config_ro`). |
| `docker/homelab-executor/VERSION` | **Modifica** | Bump major `2.0.0` (breaking removal di `sshd :2222` e transizione netta a `EXECUTOR_PROFILE` / `profiles`). |
| `scripts/mcp/project_executor_secrets.sh` | **Creazione (`chmod +x`)** | Script GitOps idempotente (`--profile ro`, `--check` / `--apply`, con descrizione riga 2 per `./go`): decifra da `secrets-sops/homelab-executor-tokens.enc.yaml` e `secrets-sops/truenas-diag-ro.enc.yaml` e popola atomicamente `/opt/mcp-fleet/secrets/executor-ro/` (`bearer_token`, `id_ed25519`, `known_hosts` filtrato `10.10.20.50`) con permessi rigidi (`0400`/`0600`). `scripts/mcp/deploy_mcp_host.sh` resta invariato (dedicato a compose/`dynamic.yaml`). |
| `docker/mcp/docker-compose.yaml` | **Modifica** | Mantenimento nome servizio/container `homelab-executor` e path `/executor` (compatibilità Bifrost/Hermes/`dynamic.yaml`); rimozione `ports: ["2222:22"]`, `tmpfs: /home/executor` e mount `host_keys`; esplicitazione opzioni `tmpfs` (`/home/executor-ro:uid=1001,gid=1001,mode=0700`, `/tmp:mode=1777` coerente con Archetipo 3 di `mcp-secret-projection-pattern.md`); aggiunta `EXECUTOR_PROFILE=ro`, `security_opt: [no-new-privileges:true]`, `cap_drop: [ALL]`, `cap_add: [SETUID, SETGID, CHOWN, FOWNER, DAC_OVERRIDE]`, `mem_limit: 256m`, `pids_limit: 128`, mount `/opt/mcp-fleet/secrets/executor-ro:/run/profile-secrets:ro`, pin nuovo digest GHCR `@sha256:...`. |
| `scripts/infrastructure/update_homelab_executor.sh` | **Modifica** | Sostituzione drain `pgrep` con polling su `GET /health` (`.active_jobs == 0`), aggiornamento header (`TrueNAS SCALE` → `mcp-host`), fix variabili `${TRUENAS_HOST}`/`${TRUENAS_USER}` → `${MCP_HOST}`/`${MCP_USER}` (incl. `sudo docker logs` → `docker logs` a fine script), rimozione riferimenti `:2222` e verifica `.profile`. |
| `scripts/go.py` | **Modifica** | Aggiunta flag `--list` (stampa menu non-interattivo con exit `0`), supporto filtro ambiente `# @requires: darwin|linux` e skip esplicito delle righe `# @...` in `get_script_description()` preservando la descrizione in riga 2. |
| `scripts/truenas/collect_truenas_diag.sh` | **Creazione (`chmod +x`)** | Wrapper `./go` con descrizione chiara in riga 2: default `POST https://executor-internal.pindaroli.org/api/run/truenas_sync_flood_diag` (override `EXECUTOR_URL`, `--max-time 75`), token via `sops -d --extract '["stringData"]["EXECUTOR_RO_TOKEN"]'` passato via stdin (mai visibile in `ps`), verifica `status=="success" && returncode==0` + **unwrap di `.stdout`** (output Schema v2 identico a `--local`), errori diagnostici chiari con suggerimento `--local`. |
| `scripts/truenas/diag-ro/provision_diag_ro.sh` | **Creazione (`chmod +x`)** | Wrapper `./go` con descrizione chiara in riga 2 e `# @requires: darwin`: default sicuro `--check`, pass-through `"$@"` per `--apply` / `--remove` / `--host`. |
| `rete.json`, `wiki/entities/MCP_Platform.md`, `wiki/entities/PVE_FW.md`, `wiki/workflows/hermes-truenas-diagnostic-architecture.md`, `wiki/patterns/hermes-external-monitor-pattern.md`, `wiki/patterns/mcp-secret-projection-pattern.md`, `.agents/skills/hermes-monitor-onboarding/SKILL.md`, `wiki/patterns/script-harness-integration-pattern.md` | **Modifica (Fase M4)** | Consolidamento stato live post-migrazione (`rete.json:731` senza `:2222 SSH`, allineamento `http_surface` → `profiles` su pattern/skill, rimozione note transitorie *Piano 1 → Piano 2* in `script-harness-integration-pattern.md` e `mcp-secret-projection-pattern.md`, aggiornamento `in_use_by`). |

---

## 3. Fasi Operative e Gate di Test Bloccanti (§12)

### Fase M1 — Schema, Catalogo `mcp_tools.yaml`, `catalog.py`, Validatore & CI Gate
1. Aggiornare `schemas/mcp-tools.schema.json` introducendo `profiles` (richiesto su ogni tool, array non vuoto di stringhe `^[a-z0-9_-]+$`) e rimuovendo `http_surface`.
2. Bonificare `scripts/mcp_tools.yaml`:
   - eliminare i 4 tool con path inesistente (`get_pve3_gpu_status`, `set_pve3_gpu_eco`, `set_pve3_gpu_turbo`, `exos_bounce_sfp_port10`);
   - rimuovere `"pve3"` dagli enum di `wake_on_lan_node` e `audit_proxmox_smart_disks` (e aggiornare la descrizione di quest'ultimo);
   - aggiungere `cli_mapping` (`--target`) a `check_docker_updates`;
   - sostituire `http_surface` con `profiles`: `truenas_sync_flood_diag` → `["ro", "mac_local"]`; gli altri 20 tool → `["mac_local"]`.
3. Creare `docker/homelab-executor/server/catalog.py` (parsing YAML, filtro `EXECUTOR_PROFILE`, fail-closed `ro`, rifiuto `mac_local`, fail-fast su `profiles` mancante/invalido, `build_tool_command()`).
4. Creare `scripts/mcp/validate_mcp_tools.py` (JSON Schema + esistenza `path` + invariante `"ro" in profiles => read_only is True` + blocco `update_homelab_executor` in profili container + unicità `name` + verifica copertura `cli_mapping`/`ansible_mapping`).
5. Creare `scripts/unit-test/test_mcp_tools_harness.py` con **`unittest`** (test positivi e negativi su validatore, `catalog.py` per `ro`/`ops`/`mac_local` e `build_tool_command()`).
6. Integrare `validate-mcp-tools` in `.pre-commit-config.yaml` (`language: python`, `additional_dependencies: [pyyaml, jsonschema]`) e dividere `.github/workflows/docker-homelab-executor.yml` nei 2 job `validate` (`push` + `pull_request`, eseguendo anche `test_sensor_v2.py`) e `build-and-push` (`needs: validate`, solo `push` su `main`, senza trigger `ansible/**` e `secrets-sops/**`).

**Gate M1 (Bloccante)**:
```bash
uv run --with pyyaml --with jsonschema python3 scripts/mcp/validate_mcp_tools.py && \
uv run --with pyyaml --with jsonschema python3 -m unittest -v scripts/unit-test/test_mcp_tools_harness.py && \
python3 -m unittest -v scripts/hermes/telegram-ro/tests/test_sensor_v2.py && \
pre-commit run validate-mcp-tools --all-files
```
*Criterio Pass*: exit code `0`, 21 tool validati con 0 path mancanti e 0 parametri non mappati, tutti gli unit test (inclusi test fail-closed `ro` + `read_only: false` e Schema v2) verdi, hook `pre-commit` verde.

---

### Fase M2 — Hardening Multi-Profilo `homelab-executor` (`2.0.0`, `1 profilo = 1 container`)
1. Aggiornare `docker/homelab-executor/server/main.py` per usare `catalog.py`:
   - leggere `EXECUTOR_PROFILE = os.getenv("EXECUTOR_PROFILE", "ro").strip().lower()`;
   - transizione netta su `profiles` (zero fallback `http_surface`; fail-fast all'avvio se `profiles` manca/invalido o se `EXECUTOR_PROFILE == "mac_local"` o se un tool in `ro` ha `read_only != True`);
   - supportare `EXECUTOR_TOKEN` / `EXECUTOR_TOKEN_FILE` (fallback `EXECUTOR_RO_TOKEN` / `EXECUTOR_RO_TOKEN_FILE`) e rimuovere entrambi dall'env dei subprocess (`env.pop`);
   - rimuovere `SOPS_AGE_KEY_FILE` e `ANSIBLE_CONFIG` hardcoded;
   - esporre `"profile": EXECUTOR_PROFILE` nella risposta JSON di `/health`.
2. Aggiornare `docker/homelab-executor/ssh_config_ro` integrando il blocco `Host *` hardened (`BatchMode yes`, `StrictHostKeyChecking yes`, `UserKnownHostsFile ~/.ssh/known_hosts`, `IdentitiesOnly yes`, `ConnectTimeout 10`, `ServerAliveInterval 30`, `ServerAliveCountMax 3`, `ForwardAgent no`, `ForwardX11 no`) prima di `Host 10.10.20.50`, quindi rimuovere `sshd_config` e `ssh_config`.
3. Ripulire `docker/homelab-executor/Dockerfile`, `requirements.txt` e `entrypoint.sh`:
   - rimuovere `openssh-server`, utente `executor` (UID `1000`), `ENV SOPS_AGE_KEY_FILE`/`ANSIBLE_CONFIG` (e allineare `EXECUTOR_RO_TOKEN_FILE` al modello profile-agnostic), `EXPOSE 22 8000` → `EXPOSE 8000`, `COPY secrets-sops/`, `COPY ansible/`, `sops`, `kubectl`, `talosctl`, `wakeonlan`, `rsync`, `socat`, `ansible-core`, `paramiko` (mantenere `tini`, `gosu`, `openssh-client`, `dnsutils`, `iputils-ping`, `curl`, `ca-certificates`); permessi `chmod -R a+rX,go-w /app`;
   - mantenere staging `entrypoint.sh` + `gosu executor-ro` da `/run/profile-secrets:ro` (`bearer_token` o fallback `executor_ro_token`, `id_ed25519` o `diag_ro_id_ed25519`, `known_hosts`, `ssh_config` opzionale con default `/etc/ssh/ssh_config_ro`) e chiudere con `exec gosu executor-ro uvicorn server.main:app --host 0.0.0.0 --port 8000 --timeout-graceful-shutdown 90`.
4. Aggiornare `docker/homelab-executor/VERSION` → `2.0.0`, push su `main` e attendere successo della GitHub Action (`validate` + `build-and-push` → nuovo digest GHCR `@sha256:...`).
5. Creare `scripts/mcp/project_executor_secrets.sh`, eseguirlo (`--profile ro --apply` e poi `--check`) per popolare idempotentemente `/opt/mcp-fleet/secrets/executor-ro/` (`bearer_token`, `id_ed25519`, `known_hosts` filtrato `10.10.20.50`) **prima** del rollout Compose.
6. Aggiornare `docker/mcp/docker-compose.yaml` (mantenendo `homelab-executor` + `/executor`, rimuovendo `2222:22`, `tmpfs /home/executor`, `host_keys`, esplicitando `tmpfs` `/home/executor-ro:uid=1001,gid=1001,mode=0700` e `/tmp:mode=1777`, aggiungendo `EXECUTOR_PROFILE=ro`, `security_opt`, `cap_drop`/`cap_add`, `mem_limit`, `pids_limit`, `/run/profile-secrets:ro`, nuovo digest GHCR) e `scripts/infrastructure/update_homelab_executor.sh` (drain via `/health` `.active_jobs == 0`, header `mcp-host`, fix `MCP_HOST`/`MCP_USER` inclusi i log di errore `docker logs`).
7. Eseguire rollout controllato su `mcp-host`. **NON eliminare ancora `/opt/mcp-fleet/secrets/host-secrets/` né `/opt/mcp-fleet/secrets/host_keys/`**: restano intatti come rete di rollback finché anche il Gate M4 non è superato al 100%.

**Gate M2 (Bloccante)**:
```bash
# 0. Pre-flight segreti proiettati per il profilo ro
./scripts/mcp/project_executor_secrets.sh --profile ro --check

# 1. Health & profilo attivo su mcp-host (parsing JSON reale)
ssh -o BatchMode=yes mcp-host "docker exec homelab-executor curl -fs http://127.0.0.1:8000/health" \
  | python3 -c "import json,sys; d=json.load(sys.stdin); assert d['status']=='healthy' and d['profile']=='ro', d; print('HEALTH OK:', d)"

# 2. Porta 2222 chiusa su mcp-host
! nc -z -w 2 10.10.20.10 2222

# 3. Assenza segreti admin / sshd / secrets-sops + verifica hardening ssh_config_ro
ssh -o BatchMode=yes mcp-host "docker exec homelab-executor sh -c 'test ! -e /app/secrets-sops && test ! -e /usr/sbin/sshd && test ! -e /home/executor && grep -q \"StrictHostKeyChecking yes\" /home/executor-ro/.ssh/config'"

# 4. Superficie HTTP: 401 senza Bearer + solo truenas_sync_flood_diag (count == 1) con Bearer RO
CODE=$(ssh -o BatchMode=yes mcp-host "curl -s -o /dev/null -w '%{http_code}' http://127.0.0.1:8100/executor/api/tools")
test "$CODE" = "401"
ssh -o BatchMode=yes mcp-host 'TOKEN=$(cat /opt/mcp-fleet/secrets/executor-ro/bearer_token) && curl -fs -H "Authorization: Bearer $TOKEN" http://127.0.0.1:8100/executor/api/tools' \
  | python3 -c "import json,sys; d=json.load(sys.stdin); names=[t['name'] for t in d['tools']]; assert d['count']==1 and names==['truenas_sync_flood_diag'], d; print('TOOLS OK:', names)"

# 5. Smoke test esecuzione reale sensore via REST
ssh -o BatchMode=yes mcp-host 'TOKEN=$(cat /opt/mcp-fleet/secrets/executor-ro/bearer_token) && curl -fs -X POST -H "Authorization: Bearer $TOKEN" -H "Content-Type: application/json" -d "{}" http://127.0.0.1:8100/executor/api/run/truenas_sync_flood_diag' \
  | python3 -c "import json,sys; r=json.load(sys.stdin); assert r['status']=='success' and r['returncode']==0, r; env=json.loads(r['stdout']); assert env['system']=='truenas' and env['schema_version']==2; print('RUN OK, reachable=', env['reachable'])"
```
*Criterio Pass*: tutti i check 0–5 escono con `0`, `/health` riporta `healthy` + `profile=ro`, porta `2222` chiusa, `StrictHostKeyChecking yes` presente, `401` senza Bearer, `count == 1` (`truenas_sync_flood_diag`) e `POST /api/run/truenas_sync_flood_diag` restituisce un envelope Schema v2 valido.

---

### Fase M3 — Filtro Ambiente + `--list` in `scripts/go.py` & Wrapper `scripts/truenas/`
1. Aggiornare `scripts/go.py`:
   - aggiungere flag `--list` (stampa il menu raggruppato ed esce con `0`, senza richiedere TTY);
   - aggiungere parsing opzionale del tag `# @requires: darwin` (o `# @requires: linux`) nei primi commenti degli script `.sh`, filtrando gli script incompatibili con `platform.system().lower()`;
   - in `get_script_description()`, saltare esplicitamente le righe `# @...` preservando integralmente la descrizione in riga 2 (Requisito R9).
2. Creare `scripts/truenas/collect_truenas_diag.sh` (`chmod +x`):
   - riga 2: `# Diagnostica read-only TrueNAS (via homelab-executor RO o --local)`
   - default: interroga `https://executor-internal.pindaroli.org/api/run/truenas_sync_flood_diag` (overridabile via `EXECUTOR_URL`, timeout `--max-time 75` per gestire eventuale attesa sul lock di serializzazione durante i tick `:09/:39`) estraendo il Bearer token RO tramite `sops -d --extract '["stringData"]["EXECUTOR_RO_TOKEN"]' "$ROOT_DIR/secrets-sops/homelab-executor-tokens.enc.yaml"` (passato via stdin `-K -` o Python `urllib`, mai visibile in `ps`), verifica `status == "success" && returncode == 0` ed emette su `stdout` il JSON Schema v2 estratto da `.stdout` (con errori diagnostici chiari se `sops`/Age o `mcp-host` non è raggiungibile, suggerendo `--local`);
   - con flag `--local`: esegue `exec python3 "$SCRIPT_DIR/collect_truenas_diag.py" --stateless --no-notify` in locale (consentendo `TRUENAS_SSH_TARGET=...` per debug pre-push); supporta `--help`.
3. Creare `scripts/truenas/diag-ro/provision_diag_ro.sh` (`chmod +x`):
   - riga 2: `# Verifica/provisioning identità diag-ro TrueNAS (default --check)`
   - riga 3: `# @requires: darwin`
   - se invocato senza argomenti (da menu `./go`), esegue `exec python3 "$SCRIPT_DIR/provision_diag_ro.py" --check` (default sicuro read-only); se invocato con argomenti (`--apply`, `--remove`, `--host`, `--help`), li inoltra verbatim (`"$@"`).

**Gate M3 (Bloccante)**:
```bash
# 1. Verifica che entrambi i wrapper compaiano in ./go --list con descrizione corretta (non vuota / non @requires)
MENU=$(python3 scripts/go.py --list)
echo "$MENU" | grep -q "collect_truenas_diag\.sh.*Diagnostica read-only TrueNAS"
echo "$MENU" | grep -q "provision_diag_ro\.sh.*Verifica/provisioning identit"

# 2. Verifica che gli script target-only NON compaiano in ./go --list
! echo "$MENU" | grep -qE "truenas-diag-root-probe|check-sync-flood"

# 3. Verifica help / parsing flag di entrambi i wrapper
./scripts/truenas/collect_truenas_diag.sh --help >/dev/null
./scripts/truenas/diag-ro/provision_diag_ro.sh --help >/dev/null

# 4. Esecuzione reale dei due wrapper in modalità read-only (con TrueNAS e mcp-host accesi)
./scripts/truenas/collect_truenas_diag.sh | python3 -c "import json,sys; d=json.load(sys.stdin); assert d['system']=='truenas' and d['schema_version']==2; print('COLLECT WRAPPER OK')"
./scripts/truenas/diag-ro/provision_diag_ro.sh | python3 -c "import json,sys; d=json.load(sys.stdin); assert d['mode']=='check' and d['drift_count']==0; print('PROVISION WRAPPER OK')"
```
*Criterio Pass*: tutti i comandi terminano con exit code `0`, entrambi i wrapper compaiono con la descrizione attesa, gli script target-only sono esclusi, entrambi gli smoke test read-only passano.

---

### Fase M4 — Verifica E2E Hermes/TrueNAS, Consolidamento SSoT/Wiki & Decommissioning Legacy
1. Verificare su `mcp-host` il funzionamento E2E di Hermes `telegram-ro`:
   - chiamata MCP Streamable HTTP via Bifrost (`executor_ro` → `truenas_sync_flood_diag`);
   - esecuzione di un tick deterministico `truenas_tick.py` come utente `hermes` (`uid=1000`, fuori da `:08–:10` / `:38–:40`) senza errori di raggiungibilità/parsing;
   - `./scripts/hermes/deploy-telegram-ro.sh --check` = `0 drift`.
2. Aggiornare SSoT, pattern, skill e documentazione di stato live:
   - `rete.json` (riga 731: rimuovere `:2222 SSH` dalla nota di `mcp-host`);
   - `wiki/entities/MCP_Platform.md` (`homelab-executor` `2.0.0`, digest pinnato, rimozione `:2222` / `executor` UID `1000`, `EXECUTOR_PROFILE=ro`);
   - `wiki/entities/PVE_FW.md` (aggiornamento descrizione VM `101`);
   - `wiki/workflows/hermes-truenas-diagnostic-architecture.md` (aggiornamento diagramma e tabella componenti, rimuovendo `EXRW` `:2222` e aggiornando wikilink a `[[script-harness-integration-pattern]]`);
   - `wiki/patterns/hermes-external-monitor-pattern.md` (I2: aggiornare `http_surface: true` → `profiles: ["ro", "mac_local"]` + `EXECUTOR_PROFILE=ro`, `revision` bump);
   - `wiki/patterns/mcp-secret-projection-pattern.md` (rimuovere `*Nota transitoria*` su `/run/host-secrets` in Archetipo 3);
   - `.agents/skills/hermes-monitor-onboarding/SKILL.md` (aggiornare `http_surface: true` → `profiles: ["ro", "mac_local"]`);
   - `wiki/patterns/script-harness-integration-pattern.md` (rimuovere callout transitorio *Piano 1 → Piano 2* e menzione transitoria `http_surface: true` in §4.1; aggiornare `in_use_by` con tutti i file creati/migrati).
3. Archiviare i due piani completati impostando `status: archived`, `certified_for_ai: false` e `archived_at: YYYY-MM-DD` (conforme a `wiki/SCHEMA.md` §1) ed eseguire la validazione wiki finale + `kb_rebuild_index`.
4. **Decommissioning finale segreti legacy su `mcp-host` (solo dopo Gate M4 verde + conferma esplicita utente per `GEMINI.md` §2)**:
   - verificare su `mcp-host` che nessun servizio/script esterno referenzi i vecchi path (`grep -rn "host-secrets\|host_keys" /opt/ /etc/systemd/system/`);
   - rimuovere `/opt/mcp-fleet/secrets/host-secrets/` e `/opt/mcp-fleet/secrets/host_keys/`.

**Gate M4 (Bloccante)**:
```bash
# 1. Verifica GitOps Hermes telegram-ro (0 drift / 0 orphan / 0 wrong_owner)
./scripts/hermes/deploy-telegram-ro.sh --check && \

# 2. Verifica E2E tick deterministico come utente hermes (fuori finestra :08-:10 / :38-:40)
ssh -o BatchMode=yes mcp-host "docker exec -u hermes hermes-main python3 /opt/data/profiles/telegram-ro/scripts/truenas_tick.py" && \

# 3. Verifica E2E MCP via Bifrost (tools/list su executor_ro)
ssh -o BatchMode=yes mcp-host "curl -fs -X POST -H 'Content-Type: application/json' -H 'Accept: application/json, text/event-stream' -H 'x-bf-mcp-include-clients: executor_ro' -d '{\"jsonrpc\":\"2.0\",\"id\":1,\"method\":\"tools/list\",\"params\":{}}' http://127.0.0.1:4000/mcp" | grep -q "truenas_sync_flood_diag" && \

# 4. Validazione catalogo, rete, wiki, assenza wikilink deprecati residui e todo.md
uv run --with pyyaml --with jsonschema python3 scripts/mcp/validate_mcp_tools.py && \
! grep -rn --exclude="go-launcher-script-pattern.md" --exclude="script-to-mcp-tool-schema-pattern.md" \
  "\[\[go-launcher-script-pattern\]\]\|\[\[script-to-mcp-tool-schema-pattern\]\]" \
  wiki/patterns/ wiki/entities/ wiki/workflows/ .agents/ && \
python3 scripts/network/validate_network.py && \
python3 scripts/wiki/build_wiki_context.py && \
python3 scripts/wiki/sync_todo.py --check
```
*Criterio Pass*: tutti i comandi terminano con exit code `0`, `deploy-telegram-ro.sh --check` = `0 drift`, tick Hermes e Bifrost `executor_ro` verdi, zero wikilink residui ai due pattern deprecati in `wiki/patterns/`, `wiki/entities/`, `wiki/workflows/` e `.agents/`, `rete.json` / `wiki_context.md` / `todo.md` validati e allineati (inclusa archiviazione dei due piani). Eseguire infine `kb_rebuild_index` via MCP `llmwiki` per riallineare `wiki/_meta/*.json`.

---

## 4. Piano di Rollback

- **Rollback Fase M1 (Schema/YAML/CI)**: `git revert` del commit M1; nessuna modifica runtime ancora applicata su `mcp-host`.
- **Rollback Fase M2 (`homelab-executor` 2.0.0 su `mcp-host`)**:
  1. Prima del rollout M2 conservare il digest precedente (`sha256:c6d6e6d8253791f820dabf127bc12a919b169c3dd0f6900ba256dbc5582a12eb`) e mantenere `/opt/mcp-fleet/secrets/host-secrets/` e `/opt/mcp-fleet/secrets/host_keys/` **intatti fino al superamento completo di Gate M2 + Gate M4**.
  2. In caso di regressione: ripristinare `docker/mcp/docker-compose.yaml` al digest `1.3` precedente, eseguire `docker compose up -d --force-recreate homelab-executor` su `mcp-host`, e verificare `/health` + un tick Hermes.
- **Rollback Fase M3 (`go.py` e wrapper `scripts/truenas/`)**: rimozione dei 2 wrapper `.sh` e `git checkout -- scripts/go.py` (impatto zero su `mcp-host` e Hermes).
- **Rollback Fase M4 (Wiki/SSoT)**: `git revert` del commit di consolidamento + riesecuzione di `validate_network.py && build_wiki_context.py`.

---

## 5. Decisioni Consolidate (Revisione Red-Team `consulto-piano`, 2026-12-28)

I 4 quesiti aperti sono stati risolti e recepiti nel piano:
1. **Binari nel `Dockerfile` `2.0.0`**: rimossi tutti i binari/pacchetti non usati da `ro` (`openssh-server`, `sops`, `kubectl`, `talosctl`, `wakeonlan`, `rsync`, `socat`, `ansible-core`, `paramiko`); mantenuti `tini`, `gosu`, `openssh-client`, `dnsutils` (`dig`), `iputils-ping` (`ping`), `curl`, `ca-certificates`. Eventuali futuri sensori K8s/Talos li reintrodurranno solo se necessari con verifica SHA-256 (`2.1.0`).
2. **Retrocompatibilità `http_surface` → `profiles`**: transizione netta in `2.0.0` (zero fallback `http_surface`, fail-fast all'avvio se `profiles` manca/invalido), poiché `mcp_tools.yaml` e `main.py` viaggiano nella stessa immagine immutabile.
3. **Auth & trasporto wrapper Mac `collect_truenas_diag.sh`**: estrazione Bearer RO via `sops -d --extract '["stringData"]["EXECUTOR_RO_TOKEN"]'` passato via stdin (mai in `ps`), trasporto TLS su `https://executor-internal.pindaroli.org/api/run/truenas_sync_flood_diag` (override `EXECUTOR_URL`), unwrap `.stdout` e messaggi di errore chiari con suggerimento `--local`.
4. **Pulizia `/opt/mcp-fleet/secrets/host-secrets/` & modello `entrypoint.sh`**: verificato su `docker/mcp/docker-compose.yaml` che nessun altro container monta `host-secrets` o `host_keys`; mantenuto modello `entrypoint.sh` + `gosu executor-ro` (profile-agnostic su `/run/profile-secrets`) con cap/seccomp hardening e rimozione dei vecchi segreti **solo dopo Gate M4 + grep live su `mcp-host` + conferma utente**.
