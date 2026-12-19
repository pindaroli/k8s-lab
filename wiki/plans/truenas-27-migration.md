---
title: "Piano di Migrazione TrueNAS SCALE: 25.10.7 → 27.0.0"
type: plan
status: archived
certified_for_ai: false
created_at: 2026-12-12
tags:
  - "#plan"
  - "#storage"
  - "#truenas"
  - "#upgrade"
---

# Piano di Migrazione TrueNAS SCALE: 25.10.7 → 27.0.0

> [!NOTE]
> **Strategia concordata**:
> - **Upgrade ufficiale diretto**: `25.10.7 → 27.0.0` via Web UI (TrueNAS ha abbandonato il versioning `YY.MM` per la numerazione annuale: non esistono train `26.x` intermedi).
> - **Isolamento idempotente**: uso di `scripts/infrastructure/lab_mode_eco.sh` prima dell'upgrade (spegne K8s Talos, PVE1/2/3 e Switch Extreme lasciando accesi `pve-fw`/OPNsense e TrueNAS) e `scripts/infrastructure/lab_mode_full.sh` al termine.
> - **Semplicità massima (No Failover OrbStack)**: fermo pulito dei 2 stack Docker Compose su TrueNAS (`/mnt/stripe/truenas-docker` e `/mnt/stripe/truenas-docker/mcp`) e della VM PBS per ~20–30 minuti, senza cambi DNS né sync bidirezionali con il Mac Studio.
> - **Protezione & Rollback garantito**: backup configurazione + `pwenc_secret` sul Mac, snapshot ZFS preventivi (`oliraid/pbs-os` e `stripe/truenas-docker`), Boot Environment `25.10.7` integro e **ZFS Feature Flags NON aggiornati** per almeno 1–2 settimane.

---

## 🚨 Breaking Changes di TrueNAS 27.0.0 (Rilasciato 8 Dicembre 2026)

1. **Rimozione definitiva della Legacy REST API (`/api/v2.0`)**:
   - Tutte le integrazioni legacy basate su REST smettono di funzionare; restano attive solo le API JSON-RPC 2.0 / WebSocket.
   - **Impatto in `k8s-lab`**: verificare post-upgrade il funzionamento di `truenas-master-mcp` (già parzialmente impattato su alcuni endpoint) ed eventuali script custom.
2. **Legacy Virtual Machines (Incus/Instances) non migrate automaticamente**:
   - Le VM create nel vecchio pannello *Instances* (Incus) non vengono migrate automaticamente; i relativi Zvol non vengono toccati, ma configurazione/UEFI vanno ricreati se affetti.
   - **Mitigazione per la VM PBS (`10.10.10.100`)**: annotare/verificare i parametri prima dell'upgrade (`oliraid/pbs-os`, `oliraid/pbs-store-vol`, `vlan10`, 4 vCPU Host Passthrough, 6–8 GB RAM) ed eseguire uno snapshot ZFS preventivo di `oliraid/pbs-os`.
3. **Two-Factor Authentication (2FA) Interval Changes**:
   - Verificare prima dell'upgrade se il 2FA è abilitato sull'utente admin della Web UI di TrueNAS per evitare lockout al primo login post-upgrade.
4. **Componenti core aggiornati**: Linux Kernel **6.18**, OpenZFS **2.4**, Samba **4.24**.

---

## 📋 Fase 1: Pre-Flight Check, Backup Preventivo & Snapshot ZFS

1. **Verifica salute dei pool ZFS (`boot-pool`, `oliraid`, `stripe`)**
   - Collegarsi via SSH a TrueNAS (`10.10.20.50`) e verificare che non ci siano errori, `scrub` o `resilver` attivi:

   ```bash
   ssh truenas "zpool status -x"
   ```

   - **Verifica attesa**: `all pools are healthy`.

2. **Verifica spazio sul `boot-pool` e stato Boot Environments**
   - Controllare che il `boot-pool` abbia almeno 5–10 GB liberi per ospitare il nuovo Boot Environment `27.0.0`:

   ```bash
   ssh truenas "zpool list boot-pool"
   ```

   - Se necessario, rimuovere vecchi BE obsoleti da Web UI (**System → Boot**), **mantenendo sempre attivo e integro `25.10.7`**.

3. **Verifica 2FA e versione manutenzione `25.10.x`**
   - In Web UI (**System → Update**), verificare che `25.10.7` sia l'ultima maintenance release della serie `25.10` prima del salto a `27.0.0`.
   - Verificare in **Credentials → Two-Factor Authentication** se 2FA è attivo (se sì, valutare la disattivazione temporanea durante l'upgrade o verificare il token prima di procedere).

4. **Backup Configurazione + `pwenc_secret` sul Mac**
   - In Web UI: **System → General Settings → Manage Configuration → Download File**.
   - Spuntare **"Export Password Secret Seed"** (`pwenc_secret`).
   - Salvare l'archivio `.tar` sul Mac Studio (es. `~/Downloads/truenas-25.10.7-backup.tar`).
   - *(Se presenti dataset con cifratura ZFS nativa)*: **Datasets → ZFS Encryption → Export All Keys** e salvare il file JSON sul Mac.

5. **Snapshot ZFS preventivi (VM PBS & Docker Compose)**
   - Creare uno snapshot ZFS atomico prima di iniziare:

   ```bash
   ssh truenas "sudo zfs snapshot oliraid/pbs-os@pre-upgrade-27.0.0"
   ```

   ```bash
   ssh truenas "sudo zfs snapshot stripe/truenas-docker@pre-upgrade-27.0.0"
   ```

   - **Verifica**:

   ```bash
   ssh truenas "zfs list -t snapshot | grep pre-upgrade-27.0.0"
   ```

---

## 📋 Fase 2: Isolamento Infrastruttura & Spegnimento Ordinato

1. **Passaggio dell'Homelab in modalità ECO (`lab_mode_eco.sh`)**
   - Eseguire lo script canonico dal Mac Studio (mentre TrueNAS e i suoi MCP sono ancora attivi): spegne ordinatamente **Talos K8s**, **PVE1/PVE2/PVE3** (eliminando mount NFS attivi e client NUT) e **Switch Extreme**, lasciando operativi `pve-fw`/OPNsense H24 e TrueNAS in failover su `pve-fw nic3`.

   ```bash
   ./scripts/infrastructure/lab_mode_eco.sh
   ```

   - **Verifica**: confermare la notifica di successo di `lab_mode_eco` e che TrueNAS risponda su `10.10.20.50`.

2. **Smontaggio eventuali share SMB/NFS/Time Machine sul Mac Studio**
   - Espellere dal Finder eventuali volumi montati da TrueNAS (`10.10.20.50`) per evitare freeze del Finder durante il riavvio del NAS.

3. **Arresto dei 2 stack Docker Compose su TrueNAS**
   - Fermare ordinatamente sia lo stack principale (Servarr, Garage S3, Scrutiny, Hermes/LiteLLM, Dozzle, Homepage) sia la flotta MCP:

   ```bash
   ssh truenas "cd /mnt/stripe/truenas-docker && docker compose down"
   ```

   ```bash
   ssh truenas "cd /mnt/stripe/truenas-docker/mcp && docker compose down"
   ```

   - **Verifica**: deve restituire zero container in esecuzione:

   ```bash
   ssh truenas "docker ps"
   ```

4. **Arresto ordinato della VM PBS (`10.10.10.100`)**
   - Da Web UI TrueNAS (**Virtualization**), eseguire lo **Shutdown** della VM `pbs`.
   - Annotare/verificare i parametri della VM (`oliraid/pbs-os`, `oliraid/pbs-store-vol`, NIC su `vlan10`, 4 vCPU Host Passthrough, 6–8 GB RAM).
   - **Verifica**: attendere che lo stato della VM risulti `STOPPED`.

---

## 📋 Fase 3: Upgrade Diretto TrueNAS `25.10.7 → 27.0.0`

1. **Avvio Upgrade via Web UI**
   - Accedere alla Web UI di TrueNAS (`https://10.10.20.50` o OOB `https://192.168.100.50`).
   - Andare in **System → Update**.
   - Selezionare il train **TrueNAS 27.0** (versione `27.0.0`).
   - Cliccare **Download Updates** → **Apply Pending Updates** (confermando la creazione del nuovo Boot Environment e il riavvio automatico).
   - *(Non usare mai `apt` da CLI).*

2. **Attesa riavvio e prima verifica**
   - Attendere il reboot completo di TrueNAS (circa 5–10 minuti).
   - Accedere alla Web UI e verificare in Dashboard che la versione riportata sia **27.0.0**.

---

## 📋 Fase 4: Checklist Critica Post-Upgrade (Prima di Riavviare i Servizi)

Eseguire **tutte** le seguenti verifiche prima di riavviare Docker, PBS e il resto del lab:

1. **Salute pool ZFS (e DIVIETO di upgrade Feature Flags)**

   ```bash
   ssh truenas "zpool status -x"
   ```

   > [!CAUTION]
   > **NON cliccare "Upgrade Pool" / NON aggiornare i ZFS Feature Flags** su `oliraid`, `stripe` o `boot-pool`. L'operazione è irreversibile e impedirebbe il rollback al Boot Environment `25.10.7`. Attendere almeno 1–2 settimane di esercizio stabile su `27.0.0`.

2. **Verifica Tunable `zfs_arc_max = 24 GiB` (`25769803776` bytes)**
   - Critico perché TrueNAS ha 48 GB RAM senza swap; se resettato, i container Docker e PBS rischiano l'OOM killer:

   ```bash
   ssh truenas "cat /sys/module/zfs/parameters/zfs_arc_max"
   ```

   - **Verifica attesa**: `25769803776`. (Se diverso, ripristinarlo via **System → Advanced Settings → Sysctl / Init** o `midclt`).

3. **Verifica Rete (`bond0` FAILOVER, `vlan10` per PBS, `enp8s0` OOB)**

   ```bash
   ssh truenas "ip -br addr show bond0 vlan10 enp8s0"
   ```

   - **Verifica attesa**: `bond0` su `10.10.20.50/24`, `vlan10` presente (UP senza IP host), `enp8s0` su `192.168.100.50/24`.

4. **Verifica Servizio NUT UPS Master (`10.10.20.50:3493`)**
   - Controllare che il driver USB `nutdrv_qx` (UPS Tecnoware `0665:5161`) sia attivo e risponda prima di riaccendere PVE1/2/3:

   ```bash
   ssh truenas "upsc ups@localhost battery.charge ups.status"
   ```

5. **Verifica Share NFS e SMB**
   - In Web UI (**Shares**), verificare che tutti gli export NFS (per Talos K8s) e share SMB siano `RUNNING` e configurati correttamente.

---

## 📋 Fase 5: Riaccensione Ordinata dell'Infrastruttura

1. **Verifica e Avvio della VM PBS (`10.10.10.100`)**
   - In Web UI (**Virtualization**), verificare che la VM `pbs` sia presente e intatta; avviarla.
   - *(Se non migrata automaticamente, ricreare la VM riattaccando gli Zvol esistenti `oliraid/pbs-os` e `oliraid/pbs-store-vol` su `vlan10`)*.
   - **Verifica**: raggiungere `https://10.10.10.100:8007` o pingare `10.10.10.100`.

2. **Riavvio dei 2 stack Docker Compose su TrueNAS**
   - Riavviare prima lo stack principale e poi la flotta MCP (così gli MCP tornano disponibili prima di `lab_mode_full.sh`):

   ```bash
   ssh truenas "cd /mnt/stripe/truenas-docker && docker compose up -d"
   ```

   ```bash
   ssh truenas "cd /mnt/stripe/truenas-docker/mcp && docker compose up -d"
   ```

   - **Verifica**: controllare che tutti i container siano `Up` / `healthy` (in particolare Garage S3, Scrutiny, Hermes/LiteLLM, Servarr, MCP):

   ```bash
   ssh truenas "docker ps --format 'table {{.Names}}\t{{.Status}}'"
   ```

3. **Verifica `truenas-master-mcp` (post-rimozione REST API)**
   - Testare da Antigravity una chiamata read-only a `truenas-master-mcp` (es. `get_system_info` / `list_pools`) per verificare eventuali incompatibilità residue con TrueNAS 27.0.0 e pianificarne l'aggiornamento se necessario.

4. **Riaccensione completa dell'Homelab (`lab_mode_full.sh`)**
   - Lanciare lo script idempotente dal Mac Studio per riaccendere Switch Extreme, PVE1/2/3 e cluster Talos K8s:

   ```bash
   ./scripts/infrastructure/lab_mode_full.sh
   ```

   - **Verifica**: controllare che tutti i nodi Talos siano `Ready` e che i pod con PVC NFS su TrueNAS siano `Running`:

   ```bash
   kubectl get nodes
   ```

5. **Pulizia post-stabilizzazione (dopo 1–2 settimane)**
   - Solo dopo 1–2 settimane senza anomalie:
     - Valutare l'eliminazione degli snapshot `@pre-upgrade-27.0.0`.
     - Valutare l'upgrade dei ZFS Feature Flags sui pool dati.
     - Aggiornare la versione OS in `wiki/entities/TrueNAS.md`.

---

## ↩️ Piano di Rollback (in caso di problemi bloccanti)

Se TrueNAS `27.0.0` presentasse problemi bloccanti:
1. Riavviare TrueNAS (con monitor/tastiera o console KVM locale).
2. Nel menu **GRUB** all'avvio, selezionare il Boot Environment **`25.10.7`**.
3. TrueNAS tornerà esattamente allo stato precedente, montando senza problemi `oliraid` e `stripe` (grazie al mancato upgrade dei ZFS Feature Flags).
4. In Web UI (**System → Boot**), reimpostare `25.10.7` come Boot Environment attivo di default.

---

## 💾 Stato di Ripristino (AI Save-State)
- **Fase Attiva**: Pianificazione rivista e approvata (Pronto per Fase 1: Pre-Flight Check, Backup Preventivo & Snapshot ZFS)
- **Ultima Azione Completata**: Revisione completa del piano con percorso diretto `25.10.7 → 27.0.0`, breaking changes ufficiali 27.0.0, integrazione `lab_mode_eco.sh`/`lab_mode_full.sh`, snapshot ZFS preventivi e checklist post-upgrade completa (`zfs_arc_max`, NUT, `bond0`/`vlan10`/OOB, VM PBS, `truenas-master-mcp`)
- **Prossimo Passo Operativo**: Eseguire la Fase 1 (`zpool status -x`, controllo `boot-pool` e 2FA, download backup config + `pwenc_secret` sul Mac, snapshot `@pre-upgrade-27.0.0`)
- **Blocchi/Decisioni Pendenti**: Attesa autorizzazione esplicita dell'utente per avviare la Fase 1
