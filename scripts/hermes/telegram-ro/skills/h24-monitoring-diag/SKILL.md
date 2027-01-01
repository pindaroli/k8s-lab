---
name: h24-monitoring-diag
description: Playbook diagnostico metriche H24 su talos-fw (monitoring-h24 / vmsingle-vm; Docker TrueNAS/mcp-host via cAdvisor + Proxmox VE via pve-exporter)
---

# Playbook Diagnostico H24 Monitoring (`talos-fw` `10.10.20.12`)

## Architettura H24 (sempre attiva in `FULL`, `ECO` e `OFF`)
- **Backend & Gateway**: `vmsingle-vm` (namespace `monitoring`, retention `30d`, `local-sata-bulk` su `talos-fw`), esposto in sola lettura via `vmauth-h24` (`10.10.20.12:8427` nel pod `monitoring-h24`, zero `CT 103`) con Bearer Token proiettato in `homelab-executor` (`EXECUTOR_PROFILE=ro`).
- **Scraping Unificato**: `vmagent-vm` raccoglie metriche Kubernetes/Talos, Docker H24 (`truenas`, `mcp-host`), TrueNAS host e Proxmox VE (`pve-fw`, `pve1`, `pve2`) direttamente in `vmsingle-vm`.

## Sezioni del Sensore `collect_h24_metrics`
- `docker_summary`: numero container, memoria `working_set` totale e CPU rate 5m per `host` (`truenas`, `mcp-host`, label `source="docker-h24"`).
- `proxmox_summary`: conteggio `pve_up` totale, stato nodi (`pve-fw`, `pve1`, `pve2`) e guest attivi.
- `collector_health`: target scrape `up` vs `down`.

## Comportamento Atteso per Modalità Lab
- In **`ECO`**: `pve1` e `pve2` spenti (`pve_up == 0` atteso per quei nodi); `pve-fw`, `truenas` e `mcp-host` attivi.
- In **`OFF`**: `pve1`, `pve2` e `truenas` spenti (atteso); `pve-fw` e `mcp-host` attivi.
- In **`FULL`**: tutti i target `up` (`pve-fw`, `pve1`, `pve2`, `truenas`, `mcp-host`).
