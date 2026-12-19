---
title: "PVE-FW (Proxmox Stand-Alone Firewall Host)"
last_updated: "2026-12-12"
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

# PVE-FW (`pve-fw.pindaroli.org` / `192.168.100.2`)

Host hypervisor **Proxmox VE 9.3.1** (Debian 13 Trixie, kernel `7.0.14-30-pve`) **stand-alone** (non appartenente al cluster `pve1/2/3`), dedicato all'esecuzione della VM `100` ([[OPNsense]]) e al bridging VLAN-aware 10G per garantire continuità L2/L3 e WAN anche con lo Switch Extreme spento.

## 1. Hardware & Storage
- **CPU / Board / RAM**: Intel Core i3-12100 (4C/8T), MSI PRO H610M-E DDR4, 16 GB DDR4.
- **Storage**: NVMe `476.9 GB` (`SSDPEMKF512G8 NVMe INTEL 512GB`), partizionamento `ext4` + LVM-thin (`local` + `local-lvm`).
- **Backup**: Storage `pbs-truenas` (`10.10.10.100`, datastore `pbs-store`) con token dedicato `root@pam!pve-fw` e job snapshot giornalieri `backup-opnsense-daily` (`03:00`, VM `100`) e `backup-mcp-host-daily` (`03:15`, VM `101`).

## 2. Rete & Bridge VLAN-Aware (`vmbr0` / `vmbr1`)
- **`vmbr0` (OOB isolata)**: su `nic0` (Realtek RTL8111H onboard, `34:5a:60:d9:9d:13`), IP statico `192.168.100.2/24`, gateway `192.168.100.1`, attestata su `switch-25g-server` Porta 4 (VLAN 99). Totalmente isolata da `vmbr1`.
- **`vmbr1` (Bridge VLAN-aware 10G)**: su **Intel X710-DA4 (`8086:1572`, driver `i40e`)**:
  - `nic1` (`3c:fd:fe:a1:42:d8`) → Horaco Porta 9 (`bridge-vids 1 10 20 30 99 100`, `pvid 1`).
  - `nic2` (`3c:fd:fe:a1:42:d9`) → Extreme Porta 9 (`bridge-vids 1 10 20 30 99`, `pvid 1`, **NO VLAN 100**).
  - `nic3` (`3c:fd:fe:a1:42:da`) → [[TrueNAS]] `enp1s0f1np1` failover (`bridge-vids 10 20`, `pvid 20`, **NO VLAN 100**).
  - `nic4` (`3c:fd:fe:a1:42:db`) → Spare (spenta amministrativamente).

## 3. Carichi Ospitati
- **VM `100` (`opnsense`, OPNsense 26.7)**: `onboot=1`, `startup order=1`, 4 vCPU `host`, 6 GB RAM, 40 GB ZFS. `vtnet0` su `vmbr1` (`trunks=1;10;20;30;99`), `vtnet1` su `vmbr1` (`tag=100` Eolo WAN).
- **VM `101` (`mcp-host`, Debian 13 Trixie)**: `onboot=1`, `startup order=2,up=20`, 4 vCPU `host`, 5 GB RAM (`5120 MB`), 50 GB LVM-thin (`local-lvm`, `discard=on,ssd=1`). `eth0` su `vmbr1` (`tag=20`, IP statico `10.10.20.10/24`). Ospita permanentemente H24 la flotta server MCP, `homelab-executor` (`:2222` SSH + `/executor`), **`bifrost` (`:4000`, AI & MCP Gateway mode-aware)**, `bge-m3-embed` (`cpus: "2.0"`) e `mcp-traefik` (`:8100` + `:443`).

## Relazioni Architetturali
- Ospita: [[OPNsense]], [[MCP_Platform]] (`VM 101` `mcp-host`)
- Integrato con: [[Network_Registry]], [[TrueNAS]], [[Homepage]].
- Piano di Origine: [[opnsense-proxmox-x710-migration]].
