# Utility Scripts

This directory contains Python and Shell scripts for homelab orchestration, diagnostics, validation, and integration tasks.

## Core Scripts

| Script | Type | Description |
|---|---|---|
| **`go.py`** | Python | Interactive launcher for scripts across `scripts/`. |
| **`infrastructure/check_lab.py` / `.sh`** | Python/Bash | Global Data Center diagnostics (Proxmox, TrueNAS bare-metal ZFS, PBS, Talos, gateways/VIPs). |
| **`kubernetes/check_k8s.py` / `.sh`** | Python/Bash | Kubernetes cluster diagnostics for Talos critical namespaces. |
| **`infrastructure/test_internet.sh`** | Bash | Local routing and internet connectivity diagnostic (reads `rete.json`). |
| **`infrastructure/check_proxmox_smart.sh`** | Bash | Hardware SMART audit across Proxmox hosts (wrapper for `proxmox_smart_audit.yml`). |
| **`storage/sync_storage.py`** | Python | Connects to TrueNAS via passwordless SSH (`utils/fetch_exports.sh`), fetches `/etc/exports`, and updates `storage.json`. |
| **`network/validate_network.py`** | Python | Validates `rete.json` consistency (IPs, MACs, DNS). |
| **`wiki/build_wiki_context.py`** | Python | Compiles active wiki docs into `wiki/wiki_context.md`. |

## Subdirectories

`antigravity`, `benchmarks`, `homepage-mcp`, `infrastructure`, `kubernetes`, `llmwiki`, `mcp`, `network`, `office-mac-mcp`, `opnsense`, `ragflow`, `security`, `servarr`, `sn`, `storage`, `strata-mac`, `truenas`, `unit-test`, `utils`, `wiki`.
