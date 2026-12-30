---
title: "TrueNAS (Storage & Management)"
last_updated: "2026-12-29"
confidence: "High"
tags:
  - "#storage"
  - "#nas"
  - "#truenas"
provenance:
  - "rete.json"
  - "plans/opnsense-proxmox-x710-migration.md"
---

# TrueNAS SCALE (Storage Engine)

TrueNAS è il fornitore centrale di storage per l'intera infrastruttura Lab.

## 1. Dettagli Hardware e Rete
- **Hostname**: `truenas.pindaroli.org`
- **Hardware**: Bare Metal dedicato (AMD Ryzen 5 PRO 5650G, ASUS TUF GAMING B550M-PLUS [BIOS `3645`], 48GB ECC [2x16GB Micron in A2/B2 + 2x8GB SK Hynix in A1/B1, DDR4 @ 2400 MT/s; 2x8GB reinseriti il 2026-12-29], Intel X710-DA2 Dual 10G).
- **BIOS Tuning Attuale** *(in validazione — vedi [[2026-12-22-truenas-amd-data-fabric-sync-flood-reboots]])*: `DF Cstates = Disabled`, `Global C-state Control = Disabled`, `Power Down Enable = Disabled`, `VDDCR SOC Voltage = Manual` (`1.02500 V`).
- **IP & Split 20 Gbps (Fase 6A, `2026-12-21` — `bond0` dismesso)**:
  - **LAN / Client / PBS / `ECO` (`enp1s0f1np1`, MTU 1500)**: `10.10.20.50/24`, gateway `10.10.20.1` ([[OPNsense]]), attestata direttamente su [[PVE_FW]] Intel X710 Porta 3 (`nic3`, PVID 20 + tagged 10). Ospita `vlan10` per la VM PBS (`10.10.10.100`), Docker, Mac Studio SMB e traffico `ECO` H24 con zero failover.
  - **Storage Dedicato K8s (`enp1s0f0np0`, MTU 9000)**: `10.10.50.50/24` (no gateway, L2 diretto su `vmbr50`), attestata su `pve2` Intel X710-DA4 Porta 3 (`enp1s0f2np2`). Serve tutti i mount NFS di [[Talos_Cluster]] e il backend S3 `s3d` su `10.10.50.50:3900` (attivo in `FULL`).
  - *Nota storica*: lo script `POSTINIT` ID `4` (`bond0 updelay=30000`) è stato disabilitato allo scioglimento di `bond0`.
  - L'host non ha un indirizzo sulla VLAN 10; la VM PBS è attaccata a `vlan10` (tag 10, senza IP sull'host) e resta `10.10.10.100`.
- **IP OOB**: `192.168.100.50` (VLAN 99 OOB 2.5G, `enp7s0`, `Wake-on: g` via `POSTINIT` ID `2`; *ex `enp8s0` rinominata su TrueNAS `27.0.1`*)
- **OS**: TrueNAS SCALE 27.0.1 (Debian-based, kernel `6.18.67-production+truenas`).
- **RAM & Gestione Memoria (ZFS ARC Tuning)**: Host dotato di **48 GB di RAM ECC** (senza swap; `2x16GB Micron` in `A2/B2` + `2x8GB SK Hynix` in `A1/B1` @ 2400 MT/s, reinseriti il `2026-12-29`; ~`46 GiB` `MemTotal` usabili al netto della memoria riservata alla iGPU). Per prevenire la saturazione della memoria da parte dell'ARC e proteggere i container Docker e la VM PBS dall'OOM killer, il parametro `zfs_arc_max` è attualmente configurato tramite tunable TrueNAS (`midclt call tunable` ID 1) a **14 GiB** (`15032385536` bytes, valore ereditato dal test a 32 GB; commento originale: *"Limit ZFS ARC to 14 GiB for 32 GB RAM test (Docker + PBS)"*), lasciando ~`34 GiB` `MemAvailable` a regime (valutabile eventuale rialzo a 24 GiB). Questo previene l'allarme di low memory in [[Hermes_Agent]] (Rif: [[2026-10-25-truenas-zfs-arc-memory-starvation-hermes-warning]]).
- **UPS**: Master NUT. Il cavo USB dell'UPS Tecnoware Exa 1000 è attestato fisicamente su TrueNAS (Vendor ID `0665:5161`). Driver `nutdrv_qx`, soglia software 40% (`ignorelb`), `HOSTSYNC: 120`.

## 2. Pool e Dataset
- **oliraid**: Pool principale RAID-Z2 (5 HDD da 14-16TB: `ST16000NM001G`, 2× `ST14000NM001G`, 2× `WDC WUH721414ALE6L1`) + Special VDEV Mirror (2 SSD Enterprise da 960 GB) per metadati/small blocks.
  - Path Media: `/mnt/oliraid/arrdata/media`
  - Path Classical: `/mnt/oliraid/arrdata/classical`
  - Path PBS Store: `/mnt/oliraid/pbs-store`
  - Path Time Machine: `/mnt/oliraid/Time-Machine`
- **stripe**: Pool ad alte prestazioni (NVMe) utilizzato per cache, database, stack Docker e storage temporaneo (razionalizzato il `2026-12-22` — vedi [[stripe-zfs-dataset-rationalization]]):
  - `stripe/k8s-arr` (`/mnt/stripe/k8s-arr`, `recordsize=128K`): PVC K8s stack Arr; Snapshot Task `#3` orario (`1WEEK`) + replica `oliraid/backup-stripe` (Task `#3`; duplicato `#1` rimosso).
  - `stripe/k8s-victorialogs` (`/mnt/stripe/k8s-victorialogs`, `recordsize=128K`, `compression=lz4`, `atime=off`, `refquota=25G`): PVC K8s `vlogs` (`10.10.50.50`, `vmbr50` MTU 9000); **escluso by-design** da tutti gli Snapshot/Replication Task.
  - `stripe/qb_temp` (`/mnt/stripe/qb_temp`, `recordsize=16K`, `compression=lz4`, `atime=off`): area scratch download qBittorrent; nessuno snapshot, nessuna replica.
  - `stripe/hermesAgent` (`/mnt/stripe/hermesAgent`, `recordsize=16K`, `compression=lz4`, `atime=off`): replica oraria PULL dei dati [[Hermes_Agent]] da `VM 101 mcp-host` (`/opt/hermes-backup/staging/`, esclusi e bonificati tutti i file `.env`) tramite Rsync Task `#1` (minuto `:15`, SSH credential `#8`); Snapshot Task `#7` orario ricorsivo (`1WEEK`) + replica `oliraid/backup-stripe/hermesAgent` (Task `#3`).
  - `stripe/bitmagnet-postgres` (`/mnt/stripe/bitmagnet-postgres`, `recordsize=16K`, `compression=lz4`, `atime=off`, `logbias=throughput`): PostgreSQL di Bitmagnet isolato da `truenas-docker`; Snapshot Task `#8` giornaliero (`03:00`, `1WEEK`, fuori da Task `#5` orario).
  - `stripe/truenas-docker` (`/mnt/stripe/truenas-docker`, `recordsize=128K`, `compression=lz4`, `atime=off`): config stack Docker (~`70 MB` dati live) con 4 child dataset (`homepage`, `jellyfin`, `prowlarr`, `qbittorrent`); Snapshot Task `#5` orario ricorsivo (`1WEEK`) + replica Task `#3`.
  - `stripe/s3` (`/mnt/stripe/s3`, `compression=zstd`): Object Storage S3 nativo `s3d` (`postgres-wal`, `ragflow-docs`, `velero`); Snapshot Task `#6` orario (`1WEEK`) + replica Task `#3`.
  - *Dataset legacy dismessi il `2026-12-22`*: `stripe/hermes-agent`, `stripe/ix-apps` e residui `mcp-host` (`bge-m3-models`, `mcp`, `bifrost`, `arrstack-mcp`, `/mnt/stripe/compose`).

## 3. Servizi e Condivisioni
- **NFS**: Utilizzato per montare lo storage sul [[Talos_Cluster]] e sui nodi esterni come il Mac Studio.
- **SMB**: Utilizzato per l'accesso amministrativo da Windows/macOS.
- **S3 Object Storage Nativo (TrueNAS 27)**: Servizio integrato `s3d` su OpenZFS (dual listener **`10.10.20.50:3900`** + **`10.10.50.50:3900`**, HTTP, `region=""` wildcard), `managed_root_dataset: stripe/s3` (`compression=zstd`, `dnodesize=auto`), con snapshot ricorsivo orario (Task `#6`, `1 WEEK`) e replica automatica su `oliraid/backup-stripe` (Replication Task `#3`). Buckets: `postgres-wal`, `velero`, `ragflow-docs` (ex container Docker Garage dismesso). Endpoint CNPG, Velero BSL e RAGFlow `minio` puntano a `http://10.10.50.50:3900` (`vmbr50` MTU 9000).
- **Monitoraggio Dischi (Scrutiny)**: Container `scrutiny` `v0.11.0-omnibus` in `docker-compose.yaml` (dataset `/mnt/stripe/truenas-docker/scrutiny`), porte 31054 (WebUI/API) e 31055 (InfluxDB `v2.8.0`). Monitora tutti i dischi SATA e NVMe.
- **Monitoraggio Host & ZFS (VictoriaMetrics H24)**: Container `node-exporter` (`quay.io/prometheus/node-exporter:v1.13.1`, pinnato per digest) in `docker/truenas/traefik/docker-compose.yaml` (`network_mode: host`, `pid: host`, `read_only: true`, UID `65534:65534`, bind `172.16.8.1:9100`, `--collector.zfs`), esposto solo dietro `truenas-traefik :9180/node-metrics` (`ipAllowList: 10.10.20.12/32`). Scrappato da `CT 103` `vmagent` (`job="node-exporter-truenas"`, dual-write su K8s) con dashboard Grafana `truenas-host-h24` + `vm-node-exporter-full` e 4 alert `VMRule` (`truenas-host-alerts`).
- **Centralized Logging (Vector + Remote Syslog)**: Container `truenas-vector` (`timberio/vector:0.64.0-alpine`, `read_only: true`, `mem_limit: 192m`, `buffer.type: memory` 50k eventi su `tmpfs`, **zero scritture su `stripe/truenas-docker`**) invia i log Docker via Vector v2 `http://10.10.20.12:6000` a `CT 103`; Remote Syslog nativo (`system.advanced.syslogservers` → `10.10.20.12:5514` UDP) invia i log host/kernel/ZFS.
- **Docker Compose Stack (`/mnt/stripe/truenas-docker`)**: Stack Docker permanente unificato per i container host TrueNAS (Media/Failover, Dozzle, Scrutiny, Homepage). Tutte le app del catalogo nativo TrueNAS (`ix-apps`) sono state migrate e decommissionate; `hermes-main` e `bifrost` girano H24 su `VM 101 mcp-host`.
- **NUT Server (UPS)**: Servizio UPS attivo in modalità Master (`10.10.20.50:3493`) per telemetria e broadcast di shutdown coordinato verso i nodi Proxmox. Monitoraggio sessioni TCP client con `HOSTSYNC 120` e soglia di sicurezza software al 40% di carica residua.
- **Identità Diagnostica Read-Only (`diag-ro`) & Hook `POSTINIT`**: Utente locale non-root e senza password `diag-ro` (`uid=3001`, `password_disabled: true`, `ssh_password_enabled: false`, `smb: false`, gruppo primario `diag-ro` + gruppo built-in `truenas_readonly_administrators` `id=41`/`gid=951` con ruolo `READONLY_ADMIN`), home `/mnt/stripe/homes/diag-ro` (`0700`), chiave SSH ed25519 dedicata (`secrets-sops/truenas-diag-ro.enc.yaml`) ristretta con `restrict,from="10.10.20.10"`, unico comando `sudo` senza argomenti `sudo_commands_nopasswd: ["/mnt/stripe/diag-bin/truenas-diag-root-probe \"\""]` (catena `/` → `/mnt` → `/mnt/stripe` → `diag-bin` → binario tutta `root:root 0755`, nessuna scrittura group/other; esteso in Piano B con `docker_containers`, `journal_err_35m` troncato/redatto e `prev_boot_shutdown` tri-stato, SHA-256 `1ea16ca184480153f60e60293a138153ee4a950a3326fad1723e7c67b5e73c23`). Provisionato e verificato idempotentemente da `scripts/truenas/diag-ro/provision_diag_ro.py` (`--check`/`--apply`/`--remove`), che controlla anche l'integrità SHA-256 dell'hook `POSTINIT` id `5` (`/mnt/oliraid/bin/check-sync-flood.py`, versionato in `scripts/truenas/postinit/check-sync-flood.py`).

## 4. Integrazione Kubernetes
Lo storage è collegato al cluster tramite il driver NFS CSI. I pod richiedono spazio tramite Persistent Volume Claims (PVC).

## Relazioni
- Fornitore di storage per: [[Talos_Cluster]] e [[Tdarr]].
- Backup gestiti tramite: Velero e PBS.
- Master NUT per: [[NUT_UPS]], PVE1, PVE2, PVE3.

## Note Operative: Vdev `special` di `oliraid`
- **Configurazione attuale**: `special_small_blocks=64K` — ridotta da 1M a 64K per prevenire la saturazione futura.
- **Azione in corso**: [[oliraid-expansion-special-vdev-evacuation]] — espansione geometrica del pool a 5 dischi ed evacuazione attiva dello Special VDEV tramite riscrittura globale di `arrdata`.
- **Struttura vdev special**: mirror SSD Enterprise da ~888 GiB (`/dev/sda` Intel D3-S4510 960GB `SSDSC2KB960G7R` serial `BTYS8484048G960CGN` + `/dev/sdb` HPE 960GB `MK000960GWUGH` serial `193223622E05`, entrambi su HBA SAS). Il precedente Crucial MX500 2 TB (`CT2000MX500SSD1`, serial `2308E6B092EE`) è stato rimosso da TrueNAS e spostato fisicamente su [[PVE_FW]] il `2026-12-26`.

## Evoluzione / Tensioni Note
- **Passaggio `bond0` da `LACP` a `FAILOVER` (2026-11-27)**: Nell'ambito di [[opnsense-proxmox-x710-migration]], `bond0` è stato convertito da `LACP 802.3ad` a `FAILOVER` (`active-backup`) rimuovendo `sharing 4` sullo Switch Extreme (`exos_demote_l3_and_truenas_failover.yml`). Questo elimina la dipendenza single-point-of-failure da Extreme in modalità `ECO` (consentendo spegnimento fisico di Extreme con failover `<1s` verso `pve-fw nic3` per TrueNAS e PBS) preservando comunque i 10G ASIC su Extreme Porta 8 quando Extreme è acceso.
