---
title: "Piano Operativo: Consolidamento MCP Observability H24 (victoriametrics e victorialogs)"
type: plan
status: archived
certified_for_ai: false
created_at: 2027-01-01
last_updated: 2027-01-01
tags:
  - "#plan"
  - "#observability"
  - "#monitoring"
  - "#victoriametrics"
  - "#victorialogs"
  - "#mcp"
  - "#bifrost"
  - "#h24"
---

# Piano Operativo: Consolidamento MCP Observability H24 (`victoriametrics` e `victorialogs`)

## 1. Contesto, Obiettivo e Decisioni Architetturali Concordate

### 1.1 Contesto
A seguito dell'unificazione dello stack di observability H24 su `talos-fw` (`2026-12-31`, commit `1e74474`), i due server MCP `vm-k8s-mcp` e `vm-h24-mcp` su `VM 101 mcp-host` (`10.10.20.10:8100`) interrogano **lo stesso identico backend `vmsingle-vm`** (`monitoring`, retention `30d`, `local-sata-bulk`, attivo in `OFF`/`ECO`/`FULL`):
- `vm-k8s-mcp` (`/vm-k8s/mcp`, **16 tool** inclusi `alerts` e `rules`) → `https://vmsingle-internal.pindaroli.org` (route `GET`-only ristretta a `ClientIP(10.10.20.10/32)`).
- `vm-h24-mcp` (`/vm-h24/mcp`, **14 tool**, `alerts`/`rules` disabilitati) → `http://10.10.20.12:8427` (`vmauth-h24` su `talos-fw`, che è un semplice reverse proxy autenticato verso `http://vmsingle-vm.monitoring.svc.cluster.local:8428`).

Analogamente, `victorialogs-k8s` (`/vl-k8s/mcp`, **13 tool** LogSQL) è ormai l'unica istanza VictoriaLogs H24 (`vlogs` su `talos-fw`, retention `30d`, `local-sata-bulk`, attiva in `OFF`/`ECO`/`FULL`).

Inoltre sono presenti tre disallineamenti concreti:
1. **`docker/mcp/docker-compose.yaml`**: `MCP_INSTRUCTIONS_OVERRIDE` di `vm-k8s-mcp` riporta ancora *"Available only in FULL lab mode"* e quello di `vm-h24-mcp` parla ancora di *"CT 103 on pve-fw, 14d retention, does not contain Kubernetes metrics or vmalert rules"*.
2. **Drift Bifrost (`docker/mcp/bifrost/config.json` vs `scripts/infrastructure/sync_bifrost_mcp_mode.py`)**: `sync_bifrost_mcp_mode.py` include `victoriametrics_k8s` e `victoriametrics_h24` nel gruppo `h24`, ma `docker/mcp/bifrost/config.json` (SSoT Git) **non dichiara nessuno dei due**, rendendoli invisibili in `bifrost-all` su Cline.
3. **Documentazione wiki stantia**: `wiki/entities/MCP_Platform.md` riporta ancora `solo FULL` per `victoriametrics-k8s` e `CT 103` / `14d` per `victoriametrics-h24`.

### 1.2 Decisioni Architetturali (`/grill-me` `2027-01-01` — Opzione A + Rename Simmetrico)
- **Consolidamento VictoriaMetrics a un solo server MCP completo (16 tool)**: eliminare `vm-h24-mcp` e mantenere solo l'istanza che legge `https://vmsingle-internal.pindaroli.org` (tutti i 16 tool inclusi `alerts` e `rules`, `mem_limit: 128m`, UID `1000`, `read_only: true`).
- **Rename simmetrico (cutover diretto, nessun alias legacy)**:
  - **VictoriaMetrics**:
    - Servizio Compose: `vm-k8s-mcp` → **`vm-mcp`** (`container_name: mcp-vm`)
    - Path Traefik `:8100`: `/vm-k8s/mcp` → **`/vm/mcp`** (cutover diretto; `/vm-h24` e `/vm-k8s` rimossi)
    - Client ID / name Bifrost: `victoriametrics_k8s` + `victoriametrics_h24` → **`victoriametrics`** (gruppo **`h24`**)
    - Entry Antigravity (`~/.gemini/config/mcp_config.json`): `victoriametrics-k8s` + `victoriametrics-h24` → **`victoriametrics`** (`http://mcp.pindaroli.org:8100/vm/mcp`)
  - **VictoriaLogs**:
    - Servizio Compose: `victorialogs-k8s` → **`victorialogs`** (`container_name: mcp-victorialogs`)
    - Path Traefik `:8100`: `/vl-k8s/mcp` → **`/vl/mcp`** (cutover diretto; `/vl-k8s` rimosso)
    - Client ID / name Bifrost: `victorialogs_k8s` → **`victorialogs`** (gruppo **`h24`**)
    - Entry Antigravity (`~/.gemini/config/mcp_config.json`): `victorialogs-k8s` → **`victorialogs`** (`http://mcp.pindaroli.org:8100/vl/mcp`)
- **Profili Bifrost (`docker/mcp/bifrost/cline-profiles.json`)**:
  - Aggiungere **`victoriametrics`** e **`victorialogs`** al profilo **`bifrost-infra`** (oltre a essere già inclusi in `bifrost-all`), così da evitare `WARNING` di validazione incrociata in `cline-sync`.
- **Sync Cline (`cline-sync`)**:
  - Rimuoverà automaticamente gli orfani diretti `victoriametrics-k8s` e `victoriametrics-h24` da `~/.cline/data/settings/cline_mcp_settings.json` (entrambi delegati a Bifrost) e aggiornerà l'header `x-bf-mcp-include-clients` di `bifrost-infra`.
- **Fuori perimetro (esplicitamente invariati)**:
  - **`vmauth-h24` (`10.10.20.12:8427`)** su `talos-fw`: resta attivo perché consumato da `scripts/monitoring/collect_h24_metrics.py` (`homelab-executor` / `telegram-ro`).
  - **`VMAUTH_RO_BEARER_TOKEN`** in `docker/mcp/.env`: non rimuovere in questo piano per evitare impatti non verificati su altri consumer.
  - **Datasource Grafana `victorialogs-k8s`** (in Kubernetes / `monitoring`): resta invariata per non rompere le 4 dashboard log esistenti.

### 1.3 Benefici Attesi
- Riduzione di 1 container ridondante su `mcp-host` (`-128m` di cap cgroup).
- Eliminazione di 14 tool duplicati e istruzioni LLM contraddittorie nel context window.
- Chiusura del drift tra `docker/mcp/bifrost/config.json`, `cline-profiles.json`, `sync_bifrost_mcp_mode.py` e i client Antigravity/Cline.
- Naming simmetrico e coerente (`victoriametrics` + `victorialogs`, `/vm/mcp` + `/vl/mcp`) senza suffissi `-k8s`/`-h24` fuorvianti.

---

## 2. Mappa dei File da Creare o Modificare

| Area | File | Azione | Dettaglio |
| :--- | :--- | :--- | :--- |
| **MCP Stack (Compose)** | `docker/mcp/docker-compose.yaml` | Modifica | Rimuovere blocco `vm-h24-mcp` (righe ~746–785); rinominare `vm-k8s-mcp` → `vm-mcp` (`container_name: mcp-vm`, router/service `mcp-vm`, middleware `strip-vm` con `PathPrefix(/vm)` e `stripprefix.prefixes=/vm`) + aggiornare `MCP_INSTRUCTIONS_OVERRIDE` (H24 `OFF`/`ECO`/`FULL`, `talos-fw`, `30d`, K8s + Docker H24 + TrueNAS + Proxmox + `vmalert`); rinominare `victorialogs-k8s` → `victorialogs` (`container_name: mcp-victorialogs`, router/service `mcp-vl`, middleware `strip-vl` con `PathPrefix(/vl)` e `stripprefix.prefixes=/vl`). |
| **MCP Deploy Script** | `scripts/mcp/deploy_mcp_host.sh` | Modifica | Estendere lo script con `rsync -av` di `docker/mcp/bifrost/config.json` → `${TARGET_HOST}:${TARGET_DIR}/bifrost/config.json` così da allineare anche la SSoT di Bifrost nei deploy futuri. |
| **Bifrost SSoT** | `docker/mcp/bifrost/config.json` | Modifica | Aggiungere client `victoriametrics` (`http://mcp-traefik:8100/vm/mcp`, `auth_type: "none"`, `tools_to_execute: ["*"]`, `allow_by_default: true`, `disabled: false`); rinominare `victorialogs_k8s` → `victorialogs` (`http://mcp-traefik:8100/vl/mcp`). |
| **Bifrost Profili Cline** | `docker/mcp/bifrost/cline-profiles.json` | Modifica | Aggiungere `"victoriametrics"` e `"victorialogs"` a `profiles.bifrost-infra.include_clients`. |
| **Bifrost Mode Script** | `scripts/infrastructure/sync_bifrost_mcp_mode.py` | Modifica | In `MCP_MODE_MATRIX["h24"]` sostituire `"victoriametrics_k8s"` + `"victoriametrics_h24"` con `"victoriametrics"` e `"victorialogs_k8s"` con `"victorialogs"`. |
| **Client Antigravity** | `~/.gemini/config/mcp_config.json` | Modifica | Sostituire `victoriametrics-k8s` + `victoriametrics-h24` con `victoriametrics` (`http://mcp.pindaroli.org:8100/vm/mcp`) e `victorialogs-k8s` con `victorialogs` (`http://mcp.pindaroli.org:8100/vl/mcp`). |
| **Client Cline** | `~/.cline/data/settings/cline_mcp_settings.json` | Sync automatico | Via `cline-sync` (`--dry-run` → conferma → `--apply`), verifica rimozione orfani (`DELETE_ORPHAN`) di `victoriametrics-k8s`/`victoriametrics-h24`, delega (`DELEGATED_TO_BIFROST`) di `victoriametrics`/`victorialogs` e aggiornamento `bifrost-infra`. |
| **Wiki Entities & Workflows** | `wiki/entities/Monitoring.md`, `wiki/entities/MCP_Platform.md`, `wiki/entities/PVE_FW.md`, `wiki/entities/Bifrost.md`, `wiki/workflows/Power_Sequence.md` | Modifica | Aggiornare tabelle e descrizioni sostituendo `victoriametrics-k8s`/`victoriametrics-h24` → `victoriametrics` (`/vm/mcp`, 16 tool) e il server MCP `victorialogs-k8s` → `victorialogs` (`/vl/mcp`, 13 tool), entrambi H24 `OFF`/`ECO`/`FULL` (`talos-fw`, `30d`); aggiornare conteggio flotta in `MCP_Platform.md` (`14` → `13` server MCP), il gruppo `h24` in `Power_Sequence.md` (`victorialogs` + `victoriametrics`) e la tabella profili `cline-profiles.json` in `Bifrost.md`. Lasciare intatto il riferimento alla datasource Grafana `victorialogs-k8s` in `Monitoring.md` §3. Chiarire che `vmauth-h24` resta per `collect_h24_metrics.py`. |

*(Nessun file da creare. Nessuna modifica Kubernetes/Helm/Talos/TrueNAS/OPNsense.)*

---

## 3. Fasi Operative e Gate di Test Bloccanti

### Fase 0 — Pre-flight Read-Only (Snapshot & Stato Live)
*(Audit pre-esecuzione già confermato: 14 client live su Bifrost allineati 1:1 con `config.json`, nessun `victoriametrics_*` in Postgres, solo `victorialogs_k8s` presente; zero caller esterni di `/vm-k8s`, `/vm-h24`, `/vl-k8s`; `LXC 102` e `telegram-ro` isolati.)*
1. Annotare il Git SHA pre-change (`git rev-parse HEAD`) e rilevare la **modalità corrente del lab** (`full`, `eco` o `off`, es. verificando lo stato `disabled` di `truenas` su Bifrost `:4000`) per riconciliare subito dopo il restart di Bifrost.
2. Verificare lo stato attuale dei container `mcp-vm-k8s`, `mcp-vm-h24`, `mcp-victorialogs-k8s`, `bifrost`, `mcp-traefik` su `VM 101 mcp-host` (`10.10.20.10`).
3. Verificare la raggiungibilità dei backend da `mcp-host` (`10.10.20.10`) usando i path ammessi dalle rispettive `IngressRoute`:
   - `curl -fsS 'https://vmsingle-internal.pindaroli.org/api/v1/query?query=up'` *(nota: `/health` non è nella whitelist `IngressRoute` e risponde `404` per design)*;
   - `curl -fsS https://vlogs-internal.pindaroli.org/health`.

**Gate 0 (Bloccante):**
- Git SHA pre-change e modalità corrente del lab annotati;
- `docker ps` mostra `mcp-vm-k8s`, `mcp-victorialogs-k8s`, `mcp-traefik` e `bifrost` `Up (healthy)`;
- entrambi i backend (`vmsingle-internal` su `/api/v1/query?query=up` e `vlogs-internal` su `/health`) rispondono HTTP `200` da `mcp-host`.

### Fase 1 — Modifica Configurazione Git
1. Aggiornare `docker/mcp/docker-compose.yaml` (`vm-mcp` con `strip-vm`, `victorialogs` con `strip-vl`, rimozione `vm-h24-mcp`, nuovo `MCP_INSTRUCTIONS_OVERRIDE`).
2. Aggiornare `scripts/mcp/deploy_mcp_host.sh` per includere il sync di `docker/mcp/bifrost/config.json` → `/opt/mcp-fleet/bifrost/config.json`.
3. Aggiornare `docker/mcp/bifrost/config.json` (aggiunta `victoriametrics`, rename `victorialogs_k8s` → `victorialogs`).
4. Aggiornare `docker/mcp/bifrost/cline-profiles.json` (aggiunta `victoriametrics` e `victorialogs` a `bifrost-infra`).
5. Aggiornare `scripts/infrastructure/sync_bifrost_mcp_mode.py` (`MCP_MODE_MATRIX["h24"]`).
6. Aggiornare `wiki/entities/Monitoring.md`, `wiki/entities/MCP_Platform.md`, `wiki/entities/PVE_FW.md`, `wiki/entities/Bifrost.md` (tabella profili) e `wiki/workflows/Power_Sequence.md`.

**Gate 1 (Bloccante):**
- `docker compose -f docker/mcp/docker-compose.yaml config --quiet` (o parser YAML equivalente) → exit `0`;
- `bash -n scripts/mcp/deploy_mcp_host.sh` → exit `0`;
- `python3 -m json.tool docker/mcp/bifrost/config.json > /dev/null` → exit `0`;
- `python3 -m json.tool docker/mcp/bifrost/cline-profiles.json > /dev/null` → exit `0`;
- `python3 -m py_compile scripts/infrastructure/sync_bifrost_mcp_mode.py` → exit `0`;
- `python3 scripts/mcp/validate_gemini_mcp_refs.py` → exit `0` *(conferma integrità dei 6 server core `Stato Live` in `GEMINI.md`)*;
- `python3 scripts/network/validate_network.py && python3 scripts/wiki/build_wiki_context.py` → exit `0`.

### Fase 2 — Deploy su `mcp-host` (`10.10.20.10`) & Riconciliazione Bifrost
1. Sincronizzare i file aggiornati da Git verso `mcp-host` (`olindo@10.10.20.10`):
   ```bash
   rsync -av docker/mcp/docker-compose.yaml olindo@10.10.20.10:/opt/mcp-fleet/docker-compose.yaml
   rsync -av docker/mcp/bifrost/config.json olindo@10.10.20.10:/opt/mcp-fleet/bifrost/config.json
   ```
   *(Uso di `rsync` mirato anziché `deploy_mcp_host.sh` completo per evitare `docker compose pull` e restart non necessari sul resto della flotta durante il cutover.)*
2. Avviare i nuovi container MCP su `mcp-host` e rimuovere i legacy:
   ```bash
   ssh -o BatchMode=yes olindo@10.10.20.10 "cd /opt/mcp-fleet && docker compose up -d --remove-orphans vm-mcp victorialogs"
   ```
   *(Rimuovere esplicitamente `mcp-vm-h24`, `mcp-vm-k8s`, `mcp-victorialogs-k8s` se non rimossi da `--remove-orphans`.)*
3. **Attendere prima del restart di Bifrost** che `mcp-vm` e `mcp-victorialogs` siano `Up (healthy)` e che entrambi i nuovi endpoint Traefik (`http://mcp.pindaroli.org:8100/vm/health/readiness` e `http://mcp.pindaroli.org:8100/vl/health/readiness`) rispondano HTTP `200`.
4. Eseguire in sequenza ravvicinata (minimizzando la finestra transitoria se il lab è in `ECO`/`OFF`):
   - `ssh -o BatchMode=yes olindo@10.10.20.10 "cd /opt/mcp-fleet && docker compose restart bifrost"` e attendere `http://10.10.20.10:4000/health` → `200`;
   - Verificare `GET http://10.10.20.10:4000/api/mcp/clients`: se `victorialogs_k8s` è sopravvissuto nel `config_store` Postgres, rimuoverlo esplicitamente via API (`DELETE /api/mcp/client/victorialogs_k8s`);
   - Eseguire `python3 scripts/infrastructure/sync_bifrost_mcp_mode.py --mode <modo-corrente> --dry-run` e poi senza `--dry-run`.

**Gate 2 (Bloccante):**
- `docker ps` su `mcp-host`: `mcp-vm` e `mcp-victorialogs` `Up (healthy)`; `mcp-vm-k8s`, `mcp-vm-h24` e `mcp-victorialogs-k8s` assenti;
- Nuovi endpoint Traefik:
  - `curl -fsS http://mcp.pindaroli.org:8100/vm/health/readiness` → HTTP `200`;
  - `curl -fsS http://mcp.pindaroli.org:8100/vl/health/readiness` → HTTP `200`;
- Vecchi endpoint rimossi (cutover diretto):
  - `curl -s -o /dev/null -w "%{http_code}" http://mcp.pindaroli.org:8100/vm-h24/health/readiness` → `404`;
  - `curl -s -o /dev/null -w "%{http_code}" http://mcp.pindaroli.org:8100/vm-k8s/health/readiness` → `404`;
  - `curl -s -o /dev/null -w "%{http_code}" http://mcp.pindaroli.org:8100/vl-k8s/health/readiness` → `404`;
- Verifica API Bifrost (`GET http://10.10.20.10:4000/api/mcp/clients`):
  - **15 client totali** (13 invariati + `victoriametrics` + `victorialogs`);
  - `victorialogs_k8s` **assente**;
  - `victoriametrics`: `state: healthy`, `disabled: false`, **16 tool** (inclusi `alerts` e `rules`);
  - `victorialogs`: `state: healthy`, `disabled: false`, **13 tool**;
- Query di smoke test su `vmsingle-vm` via `mcp-vm` (`up` e `source="docker-h24"`) e su `vlogs` via `mcp-victorialogs` restituiscono dati reali;
- `python3 scripts/infrastructure/sync_bifrost_mcp_mode.py --mode <modo-corrente> --dry-run` → `modifiche: 0`;
- `collect_h24_metrics.py` (o test HTTP su `http://10.10.20.12:8427`), `docker/mcp/dynamic.yaml` (`LXC 102` `:8101`) e profilo `telegram-ro` confermati operativi e invariati.

### Fase 3 — Aggiornamento Client Locali (Antigravity + Cline)
1. Creare backup `~/.gemini/config/mcp_config.json.bak` e aggiornare `~/.gemini/config/mcp_config.json` con `victoriametrics` (`/vm/mcp`) e `victorialogs` (`/vl/mcp`).
2. Eseguire `python3 ~/.gemini/config/skills/cline-sync/scripts/sync_cline.py --dry-run --global-only`, verificare:
   - `DELETE_ORPHAN` per `victoriametrics-k8s` e `victoriametrics-h24`;
   - `DELEGATED_TO_BIFROST` per `victoriametrics` e `victorialogs`;
   - `UPDATE` su `bifrost-infra`;
   - zero `WARNING` su `victoriametrics`, `victorialogs` e `bifrost-infra` *(il solo `WARNING` atteso è quello preesistente su `executor_ro`, non incluso in profili filtrati)*.
   Dopo conferma, applicare con `--apply`.
3. Rieseguire `--dry-run` per confermare idempotenza (`Total pending changes: 0`).

**Gate 3 (Bloccante):**
- `python3 -m json.tool ~/.gemini/config/mcp_config.json > /dev/null` → exit `0`;
- `sync_cline.py --dry-run --global-only` → `Total pending changes: 0`, zero `CONFLICT`, al più `Warnings: 1` (solo `executor_ro`);
- Verifica rapida dalla sessione Antigravity (dopo reload MCP) che `victoriametrics` e `victorialogs` rispondano.

---

## 4. Piano di Rollback

Tempo stimato di ripristino: **< 2 minuti** (nessuna modifica a dati persistenti, ZFS o Kubernetes).

1. **Git, Sync su `mcp-host`, Compose & Bifrost**:
   ```bash
   git checkout <commit-pre-change> -- \
     docker/mcp/docker-compose.yaml \
     docker/mcp/bifrost/config.json \
     docker/mcp/bifrost/cline-profiles.json \
     scripts/mcp/deploy_mcp_host.sh \
     scripts/infrastructure/sync_bifrost_mcp_mode.py \
     wiki/entities/Monitoring.md \
     wiki/entities/MCP_Platform.md \
     wiki/entities/PVE_FW.md \
     wiki/entities/Bifrost.md \
     wiki/workflows/Power_Sequence.md
   rsync -av docker/mcp/docker-compose.yaml olindo@10.10.20.10:/opt/mcp-fleet/docker-compose.yaml
   rsync -av docker/mcp/bifrost/config.json olindo@10.10.20.10:/opt/mcp-fleet/bifrost/config.json
   ```
   Su `mcp-host`:
   - `docker compose up -d --remove-orphans vm-k8s-mcp vm-h24-mcp victorialogs-k8s` e attendere `Up (healthy)` su tutti e tre;
   - `docker compose restart bifrost` *(obbligatorio: `up -d` non riavvia `bifrost` quando cambia solo `config.json`)* e attendere `/health` = `200`;
   - Verificare `GET http://10.10.20.10:4000/api/mcp/clients` e rimuovere via `DELETE /api/mcp/client/{victoriametrics,victorialogs}` eventuali client residui nel `config_store` Postgres;
   - Rieseguire `python3 scripts/infrastructure/sync_bifrost_mcp_mode.py --mode <modo-corrente>`.
2. **Client Locali**:
   - Ripristinare `~/.gemini/config/mcp_config.json` dal backup preventivo `~/.gemini/config/mcp_config.json.bak`.
   - Ripristinare `~/.cline/data/settings/cline_mcp_settings.json` dal backup automatico `.bak` creato da `sync_cline.py` (oppure rieseguire `sync_cline.py --apply`).
3. **Verifica post-rollback**:
   - `curl -fsS http://mcp.pindaroli.org:8100/vm-k8s/health/readiness` → `200`;
   - `curl -fsS http://mcp.pindaroli.org:8100/vm-h24/health/readiness` → `200`;
   - `curl -fsS http://mcp.pindaroli.org:8100/vl-k8s/health/readiness` → `200`;
   - `GET http://10.10.20.10:4000/api/mcp/clients` → `14` client totali, `victorialogs_k8s` `healthy`, `victoriametrics` e `victorialogs` assenti.
