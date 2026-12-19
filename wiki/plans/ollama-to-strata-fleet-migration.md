---
title: "Migrazione Integrale Infrastruttura AI Homelab da Ollama a Strata (Mac Studio, PVE3 CT 300, LiteLLM, Sidecar bge-m3 & Suite Benchmarking Mac)"
date: "2026-12-13"
status: "completed"
tags:
  - "#plan"
  - "#strata"
  - "#ollama"
  - "#litellm"
  - "#hermes"
  - "#ragflow"
  - "#pve3"
  - "#mac"
  - "#rocm"
  - "#metal"
  - "#benchmarking"
  - "#ansible"
provenance:
  - "rete.json"
  - "storage.json"
  - "wiki/entities/Ollama.md"
  - "wiki/entities/LiteLLM.md"
  - "ansible/playbooks/infrastructure/configure_ollama_fleet.yml"
  - "docker/truenas/litellm/config.yaml"
  - "docker/orbstack/docker-compose.yaml"
  - "scripts/go.py"
  - "scripts/mcp_tools.yaml"
  - "scripts/infrastructure/lxc-steam-hook.sh"
  - "scripts/benchmarks/run_guidellm_benchmark.sh"
  - "scripts/benchmarks/run_promptfoo_ocr.sh"
---

# Piano Operativo: Migrazione Integrale da Ollama a Strata

## 1. Obiettivo & Decisioni Architetturali Consolidate

Migrare completamente l'intera catena di inferenza locale dell'homelab da **Ollama** a **Strata** (`Niko1221/Strata`, versione baseline `0.2.29`), dismettendo definitivamente Ollama e `ollama-mcp`, introducendo un sidecar leggero dedicato agli embeddings (`bge-m3`), e ristrutturando sia le procedure operative sia la suite di benchmarking in `scripts/go.py` (esclusivamente locali su macOS).

### Decisioni Vincolanti (consolidate in `/grill-me`)

| # | Area | Decisione Approvata |
| :--- | :--- | :--- |
| **1** | **Embeddings & Dismissione Ollama** | **Dismissione totale di Ollama** + sidecar leggero dedicato `llama-server --embedding` (`BAAI/bge-m3` Q8_0, ~635 MB RAM, 1024 dim identiche a `bge-m3:latest`). |
| **2** | **Serving API & Procedure Mac** | `strata serve` gestito da **`launchd`** (Mac Studio) e **`systemd`** (PVE3 CT 300) via Ansible + `rete.json`, con `run-defaults.json` e API Key SOPS. Suite locale Mac `scripts/strata-mac/` in `go.py` (**esclusa da `homelab-executor` / `mcp_tools.yaml`**). |
| **3** | **Container PVE3 CT 300** | **Backup PBS di CT 300 → Ricreazione pulita da zero come `lxc-strata`** (stesso `VMID=300`, stesso IP `10.10.20.33`, OS Ubuntu 24.04 vergine per ROCm/HIP su Radeon 890M `gfx1150`, preservando `lxc-steam-hook.sh`). |
| **4** | **Modelli & Engine (Architettura A)** | **Mac Studio (`10.10.20.100`, Order 1)**: `Qwen3.8-Flash-Next Q2_0` *(già installato, 125B MoE, Metal, `--vision gpu`, 128k, `idle_unload_s: 900` + `lazy_load: true`)*.<br>**PVE3 CT 300 (`10.10.20.33`, Order 2)**: `Qwen4-35B-A3B UD-Q4_K_XL` (36.2 GB, 100% in RAM senza spill su NFS 10 GbE, HIP/ROCm, `--vision gpu`, `--drafting mtp`, sempre residente).<br>Alias LiteLLM (`big-chat`, `chat`, `vision`, `big-alt`, `vision-light`) mappati in modo retrocompatibile via `openai/`. |
| **5** | **Collocazione Sidecar `bge-m3`** | Container Docker `llama-server --embedding` su CPU accanto a LiteLLM in **`docker/truenas`** (`FULL`/`ECO`) e **`docker/orbstack`** (`OFF`). Zero contesa GPU/VRAM con Strata. |
| **6** | **Server MCP `ollama-mcp`** | **Dismissione completa di `ollama-mcp`** (da `docker/mcp`, `docker/orbstack`, `mcp-gateway-values.yaml`, `.github/workflows/docker-ollama-mcp.yml`, `~/.gemini/antigravity/mcp_config.json`). Nessun sostituto MCP. |
| **7** | **Ordine di Rollout (Gate-Driven)** | **Prima Gate #1 ROCm/HIP su PVE3 CT 300**, poi cutover unificato di Mac Studio, LiteLLM, sidecar `bge-m3`, client e dismissione Ollama. |
| **8** | **Strumenti di Benchmarking** | **Solo `strata bench/tune/compare` + `Promptfoo OCR`** (dismissione di `GuideLLM` / `run_guidellm_benchmark.sh`). |
| **9** | **Suite Benchmark Locale Mac** | 4 script in `scripts/benchmarks/` (solo local Mac con guard `Darwin`, rimossi da `scripts/mcp_tools.yaml`): `strata-bench-run.sh`, `strata-bench-compare.sh`, `strata-tune.sh`, `run_promptfoo_ocr.sh` (aggiornato a Strata Vision + LiteLLM). Target Mac locale o CT 300 via SSH con raccolta report centralizzata in `reports/`. |
| **10** | **Documentazione Co-locata** | Documentazione di dettaglio sui 4 tool conservata accanto al codice (`scripts/benchmarks/docs/*.md` + `scripts/benchmarks/README.md`) e richiamabile direttamente tramite flag `--doc` (e voce di menu interattivo) da ogni script. |

---

## 2. Architettura Target

```mermaid
flowchart TD
    subgraph Clients["Client & Automazioni Homelab"]
        HERMES["Hermes Agent\n(TrueNAS / OrbStack)"]
        RAG["RAGFlow\n(ragflow-internal.pindaroli.org)"]
        WIKI["llmwiki MCP\n(scripts/llmwiki/launcher.py)"]
        GO_MAC["Mac Operator CLI (go.py - solo Darwin)\nscripts/strata-mac/ & scripts/benchmarks/"]
    end

    subgraph Gateway["Inference Gateway & Embeddings (TrueNAS FULL/ECO + OrbStack OFF)"]
        LITE["LiteLLM Proxy (:4000)\nAlias: big-chat, chat, vision, big-alt, vision-light, embed"]
        BGE["bge-m3-embed (:8080 interno)\nllama-server --embedding (CPU, bge-m3-q8_0, ~635 MB)"]
    end

    subgraph Inference["Flotta Inferenza Strata (API OpenAI /v1 + Anthropic /v1/messages)"]
        MAC["Mac Studio M2 Ultra (10.10.20.100:8080 - Order 1)\nlaunchd -> strata serve (Metal 64 GB)\nQwen3.8-Flash-Next Q2_0 + Vision GPU\nidle_unload_s=900, lazy_load=true"]
        PVE3["PVE3 CT 300: lxc-strata (10.10.20.33:8080 - Order 2)\nsystemd -> strata serve (ROCm/HIP 54 GB UMA)\nQwen4-35B-A3B UD-Q4_K_XL (100% RAM) + Vision GPU + MTP\nOrchestrato da lxc-steam-hook.sh"]
    end

    HERMES -->|"http://litellm:4000/v1"| LITE
    WIKI -->|"http://10.10.20.50:4000/v1"| LITE
    RAG -->|"Chat + Embeddings OpenAI-compat"| LITE
    LITE -->|"Order 1 (Bearer SOPS)"| MAC
    LITE -->|"Order 2 Failover (Bearer SOPS)"| PVE3
    LITE -->|"embed -> /v1/embeddings"| BGE
    GO_MAC -.->|"launchctl / strata monitor / bench"| MAC
    GO_MAC -.->|"SSH strata bench / tune / monitor"| PVE3
```

---

## 3. Fasi Operative & Gate di Verifica (Test-Driven)

> [!IMPORTANT]
> Ogni fase rispetta il **Protocollo Test-Driven** (`GEMINI.md` / `wiki/SCHEMA.md#12`): nessuna fase successiva può iniziare se i test di verifica reali della fase corrente non hanno avuto esito positivo al 100%.

### Fase 0 — Prerequisiti, Segreti SOPS & Backup PBS di CT 300
1. **Segreto API Key Strata in SOPS**:
   - Generare una chiave dedicata `STRATA_API_KEY` (es. `sk-strata-...`) e cifrarla in `secrets-sops/strata-secrets.enc.yaml` (e renderla disponibile in `secrets-sops/litellm-secrets.enc.yaml` / `.env` TrueNAS & OrbStack).
2. **Backup PBS completo di CT 300 (`lxc-ollama`)**:
   - Eseguire backup su `pbs-truenas` di CT 300 su `pve3` (`10.10.10.31`) e salvare copia locale di `/etc/pve/lxc/300.conf` (passthrough `/dev/dri`, `/dev/kfd`, cgroup2, pinning 20 vCPU `0-19`, 54 GB RAM, mount NFS, `hookscript`).
3. **DNS OPNsense (co-esistenza temporanea)**:
   - Aggiungere Host Override `lxc-strata.pindaroli.org -> 10.10.20.33` su OPNsense Unbound mantenendo temporaneamente `lxc-ollama.pindaroli.org` fino alla Fase 7.
4. **Test di verifica Fase 0**:
   - Verifica presenza backup valido su `pbs-truenas` per CT 300.
   - Verifica `dig +short lxc-strata.pindaroli.org` -> `10.10.20.33`.
   - Verifica decifratura `sops -d secrets-sops/strata-secrets.enc.yaml`.

---

### Fase 1 (GATE #1 BLOCCHIANTE) — Ricreazione Pulita PVE3 CT 300 (`lxc-strata`) & Validazione ROCm/HIP (`gfx1150`)
1. **Ricreazione CT 300 pulito su PVE3**:
   - Arrestare e rimuovere l'istanza vecchia di CT 300 (dopo verifica backup PBS).
   - Creare nuovo CT 300 da template **Ubuntu 24.04 LTS** vergine con hostname `lxc-strata`, IP statico `10.10.20.33/24` su `vmbr20`, 20 vCPU pinned `0-19`, 54 GB RAM, passthrough `/dev/dri` + `/dev/kfd` (dal backup `300.conf`), mount NFS `stripe/ollama` (o nuovo dataset `stripe/strata` / sottocartella dedicata) e chiave SSH passwordless (`ssh -o BatchMode=yes root@10.10.20.33`).
2. **Installazione Strata & Stack AMD HIP/ROCm su CT 300**:
   - Installare Strata CLI (`install.sh` da `Niko1221/Strata` releases) e verificare `strata components backends` (`hip` presente).
   - Validare il rilevamento GPU **Radeon 890M (`gfx1150`)** con ROCm 7.x / toolchain "TheRock" (verificando eventuale `HSA_OVERRIDE_GFX_VERSION` secondo `docs/AMD_HIP.md` e `docs/STRIX_HALO.md`).
3. **Download e avvio di prova `Qwen4-35B-A3B UD-Q4_K_XL`**:
   - Eseguire `strata launch --plan --family qwen4-35b-a3b --model UD-Q4_K_XL --context 64k --kv int8 --vision gpu --drafting mtp --parallel 1 --access lan --port 8080 --no-tui`.
   - Scaricare il modello sul mount NFS (`--data-dir /mnt/strata-data`) e avviare un test reale.
4. **GATE DI VERIFICA #1 (Obbligatorio prima di procedere)**:
   - Conferma dai log engine che il backend attivo è **`hip`** (GPU Radeon 890M, **0% CPU-only fallback**) e che il modello risiede **100% in RAM/UMA senza spill NFS**.
   - Smoke test HTTP `/v1/status`, `/v1/chat/completions` (testo) e `/v1/chat/completions` (immagine Vision) con misura tok/s.
   - **Stop condition**: se `hip` su `gfx1150` fallisce, ci si ferma qui per troubleshooting ROCm/TheRock prima di toccare Mac Studio o LiteLLM.

---

### Fase 2 — Configurazione Dichiarativa Flotta Strata (`rete.json`, Ansible `configure_strata_fleet.yml`, `launchd` & `systemd`)
1. **Aggiornamento SSoT `rete.json`**:
   - Aggiungere/sostituire i blocchi `services` `id: "strata"` su `mac studio` (`10.10.20.100:8080`) e `lxc-strata` (`10.10.20.33:8080`) con parametri dichiarativi (profilo, porta, host, `parallel`, `shutdown_timeout`, `run_defaults`).
2. **Configurazione `~/.config/strata/run-defaults.json`**:
   - **Mac Studio**: `idle_unload_s: 900`, `lazy_load: true`, `reasoning_budget_tokens` limitato (prevenzione loop thinking Hermes), `undeclared_tool_calls: "call"`.
   - **PVE3 CT 300**: `idle_unload_s: 0` (sempre residente), `reasoning_budget_tokens`, `undeclared_tool_calls: "call"`.
3. **Playbook Ansible `ansible/playbooks/infrastructure/configure_strata_fleet.yml`**:
   - Mantiene il task di persistenza kernel EFI/GTT su PVE3 (`amdgpu.gttsize=55296`, `ttm.pages_limit=14155776`).
   - Genera e applica `/etc/systemd/system/strata.service` su `lxc-strata` (`strata serve --profile <prod> --host 0.0.0.0 --port 8080 --shutdown-timeout 30`).
   - Genera e applica `~/Library/LaunchAgents/org.pindaroli.strata.plist` su Mac Studio (`strata serve --profile launch-q2_0-128k --host 0.0.0.0 --port 8080 --shutdown-timeout 30`).
   - Configura le connessioni client `strata connection create` (`mac-strata`, `pve3-strata`) per `strata monitor`.
4. **Test di verifica Fase 2**:
   - Esecuzione idempotente (2° run Ansible `changed=0`).
   - Health check `curl -H "Authorization: Bearer $STRATA_API_KEY" http://10.10.20.100:8080/v1/status` e `http://10.10.20.33:8080/v1/status` → `200 OK`.
   - Test `strata monitor` dal Mac verso entrambi gli endpoint salvati.

---

### Fase 3 — Suite Operativa Locale Mac in `scripts/strata-mac/` (`go.py`, Esclusa da `homelab-executor`)
Creare la directory `scripts/strata-mac/` (auto-scoperta da `scripts/go.py`, **esclusa da `scripts/mcp_tools.yaml`**), con guard `[[ "$(uname -s)" == "Darwin" ]]` e path esplicito `$HOME/.local/bin/strata`:
1. `strata-mac-status.sh`: stato `launchd` Mac, `/v1/status` Mac + CT 300, modello/profilo attivo, stato routing LiteLLM.
2. `strata-mac-pause-for-gui.sh`: `launchctl bootout` servizio Mac per liberare porta/Unified Memory, check preventiva raggiungibilità CT 300 (avviso se in `lab_mode_off`), opzione avvio `Stratat.app`.
3. `strata-mac-resume.sh`: verifica assenza processi Strata/GUI su porta `:8080`, `launchctl bootstrap`, attesa `/v1/status` ready + 1-token smoke test.
4. `strata-mac-switch-profile.sh`: elenco `strata profile list`, selezione profilo attivo, restart `launchd` + verifica readiness.
5. `strata-mac-monitor.sh`: launcher interattivo `strata monitor` verso Mac (`127.0.0.1`) o CT 300 (`10.10.20.33`).
6. `strata-mac-logs.sh`: tail log `launchd` + engine log del profilo attivo.

- **Test di verifica Fase 3**: esecuzione reale tramite `python3 scripts/go.py` del ciclo `status` → `pause-for-gui` → verifica failover su CT 300 → `resume` → `status`.

---

### Fase 4 — Sidecar Embeddings `bge-m3` & Migrazione LiteLLM (`docker/truenas` + `docker/orbstack`)
1. **Sidecar `bge-m3-embed` (Docker CPU)**:
   - Aggiungere servizio `bge-m3-embed` (`ghcr.io/ggml-org/llama.cpp:server` pinnato a tag immutabile, `--embedding --pooling cls/mean` conforme a `BAAI/bge-m3`, modello `bge-m3-q8_0.gguf`, CPU-only, porta interna `:8080`, memoria ~700 MB) in:
     - `docker/truenas/docker-compose.yaml` (con volume persistente su `/mnt/stripe/truenas-docker/bge-m3-models`)
     - `docker/orbstack/docker-compose.yaml` (con cache locale su Mac per `lab_mode_off`).
2. **Aggiornamento `docker/truenas/litellm/config.yaml`** (condiviso tra TrueNAS e OrbStack):
   - Sostituire tutti i provider `ollama_chat/` con `openai/<model_id>` puntando a:
     - **Order 1**: `http://olindo-macstudio.pindaroli.org:8080/v1` (`api_key: os.environ/STRATA_API_KEY`)
     - **Order 2**: `http://lxc-strata.pindaroli.org:8080/v1` (`api_key: os.environ/STRATA_API_KEY`)
   - Mappare gli alias retrocompatibili `big-chat` (alias `chat`), `big-alt`, `vision`, `vision-light` sui due nodi Strata.
   - Mappare l'alias `embed` su `openai/bge-m3` → `http://bge-m3-embed:8080/v1`.
3. **Test di verifica Fase 4**:
   - `POST http://10.10.20.50:4000/v1/chat/completions` (`model: big-chat` e `model: vision` con immagine base64) → `200 OK`.
   - `POST http://10.10.20.50:4000/v1/embeddings` (`model: embed`) → verifica vettore a **1024 dimensioni**.
   - **Test failover**: esecuzione `strata-mac-pause-for-gui.sh` → verifica che LiteLLM devii istantaneamente su `lxc-strata` (Order 2) senza errori; poi `strata-mac-resume.sh` → verifica ritorno su Order 1 dopo cooldown 30s.

---

### Fase 5 — Verifica E2E della Catena Applicativa Dipendente
1. **Hermes Agent** (TrueNAS + OrbStack):
   - Test chat interattiva, streaming, invocazione tool MCP e verifica assenza timeout da thinking (`reasoning_budget_tokens`).
2. **RAGFlow** (`ragflow-internal.pindaroli.org`):
   - Riconfigurare il provider su **OpenAI-API-Compatible** puntando a LiteLLM (`embed` per `bge-m3` e `big-chat` per chat).
   - **Test critico**: eseguire query di retrieval via `ragflow-mcp` sui 3 dataset esistenti (`opnsense`, `truenas`, `k8s-lab`) verificando pertinenza e compatibilità vettoriale senza re-indicizzare, + 1 test ingestion di documento di prova.
3. **`llmwiki`** (`scripts/llmwiki/launcher.py`):
   - Verificare variabili `LLM_BASE_URL` / `LLM_API_KEY` e testare `kb_ask` / `kb_search`.
4. **Orchestrazione PVE3 / Steam / Homepage**:
   - Aggiornare commenti/log di `scripts/infrastructure/lxc-steam-hook.sh` (da "Ollama" a "Strata", mantenendo `VMID=300`) e testi in `homepage/*/custom.js` (seguendo skill `homepage-manager`).
   - **Test ciclo completo Steam**: avvio `lxc-steam` (CT 301) → verifica shutdown pulito di CT 300 `strata.service` (`--shutdown-timeout 30`) → arresto `lxc-steam` → verifica ripartenza automatica CT 300 + `/v1/status` `200 OK`.

---

### Fase 6 — Revisione Suite Benchmarking Locale Mac (`scripts/benchmarks/`, Solo Darwin + Documentazione `--doc`)
1. **Rimozione da `homelab-executor` remoto**:
   - Rimuovere `run_promptfoo_ocr` da `scripts/mcp_tools.yaml`.
2. **Dismissione GuideLLM**:
   - Archiviare/rimuovere `scripts/benchmarks/run_guidellm_benchmark.sh` e aggiornare lo stato di `wiki/patterns/guidellm-report-naming-pattern.md`.
3. **Creazione/aggiornamento dei 4 script locali Mac** (tutti con guard `Darwin`, path `$HOME/.local/bin/strata`, flag `--doc` + voce menu interattivo):
   - `scripts/benchmarks/strata-bench-run.sh`: esegue `strata bench run --no-start` su Mac locale o via SSH su `lxc-strata` con `scp` automatico in `reports/strata-bench/report-<nodo>-<modello>-<suite>-<YYYYMMDD-HHMMSS>/` + stampa `strata bench report`.
   - `scripts/benchmarks/strata-bench-compare.sh`: selettore interattivo di 2 run in `reports/strata-bench/` → `strata bench compare`.
   - `scripts/benchmarks/strata-tune.sh`: wrapper guidato per `strata tune` (`plan`, `auto`, `apply`, `rollback`, `report`) su Mac o CT 300 via SSH, con warning esplicito e conferma prima delle azioni invasive (`auto`).
   - `scripts/benchmarks/run_promptfoo_ocr.sh`: aggiornato per discovery `strata` in `rete.json` (`:8080/v1` + Bearer Key SOPS) e LiteLLM (`:4000/v1`), usando Vision nativa Strata al posto di `llama-ocr :8081` / Ollama; mantiene `eval` e `view`.
4. **Documentazione co-locata con il codice**:
   - Creare `scripts/benchmarks/README.md` (indice) e 4 schede dettagliate in `scripts/benchmarks/docs/`:
     - `strata-bench-run.md`
     - `strata-bench-compare.md`
     - `strata-tune.md`
     - `run_promptfoo_ocr.md`
   - Ogni scheda documenta: scopo, prerequisiti, esempi CLI e wizard `go.py`, impatto dettagliato sull'ambiente normale (produzione/GPU/riavvii), formato output e troubleshooting.
5. **Test di verifica Fase 6**:
   - Test `--doc` su tutti e 4 gli script.
   - Esecuzione reale: `strata-bench-run.sh` (`serving-smoke`) su Mac e su CT 300 → `strata-bench-compare.sh` tra i 2 run → `strata-tune.sh plan` (sola lettura) → `run_promptfoo_ocr.sh eval` su `fattura_test.png`.

---

### Fase 7 — Dismissione Definitiva Ollama, `ollama-mcp`, Pulizia SSoT & Wiki
1. **Dismissione Ollama su Mac Studio**:
   - `launchctl bootout` di `sh.brew.ollama.plist`, rimozione plist, `brew uninstall ollama` (previa conferma utente), pulizia cache modelli Ollama dopo conferma.
2. **Dismissione `ollama-mcp`**:
   - Rimozione da `docker/mcp/docker-compose.yaml`, `docker/mcp/registry-package/ollama-mcp/`, `docker/orbstack/docker-compose.yaml`, `mcp-gateway/mcp-gateway-values.yaml`, `.github/workflows/docker-ollama-mcp.yml`, `~/.gemini/antigravity/mcp_config.json`.
   - Rimozione `ansible/playbooks/infrastructure/configure_ollama_fleet.yml` (sostituito da `configure_strata_fleet.yml`) e rimozione record DNS legacy `lxc-ollama.pindaroli.org` su OPNsense.
3. **Aggiornamento SSoT & Wiki**:
   - Aggiornare `rete.json`, `storage.json`, creare `wiki/entities/Strata.md`, aggiornare `wiki/entities/LiteLLM.md`, `wiki/entities/MCP_Platform.md`, `wiki/entities/Homepage.md`, marcare `wiki/entities/Ollama.md` come dismesso.
   - Eseguire validazione obbligatoria:
     `python3 scripts/network/validate_network.py && python3 scripts/wiki/build_wiki_context.py`
4. **Test di verifica Fase 7**:
   - Zero riferimenti attivi a porta `:11434` o `ollama` nei compose/config/DNS di produzione.
   - `validate_network.py` e `build_wiki_context.py` exit code `0`.

---

## 💾 Stato di Ripristino (AI Save-State)
- **Fase Attiva**: COMPLETATO (Fasi 0–7 eseguite e validate)
- **Ultima Azione Completata**: Migrazione integrale a Strata (`mac studio` + `lxc-strata` ROCm HIP `gfx1150`), sidecar `bge-m3-embed`, LiteLLM, RAGFlow, Hermes, `llmwiki`, suite `scripts/strata-mac/` e `scripts/benchmarks/`, dismissione `ollama-mcp` e aggiornamento SSoT/Wiki.
- **Prossimo Passo Operativo**: Eventuale rimozione manuale finale di `brew uninstall ollama` e cache modelli legacy previa conferma utente.
- **Blocchi/Decisioni Pendenti**: Nessuno.
