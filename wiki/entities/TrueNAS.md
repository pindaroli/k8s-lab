---
title: "TrueNAS (Storage & Management)"
last_updated: "2026-12-21"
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
- **Hardware**: Bare Metal dedicato (AMD Ryzen 5 PRO 5650G, ASRock X570M Pro4, 48GB ECC [2x16GB + 2x8GB DDR4 @ 2400 MT/s], Intel X710-DA2 Dual 10G).
- **IP & Split 20 Gbps (Fase 6A, `2026-12-21` — `bond0` dismesso)**:
  - **LAN / Client / PBS / `ECO` (`enp1s0f1np1`, MTU 1500)**: `10.10.20.50/24`, gateway `10.10.20.1` ([[OPNsense]]), attestata direttamente su [[PVE_FW]] Intel X710 Porta 3 (`nic3`, PVID 20 + tagged 10). Ospita `vlan10` per la VM PBS (`10.10.10.100`), Docker, Mac Studio SMB e traffico `ECO` H24 con zero failover.
  - **Storage Dedicato K8s (`enp1s0f0np0`, MTU 9000)**: `10.10.50.50/24` (no gateway, L2 diretto su `vmbr50`), attestata su `pve2` Intel X710-DA4 Porta 3 (`enp1s0f2np2`). Serve tutti i mount NFS di [[Talos_Cluster]] e il backend S3 `s3d` su `10.10.50.50:3900` (attivo in `FULL`).
  - *Nota storica*: lo script `POSTINIT` ID `4` (`bond0 updelay=30000`) è stato disabilitato allo scioglimento di `bond0`.
  - L'host non ha un indirizzo sulla VLAN 10; la VM PBS è attaccata a `vlan10` (tag 10, senza IP sull'host) e resta `10.10.10.100`.
- **IP OOB**: `192.168.100.50` (VLAN 99 OOB 2.5G, `enp8s0`)
- **OS**: TrueNAS SCALE 27.0.0 (Debian-based).
- **RAM & Gestione Memoria (ZFS ARC Tuning)**: Host dotato di 48 GB di RAM (senza swap). Per prevenire la saturazione della memoria da parte dell'ARC e proteggere i 17 container Docker e la VM PBS dall'OOM killer, il parametro `zfs_arc_max` è configurato in modo permanente tramite tunable TrueNAS (`midclt call tunable.create` ID 1) a **24 GiB** (`25769803776` bytes). Questo garantisce permanentemente ~24 GB di RAM disponibile (> 25% MemAvailable) per Docker, PBS e processi host, eliminando alla radice l'allarme di low memory in [[Hermes_Agent]] anche durante picchi di carico (Rif: [[2026-10-25-truenas-zfs-arc-memory-starvation-hermes-warning]]).
- **UPS**: Master NUT. Il cavo USB dell'UPS Tecnoware Exa 1000 è attestato fisicamente su TrueNAS (Vendor ID `0665:5161`). Driver `nutdrv_qx`, soglia software 40% (`ignorelb`), `HOSTSYNC: 120`.

## 2. Pool e Dataset
- **oliraid**: Pool principale RAID-Z2 (5 HDD da 14-16TB) + Special VDEV Mirror (2 SSD da 960GB/2TB) per metadati/small blocks.
  - Path Media: `/mnt/oliraid/arrdata/media`
  - Path Classical: `/mnt/oliraid/arrdata/classical`
  - Path PBS Store: `/mnt/oliraid/pbs-store`
  - Path Time Machine: `/mnt/oliraid/Time-Machine`
- **stripe**: Pool ad alte prestazioni (NVMe) utilizzato per cache, database e storage temporaneo.
  - Path Cache: `/mnt/stripe/k8s-arr`
  - Path qB Temp: `/mnt/stripe/qb_temp` (Ottimizzato: Recordsize 16k, Sync: Disabled).

## 3. Servizi e Condivisioni
- **NFS**: Utilizzato per montare lo storage sul [[Talos_Cluster]] e sui nodi esterni come il Mac Studio.
- **SMB**: Utilizzato per l'accesso amministrativo da Windows/macOS.
- **S3 Object Storage Nativo (TrueNAS 27)**: Servizio integrato `s3d` su OpenZFS (dual listener **`10.10.20.50:3900`** + **`10.10.50.50:3900`**, HTTP, `region=""` wildcard), `managed_root_dataset: stripe/s3` (`compression=zstd`, `dnodesize=auto`), con snapshot ricorsivo orario (Task `#6`, `1 WEEK`) e replica automatica su `oliraid/backup-stripe` (Replication Task `#3`). Buckets: `postgres-wal`, `velero`, `ragflow-docs` (ex container Docker Garage dismesso). Endpoint CNPG, Velero BSL e RAGFlow `minio` puntano a `http://10.10.50.50:3900` (`vmbr50` MTU 9000).
- **Monitoraggio Dischi (Scrutiny)**: Container `scrutiny` v0.9.5-omnibus in `docker-compose.yaml` (dataset `/mnt/stripe/truenas-docker/scrutiny`), porte 31054 (WebUI/API) e 31055 (InfluxDB). Monitora tutti i dischi SATA e NVMe.
- **Docker Compose Stack (`/mnt/stripe/truenas-docker`)**: Stack Docker permanente unificato per tutti i container host (Media/Failover, Hermes/Bifrost, Dozzle, Scrutiny, Homepage). Tutte le app del catalogo nativo TrueNAS (`ix-apps`) sono state completamente migrate e decommissionate.
- **NUT Server (UPS)**: Servizio UPS attivo in modalità Master (`10.10.20.50:3493`) per telemetria e broadcast di shutdown coordinato verso i nodi Proxmox. Monitoraggio sessioni TCP client con `HOSTSYNC 120` e soglia di sicurezza software al 40% di carica residua.

## 4. Integrazione Kubernetes
Lo storage è collegato al cluster tramite il driver NFS CSI. I pod richiedono spazio tramite Persistent Volume Claims (PVC).

## Relazioni
- Fornitore di storage per: [[Talos_Cluster]] e [[Tdarr]].
- Backup gestiti tramite: Velero e PBS.
- Master NUT per: [[NUT_UPS]], PVE1, PVE2, PVE3.

## Note Operative: Vdev `special` di `oliraid`
- **Configurazione attuale**: `special_small_blocks=64K` — ridotta da 1M a 64K per prevenire la saturazione futura.
- **Azione in corso**: [[oliraid-expansion-special-vdev-evacuation]] — espansione geometrica del pool a 5 dischi ed evacuazione attiva dello Special VDEV tramite riscrittura globale di `arrdata`.
- **Struttura vdev special**: mirror SSD da 888 GiB (`/dev/sdf` Intel D3-S4510 960GB + `/dev/sdh` Crucial MX500 2TB con partizione da 892 GiB).

## Evoluzione / Tensioni Note
- **Passaggio `bond0` da `LACP` a `FAILOVER` (2026-11-27)**: Nell'ambito di [[opnsense-proxmox-x710-migration]], `bond0` è stato convertito da `LACP 802.3ad` a `FAILOVER` (`active-backup`) rimuovendo `sharing 4` sullo Switch Extreme (`exos_demote_l3_and_truenas_failover.yml`). Questo elimina la dipendenza single-point-of-failure da Extreme in modalità `ECO` (consentendo spegnimento fisico di Extreme con failover `<1s` verso `pve-fw nic3` per TrueNAS e PBS) preservando comunque i 10G ASIC su Extreme Porta 8 quando Extreme è acceso.
