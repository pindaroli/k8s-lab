---
title: "Bifrost (AI Inference Gateway & Router)"
status: active
certified_for_ai: true
last_updated: "2026-12-19"
confidence: "High"
tags:
  - "#bifrost"
  - "#strata"
  - "#hermes"
  - "#docker"
  - "#truenas"
provenance:
  - "docker/truenas/docker-compose.yaml"
  - "docker/truenas/bifrost/config.json"
  - "docker/orbstack/docker-compose.yaml"
  - "docker/truenas/traefik/dynamic.yaml"
---

# Bifrost (Go AI Gateway & Model Router)

**Bifrost** (`maximhq/bifrost:latest`, v2.9.2) è il gateway di inferenza e router LLM centralizzato del lab, in sostituzione di [[LiteLLM]] (+ `litellm-postgres`). Scritto in Go, gira con database SQLite embedded (`/app/data/config.db`, zero Postgres) su **TrueNAS SCALE** (`10.10.20.50:4000`, modalità `FULL`/`ECO`) e su **Mac OrbStack** (`127.0.0.1:4000`, modalità `OFF`).

---

## 1. Dettagli di Deployment & Architettura
- **Immagine**: `maximhq/bifrost:latest` (v2.9.2, utente `1000:0`).
- **Configurazione SSoT**: `docker/truenas/bifrost/config.json` (montata in `/app/data/config.json` su TrueNAS e `:ro` su OrbStack).
- **Persistenza**: `config_store` SQLite embedded (`/app/data/config.db`); nessun container Postgres dedicato.
- **Log & Metriche (zero-disk)**: `logs_store` SQLite su **`tmpfs` in RAM** (`/app/logs/logs.db`, `128m` su TrueNAS, `64m` su OrbStack) con `client.enable_logging: true`; nessuna scrittura su HDD/NVMe e reset automatico al riavvio.
- **Rete Interna Docker**: su `ai-net` (TrueNAS) e `ai-network` (OrbStack) raggiungibile direttamente come `http://bifrost:4000/v1` (nessun alias `litellm` residuo).
- **Segreti SOPS**: `secrets-sops/bifrost-secrets.enc.yaml` (`BIFROST_UI_USERNAME`, `BIFROST_UI_PASSWORD`).
- **Esposizione & Auth**:
  - Healthcheck nativo: `GET /health` → `{"components":{"db_pings":"ok"},"status":"ok"}`.
  - Web UI Admin: `http://10.10.20.50:4000/` protetta da `governance.auth_config` (`env.BIFROST_UI_USERNAME` / `env.BIFROST_UI_PASSWORD`).
  - API inferenza `/v1/*`: aperte in LAN (`enforce_auth_on_inference: false`).
  - Traefik TrueNAS (`bifrost-https` → `bifrost-svc`): `bifrost.pindaroli.org` e `bifrost-internal.pindaroli.org`.

---

## 2. Provider & Routing CEL

| Provider | Base URL (senza `/v1`) | Modello | Timeout / Retry | Ruolo |
| :--- | :--- | :--- | :--- | :--- |
| `mac-strata` | `http://olindo-macstudio.pindaroli.org:8080` | `qwen3.8-flash-next-q2_0` | `300s` (stream idle `180s`), `max_retries: 0` | Primario (Order 1) |
| `lxc-strata` | `http://lxc-strata.pindaroli.org:8080` | `qwen3.6-35b-a3b-ud-q4_k_xl` | `300s` (stream idle `180s`), `max_retries: 0` | Fallback |
| `bge-m3` | `http://bge-m3-embed:8080` | `bge-m3` | `60s`, `max_retries: 0` | Embedding CPU sidecar |

Regole di routing CEL (`governance.routing_rules`):
- `route-chat-models` (priorità 1): `big-chat`, `chat`, `big-alt`, `vision`, `vision-light` → `mac-strata/qwen3.8-flash-next-q2_0`, fallback `lxc-strata/qwen3.6-35b-a3b-ud-q4_k_xl`.
- `route-embed` (priorità 2): `embed` → `bge-m3/bge-m3`.
