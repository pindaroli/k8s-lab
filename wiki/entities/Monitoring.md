---
title: "Monitoring Stack (VictoriaMetrics)"
last_updated: "2026-12-31"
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

## 2. Stack Unificata H24 su `talos-fw` (`victoria-monitoring` + `monitoring-h24`)
Dal `2026-12-31` l'intero stack di metriche, dashboard e alerting gira H24 su `talos-fw` con **zero mount NFS** (`local-sata-bulk`):
- **Core K8s (`victoria-monitoring`, chart `vm/victoria-metrics-k8s-stack` `0.72.5`, `monitoring/vm-stack-values.yaml`)**:
  - `vmsingle-vm` (`20Gi` `local-sata-bulk`, retention `30d`, `storage.minFreeDiskSpaceBytes: "15GiB"` — nota: `-retention.maxDiskSpaceUsageBytes` è un flag VictoriaLogs non presente in VictoriaMetrics OSS `v1.138.0`).
  - `vmagent-vm` (CRD-driven, raccoglie anche i 5 `VMStaticScrape` H24 con `honorLabels: false` e label esplicite `source: docker-h24` / `host`: `cadvisor-truenas`, `node-exporter-truenas`, `cadvisor-mcp-host`, `pve-cluster`, `pve-nodes`).
  - `vmalert-vm` (`external.url: https://grafana-internal.pindaroli.org`).
  - `vmalertmanager-vm` (`1Gi` `local-sata-bulk` per persistenza silence, `bot_token_file: /etc/vm/secrets/alertmanager-telegram-secret/token`, receiver `null` per `Watchdog`/`InfoInhibitor`/`severity="none"`, `inhibit_rules`).
  - `grafana` (`5Gi` `local-sata-bulk`, `strategy: Recreate`, `runAsUser/runAsGroup/fsGroup: 472`, plugin `victoriametrics-logs-datasource`).
  - `victoria-metrics-operator` e `kube-state-metrics` pinnati su `talos-fw`; `node-exporter` multi-tier (`h24`+`eco`); endpoint statici Control Plane `[10.10.20.140]`.
  - `IngressRoute/vmsingle-internal` esposto LAN-only `GET`-only verso `10.10.20.10/32` (rimossa la rule obsoleta `POST /api/v1/write`).
  - `monitoring/blackbox-exporter` dismesso (risorse live + `monitoring/scrapes/blackbox-exporter.yaml` rimossi).
  - I vecchi PV NFS (`Retain`) e le directory originali su TrueNAS `/mnt/stripe/k8s-arr/{victoria-monitoring-grafana,vmsingle-vm}` sono stati rimossi dopo la verifica completa dei dati migrati (`2026-12-31`).
- **Servizi H24 ausiliari (`monitoring-h24`, chart `helm-charts/monitoring-h24` `0.2.0`, `monitoring/monitoring-h24-values.yaml`)**: pod a **3 container** su `talos-fw` (`enableLoadBalancers: true`, `local-sata-bulk`):
  - `vmauth-h24` (`10.10.20.12:8427`, `externalTrafficPolicy: Local`): gateway RO autenticato verso `http://vmsingle-vm.monitoring.svc.cluster.local:8428`.
  - `pve-exporter-h24` (`0.0.0.0:9221`, Service ClusterIP `pve-exporter-h24:9221`, `hostAliases` VLAN 10 verso `pve-fw`/`pve1`/`pve2`).
  - `vector-hub` (`10.10.20.12:6000/tcp`, `:5514/udp`, e `10.10.10.32:5514/udp`).
  - Segreti gestiti in SOPS tramite `secrets-sops/monitoring-h24-secrets.enc.yaml` (`auth.yml`, `pve.yml`, `pve-root-ca.pem`).
  - Container `vmsingle-h24` e `vmagent-h24` rimossi (metriche unificate in `vmsingle-vm`).
- **Dashboard & Alert TrueNAS (`monitoring/vm-stack-values.yaml`)**: `vm-node-exporter-full` vede `job="node-exporter-truenas"`; dashboard dedicata **`TrueNAS Host & ZFS (H24)`** (ConfigMap `vm-dashboard-truenas-host`, `uid: truenas-host-h24`, 15 pannelli) e `VMRule` **`truenas-host-alerts`** (4 regole: `TrueNASNodeExporterDown`, `TrueNASMemoryAvailableLow`, `TrueNASFilesystemSpaceHigh`, `TrueNASTemperatureHigh` con esclusione del sensore floating `nct6798` `temp3`).
- **Server MCP Read-Only (`mcp-host` `:8100`)**: due istanze ufficiali `ghcr.io/victoriametrics/mcp-victoriametrics:v1.23.0` pinnate per digest (`mem_limit: 128m`) + **`victorialogs-k8s`** (`ghcr.io/victoriametrics/mcp-victorialogs:v1.12.0` pinnata per digest, `mem_limit: 128m`, esclusa da `telegram-ro` e `LXC 102` `:8101`) su [[MCP_Platform]]:
  - `victoriametrics-k8s` (`http://mcp.pindaroli.org:8100/vm-k8s/mcp`, 16 tool inclusi `alerts`/`rules`, registrato anche in Bifrost `:4000` gruppo **`h24`** dal `2026-12-31`): interroga `vmsingle-vm` + `vmalert` via route `GET`-only su `vmsingle-internal.pindaroli.org` ristretta a `ClientIP(10.10.20.10/32)` (**H24**, retention `30d`).
  - `victoriametrics-h24` (`http://mcp.pindaroli.org:8100/vm-h24/mcp`, 14 tool, `alerts`/`rules` disabilitati, registrato anche in Bifrost `:4000` gruppo **`h24`** dal `2026-12-31`): interroga `vmauth-h24` su `talos-fw` (`10.10.20.12:8427`, proxato su `vmsingle-vm`, **H24** `FULL`/`ECO`/`OFF`).
  - `victorialogs-k8s` (`http://mcp.pindaroli.org:8100/vl-k8s/mcp`, 13 tool LogSQL RO, registrato anche in Bifrost `:4000` gruppo **`h24`** dal `2026-12-30`): interroga `vlogs` su `https://vlogs-internal.pindaroli.org` (**H24 `FULL`/`ECO`/`OFF`**, retention `30d` su `local-sata-bulk`).

## 2b. Governance Alerting Mode-Aware (`OFF` / `ECO` / `FULL`)
- **Script SSoT**: `scripts/monitoring/sync_alertmanager_silences.py --mode {off,eco,full} [--dry-run]` gestisce silence dinamici (`createdBy: "lab-mode-automation"`, durata `365d`) via ephemeral `kubectl proxy` su Pod Proxy Alertmanager v2 (`/api/v1/namespaces/monitoring/pods/http:vmalertmanager-vm-0:9093/proxy/api/v2/`).
- **Silence distinti per schema label**: `node`, `job` (`TargetDown`), `job=vmagent-vm` (`TooManyScrapeErrors|TooManyLogs`), `daemonset` (`csi-nfs-node|kube-flannel|kube-proxy`), `deployment`, `statefulset`, `job_name`, `pod` (regex ancorate, incl. `postgres-main-(11|12)` e `postgres-bitmagnet-\d+`), `poddisruptionbudget`, `KubeAggregatedAPIDown` (`metrics-server`), `host="truenas"` (`OFF`).
- **Esenzione multi-tier**: `metallb-speaker`, `vector-agent`, `victoria-monitoring-prometheus-node-exporter` non generano `WARNING`. Exit code `0` su `WARNING`.
- **Workload elastici di sistema**:
  - `kube-system/coredns`: Opzione B (`preferredDuringSchedulingIgnoredDuringExecution` + toleration `tier=eco:NoSchedule`, `replicas: 2`) sempre attivo in `OFF`/`ECO`/`FULL`.
  - `kube-system/descheduler`: `suspend: true` + cleanup Job non completati prima dello spegnimento in `lab_mode_off.sh`/`lab_mode_eco.sh`; `suspend: false` dopo `ensure_compute_on.yml` in `lab_mode_full.sh`.
- **Regola di Governance**: ogni piano che aggiunge nuovi workload K8s o nuove `VMRule` deve dichiararne esplicitamente il tier (`h24`/`eco`/`full`) e verificare `python3 scripts/monitoring/sync_alertmanager_silences.py --mode <mode> --dry-run`.

## 3. Centralized Logging (VictoriaLogs + Vector Hub & Spoke)
- **Backend K8s H24 Unico (`monitoring`, Helm-First)**: release `victoria-logs` (`vm/victoria-logs-single` `0.13.16` / `v1.57.0`, `monitoring/victoria-logs-values.yaml`, `fullnameOverride: "vlogs"`, Service `vlogs.monitoring.svc.cluster.local:9428`), pinnato su `talos-fw`, **PVC `25Gi` su `StorageClass local-sata-bulk` (Zvol SATA `120G`, zero NFS; vecchio PV/export/dataset `stripe/k8s-victorialogs` rimossi in Fase 5 il `2026-12-31`)**, retention `30d` + hard cap `-retention.maxDiskSpaceUsageBytes=20GiB`.
- **Routing L7 (`vlogs-internal.pindaroli.org`, DNS Unbound → `10.10.20.56`)**: `GET|POST|HEAD` su `/select/logsql/*`, `/select/vmui*` e `/health` aperti a `10.10.20.0/24, 10.10.90.0/24` (regola legacy `POST /insert/` da `10.10.20.12/32` rimossa in Fase 5); `/internal/*`, `/flags`, `/admin/*`, `/metrics` non esposti (`404`). Card `VictoriaLogs` esposta in `homepage/lab_mode_full`.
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
