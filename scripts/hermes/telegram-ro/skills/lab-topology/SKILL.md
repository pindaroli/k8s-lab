---
name: lab-topology
description: Topologia e dipendenze critiche dell'homelab pindaroli (TrueNAS, OPNsense, pve-fw, mcp-host, Kubernetes Talos, UPS NUT)
---

# Topologia Homelab (`pindaroli`)

Riferimento sintetico delle dipendenze tra sistemi per correlazione diagnostica cross-sistema.

## Nodi e Ruoli Principali
- **`pve-fw`** (`10.10.10.2` / host Proxmox firewall, 16 GB RAM in upgrade a 32 GB):
  - Ospita **VM 100 (`OPNsense`)**: router, firewall, DHCP, DNS Unbound (`home-internal.pindaroli.org` determina `declared_mode`: `10.10.20.56`=`FULL`, `10.10.20.50`=`ECO`, `10.10.20.100`=`OFF`).
  - Ospita **VM 101 (`mcp-host`, `10.10.20.10`)**: flotta Docker MCP, `homelab-executor` (`:8100/executor`), `bifrost` (`:4000`), `hermes-main` (`telegram-ro`).
  - Storage locale `local-sata-dump` (SSD SATA `scsi1`): backup L1 orario Hermes e `vzdump` settimanale VM 101.
- **`TrueNAS`** (`10.10.20.50`, OOB `192.168.100.50`):
  - Pool ZFS: `oliraid` (dati/backup/media/PBS), `stripe` (volumi NVMe K8s/Docker/S3/hermesAgent).
  - Servizi esposti: NFS per Kubernetes Talos (`stripe/k8s-arr`, `stripe/k8s-n8n`), `truenas_s3.service`, `nut-server.service` (UPS per tutto il rack), Docker (`/mnt/stripe/truenas-docker`: traefik, jellyfin, prowlarr, qbittorrent, bitmagnet, homepage, scrutiny, dozzle, oauth2-proxy, webhook-normalizer).
  - Backup L2 Hermes: `rsync` orario pull da `mcp-host` → `stripe/hermesAgent` (replicato su `oliraid`).
- **Cluster Kubernetes Talos** (VLAN 10 Server: `10.10.10.x`): dipende da TrueNAS (NFS), OPNsense (DNS/routing) e `pve-fw`.

## Dipendenze Chiave (Impatto)
- **TrueNAS down / reboot**: interrompe NFS K8s, Docker TrueNAS, S3, server NUT e PBS; `mcp-host` e `OPNsense` **restano operativi** (osservatore indipendente dall'osservato).
- **OPNsense down**: interrompe DNS/routing inter-VLAN; `declared_mode` diventa `UNKNOWN` (trattato come NON `OFF`).
- **UPS NUT (`OL` → `OB`/`LB`)**: evento condiviso dall'intero rack.
- **Bifrost down**: interrompe analisi LLM (`anomaly-analyst`, `daily-analyst`, chat); alert critici (`truenas_tick.py`) e digest `08:00` (`truenas_digest.py`) **non dipendono** da Bifrost.
