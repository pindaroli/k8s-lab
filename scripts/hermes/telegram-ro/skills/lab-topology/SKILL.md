---
name: lab-topology
description: Topologia e dipendenze critiche dell'homelab pindaroli (TrueNAS, OPNsense, pve-fw, mcp-host, Kubernetes Talos, UPS NUT)
---

# Topologia Homelab (`pindaroli`)

Riferimento sintetico delle dipendenze tra sistemi per correlazione diagnostica cross-sistema.

## Nodi e Ruoli Principali
- **`pve-fw`** (`10.10.10.31`, OOB `192.168.100.2`, 32 GB RAM):
  - Ospita **VM 100 (`OPNsense`)**: router, firewall, DHCP, DNS Unbound (`home-internal.pindaroli.org` determina `declared_mode`: `10.10.20.56`=`FULL`, `10.10.20.50`=`ECO`, `10.10.20.100`=`OFF`).
  - Ospita **VM 101 (`mcp-host`, `10.10.20.10`)**: flotta Docker MCP, `homelab-executor` (`:8100/executor`), `bifrost` (`:4000`), `hermes-main` (`telegram-ro`), `qb-fw` (`:8085` + drain timer `5m`).
  - Ospita **VM 104 (`talos-fw`, `10.10.20.140`, 14 GiB RAM, `tier=h24`)**: Control Plane / `etcd` leader H24, zero NFS, `postgres-main-10` (incl. DB `prowlarr`/`prowlarr_log`), `traefik`, `cert-manager`, `oauth2-proxy`, `homepage`, `monitoring-h24`, `VictoriaLogs`, `servarr-prowlarr` e `servarr-flaresolverr`.
- **`TrueNAS`** (`10.10.20.50`, OOB `192.168.100.50`):
  - Pool ZFS: `oliraid` (dati/backup/media/PBS), `stripe` (volumi NVMe K8s/Docker/S3/hermesAgent).
  - Servizi esposti: NFS per Kubernetes Talos (`stripe/k8s-arr`, `stripe/k8s-n8n`), `truenas_s3.service`, `nut-server.service` (UPS per tutto il rack), Docker residuo (`scrutiny`, `dozzle`, ecc.), e VM **`talos-truenas`** (`10.10.20.144`, `tier=eco`: `postgres-bitmagnet`, `bitmagnet`, `servarr-qbittorrent`, `servarr-minimserver`, `webhook-normalizer`).
  - Backup L2 Hermes: `rsync` orario pull da `mcp-host` → `stripe/hermesAgent` (replicato su `oliraid`).
- **Cluster Kubernetes Talos**: `talos-fw` (`tier=h24`, zero NFS), `talos-truenas` (`tier=eco`), `talos-pve1`/`talos-pve2` (`tier=full`).

## Dipendenze Chiave (Impatto)
- **TrueNAS down / reboot**: interrompe NFS K8s, Docker TrueNAS, S3, server NUT e PBS; `mcp-host` e `OPNsense` **restano operativi** (osservatore indipendente dall'osservato).
- **OPNsense down**: interrompe DNS/routing inter-VLAN; `declared_mode` diventa `UNKNOWN` (trattato come NON `OFF`).
- **UPS NUT (`OL` → `OB`/`LB`)**: evento condiviso dall'intero rack.
- **Bifrost down**: interrompe analisi LLM (`anomaly-analyst`, `daily-analyst`, chat); alert critici (`truenas_tick.py`) e digest `08:00` (`truenas_digest.py`) **non dipendono** da Bifrost.
