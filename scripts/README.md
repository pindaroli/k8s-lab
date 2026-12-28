# Utility Scripts

This directory contains Python and Shell scripts for homelab orchestration, diagnostics, validation, and integration tasks.

> **Governance canonica**: fare riferimento a [`wiki/patterns/script-harness-integration-pattern.md`](../wiki/patterns/script-harness-integration-pattern.md) (`id: script-harness-integration`) per lo standard dei wrapper `.sh` scoperti da `./go` (`scripts/go.py`), il catalogo dichiarativo `scripts/mcp_tools.yaml` e la separazione `homelab-executor` vs Server MCP Dedicati.

## Convenzioni Rapide

- **Launcher locale (`./go` → `scripts/go.py`)**: scopre esclusivamente script `.sh` eseguibili (`chmod +x`), legge la descrizione sintetica dalla **riga 2** (`# <descrizione>`), preserva la CWD di lancio (ogni script deve risolvere `ROOT_DIR` autonomamente) e supporta opzionalmente `# @requires: darwin|linux`. Gli script `.py` e i playbook Ansible vanno invocati tramite wrapper `.sh` (default sicuro read-only se richiedono flag operativi). Gli script *target-only* restano esclusi da `./go`.
- **Catalogo unificato (`scripts/mcp_tools.yaml`)**: Single Source of Truth dei tool di `homelab-executor` (validato contro `schemas/mcp-tools.schema.json`). I tool `python` puntano sempre allo script `.py` diretto (mai a wrapper HTTP `.sh`). I profili autonomi ristretti (es. Hermes `telegram-ro`) usano solo `homelab-executor` con profilo dedicato (`EXECUTOR_PROFILE=ro`).

## Core Scripts

| Script | Type | Description |
|---|---|---|
| **`go.py`** | Python | Interactive launcher for executable `.sh` wrappers across `scripts/`. |
| **`mcp_tools.yaml`** | YAML | Unified declarative catalog of `homelab-executor` tools (validated by `schemas/mcp-tools.schema.json`). |
| **`infrastructure/check_lab.py` / `.sh`** | Python/Bash | Global Data Center diagnostics (Proxmox, TrueNAS bare-metal ZFS, PBS, Talos, gateways/VIPs). |
| **`kubernetes/check_k8s.py` / `.sh`** | Python/Bash | Kubernetes cluster diagnostics for Talos critical namespaces. |
| **`infrastructure/test_internet.sh`** | Bash | Local routing and internet connectivity diagnostic (reads `rete.json`). |
| **`infrastructure/check_proxmox_smart.sh`** | Bash | Hardware SMART audit across Proxmox hosts (wrapper for `proxmox_smart_audit.yml`). |
| **`storage/sync_storage.py`** | Python | Connects to TrueNAS via passwordless SSH (`utils/fetch_exports.sh`), fetches `/etc/exports`, and updates `storage.json`. |
| **`network/validate_network.py`** | Python | Validates `rete.json` consistency (IPs, MACs, DNS). |
| **`wiki/build_wiki_context.py`** | Python | Compiles active wiki docs into `wiki/wiki_context.md`. |

## Subdirectories

- **`docker/`**: supporto e gestione container/stack Docker (es. `mcp-host`).
- **`hermes/`**: distribuzione GitOps del profilo `telegram-ro` (`deploy-telegram-ro.sh`), regole di dominio, skill e cron.
- **`truenas/`**: sensore diagnostico RO (`collect_truenas_diag.py`), provisioning identità dedicata (`diag-ro/`) e sonde target-only.
- Altre aree: `antigravity`, `benchmarks`, `homepage-mcp`, `infrastructure`, `kubernetes`, `llmwiki`, `mcp`, `network`, `office-mac-mcp`, `opnsense`, `pve-fw`, `ragflow`, `security`, `servarr`, `sn`, `storage`, `strata-mac`, `tdarr`, `unit-test`, `utils`, `wiki`.
