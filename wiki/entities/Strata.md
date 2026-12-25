---
title: "Strata LLM Fleet"
type: entity
status: active
date: "2026-12-25"
tags:
  - "#llm"
  - "#strata"
  - "#ai"
  - "#rocm"
  - "#hip"
  - "#metal"
  - "#mac"
  - "#ansible"
provenance:
  - "rete.json"
  - "ansible/playbooks/infrastructure/configure_strata_fleet.yml"
---

# Strata LLM Fleet


## 1. Censimento Nodi e Risorse

| Parametro | Mac Studio (`mac studio`, Order 1) |
| :--- | :--- |
| **Identificativo `rete.json`** | `mac studio` |
| **Endpoint HTTP (Bearer SOPS)** | `http://10.10.20.100:8080/v1` |
| **Backend Calcolo** | Apple Metal (64 GB Unified Memory) |
| **Modello Attivo** | `qwen4-35b-a3b-ud-q4_k_xl` (128k, `--vision gpu`, MTP, Strata `0.2.35` / Engine Metal `0.1.85`; fallback locale su disco: `qwen3.8-flash-next-q2_0`) |
| **Storage Modelli** | SSD NVMe interno (`/Users/olindo/Strata-data/`) |
| **Gestione Servizio** | `launchd` (`~/Library/LaunchAgents/org.pindaroli.strata.plist`) |
| **Playbook Ansible** | `ansible/playbooks/infrastructure/configure_strata_fleet.yml` |
| **Suite Operativa Locale Mac** | `scripts/strata-mac/` (`go.py`, solo Darwin) |

## 2. Sicurezza & Orchestrazione
- **Autenticazione**: `STRATA_API_KEY` cifrata in `secrets-sops/strata-secrets.enc.yaml` e proiettata nel plist `launchd` (Mac Studio).
- **Embeddings (`bge-m3` Metal, dal `2026-12-25`)**: `llama.cpp` installato e pinnato via Homebrew, eseguito come LaunchAgent `~/Library/LaunchAgents/org.pindaroli.bge-m3-embed.plist` su `0.0.0.0:8081` con `~/Strata-data/models/bge-m3-Q8_0.gguf` (`--embedding --pooling cls -c 8192 -b 8192 -ub 8192 --parallel 1 -ngl 99`, Flash Attention attiva). Unico consumatore diretto: RAGFlow (`http://olindo-macstudio.pindaroli.org:8081/v1`). Mac Studio impostato con `pmset sleep 0` (display sleep invariato a 5 min).
