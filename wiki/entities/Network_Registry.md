---
title: "Network Registry (rete.json)"
last_updated: "2026-12-21"
confidence: "High"
tags:
  - "#network"
  - "#core"
  - "#dns"
provenance:
  - "rete.json"
  - "raw/zx310s-8t2xs/ZX310S-8T2XS.pdf"
  - "incidents/2026-08-22-vlan20-asymmetric-routing-l3-alignment.md"
  - "plans/opnsense-proxmox-x710-migration.md"
---

# Network Registry

Questo nodo del Wiki definisce le **regole** e la **governance** dell'architettura di rete.

> [!WARNING]
> **SOURCE OF TRUTH**: I dati effettivi risiedono in `rete.json` (nella root del progetto). L'agente IA e l'utente devono modificare `rete.json` per applicare cambiamenti reali. Questo documento serve per capire *come* e *perché* quei dati sono strutturati in quel modo.

## 1. Topologia VLAN e Routing L3 su OPNsense ([[opnsense-proxmox-x710-migration]])
L'infrastruttura è segmentata con routing L3 centralizzato sulla VM **[[OPNsense]]** (ospitata su [[PVE_FW]]) e switching L2 distribuito tra Horaco `ZX-310S-8T2XS`, GoodTop `GT-ST024M` e il **bridge software 10G VLAN-aware `vmbr1` su `pve2`** (Intel `X710-DA4` `NVM 9.59`, con doppio failover `active-backup` di `TrueNAS` e `pve1` su `pve-fw` — switch Extreme `X620-X10` dismesso il `2026-12-21`):
- **VLAN 10 (Server)**: `10.10.10.0/24`. Rete di management e server. Ospita le interfacce `vmbr1.10` di Proxmox (`pve1` `.11`, `pve2` `.21`, `pve-fw` `.31`), Corosync `link1` backup e la VM PBS (`10.10.10.100`). Gateway logico L3: `10.10.10.1` (`opt1` su OPNsense).
- **VLAN 20 (Client/K8s)**: `10.10.20.0/24`. Rete operativa. Ospita le interfacce primarie `eth0` del [[Talos_Cluster]], i dispositivi personali/client e [[TrueNAS]] (`10.10.20.50` su `enp1s0f1np1` MTU 1500 diretto su `pve-fw nic3` H24, `bond0` dismesso il `2026-12-21` con Fase 6A). Gateway logico L3: `10.10.20.1` (`opt2` su OPNsense). Servizio DHCP gestito nativamente da Kea DHCPv4 su OPNsense `opt2`.
- **Piano Storage K8s `vmbr50` (MTU 9000)**: `10.10.50.0/24` (L2 isolato senza gateway). Bridge dedicati `vmbr50` su `pve2` (`enp1s0f2np2` ↔ TrueNAS `enp1s0f0np0` + `enp1s0f3np3` ↔ `pve1 nic3`) e `pve1` (`nic3`). Ospita [[TrueNAS]] `10.10.50.50/24` (NFS + S3 `s3d:3900`) e `eth1` di [[Talos_Cluster]] (`cp-01` `.141`, `cp-02` `.142`, `cp-03` `.143`). Throughput simultaneo dual-stream verificato: **19,06 Gbps aggregati** (`9,20` Mac Studio MTU 1500 + `9,86` K8s MTU 9000, `pve2` CPU `97,24% idle`).
- **VLAN 40 (IP Streamer / KVM)**: `10.10.40.0/24`. Rete isolata a bassissima latenza per lo streaming video multicast KVM (AV Access 4KIP100) via collegamento diretto `GoodTop P5 ↔ Horaco P10`.
- **VLAN 99 (OOB Management)**: `192.168.100.0/24`. Rete Out-of-Band su ASIC Horaco e Corosync `link0` primario (`knet_link_priority: 200`) per `pve-fw` (`100.2`), `pve1` (`100.11`, DNS `pve1-oob`), `pve2` (`100.21`, DNS `pve2-oob`), OPNsense (`100.1`), TrueNAS (`100.50`, DNS `truenas-oob`) e `mac-studio` (`100.99`, DNS `mac-oob`).
- **VLAN 100 (WAN Eolo)**: Isolata esclusivamente tra Horaco Porta 6 (`Bridge ID 4 Drop Untagged`, `SglTag Ext 100 → Bridge 3`), Horaco Porta 9 (`nic1` di `pve-fw`) e la NIC WAN `vtnet1` della VM OPNsense (`128.116.132.183/28`).
- **Transit**: `192.168.2.0/24`. Rete di gestione switch e DNS Unbound (`192.168.2.254` OPNsense `opt4`, `192.168.2.2` GoodTop, `192.168.2.3` Horaco).
- **DNS Primario Lab**: `192.168.2.254` (Unbound su OPNsense).

## 2. Regola d'Oro del DNS (Explicit Mapping)
Nel paradigma GEMINI, **non utilizziamo record wildcard (`*.pindaroli.org`) per il traffico interno**.
Ogni volta che si crea un nuovo servizio (es. `nuovo-servizio.pindaroli.org`) ed è gestito da [[Traefik]], DEVE essere aggiunto esplicitamente in `rete.json` sotto il nodo del load balancer.

### Flusso di Automazione (Ansible)
1. Si modifica `rete.json` aggiungendo l'alias.
2. Si esegue il playbook: `ansible-playbook ansible/playbooks/opnsense_sync_dns.yml`.
3. Ansible legge `rete.json` e istruisce **Unbound** su [[OPNsense]] a creare i record di tipo A per risolvere l'indirizzo localmente, evitando il routing su IP pubblici (Split-Horizon).

## 3. Filtraggio DNS (AdBlock / DNSBL)
Il Network Registry contiene anche la lista centralizzata dei domini di tracciamento e telemetria da bloccare in OPNsense tramite wildcard.
- **Percorso**: `opnsense.outbound.blocked-domain`
- **Gestione**: I domini vengono applicati tramite il playbook `ansible/playbooks/opnsense_adblock_automation.yml`.

## 4. Procedure di Backup Configurazione Dispositivi

Per garantire la resilienza e facilitare il disaster recovery, le configurazioni dei dispositivi di rete gestiti devono essere salvate prima di ogni manutenzione fisica in `/Users/olindo/devices-backup/`.

### A. Switch Core Extreme Networks (X620-X10) — DISMESSO (`2026-12-21`)
*   Dismesso nell'ambito di [[extreme-decommission-pve2-x710-da4]] (ultimo dump salvato in `/Users/olindo/devices-backup/extreme-x620-running-2026-12-21.cfg`). Storico automazione EXOS: [[Ansible_Extreme_EXOS]].

### B. Switch Managed GoodTop (GT-ST024M) e Horaco (ZX-310S-8T2XS)
*   **IP Gestione**: `192.168.2.2` (GoodTop Letto) e `192.168.2.3` (Horaco Server - Sala Server) (VLAN 1).
    *   *Nota*: Lo switch Horaco ZX-310S-8T2XS (`192.168.2.3`) opera con porte OOB (Porte 1..5 Access PBID 1 / VLAN 99), WAN Eolo (Porta 6 `Bridge ID 4 Drop Untagged` + `SglTag Ext 100 → Bridge 3`), IP Streamer (Porta 8 Access PBID 2 / VLAN 40), Trunk 10G verso `pve-fw` `nic1` (Porta 9) e Trunk 10GBASE-T diretto verso `GoodTop Letto` P5 (Porta 10).
*   **Architettura Switch Horaco**: Configurato tramite `Bridge ID` + mapping bidirezionale `SglTag` su `Tagged VLAN` su Porte 9 e 10: `Bridge ID 1` (VLAN 99), `Bridge ID 2` (VLAN 40), `Bridge ID 3` (VLAN 100, solo P6/P9), `Bridge ID 5` (VLAN 10), `Bridge ID 6` (VLAN 20), `Bridge ID 7` (VLAN 30). *(Nota tecnica: le VLAN 10/20/30 richiedono espliciti `SglTag` su entrambe le porte 9 e 10 per il forwarding bidirezionale sul silicio ZX-310S).*
*   **Procedura Web GUI**:
    1. Andare in `System Tools` -> `Backup/Restore Configuration`.
    2. Cliccare su **`Backup`** per scaricare il file di configurazione `.bin`.

### C. Access Point Cudy AP11000
*   **IP Gestione**: `10.10.20.103` (VLAN 20)
*   **Procedura Web GUI**:
    1. Andare in `System` (o `System Tools`) -> `Backup & Restore`.
    2. Cliccare su **`Backup`** per scaricare la configurazione.

## 5. Workstation macOS Censite (VLAN 20)
*   **`olindo-macstudio` (`mac_studio`)**: Mac Studio M2 Ultra — Ethernet `10.10.20.100` (`a4:fc:14:10:5b:80`, Trunk GoodTop P6), Wi-Fi `10.10.20.101`, OOB VLAN 99 `192.168.100.99`, Transit VLAN 1 `192.168.2.99`.
*   **`macfreud`**: MacBook Air M4 (`Mac16,12`, 16 GB) — Wi-Fi `en0` `10.10.20.102` (MAC hardware `2c:ca:16:3d:13:4c`, reservation Kea DHCPv4 + Unbound `macfreud.pindaroli.org`, Private Wi-Fi Address Off). Censito in `ansible/inventory.ini` (`[macfreud]`, gruppo padre `[macos]`) con scambio chiavi SSH bidirezionale verso `olindo-macstudio`.

## Relazioni
- Governa: `rete.json`
- Letto da: Automazioni Ansible.
- Impatta: [[OPNsense]], [[Traefik]], [[Talos_Cluster]], [[Ansible_Extreme_EXOS]].
