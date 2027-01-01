---
title: "Bifrost (AI Inference & MCP Gateway H24)"
status: active
certified_for_ai: true
last_updated: "2027-01-01"
confidence: "High"
tags:
  - "#bifrost"
  - "#mcp"
  - "#strata"
  - "#hermes"
  - "#docker"
  - "#pve-fw"
provenance:
  - "docker/mcp/docker-compose.yaml"
  - "docker/mcp/bifrost/config.json"
  - "docker/mcp/bifrost/cline-profiles.json"
  - "docker/mcp/dynamic.yaml"
  - "scripts/infrastructure/sync_bifrost_mcp_mode.py"
---

# Bifrost (Go AI & MCP Gateway H24)

**Bifrost** (`maximhq/bifrost:v2.9.2`, tag pinnato il `2026-12-22`) è il gateway di inferenza, router LLM e **MCP Gateway mode-aware** centralizzato del lab. Scritto in Go con database SQLite embedded (`/app/data/config.db`, zero Postgres), gira **H24** su **`pve-fw` → `VM 101 mcp-host` (`10.10.20.10:4000`, `mem_limit: 1024m`, `tcp_syn_retries=2`)**, servendo Hermes Agent (anch'esso H24 su `VM 101`) e RAGFlow (chat `big-chat`). *(Dal `2026-12-25` il sidecar CPU `bge-m3-embed` è stato rimosso: gli embedding `bge-m3` girano su Mac Studio Metal `llama.cpp` `:8081` usati direttamente da RAGFlow.)*

---

## 1. Dettagli di Deployment & Architettura
- **Host H24**: `VM 101 mcp-host` (`10.10.20.10`, 5 GB RAM, `pve-fw`), rete Docker interna `mcp-network`.
- **Immagine**: `maximhq/bifrost:v2.9.2`.
- **Configurazione SSoT**: `docker/mcp/bifrost/config.json` (sincronizzata in `/opt/mcp-fleet/bifrost/config.json`).
- **Persistenza**: `config_store` SQLite embedded (`/app/data/config.db`); nessun container Postgres dedicato.
- **Log & Metriche (zero-disk)**: `logs_store` SQLite su **`tmpfs` in RAM** (`/app/logs/logs.db`, `256m`) con `client.enable_logging: true`.
- **Segreti SOPS**: `secrets-sops/bifrost-secrets.enc.yaml` (`BIFROST_UI_USERNAME`, `BIFROST_UI_PASSWORD`), `secrets-sops/strata-secrets.enc.yaml` (`STRATA_API_KEY`) e `secrets-sops/deepseek-apikey.enc.yaml` (`DEEPSEEK_API_KEY`), proiettati in `/opt/mcp-fleet/.env`.
- **DNS Statico Permanente (OPNsense Unbound)**: `bifrost.pindaroli.org` e `bifrost-internal.pindaroli.org` → `10.10.20.10` (esposti via `mcp-traefik` router `bifrost-https`).
- **Esposizione & Auth**:
  - Healthcheck nativo: `GET http://10.10.20.10:4000/health` → `{"components":{"db_pings":"ok"},"status":"ok"}`.
  - Web UI Admin: `http://10.10.20.10:4000/` protetta da `governance.auth_config`.
  - API inferenza `/v1/*`: aperte in LAN (`enforce_auth_on_inference: false`), `disable_auto_tool_inject: true` così le chat completion standard non ricevono i 362 tool MCP.
  - Endpoint MCP unificato: `http://10.10.20.10:4000/mcp` / `https://bifrost-internal.pindaroli.org/mcp` (Streamable HTTP, usato da Hermes Agent e da Cline tramite `cline-sync`; Antigravity resta diretto su `mcp-traefik :8100` come piano di gestione e recovery indipendente).

---

## 2. Provider & Routing CEL

| Provider | Base URL (senza `/v1`) | Modello | Timeout / Retry | Ruolo |
| :--- | :--- | :--- | :--- | :--- |
| `mac-strata` | `http://olindo-macstudio.pindaroli.org:8080` | `qwen4-35b-a3b-ud-q4_k_xl` (rollback: `qwen3.8-flash-next-q2_0`) | `300s` (stream idle `180s`, `keep_alive_timeout_in_seconds: 5`), `max_retries: 0` | Primario (Order 1) |
| `deepseek` | Provider nativo DeepSeek (`api.deepseek.com`) | `deepseek-flash` (`DeepSeek-V4.1-Flash-1214`, whitelist solo flash) | `120s`, `max_retries: 1` | Fallback H24 & alias diretto |

Regole di routing CEL (`governance.routing_rules`):
- `route-chat-models` (priorità 1): `big-chat`, `chat`, `big-alt`, `vision`, `vision-light` → `mac-strata/qwen4-35b-a3b-ud-q4_k_xl`, con fallback automatico `["deepseek/deepseek-flash"]` (failover verificato in `0.676s` su TCP `RST` e `~7.9s` su drop SYN con `tcp_syn_retries=2`).
- `route-deepseek-flash` (priorità 3): `deepseek-flash` → `deepseek/deepseek-flash`.

---

## 3. MCP Gateway Mode-Aware (`FULL` / `ECO` / `OFF`)

`scripts/infrastructure/sync_bifrost_mcp_mode.py --mode {full|eco|off}` è invocato automaticamente da `lab_mode_full.sh`, `lab_mode_eco.sh` e `lab_mode_off.sh`:
- **`full`**: H24 (`opnsense`, `kef`, `github`, `meross`, `tuya`, `gemini_deepsearch`, `google_contacts`, `executor_ro`, `kubernetes`, `talos`, `victorialogs`, `victoriametrics`, `ragflow`, `arrstack`) + TrueNAS (`truenas`).
- **`eco`**: H24 + TrueNAS ON; K8s OFF.
- **`off`**: solo H24 ON; TrueNAS + K8s OFF.

Nota: i nomi client in Bifrost non ammettono trattini (`gemini_deepsearch`, `google_contacts`, `executor_ro`), `kubernetes` usa `max_protocol_version: "2025-06-18"` e `mcp.tool_manager_config.tool_execution_timeout` è impostato a **`"60s"`**. Il client **`executor_ro`** punta in Streamable HTTP a `http://mcp-traefik:8100/executor/mcp` con `Authorization: Bearer env.EXECUTOR_RO_TOKEN` e whitelist stretta `["truenas_sync_flood_diag"]` (esposto come `executor_ro-truenas_sync_flood_diag`, usato dal profilo Hermes `telegram-ro`).

---

## 4. Code Mode Selettivo & Profili Header per Cline

Per evitare di saturare il context window dei client MCP, Bifrost espone:
- **Code Mode (`is_code_mode_client: true`)** sui 3 server più verbosi (`truenas`, `github`, `arrstack`), sostituendo 262 tool con i 4 meta-tool (`executeToolCode`, `getToolDocs`, `listToolFiles`, `readToolFile`). I restanti 9 server leggeri restano in modalità MCP standard (1-hop diretto). Risultato in `FULL`: da `379` a **`121` tool**.
- **Profili tematici dichiarativi** (`docker/mcp/bifrost/cline-profiles.json`), sincronizzati in Cline dalla skill globale `cline-sync` tramite header `x-bf-mcp-include-clients` su `https://bifrost-internal.pindaroli.org/mcp`:

| Profilo Cline | Client inclusi | Tool in `FULL` |
| :--- | :--- | :--- |
| `bifrost-infra` | `opnsense`, `kubernetes`, `talos`, `truenas`, `ragflow`, `victoriametrics`, `victorialogs` | **107** |
| `bifrost-dev` | `github`, `ragflow`, `gemini_deepsearch` | **13** |
| `bifrost-home` | `arrstack`, `kef`, `meross`, `tuya`, `google_contacts` | **46** |
| `bifrost-all` | tutti i client attivi nella modalità corrente (nessun filtro header) | **150** |

`cline-sync` deduplica automaticamente via path URL i 11 server remoti in `~/.gemini/config/mcp_config.json` già coperti da Bifrost (mantenendo in Cline solo i 13 server non-Bifrost: `uml-mcp` + 12 `stdio` locali) e preserva lo stato `disabled` / `autoApprove` / `timeout` per ogni profilo.
