---
title: "OPNsense (Firewall & Gateway)"
last_updated: "2026-12-23"
confidence: "High"
tags:
  - "#network"
  - "#core"
  - "#opnsense"
  - "#proxmox"
provenance:
  - "homelab_notebooklm.md"
  - "incidents/2026-05-03-dns-split-horizon-conflict.md"
  - "incidents/2026-05-16-dnsbl-automation-payload-mismatch.md"
  - "incidents/2026-08-22-vlan20-asymmetric-routing-l3-alignment.md"
  - "plans/opnsense-proxmox-x710-migration.md"
---

# OPNsense (Gateway & Security)

Il nodo OPNsense è il cuore della sicurezza, del routing L3 inter-VLAN, del DHCP Kea e della risoluzione DNS della rete locale.

## 1. Dettagli di Rete & Routing L3
- **Interfaccia WAN (`vtnet1`, tag `100` su `vmbr1`)**: IP statico Eolo `128.116.132.183/28` (gateway `128.116.132.184`).
- **Gateway VLAN L3 nativi su OPNsense** *(dalla migrazione [[opnsense-proxmox-x710-migration]])*:
  - **`opt1` (`vtnet0_vlan10`, `LAN_SERVER`)**: `10.10.10.1/24`
  - **`opt2` (`vtnet0_vlan20`, `LAN_CLIENT`)**: `10.10.20.1/24`
  - **`opt3` (`vtnet0_vlan30`, `LAN_IOT`)**: `10.10.30.1/24`
  - **`opt4` (`vtnet0`, `TRANSIT`)**: `192.168.2.254/24` (DNS primario lab e management switch)
  - **`lan` (`vtnet0_vlan99`, `ADMIN_LAN`)**: `192.168.100.1/24` (OOB management)
- **Hostname Accesso Diretto**: `https://opnsense.pindaroli.org` (`192.168.100.1`).
- **Ruolo DNS**: Autorevole per il dominio interno (`pindaroli.org`). Fornisce risoluzione Split-Horizon su `192.168.2.254`.
- **Indipendenza da Switch Extreme**: Lo Switch Extreme X620-X10 è stato demoted a puro L2 (nessun SVI su VLAN 10/20 né `bootprelay`); `SWITCH_L3_GW` e le rotte statiche verso `10.10.10.0/24` e `10.10.20.0/24` sono stati rimossi.
- **Policy NAT Reflection (Opzione 3B, `2026-12-22`)**:
  - `disablenatreflection = yes` (globale disabilitata di default) + `enablenatreflectionhelper = yes` (`Automatic outbound NAT for Reflection` attivo).
  - La reflection si abilita **solo per-rule** sui Port Forward (`natreflection = purenat`, attualmente `Traefik Ingress HTTPS` e `olilab-worker SSH`); **vietato** aggiungere regole Outbound NAT manuali su `opt2` per la reflection (vedi [[opnsense-nat-reflection-and-proxmox-nfs-alignment]]).

## 2. Configurazione DNS (Unbound)
Il servizio Unbound gestisce la risoluzione interna per evitare l'uso di DNS pubblici per i record locali.
- **Interfacce Attive**: `lan, opt1, opt2, opt3, opt4`.
- **Local Zone Type**: Impostato su `transparent` per permettere la coesistenza di record locali e fallback pubblici.
- **Access Lists (ACL)**:
  - Affinché i pod Kubernetes, i client e la VPN WireGuard possano risolvere i nomi, le subnet `10.244.0.0/16`, `10.10.10.0/24`, `10.10.20.0/24`, `192.168.100.0/24` e `10.10.90.0/24` sono esplicitamente inserite nelle ACL con policy `Allow` (`VLANs_Allow`).
  - Tensioni Note: In passato l'assenza di questa ACL ha causato il blocco delle richieste provenienti dal [[Talos_Cluster]] (Vedi [[2026-05-03-dns-split-horizon-conflict]]).

## 3. Configurazione DHCP (Kea Nativo)
Kea DHCPv4 gestisce centralmente i pool di indirizzi dinamici e le prenotazioni statiche.
- **VLAN 20 Client**: `opt2` (`vtnet0_vlan20`) serve direttamente i client in modalità nativa (mantenendo `opt4` per compatibilità; senza più dipendenza dal DHCP Relay su Extreme).
- **Opzioni Distribuite per VLAN 20**:
  - **Option 3 (Routers / Gateway)**: `10.10.20.1` (`opt2` OPNsense).
  - **Option 6 (DNS Servers)**: `192.168.2.254` (Unbound su OPNsense).
  - **Option 15 (Domain Name)**: `pindaroli.org`.

## 4. Filtraggio Pubblicitario (DNSBL / AdBlock)
OPNsense usa il modulo nativo di Unbound per il blocco dei domini traccianti.
- **Troubleshooting Base**: Le liste pubbliche spesso mancano i domini *root* (es. `doubleclick.net`). In caso di mancato blocco, verificare sempre le **Wildcard Domains**. (Vedi [[2026-05-03-dnsbl-filtering-failure]]).
- **Automazione & SSoT**: La lista dei domini da bloccare in wildcard (telemetria, tracking aggressivo) è centralizzata in `rete.json` sotto la chiave `opnsense.outbound.blocked-domain`.
- **Applicazione Modifiche**: Le modifiche si applicano eseguendo lo script Ansible dedicato:
  `ansible-playbook ansible/playbooks/opnsense_adblock_automation.yml`
- **Importante**: Per attivare le nuove wildcard DNS, lo script esegue un **`service/restart`** di Unbound (Vedi [[2026-05-16-dnsbl-automation-payload-mismatch]]).

## 5. Protezione Anti-Rebind
Per accedere all'interfaccia web di OPNsense usando un dominio personalizzato (es. `opnsense.pindaroli.org`), tale dominio deve essere registrato in `System -> Settings -> Administration -> Alternate Hostnames`.

## 6. Documentazione Ufficiale Offline e RAGFlow (Release 26.1)
La documentazione ufficiale di OPNsense allineata alla versione in esecuzione nel lab (**OPNsense 26.1 "Witty Woodpecker"**) è estratta, convertita con risoluzione dei link semantici e ottimizzata per l'ingestione in RAGFlow.
- **Script di Estrazione**: `scripts/ragflow/extract_opnsense_docs.py` (Two-Pass Symbol Indexer, inlining include ricorsivo, convertitore reST $\rightarrow$ GFM Markdown, Admonition $\rightarrow$ GitHub Alerts).
- **Corpus Generato**: `downloads/opnsense-26.1/` (420 documenti Markdown + directory immagini sincronizzate `images/` e `manual/images/`).
- **Master Index**: `downloads/opnsense-26.1/SUMMARY.md` (suddiviso per Core, Manual, How-Tos, Services, Firewall/NAT, Releases, Development, Troubleshooting).
- **Piano di Riferimento**: [[opnsense-documentation-extraction-and-ragflow]].

## 7. Piattaforma Hardware & Virtualizzazione (VM `100` su `pve-fw`)
- **Host Proxmox Stand-Alone (`[[PVE_FW]]`, `192.168.100.2`)** *(dalla migrazione [[opnsense-proxmox-x710-migration]])*:
  - **CPU**: Intel Core i3-12100 (4C/8T Alder Lake), MSI PRO H610M-E DDR4, 32 GB DDR4 (2×16 GB Crucial @ 2400 MT/s), NVMe 476.9 GB (`ext4` LVM-thin).
  - **NIC 10G Quad SFP+**: **Intel X710-DA4 (`8086:1572`, driver Linux `i40e`)** su `vmbr1` VLAN-aware:
    - `nic1` → Horaco P9 (Trunk VLAN `1, 10, 20, 30, 99` + Eolo WAN `100`).
    - `nic2` → Extreme P9 (Trunk VLAN `1, 10, 20, 30, 99`, NO `100`).
    - `nic3` → TrueNAS `enp1s0f1np1` failover (PVID `20` + tagged `10` per PBS, NO `100`).
  - **NIC OOB**: Realtek RTL8111H onboard (`nic0`, `vmbr0`, `192.168.100.2/24` su Horaco P4, fisicamente isolata da `vmbr1`).
- **VM `100` (`opnsense`, OPNsense 26.7)**:
  - 4 vCPU `host`, 6 GB RAM (`balloon=0`), 40 GB VirtIO SCSI ZFS (`atime=off`, `compression=lz4`, `vfs.zfs.arc.max="1073741824"`), MFS RAM disk per `/var/log` (1024 MB) e `/tmp` (512 MB), `os-qemu-guest-agent` attivo, backup snapshot giornalieri su PBS (`pbs-truenas` alle `03:00`).
  - **`vtnet0`**: Trunk VirtIO (`queues=4`) su `vmbr1` (`trunks=1;10;20;30;99`), offloading disabilitato lato OPNsense.
  - **`vtnet1`**: WAN Eolo (`queues=4`) su `vmbr1` (`tag=100`, DHCP `128.116.132.183/28`).
- **Vecchio Firewall Mini PC (Cold-Spare)**: Mini PC 4x 2.5GbE Intel i225/i226 conservato spento con configurazione intatta come backup fisico di disaster recovery.

## 8. WireGuard VPN Nativo & Hardening (`2026-12-23`)
- **WireGuard Kernel (`if_wg`, `wg0`)**: istanza `wg-homelab` attiva su `10.10.90.1/24`, porta `51820/UDP` su WAN `vtnet1` (`128.116.132.183`). Split-tunnel verso `192.168.100.0/24`, `10.10.20.0/24`, `10.10.10.0/24`, `192.168.2.254/32` (DNS `192.168.2.254`). Peer configurati con `PresharedKey` univoca (file client e QR salvati solo in locale con permessi `600`, esclusi da Git): `pixel9` (`10.10.90.2/32`), `ipad` (`10.10.90.3/32`), `macfreud` (`10.10.90.4/32`).
- **Regole PF**:
  - `wan`: `pass in quick on vtnet1` UDP `51820` verso `(vtnet1)`.
  - `wireguard` (group): `pass in quick on wireguard` da `10.10.90.0/24` verso `any`.
  - `opt2` (difesa in profondità per `LXC 102` `10.10.20.11`, **sopra** `Allow All`): blocchi `quick` verso `192.168.100.0/24` (VLAN 99), `10.10.10.31/32` (`pve-fw`) e `(self):443,22`.
- **`miniupnpd` (`os-upnp`) disabilitato**: rimosso `enable` da `/conf/config.xml` e arrestato il demone (qBittorrent usa ora port forward NAT statico `30661` verso TrueNAS `10.10.20.50`).

## Relazioni Architetturali
- Ospitato su: [[PVE_FW]]
- Fornisce DNS, DHCP Kea e Routing L3 a: [[Talos_Cluster]], [[TrueNAS]], Dispositivi Client VLAN 20
- Bilancia traffico verso: [[Traefik]]
- Rete L2 e Failover con: [[Network_Registry]], [[Ansible_Extreme_EXOS]]
- Base di conoscenza offline e RAGFlow: [[opnsense-documentation-extraction-and-ragflow]] (`downloads/opnsense-26.1/`).
- Piani di Migrazione Completati: [[opnsense-i3-12100-nvme-migration]], [[opnsense-proxmox-x710-migration]].


