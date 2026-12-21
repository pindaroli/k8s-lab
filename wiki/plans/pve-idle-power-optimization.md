---
title: "Ottimizzazione Consumi Idle su pve1, pve2 e pve-fw (Ryzen 9 7945HX & i3-12100)"
type: plan
status: active
certified_for_ai: true
created_at: 2026-12-20
updated_at: 2026-12-21
tags:
  - "#plan"
  - "#proxmox"
  - "#power"
  - "#pve1"
  - "#pve2"
  - "#pve-fw"
  - "#x710"
  - "#ansible"
  - "#bios"
---

# Piano Operativo: Ottimizzazione Consumi Idle su `pve1`, `pve2` e `pve-fw`

> **Percorso Canonico Wiki**: `wiki/plans/pve-idle-power-optimization.md` (`[[pve-idle-power-optimization]]`)
> **Prerequisito / Sequenza**: **Sbloccato** — [[extreme-decommission-pve2-x710-da4]] completato e archiviato il `2026-12-21` (`pve2` con `X710-DA4` `NVM 9.59` e topologia definitiva senza Extreme).
> **Governance Collegata**: [[wol-vlan99-oob-standardization]], [[Talos_Cluster]], [[Power_Sequence]], [[PVE_FW]], [[Network_Registry]].

---

## 1. Decisioni Architetturali (da `/grill-me`, aggiornate 2026-12-21)

| # | Ambito | Decisione Approvata | Motivazione Tecnica |
| :- | :--- | :--- | :--- |
| **1** | **Perimetro Host** | **`pve1`, `pve2` + `pve-fw`** *(TrueNAS escluso)* | Tutti e 3 gli host Proxmox girano oggi con `governor=performance` e `EPP=performance` (`pve1` ~3,85 GHz, `pve2` ~4,07 GHz, `pve-fw` ~2,64 GHz in idle >96%). `TrueNAS` è già in `powersave` e resta fuori perimetro. |
| **2** | **Obiettivo Energetico** | **Solo Idle (Zero tagli TDP/PPT su `pve1`/`pve2`)** | Preserva i picchi K8s/bridge. Su `pve-fw` restano invariati i limiti BIOS già sensati (`PL1=30W`, `PL2=40W`, `CPU Lite Load = Mode 4`, `no_turbo=1`, `C10` attivo). |
| **3** | **Pulizia `cmdline` `pve2`** | **Rimuovere in Fase 1A solo i residui morti (`initrd 7.0.12`, `vfio-pci.disable_idle_d3=1`)** | `pve2` non ha più alcun passthrough `hostpci`. **`pcie_aspm=off` e `pcie_port_pm=off` restano attivi in Fase 1A** e vengono rimossi solo in Fase 1B (`enable_pcie_aspm=true`). |
| **4** | **Allineamento NVM `X710-DA4`** | **Allineare tutti e 3 i nodi a `NVM 9.59` prima di Fase 1B** | Stato live 2026-12-21: `pve2` = `9.59` (`0x80010710`), `pve1` = `7.10` (`0x800051a6`), `pve-fw` = `4.53` (`0x8000206d`). Riduce rischi di bug `i40e` con ASPM L1 su firmware datati (backup NVM preventivo obbligatorio su `pve1` e `pve-fw`). |
| **5** | **`PCIe ASPM` & `pve-fw`** | **Rollout progressivo: `pve2` → `pve1` → `pve-fw` (opt-in separato)** | Su `pve-fw`, `PCIe ASPM = Disabled` risale alla vecchia *Emulex OneConnect* (dismessa); la `X710-DA4` supporta `ASPM L1` (`<16µs`), ma data la criticità H24 (WAN Eolo + DNS) viene testato solo per ultimo e previo upgrade NVM `4.53 → 9.59`. |
| **6** | **Bootloader & Sicurezza** | **`pve1`/`pve-fw` = GRUB, `pve2` = `systemd-boot`** | `tune_pve_idle_power.yml` gestisce automaticamente entrambi. Su `pve-fw` non tocca WoL (`Wake-on: d`), né `tablet` su VM `100`/`101`, né `amd_pstate`. |
| **7** | **Diagnostica `presa-ups`** | **Audit `audit_pve_power.yml` + tabella delta `OFF`/`ECO`/`FULL`** | La baseline live iniziale ha segnato **`359.2 W`** (`240.3 V`, `1.537 A`): serve verificare anche fisicamente i carichi collegati a `presa-ups` e misurare i delta per modalità. |

---

## 2. Fasi Operative

### Fase 0 — Audit & Baseline Live (Read-Only, Post-Cutover Extreme)
- [ ] **0.1 — Telemetria `presa-ups` (`bf09d52ba044d7607dpstd`) e verifica fisica carichi**:
  - Confermare fisicamente quali dispositivi sono collegati a `presa-ups` (attesi: `pve-fw`, `pve1`, `pve2`, `TrueNAS`, `Horaco`, `UPS`).
  - Compilare la tabella delta Watt:

| Scenario | Watt `presa-ups` | Volt / Ampere | Note / Delta |
| :--- | :---: | :---: | :--- |
| **`FULL` baseline (pre-1A, `2026-12-21`)** | **`359.2 W`** | `240.3 V` / `1.537 A` | `pve1` `3849 MHz`, `pve2` `4070 MHz`, `pve-fw` `2637 MHz` (`performance`), `TrueNAS` `3114 MHz` |
| **`FULL` post-Fase 1A (`powersave`/`balance_power`)** | *TBD* | *TBD* | Atteso calo immediato su idle |
| **`FULL` post-Fase 1B (`ASPM` + `NVM 9.59`)** | *TBD* | *TBD* | Dopo rollout `pve2` → `pve1` → `pve-fw` |
| **`ECO` (`pve1`/`pve2` spenti)** | *TBD* | *TBD* | Isola consumo di `pve-fw` + `TrueNAS` + `Horaco` + `UPS` |
| **`OFF` (solo `pve-fw` + `Horaco` + `UPS`)** | *TBD* | *TBD* | Isola consumo base H24 |

- [ ] **0.2 — Audit host via Ansible (sola lettura su `pve1`, `pve2`, `pve-fw`)**:
  ```bash
  ansible-playbook -i ansible/inventory.ini ansible/playbooks/infrastructure/audit_pve_power.yml
  ```
  Verifica su `pve1` (`GRUB`), `pve2` (`systemd-boot`) e `pve-fw` (`GRUB`):
  - `cmdline` / `GRUB_CMDLINE_LINUX_DEFAULT` (`nomodeset`, `amd_pstate`, `pcie_aspm`, `pcie_port_pm`, `vfio-pci.disable_idle_d3`, residui `initrd`)
  - `scaling_driver`, `scaling_governor`, `energy_performance_preference`, **frequenza media CPU (MHz)**, **`intel_pstate/no_turbo`**
  - Versione firmware **`NVM` `X710-DA4`** (`ethtool -i`), capability e stato `ASPM` su `8086:1572` e `10ec:8125`
  - Residenza C-state (`name:disable:usage`), `Wake-on` su `nic0` e flag `tablet` sulle VM.

### Fase 1A — Tuning OS a Zero Rischi (`pve1`, `pve2`, `pve-fw`)
- [ ] **1A.1 — Applicazione `powersave`, `EPP=balance_power`, pulizia residui `pve2` e anti-wakeup VM Talos**:
  ```bash
  ansible-playbook -i ansible/inventory.ini ansible/playbooks/infrastructure/tune_pve_idle_power.yml
  ```
  Il playbook applica in modo idempotente:
  1. **Bootloader**:
     - `pve1` (**GRUB** `/etc/default/grub` + `update-grub`): aggiunge `amd_pstate=active initcall_blacklist=acpi_cpufreq_init cpufreq.default_governor=powersave`.
     - `pve2` (**`systemd-boot`** `/etc/kernel/cmdline` + `proxmox-boot-tool refresh`): aggiunge `amd_pstate=active initcall_blacklist=acpi_cpufreq_init cpufreq.default_governor=powersave`, **rimuove i residui morti** `initrd=\EFI\proxmox\7.0.12-1-pve\initrd.img-7.0.12-1-pve` e `vfio-pci.disable_idle_d3=1`, **mantenendo intatti `pcie_aspm=off` e `pcie_port_pm=off`** fino alla Fase 1B.
     - `pve-fw` (**GRUB** `/etc/default/grub` + `update-grub`): aggiunge solo `cpufreq.default_governor=powersave` (niente `amd_pstate` su Intel; `intel_pstate` già `active` con `no_turbo=1`).
  2. **Unit `systemd` `pve-idle-power.service`** (attiva subito senza attendere reboot):
     - Forza `scaling_governor=powersave` ed `energy_performance_preference=balance_power` su tutti e 3 i nodi.
     - Abilita `power/control=auto` su NVMe/AHCI/Audio/USB/SMBus, **mantenendo `power/control=on` su tutte le NIC** (`nic0` Corosync `link0`/WoL e `X710-DA4` Hub 10G/`bond0`).
     - Ri-arma `ethtool -s nic0 wol g` solo su `pve1`/`pve2` (su `pve-fw` resta `Wake-on: d`).
  3. **VM Talos headless (`1300` su `pve1`; `2300` e `2301` su `pve2`)**: imposta `qm set <vmid> --tablet 0` (`pve-fw` `VM 100`/`101` non toccate). *(Verificare in Fase 0.2 anche `VM 2400` `olilab-worker`.)*
- [ ] **1A.2 — Reboot controllato un nodo alla volta (topologia post-Extreme)**:
  1. `pve2` (`10.10.10.21` — **Hub 10G**): shutdown controllato VM `2400` (se accesa), `2301`, `2300` → `reboot`. Verificare failover `pve1`/`TrueNAS` `bond0` su `pve-fw` e rientro automatico sui link primari `pve2` dopo `updelay=30s`. Attendere `Ready=True` su K8s.
  2. `pve1` (`10.10.10.11`): shutdown controllato VM `1300` → `reboot` → attendere `Ready=True` su K8s.
  3. `pve-fw` (`192.168.100.2`): finestra breve opzionale per verificare persistenza GRUB `cpufreq.default_governor=powersave` (già applicato a runtime dal service).
- [ ] **1A.3 — Verifica post-1A**: rieseguire `audit_pve_power.yml` (atteso `gov: powersave`, `EPP: balance_power`, MHz medi in idle drasticamente ridotti, `corosync` `LINK ID 0`+`1` `connected`, `bond0` attivo sui primari) e registrare i Watt su `presa-ups` nella tabella di Fase 0.1.

### Fase 1B — Allineamento NVM `X710-DA4` (`9.59`) & Test Progressivo `PCIe ASPM`
> [!CAUTION]
> **Prerequisito NVM + Gate Dual-Ring/Hub 10G/WoL**: prima di testare `ASPM`, allineare `pve1` (`7.10` → `9.59`) e `pve-fw` (`4.53` → `9.59`) con backup NVM preventivo. Su `pve-fw`, `4.53` è molto datato: **verificare da `nvmupdate64e`/release notes Intel se serve un aggiornamento intermedio** prima di arrivare a `9.59`. Eseguire **un nodo alla volta** con tutti i gate verdi.

- [ ] **1B.0 — Allineamento firmware `X710-DA4` a `NVM 9.59`**:
  - `pve2`: **già allineato** (`NVM 9.59`, `0x80010710`; backup `6.01` in `/Users/olindo/devices-backup/pve2-x710-da4-nvm601/3CFDFEEA5550/`).
  - `pve1` (`7.10` `0x800051a6` → `9.59`): scaricare `700Series_NVMUpdatePackage_v9_59_Linux.tar.gz`, eseguire `nvmupdate64e -u -s -b -AllowMissingCert -c nvmupdate.cfg` (fermando prima `VM 1300` se opportuno; failover `bond0` non critico), copiare il backup NVM generato in `/Users/olindo/devices-backup/pve1-x710-da4-nvm710/` (verifica SHA256), reboot e verifica `ethtool -i nic1` (`9.59`).
  - `pve-fw` (`4.53` `0x8000206d` → `9.59`): verificare compatibilità salto diretto vs step intermedio con `nvmupdate64e -i` / dry-run (`-s` solo in finestra con accesso console/fisico, dato che ospita `OPNsense`/WAN!), salvare backup NVM in `/Users/olindo/devices-backup/pve-fw-x710-da4-nvm453/` (verifica SHA256), aggiornare, cold/warm reboot e verifica `ethtool -i nic1` + WAN/OPNsense.
- [ ] **1B.1 — Test `ASPM` su `pve2` (`10.10.10.21`)**:
  ```bash
  ansible-playbook -i ansible/inventory.ini ansible/playbooks/infrastructure/tune_pve_idle_power.yml \
    -l 10.10.10.21 -e "enable_pcie_aspm=true pcie_aspm_policy=powersupersave"
  ```
  *(Rimuove automaticamente `pcie_aspm=off` e `pcie_port_pm=off` da `/etc/kernel/cmdline` e imposta `pcie_aspm=force pcie_aspm.policy=powersupersave`.)*
  - Riavviare `pve2` (fermando prima `2400`/`2301`/`2300`).
  - Verificare:
    1. `lspci -vvv -d 8086:1572 | grep -i aspm` (`L1 Enabled`) e zero errori `i40e` in `dmesg`.
    2. `corosync-cfgtool -s` (`LINK ID 0` VLAN 99 e `LINK ID 1` VLAN 10 `connected` senza flap).
    3. Throughput 10G attraverso `vmbr1` di `pve2` (`iperf3` `pve1 ↔ TrueNAS` e `pve2 ↔ TrueNAS`, atteso ≥ 9,2 Gbps) e `bond0` rientrato su `pve2` su `pve1` e `TrueNAS`.
  - **Test WoL reale**: spegnere `pve2` (fermando prima le VM locali) e risvegliarlo con `python3 scripts/network/wake_node.py pve2`.
  - *Rollback se WoL, Corosync o 10G falliscono*: rieseguire con `-e "enable_pcie_aspm=false restore_pcie_aspm_off=true"` su `10.10.10.21` e riavviare.
- [ ] **1B.2 — Test `ASPM` su `pve1` (`10.10.10.11`)**:
  - Ripetere lo stesso flusso su `-l 10.10.10.11` solo a valle del verde su `pve2` (incluso test WoL `python3 scripts/network/wake_node.py pve1`).
- [ ] **1B.3 — Test `ASPM` su `pve-fw` (`192.168.100.2`, opt-in dopo `pve2` + `pve1` + NVM `9.59`)**:
  ```bash
  ansible-playbook -i ansible/inventory.ini ansible/playbooks/infrastructure/tune_pve_idle_power.yml \
    -l 192.168.100.2 -e "enable_pcie_aspm=true pcie_aspm_policy=powersupersave"
  ```
  - Abilitare `PCIe ASPM` nel BIOS MSI Click BIOS 5 (in presenza) e riavviare `pve-fw`.
  - Verificare: zero errori `i40e` in `dmesg`, stabilità WAN Eolo (`test_internet.sh`), DNS Unbound (`test_dns.sh`), throughput `iperf3` su `nic3`/`nic4`, Corosync `LINK ID 0`+`1` e `C8/C10` package residency.
  - *Rollback immediato*: `-e "enable_pcie_aspm=false restore_pcie_aspm_off=true"` su `192.168.100.2` + BIOS `Disabled`.

### Fase 1C — Test Rimozione `nomodeset` su `pve1` (iGPU Raphael DPM, solo se presente)
- [ ] **1C.1 — Verifica & rimozione controllata**: al `2026-12-21` `GRUB_CMDLINE_LINUX_DEFAULT` su `pve1` è `"quiet"` (nessun `nomodeset` presente). Verificare comunque con `audit_pve_power.yml` `amdgpu_loaded` ed eseguire `-e "remove_nomodeset=true"` solo se dovesse comparire `nomodeset`.

### Fase 2 — Checklist BIOS in Presenza (`BD790i 1.09` & `MSI PRO H610M-E`)
> **Un nodo alla volta:**

#### `pve1` e `pve2` (`Minisforum BD790i` / `DRFXL`, BIOS `1.09`)
- [ ] **2.1 — C-State & Idle Power**:
  - `Global C-State Control`: **`Enabled`**
  - `Power Supply Idle Control`: **`Low Current Idle`**
- [ ] **2.2 — PCIe ASPM & Wake-on-LAN (allineamento [[wol-vlan99-oob-standardization]])**:
  - `PCIe ASPM` / `L1 Substates`: **`Enabled`** *(solo se Fase 1B ha confermato stabilità `X710-DA4` e WoL; altrimenti lasciare `Disabled` nel BIOS)*
  - `ErP / EuP Ready / Deep Sleep`: **`Disabled`**
  - `Wake on LAN / Power On by PCI-E / PME`: **`Enabled`**
  - `Restore AC Power Loss`: **`Power On`**
- [ ] **2.3 — Periferiche Inutilizzate**: disabilitare `Onboard Wi-Fi / Bluetooth` (M.2), `HD Audio Controller`, eventuali controller seriali/LED inutilizzati.
- [ ] **2.4 — Nessun Taglio TDP/PPT**: lasciare invariati `PPT` / `TDC` / `EDC` / `Core Performance Boost` (scelta `Solo Idle`).

#### `pve-fw` (`MSI PRO H610M-E DDR4`, BIOS `A.K0`)
- [ ] **2.5 — Confermare limiti attuali + `PCIe ASPM`**:
  - Mantenere `PL1=30W`, `PL2=40W`, `CPU Lite Load = Mode 4`, `no_turbo=1` (`Turbo Boost Disabled`), `Intel C-State = Enabled` (`C10`), `Restore after AC Power Loss = Power On`.
  - Solo in Fase 1B.3 (a valle di `X710-DA4` `NVM 9.59`): passare `Settings > Advanced > PCI Subsystem Settings > PCIe ASPM` da `Disabled` a **`Auto` / `Enabled`**.

### Fase 3 — Verifica Finale & Consolidamento
- [ ] **3.1 — Misura finale**: completare la tabella delta `presa-ups` (`OFF` / `ECO` / `FULL`), verificare `powertop` (Package C-states) e testare `lab_mode_eco.sh` → `lab_mode_full.sh` (WoL completo + `bond0` failback).
- [ ] **3.2 — Chiusura Wiki**: consolidare i risultati misurati e le versioni `NVM 9.59` in `wiki/entities/` (`PVE_FW.md`, `Network_Registry.md`, `rete.json`) e archiviare questo piano (`status: archived`, `certified_for_ai: false`), poi eseguire `python3 scripts/network/validate_network.py && python3 scripts/wiki/build_wiki_context.py`.
