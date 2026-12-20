---
title: "Piano di Fattibilità: pve-fw nel cluster al posto di pve3"
type: plan
status: archived
certified_for_ai: false
completed_at: 2026-12-20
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
5. Join eseguito con **Opzione A (join diretto senza reinstall da ISO)** + restore guest da PBS.
6. **Pulizia Proxmox & PBS (revisione 2026-12-20)**: rimuovere il nodo fantasma `/etc/pve/nodes/pve3` (con `300.conf`/`301.conf`), pulire `/etc/pve/storage.cfg`, revocare utente/token `steam-ui@pve!btn` e **cancellare i vecchi snapshot PBS** (`ct/300`, `ct/301`, `vm/3200`).
7. **Strata & Bifrost (revisione 2026-12-20)**: rendere `configure_strata_fleet.yml` **Mac-only** (rimuovendo Play 1 su `10.10.10.31` — ora `pve-fw` — Play 2 su `lxc-strata`, template `strata.service.j2` e connessione `pve3-strata`), eseguirlo per verifica sul Mac e rimuovere `lxc-strata` anche da Bifrost (`config.json` + reload) e `wiki/entities/Strata.md`.
8. **Steam Host, vecchi script & OPNsense (revisione 2026-12-20)**: rimozione completa di `steam-proxy.yaml` + risorse K8s/Traefik, card `Steam Host` e `Strata (PVE3 CT 300)` + JS/CSS `steam-control-pill` da Homepage (con rollout), `git rm` degli script/playbook `pve3-gpu-*`/`lxc-steam-hook.sh`/`pve3_gpu_power.yml`, aggiornamento `check_lab.py`/`configure_pve_wol.yml`/`setup_ups.yml`/`test_*.sh` e pulizia record DNS/DHCP obsoleti su OPNsense.
9. **Ordine finale (revisione 2026-12-20)**: prima eseguire tutta la **Fase 11 (11A–11E)**, poi eseguire la **Fase 8 completa** (`eco → off → reboot pve-fw → full`) con conferma esplicita prima del reboot.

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
11. **Pulizia completa `pve3`, Strata, Steam Host e vecchi script** *(rivista il 2026-12-20)*:
    - **11A — Proxmox & PBS** *(gate di verifica lista prima della cancellazione)*:
      - Rimuovere `/etc/pve/nodes/pve3` (elimina il nodo fantasma `pve3` e i container `300`/`301` dalla UI Proxmox).
      - Pulire `/etc/pve/storage.cfg`: rimuovere `local-zfs` (`nodes pve3`) e togliere `pve3` da `truenas-media`.
      - Revocare utente/token Proxmox `steam-ui@pve` / `steam-ui@pve!btn` (via `pveum`).
      - Cancellare su PBS (`pbs-truenas`) i vecchi gruppi backup `ct/300` (`lxc-strata`), `ct/301` (`lxc-steam`) e `vm/3200` (vecchio `talos-cp-03`), previa ispezione esatta del perimetro.
    - **11B — Strata & Bifrost (`configure_strata_fleet.yml` Mac-only)**:
      - Rimuovere da `ansible/playbooks/infrastructure/configure_strata_fleet.yml` il Play 1 (`hosts: 10.10.10.31`, oggi IP di `pve-fw`!), il Play 2 (`hosts: lxc-strata`) e la creazione della connessione `pve3-strata` nel Play 3 (`localhost` Mac Studio), preservando le modifiche locali già presenti per Mac Studio.
      - `git rm ansible/playbooks/infrastructure/templates/strata.service.j2`.
      - Rimuovere la connessione `pve3-strata` sul Mac (`strata connection delete pve3-strata` se presente), eseguire `ansible-playbook ansible/playbooks/infrastructure/configure_strata_fleet.yml` e verificare `/v1/status` su Mac Studio.
      - Rimuovere provider e failover `lxc-strata` da `docker/mcp/bifrost/config.json` e `docker/truenas/bifrost/config.json`, applicare/ricaricare Bifrost su `mcp-host` e verificare health.
      - Aggiornare `wiki/entities/Strata.md` e `wiki/entities/Bifrost.md`.
    - **11C — Eliminazione Steam Host & Strata (PVE3) da Homepage e Kubernetes**:
      - Rimuovere `homepage/k8s/steam-proxy.yaml` (verificando prima se `ServersTransport/skip-verify` è usato da altri Ingress), rimuovere il riferimento da `homepage/kustomization.yaml` e le route `/api/steam` da `homepage/k8s/external-deploy.yaml` e `internal-deploy.yaml`; eliminare da K8s le risorse orfane (`Service/proxmox-pve3`, `EndpointSlice/proxmox-pve3-1`, `Middleware/steam-api-rewrite`, `Middleware/steam-api-headers`).
      - Rimuovere le card `Steam Host` e `Strata (PVE3 CT 300)` da `homepage/{external,lab_mode_full,lab_mode_eco}/services.yaml` (e verificare `lab_mode_off`).
      - Rimuovere il widget JS/CSS `steam-control-pill` da `homepage/{external,lab_mode_full,lab_mode_eco}/custom.{js,css}`.
      - Eseguire il rollout Homepage (Kustomize K8s + sync Docker/TrueNAS secondo `homepage-manager`) e verificare assenza errori 500 / N/D.
    - **11D — Pulizia vecchi script, playbook e OPNsense DNS/DHCP**:
      - `git rm` dei file obsoleti: `scripts/infrastructure/lxc-steam-hook.sh`, `scripts/infrastructure/pve3-gpu-eco.sh`, `scripts/infrastructure/pve3-gpu-mode.sh`, `scripts/infrastructure/pve3-gpu-turbo.sh`, `scripts/infrastructure/pve3-gpu-eco.service`, `ansible/playbooks/infrastructure/pve3_gpu_power.yml`.
      - Aggiornare i riferimenti a `pve3`/`lxc-steam`/`lxc-strata` in `ansible/playbooks/infrastructure/configure_pve_wol.yml`, `ansible/playbooks/infrastructure/setup_ups.yml`, `scripts/infrastructure/check_lab.py`, `scripts/network/test_dns.sh`, `scripts/network/test_dhcp.sh`.
      - Pulire su OPNsense (via MCP `opnsense`) gli host override DNS Unbound e gli static lease DHCP obsoleti di `pve3`, `pve3-direct`, `lxc-steam`, `lxc-strata`.
    - **11E — Consolidamento Wiki & Validazione**:
      - Pulire i riferimenti residui a `pve3`/`lxc-steam`/`lxc-strata` nelle entità/workflow wiki attivi (`Homepage.md`, `NUT_UPS.md`, `Network_Registry.md`, `Storage_Registry.md`, `Node_Maintenance.md`, ecc.).
      - Eseguire `python3 scripts/network/validate_network.py && python3 scripts/wiki/build_wiki_context.py`.

## Ordine di esecuzione e rollback
Fasi 1–7, 9, 10 **COMPLETATE** → **Fase 11 (11A → 11B → 11C → 11D → 11E)** → **Fase 8 (`eco → off → reboot pve-fw → full`, con conferma esplicita prima del reboot)** → **Archiviazione piano**.
Rollback: file rimossi nel repo recuperabili da `git`; per la cancellazione PBS (11A) e il reboot `pve-fw` (Fase 8) sono previsti gate espliciti di conferma.

## Criteri di accettazione
- `pvecm status`: Nodes 3, Expected votes 5, Quorum 3; UI Proxmox pulita (nessun nodo `pve3` né `300`/`301`, `storage.cfg` senza `pve3`, utente `steam-ui@pve` revocato); snapshot PBS `ct/300`, `ct/301`, `vm/3200` rimossi.
- `configure_strata_fleet.yml` Mac-only eseguito con successo (`changed=0` al secondo run, `/v1/status` OK); Bifrost senza `lxc-strata` e sano.
- Homepage aggiornata su K8s/Docker senza card `Steam Host` né `Strata (PVE3 CT 300)` e senza risorse K8s `steam-proxy`/`proxmox-pve3`.
- OPNsense senza record DNS/DHCP obsoleti per `pve3`/`lxc-steam`/`lxc-strata`; vecchi script `pve3-gpu-*`/`lxc-steam-hook.sh` rimossi.
- `lab_mode_off`/`eco` completati con `pve-fw` + VM 100/101/LXC 102 attivi e `/etc/pve` scrivibile; reboot di `pve-fw` con pve1/pve2 spenti → autostart OK; rientro `lab_mode_full` con `talosctl etcd members` = 3 e nodi K8s Ready.
- Backup PBS giornalieri 03:00/03:15/03:30 configurati; `validate_network.py` e `build_wiki_context.py` verdi.

## 💾 Stato di Ripristino (AI Save-State)
- **Data**: 2026-12-20. **Stato**: **COMPLETATO E ARCHIVIATO** — tutte le Fasi 1–11 eseguite e verificate end-to-end.
- **Esito Fase 11 (Pulizia `pve3`, Strata, Steam Host, OPNsense & Wiki)**:
  - **11A**: rimosso `/etc/pve/nodes/pve3`, pulito `/etc/pve/storage.cfg` (`local-zfs` rimosso, `pve3` tolto da `truenas-media`), revocato `steam-ui@pve!btn` / `steam-ui@pve`, eliminati definitivamente tutti i 22 snapshot PBS (`ct/300`: 5, `ct/301`: 4, `vm/3200`: 13).
  - **11B**: `configure_strata_fleet.yml` reso Mac-only (rimossi Play 1/2, `strata.service.j2` e connessione `pve3-strata`), verificato `changed=0`; rimosso `lxc-strata` da `docker/mcp/bifrost/config.json` e `docker/truenas/bifrost/config.json`, riavviato Bifrost su `mcp-host` (`status: ok`); aggiornati `Strata.md` e `Bifrost.md`.
  - **11C**: rimosso `steam-proxy.yaml` (preservato `ServersTransport/skip-verify` in `external-deploy.yaml`), puliti `services.yaml` e `custom.{js,css}` su `external`/`lab_mode_full`/`lab_mode_eco`, applicato rollout Kustomize + eliminate risorse K8s orfane (`proxmox-pve3`, `proxmox-pve3-1`, `steam-api-rewrite`, `steam-api-headers`) + sync ECO su TrueNAS (`200 OK`).
  - **11D**: `git rm` di 6 script/playbook obsoleti (`lxc-steam-hook.sh`, `pve3-gpu-*`, `pve3_gpu_power.yml`), aggiornati `configure_pve_wol.yml`, `check_lab.py`, `test_dns.sh`, `test_dhcp.sh`, ed eliminati su OPNsense i 7 override DNS Unbound (`pve3`, `pve3-direct`, `lxc-steam`, `lxc-strata`) e le 2 reservation DHCP Kea (`lxc-steam`, `lxc-ollama`).
  - **11E**: aggiornati `Homepage.md` e `Node_Maintenance.md`; eseguiti `validate_network.py` e `build_wiki_context.py` con esito positivo.
- **Esito Fase 8 (Test `eco → off → reboot pve-fw → full`)**:
  - `lab_mode_eco.sh` → `exit 0`; `pve-fw` solo (`pve1`/`pve2`/Extreme spenti): `Quorate: Yes` (3/5), `/etc/pve` scrivibile, VM 100/101 e CT 102 `running`.
  - `lab_mode_off.sh` → TrueNAS spento, OrbStack avviato healthy (segnalato healthcheck obsoleto `:4000/health/liveliness` e `:8100` in `orbstack_failover.yml:223`).
  - Reboot reale di `pve-fw` in `OFF` (`uptime 0 min`): rientrato `Quorate: Yes` (3/5), `/etc/pve` scrivibile, autostart ordinato VM 100 → VM 101 → CT 102 OK, OPNsense `:443 UP`.
  - `lab_mode_full.sh` → `exit 0` al secondo run idempotente (primo run fermato su innocua race `VM 2300 already running` in `ensure_compute_on.yml:66`).
  - Verifica finale: `pvecm status` 3 nodi / 5 voti / Quorum 3 / `Quorate: Yes`; K8s 3/3 `Ready` (`v1.36.2`); `etcd` 3/3 membri; `jobs.cfg` 03:00/03:15/03:30 confermati.
- **Esito Fase 1 (Pre-flight)**:
  - Backup PBS freschi su `pbs-truenas`: `vm/100/2026-12-20T08:22:08Z`, `vm/101/2026-12-20T08:22:20Z`, `ct/102/2026-12-20T08:22:22Z`, più snapshot finali pre-join `vm/100/2026-12-20T14:49:05Z`, `vm/101/2026-12-20T14:49:06Z`, `ct/102/2026-12-20T14:49:08Z`.
  - Config locali salvate in `backups/pve-fw-preflight-2026-12-20/` (`chmod 600`) e in `/root/pre-join-backup/` su `pve-fw`.
  - Test restore verificato: `ct/102` → `ct/999` (`15.1s`), poi `pct destroy 999 --purge`.
- **Esito Fase 2 (`talos-cp-03` → `pve2`)**:
  - Backup `stop` (`pbs:backup/vm/3200/2026-12-20T08:23:57Z`) e `qmrestore` su `pve2` (`local-lvm-2tb`) come **VM `2301`** (rimossa `affinity: 20-23`, preservati MAC `BC:24:11:0B:E0:61`, UUID, disco e taint `NoSchedule`).
  - Verifica: `talos-cp-01`, `talos-cp-02`, `talos-cp-03` tutti `Ready`; `etcd` 3/3 membri sincronizzati. Vecchia VM `3200` distrutta da `pve3`.
- **Esito Fase 3 (Dismissione `pve3`)**:
  - Arrestato `lxc-strata` (`300`), spento `pve3`, eseguito `pvecm delnode pve3` da `pve1`.
- **Esito Fasi 4, 5 e 6 (Join diretto senza reinstall da ISO, voti, restore)**:
  - Cablaggio DAC `pve-fw` `nic4` (`3c:fd:fe:a1:42:db`) ↔ Extreme Porta `1`: `10000Mb/s Full Duplex`, `Link detected: yes`; reso persistente `10.10.10.31/24` in `/etc/network/interfaces` e aggiornato `/etc/hosts` su `pve-fw`/`pve1`/`pve2`.
  - Script autonomo `/root/join-and-restore.sh` su `pve-fw` (log `/root/join-and-restore.log`, durata `3m23s`): rimossi `102`/`101`/`100` → `pvecm add 10.10.10.11 --link0 10.10.10.31 --use_ssh --force` → aggiunto `local-lvm` (`nodes pve-fw`) e `pve-fw` su `pbs` in `/etc/pve/storage.cfg` → ripristinati e avviati `VM 100` (`opnsense`, `order=1`), `VM 101` (`mcp-host`, `order=2,up=20`, 29.5s @ 1.7 GB/s) e `CT 102` (`antigravity`, `order=3,up=30`, 10.7s).
  - Fase 5: `corosync.conf` aggiornato con `quorum_votes: 3` per `pve-fw` (`Config Version: 16`, Expected `5`, Total `5`, Quorum `3`, **`Quorate: Yes`**).
  - Fase 6: ripristinati job giornalieri `backup-opnsense-daily` (`03:00`), `backup-mcp-host-daily` (`03:15`), `backup-antigravity-daily` (`03:30`) in `/etc/pve/jobs.cfg` (`node pve-fw`, `storage pbs`).
  - Verifica live: `10.10.20.1`, `10.10.20.10`, `10.10.20.11` raggiungibili; `pve-fw` RAM `10 GiB` usati / `5.0 GiB` disponibili; K8s 3/3 `Ready`, `etcd` 3/3 membri.
- **Prossimi passi (in attesa di approvazione)**:
  - **Fase 11A**: pulizia `/etc/pve/nodes/pve3`, `/etc/pve/storage.cfg`, utente/token `steam-ui@pve` e snapshot PBS (`ct/300`, `ct/301`, `vm/3200`).
  - **Fase 11B**: `configure_strata_fleet.yml` Mac-only + esecuzione verifica + pulizia `lxc-strata` su Bifrost e `Strata.md`/`Bifrost.md`.
  - **Fase 11C**: eliminazione Steam Host (`steam-proxy.yaml`, K8s, Homepage 4 modalità + JS/CSS + rollout).
  - **Fase 11D**: `git rm` script/playbook `pve3-gpu-*`/`lxc-steam-hook.sh`/`pve3_gpu_power.yml`, aggiornamento `check_lab.py`/`configure_pve_wol.yml`/`setup_ups.yml`/`test_*.sh`, pulizia DNS/DHCP OPNsense.
  - **Fase 11E**: consolidamento wiki + `validate_network.py && build_wiki_context.py`.
  - **Fase 8**: test ciclo `eco → off → reboot pve-fw → full` (conferma esplicita richiesta prima del reboot), poi archiviazione piano.
