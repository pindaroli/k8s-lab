---
title: "Piano di Fattibilità: pve-fw nel cluster al posto di pve3"
type: plan
status: active
certified_for_ai: true
created_at: 2026-12-19
tags:
  - "#plan"
  - "#proxmox"
  - "#pve-fw"
  - "#corosync"
  - "#talos"
---

# Piano di Fattibilità: `pve-fw` nel cluster `HomeLab` al posto di `pve3`

## Decisioni (da `/grill-me`)
1. Un'unica UI per 3 nodi: cluster Proxmox vero (`pve1`, `pve2`, `pve-fw`), **niente Ceph**.
2. `pve3` viene **dismesso**; `lxc-strata` e `lxc-steam` (GPU Strix) vengono **abbandonati**.
3. Continuità in `lab_mode_eco`/`lab_mode_off`: `pve-fw` con **`quorum_votes=3`** (totale 5, maggioranza 3).
4. `talos-cp-03` migra su **`pve2`** (coabita con `cp-02`). RAM di `pve-fw` NON upgradabile (16 GB).
5. Reinstall di `pve-fw` accettato; durante il downtime Internet via hotspot del Mac.

## Fattibilità: esito
**FATTIBILE** con questi vincoli:

| Tema | Valutazione |
| :--- | :--- |
| Quorum in eco/off | OK: `pve-fw` da solo ha 3/5 voti → quorate, autostart VM 100/101 e `/etc/pve` scrivibile |
| Contropartita | Se `pve-fw` è giù, `pve1`+`pve2` (2/5) perdono quorum. Accettabile: senza OPNsense la rete è comunque morta. Fallback: `pvecm expected 2` |
| RAM `pve-fw` | VM100 6G + VM101 5G + LXC102 4G = 15G su 15,7G: **nessun carico aggiuntivo** (cp-03 escluso) |
| etcd | `cp-02` e `cp-03` sullo stesso host `pve2`: il guasto di `pve2` rompe il quorum etcd (2/3). Rischio accettato |
| Join | Proxmox richiede nodo senza guest → reinstall + restore da PBS |
| Corosync ring | Link dedicato su **`nic4`** (X710 Port 4, oggi spenta) → **Extreme Port 1** (ex pve3, già ACCESS VLAN 10, DAC riutilizzato: nessuna modifica allo switch). IP statico `10.10.10.31/24` (IP management dismesso di pve3) direttamente su `nic4` (NO bridge, NO dipendenza da OPNsense), stesso L2 di pve1/pve2 (Port 2/3). `vmbr0`/`vmbr1` invariati |

## Fasi
1. **Pre-flight**: `vzdump` di VM 100, 101 e LXC 102 su `pbs-truenas`; export `config.xml` OPNsense; salvataggio `/etc/network/interfaces`, `/etc/pve/storage.cfg`, token PBS `root@pam!pve-fw`; verifica restore di prova.
2. **Talos `cp-03` → `pve2`**: nuova VM Talos su `pve2` (2 vCPU/4 GB, taint `NoSchedule` mantenuto), `etcd member remove` + join del nuovo membro, rimozione VM 3200 da `pve3`; aggiornare `controlplane-cp-03.yaml` e il VIP. Verificare `talosctl etcd members` (3 membri).
3. **Dismissione `pve3`**: `pvecm delnode pve3`, aggiornamento `rete.json`/`storage.json`/wiki.
4. **Cablaggio ring corosync** (prima del reinstall): Dopo la dismissione di `pve3` (fase 3), spostare il DAC da X520 pve3 a `nic4` su Extreme Port 1 (già VLAN 10, nessun playbook). **Reinstall `pve-fw`** (finestra con hotspot Mac): PVE 9.x, stesso hostname/IP OOB, `vmbr0`/`vmbr1` (nic1-nic3, `bridge-vids` invariati), `nic4` con IP `10.10.10.31/24`, poi `pvecm add <pve1> --link0 <IP nic4>`.
5. **Voti**: in `corosync.conf` `quorum_votes: 3` per `pve-fw` (incrementare `config_version`), verificare `pvecm status`: Expected 5, Quorum 3.
6. **Restore** VM 100 (`startup order=1`), VM 101 (`order=2,up=20`), LXC 102 da PBS; ripristino job backup giornalieri (03:00, 03:15) e storage `pbs-truenas`.
7. **Script `lab_mode_*`**: rimuovere `pve3` da `ensure_compute_on/off` (WoL, shutdown ACPI, VM `3200`); `pve-fw` escluso da qualsiasi shutdown; aggiornare `cp-03` (ora su `pve2`).
8. **Test**: `lab_mode_full` → `lab_mode_eco` → `lab_mode_off` → reboot di `pve-fw` con `pve1`/`pve2` spenti (deve restare quorate e avviare 100/101) → `lab_mode_full`.
9. **Documentazione**: `PVE_FW.md`, `Talos_Cluster.md`, `Power_Sequence.md`, `rete.json`, poi `python3 scripts/network/validate_network.py && python3 scripts/wiki/build_wiki_context.py`.

## Rischi e punti aperti
- Downtime totale rete/Internet durante la fase 4: avere pronto hotspot, ISO USB e backup offline di `config.xml`.
- RAM `pve-fw` al limite (3 GB disponibili): monitorare; swap 8 GB presente.
- Da verificare: lo switch Extreme spento in eco non deve interferire col ring0 (pve1/pve2 spenti comunque).
- Eolo WAN: VLAN 100 solo su `nic1` (Horaco P9) → reinstall deve preservare esattamente la config dei bridge.
- Ollama è un residuo di vecchia configurazione (decisione utente): **eliminare ogni riferimento** (fase 10).

10. **Pulizia Ollama** — **COMPLETATA (2026-12-19)**: `git rm` di tutti i file con "ollama" nel nome (entity, 8 piani, incidente, ~35 report), rimozione delle righe residue in 38 file `.md`, rigenerazione `wiki_context.md` e indice llmwiki. Resta solo `scripts/ragflow/ingestion-report.html` (report generato). Recuperabile da git.
11. **Pulizia `pve3`/Strata**: dopo la dismissione rimuovere in `rete.json`, `Talos_Cluster.md`, `Strata.md`, `Power_Sequence.md`, `todo.md` e negli script (`ensure_compute_*`, `lab_mode_*`, Homepage) ogni riferimento a `pve3`, `lxc-strata`, `lxc-steam` (LXC 300/301), VM `3200` e relative regole WoL/GPU.

## Ordine di esecuzione e rollback
Fasi 1 → 2 → 3 → 4 → 5 → 6 → 7 → 8 → 9 → 11. Rollback fino alla fase 3: `pve3` resta recuperabile finché non viene spento. Dalla fase 4 il rollback è il restore da PBS su `pve-fw` stand-alone (config.xml OPNsense come ultima risorsa). Le fasi 4 e 5 richiedono conferma esplicita (reinstall = azione ad alto rischio).

## Criteri di accettazione
- `pvecm status`: Nodes 3, Expected votes 5, Quorum 3; `pve-fw` quorate da solo.
- `lab_mode_off`/`eco` completati con `pve-fw` + VM 100/101/LXC 102 attivi e `/etc/pve` scrivibile; reboot di `pve-fw` con pve1/pve2 spenti → autostart OK.
- `talosctl etcd members` = 3 (`cp-01`, `cp-02`, `cp-03` su `pve2`), nodi K8s Ready.
- Backup PBS giornalieri 03:00/03:15 eseguiti; `validate_network.py` e `build_wiki_context.py` verdi.

## 💾 Stato di Ripristino (AI Save-State)
- **Data**: 2026-12-19. **Stato**: piano approvato, nessuna fase infrastrutturale ancora eseguita (solo fase 10 pulizia Ollama completata, non committata).
- **Prossimo passo**: Fase 1 (backup PBS VM 100/101 + LXC 102, export `config.xml`, restore di prova).
- **Decisioni vincolanti**: cluster `pve1`/`pve2`/`pve-fw`; `pve-fw` `quorum_votes=3` (totale 5); `cp-03` su `pve2` (rischio etcd accettato); `pve3` dismesso con strata/steam; ring corosync su `nic4` → Extreme Port 1, IP `10.10.10.31/24`; RAM `pve-fw` fissa a 16 GB; downtime accettato con hotspot Mac; Ollama eliminato ovunque.
- **Gate**: fasi 4-5 solo con conferma esplicita utente. Task list sincronizzata in `todo.md`.
- **Non fatto**: commit git (pulizia Ollama + piano + todo restano da committare).
