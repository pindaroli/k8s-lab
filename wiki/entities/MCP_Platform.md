---
title: "MCP Platform (Model Context Protocol Hub & Inspector)"
last_updated: "2026-12-31"
confidence: "High"
tags:
  - "#mcp"
  - "#ai"
  - "#infrastructure"
  - "#docker"
  - "#truenas"
provenance:
  - "docker/mcp/docker-compose.yaml"
  - "/mnt/stripe/truenas-docker/mcp/"
  - "mcp-gateway/mcp-gateway-values.yaml"
  - "federation.json"
---

# Piattaforma MCP (Model Context Protocol)

## 🎯 Visione & Obiettivo Architetturale (MCP-as-a-Service)

L'infrastruttura MCP del lab adotta un'architettura **High-Availability H24 su `pve-fw` (`VM 101` `mcp-host`, Debian 13, `10.10.20.10`)**:
1. **Operatività Ininterrotta H24 (`FULL` / `ECO` / `OFF`)**: L'intera flotta di **14 server MCP** + **`homelab-executor`** + **`mcp-traefik`** risiede in `/opt/mcp-fleet/docker-compose.yaml` sulla VM KVM `101` ospitata su [[PVE_FW]] (`192.168.100.2`), garantendo disponibilità continua anche a rack spento (`lab_mode_off`) senza failover su OrbStack.
2. **Gateway Unico & DNS Statico Permanente**: `mcp.pindaroli.org`, `executor.pindaroli.org`, `executor-internal.pindaroli.org`, `bifrost.pindaroli.org`, `bifrost-internal.pindaroli.org`, `hermes.pindaroli.org`, `hermes-internal.pindaroli.org` e `mcp-host.pindaroli.org` puntano permanentemente a `10.10.20.10` su [[OPNsense]] Unbound (`:8100` MCP Umbrella Gateway diretto per client LAN trusted, `:8101` entrypoint dedicato `mcp-antigravity` isolato per `LXC 102`, `:4000` Bifrost LLM+MCP mode-aware, `:9119` Hermes Agent H24, `:443` HTTPS).
   - **Isolamento Server-Enforced `LXC 102` (`:8101`, `2026-12-23`)**: `mcp-traefik` espone l'entrypoint `mcp-antigravity` (`:8101`, `PathPrefix(/mcp)`) verso `http://bifrost:4000/mcp` con middleware `ipAllowList` (`10.10.20.11/32`) e `headers.customRequestHeaders` che forza lato server `x-bf-mcp-include-clients: "arrstack,github,ragflow,kef,meross,tuya,google_contacts,kubernetes,talos"` (escludendo `opnsense`, `truenas` e `gemini_deepsearch`, inclusa isolation Code Mode `listToolFiles`/`executeToolCode`; non-`/mcp` → `404`; IP non autorizzati → `403`). `scripts/antigravity/sync-lxc-config.sh` configura `LXC 102` esclusivamente su `http://10.10.20.10:8101/mcp`.
3. **Disabilitazione Conservativa K8s (Standby Reversibile)**: Nel namespace Kubernetes `mcp-system`, la configurazione Helm (`mcp-gateway-values.yaml`) è mantenuta intatta al 100% nel repository con `replicas: 0` ed `enabled: false`. Nessun file, chart o secret SOPS è stato eliminato.
4. **Ruolo di MCP Inspector**: Inspector rimane opzionale per collaudo manuale.

---

## 1. Architettura e Topologia

L'architettura risiede nel namespace dedicato `mcp-system` ed è articolata in 4 componenti cooperanti:

```mermaid
flowchart TD
    subgraph Client["Client AI"]
        AG["Antigravity (Mac)"]
        HA["Hermes Agent (K8s)"]
        N8N["n8n Automation"]
        USER["Browser Utente (Web UI)"]
    end

    subgraph Edge["Traefik Edge & Gateway API"]
        TR_EXT["mcp-ui.pindaroli.org (OAuth2 Google)"]
        TR_INT["mcp-ui-internal.pindaroli.org (LAN)"]
        GW_INT["mcp-internal.pindaroli.org (/mcp)"]
    end

    subgraph Core["Piattaforma mcp-system"]
        INSP["MCP Inspector (ghcr.io/modelcontextprotocol/inspector:latest)"]
        ROUTER["Kuadrant MCP Gateway (ghcr.io/kuadrant/mcp-gateway:v0.9.0)"]
        TH["ToolHive Operator (Stacklok)"]
        GH["github-mcp-proxy (MCPServer)"]
        TN["truenas-mcp-proxy (MCPServer)"]
        OPN["opnsense-mcp-proxy (MCPServer)"]
    end

    subgraph Storage["TrueNAS SCALE (10.10.20.50)"]
        NFS_MED["/mnt/oliraid/arrdata/media -> /mnt/media"]
        NFS_CLA["/mnt/oliraid/arrdata/classical -> /mnt/classical"]
        API_TN["TrueNAS REST API v2.0 (Port 443)"]
    end

    subgraph Firewall["OPNsense (192.168.100.1)"]
        API_OPN["OPNsense REST API (Port 443)"]
    end

    USER --> TR_EXT & TR_INT --> INSP
    AG & HA & N8N --> GW_INT --> ROUTER
    ROUTER --> GH & TN & OPN
    TH -.->|Gestione Lifecycle| GH & TN & OPN
    TN -->|API Calls| API_TN
    OPN -->|REST API| API_OPN
    Storage -->|NFS Mount| INSP
```

1. **Kuadrant MCP Gateway (`mcp-broker-router`)**:
   - Router e federatore centrale per tutti i server MCP del lab.
   - Esposto internamente su `mcp-internal.pindaroli.org` tramite HTTPRoute su Gateway Traefik.
   - Firma le sessioni con token JWT (`mcp-gateway-signing-key`).
2. **Stacklok ToolHive Operator**:
   - Gestore del ciclo di vita dei micro-server MCP tramite CRD `MCPServer` (`toolhive.stacklok.dev/v1beta1`).
   - Isola ciascun server in pod dedicati ed esegue il bridging `stdio` -> `HTTP/SSE`.
3. **MCP Inspector (Web UI & File Access)**:
   - Portale di collaudo e test interattivo per strumenti e prompt.
   - Protezione anti-DNS rebinding con `ALLOWED_ORIGINS`.
   - Accesso al file system ZFS di TrueNAS tramite mount NFS diretti su `/mnt/media` e `/mnt/classical`.
4. **Traefik IngressRoute**:
   - Routing split-horizon: accesso esterno su `mcp-ui.pindaroli.org` protetto da Google OAuth2, e accesso LAN diretto su `mcp-ui-internal.pindaroli.org`.

---

## 2. Politica "Chart di Progetto" (Project Chart)

Ai sensi della regola aurea [[GEMINI#3. Security & Operational Policies (The Golden Rules)|HELM DEPLOYMENT & PROJECT CHARTS]]:
- **Motivazione dell'incompatibilità upstream**: La chart ufficiale Kuadrant (`oci://ghcr.io/kuadrant/charts/mcp-gateway`) impone la presenza della Service Mesh Istio/Envoy e una dozzina di controller/CRD enterprise non presenti nel cluster.
- **Implementazione**: Viene mantenuta la Chart di Progetto `helm-charts/mcp-gateway/` (versione semantica `0.2.7`) che aggrega sia il Broker Kuadrant, sia i server federati gestiti da ToolHive (GitHub, TrueNAS, OPNsense, Talos, Gemini DeepSearch, Kubernetes), sia l'Inspector Web UI.
- **Pattern di Sicurezza & Segreti**: Tutti i carichi di lavoro ToolHive adottano lo standard architetturale [[mcp-secret-projection-pattern]] (Archetipo 1 per credenziali scalari in RAM, Archetipo 2 per certificati mTLS e configurazioni proiettate come volumi di sola lettura dal Kubelet con filesystem immutabile, e RBAC In-Cluster Native con `ClusterRoleBinding` a `cluster-admin` per il server `kubernetes`).
- **Configurazione Centralizzata**: L'intero deployment di produzione è governato dichiarativamente dal file [mcp-gateway/mcp-gateway-values.yaml](../../mcp-gateway/mcp-gateway-values.yaml).

---

## 3. Storage e Volumi NFS

L'Inspector monta direttamente le condivisioni NFS di primo livello da TrueNAS (`10.10.50`):
* `nfs-media`: `/mnt/oliraid/arrdata/media` montato su `/mnt/media`.
* `nfs-classical`: `/mnt/oliraid/arrdata/classical` montato su `/mnt/classical`.

I dataset rispettano lo schema NFS standard del lab: `chmod 777`, ownership `olindo:k8s`, export con `maproot_user="root"` e `maproot_group="wheel"`.

---

## 4. Catalogo Server MCP Attivi H24 su `mcp-host` (`10.10.20.10`)

Lo stack Docker Compose in `/opt/mcp-fleet/` (VM `101` su `pve-fw`) ospita i 14 server MCP della flotta GEMINI + `homelab-executor` (`2.0.0`, immagine pinnata `ghcr.io/pindaroli/homelab-executor@sha256:a8cc4a0cb0052641b9d4fdcb936c9eb40c578207b111315c222634ff9607ca74`, **modello multi-profilo `1 profilo = 1 container` con `EXECUTOR_PROFILE=ro`**, eseguito come `executor-ro` UID `1001` con `tmpfs /home/executor-ro:uid=1001,gid=1001,mode=0700` e `/tmp:mode=1777`, `cap_drop: [ALL]`, `no-new-privileges`, `mem_limit: 256m`, `pids_limit: 128`, segreti proiettati `:ro` da `/opt/mcp-fleet/secrets/executor-ro:/run/profile-secrets:ro` via `scripts/mcp/project_executor_secrets.sh`, chiave SSH dedicata `diag-ro` con `ssh_config_ro` hardened e `known_hosts` ristretto a `10.10.20.50`, bearer token in `/home/executor-ro/.executor_token`, zero `sshd :2222`, zero `secrets-sops/` baked, filtro `profiles` → solo `truenas_sync_flood_diag` Schema v2 su Streamable HTTP `/executor/mcp` + REST `/executor/api/run`) + `bifrost` (include client `executor_ro` in gruppo `h24`) + `hermes-main` (pinnato per `RepoDigest` `nousresearch/hermes-agent@sha256:9e2becbb852d515be0261ae813bffbfc5bd0389446e90e7518f93b4d58be90a0`, `:9119`, mount `/opt/hermes/dist:/opt/dist:ro`, rete isolata `hermes-net`, **Gateway Webapp nativa** `webapp.enabled: true`, `dashboard.trusted_proxies: ["172.20.0.1", "172.20.0.0/16"]`, Host Terminal nativo `/api/host-terminal` come UID `1000` con `kubeconfig`/`talosconfig` montati in `/opt/data/.{kube,talos}/config:ro`; stack custom `ttyd` dismesso il `2026-12-26`; ospita anche il profilo ristretto **`telegram-ro`** gestito come **Hermes Profile Distribution** GitOps `v2.0.0` via `scripts/hermes/deploy-telegram-ro.sh`, 16 `agent.disabled_toolsets`, `platform_toolsets.telegram: [bifrost_ro, history, notes]`, `platform_toolsets.cron: [history]`, MCP `stdio` locali `history_mcp.py`/`notes_mcp.py`, layout dati `diag/truenas/` con lock `diag/.diag.lock` e 4 cron job: `truenas_tick.py`/`truenas_digest.py` deterministici + `anomaly-analyst`/`daily-analyst` agentici), tutti protetti dal gateway **Traefik v3.8.3** su porta host unica **`8100`** (`http://mcp.pindaroli.org:8100/<prefix>/...`) con sidecar **Docker Socket Proxy L7** (`tecnativa/docker-socket-proxy:v0.5.0`, con `healthcheck` e `condition: service_healthy`) e `mcp-dozzle-agent:v11.6.5`, unificati sullo standard **Streamable HTTP RFC 2025**:

| Server MCP | Immagine Container (GHCR Immutabile) | Transport MCP Container | Porta Host Traefik | Endpoint Client Antigravity (`serverUrl`) | Protocollo e Target Backend |
| :--- | :--- | :--- | :--- | :--- | :--- |
| **`truenas-master-mcp`** | `ghcr.io/pindaroli/truenas-mcp:1.0.0-r1` | Streamable HTTP `/mcp` (Supergateway) | **`8100`** | `http://10.10.20.50:8100/truenas/mcp` | WebSocket JSON-RPC 2.0 (`wss://10.10.20.50/api/current`) |
| **`opnsense`** | `ghcr.io/pindaroli/opnsense-mcp:0.5.3-r1` | Streamable HTTP `/mcp` (Supergateway) | **`8100`** | `http://10.10.20.50:8100/opnsense/mcp` | OPNsense Firewall REST API (`https://192.168.100.1:443`) |
| **`talos`** | `ghcr.io/pindaroli/talos-mcp:2.5.1-r1` | Streamable HTTP `/mcp` (Supergateway) | **`8100`** | `http://10.10.20.50:8100/talos/mcp` | Talos Control Plane gRPC API (`10.10.20.141/55:50000`) |
| **`gemini-deepsearch`** | `ghcr.io/pindaroli/gemini-deepsearch-mcp:0.2.0` | Nativo FastMCP Streamable HTTP `/mcp` | **`8100`** | `http://10.10.20.50:8100/gemini/mcp` | Google Gemini Cloud API |
| **`kubernetes`** | `ghcr.io/containers/kubernetes-mcp-server@sha256:2435...` (`v0.2.0`) | Nativo Go Streamable HTTP `/mcp` | **`8100`** | `http://10.10.20.10:8100/kubernetes/mcp` | Kubernetes API Server VIP (`10.10.20.55:6443`) |
| **`kef`** | `ghcr.io/pindaroli/kef-mcp:1.0.0` | Nativo FastMCP Streamable HTTP `/mcp` | **`8100`** | `http://10.10.20.50:8100/kef/mcp` | Casse KEF LSX II LT (`10.10.20.210`) |
| **`github-mcp-server`** | `ghcr.io/pindaroli/github-mcp-server:0.7.0-r1` | Streamable HTTP `/mcp` (Supergateway) | **`8100`** | `http://10.10.20.50:8100/github/mcp` | GitHub Cloud REST/GraphQL API (`api.github.com`) |
| **`arrstack-mcp`** | `ghcr.io/pindaroli/arrstack-mcp:0.3.0` | Nativo FastMCP Streamable HTTP `/mcp` | **`8100`** | `http://10.10.20.50:8100/arrstack/mcp` | Radarr, Lidarr, Prowlarr, qBittorrent, Bitmagnet (63 tool: indexers, apps, categories, trackers, tags, interactive releases, GraphQL DHT search) |
| **`ragflow-local`** | `ghcr.io/pindaroli/ragflow-mcp:1.2.0` | Streamable HTTP `/mcp` (Supergateway) | **`8100`** | `http://10.10.20.10:8100/ragflow/mcp` | **Standalone H24 PostgreSQL/`pgvector` read-only** (`10.10.20.57:5432/ragflow_ro`, ruolo `ragflow_reader`, `HNSW` + `GIN tsvector`, zero SQLite attivo su `VM 101`; `.db.bak` preservato fino a Fase 5; `mem_limit: 256m`). Ricerca `hybrid` con `bge-m3` su Mac `:8081` (`2.5s` timeout) + fallback automatico notturno `tsvector_fallback` (`< 10 ms`). Ingestion su K8s **on-demand (`FULL` only)** via `scripts/ragflow/ragflow-ctl.sh` (`helm-charts/ragflow` `v0.3.0`, `ragflow-snapshot-exporter:1.3.0`, CronJob lifecycle-coupled `*/15` con dirty-check SHA-256, quiescenza parsing e auto-shutdown dopo `2h` di inattività). Switch rollback `RAGFLOW_BACKEND_MODE=local`. |
| **`meross`** | `ghcr.io/pindaroli/meross-mcp:0.1.2` | Dual Gateway (FastAPI REST + FastMCP) | **`8100`** | `http://10.10.20.50:8100/meross/mcp` | Meross Cloud IoT API + REST Homepage Widget (`/meross/api/v1/...`) |
| **`victoriametrics-k8s`** | `ghcr.io/victoriametrics/mcp-victoriametrics:v1.23.0@sha256:b3a82920...` | Nativo Go Streamable HTTP `/mcp` (`read_only`, UID `1000`, `mem_limit: 128m`) | **`8100`** | `http://mcp.pindaroli.org:8100/vm-k8s/mcp` | Read-Only `vmsingle-vm` K8s + `vmalert` (`https://vmsingle-internal.pindaroli.org`, `GET`-only `ClientIP(10.10.20.10/32)`, 30d retention, 16 tool, solo `FULL`) |
| **`victoriametrics-h24`** | `ghcr.io/victoriametrics/mcp-victoriametrics:v1.23.0@sha256:b3a82920...` | Nativo Go Streamable HTTP `/mcp` (`read_only`, UID `1000`, `mem_limit: 128m`) | **`8100`** | `http://mcp.pindaroli.org:8100/vm-h24/mcp` | Read-Only `vmauth` su `CT 103` (`http://10.10.20.12:8427`, Bearer Token SOPS in `.env`, 14d retention, 14 tool senza `alerts`/`rules`, attivo H24 `FULL`/`ECO`/`OFF`) |
| **`victorialogs-k8s`** | `ghcr.io/victoriametrics/mcp-victorialogs:v1.12.0@sha256:ff185021...` | Nativo Go Streamable HTTP `/mcp` (`read_only`, UID `1000`, `mem_limit: 128m`) | **`8100`** | `http://mcp.pindaroli.org:8100/vl-k8s/mcp` | Read-Only `vlogs` H24 su `talos-fw` (`https://vlogs-internal.pindaroli.org`, 30d retention `local-sata-bulk`, 13 tool LogSQL, Bifrost `victorialogs_k8s` gruppo **`h24`** dal `2026-12-30`; escluso da `telegram-ro` e `LXC 102` `:8101`) |


*(Nota: La flotta originaria su Kubernetes in `mcp-system` è mantenuta integra e pronta in standby dichiarativo con `replicas: 0` ed `enabled: false` in `mcp-gateway/mcp-gateway-values.yaml`)*.

---

## 5. Server MCP Standalone & Dashboard Bridges (`mcp_config.json`)

Server MCP nativi o integrati in applicazioni terze gestiti tramite script bridge standard library in `scripts/<mcp-name>/`:

| Server | Trasporto Client | Target Endpoint | Script Bridge | Funzionalità Esposte |
| :--- | :--- | :--- | :--- | :--- |
| **`homepage-k8s`** | Stdio (Python) | `https://home-internal.pindaroli.org/api/mcp` | `scripts/homepage-mcp/bridge.py` | Ispezione, validazione e documentazione YAML K8s Homepage |
| **`homepage-truenas`** | Stdio (Python) | `http://10.10.20.50:3000/api/mcp` | `scripts/homepage-mcp/bridge.py` | Ispezione, validazione e documentazione YAML TrueNAS Homepage |

---

## 6. Server MCP SaaS Gestiti (`mcp_config.json`)

Server MCP ufficiali gestiti da cloud provider terzi, integrati via Streamable HTTP con autenticazione via token:

| Server | Trasporto Client | Target Endpoint | Autenticazione | Funzionalità Esposte |
| :--- | :--- | :--- | :--- | :--- |
| **`cloudflare`** | Streamable HTTP | `https://mcp.cloudflare.com/mcp` | Bearer Token SOPS (`cfut_...`) | Code Mode: gestione DNS `pindaroli.org`, Tunnels, Zone, WAF e Zero Trust |

---

## 7. Server MCP Zero-Install & Dual Gateway ([[zero-install-executable-package-pattern]])

Server autonomi distribuiti ed eseguiti on-demand come pacchetti effimeri senza installazione permanente sull'host:

| Server | Progetto & Repository | Trasporto Client | Target & Architettura | Funzionalità Esposte |
| :--- | :--- | :--- | :--- | :--- |
| **`meross`** | [`pindaroli/meross-mcp`](https://github.com/pindaroli/meross-mcp) | Stdio (`uvx`) & HTTP/SSE porta `8112` | Meross Cloud MQTT over TLS & REST API Gateway (`/api/v1/devices`) | 6 tool MCP per controllo relè, commutazione canali e telemetria energetica ($W, V, A$) su prese e ciabatte Meross (MSS310, MSS210, MSS425E) |
| **`office_mac`** | `vAirpower/macos-office365-mcp-server` (`scripts/office-mac-mcp/`) | Stdio (`uv run`) | Motore OOXML (`python-docx`, `openpyxl`, `python-pptx`) + Bridge AppleScript/pgrep | 24 tool per creazione/modifica veloce e atomica di file `.docx`, `.xlsx`, `.pptx` su disco e ispezione sessioni attive (`check_office_status`, `list_active_*`) |
| **`macos_automator`** | `@steipete/macos-automator-mcp` | Stdio (`npx -y`) | Runtime nativo AppleScript / JXA & Knowledge Base SDEF | 2 tool (`execute_script`, `get_scripting_tips`) per controllo live finestre Word/Excel/PowerPoint, esecuzione macro VBA ed esportazione PDF Quartz |

---

## 8. Tassonomia Monorepo Docker (`docker/mcp/`)

I sorgenti e i `Dockerfile` di compilazione della flotta MCP sono organizzati nel monorepo sotto la radice `docker/mcp/` secondo le tre categorie del **Pattern di Packaging & Ingestion degli Artefatti**:

- **`docker/mcp/registry-package/`**: per server distribuiti tramite pacchetti ufficiali su npm/PyPI o container ufficiali (`github-mcp-server`, `opnsense-mcp`, `talos-mcp`, `truenas-mcp`).
- **`docker/mcp/upstream-tracking/`**: per server che compilano codice da repository Git upstream senza release ufficiali (`kef-mcp`).
- **`docker/mcp/in-house/`**: per server con codebase interna al monorepo (`arrstack-mcp`, `gemini-deepsearch-mcp`, `ragflow-mcp`).
- **`docker/mcp/docker-compose.yaml`**: orchestratore di flotta a livello root per il runtime su TrueNAS SCALE.

---

## 9. Catalogo Federato Repository MCP

Il collegamento tra `docker/mcp/docker-compose.yaml`, i pin `UPSTREAM_REF` e i repository MCP esterni (`arrstack-mcp`, `meross-mcp`, `truenas-master-mcp`, `llmwiki-mcp`) è censito nel manifest [`federation.json`](../../federation.json) e riflesso nell'indice auto-generato [`wiki/_meta/federated_index.md`](../_meta/federated_index.md) tramite `scripts/wiki/sync_federation.py` (con controllo `exact` su `meross-mcp` e `git_ref` su `arrstack-mcp`).



