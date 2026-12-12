---
title: "Migrazione Nodo OPNsense su Proxmox VE 9.2 Stand-Alone (pve-fw) con Intel X710-DA4, Eolo VLAN 100 e Indipendenza da Switch Extreme"
type: plan
status: archived
certified_for_ai: false
created_at: 2026-11-21
archived_at: 2026-11-27
last_updated: 2026-11-27
tags:
  - "#plan"
  - "#opnsense"
  - "#proxmox"
  - "#network"
  - "#x710"
  - "#vlan100"
  - "#eolo"
  - "#extreme"
  - "#oob"
---

# Piano Operativo: Migrazione Nodo OPNsense su Proxmox VE 9.2 Stand-Alone (`pve-fw`) con Intel X710-DA4, Eolo VLAN 100 e Indipendenza da Switch Extreme

> **Percorso Canonico Wiki**: `wiki/plans/opnsense-proxmox-x710-migration.md` (alias: `[[opnsense-proxmox-x710-migration]]`)
> **Comando di Ripresa Sessione**: `/resume [[opnsense-proxmox-x710-migration]]`
> **Governance Collegata**: [[OPNsense]], [[Network_Registry]], [[TrueNAS]], [[Ansible_Extreme_EXOS]], [[opnsense-i3-12100-nvme-migration]], [[cloudflare-static-ip-hybrid-ingress-migration]], [[wol-vlan99-oob-standardization]], [[SCHEMA]].
> **Fonti Canoniche**: `rete.json`, `storage.json`, `raw/ZX310S-8T2XS.pdf`, `raw/PROH610M-EDDR4.pdf`.

---

## 1. Contesto, Inventario Live Verificato e Obiettivi

Il nodo firewall bare-metal attuale (`OPNsense.internal`, `192.168.100.1`) deve essere trasformato in un host **Proxmox VE 9.2 stand-alone H24 (`pve-fw`)** sostituendo la scheda 10G attuale con una **nuova Intel X710-DA4 (4x 10G SFP+)**, virtualizzando OPNsense alla stessa versione corrente (**26.7**) con ripristino integrale della configurazione, trasportando la WAN Eolo (VLAN 100) sulla Porta 1 della X710-DA4 tramite `switch-25g-server` Porta 9, e predisponendo l'infrastruttura per funzionare **anche con lo Switch Core Extreme X620-10X completamente spento** mantenendone al 100% le prestazioni ASIC quando è acceso.

### Inventario Hardware & Software Verificato Live (`192.168.100.1`)

| Componente | Stato Attuale Verificato | Destinazione Post-Migrazione |
| :--- | :--- | :--- |
| **CPU / RAM / Mobo** | Intel Core i3-12100 (4C/8T) / 16 GB DDR4 / MSI PRO H610M-E DDR4 (`MS-7D48`) | Host Proxmox VE 9.2 stand-alone **`pve-fw`** (`ext4 + LVM-thin`) |
| **Storage NVMe** | Intel NVMe 477 GB (`nda0`, ZFS `zroot`: `1.63G` allocati / `466G` liberi) | Formattato su `pve-fw` (`ext4 + LVM-thin`), VM OPNsense `40G` su ZFS virtuale |
| **NIC Onboard 1GbE** | Realtek RTL8111H (`re0`, PCI `03:00.0`, MAC `34:5a:60:d9:9d:13`) — oggi WAN Eolo | **Nuova Porta OOB `pve-fw`** (`192.168.100.2/24`) su `switch-25g-server` **Porta 4** (VLAN 99) |
| **NIC PCIe 10G SFP+** | Emulex OneConnect Skyhawk (`oce0`/`oce1`, `01:00.0/.1`, MAC `oce0` `70:10:6f:ef:59:20`) | Sostituita fisicamente da **nuova Intel X710-DA4 (4x 10G SFP+, driver `i40e`)** |
| **Versione OPNsense** | **OPNsense 26.7 (amd64)** (`FreeBSD 15.1-RELEASE-p1`) | **OPNsense 26.7 (amd64)** in `VM 100` su `pve-fw` |
| **Plugin Installati** | `os-ddclient 1.33`, `os-gdrive-backup 1.0_1`, `os-realtek-re 1.0`, `os-upnp 1.9_1` | `os-gdrive-backup`, `os-upnp`, **`os-qemu-guest-agent`** (rimossi `os-realtek-re` e `os-ddclient`) |
| **Interfaccia WAN** | `wan` = `vlan0.100` (parent `re0`, DHCP Eolo `128.116.132.183/28`, gw `128.116.132.184`) | `wan` = `vtnet1` (`net1` `tag=100` su `vmbr0`, untagged in guest, via Horaco P6 -> P9 -> X710 P1) |
| **Interfacce LAN/Trunk** | `opt4` `TRANSIT` (`oce0`, `192.168.2.254/24`), `lan` (`oce0_vlan99`, `192.168.100.1/24`), `opt1` (`oce0_vlan10`), `opt2` (`oce0_vlan20`), `opt3` (`oce0_vlan30`, `10.10.30.1/24`) | `vtnet0` (`net0` `trunks=1;10;20;30;99` su `vmbr0`): `vtnet0` + `vtnet0_vlan10/20/30/99` |
| **NAT Port Forwards** | `443 -> Active_Traefik_VIP`, `30661 -> 10.10.20.50` (qBittorrent), `20200 -> 10.10.20.70` (SSH) | Invariati (tutte le regole puntano agli alias logici `lan`, `opt1..opt4`, `wan`) |

---

## 2. Decisioni Architetturali Consolidate (Intervista `/grill-me`)

| # | Ambito | Decisione Approvata | Motivazione Tecnica |
| :- | :--- | :--- | :--- |
| **1** | **Architettura NIC X710-DA4** | **Modello 2 — Linux Bridge VLAN-aware (`vmbr0`) su Proxmox (`i40e`) + VirtIO (`queues=4`) su OPNsense** | Evita passthrough VFIO/IOMMU e limiti `if_bridge` in FreeBSD; offre **doppio isolamento WAN** (Horaco `Bridge ID 3` + kernel Linux `bridge-vids`), **zero downtime L2** su Mac/TrueNAS/Wi-Fi/KVM durante i reboot di OPNsense, snapshot/backup PBS completi della VM, e supporto trasparente a **Switch Extreme spento** senza acquistare switch aggiuntivi. |
| **2** | **Sequenza Operativa** | **2 Fasi nello stesso piano (`Fase A` → `Fase B`)** | **Fase A**: migrazione completa su `pve-fw` + VM `100` + Eolo su Horaco P6/P9 mantenendo invariato il Layer 3 su Extreme (collaudo 1:1 a basso rischio con `pve1/2/3` spenti e TrueNAS acceso). **Fase B**: spostamento dei gateway L3 (`10.10.10.1`, `10.10.20.1`) e Kea DHCP su OPNsense, connessione `Letto → Horaco P10`, `bond0` `FAILOVER` su TrueNAS verso X710 P3, e collaudo reale con **Extreme spento**. |
| **3** | **Identità & Rete `pve-fw`** | **Stand-alone H24, IP OOB `192.168.100.2/24`, Gateway/DNS `192.168.100.1`** | Porta MSI onboard `RTL8111H` (`enp3s0`, isolata da `vmbr0` → zero loop L2) collegata a `switch-25g-server` **Porta 4** (VLAN 99). Escluso da Corosync (`pve1/2/3`) e dagli script `lab_mode_eco` / `lab_mode_off`. BIOS `Restore AC Power Loss = Power On`. |
| **4** | **Trasporto Eolo VLAN 100** | **Horaco P6 (`Bridge ID 3` + `Drop Untagged`) → P9 → X710 P1 (`enp1s0f0`) → `net1 tag=100`** | Zero intervento richiesto a Eolo (l'antenna invia già frame `802.1Q VID 100`). La VLAN 100 è consentita **solo** tra `enp1s0f0` e `tap100i1` (`net1`) e bloccata da `Extreme`, `TrueNAS`, `vtnet0` e porta OOB. Paracadute MAC pronto su `vtnet1` se Eolo avesse MAC-lock su `34:5a:60:d9:9d:13`. |
| **5** | **Sizing `pve-fw` & VM `100`** | **Host `ext4 + LVM-thin`; VM `100` `q35`/OVMF `4 vCPU` / `6 GB` RAM / `40 GB` ZFS** | Evita doppio ZFS/ARC sui 16 GB di RAM dell'host lasciando 10 GB liberi; mantiene ZFS (`arc.max=1G`, `atime=off`, `lz4`) + MFS RAM disk `/var/log` & `/tmp` dentro OPNsense per i Boot Environments (`bectl`). Offload hardware disabilitati in OPNsense per stabilità `vtnet` multiqueue. |
| **6** | **Backup Totale & Finestra** | **Doppio Backup su Mac + Pre-download ISO + Finestra offline (~25–30 min)** | Salvataggio in `~/devices-backup/opnsense-26.7-pre-pve-migration/` di tutti i file critici + stream forense compresso `zfs send -R zroot \| gzip` (~700 MB) prima della formattazione NVMe. Nessuna accensione del vecchio Mini PC cold-spare. |
| **7** | **Integrazione Homelab** | **PBS + SSoT + Unbound + Homepage (4 modalità)** | Storage **PBS (`10.10.10.100`)** su `pve-fw` con backup automatico VM `100`; record DNS `pve-fw-direct.pindaroli.org → 192.168.100.2`; aggiornamento `rete.json` + Wiki; card `pve-fw` nelle 4 dashboard Homepage tramite skill `.agents/skills/homepage-manager/`. |

---

## 3. Architettura di Rete Target, Mappe Porte & Riutilizzo Cavi

### Topologia Finale Target (A Valle di Fase A + Fase B)

```mermaid
flowchart TD
    EOLO["Antenna / PoE Eolo (802.1Q VLAN 100)"] -->|"RJ45 1G -> P6"| HOR["switch-25g-server Horaco 192.168.2.3<br/>P4: pve-fw OOB (V99) | P6: Eolo (Bridge 3, V100)<br/>P8: KVM RX (V40) | P9: Trunk+V100 | P10: Letto"]
    LETTO["switch-25g-letto GoodTop 192.168.2.2<br/>Mac Studio 10G + Wi-Fi AP11000 + KVM TX"] <==>|"10G ASIC (P5 <-> P10)<br/>KVM V40 diretto"| HOR

    subgraph PVEFW["Host Proxmox 9.2 Stand-Alone: pve-fw (i3-12100 / 16GB)"]
        OOB["enp3s0 (MSI RTL8111H)<br/>192.168.100.2/24 OOB (isolata da vmbr0)"]
        BR["vmbr0 VLAN-aware (Intel X710-DA4, i40e)<br/>P1 enp1s0f0: VID 1,10,20,30,99,100<br/>P2 enp1s0f1: VID 1,10,20,30,99 (NO 100)<br/>P3 enp1s0f2: PVID 20, VID 10,20 (NO 100)"]
        VM["VM 100 - OPNsense 26.7 (4 vCPU / 6 GB / ZFS)<br/>vtnet0 (trunks=1;10;20;30;99): GW + Kea + Unbound<br/>vtnet1 (tag=100): WAN Eolo 128.116.132.183/28"]
        BR <-->|"vtnet0 (NO V100)"| VM
        BR <-->|"vtnet1 (SOLO V100)"| VM
    end

    HOR <==>|"RJ45 P4 (VLAN 99)"| OOB
    HOR <==>|"DAC 10G (P9 <-> X710 P1)"| BR
    BR <==>|"DAC 10G (X710 P2 <-> Extreme P9)"| EXT["Switch Extreme X620-10X (Puro L2)<br/>pve1 + pve2 + pve3 (spenti in ECO)"]
    EXT <==>|"DAC 10G Primario (P4)<br/>100% ASIC per pve <-> TrueNAS"| NAS["TrueNAS SCALE (10.10.20.50) + PBS (10.10.10.100)<br/>bond0 FAILOVER (V20 untagged + V10 tagged)"]
    BR -.->|"DAC 10G Backup (X710 P3)<br/>Attivo SOLO se Extreme SPENTO"| NAS
```

### Mappa Porte `switch-25g-server` (Horaco `ZX-310S-8T2XS` — `192.168.2.3`)

| Porta | Velocità | Port VLAN (`Bridge ID` / PVID) | Tagged VLAN (`SglTag`) | Ruolo |
| :---: | :---: | :--- | :--- | :--- |
| **1–3** | 2.5G | `Bridge ID 1` (VLAN 99) | — | OOB `pve1`, `pve2`, `pve3` (invariato) |
| **4** | 2.5G | `Bridge ID 1` (VLAN 99) | — | **OOB `pve-fw`** (`enp3s0`, porta MSI onboard) |
| **5** | 2.5G | `Bridge ID 1` (VLAN 99) | — | OOB TrueNAS (invariato) |
| **6** | 2.5G | **`Bridge ID 4` + `Drop Untagged ✅`** | **`Ext 100 → Bridge ID 3`** | **WAN Eolo** (scarta untagged; isola VLAN 100 in `Bridge 3`) |
| **7** | 2.5G | `Bridge ID 0` (VLAN 1) | `Ext 10/20/30/99 → Bridge 0/1` | Porta Trunk di manutenzione/emergenza (libera) |
| **8** | 2.5G | `Bridge ID 2` (VLAN 40) | — | AV Access KVM RX (invariato) |
| **9** | 10G SFP+ | `Bridge ID 0` (VLAN 1/10/20/30) | `BP_21 Ext 99 → Bridge 1` + **`Ext 100 → Bridge 3`** | **Trunk 10G verso X710 Porta 1 (`enp1s0f0`)** |
| **10** | 10G SFP+ | `Bridge ID 0` (VLAN 1/10/20/30) | `Ext 99 → Bridge 1` + `BP_20 Ext 40 → Bridge 2` | **Fase A**: Extreme Porta 9 • **Fase B**: `switch-25g-letto` Porta 5 (**mai `Bridge 3`**) |

### Riutilizzo Cavi Fisici (Zero Cavi DAC 10G Nuovi da Acquistare)

| Cavo Esistente | Collegamento Oggi | Collegamento Fase A | Collegamento Fase B |
| :--- | :--- | :--- | :--- |
| **Patch RJ45 Eolo** | Antenna Eolo ↔ OPNsense `re0` | **Antenna Eolo ↔ Horaco Porta 6** | Invariato |
| **Patch RJ45 nuovo (1x)** | *(non presente)* | **MSI `enp3s0` ↔ Horaco Porta 4** | Invariato |
| **DAC 10G #1** | Horaco P9 ↔ OPNsense `oce0` | **Horaco P9 ↔ X710 P1 (`enp1s0f0`)** | Invariato |
| **DAC 10G #2** | Horaco P10 ↔ Extreme P9 | Invariato (`Horaco P10 ↔ Extreme P9`) | **X710 P2 (`enp1s0f1`) ↔ Extreme P9** |
| **10GBASE-T Letto** | Letto P5 ↔ Extreme P10 | Invariato (`Letto P5 ↔ Extreme P10`) | **Letto P5 ↔ Horaco P10** |
| **DAC 10G #3 (TrueNAS #1)** | TrueNAS `enp1s0f0np0` ↔ Extreme P4 | Invariato (LACP con #4) | Invariato (**Primario `FAILOVER`** su Extreme P4) |
| **DAC 10G #4 (TrueNAS #2)** | TrueNAS `enp1s0f1np1` ↔ Extreme P8 | Invariato (LACP con #3) | **TrueNAS `enp1s0f1np1` ↔ X710 P3 (`enp1s0f2`)** (**Backup `FAILOVER`**) |

### Mappatura Interfacce Dentro OPNsense (Oggi → Fase A → Fase B)

| Ruolo Logico XML | Nome Interfaccia Oggi | Nome Fase A (L3 su Extreme) | Nome Fase B (L3 su OPNsense) |
| :--- | :--- | :--- | :--- |
| `<wan>` (`EOLO_WAN`) | `vlan0.100` (`re0`, tag 100) | **`vtnet1`** (untagged in guest, tag `100` su `vmbr0`) | Invariato (`vtnet1`) |
| `<opt4>` (`TRANSIT`) | `oce0` (`192.168.2.254/24`) | **`vtnet0`** (`192.168.2.254/24`) | Invariato (`192.168.2.254/24` per switch/DNS) |
| `<lan>` (`ADMIN_LAN`) | `oce0_vlan99` (`192.168.100.1/24`) | **`vtnet0_vlan99`** (`192.168.100.1/24`) | Invariato (`vtnet0_vlan99`) |
| `<opt1>` (`LAN_SERVER`) | `oce0_vlan10` (`None`) | **`vtnet0_vlan10`** (`None`) | **`vtnet0_vlan10`** (**`10.10.10.1/24`**) |
| `<opt2>` (`LAN_CLIENT`) | `oce0_vlan20` (`None`) | **`vtnet0_vlan20`** (`None`) | **`vtnet0_vlan20`** (**`10.10.20.1/24` + Kea nativo**) |
| `<opt3>` (`LAN_IOT`) | `oce0_vlan30` (`10.10.30.1/24`) | **`vtnet0_vlan30`** (`10.10.30.1/24`) | Invariato (`vtnet0_vlan30`) |

### Configurazione `/etc/network/interfaces` su `pve-fw`

*(In **Fase A** si dichiarano `enp3s0` e `enp1s0f0` dentro `vmbr0`; in **Fase B** si aggiungono le strofe `enp1s0f1` e `enp1s0f2` dentro `vmbr0` senza toccare la VM `100`.)*

```ini
auto lo
iface lo inet loopback

# Porta OOB separata fisicamente da vmbr0 (zero loop L2, sempre raggiungibile su VLAN 99)
auto enp3s0
iface enp3s0 inet static
    address 192.168.100.2/24
    gateway 192.168.100.1
    dns-nameservers 192.168.100.1

# X710-DA4 Porta 1 -> Switch Horaco Porta 9 (Trunk 1,10,20,30,99 + Eolo 100)
auto enp1s0f0
iface enp1s0f0 inet manual
    bridge-vids 1 10 20 30 99 100
    bridge-pvid 1

# [AGGIUNTA FASE B] X710-DA4 Porta 2 -> Switch Extreme Porta 9 (Trunk senza VLAN 100!)
# auto enp1s0f1
# iface enp1s0f1 inet manual
#     bridge-vids 1 10 20 30 99
#     bridge-pvid 1

# [AGGIUNTA FASE B] X710-DA4 Porta 3 -> TrueNAS enp1s0f1np1 failover (VLAN 20 untagged + VLAN 10 tagged per PBS)
# auto enp1s0f2
# iface enp1s0f2 inet manual
#     bridge-vids 10 20
#     bridge-pvid 20

# Bridge unico VLAN-aware (l'host NON ha IP su vmbr0)
auto vmbr0
iface vmbr0 inet manual
    bridge-ports enp1s0f0
    bridge-stp off
    bridge-fd 0
    bridge-vlan-aware yes
    bridge-vids 1 10 20 30 99 100
```

> [!NOTE]
> **Sicurezza Strict VLAN Filtering**: su `enp1s0f1` (Extreme) ed `enp1s0f2` (TrueNAS) la VLAN `100` è **assente** da `bridge-vids`; inoltre sulla VM `100`, `net0` ha `trunks=1;10;20;30;99` (senza `100`) e `net1` ha `tag=100` (solo untagged su VID 100). Quindi solo `enp1s0f0` e `tap100i1` appartengono al dominio L2 della VLAN 100.

---

## 4. FASE A — Migrazione su Proxmox 9.2 (`pve-fw`) e VM `100` OPNsense (L3 su Extreme)

> **Protocollo Operativo**: ogni singolo blocco di comando deve essere eseguito uno alla volta dopo spiegazione e approvazione esplicita dell'utente, e validato dal relativo test di verifica prima di passare al passo successivo.

### Step A.1: Pre-Flight & Doppio Backup Totale su Mac + Pre-Download ISO

1. **Creazione cartella di backup e snapshot/dump completo OPNsense sul Mac Studio**:

```bash
mkdir -p ~/devices-backup/opnsense-26.7-pre-pve-migration/iso
```

```bash
scp -r root@192.168.100.1:/conf/ ~/devices-backup/opnsense-26.7-pre-pve-migration/conf/
```

```bash
scp -r root@192.168.100.1:/root/.ssh/ ~/devices-backup/opnsense-26.7-pre-pve-migration/root_ssh/
```

```bash
ssh root@192.168.100.1 "opnsense-version; pkg query -e '%n ~ os-*' '%n %v'; cat /boot/loader.conf.local; netstat -rn4; ifconfig -a" > ~/devices-backup/opnsense-26.7-pre-pve-migration/system_inventory.txt
```

```bash
ssh root@192.168.100.1 "zfs snapshot -r zroot@pre-pve-migration && zfs send -R zroot@pre-pve-migration | gzip -1" > ~/devices-backup/opnsense-26.7-pre-pve-migration/opnsense_zroot_full.zfs.gz
```

2. **Backup configurazione Switch Extreme (via `id_rsa_extreme`) e reminder backup Horaco `.bin`**:

```bash
ssh -i ~/.ssh/id_rsa_extreme admin@192.168.2.1 "show configuration" > ~/devices-backup/opnsense-26.7-pre-pve-migration/extreme_running_config.txt
```

*(Backup WebGUI Horaco `http://192.168.2.3`: `System Tools → Backup/Restore Configuration → Backup` e salvare il `.bin` in `~/devices-backup/opnsense-26.7-pre-pve-migration/`.)*

3. **Pre-download ISO Proxmox VE 9.2 e OPNsense 26.7 amd64 sul Mac** (con verifica checksum SHA256 ufficiale) e preparazione chiavetta USB avviabile di Proxmox VE 9.2 (verifica con `diskutil list` + `dd` sul device `/dev/rdiskX`).

4. **Test di Verifica Step A.1**:

```bash
php -r 'simplexml_load_file(getenv("HOME")."/devices-backup/opnsense-26.7-pre-pve-migration/conf/config.xml") or exit(1); echo "XML_OK\n";' && gzip -t ~/devices-backup/opnsense-26.7-pre-pve-migration/opnsense_zroot_full.zfs.gz && ls -lh ~/devices-backup/opnsense-26.7-pre-pve-migration/ ~/devices-backup/opnsense-26.7-pre-pve-migration/iso/
```
*Esito atteso*: `XML_OK`, `gzip -t` exit `0`, presenza del `.zfs.gz` (~600–800 MB), delle ISO verificate e della chiavetta USB Proxmox 9.2 pronta.

---

### Step A.2: Configurazione `switch-25g-server` (`192.168.2.3`) per Eolo VLAN 100 & Porta 4 OOB

Nella WebGUI di `switch-25g-server` (`http://192.168.2.3`, in **English** senza traduzione automatica):
1. Verificare che **`Port_4`** sia `Enabled = ✅`, `Bridge ID = 1` (VLAN 99 OOB Access, già censita).
2. In **`Port VLAN`**: impostare **`Port_6`** su `Enabled = ✅`, `Bridge ID = 4` e spuntare **`Drop Untagged`** (blocca frame untagged provenienti dall'antenna Eolo).
3. In **`Tagged VLAN`**: aggiungere due nuove regole libere (es. `BP_22`, `BP_23`):
   - `BP_22`: `Enabled = ✅`, `Tag Type = SglTag`, `Port = 6`, `Bridge ID = 3`, `External VLAN = 100`, `Internal VLAN = 0`
   - `BP_23`: `Enabled = ✅`, `Tag Type = SglTag`, `Port = 9`, `Bridge ID = 3`, `External VLAN = 100`, `Internal VLAN = 0`
4. Cliccare **`Apply`** e **`Save`** in entrambe le pagine; esportare un nuovo backup `.bin` post-modifica.
5. **Test di Verifica Step A.2**: ricaricare le pagine `Port VLAN` e `Tagged VLAN` su `http://192.168.2.3` verificando la persistenza di `Port_6 (Bridge 4, Drop Untagged)` e di `Bridge ID 3` esclusivamente su `Port 6` e `Port 9` (assente su `Port 10`). Verificare che l'homelab continui a navigare senza interruzioni.

---

### Operatività Mac Studio in Hotspot + OOB Split-Routing (Gemini Online durante la Migrazione)

Sul Mac Studio (`olindo-macstudio`), l'ordine dei servizi di rete macOS ha già **`(1) Wi-Fi (en1)`** sopra **`(2) Ethernet 10G (en0)`** e **`(3) vlan99 Configuration (vlan0, 192.168.100.99/24)`**. Questo permette di mantenere **Gemini / Antigravity connessi a Internet via Hotspot** mentre il Mac continua a raggiungere in Layer 2 `pve-fw` (`192.168.100.2`) e la nuova VM OPNsense (`192.168.100.1`) su VLAN 99 OOB:

1. **Prima di spegnere il vecchio OPNsense nello Step A.3**:
   - Lasciare collegato il cavo Ethernet `en0` del Mac Studio.
   - Connettere il **Wi-Fi (`en1`) all'hotspot del telefono** (verificare che la subnet hotspot non sia `192.168.100.0/24`; iPhone `172.20.10.0/28` e Android `192.168.43.0/24` sono esenti da conflitto).
   - *(Opzionale)* Se durante l'assenza di OPNsense servisse aprire la WebGUI di Horaco (`192.168.2.3`) o accedere a Extreme (`192.168.2.1`), abilitare temporaneamente `vlan1 Configuration` (`192.168.2.99/24`) nelle Impostazioni di Rete macOS.
2. **Test di Verifica Split-Routing (prima di spegnere OPNsense)**:

```bash
netstat -rn -f inet | grep -E '^default|192\.168\.100' && curl -sI --max-time 5 https://1.1.1.1 | head -n 1 && ping -c 2 192.168.100.1
```
*Esito atteso*: `default` su `en1` (Hotspot → Gemini online), `192.168.100/24` su `vlan0` (OOB attivo per `pve-fw` `192.168.100.2` e nuova VM `100` `192.168.100.1`).

> [!TIP]
> **Modalità di esecuzione dal Step A.4 in poi**: dopo i ~5 minuti dell'installer USB di Proxmox VE 9.2 in loco (`Step A.4`), **tutti i passi successivi** (`Step A.4` post-install, `Step A.5` WebGUI `https://192.168.100.2:8006` + `qm`, `Step A.6` ripristino `config.xml`) si eseguono interamente dal Mac Studio con **Gemini attivo via Hotspot (`en1`)** e accesso diretto via **`vlan0` OOB (`192.168.100.0/24`)**.

---

### Step A.3: Release DHCP Eolo, Spegnimento OPNsense, Swap X710-DA4 & Cablaggio Fase A

1. **Rilascio pulito del lease DHCP Eolo e spegnimento OPNsense** *(inizio finestra offline ~25–30 min)*:

```bash
ssh root@192.168.100.1 "dhclient -r vlan0.100; shutdown -p now"
```

2. **Intervento fisico a macchina scollegata dalla corrente**:
   - Rimuovere la **Emulex OneConnect 10G** dallo slot PCIe.
   - Installare la **Intel X710-DA4 (4x 10G SFP+)** nello slot PCIe `x16` della MSI PRO H610M-E DDR4.
   - **Cablaggio Fase A**:
     - Cavo **Eolo (antenna/PoE)** → **`switch-25g-server` Porta 6**.
     - Cavo patch RJ45 **MSI onboard `RTL8111H`** → **`switch-25g-server` Porta 4** (OOB VLAN 99).
     - Cavo **DAC 10G #1** da **`switch-25g-server` Porta 9** → **Porta 1 (la più vicina alla staffa/slot superiore) della Intel X710-DA4**.
     - Inserire la chiavetta USB di installazione **Proxmox VE 9.2**.
3. **Verifica BIOS MSI Click BIOS 5** (`Canc` all'accensione):
   - **Virtualizzazione**: `Intel Virtualization Technology (VT-x)` = `Enabled`, `Intel VT-d` = `Enabled`.
   - **Power & Affidabilità**: `Restore after AC Power Loss` = `Power On`, `Secure Boot` = `Disabled`, `HD Audio Controller` = `Disabled`.
   - **Efficienza & PCIe**: `CPU Lite Load` = `Mode 4`, `Intel C-State` = `Enabled`, `PCIe ASPM` = `Disabled`, Smart Fan attiva.

---

### Step A.4: Installazione Proxmox VE 9.2 (`pve-fw`) & Configurazione `vmbr0` VLAN-Aware

1. **Installazione Proxmox VE 9.2** dalla chiavetta USB sull'NVMe 477 GB:
   - **Filesystem**: **`ext4`** (LVM-thin standard).
   - **Management Interface**: selezionare la porta 1G onboard Realtek (`enp3s0` / `nic0` — verificare link UP su Porta 4 Horaco).
   - **Hostname (FQDN)**: `pve-fw.pindaroli.org`
   - **IPv4**: `192.168.100.2/24` • **Gateway**: `192.168.100.1` • **DNS**: `192.168.100.1`.
   - Rimuovere la chiavetta USB al reboot.
2. **Iniezione chiave SSH dal Mac Studio via VLAN 99 OOB & verifica hardware X710-DA4**:

```bash
ssh-copy-id -i ~/.ssh/id_ed25519.pub root@192.168.100.2
```

```bash
ssh -o BatchMode=yes root@192.168.100.2 "pveversion; lspci -nn | grep -i -E 'x710|ethernet|8086:1572'; ip -br link; dmesg | grep -i -E 'DMAR|IOMMU|i40e' | head -n 20"
```
*Nota*: verificare i nomi esatti delle 4 porte X710 (es. `enp1s0f0np0..enp1s0f3np3` o `enp1s0f0..3`) e il nome della porta onboard (es. `enp3s0` o `nic0`) e adeguare `/etc/network/interfaces` di conseguenza.

3. **Configurazione `/etc/network/interfaces` su `pve-fw`** (OOB separata + `vmbr0` VLAN-aware su Porta 1 X710) e validazione sintattica:

```bash
ssh root@192.168.100.2 "cp /etc/network/interfaces /etc/network/interfaces.bak_install && ifreload -a -n"
```
*(Scrittura `/etc/network/interfaces` secondo lo schema Fase A in Sezione 3 usando i nomi esatti rilevati da `ip -br link`, poi `ifreload -a`.)*

4. **Test di Verifica Step A.4**:

```bash
ssh -o BatchMode=yes root@192.168.100.2 "ip -br link; bridge vlan show; ethtool enp1s0f0 | grep -E 'Speed|Duplex|Link detected'"
```
*Esito atteso*: porta OOB `UP` su `192.168.100.2/24` (ping stabile da Mac `192.168.100.99`), X710 Porta 1 `10000Mb/s Full Link detected: yes`, `bridge vlan show` mostra i VID `1, 10, 20, 30, 99, 100` su Porta 1 di `vmbr0`.

---

### Step A.5: Upload ISO OPNsense 26.7, Creazione VM `100` & Installazione Base

1. **Trasferimento ISO OPNsense 26.7 dal Mac a `pve-fw` via OOB**:

```bash
scp ~/devices-backup/opnsense-26.7-pre-pve-migration/iso/OPNsense-26.7*.iso root@192.168.100.2:/var/lib/vz/template/iso/
```

2. **Creazione dichiarativa della VM `100` (`opnsense`) via `qm create`**:

```bash
ssh root@192.168.100.2 "qm create 100 --name opnsense --ostype l26 --machine q35 --bios ovmf --efidisk0 local-lvm:1,efitype=4m,pre-enrolled-keys=0 --cpu host --cores 4 --sockets 1 --memory 6144 --balloon 0 --scsihw virtio-scsi-single --scsi0 local-lvm:40,discard=on,ssd=1,iothread=1 --net0 virtio,bridge=vmbr0,queues=4,firewall=0,trunks='1;10;20;30;99' --net1 virtio,bridge=vmbr0,queues=4,firewall=0,tag=100 --cdrom local:iso/OPNsense-26.7-dvd-amd64.iso --boot order=scsi0;ide2 --onboot 1 --startup order=1 --agent enabled=1 --serial0 socket --vga std"
```
*(Adattare il nome esatto del file ISO caricato in `/var/lib/vz/template/iso/`.)*

3. **Avvio VM `100` e installazione guidata OPNsense 26.7 da console WebGUI (`https://192.168.100.2:8006`)**:
   - Login `installer` / `opnsense` → **Install (ZFS)** → `stripe` su disco `da0` (40 GB VirtIO SCSI) → Swap `4g` → `Complete Install` + rimozione ISO CD-ROM (`qm set 100 --ide2 none,media=cdrom`).
   - Al primo boot a console: opzione **`1` (Assign interfaces)** → creare VLAN `99` su `vtnet0` (`vtnet0_vlan99`), assegnare **`LAN = vtnet0_vlan99`**, **`WAN = vtnet1`**; opzione **`2` (Set interface IP)** → `LAN = 192.168.100.1/24` (No DHCP, No gateway); opzione **`8` (Shell)** → attivazione temporanea SSH per `root`.
4. **Test di Verifica Step A.5**:

```bash
ssh root@192.168.100.2 "bridge vlan show | grep -E 'tap100i|enp1s0f0'" && ping -c 2 192.168.100.1
```
*Esito atteso*: `tap100i0` ha `1, 10, 20, 30, 99` (NO `100`); `tap100i1` ha esclusivamente `100 PVID Egress Untagged`; `192.168.100.1` risponde in L2 via VLAN 99 dal Mac Studio.

---

### Step A.6: Ripristino & Traduzione `config.xml`, Cutover WAN Eolo e Plugin VM

1. **Iniezione chiavi SSH originali (`/conf/sshd/` e `/root/.ssh/`)** sulla VM `100` (`192.168.100.1`).
2. **Traduzione automatizzata di `~/devices-backup/opnsense-26.7-pre-pve-migration/conf/config.xml`** tramite script dedicato `scratch/migrate_opnsense_to_vm.py` sul Mac:
   - `<vlans>`: rimozione della entry `<vlan>` con `tag=100` (`re0` / `vlan0.100`); conversione `oce0` → `vtnet0` e `oce0_vlanXX` → `vtnet0_vlanXX` per i tag `10, 20, 30, 99`.
   - `<interfaces>`: `<wan><if>` → `vtnet1`; `<lan><if>` → `vtnet0_vlan99`; `<opt1><if>` → `vtnet0_vlan10`; `<opt2><if>` → `vtnet0_vlan20`; `<opt3><if>` → `vtnet0_vlan30`; `<opt4><if>` → `vtnet0`.
   - `<system>`: abilitazione esplicita hardware offloading disabilitato per `vtnet` (`disablechecksumoffloading=1`, `disablesegmentationoffloading=1`, `disablelargereceiveoffloading=1`, `disablevlanhwfilter=1`), abilitazione MFS RAM disk (`use_mfs_tmpvar=1`, `use_mfs_var_size=1024`, `use_mfs_tmp_size=512`).
   - `<sysctl>`: rimozione `dev.hwpstate_intel.*` (non applicabili in VM).
   - Validazione XML locale (`simplexml_load_file` / `xmllint`), upload in `/conf/config.xml` sulla VM `100`, tuning ZFS guest (`zfs set atime=off compression=lz4 zroot`, `vfs.zfs.arc.max="1073741824"` in `/boot/loader.conf.local`, pulizia `if_oce_load` e `if_re_load`), e reboot VM `100`.
3. **Verifica acquisizione WAN Eolo (`128.116.132.183/28`)**:
   - Eseguire `ssh root@192.168.100.1 "ifconfig vtnet1; netstat -rn4"`.
   - **Paracadute MAC-Lock (solo se Eolo non assegna `128.116.132.183`)**: impostare `macaddr=34:5a:60:d9:9d:13` su `net1` (`qm set 100 --net1 virtio=34:5a:60:d9:9d:13,...`) e cambiare simultaneamente il MAC della porta OOB `enp3s0` di `pve-fw` con un MAC localmente amministrato (`02:50:56:00:00:02` via `/etc/systemd/network/10-oob-mac.link`), evitando qualsiasi conflitto FDB sullo switch Horaco.
4. **Allineamento plugin OPNsense & repository `pve-fw`**:
   - Su VM `100`: `pkg install -y os-qemu-guest-agent` e rimozione `os-realtek-re` + `os-ddclient`; verifica `os-gdrive-backup` e `os-upnp`.
   - Su `pve-fw`: configurazione repository `pve-no-subscription`, disabilitazione enterprise repo, `apt update && apt full-upgrade -y`.
5. **Test di Verifica Step A.6**:

```bash
ssh root@192.168.100.1 "ifconfig vtnet1 | grep 'inet '; pkg query -e '%n ~ os-*' '%n %v'; zpool list" && curl -sI https://1.1.1.1 | head -n 5
```
*Esito atteso*: `vtnet1` con `inet 128.116.132.183`, Internet ripristinato in tutta la casa *(fine finestra offline)*, `os-qemu-guest-agent` attivo (`qm guest cmd 100 ping` ok su `pve-fw`).

6. **Disconnessione Hotspot su Mac Studio (ritorno su LAN/Eolo)**:
   - Scollegare il Wi-Fi del Mac Studio dall'hotspot del telefono (e disattivare eventualmente `vlan1 Configuration` se attivata in precedenza) così che la `default route` torni automaticamente su `en0` (`10.10.20.1` → nuova VM OPNsense + Eolo).
   - **Verifica ritorno su Eolo**:

```bash
netstat -rn -f inet | grep '^default' && curl -s https://api.ipify.org
```
*Esito atteso*: `default` su `10.10.20.1` (`en0`) e IP pubblico restituito uguale a `128.116.132.183`.

---

### Step A.7: Collaudo Completo Fase A (`pve1/2/3` Spenti, Extreme Acceso, TrueNAS + PBS Accesi)

1. Avviare **TrueNAS** (che accende anche **PBS** `10.10.10.100`), lasciando **`pve1`, `pve2`, `pve3` spenti**.
2. Eseguire la suite di verifica end-to-end:
   - `./scripts/infrastructure/test_internet.sh`
   - `./scripts/network/test_dns.sh`
   - `./scripts/network/test_dhcp.sh`
   - `python3 scripts/opnsense/check_opnsense_plugins.py`
   - Verifica servizi esterni/interni in modalità ECO: `https://home.pindaroli.org`, `https://jellyfin.pindaroli.org`, connettività porta P2P qBittorrent `30661`.
3. **Configurazione Storage PBS (`10.10.10.100`) su `pve-fw` e primo backup VM `100`**:
   - Aggiunta storage PBS su `pve-fw` (`pvesm add pbs pbs-truenas --server 10.10.10.100 --datastore pbs-store ...`), configurazione job di backup giornaliero della VM `100`, ed esecuzione di un backup manuale di test (`vzdump 100 --storage pbs-truenas --mode snapshot`).
4. **Test di riavvio `pve-fw`**: `ssh root@192.168.100.2 "reboot"` → verifica che Proxmox avvii automaticamente la VM `100` (`onboot=1`) e ripristini WAN + DNS + LAN entro ~60 secondi.

---

## 5. FASE B — Indipendenza da Switch Extreme (L3 su OPNsense & TrueNAS `FAILOVER`)

### Step B.1: Estensione `vmbr0` su `pve-fw` per Porte 2 e 3 della X710-DA4

1. Aggiornare `/etc/network/interfaces` su `pve-fw` decommentando le strofe `enp1s0f1` (`bridge-vids 1 10 20 30 99`, `bridge-pvid 1` — Extreme Porta 9) e `enp1s0f2` (`bridge-vids 10 20`, `bridge-pvid 20` — TrueNAS failover + PBS), aggiungendole a `bridge-ports` di `vmbr0`.
2. **Test di Verifica Step B.1**:

```bash
ssh root@192.168.100.2 "ifreload -a -n && ifreload -a && bridge vlan show"
```
*Esito atteso*: zero errori; la VLAN `100` è presente **solo** su `enp1s0f0` e `tap100i1` (assente da `enp1s0f1` ed `enp1s0f2`).

---

### Step B.2: Spostamento Layer 3 (`10.10.10.1`, `10.10.20.1`, Kea DHCP) da Extreme a OPNsense

1. **Snapshot di sicurezza pre-Fase B su `pve-fw`**:

```bash
ssh root@192.168.100.2 "qm snapshot 100 pre-fase-b --description 'Stato Fase A verificato con L3 su Extreme'"
```

2. **Creazione Playbook Ansible permanente** `ansible/playbooks/exos_demote_l3_and_truenas_failover.yml` (nel rispetto dell'*Ansible Mandate* per Extreme EXOS) che esegue in modo dichiarativo su `192.168.2.1`:
   - Rimozione `bootprelay` su VLAN `client` / `server` (`disable bootprelay ipv4 vlan client`, `disable bootprelay ipv4 vlan server`).
   - Rimozione IP SVI `10.10.10.1/24` da VLAN `server` e `10.10.20.1/24` da VLAN `client` (Extreme conserva solo `192.168.2.1/24` su `Default` per management/Ansible e `192.168.100.100/24` su `Mgmt`).
   - Rimozione LAG LACP TrueNAS (`disable sharing 4`), mantenendo Porta 4 come trunk singolo con `client` (VLAN 20) untagged + `server` (VLAN 10) tagged per il link primario TrueNAS/PBS.
   - `save configuration primary`.
3. **Configurazione L3 e Kea DHCP nativo su OPNsense (`192.168.100.1`, via SSH OOB)**:
   - Rimozione rotte statiche `10.10.10.0/24` e `10.10.20.0/24 → 192.168.2.1`.
   - Assegnazione IP `10.10.10.1/24` su `opt1` (`vtnet0_vlan10`, `LAN_SERVER`) e `10.10.20.1/24` su `opt2` (`vtnet0_vlan20`, `LAN_CLIENT`) + verifica regole firewall `Allow` su `opt1` e `opt2`.
   - Configurazione **Kea DHCPv4** con interfaccia attiva `opt2` (VLAN 20 nativa, mantendo `opt4` solo per compatibilità temporanea se necessario), **Option 3 (Routers) = `10.10.20.1`**, **Option 6 (DNS) = `192.168.2.254`**, pool `10.10.20.201–10.10.20.253` e tutte le reservation statiche invariate.
   - Verifica Unbound attivo su `lan, opt1, opt2, opt3, opt4` con ACL `10.10.10.0/24`, `10.10.20.0/24`, `10.244.0.0/16`, `192.168.100.0/24`.
4. **Esecuzione coordinata** del playbook Ansible su Extreme + apply su OPNsense.
5. **Test di Verifica Step B.2**:
   - Su Extreme: `show ipconfig`, `show bootprelay`, `show sharing` (verifica rimozione SVI/bootprelay/LAG 4).
   - Su OPNsense: `netstat -rn4` (rotte dirette su `vtnet0_vlan10` e `vtnet0_vlan20`), test `test_dns.sh`, `test_dhcp.sh` e `test_internet.sh` da Mac Studio.

---

### Step B.3: Conversione TrueNAS `bond0` (`FAILOVER`) & Ricablaggio Fisico Ordinato

1. **Conversione `bond0` su TrueNAS (`10.10.20.50:8443`) da `LACP` a `FAILOVER`** (eseguita *prima* di spostare i cavi fisici, per evitare loop L2):
   - Primary interface: **`enp1s0f0np0`** (resta su Extreme Porta 4 — 100% ASIC Extreme quando acceso).
   - Failover interface: **`enp1s0f1np1`** (andrà su X710 Porta 3).
   - Verificare che `bond0` mantenga `10.10.20.50/24` (`gw 10.10.20.1`) e che `vlan10` (senza IP sull'host, usata dal bridge `br10` di PBS) resti agganciata a `bond0`.
2. **Ricablaggio fisico ordinato** *(1 cavo alla volta)*:
   1. Scollegare DAC **#4** di TrueNAS (`enp1s0f1np1`) da Extreme Porta 8 e collegarlo a **X710 Porta 3 (`enp1s0f2`)**.
   2. Spostare cavo **`switch-25g-letto` Porta 5** (`10GBASE-T`) da Extreme Porta 10 a **`switch-25g-server` (Horaco) Porta 10**. *(Nota: se il transceiver 10GBASE-T richiedesse un link-bounce su Horaco, verificarne il link LED a 10G.)*
   3. Spostare DAC **#2** da **`switch-25g-server` Porta 10** a **X710 Porta 2 (`enp1s0f1`)** (collegamento `X710 P2 ↔ Extreme P9`).
3. **Test di Verifica Step B.3**:
   - Su `pve-fw`: `ethtool enp1s0f1` (`10000Mb/s`, link UP), `ethtool enp1s0f2` (`10000Mb/s`, link UP).
   - Su TrueNAS: `cat /proc/net/bonding/bond0` → `Bonding Mode: fault-tolerance (active-backup)`, `Currently Active Slave: enp1s0f0np0` (su Extreme Porta 4).
   - Test Mac Studio ↔ TrueNAS (`10.10.20.50`), Mac Studio ↔ PBS (`10.10.10.100`), Wi-Fi `ap11000`, KVM 4K VLAN 40 (`GoodTop ↔ Horaco` diretto in ASIC).

---

### Step B.4: Collaudo Reale a Switch Extreme SPENTO & Verifica Failback

1. **Spegnimento fisico Switch Extreme X620-10X** (con `pve1/2/3` spenti e TrueNAS + `pve-fw` accesi).
2. **Matrice di Test End-to-End con Extreme SPENTO**:
   - **Failover automatico TrueNAS/PBS (`<1s`)**: verificare `ssh olindo@10.10.20.50 "cat /proc/net/bonding/bond0"` → `Currently Active Slave: enp1s0f1np1` (via X710 Porta 3) e ping `10.10.20.50` + `10.10.10.100` (PBS).
   - **Rete Client & Wi-Fi**: Internet da Mac Studio e client Wi-Fi (`ap11000`), rinnovo lease DHCP Kea nativo, risoluzione DNS Unbound (`test_dns.sh`, `test_dhcp.sh`, `test_internet.sh`).
   - **Servizi & Streaming**: `https://home.pindaroli.org` (ECO mode + login OAuth2), `https://jellyfin.pindaroli.org`, qBittorrent P2P `30661`, KVM 4K VLAN 40.
   - **Backup su PBS a Extreme spento**: eseguire `vzdump 100 --storage pbs-truenas --mode snapshot` su `pve-fw` verificando completamento al 100%.
3. **Verifica Failback**: riaccendere lo Switch Extreme e verificare che `bond0` su TrueNAS torni automaticamente su Extreme (o risponda regolarmente senza packet loss) e che il traffico `Extreme ↔ X710 P2` risalga a 10 Gbps.

---

## 6. FASE C — Integrazione Homelab, SSoT, Homepage & Governance

1. **Aggiornamento Single Source of Truth (`rete.json`)**:
   - Registrare il nuovo nodo **`pve-fw`** (IP OOB `192.168.100.2`, scheda `Intel X710-DA4` con MAC address reali di tutte e 4 le porte, `enp3s0` OOB su Horaco Porta 4).
   - Aggiornare la sezione `switch-25g-server` (Porte 4, 6, 9, 10 con `Bridge ID 3` e `Bridge ID 4`), `opnsense` (VM `100` su `pve-fw`, `vtnet0` e `vtnet1`, IP L3 su `opt1`/`opt2`), `extreme` (rimozione SVI L3/bootprelay/LAG 4, Porta 10 libera), e `truenas` (`lag` → `active-backup` `FAILOVER` tra Extreme P4 e `pve-fw` X710 P3).
   - Aggiungere alias DNS `pve-fw-direct` per `192.168.100.2` (o override esplicito) ed eseguire `ansible-playbook ansible/playbooks/opnsense/opnsense_sync_dns.yml`.
2. **Aggiornamento Dashboard Homepage**:
   - Attivare e seguire la skill `.agents/skills/homepage-manager/` per integrare **`pve-fw`** in modo simmetrico nelle 4 modalità (`external`, `lab_mode_full`, `lab_mode_eco`, `lab_mode_off`) e verificarne l'icona e il rollout.
3. **Aggiornamento Documentazione Wiki & Validazione Finale**:
   - Aggiornare `wiki/entities/OPNsense.md`, `wiki/entities/Network_Registry.md`, `wiki/entities/TrueNAS.md` (sezione `Evoluzione / Tensioni Note` per il passaggio a `FAILOVER` e la migrazione L3) e censire `pve-fw`.
   - Aggiornare lo status del presente piano a `archived` al termine dell'esecuzione.
   - Eseguire il comando obbligatorio di validazione e rigenerazione:

```bash
python3 scripts/network/validate_network.py && python3 scripts/wiki/build_wiki_context.py
```

---

## 7. Matrice di Rollback & Rischi Mitigati

| Evento / Anomalia | Impatto | Azione di Ripristino Immediata | RTO Stimato |
| :--- | :--- | :--- | :---: |
| **Eolo non rilascia IP `128.116.132.183` su `vtnet1`** | Assenza WAN in Fase A | Impostare MAC `34:5a:60:d9:9d:13` su `net1` della VM `100` (`qm set 100`) e riassegnare MAC amministrato `02:50:56:00:00:02` a `enp3s0` di `pve-fw` via `systemd.link` | **< 2 min** |
| **Problema `vmbr0` / errore `config.xml` nella VM `100`** | OPNsense irraggiungibile su LAN | Accesso garantito in OOB su `pve-fw` (`192.168.100.2:8006` / SSH — `enp3s0` è isolata da `vmbr0`), console VM o restore snapshot/backup | **< 2 min** |
| **Guasto irreversibile durante Fase A** | Impossibilità completare Proxmox/VM | 1) Ripristino `opnsense_zroot_full.zfs.gz` su NVMe tramite Live FreeBSD, oppure 2) accensione vecchio Mini PC cold-spare + ricollegamento cavi | **10–15 min** |
| **Anomalia L3/Failover durante Fase B** | Instabilità DHCP/Gateway o TrueNAS | Ripristino snapshot `qm rollback 100 pre-fase-b` su `pve-fw`, rollback `primary.cfg` su Extreme, riconnessione cavi Fase A | **< 5 min** |
| **Transceiver 10GBASE-T instabile su Horaco P10** | Link Letto ↔ Server assente in Fase B | Verifica negoziazione/cablaggio su `switch-25g-server` Porta 10; fallback immediato mantenendo temporaneamente il link su Extreme P10 fino a cambio transceiver | **< 2 min** |

---

## 💾 Stato di Ripristino (AI Save-State)
- **Fase Attiva**: **Piano Completato al 100% ✅ (Fasi A, B e C concluse e verificate)**
- **Ultima Azione Completata**:
  - **Step A.7**: Token PBS `root@pam!pve-fw`, storage `pbs-truenas`, backup VM `100`, job `backup-opnsense-daily` (`03:00`), `apt full-upgrade` (PVE `9.3.1`, kernel `7.0.14-30-pve`), reboot test superato.
  - **Step B.1–B.4**: `vmbr1` esteso (`nic1/nic2/nic3`), `bond0` TrueNAS in `FAILOVER active-backup`, playbook `ansible/playbooks/exos_demote_l3_and_truenas_failover.yml` applicato su Extreme, OPNsense L3 (`opt1=10.10.10.1/24`, `opt2=10.10.20.1/24`, Kea nativo, NAT/FW `opt2`), Horaco `SglTag` `BP_25..BP_30` (VLAN `10/20/30`), ricablaggio fisico verificato, test completo a **Extreme SPENTO** superato (TrueNAS failover `<1s` su `enp1s0f1np1`, PBS `0.5 ms`, backup `vzdump 100` in 11s a `3.6 GiB/s`) e **failback** verificato al 100% alla riaccensione di Extreme.
  - **Fase C**: Aggiornati `rete.json` (`pve-fw`, MAC X710, `opnsense` VM 100, `extreme` L2, `switch-25g-server` Horaco, `truenas` `FAILOVER`), eseguito `opnsense_sync_dns.yml` + `switch_failover_dns.py --target eco` (`pve-fw` / `pve-fw-direct` -> `192.168.100.2`), aggiunta card `PVE-FW` alle 4 modalità Homepage con rollout `ECO` su TrueNAS, aggiornato Wiki (`OPNsense.md`, `Network_Registry.md`, `TrueNAS.md`, `PVE_FW.md`), piano archiviato.
- **Prossimo Passo Operativo**: Nessuno. Piano completato al 100%. *(Nota: al prossimo avvio del cluster Kubernetes in `FULL`, applicare `kubectl apply -k homepage/` per allineare le ConfigMap di `external` e `lab_mode_full` già aggiornate su Git).*
- **Blocchi/Decisioni Pendenti**: Nessuno.
