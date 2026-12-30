---
title: "PVE-FW (Proxmox Firewall & Quorum Host)"
last_updated: "2026-12-29"
confidence: "High"
tags:
  - "#proxmox"
  - "#firewall"
  - "#opnsense"
  - "#network"
provenance:
  - "rete.json"
  - "plans/opnsense-proxmox-x710-migration.md"
---

# PVE-FW (`pve-fw.pindaroli.org` / `192.168.100.2` / `10.10.10.31`)

Host hypervisor **Proxmox VE 9.3.1** (Debian 13 Trixie, kernel `7.0.14-30-pve`) membro del cluster **`HomeLab`** (con `pve1` e `pve2`, **`quorum_votes=3`** su 5 voti totali → resta quorate da solo in `ECO`/`OFF`). Dedicato a VM `100` ([[OPNsense]]), VM `101` (`mcp-host`), CT `102` (`antigravity`) e al bridging VLAN-aware 10G.

## 1. Hardware & Storage
- **CPU / Board / RAM**: Intel Core i3-12100 (4C/8T), MSI PRO H610M-E DDR4, 16 GB DDR4.
- **Storage** (layout definitivo post-migrazione `2026-12-26`, vedi [[pve-fw-sata-nvme-zfs-migration]]):
  - **SATA (`sda`, boot Proxmox VE + `zfs-sata`)**: Crucial MX500 `2.00 TB` / `1.82 TiB` (`CT2000MX500SSD1`, serial `2308E6B092EE`, firmware `M3CR045`, by-id `ata-CT2000MX500SSD1_2308E6B092EE`, SATA 6.0 Gbps su AHCI `00:17.0` `ata8`). Partizioni: `sda1` (`pve-bios` 1007K), `sda2` (`pve-efi` 1G FAT32 `PVE-EFI`, GRUB `--bootloader-id=proxmox --force-extra-removable`, `BootCurrent: 0000` `PARTUUID=1f713090-71aa-4673-9d5e-320357283473`), `sda3` (`pve-lvm` 127G, `VG pve` con `root` 96G + `swap` 8G via `pvmove`), `sda4` (`pve-zfs-sata` ~1.73 TiB → pool **`zfs-sata`**, storage **`local-zfs-sata`** + dataset `zfs-sata/vzdump` esposto come storage Proxmox **`local-sata-dump`** con `is_mountpoint 1`). Ospita il disco `scsi1` (20G, `backup=0`) di VM `101` per L1 `/opt/hermes-backup` e gli archivi `vzdump` settimanali locali di VM `101` (gestito da `ansible/playbooks/infrastructure/pve_fw_hermes_backup.yml`). SMART `PASSED` (`87%` vita residua, `0` blocchi riallocati/pending, `UDMA_CRC_Error_Count=3852` storico invariato).
  - **NVMe (`nvme0n1`, `zfs-nvme` VM/CT)**: `476.9 GiB` (`SSDPEMKF512G8 NVMe INTEL 512GB`, serial `BTHP9525074Q512C`, by-id `nvme-SSDPEMKF512G8_NVMe_INTEL_512GB_BTHP9525074Q512C`), intero disco dedicato al pool ZFS **`zfs-nvme`** (storage Proxmox **`local-zfs-nvme`**, `ashift=12`, `autotrim=on`, `compression=lz4`, `atime=off`, `xattr=sa`, `dnodesize=auto`, `sparse=1`, `blocksize=16k`). Legacy `local-lvm` rimosso.
  - **Tuning ZFS & Stabilità SATA AHCI**: `zfs_arc_max=1073741824` (**1.0 GiB**, persistente in `/etc/modprobe.d/zfs.conf` e attivo live). Protezione controller SATA AHCI `0000:00:17.0` (`0x0106*`) aggiunta in `/usr/local/sbin/pve-idle-power.sh` (`power/control=on` + `link_power_management_policy=max_performance` su `host4`–`host7`, zero modifiche BIOS).
- **Backup**: Storage cluster **`pbs`** (`10.10.10.100`, datastore `pbs-store`, `nodes pve1,pve2,pve-fw`) con job snapshot giornalieri `backup-opnsense-daily` (`03:00`, VM `100`), `backup-mcp-host-daily` (`03:15`, VM `101`) e `backup-antigravity-daily` (`03:30`, CT `102`, **in pausa** `enabled=0`); inoltre storage locale indipendente da TrueNAS **`local-sata-dump`** (`/zfs-sata/vzdump`, `is_mountpoint 1`) con job settimanale `backup-mcp-host-sata-weekly` (`sun 04:00`, VM `101`, `mode snapshot`, `compress zstd`, `keep-last=4`).

## 2. Rete & Bridge VLAN-Aware (`vmbr0` / `vmbr1`)
- **`vmbr0` (OOB isolata)**: su `nic0` (Realtek RTL8111H onboard, `34:5a:60:d9:9d:13`), IP statico `192.168.100.2/24`, gateway `192.168.100.1`, attestata su `switch-25g-server` Porta 4 (VLAN 99). Totalmente isolata da `vmbr1`.
- **`vmbr1` (Bridge VLAN-aware 10G)**: su **Intel X710-DA4 (`8086:1572`, driver `i40e`, `NVM 9.59` `0x80010710` `2.4157.0`, `ASPM L1 Enabled`)**:
  - `nic1` (`3c:fd:fe:a1:42:d8`) → Horaco Porta 9 (`bridge-vids 1 10 20 30 99 100`, `pvid 1` — unico link con VLAN 100).
  - `nic2` (`3c:fd:fe:a1:42:d9`) → `pve2 P1` (`enp1s0f0np0`, `bridge-vids 10 20`, **NO VLAN 1, NO VLAN 100**).
  - `nic3` (`3c:fd:fe:a1:42:da`) → [[TrueNAS]] `enp1s0f1np1` failover (`bridge-vids 10 20`, `pvid 20`, **NO VLAN 100**).
  - `nic4` (`3c:fd:fe:a1:42:db`) → `pve1 nic2` failover (`bridge-vids 10 20`, **NO VLAN 1, NO VLAN 100**).
- **`vmbr1.10`**: IP statico `10.10.10.31/24` (nessun gateway; Corosync `link1` backup VLAN 10 + accesso PBS `10.10.10.100` in `FULL`/`ECO`).
- **Corosync dual-ring `knet` (`config_version: 17`)**: `link0` primario VLAN 99 OOB (`192.168.100.2`, priority `200`) + `link1` backup VLAN 10 10G (`10.10.10.31`, priority `100`).

## 3. Carichi Ospitati
- **VM `100` (`opnsense`, OPNsense 26.7)**: `onboot=1`, `startup order=1`, 4 vCPU `host`, `cpuunits=4096`, 6 GB RAM, 40 GB ZFS (`local-zfs-nvme`, `discard=on,iothread=1,ssd=1`) + `efidisk0` (`local-zfs-nvme`). `vtnet0` su `vmbr1` (`trunks=1;10;20;30;99`), `vtnet1` su `vmbr1` (`tag=100` Eolo WAN).
- **VM `101` (`mcp-host`, Debian 13 Trixie)**: `onboot=1`, `startup order=2,up=20`, 4 vCPU `host`, `cpuunits=500`, 5 GB RAM (`5120 MB`) + swapfile `2 GB` (`vm.swappiness=10`), `scsi0` 50 GB ZFS (`local-zfs-nvme`, `discard=on,ssd=1`) + `scsi1` 20 GB ZFS (`local-zfs-sata`, `discard=on,ssd=1,backup=0`, `ext4` montato su `/opt/hermes-backup` via UUID) + `ide2` cloudinit (`local-zfs-nvme`). `eth0` su `vmbr1` (`tag=20`, IP statico `10.10.20.10/24`). Ospita permanentemente H24 la flotta server MCP (incluso `ragflow-mcp:1.1.0` standalone read-only con snapshot SQLite `/opt/mcp-fleet/ragflow-ro/ragflow.db` da 44 MB aggiornato via SSH `ForceCommand` `receive-snapshot.sh`), `homelab-executor` (`2.0.0`, `EXECUTOR_PROFILE=ro`, immagine pinnata senza `sshd :2222` né `secrets-sops/`, HTTP `/executor` eseguito come `executor-ro` UID `1001` con `tmpfs /home/executor-ro`, segreti `:ro` in `/opt/mcp-fleet/secrets/executor-ro:/run/profile-secrets:ro`, bearer token RO, solo tool in profilo `ro` e Streamable HTTP `/mcp`), **`bifrost` (`:4000`, `mem_limit: 1024m`, AI & MCP Gateway mode-aware con client `executor_ro`)**, **`hermes-main` (pinnato per `RepoDigest`, `:9119`, `mem_limit: 2048m`, mount `/opt/hermes/dist:/opt/dist:ro`, backup orario `hermes-backup.timer` su `/opt/hermes-backup` SATA con esclusione `.env` e shared lock `diag/.diag.lock`, profilo `default` LAN + Profile Distribution GitOps `telegram-ro` `v2.0.0` con `diag/truenas/`, 16 `agent.disabled_toolsets`, MCP `history`/`notes` `stdio`, `platform_toolsets.cron: [history]` e cron `truenas_tick.py`/`truenas_digest.py`/`anomaly-analyst`/`daily-analyst`)** e `mcp-traefik` (`:8100`, `:8101` + `:443`).
- **CT `102` (`antigravity`, Debian 13 Trixie)**: **standby (`stopped`) dal `2026-12-25`**, `onboot=0`, `startup order=3,up=30`, 2 vCPU, `cpuunits=200`, 4 GB RAM, 25 GB ZFS (`local-zfs-nvme`). `eth0` su `vmbr1` (`tag=20`, IP statico `10.10.20.11/24`). Daemon headless `agy remote-control`; configurazione, rootfs, firewall e `backup-antigravity-daily` (in pausa) preservati per riattivazione rapida.
- **CT `103` (`monitoring`, Debian 13 Trixie)**: **active H24**, `onboot=1`, `startup order=3`, 1 vCPU, `1024 MB` RAM, `512 MB` swap, 20 GB ZFS (`local-zfs-nvme`). Dual-homed: `net0` su `vmbr1` (`tag=20`, `10.10.20.12/24`, gw `10.10.20.1`, `firewall=1`) + `net1` su `vmbr1` (`tag=10`, `10.10.10.32/24`, no gw, `firewall=1`). Ospita `vmsingle` (`127.0.0.1:8428`, `14d`, `-memory.allowedBytes=320MB`, `MemoryMax=480M`), `vmagent` (`127.0.0.1:8429`, dual-write locale + `https://vmsingle-internal.pindaroli.org/api/v1/write`, `-remoteWrite.rateLimit=2097152`), `prometheus-pve-exporter` (`127.0.0.1:9221`, `PVEAuditor`, CA `/etc/pve-exporter/pve-root-ca.pem`), `vmauth` (`10.10.20.12:8427`, Bearer Token RO) e **Hub `vector.service` (`v0.64.0`, `VECTOR_THREADS=1`, `MemoryMax=256M`, TCP `:6000` Vector v2 da TrueNAS/`mcp-host`, UDP `:5514` syslog da OPNsense/TrueNAS/`pve-fw`/`pve1`/`pve2`, VRL `filterlog` a 3 livelli, disk buffer `1 GB` `drop_newest` verso `https://vlogs-internal.pindaroli.org/insert/jsonline`)**. Firewall `/etc/pve/firewall/103.fw` strict (`IN DROP`, `OUT DROP` allow-list). Gestito via `ansible/playbooks/infrastructure/pve_fw_monitoring_ct103.yml` (tag `ct103`, `firewall`, `stack`, `logs`). `rsyslog` host attivo su `pve-fw`, `pve1`, `pve2` (`/etc/rsyslog.d/99-victorialogs.conf` → `@10.10.10.32:5514`).

## 4. Hardening & Proxmox Firewall (`CT 102`)
- **Backend & Scope Cluster (`2026-12-23`)**: `pve-firewall` attivo con backend `iptables` (`/etc/pve/firewall/cluster.fw`: `enable: 1`, `policy_in: ACCEPT`, `policy_out: ACCEPT`; `/etc/pve/nodes/pve-fw/host.fw`: `enable: 0`, `nf_conntrack_allow_invalid: 1` — richiesto in `host.fw`, non in `cluster.fw`, per evitare drop conntrack sui flussi VLAN/hairpin di OPNsense).
- **Firewall Esclusivo `CT 102` (Fase 1 + Fase 2, `2026-12-23`)**: `firewall=1` applicato **solo** su `net0` di `CT 102` (`fwbr102i0`; `VM 100` OPNsense e `VM 101` `mcp-host` restano fuori da `fwbr`). `/etc/pve/firewall/102.fw`:
  - `policy_in: DROP`, `policy_out: DROP`, `ipfilter: 1`, `macfilter: 1`, `ndp: 0`, `radv: 0`.
  - IPSET `mgmt-clients`: `10.10.20.100`, `10.10.20.101`, `10.10.20.102`, `192.168.100.99`, `10.10.90.0/24` (WireGuard VPN) autorizzati solo per `22/tcp` e `icmp`.
  - **Egress Allow-List (`OUT`)**: `192.168.2.254:53` (UDP/TCP), `10.10.20.10:8101/tcp` (MCP Bifrost filtrato), `10.10.20.55:6443/tcp` (K8s API VIP), `10.10.20.141-143:50000/tcp` (Talos API); `OUT DROP` RFC1918 (`10.0.0.0/8`, `192.168.0.0/16`, `172.16.0.0/12`); poi `OUT ACCEPT` Internet pubblico `443/tcp` e `22/tcp`.
- **Hardening Locale `CT 102` & Isolamento Control Plane (Opzione B)**: OpenSSH `/etc/ssh/sshd_config.d/00-hardening.conf` su `ssh.service` (`ssh.socket` disabilitato, `AllowUsers olindo`, solo `publickey`), `known_hosts` pulito per `10.10.10.31`, rimozione `sudo NOPASSWD`, rimozione `~/.config/sops/age/keys.txt` (copia verificata su Mac Studio), revoca chiave `olindo@antigravity` per blob esatto su `mcp-host` (`10.10.20.10`), `pbs` (`10.10.10.100`) e cluster Proxmox (`/etc/pve/priv/authorized_keys`, symlink confermato da `/root/.ssh/authorized_keys`). Nessuna chiave `root` Proxmox su `CT 102`; gestione remota riservata a WireGuard OPNsense (`10.10.90.0/24`).

## Relazioni Architetturali
- Ospita: [[OPNsense]], [[MCP_Platform]] (`VM 101` `mcp-host`)
- Integrato con: [[Network_Registry]], [[TrueNAS]], [[Homepage]].
- Piano di Origine: [[opnsense-proxmox-x710-migration]].
