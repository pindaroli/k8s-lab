---
title: "LiteLLM (AI Inference Gateway & Router)"
status: archived
certified_for_ai: false
superseded_by: "[[Bifrost]]"
last_updated: "2026-12-19"
confidence: "High"
tags:
  - "#litellm"
  - "#strata"
  - "#hermes"
  - "#docker"
  - "#truenas"
provenance:
  - "docker/truenas/docker-compose.yaml"
  - "docker/truenas/litellm/config.yaml"
  - "docker/orbstack/docker-compose.yaml"
  - "wiki/plans/ollama-to-strata-fleet-migration.md"
---

> [!NOTE] Entità archiviata: **LiteLLM** (+ `litellm-postgres`) è stato sostituito da **[[Bifrost]]** (`maximhq/bifrost:latest`, v2.9.2) su TrueNAS e OrbStack il 2026-12-19. Le directory dati su TrueNAS sono conservate su disco per eventuale rollback.

# LiteLLM (LLM Inference Gateway & High-Availability Router)

**LiteLLM Proxy** è il gateway di inferenza e load balancer LLM centralizzato del lab. È in esecuzione come container Docker su **TrueNAS SCALE** (`10.10.20.50:4000`, modalità `FULL`/`ECO`) e su **Mac OrbStack** (`127.0.0.1:4000`, modalità `OFF`). Fornisce un'interfaccia compatibile con le OpenAI API (`/v1/chat/completions`, `/v1/models`, `/v1/embeddings`) con routing ad alta disponibilità verso i nodi **[[Strata]]** (`olindo-macstudio.pindaroli.org:8080` Order 1, `lxc-strata.pindaroli.org:8080` Order 2) e verso il sidecar CPU dedicato `bge-m3-embed` (`:8080`) per gli embeddings.

---

## 1. Dettagli di Deployment & Architettura
- **Piattaforma**: Docker su TrueNAS SCALE Bare Metal (`10.10.20.50`).
- **Stack Compose**: `servarr/truenas-docker/docker-compose.yaml` (root `/mnt/stripe/truenas-docker/`).
- **Immagine**: `ghcr.io/berriai/litellm:1.106.2` (con Prisma CLI e schema migration bundlati).
- **File Configurazione**: versionato in `servarr/truenas-docker/litellm/config.yaml` e montato `:ro` in `/app/config.yaml`.
- **Rete Interna Docker**: raggiungibile dai container locali (es. Hermes Agent) all'URL `http://litellm:4000/v1`.
- **Esposizione LAN**: `http://10.10.20.50:4000/` (Admin UI: `http://10.10.20.50:4000/ui`). Servizio esclusivamente interno, senza Ingress/Traefik.

---

## 2. Persistenza & Database Dedicato (litellm-postgres)
- **Container Database**: `postgres:16-alpine` dedicato (`container_name: litellm-postgres`), non esposto sull'host, comunicante via DNS Docker `litellm-postgres:5432`.
- **Dataset ZFS**: dataset ZFS dedicato `/mnt/stripe/truenas-docker/litellm-postgres` con `recordsize=8k`, permessi `700` e ownership `999:999` (utente Postgres).
- **Segreti (SOPS → .env)**: credenziali estratte da `secrets-sops/litellm-secrets.enc.yaml` e `litellm-db-password.enc.yaml` nel file runtime protetto `/mnt/stripe/truenas-docker/.env` (permessi `600`).
- **Virtual Key Hermes**: ricreata in modo deterministico via API (`POST /key/generate`) per l'utente `hermes-agent`.

---

## 3. Modelli & Logica di Routing (Fallback & Priorità)

Insieme standard di 5 modelli con routing prioritario (Order 1: Mac Studio Strata; Order 2: fallback automatico su `lxc-strata`):

| Alias LiteLLM | Primario (Order 1, Mac Studio) | Fallback (Order 2, `lxc-strata`) | Tipologia |
|---|---|---|---|
| `big-chat` (`chat`) | `openai/qwen3.8-flash-next-q2_0` | `openai/qwen3.6-35b-a3b-ud-q4_k_xl` | Chat / Reasoning |
| `big-alt` | `openai/qwen3.8-flash-next-q2_0` | `openai/qwen3.6-35b-a3b-ud-q4_k_xl` | Chat / Multimodale |
| `vision` | `openai/qwen3.8-flash-next-q2_0` | `openai/qwen3.6-35b-a3b-ud-q4_k_xl` | Vision GPU nativa |
| `vision-light` | `openai/qwen3.8-flash-next-q2_0` | `openai/qwen3.6-35b-a3b-ud-q4_k_xl` | Vision GPU nativa |
| `embed` | `openai/bge-m3` (`http://bge-m3-embed:8080/v1`) | – | Embedding CPU (1024 dim) |

### Strategia di Cooldown & Failover
- `routing_strategy: simple-shuffle` con `enable_pre_call_checks: true`.
- `timeout: 5`, `stream_timeout: 10`, `allowed_fails: 1`, `cooldown_time: 60`.
- Quando il Mac Studio è spento o non risponde entro il timeout, LiteLLM devia istantaneamente le chiamate su `lxc-strata` e mantiene il cooldown di 60 secondi prima di ri-testare il Mac.

---

## 4. Integrazione Hermes Agent
- Hermes Agent (`namespace: hermes`) è configurato esclusivamente con provider `litellm` puntando a `http://litellm.litellm.svc.cluster.local:4000/v1`.
- Virtual Key riproducibile pre-generata e sincronizzata automaticamente tramite Job Helm post-install/post-upgrade (`litellm-sync-hermes-key`).
- `LITELLM_API_KEY` montata tramite Secret `hermes-secrets` (crittografato in SOPS).

---

## 5. Eccezione GitOps RAGFlow
- **RAGFlow non è instradato tramite LiteLLM** per preservare l'integrità del database preesistente `rag_flow`. RAGFlow continua a interrogare direttamente `http://10.10.20.100:11434` per embedding `bge-m3:latest` e chat `gpt-4o:latest`.
