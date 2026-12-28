---
name: h24-monitoring-diag
description: Playbook diagnostico metriche H24 su pve-fw CT 103 (Docker TrueNAS/mcp-host via cAdvisor + Proxmox VE via pve-exporter)
---

# Playbook Diagnostico H24 Monitoring (`CT 103` `10.10.20.12`)

## Architettura H24 (sempre attiva in `FULL`, `ECO` e `OFF`)
- **Collector**: `CT 103` (`monitoring`) su `pve-fw`, dual-homed (`10.10.20.12` VLAN 20 + `10.10.10.32` VLAN 10).
- **Metriche locali**: `vmsingle` (`127.0.0.1:8428`, retention `14d`), esposto in sola lettura via `vmauth` (`10.10.20.12:8427`) con Bearer Token proiettato in `homelab-executor` (`EXECUTOR_PROFILE=ro`).
- **Dual-Write verso K8s**: `vmagent` invia a `vmsingle` locale e in parallelo a `https://vmsingle-internal.pindaroli.org/api/v1/write` (buffer su disco in `ECO`/`OFF`).

## Sezioni del Sensore `collect_h24_metrics`
- `docker_summary`: numero container, memoria `working_set` totale e CPU rate 5m per `host` (`truenas`, `mcp-host`, label `source="docker-h24"`).
- `proxmox_summary`: conteggio `pve_up` totale, stato nodi (`pve-fw`, `pve1`, `pve2`) e guest attivi.
- `collector_health`: target scrape `up` vs `down`.

## Comportamento Atteso per Modalità Lab
- In **`ECO`**: `pve1` e `pve2` spenti (`pve_up == 0` atteso per quei nodi); `pve-fw`, `truenas` e `mcp-host` attivi.
- In **`OFF`**: `pve1`, `pve2` e `truenas` spenti (atteso); `pve-fw` e `mcp-host` attivi.
- In **`FULL`**: tutti i target `up` (`pve-fw`, `pve1`, `pve2`, `truenas`, `mcp-host`).
