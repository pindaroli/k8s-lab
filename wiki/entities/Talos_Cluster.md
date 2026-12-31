---
title: "Talos Cluster (Kubernetes Control Plane)"
last_updated: "2026-12-31"
confidence: "High"
tags:
  - "#compute"
  - "#k8s"
  - "#talos"
provenance:
  - "talos-config/controlplane.yaml"
  - "talos-config/controlplane-cp-01.yaml"
  - "talos-config/controlplane-cp-02.yaml"
  - "talos-config/controlplane-cp-03.yaml"
---

# Talos Cluster (Kubernetes)

Il cluster è basato su Talos OS, un sistema operativo immutabile e API-driven per Kubernetes.

## 1. Nodi e Architettura
Dal `2026-12-31` ([[k8s-elastic-h24-part1-pve-fw]] + [[k8s-elastic-h24-part2-truenas-eco]]) il cluster adotta la topologia elastica **1 Control Plane H24 + 1 Worker `ECO` + 2 Worker Puri `FULL`** (`Talos v1.13.5`, `Kubernetes v1.36.2`, schem. `ce4c9805...`):
La configurazione base è `talos-config/controlplane.yaml`.

> [!IMPORTANT]
> **Gestione Identità Nodi (Infrastructure as Code)**
> Ogni nodo ha il suo file dedicato (gitignored in `talos-config/`):
> - **CP H24**: `talos-config/controlplane-fw.yaml` (su `pve-fw`, VM `104`, `ens18` VLAN 20 + `ens19` VLAN 10)
> - **Worker PVE1**: `talos-config/worker-pve1.yaml` (su `pve1`, VM `1300`, `ens18` VLAN 20 + `ens19` VLAN 50 MTU 9000)
> - **Worker PVE2**: `talos-config/worker-pve2.yaml` (su `pve2`, VM `2300`, `ens18` VLAN 20 + `ens19` VLAN 50 MTU 9000)
> - **Worker TrueNAS (`ECO`)**: `talos-config/worker-truenas.yaml` (su `truenas`, VM KVM `talostruenas` id `2`, `ens3` su `br20` VLAN 20 MTU 1500, `tier=eco:NoSchedule`)
> - *(`VM 2301` `talos-cp-03` eliminata in Fase 5 il `2026-12-31`)*
>
> In caso di reinstallazione da zero, la procedura corretta è:
> `talosctl apply-config -n <IP> -f talos-config/<file>.yaml`

| Nodo | IP (VLAN 20 / Alt) | Ruolo | Stato | Risorse (vCPU/RAM) | Host |
| :--- | :--- | :--- | :--- | :--- | :--- |
| **talos-fw** | `10.10.20.140` / `10.10.10.140` | **Control Plane / etcd single-leader H24** (`tier=h24:NoSchedule`) | **Ready** | **4 vCPU / 14 GiB RAM** (`cpuunits: 1024`, `balloon: 0`) | `pve-fw` (VM 104) |
| **talos-pve1** | `10.10.20.141` / `10.10.50.141` | Worker puro (`tier=full`) | **Ready (OFF quando rack spento)** | **8 vCPU / 28 GB RAM** | `pve1` (VM 1300) |
| **talos-pve2** | `10.10.20.142` / `10.10.50.142` | Worker puro (`tier=full`) | **Ready (OFF quando rack spento)** | **8 vCPU / 56 GB RAM** | `pve2` (VM 2300) |
| **talos-truenas** | `10.10.20.144` | Worker puro (`tier=eco:NoSchedule`) | **Ready (`ECO`/`FULL`)** | **4 vCPU / 12 GiB RAM** | `truenas` (VM 2 `talostruenas`) |

- **Virtual IP (VIP)**: `10.10.20.55` (Punto di ingresso per `kubectl`; `talosconfig` endpoint `10.10.20.140`).
- **Storage Locale & CNPG**:
  - `postgres-main` (`18.1-standard-trixie` con `pgvector`): `postgres-main-10` Primary su `talos-fw` (PV statico WAL `pv-postgres-main-10-wal` su `/var/mnt/postgres-wal`, **`plugin-barman-cloud` `0.7.1`** verso S3 `http://10.10.20.50:3900`, `ScheduledBackup` giornaliero `postgres-main-daily-s3` alle `02:30 UTC`), standbys `postgres-main-11` (`talos-pve1`) e `postgres-main-12` (`talos-pve2`). Ospita anche i DB **`prowlarr`** (`MAINDB`) e **`prowlarr_log`** (`LOGDB`, owner `prowlarr`) di `servarr-prowlarr` H24 (`talos-fw`, migrati il `2026-12-31` con `[[prowlarr-flaresolverr-h24-talos-fw]]`).
  - `postgres-bitmagnet` (`17.12-standard-trixie`, `instances: 1`): dedicato su `talos-truenas` (`local-bitmagnet-pg` `/var/mnt/bitmagnet-pg`, Zvol NVMe `80 GiB` `stripe/k8s-bitmagnet-pg`).
- **Snapshot `etcd` Orari**: cron `/etc/cron.d/etcd-snapshot` su `pve-fw` (`/zfs-sata/vzdump/etcd-snapshots/`, retention `72`).
- **CoreDNS H24**: `Deployment/coredns` in `kube-system` con toleration `tier=h24:NoSchedule` e anti-affinity `preferredDuringSchedulingIgnoredDuringExecution`.
- **RAGFlow On-Demand (`ragflow-system`, `tier=full`)**: gestito da `helm-charts/ragflow` `v0.3.0` (`ragflow/values-hybrid.yaml` come unica SSoT in chiaro + overlay SOPS a 8 chiavi `secrets-sops/ragflow-values.enc.yaml`). A riposo in `FULL` tutti e 3 i workload (`Deployment/ragflow`, `StatefulSet/ragflow-infinity`, `StatefulSet/ragflow-redis`) sono a `replicas: 0` (guard Sprig `hasKey`), senza `PodDisruptionBudget` (`redis.pdb.enabled: false`), liberando `~4,2–5,5 GiB` RAM su `talos-pve2`. Gestione lifecycle via `scripts/ragflow/ragflow-ctl.sh` (`up`/`down`/`status`/`sync`) e thin wrapper `scripts/ragflow/ragflow-sync.sh` (esposti in `./go`). `CronJob/ragflow-snapshot-exporter` (`1.3.0`, `*/15 * * * *`, `suspend: true` di default, RBAC least-privilege namespace-scoped) si attiva solo a stack `Ready`, esegue advisory lock + dirty-check SHA-256 + quiescenza parsing e auto-shutdown ordinato dopo `2h` di inattività reale (risospendendo se stesso). Hook pre-shutdown integrato in `lab_mode_eco.sh` e `lab_mode_off.sh`. `readinessProbe` reali su `redis`, `infinity` (`/admin/node/current`, `terminationGracePeriodSeconds: 120`) e `ragflow` (`/v1/system/healthz`, `terminationGracePeriodSeconds: 60`).

## 2. Configurazione DNS
I nodi sono configurati per utilizzare [[OPNsense]] (`10.10.20.254`) come resolver primario.
- *Azione Storica*: Il 03/05/2026 abbiamo corretto l'IP DNS che puntava erroneamente allo switch L3 (Vedi [[2026-05-03-dns-split-horizon-conflict]]).

## 3. Gestione Etcd
In caso di crash di un nodo (come successo con PVE2), il quorum deve essere mantenuto.
- Se un nodo è offline per lungo tempo, va rimosso dal quorum via API Talos per permettere agli altri di operare.

## 4. Guardia Procedurale (Upgrade Talos)
> [!WARNING]
> **BLOCCO PRE-UPGRADE (CORE-DNS OVERRIDE ATTIVO)**: Prima di aggiornare Talos OS, controllare le Release Notes di Sidero Labs. Se la nuova versione di Talos aggiorna l'immagine di CoreDNS, è **OBBLIGATORIO** aggiornare manualmente il campo `image:` all'interno del blocco `inlineManifests` nei file `talos-config/controlplane-cp-0*.yaml` e fare un `talosctl apply-config` prima di riavviare i nodi.

## 5. Resilienza e Alta Affidabilità (HA)

> [!CAUTION]
> **ANTI-PATTERN: PROXMOX HA DISABILITATO**
> Le VM del Control Plane di Talos (`vm:1300`, `vm:2300`, `vm:2301`) **NON** devono mai essere configurate sotto l'HA Manager di Proxmox VE. 
> 
> *Motivazione*: I dischi virtuali OS e dati (`etcd`) di queste macchine risiedono su storage fisico locale (`local-lvm` / `local-zfs`). Se un host si guasta, Proxmox non può migrare i dischi, causando loop di errore, fallimenti del watchdog e potenziali split-brain.
> L'intera logica di High Availability e quorum è demandata **esclusivamente** a livello applicativo (Kubernetes/Talos "shared-nothing").

## Relazioni
- Dipende da [[OPNsense]] per il DNS.
- Utilizza [[TrueNAS]] via NFS per i Persistent Volumes (PV).
- Espone i servizi tramite [[Traefik]].
