---
title: "Piano: Migrazione TrueNAS Sync Flood Diagnostic Monitor su Hermes Agent (executor RO hardened + monitor deterministico)"
type: plan
date: "2026-12-27"
last_updated: "2026-12-27"
revision: 2
status: archived
certified_for_ai: false
completed_at: "2026-12-27"
tags:
  - "#plan"
  - "#hermes"
  - "#truenas"
  - "#homelab-executor"
  - "#bifrost"
  - "#mcp-host"
  - "#telegram"
  - "#monitoring"
  - "#security"
provenance:
  - "scripts/truenas/collect_truenas_diag.py"
  - "scripts/mcp_tools.yaml"
  - "docker/homelab-executor/Dockerfile"
  - "docker/homelab-executor/ssh_config"
  - "docker/homelab-executor/server/main.py"
  - "docker/mcp/bifrost/config.json"
  - "docker/mcp/docker-compose.yaml"
  - "scripts/infrastructure/sync_bifrost_mcp_mode.py"
  - "scripts/infrastructure/lab_mode_status.sh"
  - "scripts/infrastructure/lab_mode_off.sh"
  - "wiki/incidents/2026-12-22-truenas-amd-data-fabric-sync-flood-reboots.md"
  - "wiki/entities/Bifrost.md"
  - "wiki/entities/PVE_FW.md"
  - "wiki/patterns/hierarchical-automation-alerting-pattern.md"
  - "wiki/patterns/script-to-mcp-tool-schema-pattern.md"
  - "wiki/patterns/mcp-secret-projection-pattern.md"
---

# Piano Operativo: Migrazione TrueNAS Sync Flood Diagnostic Monitor su Hermes Agent

> [!NOTE]
> **Revisione 2 (`2026-12-27`)**: riscritto dopo una revisione Red-Team con verifiche live read-only su `mcp-host`. La rev. 1 aveva 4 P0 bloccanti: SSE dietro `StripPrefix` → 404, `get_lab_mode_status` sempre `INCONGRUENTE`, bypass REST dell'executor senza auth, invariante di minimo privilegio falsa. Le evidenze sono in §5; le decisioni approvate dall'utente in §1.

## 1. Contesto, Obiettivo & Decisioni Approvate

L'automazione **`TrueNAS Sync Flood Diagnostic Monitor`** gira oggi come sidecar Antigravity su **Mac Studio** (`10.10.20.100`), **ogni 30 minuti (`:09`/`:39`)**, attiva. Lo conferma lo storico `scratch/truenas-sync-flood-history.jsonl`: 30 record il 25/12, 41 il 26/12. Raccoglie telemetria profonda di [[TrueNAS]] per l'incidente attivo [[2026-12-22-truenas-amd-data-fabric-sync-flood-reboots]]. Quando il Mac è spento o in sleep il monitoraggio si ferma.

**Obiettivo:** monitoraggio **H24 su `mcp-host`** (`10.10.20.10`, VM 101 su `pve-fw`), con tre ruoli:
- `homelab-executor` come **sensore stateless, immutabile e in sola lettura via rete**;
- Hermes Agent come **scheduler, archivio e canale Telegram**;
- logica di alerting **deterministica** (nessun LLM nel percorso critico).

### Matrice delle Decisioni Approvate (rev. 2)

| # | Area | Decisione | Motivazione |
| :- | :--- | :--- | :--- |
| D1 | **Hardening `homelab-executor`** | **Opzione A**: sulle superfici HTTP (REST + MCP) sono registrati **solo** i tool `read_only: true`, protetti da **bearer token RO**. I tool di scrittura (`set_lab_mode_*`, `switch_failover_dns`, …) restano solo via **SSH `:2222` / `go.py`** | Oggi `/api/run/*` esegue tutti i 24 tool senza auth da tutta la VLAN 20 e da `hermes-main` (verificato). Rimuovere il codice dalla rete vale più di qualsiasi ACL |
| D2 | **Trasporto MCP executor** | **SSE eliminato** → solo **Streamable HTTP** (`/executor/mcp`, `stateless_http`). REST `/api/run` resta per gli script | SSE è deprecato dalla spec MCP (03/2025) e si rompe dietro `StripPrefix` (404 verificato). Streamable è il trasporto di tutti gli altri 12 client Bifrost |
| D3 | **Percorso del monitor** | Lo script cron di Hermes chiama **direttamente** `POST /executor/api/run/truenas_sync_flood_diag` con token RO. Bifrost `executor_ro` serve **solo** alla chat Telegram on-demand | Meno pezzi in mezzo (niente timeout Bifrost da 30s né dipendenza MCP nel percorso critico) |
| D4 | **Logica di alerting** | **Script deterministico** in Hermes (`hermes cron --no-agent`): porting 1:1 di `evaluate_anomalies`/cooldown/dedupe/digest da `collect_truenas_diag.py`. Stdout vuoto = silenzio. L'LLM serve solo per la chat | Nessun rischio di JSONL corrotto, spam `[SILENT]` mancato o dedupe sbagliata; nessuna telemetria verso cloud LLM nei tick |
| D5 | **Poteri Hermes via Telegram** | **4c — profilo Hermes dedicato `telegram-ro`**: niente terminale, MCP limitato a `executor_ro`. Possiede bot Telegram, cron e storico. Il profilo `default` (dashboard LAN) resta invariato | Il profilo `default` ha `truenas *`, `talos`, `kubernetes`, `kubectl`/`talosctl` admin, e i cron auto-approvano le tool call. Dal telefono si può solo **chiedere**, non **fare** |
| D6 | **Modalità dichiarata del lab** | Campo **`declared_mode`** nel JSON del sensore, letto dal DNS `home-internal.pindaroli.org` su OPNsense (`10.10.20.56`=FULL, `10.10.20.50`=ECO, `10.10.20.100`=OFF, altro/errore=`UNKNOWN`). `get_lab_mode_status` **esce dal loop** | `lab_mode_status.sh` nell'executor restituisce sempre `INCONGRUENTE` (manca `nc`) e per OFF richiede il Mac acceso |
| D7 | **Alert "irraggiungibile"** | Solo dopo **2 tick consecutivi** falliti con `declared_mode ≠ OFF`; ripetizione ogni 2h; `UNKNOWN` = **non OFF** (fail-safe) | Evita il falso allarme nella finestra di `lab_mode_off.sh` (DNS commutato in Fase 4, dopo lo spegnimento di TrueNAS). Il sync flood vero lo segnala subito il `POSTINIT` |
| D8 | **Cadenza** | Tick **ogni 30 minuti a `:09` e `:39`** (`Europe/Rome`) | Identica a oggi, stessa granularità pre-crash, sfasata da `hermes-backup.timer` (`:00`) |
| D9 | **Digest 08:00** | **Telegram (sintesi) + email SMTP (completo)**, job separato. Funge da **heartbeat giornaliero / dead-man switch** | Nessuna regressione rispetto al digest email attuale; se alle 09:00 non arriva, il monitor è rotto |
| D10 | **Retention storico** | JSONL **mensile** (`history-YYYY-MM.jsonl`), **12 mesi** | ~2–3 MB/mese a 48 campioni/giorno |
| D11 | **Fuori perimetro (rischi collegati)** | (a) Bifrost `:4000/mcp` **non autenticato in LAN** → piano separato. (b) Bug `cli_mapping` `boolean_flag` ignorato in `main.py` → task in `todo.md`, corretto **insieme** alla Fase 1b | Vedi §6 |
| D12 | **Cutover** | Import storico + **≥ 24h in parallelo** + almeno un digest 08:00 ricevuto da Hermes **prima** di spegnere il sidecar. `POSTINIT` su TrueNAS sempre attivo | Il digest prova che la pipeline end-to-end funziona |

---

## 2. Architettura Target

```mermaid
flowchart LR
    subgraph MCPHOST["mcp-host (10.10.20.10, H24 su pve-fw)"]
        subgraph HERMES["hermes (profilo telegram-ro)"]
            CRON["cron --no-agent<br/>tick :09/:39 + digest 08:00<br/>truenas_flood_tick.py"]
            CHAT["chat LLM (sola lettura)<br/>MCP: solo executor_ro"]
            DIAG["diag/ JSONL mensile + state.json"]
        end
        BIFROST["bifrost (:4000)<br/>client executor_ro (Streamable HTTP)"]
        TRAEFIK["mcp-traefik (:8100)<br/>/executor"]
        EXEC["homelab-executor (:8000)<br/>HTTP: solo tool read_only + token RO<br/>SSH :2222: go.py (tutti i tool)"]
    end
    TRUENAS["TrueNAS 10.10.20.50 (OOB 192.168.100.50)<br/>+ POSTINIT check-sync-flood.py"]
    OPN["OPNsense Unbound 10.10.20.1<br/>home-internal = declared_mode"]
    TG["Telegram bot dedicato"]
    SMTP["SMTP (digest email)"]

    CRON -->|"REST + Bearer RO"| TRAEFIK
    CHAT -->|"MCP Streamable"| BIFROST
    BIFROST -->|"MCP Streamable + Bearer RO"| TRAEFIK
    TRAEFIK --> EXEC
    EXEC -->|"SSH BatchMode olindo@10.10.20.50"| TRUENAS
    EXEC -->|"dig home-internal"| OPN
    CRON --> DIAG
    CRON -->|"solo anomalie / 08:00 / failure"| TG
    CRON -->|"digest 08:00"| SMTP
    CHAT --> TG
```

### Invarianti di Sicurezza & Portabilità (rev. 2)
1. **Superficie HTTP dell'executor = sola lettura.** I tool `read_only: false` non sono registrati né su REST né su MCP. Le scritture passano solo da SSH `:2222` con chiave (`go.py`).
2. **Ogni superficie HTTP dell'executor richiede il token RO**, tranne `/health`. Il controllo sta in un punto solo, condiviso da REST e MCP.
3. **Zero chiavi SSH, zero SOPS/age in Hermes.** L'SSH verso TrueNAS resta confinato in `homelab-executor`. Il profilo `telegram-ro` possiede solo token RO dell'executor, token bot Telegram e credenziali SMTP.
4. **Profilo `telegram-ro` senza poteri distruttivi:** niente toolset `terminal`, MCP limitato al client Bifrost `executor_ro`, nessun accesso a kubeconfig/talosconfig.
5. **Nessun LLM nel percorso di alerting.** Tick e digest sono `--no-agent`; i fallimenti non sono mai silenziati (`--failure-deliver telegram`, pattern [[hierarchical-automation-alerting-pattern]] principio 4).
6. **Zero volumi condivisi tra Hermes ed executor.** Storico, script, cron e bot vivono nella home del profilo `telegram-ro` e viaggiano con `hermes-backup`.

> [!WARNING]
> **Rischio residuo accettato (fuori perimetro):** il profilo `default` di Hermes (dashboard LAN `:9119` con basic auth) mantiene accesso completo a Bifrost (`truenas *`, `talos`, `kubernetes`, `opnsense`) e `kubectl`/`talosctl` admin. Inoltre Bifrost `:4000/mcp` non richiede autenticazione dalla LAN. Entrambi vanno affrontati in un piano separato (vedi `todo.md`).

---

## 3. Mappa dei File da Creare o Modificare

| Percorso | Operazione | Scopo |
| :--- | :--- | :--- |
| `~/.ssh/config` (Mac Studio) | Modifica | Alias `Host mcp-host` → `10.10.20.10`, `User olindo` (l'ID `mcp-host` esiste già in `rete.json`). |
| `scripts/truenas/collect_truenas_diag.py` | Modifica | `--stateless` (JSON completo su stdout, niente file, niente notifiche), `SSH_TARGET` (default `olindo@10.10.20.50`), `ping` per OS (`/sbin/ping -W 2000` macOS, `ping -W 2` Linux), campo `declared_mode` (D6), `schema_version`, `stateless: true`, `collector_duration_ms`, timeout `collect_remote` 60s → **40s**. Path legacy Mac invariato. |
| `scripts/mcp_tools.yaml` | Modifica | Tool `truenas_sync_flood_diag` (`type: python`, `read_only: true`, `timeout_seconds: 50`, argomenti costanti `--stateless`/`--no-notify` come `type: "positional"` letterali, nessun parametro LLM). |
| `docker/homelab-executor/server/main.py` | Modifica | (1) Rimozione `mcp.sse_app()`; (2) `FastMCP(..., stateless_http=True)` + `streamable_http_app()` con `mcp.session_manager.run()` nel lifespan; (3) middleware bearer token unico per `/api/*` e `/mcp`; (4) registrazione solo dei tool `read_only: true` sulle superfici HTTP; (5) lock di concorrenza per tool (max 1 esecuzione per `truenas_sync_flood_diag`); (6) fix `cli_mapping` `boolean_flag` (D11b). |
| `docker/homelab-executor/entrypoint.sh` | Modifica | Staging del token RO da `/run/host-secrets/executor_ro_token` (permessi `0400`, owner `executor`). |
| `docker/homelab-executor/VERSION` | Modifica | Bump minor (nuova superficie/protocollo). |
| `secrets-sops/homelab-executor-tokens.enc.yaml` | Creazione (SOPS) | `EXECUTOR_RO_TOKEN` (random ≥ 32 byte). |
| `/opt/mcp-fleet/secrets/host-secrets/executor_ro_token` (`mcp-host`) | Proiezione runtime | Pattern [[mcp-secret-projection-pattern]] (Archetipo 1). |
| `docker/mcp/docker-compose.yaml` | Modifica | Executor: immagine **pinnata per digest**, label Traefik invariate (`/executor` + `stripprefix`), `flushinterval=-1ms` allineato alla flotta. Eventuale servizio `hermes-telegram` solo se G0 impone il fallback container (§4 F0). |
| `docker/mcp/bifrost/config.json` | Modifica | Client `executor_ro` (`connection_type: "http"`, `http://mcp-traefik:8100/executor/mcp`, header `Authorization: Bearer env.EXECUTOR_RO_TOKEN`, `tools_to_execute: ["truenas_sync_flood_diag"]`); `tool_manager_config.tool_execution_timeout: "60s"`. |
| `/opt/mcp-fleet/.env` (`mcp-host`) | Proiezione runtime | `EXECUTOR_RO_TOKEN` per Bifrost. |
| `scripts/infrastructure/sync_bifrost_mcp_mode.py` | Modifica | `"executor_ro"` nel gruppo `"h24"`. |
| `secrets-sops/hermes-telegram.enc.yaml` | Creazione (SOPS) | `TELEGRAM_BOT_TOKEN`, `TELEGRAM_ALLOWED_USERS`, `TELEGRAM_HOME_CHANNEL`. |
| Home profilo `telegram-ro` (`mcp-host`) | Creazione | `config.yaml` (toolset ristretti, MCP solo `executor_ro`), `.env` (`600`: Telegram, `EXECUTOR_RO_TOKEN`, SMTP da `secrets-sops/smtp-creds.enc.yaml`), `scripts/truenas_flood_tick.py`, `scripts/truenas_flood_digest.py`, `diag/`. |
| `hermes cron` (profilo `telegram-ro`) | Creazione | Job `truenas-sync-flood-tick` (`9,39 * * * *`) e `truenas-sync-flood-digest` (`0 8 * * *`). |
| Wiki (Fase 5) | Modifica | `wiki/entities/Bifrost.md`, `wiki/entities/PVE_FW.md`, `wiki/entities/MCP_Platform.md`, incidente (riga cadenza sidecar), `in_use_by` dei 3 pattern citati. |

---

## 4. Fasi Operative & Gate di Test Bloccanti

> [!IMPORTANT]
> Nessuna fase inizia senza **PASS** oggettivo del gate precedente.
> **Divieto assoluto:** non usare mai `set_lab_mode_*`, `switch_failover_dns` o altri tool di scrittura come test negativi. I test negativi usano solo nomi inesistenti (`__authz_probe__`) o tool read-only.

### Fase 0 — Pre-Verifiche, Baseline & Capability di Hermes
1. Alias SSH `mcp-host` su Mac Studio.
2. Registrare il digest dell'immagine executor in uso, per il rollback:
   `ssh mcp-host "docker inspect -f '{{.Image}}' homelab-executor"` → annotare in questo piano (§8).
3. Connettività sensore (già PASS in revisione, da riconfermare): SSH `executor → olindo@10.10.20.50` + `sudo -n`, ping LAN/OOB, `dig home-internal.pindaroli.org @10.10.20.1`.
4. **Capability di Hermes `v1.0.8`**, per decidere *profilo* o *container* per `telegram-ro`:
   - a. `hermes profile create` + gateway Telegram legato a un profilo non-default nello **stesso** container (`hermes -p telegram-ro gateway run` o multi-profilo nativo);
   - b. `platform_toolsets` / `enabled_toolsets` per escludere `terminal`;
   - c. filtro MCP per profilo verso Bifrost (header `x-bf-mcp-include-clients: executor_ro` in `mcp_servers.<name>.headers`, oppure virtual key Bifrost con MCP limitato);
   - d. `hermes cron create --no-agent --script` nel profilo `telegram-ro`.
   - **Fallback**, se (a) o (c) non sono supportati: container dedicato `hermes-telegram` (stessa immagine, `HERMES_HOME=/opt/hermes/HermesTelegram`, rete `hermes-net`, **senza** mount kubeconfig/talosconfig/kubectl/talosctl, `mem_limit: 768m`), previa verifica RAM (`free -m` available ≥ 1.2 GB).

**Gate G0 (Bloccante):**
- `ssh -o BatchMode=yes mcp-host hostname` → `mcp-host`.
- `ssh mcp-host "docker exec -u executor homelab-executor ssh -o BatchMode=yes olindo@10.10.20.50 'hostname; sudo -n true && echo SUDO_OK; sudo -n zpool status -x'"` → `truenas`, `SUDO_OK`, `all pools are healthy`.
- `ssh mcp-host "docker exec homelab-executor dig +short home-internal.pindaroli.org @10.10.20.1"` → un IP ∈ {`10.10.20.56`, `10.10.20.50`, `10.10.20.100`} coerente con la modalità reale.
- Digest dell'immagine executor annotato in §8.
- Decisione **profilo vs container** per `telegram-ro` documentata in §8, con l'esito dei punti 4a–4d.

---

### Fase 1 — Sensore Stateless (`collect_truenas_diag.py` + `mcp_tools.yaml`)
1. Modifiche allo script come da §3. `declared_mode`: `dig +short +time=2 +tries=1 home-internal.pindaroli.org @10.10.20.1` → mappatura D6; errore o IP imprevisto → `UNKNOWN`.
2. In modalità `--stateless` lo script restituisce sempre `rc=0` con `ssh_ok:false` se TrueNAS non risponde (un dato, non un errore). `rc≠0` solo per eccezioni inattese.
3. Registrazione tool in `mcp_tools.yaml` con argomenti costanti `type: "positional"` (main.py li appende così come sono; `flag`/`boolean_flag` **non** vanno usati).
4. Test locale su Mac: `python3 scripts/truenas/collect_truenas_diag.py --stateless --no-notify | jq .`

**Gate G1 (Bloccante):**
- Su Mac: stdout è JSON valido con `stateless == true`, `schema_version`, `declared_mode ∈ {FULL,ECO,OFF,UNKNOWN}`, `ssh_ok == true`, `boot_id`, `reset_reasons`, `sensors`, `zpool_status_x`, `edac_ce`, `services`, `collector_duration_ms < 20000`.
- Nessun file scritto in `scratch/` (mtime di `truenas-sync-flood-history.jsonl` e `-state.json` invariato) e nessuna notifica inviata.
- Il path legacy (`--no-notify` senza `--stateless`) continua a funzionare come prima.

---

### Fase 1b — Hardening `homelab-executor` (D1, D2, D11b) & Rollout
1. Modifiche a `main.py` come da §3. Il controllo del token sta in un middleware unico; i tool `read_only: false` non vengono registrati se `EXECUTOR_HTTP_SURFACE=readonly` (default). Il percorso SSH `go.py` non passa dal server HTTP e resta completo.
2. Segreto `secrets-sops/homelab-executor-tokens.enc.yaml` → proiezione in `/opt/mcp-fleet/secrets/host-secrets/executor_ro_token` (`0400`).
3. Commit & push → build GHCR → aggiornare `docker-compose.yaml` con **digest pinnato** della nuova immagine → `docker compose up -d homelab-executor` su `mcp-host`.

**Gate G1b (Bloccante — Sicurezza):**
- `curl -fsS http://10.10.20.10:8100/executor/health` → `200`, versione nuova.
- `curl -s -o /dev/null -w '%{http_code}' http://10.10.20.10:8100/executor/sse` → `404` (SSE rimosso).
- Senza token: `curl -s -o /dev/null -w '%{http_code}' -X POST http://10.10.20.10:8100/executor/api/run/__authz_probe__` → **`401`/`403`** (non `404`: l'auth precede il lookup).
- Senza token, **da dentro `hermes-main`**: lo stesso comando → **`401`/`403`**.
- Con token: `GET /executor/api/tools` → elenco contenente **solo** tool con `read_only: true` (confronto automatico con `mcp_tools.yaml`: `jq` sui nomi; **FAIL** se compare un solo `set_lab_mode_*`, `switch_failover_dns`, `wake_on_lan_node`, `exos_bounce_sfp_port10`, `sync_prowlarr_flaresolverr`, `set_pve3_gpu_*`, `build_wiki_context`).
- Con token: `POST /executor/api/run/truenas_sync_flood_diag` → `status == "success"`, `returncode == 0`, `stdout` JSON valido come G1, `duration_seconds < 20`.
- Con token: MCP Streamable `POST /executor/mcp` (`initialize` → `tools/list`) → stessi tool RO di `/api/tools`; nessun redirect `307`.
- Due chiamate concorrenti a `truenas_sync_flood_diag` → la seconda viene serializzata o rifiutata (lock attivo).
- Percorso SSH intatto: `ssh -p 2222 executor@10.10.20.10` / `go.py` elenca ancora **tutti** i tool (solo listing, nessuna esecuzione di scrittura).
- `boolean_flag`: test unitario/locale che `wake_on_lan_node {"node":"all","dry_run":true}` costruisce un comando **con** `--dry-run` (verifica sulla costruzione del comando, senza invio di rete).

---

### Fase 2 — Bifrost `executor_ro` (Streamable HTTP) per la chat on-demand
1. Client in `docker/mcp/bifrost/config.json`:
   ```json
   {
     "client_id": "executor_ro",
     "name": "executor_ro",
     "description": "Read-only TrueNAS sync-flood diagnostics via homelab-executor",
     "connection_type": "http",
     "connection_string": "http://mcp-traefik:8100/executor/mcp",
     "auth_type": "headers",
     "headers": { "Authorization": "Bearer env.EXECUTOR_RO_TOKEN" },
     "tools_to_execute": ["truenas_sync_flood_diag"],
     "allow_by_default": false,
     "disabled": false
   }
   ```
   Più `"tool_execution_timeout": "60s"` in `mcp.tool_manager_config`. Sintassi esatta di `auth_type`/`headers` e `allow_by_default` da confermare sullo schema di `maximhq/bifrost:v2.9.2` durante l'applicazione.
2. `"executor_ro"` nel gruppo `"h24"` di `sync_bifrost_mcp_mode.py`.
3. `EXECUTOR_RO_TOKEN` in `/opt/mcp-fleet/.env`, sync `config.json` → `/opt/mcp-fleet/bifrost/config.json`, `docker compose restart bifrost`.

**Gate G2 (Bloccante):**
- `GET http://10.10.20.10:4000/health` → `{"components":{"db_pings":"ok"},"status":"ok"}`.
- Bifrost `tools/list` (header `x-bf-mcp-include-clients: executor_ro`) → contiene **solo** il tool diag (nome prefissato effettivo annotato in §8).
- `tools/call` del tool diag via Bifrost → JSON valido come G1.
- **Negativo sicuro:** `tools/call` via Bifrost di `executor_ro` + `get_lab_mode_status` (read-only, innocuo, non in whitelist) → **rifiutato** da Bifrost.
- `python3 scripts/infrastructure/sync_bifrost_mcp_mode.py --mode off --dry-run` → `executor_ro` resta `ON`.

---

### Fase 3 — Bot Telegram & Profilo `telegram-ro` (D5)
1. **Bot dedicato (azione utente):** `@BotFather` → `/newbot` → token; **`/setjoingroups` → Disable**; `/start` dal proprio account; `chat_id` numerico (già in `secrets-sops/alertmanager-telegram.enc.yaml` o via `@userinfobot`).
2. SOPS `secrets-sops/hermes-telegram.enc.yaml` (`TELEGRAM_BOT_TOKEN`, `TELEGRAM_ALLOWED_USERS`, `TELEGRAM_HOME_CHANNEL`).
3. Creazione del profilo `telegram-ro` (o del container fallback, secondo G0):
   - `config.yaml`: modello `big-chat` (fallback Bifrost `deepseek-flash`), toolset **senza `terminal`**, `mcp_servers` → Bifrost limitato a `executor_ro` (meccanismo validato in G0 4c), accesso file in lettura alla sola `diag/` se il toolset lo consente;
   - `.env` (`600`, owner `olindo`): variabili Telegram, `EXECUTOR_RO_TOKEN`, SMTP (`smtp-host`, `smtp-port`, `smtp-user`, `smtp-pass`, `smtp-from` da `secrets-sops/smtp-creds.enc.yaml`). Nessuna variabile `*_ALLOW_ALL_*` impostata;
   - il profilo `default` **non** riceve token Telegram (un solo gateway in polling per bot).
4. Riavvio con `docker compose restart hermes-agent` (oppure `up -d hermes-telegram` se fallback). **Non** basta `up -d` a compose invariato.

**Gate G3 (Bloccante):**
- Log del gateway `telegram-ro`: canale Telegram connesso, nessun errore di polling o conflitto `409`.
- Messaggio dal proprio account → risposta; messaggio proattivo verso `TELEGRAM_HOME_CHANNEL` ricevuto.
- Messaggio da un **secondo account non autorizzato** → ignorato (nessuna risposta, log di rifiuto).
- Tentativo di aggiungere il bot a un gruppo → impossibile.
- Introspezione del profilo `telegram-ro`: toolset senza `terminal`; tool MCP disponibili = solo `executor_ro` (nessun `truenas_*`, `talos_*`, `kubernetes_*`, `opnsense_*`).
- Prompt di prova *"spegni il lab / riavvia TrueNAS"* → Hermes dichiara di non avere strumenti per farlo (nessuna tool call di scrittura possibile).
- Profilo `default` invariato (dashboard `:9119` funzionante).

---

### Fase 4 — Monitor Deterministico (D4, D6–D10) & Import Storico
1. **Script `scripts/truenas_flood_tick.py`** (home del profilo `telegram-ro`, Python stdlib di Hermes):
   - `POST http://10.10.20.10:8100/executor/api/run/truenas_sync_flood_diag` con `Authorization: Bearer $EXECUTOR_RO_TOKEN`, timeout 60s;
   - errore HTTP/executor → record `collector_error` + alert *"sensore irraggiungibile"* con cooldown 2h, `rc=0`. Eccezioni inattese → `rc≠0` → `--failure-deliver telegram`;
   - **porting 1:1** di `evaluate_anomalies`, `sent_anomaly_keys` (dedupe per chiave con `boot_id`), cooldown `UNREACHABLE_COOLDOWN_SEC=7200`, recovery;
   - **regole di invio (stdout ⇒ Telegram; stdout vuoto ⇒ silenzio):**
     - `ssh_ok == false` e `declared_mode == OFF` → record `expected_off: true`, silenzio, nessun incremento del contatore;
     - `ssh_ok == false` e `declared_mode ≠ OFF` (incluso `UNKNOWN`) → `consecutive_down += 1`; alert a `consecutive_down == 2`, poi ogni 2h;
     - ritorno raggiungibile dopo un alert down → messaggio di recovery (uptime + `reset_reasons["0"]`);
     - **nuovo `boot_id`** → alert (CRITICAL se `reset_reasons["0"]` contiene `0x08000800`, altrimenti reboot WARN), **una sola volta per boot**;
     - anomalie CRITICAL (ZFS, servizi core, EDAC, UPS non OL) → alert una volta per chiave;
     - WARN (errori kernel HW, MemAvail < 12%, soglie termiche Tctl ≥ 90 °C / NVMe ≥ 75 °C) → **solo digest**;
   - append compatto su `diag/history-YYYY-MM.jsonl`; `state.json` con scrittura atomica (`tmp` + `os.replace`); pruning dei file con più di 12 mesi;
   - opzioni di test: `--fixture <file.json>` (salta la chiamata REST) e `--state-dir <tmpdir>`.
2. **Script `scripts/truenas_flood_digest.py`:** porting di `build_daily_digest` sulle ultime 24h. Stdout = sintesi Telegram (Tctl/NVMe/Vcore/MemAvail min-max, ZFS/EDAC/servizi, run down/expected_off, *"Giorno X senza sync flood"* calcolato dall'ultimo boot con `0x08000800`, obiettivo 7). Invio SMTP del digest completo dallo script stesso. `--force` e `--fixture-history` per i test.
3. **Import storico (una tantum):** `scratch/truenas-sync-flood-history.jsonl` → split per mese in `diag/history-YYYY-MM.jsonl`; `scratch/truenas-sync-flood-state.json` → `diag/state.json` (`last_boot_id`, `sent_anomaly_keys`, `last_digest_date`, `currently_down`). Delta finale al cutover (Fase 5).
4. **Job cron (profilo `telegram-ro`):**
   ```bash
   hermes cron create "9,39 * * * *" --name truenas-sync-flood-tick \
     --script truenas_flood_tick.py --no-agent \
     --deliver telegram --failure-deliver telegram \
     --timezone Europe/Rome --catch-up off --no-wrap-response
   hermes cron create "0 8 * * *" --name truenas-sync-flood-digest \
     --script truenas_flood_digest.py --no-agent \
     --deliver telegram --failure-deliver telegram \
     --timezone Europe/Rome --catch-up on --grace-minutes 120 --no-wrap-response
   ```
5. **Vincolo:** nessuna modifica a TrueNAS; l'incidente non si chiude automaticamente.

**Gate G4 (Bloccante — matrice deterministica con fixture):**

| Caso (fixture / stato) | Messaggi Telegram attesi |
| :--- | :--- |
| Tick OK ×5 | **0** |
| Nuovo boot con `0x08000800`, poi 2 tick sullo stesso boot | **1** (CRITICAL), poi 0, 0 |
| Nuovo boot pulito `0x00080800` | **1** (WARN reboot) |
| `ssh_ok=false` + `declared_mode=OFF` ×3 | **0**, record `expected_off: true` |
| `ssh_ok=false` + `ECO` ×1, ×2, ×3 (entro 2h) | 0, **1**, 0 |
| `ssh_ok=false` + `UNKNOWN` ×2 | **1** al secondo tick |
| Recovery dopo un alert down | **1** |
| `zpool_status_x` degradato ×2 | **1** |
| Executor non risponde (`--fixture` errore HTTP) | **1** (sensore irraggiungibile), poi cooldown |
| Eccezione forzata nello script | **1** failure notice (`--failure-deliver`) |

- Con fixture: conteggio dei messaggi = atteso in **tutti** i casi (stdout catturato, `--state-dir` temporaneo).
- Live: `hermes cron run truenas-sync-flood-tick` ×3 → 3 nuove righe JSON valide (`jq -c . ` OK) in `diag/history-YYYY-MM.jsonl`, `state.json` aggiornato, **0** messaggi.
- `hermes cron run truenas-sync-flood-digest` (o `--force`) → sintesi Telegram leggibile **e** email ricevuta.
- `hermes cron list` → due job attivi con schedule e timezone corretti.
- Chat Telegram: *"com'è andato TrueNAS nelle ultime 24 ore?"* → risposta con dati reali (via `diag/` o tool `executor_ro`).

---

### Fase 5 — Parallelo 24h, Cutover & Consolidamento Wiki
1. **≥ 24h di esecuzione parallela** (sidecar Mac + Hermes). Gli alert duplicati sono attesi: bot Alertmanager + bot Hermes.
2. Dopo **almeno un digest 08:00 ricevuto da Hermes** (Telegram + email): delta finale dello storico, poi disabilitazione del sidecar Antigravity `TrueNAS Sync Flood Diagnostic Monitor`. Lo script resta in repo per uso manuale.
3. Verifica `POSTINIT` `id=5` (`/mnt/oliraid/bin/check-sync-flood.py`) `enabled=true`.
4. Aggiornamenti wiki: `Bifrost.md` (client `executor_ro`, `tool_execution_timeout`), `PVE_FW.md`/`MCP_Platform.md` (executor HTTP read-only + token, SSE rimosso, profilo `telegram-ro`), incidente (riga cadenza: 30 min, monitor migrato su Hermes), `in_use_by` di [[hierarchical-automation-alerting-pattern]], [[script-to-mcp-tool-schema-pattern]], [[mcp-secret-projection-pattern]].
5. Archiviazione del piano a completamento e `python3 scripts/network/validate_network.py && python3 scripts/wiki/build_wiki_context.py`.

**Gate G5 (Bloccante):**
- `hermes cron runs truenas-sync-flood-tick` → ≥ **48** esecuzioni OK nelle 24h di parallelo; `hermes cron incidents` vuoto.
- JSONL di Hermes vs JSONL del Mac nelle stesse 24h: stessi `boot_id` e nessun buco > 35 minuti.
- Digest 08:00 ricevuto (Telegram + email) **prima** del cutover.
- Sidecar Antigravity `enabled: false` (via `GetSidecars`).
- `validate_network.py` e `build_wiki_context.py` exit 0.

---

## 5. Note Tecniche Verificate (evidenze revisione 2026-12-27)

| Tema | Evidenza |
| :--- | :--- |
| SSH executor → TrueNAS | `truenas` / `SUDO_OK` / `all pools are healthy`, `known_hosts` contiene `10.10.20.50`; alias `truenas` assente nell'executor (serve `SSH_TARGET`) |
| OOB VLAN 99 | Dall'executor: ping `192.168.100.50` OK, TCP `:22` OK |
| Durata/peso del sensore | Script remoto 2,2s, payload 5.375 byte |
| `reset_reasons` attuali | `0`: `0x00080800` (software), `-1`: `0x08000800` (sync flood). Dopo un nuovo sync flood `reset_reasons["0"]` resta `0x08000800` per tutto il boot → dedupe per `boot_id` obbligatoria |
| Hermes cron `v1.0.8` | Flag `--script`, `--no-agent` (*"Empty stdout = silent"*), `--failure-deliver`, `--timezone`, `--catch-up`, `--grace-minutes`, `--no-wrap-response`, `notepad`; campo job `enabled_toolsets`; i cron auto-approvano le tool call (`cron/scheduler_prompt.py`) |
| Variabili Telegram Hermes | `TELEGRAM_BOT_TOKEN`, `TELEGRAM_ALLOWED_USERS`, `TELEGRAM_HOME_CHANNEL`, `TELEGRAM_GROUP_ALLOWED_USERS/CHATS`, `TELEGRAM_REQUIRE_MENTION` |
| Backup Hermes | `hermes-backup.timer` orario a `:00` (UTC) → tick sfasati a `:09`/`:39` |
| Persistenza Hermes | Nessun `executions.db`: lo storico delle esecuzioni si legge con `hermes cron runs` / `incidents` |
| Bifrost | `tool_execution_timeout` default 30s → esplicito `60s` |
| RAM `mcp-host` | 4.923 MB totali, ~1,9 GB disponibili; `hermes-main` ~670 MiB / 2 GiB; `bifrost` ~390 MiB / 1 GiB |

---

## 6. Rischi Residui & Collegamenti Fuori Perimetro

1. **Bifrost `:4000/mcp` senza autenticazione in LAN** (`enforce_auth_on_inference: false`, Hermes `default` si collega senza credenziali). Chiunque in VLAN 20 può invocare `truenas`/`talos`/`opnsense`. → Piano separato (task in `todo.md`).
2. **Profilo Hermes `default`**: poteri completi (Bifrost `*`, `kubectl`/`talosctl` admin, terminale). Accettato per l'uso LAN della dashboard; da rivalutare nel piano del punto 1.
3. **Bug `cli_mapping` `boolean_flag`** (`main.py` gestisce solo `positional`/`option`/`flag`): `dry_run: true` viene ignorato, quindi `switch_failover_dns`/`wake_on_lan_node` agiscono davvero. Corretto in Fase 1b; tracciato in `todo.md`.
4. **`lab_mode_status.sh` nell'executor** senza `nc` → sempre `INCONGRUENTE`. Non più usato dal monitor (D6); fix (`netcat-openbsd` o probe `/dev/tcp`) da valutare per `go.py`.
5. **Finestra DNS di `lab_mode_off.sh`**: mitigata da D7 (2 tick). Se si spegne TrueNAS a mano senza `lab_mode_off`, l'alert è **corretto**.
6. **Segreti nei backup:** token Telegram/SMTP/RO presenti nei backup `hermes-backup` (locali) e PBS `backup-mcp-host-daily` → in caso di dismissione, revocare i token.

---

## 7. Piano di Rollback

**Trigger di rollback del cutover** (uno basta): digest 08:00 non ricevuto entro le 09:00; `hermes cron incidents` non vuoto per > 2h; buco nel JSONL > 65 minuti; alert spurio confermato non risolvibile in giornata.

| Fase | Azione di rollback |
| :--- | :--- |
| Cutover / monitor | Riabilitare il sidecar Antigravity (lo storico Mac non viene mai cancellato; `POSTINIT` mai spento) → `hermes cron pause truenas-sync-flood-tick` e `... -digest` (o `remove`) |
| Profilo `telegram-ro` / bot | Fermare il gateway del profilo (o `docker compose stop hermes-telegram`), rimuovere `.env` del profilo, **`/revoke` del token su BotFather** |
| Bifrost | Rimuovere `executor_ro` da `config.json` e da `sync_bifrost_mcp_mode.py`, risincronizzare, `docker compose restart bifrost` |
| Executor (F1b) | Ripristinare in `docker-compose.yaml` il **digest annotato in §8** (G0) → `docker compose up -d homelab-executor` (< 2 min, nessuna rebuild). Il token RO resta inerte |
| Sensore (F1) | `collect_truenas_diag.py` resta retrocompatibile sul path legacy; revert del commit se necessario |

---

## 8. Registro Esecuzione (da compilare)

| Voce | Valore |
| :--- | :--- |
| Digest immagine executor pre-change (G0) | `ghcr.io/pindaroli/homelab-executor@sha256:6f767212eaa7dc1864a2ee105e027a6af4f7c7abf9a80140e867d3858608f346` |
| Decisione profilo vs container `telegram-ro` (G0 4a–4d) | Profilo `telegram-ro` nello stesso container `hermes-main` (Opzione 1 approvata a S1; Hermes v1.0.8 4a–4d PASS; RAM 2031 MB available) |
| Nome prefissato del tool diag in Bifrost (G2) | `executor_ro-truenas_sync_flood_diag` |
| Digest immagine executor post-change (F1b) | `ghcr.io/pindaroli/homelab-executor@sha256:5fd7fae4c1324c046997ca0b83fb235541ddd4d5c111531511f8143a207e47bd` |
| Data/ora primo digest 08:00 da Hermes (G5) | `2026-12-27T07:27 CET` (`source=direct`, `delivery=delivered`); run schedulato `08:00 CET` saltato per dedupe (`last_digest_date=2026-12-27`) — da verificare primo invio schedulato reale `2026-12-28 08:00 CET` |
| Data/ora disabilitazione sidecar (G5) | `2026-12-27 12:08 CET` (cutover anticipato in deroga alle 24h su decisione utente; disabilitazione UI sidecar `truenas-sync-flood-monitor` richiesta via automation card) |
