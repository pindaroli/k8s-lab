---
title: "Bifrost (AI Inference & MCP Gateway H24)"
status: active
certified_for_ai: true
last_updated: "2026-12-19"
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
  - "docker/mcp/dynamic.yaml"
  - "scripts/infrastructure/sync_bifrost_mcp_mode.py"
---

# Bifrost (Go AI & MCP Gateway H24)

**Bifrost** (`maximhq/bifrost:latest`, v2.9.2) è il gateway di inferenza, router LLM e **MCP Gateway mode-aware** centralizzato del lab. Scritto in Go con database SQLite embedded (`/app/data/config.db`, zero Postgres), gira **H24** su **`pve-fw` → `VM 101 mcp-host` (`10.10.20.10:4000`)** insieme al sidecar CPU `bge-m3-embed` (`cpus: "2.0"`), servendo sia `FULL`/`ECO` (TrueNAS Hermes) che `OFF` (OrbStack Hermes).

---

## 1. Dettagli di Deployment & Architettura
- **Host H24**: `VM 101 mcp-host` (`10.10.20.10`, 5 GB RAM, `pve-fw`), rete Docker interna `mcp-network`.
- **Immagine**: `maximhq/bifrost:latest` (v2.9.2).
- **Configurazione SSoT**: `docker/mcp/bifrost/config.json` (sincronizzata in `/opt/mcp-fleet/bifrost/config.json`).
- **Persistenza**: `config_store` SQLite embedded (`/app/data/config.db`); nessun container Postgres dedicato.
- **Log & Metriche (zero-disk)**: `logs_store` SQLite su **`tmpfs` in RAM** (`/app/logs/logs.db`, `64m`) con `client.enable_logging: true`.
- **Segreti SOPS**: `secrets-sops/bifrost-secrets.enc.yaml` (`BIFROST_UI_USERNAME`, `BIFROST_UI_PASSWORD`) + `secrets-sops/strata-secrets.enc.yaml` (`STRATA_API_KEY`), proiettati in `/opt/mcp-fleet/.env`.
- **DNS Statico Permanente (OPNsense Unbound)**: `bifrost.pindaroli.org` e `bifrost-internal.pindaroli.org` → `10.10.20.10` (esposti via `mcp-traefik` router `bifrost-https`).
- **Esposizione & Auth**:
  - Healthcheck nativo: `GET http://10.10.20.10:4000/health` → `{"components":{"db_pings":"ok"},"status":"ok"}`.
  - Web UI Admin: `http://10.10.20.10:4000/` protetta da `governance.auth_config`.
  - API inferenza `/v1/*`: aperte in LAN (`enforce_auth_on_inference: false`), `disable_auto_tool_inject: true` così le chat completion standard non ricevono i 362 tool MCP.
  - Endpoint MCP unificato: `http://10.10.20.10:4000/mcp` (Streamable HTTP, usato da Hermes Agent; Antigravity resta diretto su `mcp-traefik :8100`).

---

## 2. Provider & Routing CEL

| Provider | Base URL (senza `/v1`) | Modello | Timeout / Retry | Ruolo |
| :--- | :--- | :--- | :--- | :--- |
| `mac-strata` | `http://olindo-macstudio.pindaroli.org:8080` | `qwen3.8-flash-next-q2_0` | `300s` (stream idle `180s`), `max_retries: 0` | Primario (Order 1) |
| `lxc-strata` | `http://lxc-strata.pindaroli.org:8080` | `qwen3.6-35b-a3b-ud-q4_k_xl` | `300s` (stream idle `180s`), `max_retries: 0` | Fallback |
| `bge-m3` | `http://bge-m3-embed:8080` | `bge-m3` | `60s`, `max_retries: 0` | Embedding CPU sidecar (`cpus: "2.0"`) |

Regole di routing CEL (`governance.routing_rules`):
- `route-chat-models` (priorità 1): `big-chat`, `chat`, `big-alt`, `vision`, `vision-light` → `mac-strata/qwen3.8-flash-next-q2_0`, fallback `lxc-strata/qwen3.6-35b-a3b-ud-q4_k_xl`.
- `route-embed` (priorità 2): `embed` → `bge-m3/bge-m3`.

---

## 3. MCP Gateway Mode-Aware (`FULL` / `ECO` / `OFF`)

`scripts/infrastructure/sync_bifrost_mcp_mode.py --mode {full|eco|off}` è invocato automaticamente da `lab_mode_full.sh`, `lab_mode_eco.sh` e `lab_mode_off.sh`:
- **`full`**: H24 (`opnsense`, `kef`, `github`, `meross`, `tuya`, `gemini_deepsearch`, `google_contacts`) + TrueNAS (`truenas`, `arrstack`) + K8s (`kubernetes`, `talos`, `ragflow`).
- **`eco`**: H24 + TrueNAS ON; K8s OFF.
- **`off`**: solo H24 ON; TrueNAS + K8s OFF.

Nota: i nomi client in Bifrost non ammettono trattini (`gemini_deepsearch`, `google_contacts`), e `kubernetes` usa `max_protocol_version: "2025-06-18"`.
