---
title: "Piano: Uniformazione e Hardening Wake-on-LAN (VLAN 99 OOB)"
type: plan
status: active
certified_for_ai: false
created_at: 2026-11-15
tags:
  - "#plan"
  - "#wol"
  - "#network"
  - "#vlan99"
  - "#ansible"
  - "#proxmox"
---

# Piano: Uniformazione e Hardening Wake-on-LAN (VLAN 99 OOB)

Questo piano uniforma l'intera infrastruttura Wake-on-LAN di `pve1`, `pve2`, `pve3` e `truenas` esclusivamente sulle interfacce **2.5G onboard OOB in VLAN 99 (`192.168.100.0/24`)**, eliminando le dipendenze dalle schede 10G SFP+ (eterogenee e non uniformemente capaci di WoL), introducendo la persistenza `systemd` su Proxmox, il binding L2 esplicito lato mittente e la diagnostica OOB automatica in Ansible.

---

## 🎯 Stato Attuale & Decisioni Architetturali

| Nodo | Scheda / BIOS | Interfaccia OOB VLAN 99 | Driver | Stato `ethtool` & `systemd` |
| :--- | :--- | :--- | :--- | :--- |
| **`pve1`** | Minisforum BD790i (`1.09`) | `nic0` (`192.168.100.11`) | `r8169` | `Supports Wake-on: pumbg`, `Wake-on: g`, `pve-wol-nic0.service` ✅ |
| **`pve2`** | Minisforum BD790i (`1.09`) | `nic0` (`192.168.100.21`) | `r8169` | `Supports Wake-on: pumbg`, `Wake-on: g`, `pve-wol-nic0.service` ✅ |
| **`pve3`** | GMKtec EVO-X1 (`1.04`) | `nic0` (`192.168.100.31`) | `igc` | `Supports Wake-on: pumbg`, `Wake-on: g`, `pve-wol-nic0.service` ✅ |
| **`truenas`** | ASUS TUF GAMING | `enp8s0` (`192.168.100.50`) | `r8169` | `Supports Wake-on: pumbg`, `Wake-on: g` ✅ |

- **Esclusione 10G SFP+**: `pve2` (`X710-DA2`) e `pve3` (`82599ES` OCuLink) riportano `Supports Wake-on: d`; inoltre [[nic-10g-triangle-swap-and-proxmox-lacp-bond]] prevede lo spostamento della `X710-DA4` da `pve1` a `truenas`.

---

## 🛠️ Fase 1 — Implementazione Software, Ansible e Systemd (Completata)

1. **[`scripts/network/wake_node.py`](file:///Users/olindo/prj/k8s-lab/scripts/network/wake_node.py)** ✅:
   - Lettura dinamica Single Source of Truth delle sezioni `wol` e `ports` da [`rete.json`](file:///Users/olindo/prj/k8s-lab/rete.json), rimuovendo duplicazioni hardcoded, `alt_macs`/`alt_mac` 10G e broadcast su VLAN 10/20.
   - Rilevamento automatico interfaccia locale VLAN 99 (`vlan0` su macOS via `IP_BOUND_IF = 25`, `192.168.100.x` su Linux via `SO_BINDTODEVICE`).
   - Relay SSH L2 automatico su TrueNAS (`olindo@10.10.20.50` -> bind `192.168.100.50` su `enp8s0`) per l'esecuzione da container Docker bridge privi di accesso L2 diretto alla VLAN 99 (es. `homelab-executor`).
2. **Helper condiviso [`ansible/playbooks/infrastructure/tasks/wol_wake_with_oob_diagnostic.yml`](file:///Users/olindo/prj/k8s-lab/ansible/playbooks/infrastructure/tasks/wol_wake_with_oob_diagnostic.yml) + [`_wol_retry_round.yml`](file:///Users/olindo/prj/k8s-lab/ansible/playbooks/infrastructure/tasks/_wol_retry_round.yml)** ✅:
   - Integrato simmetricamente in [`ensure_compute_on.yml`](file:///Users/olindo/prj/k8s-lab/ansible/playbooks/infrastructure/ensure_compute_on.yml) e [`ensure_storage_on.yml`](file:///Users/olindo/prj/k8s-lab/ansible/playbooks/infrastructure/ensure_storage_on.yml).
   - Esegue fino a **3 invii WoL** intervallati da polling ogni `30s` sui soli nodi ancora offline e `Gate 1.1` finale con `rescue:` che sonda l'IP OOB VLAN 99 (`192.168.100.x:22`) per distinguere nodo spento vs rete 10G/VLAN 10-20 isolata.
3. **[`ansible/playbooks/infrastructure/configure_pve_wol.yml`](file:///Users/olindo/prj/k8s-lab/ansible/playbooks/infrastructure/configure_pve_wol.yml)** ✅:
   - Distribuisce e abilita `/etc/systemd/system/pve-wol-nic0.service` su `pve1`, `pve2`, `pve3` (`ExecStart` al boot e `ExecStop` pre-shutdown con `/usr/sbin/ethtool -s nic0 wol g`), mantenendo i driver in-kernel `r8169` / `igc`.

---

## 🔌 Fase 2 — Checklist Hardware / BIOS (Da Eseguire in Presenza)

Eseguire **un nodo alla volta** (arrestando prima la VM Talos locale mentre gli altri 2 nodi mantengono il quorum Proxmox/etcd):

1. **`pve2` (prioritario), poi verifica su `pve1` e `pve3`**:
   - `ErP / EuP Ready / Deep Sleep`: **`Disabled`**
   - `Wake on LAN / Power On by PCI-E / PME`: **`Enabled`** (su BD790i verificare anche `PCIe ASPM = Disabled` se necessario)
   - `Restore AC Power Loss` (State After G3): **`Power On`** (garantisce riaccensione automatica e ri-armo PME dopo blackout AC)

### 📌 Follow-up Hardware Rimandato (Tracciato nel Piano, Non Bloccante)
- [ ] **Separazione alimentazione scheda 10G OCuLink `pve3`**: scollegare l'alimentatore della scheda 10G esterna di `pve3` dalla linea condivisa con `pve2` e spostarlo su una presa dedicata, evitando disconnessioni PCIe a caldo su `pve3` quando si toglie alimentazione a `pve2`.

---

## ✅ Fase 3 — Test Reali, Rigenerazione Immagine Executor & Chiusura

1. **Test 1 (Ciclo reale shutdown → WoL su `pve2`)**:
   - Arrestare `talos-cp-02` (`qm shutdown 2300`) e poi `pve2` (`shutdown -h now`).
   - Eseguire `ansible-playbook -i ansible/inventory.ini ansible/playbooks/infrastructure/ensure_compute_on.yml` (o `python3 scripts/network/wake_node.py pve2`) verificando che `pve2` si accenda tramite `nic0` su VLAN 99 e il cluster PVE torni `3/3 Quorate`.
2. **Rigenerazione immagine e rollout `homelab-executor` su TrueNAS**:
   - Eseguire `git push` su `main` per innescare automaticamente la GitHub Action [`.github/workflows/docker-homelab-executor.yml`](file:///Users/olindo/prj/k8s-lab/.github/workflows/docker-homelab-executor.yml) (che ricostruisce e pubblica su GHCR `ghcr.io/pindaroli/homelab-executor:1.0` con il nuovo snapshot di `scripts/` e `ansible/`).
   - A build GHCR completata, eseguire dal Mac Studio `./scripts/infrastructure/update_homelab_executor.sh` per aggiornare e riavviare il container su TrueNAS.
3. **Convergenza finale stato cluster**:
   - L'infrastruttura è attualmente in stato **`🟡 ECO`** (TrueNAS online, DNS `eco`, PVE 0/3 spenti con `nic0` armata su `Wake-on: g`). A valle del collaudo WoL, avviare in **`FULL`** tramite `./scripts/infrastructure/lab_mode_full.sh` oppure restare in **`ECO`**.

---

## 💾 Stato di Ripristino (AI Save-State)
- **Fase Attiva**: Fase 2 (Allineamento BIOS) + Fase 3 (Test WoL reale e rollout CI/CD `homelab-executor`).
- **Ultima Azione Completata**: Implementati e verificati `wake_node.py` (macOS `IP_BOUND_IF` su `vlan0` e SSH L2 relay via TrueNAS `192.168.100.50`), `configure_pve_wol.yml` (applicato su `pve1/2/3`, `Wake-on: g` verificato su `nic0`), `ensure_compute_on.yml`, `ensure_storage_on.yml` e helper `wol_wake_with_oob_diagnostic.yml`. Tutti e tre i nodi Proxmox (`pve1`, `pve2`, `pve3` incluso `lxc-ollama` `300`) sono spenti in sicurezza; `lab_mode_status.sh` conferma `🟡 STATO: ECO`.
- **Prossimo Passo Operativo**: Verifica/allineamento manuale BIOS (`ErP=Disabled`, `Wake on LAN/PCIe=Enabled`, `Restore AC Power Loss=Power On`) su `pve2` (e check `pve1`/`pve3`), test reale di risveglio WoL su VLAN 99 (`wake_node.py` / `ensure_compute_on.yml`), quindi `git push` su `main` + `./scripts/infrastructure/update_homelab_executor.sh`.
- **Blocchi/Decisioni Pendenti**: Intervento manuale BIOS a cura dell'utente; separazione alimentazione 10G `pve3` rimandata a follow-up hardware dedicato; scelta finale tra avvio `FULL` (`lab_mode_full.sh`) o permanenza in `ECO`.
