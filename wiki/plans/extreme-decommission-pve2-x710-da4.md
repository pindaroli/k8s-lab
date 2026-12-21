---
title: "Dismissione Switch Extreme X620-X10 e Migrazione 10G Hub su pve2 (Intel X710-DA4)"
type: plan
status: archived
certified_for_ai: false
created_at: 2026-12-20
completed_at: 2026-12-21
tags:
  - "#plan"
  - "#network"
  - "#proxmox"
  - "#pve2"
  - "#x710"
  - "#corosync"
  - "#extreme"
---

# Piano Operativo: Dismissione Switch Extreme X620-X10 e Migrazione 10G Hub su `pve2` (Intel X710-DA4)

> **Percorso Canonico Wiki**: `wiki/plans/extreme-decommission-pve2-x710-da4.md` (`[[extreme-decommission-pve2-x710-da4]]`)
> **Governance Collegata**: [[Network_Registry]], [[PVE_FW]], [[TrueNAS]], [[Talos_Cluster]], [[OPNsense]], [[Power_Sequence]], [[Ansible_Extreme_EXOS]], [[pve-fw-cluster-join-replace-pve3]]

---

## 1. Obiettivo e Decisioni Architetturali (da `/grill-me`)

Eliminare definitivamente lo switch core **Extreme Networks X620-X10** a **costo €0**, sostituendolo con una topologia L2 software 10G centrata su **`pve2`** (equipaggiato con una **Intel X710-DA4** quad SFP+ già posseduta), preservando pieno throughput 10 Gbps (~9,4–9,8 Gbps), isolamento/resilienza di **Corosync**, piena compatibilità con `lab_mode_full`/`eco`/`off` e rimuovendo consumi, rumore e ~2–3 minuti di boot in `lab_mode_full`.

| # | Ambito | Decisione Approvata | Motivazione Tecnica |
| :- | :--- | :--- | :--- |
| **1** | **Hardware `pve2`** | **Sostituzione fisica `X710-DA2` → `X710-DA4` (`i40e`)** | 1 slot PCIe x8/x16 su CPU multi-core potente con buon airflow; stesso driver `i40e` e stessi DAC di `pve-fw`/`pve1`. |
| **2** | **Topologia L2 (Opzione A)** | **`pve2` Hub 10G in `FULL` + Doppio Failover `active-backup` (`TrueNAS` e `pve1` → `pve-fw`)** | Scarica l'i3-12100 di `pve-fw` dal traffico storage/K8s; 0-hop `pve2 ↔ TrueNAS` e `pve1 ↔ pve2`; zero loop L2; in `ECO` o al reboot di `pve2`, sia `TrueNAS` sia `pve1` commutano `<1s` su `pve-fw`. |
| **3** | **Corosync (`knet`)** | **Dual-ring: `link0` primario su VLAN 99 OOB (Horaco ASIC) + `link1` backup su VLAN 10 10G (`vmbr1.10`)** | Isolamento hardware ASIC immune da picchi NFS/PBS 10G, carrier sempre UP in `ECO`/`OFF`, zero micro-interruzioni al reboot di `pve2`, failover istantaneo sulle Intel X710 se Horaco o una Realtek OOB fa flap. |
| **4** | **Bridge & VM** | **Uniformazione cluster su `vmbr1` VLAN-aware + `vmbr1.10` host + `tag=20` sulle 4 VM** | Schema identico su `pve-fw`, `pve1`, `pve2`; nessun double-bridging; MAC invariati sulle VM (`1300`, `2300`, `2301`, `2400`), zero modifiche dentro Talos/Ubuntu e **zero modifiche su TrueNAS**. |
| **5** | **MTU & Offload** | **MTU 1500 uniforme + offload `i40e` (GSO/TSO/GRO/RSS) + VirtIO multiqueue** | Mantiene piena compatibilità L2 con client Wi-Fi/IoT/Mac in VLAN 20 saturando comunque 9,4–9,8 Gbps con ~10–20% di 1 core su `pve2`. Porta `pve2 P4` libera come spare. |
| **6** | **Isolamento WAN Eolo** | **VLAN 100 confinata SOLO tra `pve-fw nic1` e `OPNsense vtnet1`** | Nessun `bridge-vids` verso `pve2`, `TrueNAS` o `pve1` include mai la VLAN 100. |
| **7** | **Dismissione Extreme** | **Cutover con rollback immediato, poi pulizia completa post-collaudo** | Extreme spento ma intatto fino a superamento di tutti i test; a valle del gate, rimozione da `lab_mode_*`, `lab_mode_status.sh`, Homepage (4 modalità), MCP `exos`, presa `presa-extreme`, DNS/DHCP, playbook EXOS e riallineamento SSoT (inclusi fix `pve1` X710-DA4 in `rete.json` e `TrueNAS` X710-DA2 in `TrueNAS.md`). |
| **8** | **Upgrade 20 Gbps TrueNAS (Fase 6 Opzionale)** | **Approccio a 2 step: cutover in `active-backup` 10G (Fasi 0–5), poi Fase 6A opzionale con bridge storage dedicato `vmbr50` (MTU 9000)** | Rischio zero durante la dismissione di Extreme; se serve più banda aggregata, la Fase 6A sblocca **20 Gbps reali su TrueNAS** (10G Mac/PBS/ECO su `pve-fw nic3` + 10G K8s NFS/S3 su `vmbr50` MTU 9000 usando `pve2 P4 ↔ pve1 P2` con 1 DAC già di scorta, senza mai mescolare MTU 1500/9000 su `vmbr1`). |

### Inventario Hardware Reale Verificato (Allineamento SSoT)
- **`pve-fw`** (H24, i3-12100 4C/8T, 16 GB): Intel **X710-DA4** (4x SFP+) + RTL8111H OOB (`Horaco P4`)
- **`pve1`** (Full, Ryzen 9 7945HX, 16C/32T): Intel **X710-DA4** (4x SFP+) + RTL8125 OOB (`Horaco P1`) *(in `rete.json` erroneamente indicato "dual port" — da correggere in Fase 5)*
- **`pve2`** (Full, 64 GB RAM, 2 TB NVMe): da Intel **X710-DA2** → **Intel X710-DA4** (4x SFP+) + RTL8125 OOB (`Horaco P2`)
- **`TrueNAS`** (Full + Eco, Ryzen 5 PRO 5650G, 48 GB ECC): Intel **X710-DA2** (2x SFP+) + RTL8125 OOB (`Horaco P5`) *(in `TrueNAS.md` erroneamente indicato "Quad 10G" — da correggere in Fase 5)*

---

## 2. Architettura Target & Mappa Cavi DAC

```mermaid
flowchart TD
    EOLO["Antenna Eolo (VLAN 100)"] -->|"RJ45 -> P6"| HOR["Horaco ZX-310S (192.168.2.3)<br/>P1: pve1 OOB | P2: pve2 OOB | P4: pve-fw OOB | P5: TrueNAS OOB<br/>Corosync link0 Primario (VLAN 99 Hardware ASIC)"]
    LETTO["GoodTop Letto (192.168.2.2)<br/>Mac Studio 10G + AP11000 + KVM V40"] <==>|"10G (P5 <-> P10)"| HOR

    subgraph PVEFW["pve-fw (H24, X710-DA4, quorum_votes=3)"]
        FW_BR["vmbr1 VLAN-aware (10,20) + vmbr1.10 (10.10.10.31)<br/>nic1: Horaco (+V100) | nic2: pve2 P1 | nic3: TrueNAS BKP | nic4: pve1 BKP"]
        OPN["VM 100 OPNsense + VM 101 mcp-host + CT 102 antigravity"]
        FW_BR <--> OPN
    end

    subgraph PVE2["pve2 (Hub 10G FULL, X710-DA4)"]
        P2_BR["vmbr1 VLAN-aware (10,20) + vmbr1.10 (10.10.10.21)<br/>P1: pve-fw nic2 | P2: pve1 PRI | P3: TrueNAS PRI | P4: SPARE"]
        P2_VM["VM 2300 talos-cp-02 + VM 2301 talos-cp-03 + VM 2400 worker (tag=20)"]
        P2_BR <--> P2_VM
    end

    subgraph PVE1["pve1 (X710-DA4)"]
        P1_BR["bond0 active-backup -> vmbr1 VLAN-aware + vmbr1.10 (10.10.10.11)<br/>P0: pve2 PRI | P1: pve-fw BKP | P2,P3: SPARE"]
        P1_VM["VM 1300 talos-cp-01 (tag=20)"]
        P1_BR <--> P1_VM
    end

    NAS["TrueNAS SCALE (10.10.20.50) + PBS (10.10.10.100)<br/>X710-DA2 bond0 active-backup (V20 untagged + V10 tagged)"]

    HOR <==>|"DAC 10G (P9 <-> nic1, unico link V100)"| FW_BR
    FW_BR <==>|"DAC 10G (nic2 <-> P1, V10+V20)"| P2_BR
    P2_BR <==>|"DAC 10G Primario (P3 <-> enp1s0f0np0)"| NAS
    FW_BR -.->|"DAC 10G Backup (nic3 <-> enp1s0f1np1, attivo in ECO/reboot pve2)"| NAS
    P2_BR <==>|"DAC 10G Primario (P2 <-> P0)"| P1_BR
    FW_BR -.->|"DAC 10G Backup (nic4 <-> P1, attivo se pve2 riavvia)"| P1_BR
```

### Mappa Cavi DAC 10G (5 cavi totali su 8 esistenti — zero acquisti, 3 DAC di scorta)

| # | Cavo DAC | Estremo A | Estremo B | Configurazione VLAN | Note |
| :- | :--- | :--- | :--- | :--- | :--- |
| **1** | DAC Horaco | `Horaco P9` | `pve-fw nic1` | `pvid 1`, `vids 1 10 20 30 99 100` | **Invariato** (unico link con Eolo WAN V100) |
| **2** | DAC Core | `pve-fw nic2` | `pve2 P1` (`enp1s0f0np0`) | `vids 10 20` (NO 100) | Ex `pve-fw nic2 ↔ Extreme P9` |
| **3** | DAC TrueNAS PRI | `pve2 P3` (`enp1s0f2np2`) | `TrueNAS enp1s0f0np0` | `pvid 20`, `vids 10 20` (NO 100) | Ex `TrueNAS ↔ Extreme P8` (**0 modifiche TrueNAS**) |
| **4** | DAC TrueNAS BKP | `pve-fw nic3` | `TrueNAS enp1s0f1np1` | `pvid 20`, `vids 10 20` (NO 100) | **Già cablato oggi** |
| **5** | DAC `pve1` PRI | `pve2 P2` (`enp1s0f1np1`) | `pve1 P0` (`enp1s0f0np0`) | `vids 10 20` | Ex `pve1 ↔ Extreme P2` |
| **6** | DAC `pve1` BKP | `pve-fw nic4` | `pve1 P1` (`enp1s0f1np1`) | `vids 10 20` (NO 100) | Ex `pve-fw nic4 ↔ Extreme P1` |
| — | *Spare* | `pve2 P4`, `pve1 P2`, `pve1 P3` | *(libere)* | — | 3 porte SFP+ + 3 DAC di scorta |

---

## 3. Fasi Operative

### Fase 0 — Pre-Flight & Backup Preventivi (Zero Impatto)
- [x] **0.1**: Verificare stato sano di partenza (`lab_mode_status.sh`, `pvecm status` 3/3 nodi quorate, `talosctl etcd members` 3/3, `kubectl get nodes` 3/3 `Ready`, `TrueNAS bond0` attivo).
- [x] **0.2**: Eseguire snapshot/backup PBS freschi di `VM 100` (`opnsense`), `VM 101` (`mcp-host`), `CT 102` (`antigravity`), `VM 1300`, `VM 2300`, `VM 2301`, `VM 2400` + export offline `config.xml` OPNsense.
- [x] **0.3**: Salvare in `backups/pre-extreme-decommission-2026-12-20/` (`chmod 600`) da `pve-fw`, `pve1`, `pve2`:
  - `/etc/network/interfaces`, `/etc/hosts`, `/etc/pve/corosync.conf`, `ip -br link`, `lspci -nn | grep -i eth`.
- [x] **0.4**: Verificare accesso SSH passwordless OOB funzionante su tutti e 3 i nodi via **VLAN 99** (`192.168.100.2`, `192.168.100.11`, `192.168.100.21`) e su `TrueNAS` (`192.168.100.50`) — questo è il **canale di gestione garantito** durante l'intero cutover.
- [x] **0.5**: Salvare backup finale della configurazione Extreme (`save configuration primary` + dump in `/Users/olindo/devices-backup/`).

---

### Fase 1 — Attivazione Corosync Dual-Ring (`knet`) a Zero Downtime
> **Perché prima del cutover hardware**: attiva subito `link0` su VLAN 99 OOB (Horaco ASIC) mentre Extreme è ancora acceso, garantendo che il cluster Proxmox resti stabile durante tutta la sostituzione della NIC su `pve2` e il ricablaggio 10G.

- [x] **1.1**: Verificare connettività L2 reciproca su VLAN 99 tra `pve-fw` (`192.168.100.2`), `pve1` (`192.168.100.11`) e `pve2` (`192.168.100.21`) (`ping -c 5 -M do -s 1472`).
- [x] **1.2**: Aggiornare `/etc/pve/corosync.conf` (incrementando `config_version` a `17`) con **dual-ring `knet`**:
  - `ring0_addr` (`link0`, `knet_link_priority: 200` — **primario**): `192.168.100.2` (`pve-fw`), `192.168.100.11` (`pve1`), `192.168.100.21` (`pve2`)
  - `ring1_addr` (`link1`, `knet_link_priority: 100` — **backup**): `10.10.10.31` (`pve-fw`), `10.10.10.11` (`pve1`), `10.10.10.21` (`pve2`)
  - Mantenere invariato `quorum_votes: 3` su `pve-fw` (totale 5, quorum 3).
- [x] **1.3**: Ricaricare Corosync (`systemctl restart corosync`) e verificare su tutti e 3 i nodi con `corosync-cfgtool -s` e `pvecm status`: entrambi i link (`LINK ID 0` VLAN 99 e `LINK ID 1` VLAN 10) risultano `connected` con `Quorate: Yes`.

---

### Fase 2 — Sub-Piano Migrazione Hardware `pve2` (`X710-DA2` → `X710-DA4`)
> **GATE DI CONFERMA**: spegnere `pve2` ferma `talos-cp-02` (`2300`) e `talos-cp-03` (`2301`), quindi il cluster Kubernetes andrà in pausa di manutenzione fino al termine di questa fase (OPNsense, Internet, TrueNAS, `mcp-host` e `antigravity` restano **100% online**).

#### 2A — Spegnimento Controllato `pve2`
- [x] **2A.1**: Confermare che `pve-fw` (`quorum_votes=3`) + `pve1` mantengano quorum (4/5 voti) su Corosync `link0` (VLAN 99).
- [x] **2A.2**: Arrestare in modo ordinato le VM su `pve2` via SSH (`root@192.168.100.21`):
  - `qm shutdown 2400 --timeout 60` (`olilab-worker`)
  - `qm shutdown 2301 --timeout 60` (`talos-cp-03`)
  - `qm shutdown 2300 --timeout 60` (`talos-cp-02`)
  - Verificare `qm list` tutte `stopped`.
- [x] **2A.3**: Spegnere `pve2` (`shutdown -h now`), attendere spegnimento fisico e scollegare l'alimentazione.

#### 2B — Sostituzione Fisica della Scheda (Intervento Manuale Utente)
- [x] **2B.1**: Scollegare i 2 cavi DAC dalla vecchia `X710-DA2` di `pve2` (lasciare collegato il cavo RJ45 OOB `nic0` verso `Horaco P2`).
- [x] **2B.2**: Rimuovere la `X710-DA2` e installare la **Intel X710-DA4** direttamente sull'unico slot PCIe x8 della scheda madre di `pve2` (nessun riser).
- [x] **2B.3**: Riaccendere `pve2` (inizialmente via **OOB `192.168.100.21`** su Horaco).

#### 2C — Discovery PCIe, BIOS, NVM `9.59`, Mappatura Porte & Configurazione `vmbr1` su `pve2`
- [x] **2C.1**: Accedere via SSH OOB (`ssh root@192.168.100.21`) e verificare riconoscimento hardware e banda PCIe:
  - `lspci -nn | grep -i X710` (4 funzioni `01:00.0`..`01:00.3`, PCI ID `8086:1572`, driver `i40e`).
  - BIOS `DRFXL 1.09`: `PCIE1` forzato `Gen3`, `Above 4G Enabled`, `ASPM Disabled`, `Resizable BAR Disabled`, `ErP Disabled` → `LnkCap: Speed 8GT/s, Width x16`, `LnkSta: Speed 8GT/s, Width x8`, `PresDet+`.
  - Flash firmware `NVM 6.01` (`0x800035CE`) → **`NVM 9.59` (`0x80010710`, `CIVD 2.4157.0`)** via `nvmupdate64e -u -s -b -AllowMissingCert -c nvmupdate.cfg` (5/5 reboot consecutivi a caldo con 4/4 PF rilevate; backup originale salvato in `/Users/olindo/devices-backup/pve2-x710-da4-nvm601/3CFDFEEA5550/`).
  - Nomi interfacce: `enp1s0f0np0` (`P1`, più lontana dallo slot PCIe), `enp1s0f1np1` (`P2`), `enp1s0f2np2` (`P3`), `enp1s0f3np3` (`P4`, più vicina allo slot PCIe / spare).
- [x] **2C.2**: Verificare firmware/flag transceiver `i40e` (`link-down-on-close on` su `f0`/`f1`/`f2` + unit systemd `pve2-drop-10g-links.service` abilitata per abbattere il carrier allo shutdown/reboot).
- [x] **2C.3**: Configurare `/etc/network/interfaces` su `pve2` con bridge VLAN-aware `vmbr1` + `vmbr1.10` (mantenendo intatta `nic0` OOB `192.168.100.21/24` con `wol g`):
  ```ini
  auto enp1s0f0np0
  iface enp1s0f0np0 inet manual
      # P1 -> pve-fw nic2 (Trunk VLAN 10, 20)

  auto enp1s0f1np1
  iface enp1s0f1np1 inet manual
      # P2 -> pve1 P0 (Primary bond0, Trunk VLAN 10, 20)

  auto enp1s0f2np2
  iface enp1s0f2np2 inet manual
      # P3 -> TrueNAS enp1s0f0np0 (Primary bond0, PVID 20 + tagged 10)

  auto enp1s0f3np3
  iface enp1s0f3np3 inet manual
      # P4 -> Spare / Unused

  auto vmbr1
  iface vmbr1 inet manual
      bridge-ports enp1s0f0np0 enp1s0f1np1 enp1s0f2np2
      bridge-stp off
      bridge-fd 0
      bridge-vlan-aware yes
      bridge-vids 10 20
      post-up bridge vlan del dev enp1s0f2np2 vid 1 2>/dev/null || true
      post-up bridge vlan add dev enp1s0f2np2 vid 20 pvid untagged
      post-up bridge vlan add dev enp1s0f2np2 vid 10
      post-up bridge vlan del dev enp1s0f0np0 vid 1 2>/dev/null || true
      post-up bridge vlan del dev enp1s0f1np1 vid 1 2>/dev/null || true

  auto vmbr1.10
  iface vmbr1.10 inet static
      address 10.10.10.21/24
      gateway 10.10.10.1
  ```
  *(Nota: verificare `bridge vlan show` dopo `ifreload -a` per confermare che `enp1s0f2np2` esponga `20 PVID Egress Untagged` + `10`, e `enp1s0f0np0`/`enp1s0f1np1` espongano `10, 20` tagged senza VLAN 100).*
- [x] **2C.4**: Aggiornare le 3 VM su `pve2` (`2300`, `2301`, `2400`) da `bridge=vmbr20` a `bridge=vmbr1,tag=20` preservando identico MAC address (`queues=4` su `2300`).

---

### Fase 3 — Cutover Rete `pve-fw`, `pve1` e Ricablaggio Fisico (Extreme come Rollback)
> **Finestra breve (~5 min per il 10G compute; Internet/WAN e TrueNAS su `pve-fw nic3` restano UP tutto il tempo!).**

#### 3A — Preparazione `pve-fw` (via OOB `192.168.100.2`)
- [x] **3A.1**: Spostare `nic4` dentro `vmbr1` (`bridge-vids 10 20`, **NO VLAN 100**, NO VLAN 1) e spostare l'IP `10.10.10.31/24` da `nic4` raw a **`vmbr1.10`**.
- [x] **3A.2**: Verificare `bridge vlan show` su `pve-fw`:
  - `nic1`: `1 PVID`, `10, 20, 30, 99, 100` (**unico link con VLAN 100!**)
  - `nic2`: `10, 20` (NO `100` — verso `pve2 P1`)
  - `nic3`: `20 PVID Egress Untagged`, `10` (NO `100` — verso `TrueNAS` backup)
  - `nic4`: `10, 20` (NO `100` — verso `pve1 nic2` backup)
  - `tap100i1` (`vtnet1` OPNsense): `100 PVID Egress Untagged`

#### 3B — Preparazione `pve1` (via OOB `192.168.100.11`)
- [x] **3B.1**: Configurare `bond0` (`active-backup`, `bond-slaves nic1 nic2`, `bond-primary nic1`, `bond-miimon 100`, `bond-updelay 30000`, `bond-downdelay 0`, `bond-num_grat_arp 5`) + `vmbr1` VLAN-aware + `vmbr1.10` (`10.10.10.11/24`, gw `10.10.10.1`). *(Su `pve1` le porte X710 sono nominate `nic1..nic4`; `updelay=30000` applicato anche su `TrueNAS bond0` e reso persistente via script POSTINIT ID `4`.)*
- [x] **3B.2**: Aggiornare `VM 1300` (`talos-cp-01`) a `bridge=vmbr1,tag=20` (stesso MAC, `queues=4`).

#### 3C — Ricablaggio Fisico dei 4 DAC & Spegnimento Extreme
- [x] **3C.1**: Spegnere lo switch Extreme (configurazione salvata).
- [x] **3C.2**: Collegare i 4 cavi DAC secondo la mappa della Sezione 2 (`pve-fw nic2 ↔ pve2 P1`, `pve1 nic1 ↔ pve2 P2`, `TrueNAS enp1s0f0np0 ↔ pve2 P3`, `pve1 nic2 ↔ pve-fw nic4`).
- [x] **3C.3**: Verificare `10000Mb/s Full`, mapping FDB MAC esatto su `pve2`, e `bond0` attivo sui primari (`pve1`: `nic1`, `TrueNAS`: `enp1s0f0np0`).
- [x] **3C.4**: Avviare `VM 2300`, `VM 2301`, `VM 2400` su `pve2` → verificati `talosctl etcd members` (3/3), `kubectl get nodes` (3/3 `Ready`), NFS e PBS (`10.10.10.100`).

---

### Fase 4 — Collaudo End-to-End & Benchmark (Gate Vincolante prima della Dismissione)
> **Tutti i test 4.1–4.6 risultano VERDI.**

- [x] **4.1 — Corosync Dual-Ring**: `corosync-cfgtool -s` su `pve-fw`, `pve1`, `pve2` → `LINK ID 0` (VLAN 99) e `LINK ID 1` (VLAN 10) entrambi `connected`, `pvecm status` 3/3 nodi, 5/5 voti, `Quorate: Yes`.
- [x] **4.2 — Benchmark Throughput `iperf3` (10G)**:
  - `pve1 ↔ pve2` (L2): **9,39 Gbps** (`9,38` recv)
  - `Mac Studio ↔ TrueNAS` (L2): **9,38 Gbps** via `pve2` Hub e via `pve-fw` Hub
  - `VM 2400 (pve2) ↔ TrueNAS` (L2 0-hop VLAN 20): **9,34 Gbps** (`9,31` recv)
  - `pve2 host ↔ TrueNAS` (L3 via OPNsense): **9,09 Gbps**
  - `pve1 host ↔ TrueNAS` (L3 via OPNsense): **6,56 Gbps** (`pve2` CPU `98,47% idle`)
  - Backup PBS da `pve2`: `2300` (41s), `2301` (53s, 32 GiB @ `630,2 MiB/s`), `2400` (5s).
- [x] **4.3 — Sicurezza Isolamento WAN Eolo**: verificati `bridge vlan show` su tutti e 3 i nodi, egress `VM 2400` su IP statico Eolo `128.116.132.183`, `https://home.pindaroli.org` `HTTP/2 302` OAuth2, `test_internet.sh` OK.
- [x] **4.4 — Test Failover Reale (Reboot `pve2` in `FULL`)**:
  - Con `NVM 9.59` + `link-down-on-close=on` + `pve2-drop-10g-links.service` + `updelay=30000` (`pve1` e `TrueNAS`), durante reboot `pve2` con ping continui a `0,2s` da `pve1`: `PBS (10.10.10.100)` **440/441 (`0,23%` loss — 1 pacchetto)**, `OPNsense (10.10.20.1)` **440/441 (`0,23%` loss)**, `OOB (192.168.100.2)` **441/441 (`0%` loss)**.
  - Failback automatico sui primari (`nic1` / `enp1s0f0np0`) confermato dopo `updelay=30s`.
- [x] **4.5 — Test Failover Corosync**: bloccate porte UDP `5405:5406` su `pve1 nic0` → quorum mantenuto `3/3` (`5/5`), traffico su `LINK ID 1`, ripristino automatico `LINK ID 0`.
- [x] **4.6 — Ciclo Completo `lab_mode_*`**:
  - `lab_mode_eco.sh` (`1m42s`, exit `0`): `pve1`/`pve2` spenti con AC collegata (WoL), `enp1s0f0np0` `MII Status: down`, `TrueNAS bond0` attivo su `enp1s0f1np1` (`pve-fw nic3`), `pve-fw` quorate `3/5`, `lab_mode_status.sh -v` → `🟡 STATO: ECO`.
  - `lab_mode_full.sh` (`2m53s`, exit `0`): WoL `pve1`/`pve2`, `pve2` con 4/4 PF `X710-DA4`, failback `bond0` sui primari (`updelay=30000` persistito su TrueNAS via POSTINIT ID `4`), Corosync `LINK ID 0/1` `connected`, `3/3` Talos `Ready`, `etcd 3/3`, `lab_mode_status.sh -v` → `🟢 STATO: FULL`. *(Nota: `lab_mode_off.sh` aggiornato ma non eseguito nel ciclo; condivide `ensure_compute_off.yml` con `ECO`.)*

---

### Fase 5 — Dismissione Completa Extreme X620-X10 & Consolidamento SSoT
- [x] **5.1 — Script `lab_mode_*`, Diagnostica & Playbook EXOS**:
  - Aggiornati `lab_mode_full.sh`, `lab_mode_eco.sh`, `lab_mode_off.sh`, `lab_mode_status.sh`, `test_internet.sh` e `scripts/network/test_dns.sh` (resolver letto da `opnsense` `gw-transit`).
  - Rimossi (`git rm`) i 12 playbook EXOS obsoleti, `ansible/vars/exos_devices.yaml`, `ansible/vars/switch_extreme_secrets.enc.yaml`, `scripts/network/exos/`, `scripts/network/extreme_power.py` e la sezione `[switches]` da `ansible/inventory.ini`.
- [x] **5.2 — Homepage (4 Modalità) & Rollout**:
  - Rimosse le voci `Core Switch` e `Presa Switch Extreme` dalle 4 modalità; rollout Kustomize K8s (`homepage`, `homepage-local` `1/1 Running`) + sync `lab_mode_eco` su TrueNAS.
- [x] **5.3 — MCP `exos`, Cline, Presa Tuya & OPNsense DNS/DHCP**:
  - Rimosso `"exos"` da `~/.gemini/config/mcp_config.json` e riallineato Cline (`cline-sync` → `DELETE_ORPHAN exos`, `0` modifiche residue).
  - Rimosso `presa-extreme` (`10.10.20.128`) da Kea DHCP e Unbound DNS su OPNsense (verifica `dig` vuota su `10.10.20.1` e `192.168.2.254`).
- [x] **5.4 — Consolidamento SSoT & Wiki**:
  - Aggiornati `rete.json` (`extreme: dismesso`, `pve1`/`pve2` `X710-DA4`, `truenas` `pve2 P3`), `wiki/entities/TrueNAS.md`, `PVE_FW.md`, `Network_Registry.md`, `Power_Sequence.md`, archiviato `Ansible_Extreme_EXOS.md`.
  - Validazione `validate_network.py && build_wiki_context.py` completata con esito verde.

---

### Fase 6 (Opzionale) — Upgrade 20 Gbps Aggregati su TrueNAS: Split Attivo-Attivo + Piano Storage Dedicato `vmbr50` (MTU 9000)
> **Quando attivarla**: a valle della Fase 5, se si desidera sfruttare contemporaneamente **entrambi i 10 Gbps** della `X710-DA2` di TrueNAS (es. trasferimenti `Mac Studio` + backup `PBS` in parallelo a picchi `NVMe stripe`/ARC/S3/NFS da `Talos K8s`) e ridurre del ~60–70% la CPU di bridging su `pve2` tramite **Jumbo Frames MTU 9000**.
> **Zero acquisti hardware**: riutilizza 1 dei 3 cavi DAC di scorta avanzati da Extreme per collegare le porte già libere **`pve2 P4 ↔ pve1 P2`**.

#### Architettura Target Fase 6A (Separazione Fisica MTU 1500 vs MTU 9000)
- **Piano LAN / Client / PBS / `ECO` (MTU 1500 — 10 Gbps H24)**:
  - **`TrueNAS enp1s0f1np1` ↔ `pve-fw nic3`**: rimosso da `bond0` e configurato diretto come interfaccia **VLAN 20 (`10.10.20.50/24`) + VLAN 10 (`PBS 10.10.10.100`)**. Serve `Mac Studio` (SMB/Time Machine/Tdarr a 1 solo hop), Docker (`Hermes`, `Servarr`, `Jellyfin`), backup notturni `pve-fw` e `lab_mode_eco` con **zero failover**.
  - **`vmbr1`** su `pve-fw`, `pve1`, `pve2`: rimane 100% **MTU 1500** puro (VLAN 10 + VLAN 20). `pve2 P3` esce da `vmbr1`.
- **Piano Storage K8s Dedicato `vmbr50` (`10.10.50.0/24`, MTU 9000 — 10 Gbps dedicati in `FULL`)**:
  - **`pve2` (`vmbr50`, MTU 9000)**: bridge fisico isolato con **`pve2 P3`** (`enp1s0f2np2` ↔ `TrueNAS enp1s0f0np0`, MTU 9000) + **`pve2 P4`** (`enp1s0f3np3` ↔ `pve1 P2`, cavo DAC di scorta, MTU 9000).
  - **`pve1` (`vmbr50`, MTU 9000)**: bridge isolato sulla porta **`pve1 P2`** (`enp1s0f2np2` ↔ `pve2 P4`, MTU 9000).
  - **`TrueNAS enp1s0f0np0` (MTU 9000)**: IP statico **`10.10.50.50/24`** (no gateway, L2 diretto, zero loop L2).
  - **Nodi Talos (`1300`, `2300`, `2301`)**: seconda NIC VirtIO (`net1`, `bridge=vmbr50`, `mtu=9000`, `queues=4`) con IP statici `10.10.50.141` (`cp-01`), `10.10.50.142` (`cp-02`), `10.10.50.143` (`cp-03`) senza default gateway.

#### Checklist Operativa Fase 6A (Completata `2026-12-21`)
- [x] **6.1 — Cablaggio & Bridge `vmbr50` (MTU 9000)**:
  - Collegato 1 DAC tra `pve2 P4` (`enp1s0f3np3`, `3c:fd:fe:ea:55:53`) e `pve1 nic3` (`3c:fd:fe:05:5e:a4`) — pairing L2 verificato con frame `0x88b5`.
  - Su `pve2`: spostata `enp1s0f2np2` (P3) da `vmbr1` a `vmbr50` (`enp1s0f2np2` + `enp1s0f3np3`, `mtu 9000`).
  - Su `pve1`: creato `vmbr50` (`nic3`, `mtu 9000`).
  - Su `TrueNAS`: sciolto `bond0` → `enp1s0f1np1` (`10.10.20.50/24`, MTU 1500, `vlan10`/PBS riavviato e OK `0,11 ms`); `enp1s0f0np0` (`10.10.50.50/24`, MTU 9000); `initshutdownscript` ID `4` disabilitato; `s3d` esteso a dual listener (`10.10.20.50:3900` + `10.10.50.50:3900`); aggiunti `10.10.50.141–.143` ai 6 export NFS K8s (`1, 2, 9, 12, 13, 14`).
  - Verificati Jumbo Frames end-to-end (`ping -M do -s 8972`) da `10.10.50.50` verso `.141` (`0,23 ms`), `.142` (`0,13 ms`), `.143` (`0,16 ms`) — `0%` loss.
- [x] **6.2 — Seconda NIC Storage su Talos**:
  - Hotplug `net1` (`bridge=vmbr50,mtu=9000,queues=4`) su `VM 1300`, `2300`, `2301` e `talosctl patch mc` (`eth1` `10.10.50.141/.142/.143`, `mtu: 9000`) senza reboot; specchiato in `talos-config/controlplane-cp-01..03.yaml`.
- [x] **6.3 — Migrazione Endpoint NFS & S3 K8s (Zero Perdita Dati)**:
  - Patchati tutti gli 8 PV dinamici `csi-nfs-stripe-arr-conf` da `Delete` a `Retain` (difesa in profondità oltre `onDelete: retain`), aggiornate `StorageClass` (`storage-classes.yaml`, `server: 10.10.50.50`, `reclaimPolicy: Retain`), ricreati tutti i 14 PV/PVC NFS e i volumi inline `tdarr-server` su `10.10.50.50`.
  - Aggiornati CNPG `postgres-main` (`2/2 Ready`), Velero BSL `default` (`Available`) e RAGFlow `minio` Endpoints a `http://10.10.50.50:3900`.
  - Verificato `ss -tn` su TrueNAS (`100%` delle sessioni NFS K8s su `10.10.50.50:2049`) e `radarr /config` intatto (`1,2G`).
- [x] **6.4 — Collaudo 20 Gbps Dual-Stream & Consolidamento**:
  - `iperf3` simultaneo (`10s`): `Mac Studio → 10.10.20.50` **`9,20 Gbps`** (`9,19` recv, MTU 1500) + `talos-cp-01 → 10.10.50.50` **`9,86 Gbps`** (`9,84` recv, MTU 9000) → **`19,06 Gbps` aggregati** con `pve2` CPU **`97,24% idle`** (`%soft 0,13%`).
  - Aggiornato `scripts/infrastructure/lab_mode_eco.sh` (controllo `enp1s0f1np1 UP` al posto di `bond0`), `rete.json`, `storage.json` e wiki (`validate_network.py && build_wiki_context.py`). *(Test `lab_mode_eco` post-split disponibile su conferma utente.)*

---

## 4. Strategia di Rollback

Fino al completamento della Fase 4, lo switch **Extreme X620-X10** resta fisicamente nel rack con configurazione salvata intatta (`primary.cfg`):
- **Rollback rapido (< 10 min)**: riaccendere Extreme, ripristinare `/etc/network/interfaces` da `backups/pre-extreme-decommission-2026-12-20/` su `pve-fw`, `pve1`, `pve2`, riportare i DAC sulle porte originali di Extreme (usando P1/P2 della nuova `X710-DA4` su `pve2` senza nemmeno doverla smontare!) e riportare le VM su `vmbr20`.
- **Nessuna modifica a TrueNAS**: in caso di rollback TrueNAS torna automaticamente sul primario Extreme P8 senza alcun intervento software.

---

## 💾 Stato di Ripristino (AI Save-State)
- **Data completamento**: 2026-12-21
- **Stato**: **ARCHIVIATO / COMPLETATO (Fasi 0–5 verdi; Fase 6 opzionale)**
- **Backup salvati**:
  - Rete/config pre-cutover: `backups/pre-extreme-decommission-2026-12-20/`
  - Config finale EXOS: `/Users/olindo/devices-backup/extreme-x620-running-2026-12-21.cfg`
  - Backup originale `NVM 6.01` di `pve2` (`X710-DA4`, SHA256 verificato): `/Users/olindo/devices-backup/pve2-x710-da4-nvm601/3CFDFEEA5550/`
- **Note finali**:
  - Lo switch Extreme X620-X10 è spento e pronto per la rimozione fisica dal rack; la presa smart Tuya (`presa-extreme`) può essere scollegata/riutilizzata.
  - Il piano `[[pve-idle-power-optimization]]` è ora sbloccato.

