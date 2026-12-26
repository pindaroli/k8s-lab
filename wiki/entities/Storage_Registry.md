---
title: "Storage Registry (storage.json)"
last_updated: "2026-12-26"
confidence: "High"
tags:
  - "#storage"
  - "#core"
  - "#nfs"
provenance:
  - "storage.json"
---

# Storage Registry

Questo nodo del Wiki definisce le **regole** e la topologia dello storage condiviso nell'Homelab.

> [!WARNING]
> **SOURCE OF TRUTH**: I dati effettivi per i path e i mountpoint sono in `storage.json` (nella root del progetto). L'agente IA deve consultare e modificare `storage.json` per mappare nuovi volumi. Questo documento spiega la logica dietro l'allocazione.

## 1. Topologia Storage
Lo storage primario è fornito da [[TrueNAS]] tramite protocollo NFS.
Ci sono due pool principali:
- **`oliraid`**: Pool HDD primario, alta capacità. Usato per i media (`arrdata`), backup, musica classica e documenti a lungo termine.
  - **Dataset Trickplay (`oliraid/jellyfin-trickplay`)**: Dataset specializzato per i file `.bif` di Jellyfin configurato con **Recordsize: 1M**, **Compression: zstd**, **Atime: off** e **Quota: 500G**. Escluso dagli snapshot e dai backup di sistema.
- **`stripe`**: Pool NVMe ad alte prestazioni. Usato per cache K8s, transcodifica temporanea di [[Tdarr]] (`k8s-arr/tdarr-cache`), storage temporaneo qBittorrent (`qb_temp`) e libreria Steam/Games (`games`).
  - **Ottimizzazione qB Temp**: Dataset `stripe/qb_temp` configurato con **Recordsize: 16k** e **Sync: Disabled** per gestire burst di IOPS a 20 MB/s.
- **S3 Nativo TrueNAS (`s3d:3900`)**: Fornito direttamente da TrueNAS Scale su `10.10.50.50:3900` (piano storage dedicato K8s MTU 9000) e `10.10.20.50:3900` (piano LAN) per Velero, backup CNPG `postgres-main` e RAGFlow (`ragflow-docs`). MinIO e tutti i suoi residui su K8s sono stati dismessi il `2026-12-21`.

> [!NOTE]
## 2. Integrazione Kubernetes
Il [[Talos_Cluster]] accede allo storage tramite il CSI Driver NFS (Local Path Provisioner customizzato o mount diretti nei container).
I PersistentVolume (PV) e PersistentVolumeClaim (PVC) che richiedono grandi capacità o persistenza off-cluster devono essere mappati sulle share NFS di TrueNAS, prendendo i riferimenti esatti da `storage.json`.

## 3. Storage Locale Hypervisor (Proxmox PVE)
I nodi Proxmox mantengono dischi dedicati locali per il boot dell'hypervisor e i dischi virtuali delle VM/LXC:
- **PVE1**:
  - **Boot OS**: NVMe 512GB (`nvme0n1`) formattato in `ext4`/LVM (`pve-root` + `local-lvm`).
  - **VM Storage**: Crucial P3 Plus 1TB NVMe (`nvme1n1`) interamente dedicato al pool ZFS **`local-zfs-1tb`** (`ashift=12`, `compression=on`, `xattr=sa`, dataset `local-zfs-1tb/data` per le VM e nodi Talos).
- **PVE-FW** (migrato il `2026-12-26`, vedi [[pve-fw-sata-nvme-zfs-migration]]):
  - **Boot OS & Pool SATA**: Crucial MX500 2TB (`sda`, `CT2000MX500SSD1`, serial `2308E6B092EE`) con `pve-efi` (`1G` FAT32), `VG pve` (`127G`: `root` 96G + `swap` 8G via `pvmove`) e pool ZFS **`zfs-sata`** (`local-zfs-sata`, `1.64 TiB` liberi).
  - **VM/CT Storage (NVMe)**: Intel NVMe 512GB (`nvme0n1`, `SSDPEMKF512G8`, serial `BTHP9525074Q512C`) interamente dedicato al pool ZFS **`zfs-nvme`** (`local-zfs-nvme`, VM `100`, VM `101` + cloudinit, CT `102`).
  - **Tuning**: `zfs_arc_max=1073741824` (1.0 GiB), `ashift=12`, `autotrim=on`, `compression=lz4`, `atime=off`, `xattr=sa`, `dnodesize=auto`, protezione AHCI `00:17.0` in `/usr/local/sbin/pve-idle-power.sh`. Legacy `local-lvm` rimosso.

## Relazioni
- Governa: `storage.json`
- Fornito da: [[TrueNAS]], Proxmox Hypervisor
- Utilizzato da: [[Talos_Cluster]], [[Tdarr]], Servarr Stack.
