---
title: "Monitoring Stack (VictoriaMetrics)"
last_updated: "2026-12-28"
confidence: "High"
tags:
  - "#observability"
  - "#monitoring"
  - "#grafana"
provenance:
  - "monitoring/README.md"
---

# VictoriaMetrics & Grafana

La stack di observability è basata sull'operatore di **VictoriaMetrics**, distribuito nel namespace `monitoring` (etichettato come `privileged` per il node-exporter).

## 1. Accesso (Grafana)
- **URL Esterno**: `grafana.pindaroli.org` (OAuth2 Protected).
- **URL Interno**: `grafana-internal.pindaroli.org` (No-Auth LAN).
- **Password**: Gestita dal secret Kubernetes `grafana-admin-secret`.

## 2. Scraping Strategy & Dual-Write H24
Tutti i target interni K8s sono gestiti tramite Custom Resources dell'Operatore:
- **Traefik, CNPG, Velero, Servarr**: Utilizzano `VMServiceScrape`.
- **Dual-Write H24 (`CT 103` su [[PVE_FW]])**: `vmagent` locale raccoglie H24 (`FULL`/`ECO`/`OFF`) `cAdvisor` dietro Traefik `:9180` (`truenas` `10.10.20.50` e `mcp-host` `10.10.20.10`, `ipAllowList: 10.10.20.12/32`, `source="docker-h24"`), **`node_exporter` `v1.13.1` bare-metal su TrueNAS** (`10.10.20.50:9180/node-metrics`, job `node-exporter-truenas`, `network_mode: host` + `pid: host`, bind `172.16.8.1:9100`, `--collector.zfs`, 5.010 serie incluse 2.263 `node_zfs_*`, 2×10G + OOB, `hwmon`/CPU/NVMe/DIMM ECC/`drivetemp`) e `prometheus-pve-exporter` (`pve-fw`, `pve1`, `pve2` via VLAN 10 `net1` `10.10.10.32`, token `PVEAuditor`, CA Proxmox). Scrive sia su `vmsingle` locale (`127.0.0.1:8428`, retention `14d`) esposto in sola lettura via `vmauth` (`10.10.20.12:8427`, Bearer Token, path RO estesi per `mcp-victoriametrics` + `collect_h24_metrics`) per `homelab-executor` (`EXECUTOR_PROFILE=ro`) e `victoriametrics-h24`, sia su `vmsingle-vm` K8s via `IngressRoute` Helm `extraObjects` **`https://vmsingle-internal.pindaroli.org/api/v1/write`** (DNS Unbound → `10.10.20.56`, `POST` + `ClientIP(10.10.20.12/32)`, `dedup.minScrapeInterval: "30s"`).
- **Dashboard & Alert TrueNAS (`monitoring/vm-stack-values.yaml`)**: `vm-node-exporter-full` vede automaticamente `job="node-exporter-truenas"`; aggiunta la dashboard dedicata **`TrueNAS Host & ZFS (H24)`** (ConfigMap `vm-dashboard-truenas-host`, `uid: truenas-host-h24`, 15 pannelli) e la `VMRule` **`truenas-host-alerts`** (4 regole: `TrueNASNodeExporterDown`, `TrueNASMemoryAvailableLow`, `TrueNASFilesystemSpaceHigh`, `TrueNASTemperatureHigh` con esclusione del sensore floating `nct6798` `temp3`).
- **Server MCP Read-Only (`mcp-host` `:8100`)**: due istanze ufficiali `ghcr.io/victoriametrics/mcp-victoriametrics:v1.23.0` pinnate per digest su [[MCP_Platform]]:
  - `victoriametrics-k8s` (`http://mcp.pindaroli.org:8100/vm-k8s/mcp`, 16 tool inclusi `alerts`/`rules`): interroga `vmsingle-vm` + `vmalert` via route `GET`-only su `vmsingle-internal.pindaroli.org` ristretta a `ClientIP(10.10.20.10/32)` (`FULL`, retention `30d`).
  - `victoriametrics-h24` (`http://mcp.pindaroli.org:8100/vm-h24/mcp`, 14 tool, `alerts`/`rules` disabilitati): interroga `vmauth` su `CT 103` (`10.10.20.12:8427`, H24 `FULL`/`ECO`/`OFF`, retention `14d`).

## 3. Maintenance (Helm)
Per aggiornare la stack:
```bash
helm upgrade --install victoria-monitoring vm/victoria-metrics-k8s-stack \
  --namespace monitoring --version 0.72.5 -f monitoring/vm-stack-values.yaml
```

## Relazioni
- Dashboard integrata in: [[Homepage]].
- Accesso esterno via: [[Traefik]] e [[OAuth2_Proxy]].
- Scraping nodi fornito da: [[Talos_Cluster]] (Privileged Mode).
