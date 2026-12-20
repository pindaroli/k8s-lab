---
title: "Bifrost H24 su mcp-host + MCP Gateway Mode-Aware (FULL / ECO / OFF)"
date: "2026-12-19"
status: archived
certified_for_ai: false
tags:
  - "#plan"
  - "#bifrost"
  - "#mcp"
  - "#pve-fw"
  - "#hermes"
  - "#orbstack"
  - "#truenas"
  - "#power"
provenance:
  - "docker/mcp/docker-compose.yaml"
  - "docker/mcp/dynamic.yaml"
  - "docker/truenas/docker-compose.yaml"
  - "docker/truenas/bifrost/config.json"
  - "docker/orbstack/docker-compose.yaml"
  - "scripts/network/switch_failover_dns.py"
  - "wiki/entities/Bifrost.md"
  - "wiki/entities/MCP_Platform.md"
  - "wiki/entities/PVE_FW.md"
  - "wiki/workflows/Power_Sequence.md"
---

# Piano Architetturale: Bifrost H24 + MCP Gateway Mode-Aware (`FULL` / `ECO` / `OFF`)

## 1. Decisioni Architetturali Confermate (`/grill-me`)

| Area | Decisione | Motivazione |
| :--- | :--- | :--- |
| **Client MCP** | Solo agenti autonomi (`Hermes` / futuri `n8n`) su Bifrost `/mcp`; **`Antigravity` resta diretto su `mcp-traefik :8100`** | Zero SPOF sul piano di gestione/recovery dell'IDE, nessuna rottura delle skill locali, massimo beneficio sui modelli locali Strata usati da Hermes. |
| **Collocazione H24** | Spostare **`bifrost` + `bge-m3-embed`** (`cpus: "2.0"`) H24 su `pve-fw` → `VM 101 mcp-host` (`10.10.20.10`) | Elimina completamente `bifrost` e `bge-m3-embed` da TrueNAS e dal failover OrbStack (`OFF`); DNS statico permanente `bifrost.pindaroli.org` → `10.10.20.10`; zero hop di rete verso i 14 MCP su `mcp-network`. |
| **Visibilità `FULL`/`ECO`/`OFF`** | **Filtraggio dinamico mode-aware** guidato dagli script `lab_mode_{full,eco,off}.sh` via API Bifrost (`PUT /api/mcp/client/{id}`) | Hermes usa un unico endpoint fisso (`http://10.10.20.10:4000/mcp`) e vede automaticamente solo i server MCP il cui backend è acceso in quella modalità. |
| **Context Window** | **Step 1**: MCP standard + filtraggio mode-aware; **Step 2 (opzionale)**: test *Code Mode* in `FULL` sui server più verbosi | Massima compatibilità immediata con il tool-calling nativo di `qwen3.8-flash-next` / `qwen3.6-35b`, ottimizzando solo dove serve davvero. |

> [!WARNING]
> **Budget RAM su `pve-fw` (16 GB totali) & Interazione con [[antigravity-headless-pve-fw-lxc]]**:
> Dal check live del 2026-12-19, `VM 101` (`mcp-host`) ha attualmente **3 GB di RAM** (`2.9 GiB` visibili, `1.7 GiB` usati dai 14 MCP, `1.3 GiB` disponibili) e **41 GB liberi su 50 GB** di disco.
> - Se si mantiene in piano anche `LXC 102` (`antigravity`, 4 GB RAM in [[antigravity-headless-pve-fw-lxc]]), il budget su `pve-fw` è: Host PVE (`~0.7 GB`) + `VM 100 OPNsense` (`6 GB`) + `LXC 102` (`4 GB`) + `VM 101` (`4.5–5 GB`) = **`15.2–15.7 GB`** (mentre `6 GB` su `VM 101` sforerebbe i 16 GB con `LXC 102` attivo).
> - **Scelta consigliata in Fase 0**: impostare `VM 101` a **`5 GB` (`5120 MB`)** se si vuole coesistenza con `LXC 102` (4 GB), oppure **`6 GB` (`6144 MB`)** se `LXC 102` usa 3 GB o non viene attivato.

---

## 2. Architettura Target (`FULL` / `ECO` / `OFF`)

```mermaid
flowchart TD
    subgraph Clients["Client"]
        AG["Antigravity (Mac Studio)"]
        HERMES_TN["Hermes Agent (TrueNAS - FULL/ECO)"]
        HERMES_ORB["Hermes Agent (OrbStack - solo OFF)"]
        RAG["RAGFlow (K8s - solo FULL)"]
    end

    subgraph PVE_FW["pve-fw (H24 - 192.168.100.2)"]
        subgraph VM101["VM 101: mcp-host (10.10.20.10 - 5/6 GB RAM - H24)"]
            TR["mcp-traefik\n:8100 (MCP diretti)\n:443 (mcp/executor/bifrost HTTPS)"]
            BIF["Bifrost v2.9.2 (:4000)\n/v1 (LLM + Embed)\n/mcp (MCP Gateway Mode-Aware)"]
            BGE["bge-m3-embed (CPU, cpus: 2.0)\n:8080 interno"]
            MCPS["14 Server MCP + homelab-executor\n(rete interna mcp-network)"]
        end
    end

    subgraph Strata["Strata LLM Fleet"]
        MAC["Mac Studio (:8080, Order 1)"]
        LXC["lxc-strata PVE3 (:8080, Fallback)"]
    end

    AG -->|"Diretto :8100 (Zero SPOF)"| TR --> MCPS
    HERMES_TN & HERMES_ORB -->|"/v1 + /mcp"| BIF
    RAG -->|"/v1/embeddings + /v1/chat"| BIF
    BIF -->|"mcp-network (latenza zero)"| MCPS
    BIF --> BGE
    BIF --> MAC & LXC
    TR --> BIF
```

---

## 3. Matrice MCP Mode-Aware in Bifrost (`FULL` / `ECO` / `OFF`)

| Server MCP su `mcp-network` | Backend Dipendente | `FULL` | `ECO` | `OFF` |
| :--- | :--- | :---: | :---: | :---: |
| `opnsense` | `VM 100 OPNsense` (H24) | ON | ON | ON |
| `kef` | Casse KEF LAN (H24) | ON | ON | ON |
| `github` | GitHub Cloud API (H24) | ON | ON | ON |
| `meross` | Meross Cloud IoT (H24) | ON | ON | ON |
| `tuya` | Tuya Cloud IoT (H24) | ON | ON | ON |
| `gemini-deepsearch` | Google Gemini API (H24) | ON | ON | ON |
| `google-contacts` | Google API (H24) | ON | ON | ON |
| `truenas` | TrueNAS SCALE (`10.10.20.50`) | ON | ON | **OFF** |
| `arrstack` | TrueNAS + K8s Servarr | ON | ON | **OFF** |
| `kubernetes` | Talos K8s VIP (`10.10.20.55`) | ON | **OFF** | **OFF** |
| `talos` | Talos CP (`10.10.20.141`) | ON | **OFF** | **OFF** |
| `ragflow` | RAGFlow K8s | ON | **OFF** | **OFF** |

*(Nota: `homelab-executor` non è un server MCP ma un executor SSH/HTTP; resta invariato su `mcp-traefik`.)*

---

## 4. Fasi Operative (Zero-Downtime & Rollback Istantaneo)

### Fase 0 — Adeguamento Risorse `VM 101` (`mcp-host`) su `pve-fw`
1. Aumentare la RAM di `VM 101` su `pve-fw` da `3072 MB` a **`5120 MB`** (o `6144 MB` in base al budget condiviso con `LXC 102`) tramite `qm set 101 --memory <MB>` + reboot controllato della sola `VM 101` (<30s, nessun impatto su `VM 100 OPNsense`).
2. Verificare via SSH `free -h` e stato healthy di tutti i container MCP esistenti.
3. Preparare su `mcp-host` le directory `/opt/mcp-fleet/bge-m3-models/` (copia di `bge-m3-Q8_0.gguf` da TrueNAS/Mac) e `/opt/mcp-fleet/bifrost/`.

### Fase 1 — Deploy Parallelo `bifrost` + `bge-m3-embed` su `mcp-host`
*(Il vecchio Bifrost su TrueNAS rimane acceso e invariato fino alla Fase 3).*
1. Aggiungere in `docker/mcp/docker-compose.yaml`:
   - Servizio **`bge-m3-embed`** (`llama.cpp:server`, `cpus: "2.0"`, `mem_limit: 1200m`, solo rete interna `mcp-network`, nessuna porta host).
   - Servizio **`bifrost`** (`maximhq/bifrost:latest`, porta host `4000:4000`, `mem_limit: 512m`, `tmpfs: /app/logs:size=64m`, rete `mcp-network`, segreti da `.env` proiettato via SOPS).
2. Creare la configurazione SSoT `docker/mcp/bifrost/config.json` con:
   - Provider LLM & Embedding identici a oggi (`mac-strata`, `lxc-strata`, `bge-m3` su `http://bge-m3-embed:8080`) e regole CEL `route-chat-models` / `route-embed`.
   - Blocco `mcp.client_configs` con i server MCP raggiungibili direttamente via `http://mcp-traefik:8100/<prefix>/mcp` (o container interni su `mcp-network`).
3. Aggiungere il router HTTPS `bifrost-https` (`Host(bifrost.pindaroli.org) || Host(bifrost-internal.pindaroli.org)`) in `docker/mcp/dynamic.yaml` verso `http://bifrost:4000`.
4. **Verifica tecnica obbligatoria prima del cutover**:
   - Test `GET http://10.10.20.10:4000/health`, `POST /v1/embeddings` (`model: embed`), `POST /v1/chat/completions` (`model: chat`).
   - Test handshake Streamable HTTP su `http://10.10.20.10:4000/mcp` (`tools/list`).
   - Verifica del comportamento di `PUT /api/mcp/client/{id}` (`{"disabled": true/false}`) rispetto a `"source_of_truth"` in `config.json` (se `source_of_truth: "config.json"` blocca le mutazioni API a runtime, passare al modello `config_store` SQLite con bootstrap iniziale da `config.json`).

### Fase 2 — Automazione Mode-Aware per `lab_mode_{full,eco,off}.sh`
1. Creare lo script idempotente `scripts/infrastructure/sync_bifrost_mcp_mode.py --mode {full|eco|off}`:
   - Carica `BIFROST_UI_USERNAME` e `BIFROST_UI_PASSWORD` da `secrets-sops/bifrost-secrets.enc.yaml` tramite `sops` (zero segreti in chiaro).
   - Interroga `GET http://10.10.20.10:4000/api/mcp/clients`, confronta lo stato `disabled` attuale con la matrice della modalità target e invoca `PUT /api/mcp/client/{id}` solo sui client che differiscono.
2. Integrare `sync_bifrost_mcp_mode.py` negli entrypoint `lab_mode_full.sh`, `lab_mode_eco.sh` e `lab_mode_off.sh`.
3. **Verifica**: eseguire dry-run e switch reale `full → eco → off → full`, verificando che `tools/list` su `http://10.10.20.10:4000/mcp` rifletta esattamente la matrice.

### Fase 3 — Cutover DNS, Hermes Agent e Client
1. **OPNsense Unbound DNS**: impostare `bifrost.pindaroli.org` e `bifrost-internal.pindaroli.org` come record statici permanenti verso `10.10.20.10`; rimuovere il residuo `litellm` da `scripts/network/switch_failover_dns.py`.
2. **Hermes Agent** (sia in `docker/truenas/docker-compose.yaml` che in `docker/orbstack/docker-compose.yaml`):
   - Aggiornare `OPENAI_API_BASE` da `http://bifrost:4000/v1` a `http://10.10.20.10:4000/v1` e rimuovere `depends_on: bifrost`.
   - Collegare il client MCP di Hermes a `http://10.10.20.10:4000/mcp` e verificare se Hermes riceve il refresh tool live al cambio modalità (`FULL ↔ ECO`) o se serve un `docker restart hermes-main` leggero al cambio modalità.
3. **Verifica end-to-end**: test chat + tool call su Hermes, test embeddings su `llmwiki` e RAGFlow (in `FULL`), verifica `Antigravity` invariato su `:8100`.

### Fase 4 — Cleanup TrueNAS / OrbStack & Consolidamento SSoT
1. Rimuovere `bifrost` e `bge-m3-embed` da `docker/truenas/docker-compose.yaml`, `docker/orbstack/docker-compose.yaml` e `docker/truenas/traefik/dynamic.yaml`.
2. Aggiornare le dashboard Homepage (`homepage/lab_mode_{full,eco,off}`) se puntavano a `10.10.20.50:4000` o `10.10.20.100:4000`.
3. Consolidare la documentazione SSoT: `wiki/entities/Bifrost.md`, `wiki/entities/PVE_FW.md`, `wiki/entities/MCP_Platform.md`, `wiki/workflows/Power_Sequence.md`, `rete.json`.
4. Eseguire validazione finale obbligatoria:
   `python3 scripts/network/validate_network.py && python3 scripts/wiki/build_wiki_context.py`

### Fase 5 (Opzionale / Post-Stabilizzazione) — Test *Code Mode*
- Dopo qualche giorno di utilizzo reale di Hermes in `FULL`, misurare i token di prompt nella dashboard di Bifrost. Se in `FULL` il numero di tool pesa ancora sui modelli Strata, abilitare selettivamente `is_code_mode_client: true` sui soli server molto verbosi (`truenas`, `arrstack`) mantenendo MCP standard sugli altri.

---

## 5. Piano di Rollback
Fino al completamento della Fase 3, il vecchio stack `bifrost + bge-m3-embed` su TrueNAS (`10.10.20.50:4000`) resta intatto: in caso di problemi è sufficiente ripristinare `OPENAI_API_BASE: http://bifrost:4000/v1` su Hermes e il record DNS di `bifrost.pindaroli.org` su `10.10.20.50` per tornare alla configurazione iniziale in meno di 1 minuto.
