---
title: "Monitoring Stack (VictoriaMetrics)"
last_updated: "2026-12-29"
confidence: "High"
tags:
  - "#observability"
  - "#monitoring"
  - "#grafana"
  - "#victorialogs"
  - "#vector"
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
- **Server MCP Read-Only (`mcp-host` `:8100`)**: due istanze ufficiali `ghcr.io/victoriametrics/mcp-victoriametrics:v1.23.0` pinnate per digest (`mem_limit: 128m`) + **`victorialogs-k8s`** (`ghcr.io/victoriametrics/mcp-victorialogs:v1.12.0` pinnata per digest, `mem_limit: 128m`, esclusa da `telegram-ro` e `LXC 102` `:8101`) su [[MCP_Platform]]:
  - `victoriametrics-k8s` (`http://mcp.pindaroli.org:8100/vm-k8s/mcp`, 16 tool inclusi `alerts`/`rules`): interroga `vmsingle-vm` + `vmalert` via route `GET`-only su `vmsingle-internal.pindaroli.org` ristretta a `ClientIP(10.10.20.10/32)` (`FULL`, retention `30d`).
  - `victoriametrics-h24` (`http://mcp.pindaroli.org:8100/vm-h24/mcp`, 14 tool, `alerts`/`rules` disabilitati): interroga `vmauth` su `CT 103` (`10.10.20.12:8427`, H24 `FULL`/`ECO`/`OFF`, retention `14d`).
  - `victorialogs-k8s` (`http://mcp.pindaroli.org:8100/vl-k8s/mcp`, 13 tool LogSQL RO, registrato anche in Bifrost `:4000` come `victorialogs_k8s`): interroga `vlogs` su `https://vlogs-internal.pindaroli.org` (`FULL`, retention `30d`).

## 3. Centralized Logging (VictoriaLogs + Vector Hub & Spoke)
- **Backend K8s (`monitoring`, Helm-First)**: release `victoria-logs` (`vm/victoria-logs-single` `0.13.16` / `v1.57.0`, `monitoring/victoria-logs-values.yaml`, `fullnameOverride: "vlogs"`, Service `vlogs.monitoring.svc.cluster.local:9428`), schedulato fuori da `talos-cp-03`, PVC `25Gi` su `StorageClass csi-nfs-victorialogs` (`10.10.50.50:/mnt/stripe/k8s-victorialogs`, `vmbr50` MTU 9000, fuori da Snapshot/Replication Task), retention `30d` + hard cap `-retention.maxDiskSpaceUsageBytes=20GiB`.
- **Routing L7 (`vlogs-internal.pindaroli.org`, DNS Unbound → `10.10.20.56`)**: `POST /insert/*` ristretto a `10.10.20.12/32` (`CT 103`); `GET|POST|HEAD` su `/select/logsql/*`, `/select/vmui*` e `/health` aperti a `10.10.20.0/24, 10.10.90.0/24`; `/internal/*`, `/flags`, `/admin/*`, `/metrics` non esposti (`404`). Card `VictoriaLogs` esposta in `homepage/lab_mode_full`.
- **Talos K8s Shipper**: release `vector-agent` (`vector/vector` `0.64.0`, `monitoring/vector-k8s-values.yaml`, `role: Agent`, `limits.memory: 200Mi`), legge `/var/log/pods:ro` e `/var/log/containers:ro` (no `/var/lib/docker`), checkpoint persistenti in `hostPath: /var/lib/vector`, invia con header `VL-*` + gzip su `http://vlogs.monitoring.svc.cluster.local:9428/insert/jsonline`.
- **Hub & Spoke H24 (`CT 103` `10.10.20.12` / `10.10.10.32`)**: `vector.service` `v0.64.0` (`VECTOR_THREADS=1`, `MemoryMax=256M`, disk buffer `1 GB` `when_full: drop_newest`, gestione in `ansible/playbooks/infrastructure/pve_fw_monitoring_ct103.yml` tag `logs`), riceve:
  - Docker H24 via Vector v2 HTTP/gRPC plaintext `:6000/tcp` da **TrueNAS** (`truenas-vector`, buffer `memory` 50k eventi, zero scritture su `stripe/truenas-docker`) e **`VM 101 mcp-host`** (`mcp-vector`, via `socket-proxy:2375` con `LOGS=1`, UID `1000`, `read_only: true`, `mem_limit: 96m`, disk buffer `256 MiB` minimo Vector).
  - Syslog UDP `:5514` da **OPNsense** (`10.10.20.1`, RFC5424 + filtro VRL `filterlog` a 3 livelli: 100% keep LAN/inter-VLAN/VPN/`out`/DNS/WG, drop rumore L2/multicast/link-local, throttle 60/min/src_ip su block inbound `vtnet1`), **TrueNAS host** (`system.advanced.syslogservers`) e **`pve-fw`/`pve1`/`pve2`** (`rsyslog` UDP non bloccante verso `10.10.10.32:5514`).
- **Grafana**: plugin ufficiale `victoriametrics-logs-datasource` (`v0.36.1`), datasource `victorialogs-k8s`, 4 dashboard (`logs-k8s`, `logs-docker-h24`, `logs-opnsense`, `logs-host-syslog`).
- **Fase 2 opt-in** (`enable_local_victorialogs: false` di default): post-upgrade `pve-fw` a 32 GB RAM.

## 4. Maintenance (Helm)
Per aggiornare la stack:
```bash
helm upgrade --install victoria-monitoring vm/victoria-metrics-k8s-stack \
  --namespace monitoring --version 0.72.5 -f monitoring/vm-stack-values.yaml
```

## Relazioni
- Dashboard integrata in: [[Homepage]].
- Accesso esterno via: [[Traefik]] e [[OAuth2_Proxy]].
- Scraping nodi fornito da: [[Talos_Cluster]] (Privileged Mode).
