---
title: "Strata LLM Fleet"
type: entity
status: active
date: "2026-12-13"
tags:
  - "#llm"
  - "#strata"
  - "#ai"
  - "#rocm"
  - "#hip"
  - "#metal"
  - "#pve3"
  - "#mac"
  - "#ansible"
provenance:
  - "rete.json"
  - "ansible/playbooks/infrastructure/configure_strata_fleet.yml"
  - "wiki/plans/ollama-to-strata-fleet-migration.md"
---

# Strata LLM Fleet

L'infrastruttura di inferenza locale dell'homelab è basata su **Strata** (`Niko1221/Strata`), in sostituzione integrale del precedente stack Ollama ([[Ollama]] dismesso), con routing centralizzato via [[Bifrost]] e sidecar dedicato CPU per gli embeddings (`bge-m3-embed`).

## 1. Censimento Nodi e Risorse

| Parametro | Mac Studio (`mac studio`, Order 1) | PVE3 CT 300 (`lxc-strata`, Order 2) |
| :--- | :--- | :--- |
| **Identificativo `rete.json`** | `mac studio` | `lxc-strata` |
| **Endpoint HTTP (Bearer SOPS)** | `http://10.10.20.100:8080/v1` | `http://10.10.20.33:8080/v1` (`lxc-strata.pindaroli.org`) |
| **Backend Calcolo** | Apple Metal (64 GB Unified Memory) | ROCm HIP nativo `gfx1150` (TheRock 7.10, Radeon 890M 54 GB UMA) |
| **Modello Attivo** | `qwen3.8-flash-next-q2_0` (128k, `--vision gpu`) | `qwen3.6-35b-a3b-ud-q4_k_xl` (64k, `--vision gpu`, MTP, 100% RAM) |
| **Storage Modelli** | SSD NVMe interno (`/Users/olindo/Strata-data/`) | NVMe locale `pve3` (`local-zfs:180`, `/mnt/strata-data`, `backup=0`) |
| **Gestione Servizio** | `launchd` (`~/Library/LaunchAgents/org.pindaroli.strata.plist`) | `systemd` (`/etc/systemd/system/strata.service`) |
| **Playbook Ansible** | `ansible/playbooks/infrastructure/configure_strata_fleet.yml` | `ansible/playbooks/infrastructure/configure_strata_fleet.yml` |
| **Suite Operativa Locale Mac** | `scripts/strata-mac/` (`go.py`, solo Darwin) | `scripts/benchmarks/` (`strata-bench-*`, `strata-tune`, `run_promptfoo_ocr`) |

## 2. Sicurezza & Orchestrazione
- **Autenticazione**: `STRATA_API_KEY` cifrata in `secrets-sops/strata-secrets.enc.yaml` e proiettata in `/etc/strata/strata.env` (CT 300) e nel plist `launchd` (Mac Studio).
- **Orchestrazione PVE3 (`lxc-steam`)**: `scripts/infrastructure/lxc-steam-hook.sh` arresta automaticamente CT 300 all'avvio di `lxc-steam` (CT 301) e lo riavvia allo stop.
- **Embeddings**: gestiti dal sidecar CPU `bge-m3-embed` (`llama.cpp:server` con `bge-m3-Q8_0.gguf`, `--pooling cls`, 1024 dimensioni) accanto a Bifrost in `docker/truenas` e `docker/orbstack`.
