---
title: "Dismissione Switch Extreme X620-X10 e Migrazione 10G Hub su pve2 (Intel X710-DA4)"
type: plan
status: active
certified_for_ai: true
created_at: 2026-12-20
tags:
  - "#plan"
  - "#network"
  - "#proxmox"
  - "#pve2"
  - "#x710"
  - "#corosync"
  - "#extreme"
  - "#pending_hardware"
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
- [ ] **0.1**: Verificare stato sano di partenza (`lab_mode_status.sh`, `pvecm status` 3/3 nodi quorate, `talosctl etcd members` 3/3, `kubectl get nodes` 3/3 `Ready`, `TrueNAS bond0` attivo).
- [ ] **0.2**: Eseguire snapshot/backup PBS freschi di `VM 100` (`opnsense`), `VM 101` (`mcp-host`), `CT 102` (`antigravity`), `VM 1300`, `VM 2300`, `VM 2301`, `VM 2400` + export offline `config.xml` OPNsense.
- [ ] **0.3**: Salvare in `backups/pre-extreme-decommission-2026-12-20/` (`chmod 600`) da `pve-fw`, `pve1`, `pve2`:
  - `/etc/network/interfaces`, `/etc/hosts`, `/etc/pve/corosync.conf`, `ip -br link`, `lspci -nn | grep -i eth`.
- [ ] **0.4**: Verificare accesso SSH passwordless OOB funzionante su tutti e 3 i nodi via **VLAN 99** (`192.168.100.2`, `192.168.100.11`, `192.168.100.21`) e su `TrueNAS` (`192.168.100.50`) — questo è il **canale di gestione garantito** durante l'intero cutover.
- [ ] **0.5**: Salvare backup finale della configurazione Extreme (`save configuration primary` + dump in `/Users/olindo/devices-backup/`).

---

### Fase 1 — Attivazione Corosync Dual-Ring (`knet`) a Zero Downtime
> **Perché prima del cutover hardware**: attiva subito `link0` su VLAN 99 OOB (Horaco ASIC) mentre Extreme è ancora acceso, garantendo che il cluster Proxmox resti stabile durante tutta la sostituzione della NIC su `pve2` e il ricablaggio 10G.

- [ ] **1.1**: Verificare connettività L2 reciproca su VLAN 99 tra `pve-fw` (`192.168.100.2`), `pve1` (`192.168.100.11`) e `pve2` (`192.168.100.21`) (`ping -c 5 -M do -s 1472`).
- [ ] **1.2**: Aggiornare `/etc/pve/corosync.conf` (incrementando `config_version`) con **dual-ring `knet`**:
  - `ring0_addr` (`link0`, `knet_link_priority: 200` — **primario**): `192.168.100.2` (`pve-fw`), `192.168.100.11` (`pve1`), `192.168.100.21` (`pve2`)
  - `ring1_addr` (`link1`, `knet_link_priority: 100` — **backup**): `10.10.10.31` (`pve-fw`), `10.10.10.11` (`pve1`), `10.10.10.21` (`pve2`)
  - Mantenere invariato `quorum_votes: 3` su `pve-fw` (totale 5, quorum 3).
- [ ] **1.3**: Ricaricare Corosync (`corosync-cfgtool -R`) e verificare su tutti e 3 i nodi con `corosync-cfgtool -s` e `pvecm status`: entrambi i link (`LINK ID 0` VLAN 99 e `LINK ID 1` VLAN 10) devono risultare `connected` con `Quorate: Yes`.

---

### Fase 2 — Sub-Piano Migrazione Hardware `pve2` (`X710-DA2` → `X710-DA4`)
> **GATE DI CONFERMA**: spegnere `pve2` ferma `talos-cp-02` (`2300`) e `talos-cp-03` (`2301`), quindi il cluster Kubernetes andrà in pausa di manutenzione fino al termine di questa fase (OPNsense, Internet, TrueNAS, `mcp-host` e `antigravity` restano **100% online**).

#### 2A — Spegnimento Controllato `pve2`
- [ ] **2A.1**: Confermare che `pve-fw` (`quorum_votes=3`) + `pve1` mantengano quorum (4/5 voti) su Corosync `link0` (VLAN 99).
- [ ] **2A.2**: Arrestare in modo ordinato le VM su `pve2` via SSH (`root@192.168.100.21`):
  - `qm shutdown 2400 --timeout 60` (`olilab-worker`)
  - `qm shutdown 2301 --timeout 60` (`talos-cp-03`)
  - `qm shutdown 2300 --timeout 60` (`talos-cp-02`)
  - Verificare `qm list` tutte `stopped`.
- [ ] **2A.3**: Spegnere `pve2` (`shutdown -h now`), attendere spegnimento fisico e scollegare l'alimentazione.

#### 2B — Sostituzione Fisica della Scheda (Intervento Manuale Utente)
- [ ] **2B.1**: Scollegare i 2 cavi DAC dalla vecchia `X710-DA2` di `pve2` (lasciare collegato il cavo RJ45 OOB `nic0` verso `Horaco P2`).
- [ ] **2B.2**: Rimuovere la `X710-DA2` dallo slot PCIe x16 e installare la **Intel X710-DA4** verificando il corretto fissaggio meccanico e il flusso d'aria sulle alette del dissipatore.
- [ ] **2B.3**: Riaccendere `pve2` (inizialmente senza DAC oppure con i DAC non ancora spostati da Extreme: `pve2` salirà in rete tramite **OOB `192.168.100.21`** su Horaco e si ricongiungerà subito a Corosync via `link0`!).

#### 2C — Discovery PCIe, Mappatura Porte & Configurazione `vmbr1` su `pve2`
- [ ] **2C.1**: Accedere via SSH OOB (`ssh root@192.168.100.21`) e verificare riconoscimento hardware e banda PCIe:
  - `lspci -nn | grep -i X710` (attese 4 funzioni `01:00.0`..`01:00.3`, PCI ID `8086:1572`, driver `i40e`).
  - `lspci -vv -s 01:00.0 | grep -E "LnkCap|LnkSta"` → **Gate obbligatorio**: confermare `Speed 8GT/s, Width x8` (non `x4` o degradato).
  - `ip -br link` → annotare i nomi esatti assegnati dal kernel (attesi `enp1s0f0np0`, `enp1s0f1np1`, `enp1s0f2np2`, `enp1s0f3np3`) e i 4 MAC address.
  - Usare `ethtool -p <iface> 10` per confermare la corrispondenza fisica porta sinistra→destra sulla staffa (etichettare fisicamente P1, P2, P3, P4).
- [ ] **2C.2**: Verificare firmware/flag transceiver `i40e` (`ethtool -i enp1s0f0np0`, `dmesg | grep -i i40e`) per escludere warning sui moduli DAC.
- [ ] **2C.3**: Configurare `/etc/network/interfaces` su `pve2` con bridge VLAN-aware `vmbr1` + `vmbr1.10` (mantenendo intatta `nic0` OOB `192.168.100.21/24`):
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
- [ ] **2C.4**: Aggiornare le 3 VM su `pve2` (`2300`, `2301`, `2400`) da `bridge=vmbr20` a `bridge=vmbr1,tag=20` preservando identico MAC address (e abilitando `queues=4` su `2300` se non già presente). Non avviarle ancora finché il cablaggio Fase 3 non è collegato (oppure avviarle subito dopo Fase 3).

---

### Fase 3 — Cutover Rete `pve-fw`, `pve1` e Ricablaggio Fisico (Extreme come Rollback)
> **Finestra breve (~5 min per il 10G compute; Internet/WAN e TrueNAS su `pve-fw nic3` restano UP tutto il tempo!).**

#### 3A — Preparazione `pve-fw` (via OOB `192.168.100.2`)
- [ ] **3A.1**: Spostare `nic4` dentro `vmbr1` (`bridge-vids 10 20`, **NO VLAN 100**, NO VLAN 1) e spostare l'IP `10.10.10.31/24` da `nic4` raw a **`vmbr1.10`**.
- [ ] **3A.2**: Verificare `bridge vlan show` su `pve-fw`:
  - `nic1`: `1 PVID`, `10, 20, 30, 99, 100` (**unico link con VLAN 100!**)
  - `nic2`: `10, 20` (NO `100` — verso `pve2 P1`)
  - `nic3`: `20 PVID Egress Untagged`, `10` (NO `100` — verso `TrueNAS` backup)
  - `nic4`: `10, 20` (NO `100` — verso `pve1 P1` backup)
  - `tap100i1` (`vtnet1` OPNsense): `100 PVID Egress Untagged`

#### 3B — Preparazione `pve1` (via OOB `192.168.100.11`)
- [ ] **3B.1**: Configurare `bond0` (`active-backup`, `bond-primary enp1s0f0np0`, `bond-miimon 100`, `bond-num_grat_arp 5`) + `vmbr1` VLAN-aware + `vmbr1.10` (`10.10.10.11/24`, gw `10.10.10.1`):
  ```ini
  auto bond0
  iface bond0 inet manual
      bond-slaves enp1s0f0np0 enp1s0f1np1
      bond-miimon 100
      bond-mode active-backup
      bond-primary enp1s0f0np0
      bond-num_grat_arp 5

  auto vmbr1
  iface vmbr1 inet manual
      bridge-ports bond0
      bridge-stp off
      bridge-fd 0
      bridge-vlan-aware yes
      bridge-vids 10 20

  auto vmbr1.10
  iface vmbr1.10 inet static
      address 10.10.10.11/24
      gateway 10.10.10.1
  ```
- [ ] **3B.2**: Aggiornare `VM 1300` (`talos-cp-01`) a `bridge=vmbr1,tag=20` (stesso MAC, `queues=4`).

#### 3C — Ricablaggio Fisico dei 4 DAC & Spegnimento Extreme
- [ ] **3C.1**: Spegnere logicamente lo switch Extreme (o scollegare i DAC uno alla volta) così `TrueNAS` commuta pulitamente su `pve-fw nic3` durante lo spostamento cavi.
- [ ] **3C.2**: Collegare i 4 cavi DAC secondo la mappa della Sezione 2:
  1. `pve-fw nic2` ↔ `pve2 P1` (`enp1s0f0np0`)
  2. `pve1 P0` (`enp1s0f0np0`) ↔ `pve2 P2` (`enp1s0f1np1`)
  3. `TrueNAS enp1s0f0np0` ↔ `pve2 P3` (`enp1s0f2np2`)
  4. `pve1 P1` (`enp1s0f1np1`) ↔ `pve-fw nic4`
  *(Invariati: `Horaco P9 ↔ pve-fw nic1` e `pve-fw nic3 ↔ TrueNAS enp1s0f1np1`).*
- [ ] **3C.3**: Verificare `ethtool` `10000Mb/s Full` su tutte le porte, `cat /proc/net/bonding/bond0` su `pve1` (attivo `enp1s0f0np0`) e stato `bond0` su `TrueNAS` (attivo `enp1s0f0np0` → `pve2 P3`).
- [ ] **3C.4**: Avviare `VM 2300`, `VM 2301`, `VM 2400` su `pve2` (e riavviare/riconnettere `VM 1300` se necessario) → verificare `talosctl etcd members` (3/3), `kubectl get nodes` (3/3 `Ready`), NFS mount su TrueNAS (`10.10.20.50`) e PBS (`10.10.10.100`).

---

### Fase 4 — Collaudo End-to-End & Benchmark (Gate Vincolante prima della Dismissione)
> **Nessuna rimozione permanente di asset Extreme finché tutti e 6 i test seguenti non sono VERDI.**

- [ ] **4.1 — Corosync Dual-Ring**: `corosync-cfgtool -s` su `pve-fw`, `pve1`, `pve2` → `LINK ID 0` (VLAN 99) e `LINK ID 1` (VLAN 10) entrambi `connected`, `pvecm status` 3/3 nodi, 5/5 voti, `Quorate: Yes`.
- [ ] **4.2 — Benchmark Throughput `iperf3` (10G)**:
  - `pve2 ↔ TrueNAS` (atteso ≥ 9,3 Gbps, CPU bridge 0%)
  - `pve1 ↔ TrueNAS` (atteso ≥ 9,2 Gbps, monitorando `mpstat`/CPU su `pve2`)
  - `pve1 ↔ pve2` (atteso ≥ 9,3 Gbps)
  - `Mac Studio ↔ TrueNAS` (atteso ≥ 9,0 Gbps)
  - Test backup/restore PBS da `pve1`/`pve2` verso `10.10.10.100`.
- [ ] **4.3 — Sicurezza Isolamento WAN Eolo**: verificare `bridge vlan show` su `pve-fw` + assenza totale di frame VLAN 100 su `pve2`/`pve1`/`TrueNAS` + test navigazione/DNAT HTTPS 443 (`test_internet.sh`).
- [ ] **4.4 — Test Failover Reale (Reboot `pve2` in `FULL`)**: *(gate conferma utente prima del reboot)*
  - Riavviare `pve2` mentre gira ping continuo da `pve1` verso `TrueNAS` (`10.10.20.50`) e `OPNsense` (`10.10.20.1`).
  - Verificare failover `<1s` di `TrueNAS bond0` (`pve-fw nic3`) e `pve1 bond0` (`pve-fw nic4`), **0 packet loss** su Corosync `link0` (`pve1 ↔ pve-fw`), e rientro automatico sui link primari al ritorno di `pve2`.
- [ ] **4.5 — Test Failover Corosync**: simulazione temporanea down su `link0` (o verifica switchover `knet`) → conferma subentro istantaneo `link1` (VLAN 10).
- [ ] **4.6 — Ciclo Completo `lab_mode_*`** *(dopo aggiornamento temporaneo/definitivo degli script)*:
  - `lab_mode_full` → `lab_mode_eco` (`pve1`/`pve2` spenti, `TrueNAS` su `pve-fw nic3` a 10G, `pve-fw` quorate 3/5) → `lab_mode_off` → `lab_mode_full` (3/3 K8s Ready, 3/3 etcd).

---

### Fase 5 — Dismissione Completa Extreme X620-X10 & Consolidamento SSoT
- [ ] **5.1 — Script `lab_mode_*` & Diagnostica**:
  - Rimuovere chiamate a `ensure_switch_on.yml` e `ensure_switch_off.yml` da `scripts/infrastructure/lab_mode_full.sh`, `lab_mode_eco.sh` e `lab_mode_off.sh` (mantenendo la verifica del failover `TrueNAS` verso `pve-fw nic3` in `lab_mode_eco.sh` quando `pve2` si spegne!).
  - Aggiornare `scripts/infrastructure/lab_mode_status.sh` rimuovendo il probe `extreme_ssh` / `EXTREME_UP` e aggiornando le regole di congruenza `FULL`/`ECO`/`OFF`.
  - Archiviare/rimuovere (`git rm`) i playbook EXOS obsoleti: `ansible/playbooks/infrastructure/{ensure_switch_on.yml,ensure_switch_off.yml,exos_port10_boot_recovery.yml}` e `ansible/playbooks/{exos_*.yml,test_exos_ports.yml,configure_vlan_*.yml}` (verificando prima che nessuno tocchi Horaco/GoodTop!).
- [ ] **5.2 — Homepage (4 Modalità) & Rollout**:
  - Rimuovere la card/widget Extreme (`tuya/api/v1/devices/extreme/power`) da `homepage/{external,lab_mode_full,lab_mode_eco,lab_mode_off}/services.yaml`.
  - Eseguire rollout Kustomize K8s + sync ECO TrueNAS + OrbStack secondo skill `homepage-manager`.
- [ ] **5.3 — MCP `exos`, Presa Tuya & OPNsense DNS/DHCP**:
  - Rimuovere il server `"exos"` da `~/.gemini/config/mcp_config.json` (e riallineare Cline con `cline-sync` se usato).
  - Rimuovere `presa-extreme` (`10.10.20.128`) da DHCP Kea / Unbound DNS su OPNsense (via MCP `opnsense`) e liberare fisicamente la presa smart Tuya.
- [ ] **5.4 — Consolidamento SSoT & Wiki**:
  - Aggiornare `rete.json`: impostare `extreme` a `"status": "dismesso"`, rimuovere `presa-extreme`, aggiornare cablaggi e porte di `pve-fw`, `pve1` (**correzione `X710-DA4`**), `pve2` (**nuova `X710-DA4`**) e `truenas` (`primary_port: "pve2 P3"`).
  - Aggiornare `wiki/entities/TrueNAS.md` (**correzione `X710-DA2`** + primario `bond0` su `pve2 P3`), `wiki/entities/PVE_FW.md`, `wiki/entities/Network_Registry.md`, `wiki/workflows/Power_Sequence.md`, e marcare `wiki/entities/Ansible_Extreme_EXOS.md` come deprecato/archiviato.
  - Eseguire `python3 scripts/network/validate_network.py && python3 scripts/wiki/build_wiki_context.py` con esito verde.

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

#### Checklist Operativa Fase 6A
- [ ] **6.1 — Cablaggio & Bridge `vmbr50` (MTU 9000)**:
  - Collegare 1 DAC di scorta tra `pve2 P4` (`enp1s0f3np3`) e `pve1 P2` (`enp1s0f2np2`).
  - Su `pve2`: spostare `enp1s0f2np2` (P3) da `vmbr1` al nuovo bridge `vmbr50` (`bridge-ports enp1s0f2np2 enp1s0f3np3`, `mtu 9000`).
  - Su `pve1`: creare `vmbr50` (`bridge-ports enp1s0f2np2`, `mtu 9000`).
  - Su `TrueNAS`: sciogliere `bond0` → `enp1s0f1np1` mantiene `10.10.20.50/24` + `vlan10` (PBS) a MTU 1500; `enp1s0f0np0` riceve `10.10.50.50/24` a **MTU 9000**; aggiungere `10.10.50.141`, `10.10.50.142`, `10.10.50.143` agli export NFS (`storage.json`).
  - Verificare end-to-end Jumbo Frames con `ping -M do -s 8972 10.10.50.50` da `pve1` e `pve2` (0 frammentazione).
- [ ] **6.2 — Seconda NIC Storage su Talos**:
  - Aggiungere `net1` (`bridge=vmbr50,mtu=9000,queues=4`) a `VM 1300`, `2300`, `2301` e applicare la configurazione `eth1` (`10.10.50.141/.142/.143`, `mtu: 9000`) nei 3 `talos-config/controlplane-cp-0*.yaml` via `talosctl apply-config`.
- [ ] **6.3 — Migrazione Endpoint NFS & S3 K8s (Zero Perdita Dati)**:
  - Verificare `reclaimPolicy: Retain` sui PersistentVolume NFS interessati (`k8s-arr`, `media`, `qb_temp`, `k8s-n8n`, `jellyfin-trickplay`, `k8s-sn`), arrestare temporaneamente i pod consumer, aggiornare `server: 10.10.50.50` nelle chart/values Helm e ricreare i PV/PVC legati agli stessi dataset ZFS.
  - Aggiornare l'endpoint S3 nativo TrueNAS (`10.10.50.50:3900`) per CNPG (`postgres-wal`), Velero e RAGFlow.
- [ ] **6.4 — Collaudo 20 Gbps Dual-Stream & Consolidamento**:
  - Benchmark simultaneo `iperf3`: `Mac Studio ↔ TrueNAS (10.10.20.50)` **+ `pve1/pve2 ↔ TrueNAS (10.10.50.50)` nello stesso momento** → atteso **~18,5–19,5 Gbps aggregati** con < 5–8% di 1 core di bridging su `pve2` grazie a MTU 9000.
  - Test `lab_mode_eco`: spegnimento `pve1`/`pve2` → verifica 0 ms di interruzione su `10.10.20.50` e `PBS 10.10.10.100`.
  - Aggiornare `rete.json` (nuova VLAN 50 `10.10.50.0/24`), `storage.json` e Wiki (`validate_network.py && build_wiki_context.py`).

---

## 4. Strategia di Rollback

Fino al completamento della Fase 4, lo switch **Extreme X620-X10** resta fisicamente nel rack con configurazione salvata intatta (`primary.cfg`):
- **Rollback rapido (< 10 min)**: riaccendere Extreme, ripristinare `/etc/network/interfaces` da `backups/pre-extreme-decommission-2026-12-20/` su `pve-fw`, `pve1`, `pve2`, riportare i DAC sulle porte originali di Extreme (usando P1/P2 della nuova `X710-DA4` su `pve2` senza nemmeno doverla smontare!) e riportare le VM su `vmbr20`.
- **Nessuna modifica a TrueNAS**: in caso di rollback TrueNAS torna automaticamente sul primario Extreme P8 senza alcun intervento software.

---

## 💾 Stato di Ripristino (AI Save-State)
- **Data**: 2026-12-20 (pausa multi-sessione per ripresa domani).
- **Stato**: **PIANIFICATO — PRONTO PER ESECUZIONE DA FASE 0** (nessuna modifica live ancora applicata a nodi Proxmox, TrueNAS, OPNsense o Extreme).
- **Decisioni consolidate (`/grill-me`)**:
  - Hardware verificato: `pve-fw` X710-DA4 (4p), `pve1` X710-DA4 (4p — fix pendente in `rete.json`), `pve2` da X710-DA2 → **X710-DA4 già posseduta** (1 slot PCIe x8/x16, CPU potente), `TrueNAS` X710-DA2 (2p — fix pendente in `TrueNAS.md`).
  - Topologia core (Fasi 0–5): `pve2` Hub 10G (`vmbr1` VLAN-aware) + doppio failover `active-backup` (`TrueNAS` su `pve-fw nic3`, `pve1` su `pve-fw nic4`) + Corosync dual-ring `knet` (`link0` primario VLAN 99 OOB Horaco ASIC, `link1` backup VLAN 10 10G) + dismissione completa Extreme post-collaudo.
  - Upgrade opzionale (Fase 6A): Split 20 Gbps TrueNAS su bridge dedicato `vmbr50` (MTU 9000, usando `pve2 P4 ↔ pve1 P2` con 1 DAC di scorta) per K8s NFS/S3 (`10.10.50.50`), mantenendo `10.10.20.50` + PBS H24 su `pve-fw nic3`.
- **Prossimo passo alla ripresa**: partire da **Fase 0 (Pre-Flight & Backup)** e **Fase 1 (Corosync dual-ring `knet` a zero downtime)** prima di fermare `pve2` per il montaggio fisico della `X710-DA4` (Fase 2).
- **Comando di ripresa consigliato**: *"Riprendi il piano `[[extreme-decommission-pve2-x710-da4]]` dalla Fase 0"*.

