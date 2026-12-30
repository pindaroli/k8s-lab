---
title: "Monitoring Stack (VictoriaMetrics)"
last_updated: "2026-12-30"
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
- **Stack H24 Nativa su `talos-fw` (`monitoring-h24`, `CT 103` in standby dal `2026-12-30`)**: release Helm `monitoring-h24` (`helm-charts/monitoring-h24`, singolo pod a 5 container su `local-sata-bulk` in `talos-fw`: `vmsingle-h24` `14d`, `vmauth-h24` `:8427`, `pve-exporter-h24` con `hostAliases` VLAN 10 verso `pve-fw`/`pve1`/`pve2`, `vmagent-h24` che raccoglie H24 `cAdvisor` `:9180` + `node_exporter` TrueNAS + Proxmox API, e `vector-hub` `:6000/tcp` + `:5514/udp`). Esposto via MetalLB con gli stessi IP legacy di `CT 103`: `10.10.20.12` (`ens18`, `allow-shared-ip: monitoring-h24-v20`, `externalTrafficPolicy: Local`) e `10.10.10.32` (`ens19`, `:5514/udp`, `externalTrafficPolicy: Local`). `CT 103` resta fermo (`onboot=0`) come paracadute rollback fino a Fase 5.
- **Workloads `FULL` (`vm-stack-values.yaml`)**: `victoria-metrics-operator` e `kube-state-metrics` pinnati su `talos-fw`; `node-exporter` tollera `tier=h24`; `vmsingle`, `vmagent`, `vmalert`, `alertmanager` (segreto Telegram migrato da plaintext a `bot_token_file`) e `grafana` pinnati su `nodeSelector: {tier: full}`; endpoint statici Control Plane aggiornati a `[10.10.20.140]`.
- **Dashboard & Alert TrueNAS (`monitoring/vm-stack-values.yaml`)**: `vm-node-exporter-full` vede automaticamente `job="node-exporter-truenas"`; aggiunta la dashboard dedicata **`TrueNAS Host & ZFS (H24)`** (ConfigMap `vm-dashboard-truenas-host`, `uid: truenas-host-h24`, 15 pannelli) e la `VMRule` **`truenas-host-alerts`** (4 regole: `TrueNASNodeExporterDown`, `TrueNASMemoryAvailableLow`, `TrueNASFilesystemSpaceHigh`, `TrueNASTemperatureHigh` con esclusione del sensore floating `nct6798` `temp3`).
- **Server MCP Read-Only (`mcp-host` `:8100`)**: due istanze ufficiali `ghcr.io/victoriametrics/mcp-victoriametrics:v1.23.0` pinnate per digest (`mem_limit: 128m`) + **`victorialogs-k8s`** (`ghcr.io/victoriametrics/mcp-victorialogs:v1.12.0` pinnata per digest, `mem_limit: 128m`, esclusa da `telegram-ro` e `LXC 102` `:8101`) su [[MCP_Platform]]:
  - `victoriametrics-k8s` (`http://mcp.pindaroli.org:8100/vm-k8s/mcp`, 16 tool inclusi `alerts`/`rules`): interroga `vmsingle-vm` + `vmalert` via route `GET`-only su `vmsingle-internal.pindaroli.org` ristretta a `ClientIP(10.10.20.10/32)` (`FULL`, retention `30d`).
  - `victoriametrics-h24` (`http://mcp.pindaroli.org:8100/vm-h24/mcp`, 14 tool, `alerts`/`rules` disabilitati): interroga `vmauth` su `CT 103` (`10.10.20.12:8427`, H24 `FULL`/`ECO`/`OFF`, retention `14d`).
  - `victorialogs-k8s` (`http://mcp.pindaroli.org:8100/vl-k8s/mcp`, 13 tool LogSQL RO, registrato anche in Bifrost `:4000` gruppo **`h24`** dal `2026-12-30`): interroga `vlogs` su `https://vlogs-internal.pindaroli.org` (**H24 `FULL`/`ECO`/`OFF`**, retention `30d` su `local-sata-bulk`).

## 3. Centralized Logging (VictoriaLogs + Vector Hub & Spoke)
- **Backend K8s H24 Unico (`monitoring`, Helm-First)**: release `victoria-logs` (`vm/victoria-logs-single` `0.13.16` / `v1.57.0`, `monitoring/victoria-logs-values.yaml`, `fullnameOverride: "vlogs"`, Service `vlogs.monitoring.svc.cluster.local:9428`), pinnato su `talos-fw`, **PVC `25Gi` su `StorageClass local-sata-bulk` (Zvol SATA `120G`, zero NFS; vecchio PV NFS `pvc-866bcdd9-58ca-4702-910e-36ece63efefe` mantenuto intatto fino a Fase 5)**, retention `30d` + hard cap `-retention.maxDiskSpaceUsageBytes=20GiB`. Assorbe e supera la §5 (*Fase 2 dual-write*) di `[[victorialogs-full-stack]]`.
- **Routing L7 (`vlogs-internal.pindaroli.org`, DNS Unbound → `10.10.20.56`)**: `POST /insert/*` ristretto a `10.10.20.12/32` (mantenuto invariato fino a Fase 5); `GET|POST|HEAD` su `/select/logsql/*`, `/select/vmui*` e `/health` aperti a `10.10.20.0/24, 10.10.90.0/24`; `/internal/*`, `/flags`, `/admin/*`, `/metrics` non esposti (`404`). Card `VictoriaLogs` esposta in `homepage/lab_mode_full`.
- **Talos K8s Shipper**: release `vector-agent` (`vector/vector` `0.64.0`, `monitoring/vector-k8s-values.yaml`, `role: Agent`, toleration `tier=h24:NoSchedule`, `3/3 Running`), legge `/var/log/pods:ro` e `/var/log/containers:ro` (no `/var/lib/docker`), checkpoint persistenti in `hostPath: /var/lib/vector`, invia con header `VL-*` + gzip su `http://vlogs.monitoring.svc.cluster.local:9428/insert/jsonline`.
- **Hub & Spoke H24 (`monitoring-h24` su `talos-fw` VIP `10.10.20.12` / `10.10.10.32`)**: container `vector-hub` (`v0.64.0`, pipeline VRL identica a ex-`CT 103`), riceve:
  - Docker H24 via Vector v2 HTTP/gRPC plaintext `:6000/tcp` da **TrueNAS** (`truenas-vector`, buffer `memory` 50k eventi, zero scritture su `stripe/truenas-docker`) e **`VM 101 mcp-host`** (`mcp-vector`, via `socket-proxy:2375` con `LOGS=1`, UID `1000`, `read_only: true`, `mem_limit: 96m`, disk buffer `256 MiB` minimo Vector).
  - Syslog UDP `:5514` da **OPNsense** (`10.10.20.1`, RFC5424 + filtro VRL `filterlog` a 3 livelli: 100% keep LAN/inter-VLAN/VPN/`out`/DNS/WG, drop rumore L2/multicast/link-local, throttle 60/min/src_ip su block inbound `vtnet1`), **TrueNAS host** (`system.advanced.syslogservers`) e **`pve-fw`/`pve1`/`pve2`** (`rsyslog` UDP non bloccante verso `10.10.10.32:5514`).
- **Grafana**: plugin ufficiale `victoriametrics-logs-datasource` (`v0.36.1`), datasource `victorialogs-k8s`, 4 dashboard (`logs-k8s`, `logs-docker-h24`, `logs-opnsense`, `logs-host-syslog`).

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
