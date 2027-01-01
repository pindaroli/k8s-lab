---
title: "INC-2026-12-22: Reset Hardware Ricorrenti su TrueNAS (AMD Data Fabric Sync Flood 0x08000800)"
type: incident
status: active
certified_for_ai: true
date: 2026-12-22
severity: P1
resolved: false
tags:
  - "#incident"
  - "#truenas"
  - "#hardware"
  - "#ecc"
  - "#ram"
  - "#amd"
  - "#smb"
---

# INC-2026-12-22: Reset Hardware Ricorrenti su TrueNAS (AMD Data Fabric Sync Flood `0x08000800`)

## Descrizione dell'Incidente
Alle ore **07:18 CET del 2026-12-22**, il Mac Studio (`10.10.20.100`) ha perso simultaneamente la connessione a tutti i 4 volumi SMB montati da TrueNAS (`arrdata-1`, `backup`, `olindo`, `time-machine`).

La verifica diagnostica ha escluso cause lato client macOS (nessun evento Sleep/Wake dal boot delle `04:57`) e ha evidenziato un **reset hardware improvviso** di [[TrueNAS]] (`10.10.20.50`):
- Il boot precedente (`boot -1`) si è interrotto bruscamente alle **07:11:46 CET** senza alcuna sequenza di shutdown in `systemd`.
- Il sistema è ripartito alle **07:17:43 CET** (`middlewared` attivo alle `07:18:03`, `smbd` tornato attivo alle `07:18:55`).
- Nonostante l'immediato ripristino dei servizi e la salute integra di tutti i pool ZFS, l'analisi dello storico `journalctl` ha rivelato un **grave problema cronico di stabilità hardware**.

---

## Evidenze Raccolte

### Messaggio Kernel (Boot Corrente)
```text
Dec 22 07:17:43 truenas kernel: x86/amd: Previous system reset reason [0x08000800]: an uncorrected error caused a data fabric sync flood event
```

### Statistica Storica dei Riavvii (da installazione `27.0.0`: 2026-12-12 05:49 → 2026-12-22 17:19)
Analizzando `journalctl --list-boots` (**39 boot** con `Previous system reset reason` ispezionati da `boot 0` a `boot -38`):

| Causa Reset | Conteggio | Percentuale |
| :--- | ---: | ---: |
| `0x08000800` — Data Fabric Sync Flood (uncorrected error) | **33** | **84.6%** |
| `0x00200800` — Transizione ACPI pulita | 5 | 12.8% |
| `0x00080800` — Reset software (`0xCF9`, primo boot di `27.0.0`) | 1 | 2.6% |
| **Totale** | **39** | **100%** |

> [!IMPORTANT] Correlazione con l'upgrade a TrueNAS `27.0.0` (`EARLY_ADOPTER`)
> - `boot-pool/ROOT/25.10.8` creato il `2026-12-12 05:38 CET`
> - `boot-pool/ROOT/27.0.0` creato il `2026-12-12 05:47 CET` (kernel `6.18.65-production+truenas`, train `TrueNAS-27` / `EARLY_ADOPTER`)
> - `boot -38` (`2026-12-12 05:49:07 CET`): primo avvio di `27.0.0` (reset software `0x00080800`)
> - `boot -37` (`2026-12-12 07:26:50 CET`): **primo sync flood `0x08000800` registrato**, meno di 2 ore dopo l'upgrade.
> - **Rollback ancora sicuro:** i pool `oliraid` e `stripe` hanno alert `PoolUpgraded` pendenti (non ancora aggiornati ai nuovi feature flags ZFS di `27.0.0`).
> - **Update applicato (`2026-12-22 17:37 CET`):** TrueNAS aggiornato a **`27.0.1`** (kernel `6.18.67-production+truenas`). Boot `0` avviato alle `17:37:13 CET` con reset software pulito `[0x00080800]`, pool `all pools are healthy`, servizi `smbd`/`nfs-server`/`middlewared`/`docker` tutti `active`. In attesa di verifica stabilità (24–48 ore / 7 giorni).

### Ultimi 13 Boot (Dettaglio Temporale)
| IDX | Boot Start (CET) | Last Entry (CET) | Reset Reason Precedente |
| :--- | :--- | :--- | :--- |
| `0` | `2026-12-22 17:19:56` | *(in corso)* | **`0x08000800` sync flood** |
| `-1` | `2026-12-22 07:17:43` | `2026-12-22 17:17:01` | **`0x08000800` sync flood** |
| `-2` | `2026-12-22 05:06:18` | `2026-12-22 07:11:46` | `0x00200800` ACPI |
| `-3` | `2026-12-21 16:32:21` | `2026-12-21 20:41:15` | `0x00200800` ACPI |
| `-4` | `2026-12-21 10:03:53` | `2026-12-21 16:16:23` | **`0x08000800` sync flood** |
| `-5` | `2026-12-21 07:18:06` | `2026-12-21 10:02:17` | **`0x08000800` sync flood** |
| `-6` | `2026-12-21 01:52:55` | `2026-12-21 07:16:55` | **`0x08000800` sync flood** |
| `-7` | `2026-12-20 19:09:42` | `2026-12-21 01:50:02` | `0x00200800` ACPI |
| `-8` | `2026-12-20 12:16:10` | `2026-12-20 19:05:46` | **`0x08000800` sync flood** |
| `-9` | `2026-12-20 12:04:28` | `2026-12-20 12:11:21` | **`0x08000800` sync flood** |
| `-10` | `2026-12-20 11:49:20` | `2026-12-20 12:01:49` | **`0x08000800` sync flood** |
| `-11` | `2026-12-20 11:05:08` | `2026-12-20 11:47:35` | **`0x08000800` sync flood** |
| `-12` | `2026-12-20 10:12:09` | `2026-12-20 11:03:03` | **`0x08000800` sync flood** |

### Configurazione Hardware Rilevata
- **Motherboard:** ASUSTeK COMPUTER INC. `TUF GAMING B550M-PLUS` (Rev X.0x)
- **BIOS:** Version `3607` (`03/22/2024`)
- **CPU:** `AMD Ryzen 5 PRO 5650G with Radeon Graphics` (Family `19h`, Model `50h` / Cezanne Zen 3, 12 thread)
- **RAM (48 GB Multi-bit ECC — 2 kit misti @ 2400 MT/s):**
  - `DIMM_A1`: `8 GB` SK Hynix `HMA81GU7AFR8N-UH` (2400 MT/s)
  - `DIMM_A2`: `16 GB` Micron `18ASF2G72AZ-2G3B1` (2400 MT/s)
  - `DIMM_B1`: `8 GB` SK Hynix `HMA81GU7AFR8N-UH` (2400 MT/s)
  - `DIMM_B2`: `16 GB` Micron `18ASF2G72AZ-2G3B1` (2400 MT/s)
- **EDAC / MCE:** `mc0/ce_count = 0`, `mc0/ue_count = 0` nel boot corrente (un sync flood resetta la macchina prima che il kernel possa loggare la banca MCE). `/sys/fs/pstore/` vuoto.

### Nuovo Sync Flood Rilevato (2026-12-22 17:19 CET)
- `boot -1` (`2026-12-22 07:17:43 CET`) si è interrotto bruscamente alle **`17:17:01 CET`**.
- `boot 0` è ripartito alle **`17:19:56 CET`** con `Previous system reset reason [0x08000800]: an uncorrected error caused a data fabric sync flood event`.
- Verificato alle `17:23 CET`: BIOS ancora `3607`, RAM ancora mista `2x8 GB SK Hynix + 2x16 GB Micron`, servizi `smbd`/`nfs-server`/`middlewared`/`docker` attivi e pool ZFS sani (`all pools are healthy`).

### Esito TrueNAS `27.0.1` + BIOS `3645` (2026-12-22 18:05–21:23 CET)
- **`27.0.1` (`6.18.67-production+truenas`):** dopo il boot pulito delle `17:37:13 CET`, nuovo sync flood **`0x08000800`** già alle **`18:05:22 CET`** (23 minuti dopo l'upgrade).
- **BIOS `3645` (`09/10/2026`):** aggiornato con successo da `3607` via EZ Flash 3. Alla riaccensione, **3 crash/reset consecutivi in 5 minuti** prima di stabilizzarsi su `boot 0`:
  - `boot -3`: `21:17:02` → `21:17:33 CET` (31 s)
  - `boot -2`: `21:18:59` → `21:18:59 CET` (crash immediato)
  - `boot -1`: `21:19:54` → `21:20:45 CET` (51 s)
  - `boot 0`: `21:21:57` → `21:23:25 CET` (1 min 28 s, `Previous system reset reason [0x08000800] sync flood`).
  - **Root cause del crash-loop post-flash:** nella sessione BIOS erano stati attivati setting aggressivi di risparmio energetico (`DF Cstates = Enabled`, `Global C-state Control = Enabled`, `DRAM Power Down Enable = Enabled`, `PSPP Policy = Power Saving`, `CPU PCIE ASPM Mode Control = L0s And L1 Entry`).
- **Baseline stabile applicata (`2026-12-22 21:42:58 CET`):** dopo aver invertito i 4 parametri sopra, `boot 0` si è avviato con reset software pulito `[0x00080800]`, nessuno stato `cpuidle` esposto lato kernel, `all pools are healthy`. Inizio monitoraggio (obiettivo: 0 sync flood per ≥ 7 giorni).
- **Nuovi sync flood dopo BIOS `3645` + C-states `Disabled` (`2026-12-23`):** da `/mnt/oliraid/bin/sync-flood-check.log` (**5 sync flood totali** nella giornata):
  - `2026-12-23 01:56:52` — `sync_flood=True`, `bios=3645`, `kernel=6.18.67-production+truenas`, **`[0x08000800]: an uncorrected error caused a data fabric sync flood event`** (~4h 14m dopo il boot stabile).
  - `2026-12-23 03:26:39` — `sync_flood=False`, **`[0x00200800]: ACPI power state transition occurred`** (riavvio successivo pulito; verifica alle `10:53 CET`: uptime `7h 28m`, `all pools are healthy`).
  - `2026-12-23 12:16:43` — `sync_flood=True`, **`[0x08000800]`** (sync flood).
  - `2026-12-23 12:57:18` — `sync_flood=True`, **`[0x08000800]`** (sync flood).
  - `2026-12-23 14:24:31` — `sync_flood=True`, **`[0x08000800]`** (sync flood).
  - `2026-12-23 14:53:24` — `sync_flood=True`, **`[0x08000800]`** (sync flood).
  - `2026-12-23 21:14:32` — `sync_flood=False`, **`[0x00080800]: software wrote 0x6 to reset control register 0xCF9`** (riavvio software pulito; verifica alle `21:30 CET`: uptime `16 min`, `all pools are healthy`, load `1.29, 0.69, 0.64`).
  - **Mitigazione kernel applicata (`2026-12-23 21:44 CET`):** impostato `kernel_extra_options="amd_pstate=disable pcie_aspm=off"` via `midclt` e riavviato TrueNAS. Verificato post-boot: `scaling_driver=acpi-cpufreq` (`schedutil`, al posto di `amd-pstate-epp`/`active`/`powersave`), `amdgpu` mantenuto attivo per transcoding iGPU, `amd64_edac` attivo, `all pools are healthy`, `middlewared`/`smbd`/`nfs-server` `active`.

### Correlazione Storica Completa (`kern.log.3.gz` / `sar`, verifica `2026-12-25 09:20 CET`)
L'analisi integrale dei log archiviati (`kern.log.3.gz`, `kern.log.2.gz`, `kern.log.1`, `kern.log` e `/var/log/sysstat/sa*`) ha rivelato che l'instabilità è **antecedente** all'upgrade a TrueNAS `27.0.0` (il kernel `6.12` non stampava ancora `Previous system reset reason`):
- **`2026-05-30` → `2026-09-17` (110 giorni, `2/4` slot RAM, `32 GB` `2x16 GB Micron`, kernel `6.12.33/99`, BIOS `3607`):** soli **9 boot totali**.
- **`2026-09-25 08:50:17`:** passaggio rilevato via DMI da `2/4` a **`4/4` slot RAM (`48 GB` misti: `2x16 GB Micron` + `2x8 GB SK Hynix`)**.
- **`2026-10-08` → `2026-12-12 05:41` (65 giorni, `4/4` slot RAM, kernel `6.12.105`):** **`~75+` boot**, inclusi picchi di 4–5/giorno senza shutdown pulito (es. `12 Ott`: 5 boot troncati).
- **`2026-12-12 05:49` → `2026-12-23` (`27.0.0`/`27.0.1`, kernel `6.18.65/67`):** `1–11` sync flood/giorno (`sar`: `17/12: 0`, `18/12: 2`, `19/12: 1`, `20/12: 10`, `21/12: 4`, `22/12: 10`, `23/12: 11`).
- **`2026-12-23 21:44` → `2026-12-25 09:25` (dopo `amd_pstate=disable pcie_aspm=off`):** esplosione dei restart a **`58` il `24/12`** e **`39` nelle prime 9h del `25/12`** (`141` `sync flood` totali dal `12/12`).
- **Rollback `25.10.x` (tentato dall'utente):** il sistema partiva ma si congelava senza output su console.
- **Ripristino kernel defaults (`2026-12-25 09:25 CET`):** rimosso `amd_pstate=disable pcie_aspm=off` (`kernel_extra_options=''`) e riavviato TrueNAS via `system.reboot` (job `185`). *Nota:* anche durante questo shutdown (`09:26:05` → boot `09:27:29`) si è verificato un `0x08000800` sync flood. Verificato post-boot: `cmdline` pulito, `scaling_driver=amd-pstate-epp` (`powersave`, EPP `balance_performance`), `zfs_arc_max=25769803776`, `all pools are healthy`, `middlewared`/`nfs-server`/`docker` `active`.
- **Nota collaterale (alert email ripetuti):** ogni reboot ri-notificava `ReplicationFailed` su Task `#2` (`zroot - oliraid/opnsense-disk-backup`, privo di snapshot `auto-*` su OPNsense VM `100` già backuppata su PBS alle `03:00`). Task `#2` disabilitato (`enabled=False`) il `2026-12-25 09:07`; l'alert è riapparso al boot successivo perché `state.state` resta `ERROR` finché il task non viene eliminato o rieseguito.

### Tuning BIOS IMC / Data Fabric (`2026-12-26 10:29 CET`)
Applicati ulteriori parametri nel BIOS `3645` (`ASUS TUF GAMING B550M-PLUS`, tab **Ai Tweaker**) per stabilizzare il memory controller (IMC) e il Data Fabric con configurazione 4 DIMM ECC miste (`2x16 GB Micron` + `2x8 GB SK Hynix`):
- **`Power Down Enable`**: `[Auto]` → **`[Disabled]`**
- **`VDDCR SOC Voltage`**: `[Auto]` → **`[Manual]`**
- **`VDDCR SOC Voltage Override`**: `[Auto]` → **`[1.02500]`** (`1.025 V`)

In osservazione tramite `/mnt/oliraid/bin/check-sync-flood.py` (`POSTINIT` `id=5`) per verificare la riduzione/azzeramento dei reset `0x08000800`.

### Blocco Totale senza Reset Reason (`2026-12-27 16:39 CET`)
- **Evento:** blocco totale (hard hang) di TrueNAS alle **`2026-12-27 16:39 CET`** (journal del `boot -1` `5f1cf9296b7a4702860f7d4e3b436a65` fermo sull'attività ordinaria alle `16:39:31 CET`, con soli eventi residui `sysstat-collect`/`middlewared` fino alle `17:00:14 CET` e **nessuna** sequenza di spegnimento regolare `systemd-shutdown` / `Journal stopped`).
- **Ripristino:** riaccensione a freddo alle **`17:09 CET`** (`boot 0` `d6050501-9a52-40cd-a663-29d3a7c02dd3`, journal avviato alle `17:09:37 CET`, primo tick Hermes alle `17:11:09 CET` con `uptime_sec=129`).
- **Segnalazione kernel & monitoraggio:** **nessun `0x08000800`** e **nessuna `Previous system reset reason`** nel log kernel (`reset_reasons["0"] = null`). Il monitor deterministico v1 su Hermes aveva quindi emesso solo un `WARN` (`reboot:d6050501-9a52-40cd-a663-29d3a7c02dd3`), non un `CRITICAL`. Gap ora coperto dalla regola CRITICAL **`unclean_reboot`** attiva in produzione ([[hermes-truenas-agentic-diagnostics|Piano B]], Fase B2). Diario test HW/BIOS tracciato in `diag/truenas/field-notes.jsonl` su `telegram-ro` (via MCP `notes` / `add_field_note`).
- **Valutazione tecnica & impatto sulla validazione BIOS:** possibile **manifestazione diversa dello stesso problema di stabilità SoC / IMC / Data Fabric** (blocco/freeze totale anziché reset immediato da sync flood). **Azzera il conteggio "giorni senza crash"** per la validazione della configurazione BIOS `3645` (conteggio ripartito da Giorno 0 dal `2026-12-27 17:09 CET`: l'obiettivo ≥ 7 giorni consecutivi richiede assenza sia di `0x08000800` sia di blocchi/riavvii non puliti).

### Reinserimento Kit `2x8 GB SK Hynix` (`2026-12-29 CET`)
- Reinseriti i due banchi **`8 GB` SK Hynix `HMA81GU7AFR8N-UH`** in `DIMM_A1` / `DIMM_B1`, riportando il sistema alla configurazione **`4/4` DIMM (`48 GB ECC` @ `2400 MT/s`)**:
  - `DIMM_A1` / `DIMM_B1`: `8 GB` SK Hynix `HMA81GU7AFR8N-UH` (`2400 MT/s`)
  - `DIMM_A2` / `DIMM_B2`: `16 GB` Micron `18ASF2G72AZ-2G3B1` (`2400 MT/s`)
- Verificato live post-boot (`dmidecode -t 17`, `free -h`, `midclt`/sysfs): `MemTotal = 46 GiB` (`49773944832` bytes), `MemAvailable = 34 GiB`, `ecc_memory: true`, `zfs_arc_max` lasciato invariato a **`14 GiB`** (`15032385536` bytes).
- **Nuova data di riferimento (Giorno 0):** **`2026-12-29 09:37 CET`** (boot `0865d956-3e84-4fee-969e-4aa5823cc266`, avviato alle `09:06:14 CET` dopo shutdown pulito alle `02:40:29 CET`). Da prendere come baseline nelle valutazioni di stabilità della configurazione `4/4 DIMM` misti (storico precedente conservato: ultimo sync flood reale `0x08000800` il `2026-12-26 18:17 CET`; evento del `2026-12-27 17:09 CET` chiarito in `field-notes.jsonl` come taglio alimentazione accidentale).

### Checkpoint Stabilità & Decisione Feature Flags ZFS (`2027-01-01 06:21 CET`)
- **Esito live (`2027-01-01 06:18 CET`):**
  - **0 sync flood** dall'ultimo evento reale `0x08000800` del `2026-12-26 18:17:20 CET` (**~5,5 giorni**).
  - Dalla baseline `4/4 DIMM` (`2026-12-29 09:37 CET`): **~2 giorni e 21 ore** stabili (10/10 boot consecutivi `sync_flood=False`; dal `2026-12-30 18:17` tutti con `[0x00200800]: ACPI power state transition occurred`).
  - Boot corrente `ad74f9e7` (`05:50:54 CET`), `edac mc0/ce_count = 0`, `ue_count = 0`, pool `oliraid` e `stripe` entrambi `ONLINE` (`all pools are healthy`).
- **Decisione utente (ZFS feature flags TrueNAS `27.0.1` / OpenZFS `2.4.4-1`):**
  - **Attendere** prima di eseguire `zpool upgrade` su **entrambi** i pool dati (`oliraid` e `stripe`) per `block_cloning_endian` e `physical_rewrite` (nessun beneficio immediato e modifica irreversibile *one-way*).
  - **Non toccare** `boot-pool` e non abilitare `dynamic_gang_header(*)` (richiederebbe `zpool set` manuale).
  - Rivalutazione prevista a chiusura della finestra di 7 giorni sulla config `4/4 DIMM` (**`~2027-01-05`**).

---

## Ipotesi di Root Cause (da isolare)
Su piattaforma AMD Zen 3 (`F19h_M50h`) un *data fabric sync flood* indica un errore non corretto sul bus Data Fabric / memoria / I/O:
1. **Instabilità RAM / IMC (priorità alta):** configurazione mista 4 DIMM con due produttori e tagli differenti (`2x8 GB SK Hynix` + `2x16 GB Micron`) in configurazione ECC.
2. **C-States / tensione CPU in idle (priorità alta):** comportamento noto su CPU AMD Ryzen + motherboard ASUS B550 con kernel Linux quando `Global C-State Control` è attivo e `Power Supply Idle Control` non è su `Typical Current Idle`.
3. **Interferenze bus PCIe / HBA / NIC 10GbE / PSU:** controller `mpt2sas_cm0` o schede PCIe, oppure cali transitori di alimentazione.

---

## Stato Attuale e Impatto
- **Servizi TrueNAS (`10.10.20.50`):** `smbd` e `nfs-server` entrambi `active`. Porte `22`, `445`, `2049`, `8088`, `8443` raggiungibili.
- **Pool ZFS:** tutti sani (`boot-pool` ONLINE 8%, `oliraid` ONLINE 36%, `stripe` ONLINE 10%).
- **Impatto operativo:** disconnessione improvvisa degli share SMB/NFS/S3 e rischio potenziale di corruzione applicativa / interruzione backup (`time-machine`, PBS, Kubernetes quando in FULL) a ogni reset.

---

## Piano di Isolamento & Mitigazione
- [x] **Step 0 (OS / Kernel):** aggiornato TrueNAS da `27.0.0` (`6.18.65`) a **`27.0.1`** (`6.18.67`) il `2026-12-22 17:37 CET`. *Non* aggiornare i feature flags ZFS di `oliraid` e `stripe` finché il sistema non è stabile, per mantenere possibile il rollback a `25.10.8`.
- [x] **Step 1 (BIOS — aggiornamento prima dei tweak):** aggiornato il BIOS dalla `3607` (`03/22/2024`, AGESA `1.2.0.Ca`) alla **`3645` (`09/10/2026`)** il `2026-12-22 21:17 CET`. **Esito:** *non risolutivo da solo* — al rientro si sono verificati 3 boot rapidissimi in 5 minuti (`21:17:02`, `21:18:59`, `21:19:54`) fino a `boot 0` (`21:21:57`, reset reason `0x08000800` sync flood).
- [x] **Step 2 (BIOS — stabilità idle AMD Zen 3):** applicato il `2026-12-22 21:42 CET` dopo aver riscontrato che la configurazione precedente puntava al risparmio energetico estremo (causando 4 reset rapidi `21:17`–`21:23 CET`):
  - **`DF Cstates`** = **`Disabled`** (`Advanced → AMD CBS → DF Common Options`)
  - **`Global C-state Control`** = **`Disabled`** (`Advanced → AMD CBS`, confermato lato Linux: nessuno stato `cpuidle` esposto)
  - **`Power Down Enable`** = **`Disabled`** (`Ai Tweaker` / `DRAM Power Options`, forzato da `Auto` a `Disabled` il `2026-12-26 10:29 CET`)
  - **`VDDCR SOC Voltage`** = **`Manual`** con **`VDDCR SOC Voltage Override`** = **`1.02500 V`** (`Ai Tweaker`, applicato il `2026-12-26 10:29 CET` per stabilità IMC/Data Fabric su 4 DIMM ECC miste)
  - **`PSPP Policy`** / **`CPU PCIE ASPM Mode Control`** = **`Auto`**
  - *Nota:* `Power Supply Idle Control` non è esposto in questo BIOS/AGESA su `TUF GAMING B550M-PLUS`.
- [ ] **Step 3 (Rollback OS / RAM):** se i reset persistono anche dopo BIOS/C-states:
  - valutare rollback al boot environment `boot-pool/ROOT/25.10.8` (ancora presente in **System → Boot**) per escludere definitivamente regressioni del kernel `6.18`;
  - isolare un solo kit RAM omogeneo alla volta (prima solo i `2x16 GB Micron` in `A2`/`B2`, poi eventuale test con `memtest86+` su USB).
- [ ] **Step 4 (Monitoraggio):** monitorare la frequenza dei reset `0x08000800` e di eventuali blocchi/riavvii non puliti su `journalctl --list-boots` dopo ogni variazione (obiettivo: **0 sync flood e 0 blocchi/riavvii non puliti per ≥ 7 giorni consecutivi**; **nuovo Giorno 0 di riferimento: `2026-12-29 09:37 CET`** per la config `4/4 DIMM` misti su boot `0865d956`; storico conservato: ultimo sync flood reale il `2026-12-26 18:17 CET`, evento del `2026-12-27 17:09 CET` classificato come taglio alimentazione accidentale).
  - **Alert autonomo h24 attivo (`2026-12-22 21:48 CET`):** script `/mnt/oliraid/bin/check-sync-flood.py` registrato come hook nativo TrueNAS `POSTINIT` (`id=5`, `enabled=true`). Nessun segreto hardcoded (legge a runtime `alertservice` Telegram `id=3` via `midclt`), storico in `/mnt/oliraid/bin/sync-flood-check.log`, invia alert Telegram solo se rileva `0x08000800` (`--test` verificato con successo).
  - **Monitoraggio H24 su Hermes Agent (`2026-12-27`):** migrato dal sidecar Antigravity (`truenas-sync-flood-monitor` su Mac, ogni 30 min) al profilo `telegram-ro` di `hermes-main` su `mcp-host` (`10.10.20.10`) tramite cron deterministici `--no-agent`: `truenas-sync-flood-tick` (`9,39 * * * *`, `Europe/Rome`, chiama `POST /executor/api/run/truenas_sync_flood_diag` con bearer token RO) e `truenas-sync-flood-digest` (`0 8 * * *`, sintesi Telegram + email SMTP). Storico in `diag/truenas/history-YYYY-MM.jsonl` (retention 12 mesi). Cutover anticipato in deroga a G5 il `2026-12-27` (da verificare il primo digest schedulato reale il `2026-12-28 08:00 CET`).
- [x] **Step 5 (I/O & Termica):** verificati log SMART/HBA (`mpt2sas_cm0`), AER/MCE/EDAC e temperature CPU/VRM/RAM/dischi (2026-12-22 07:25 CET). Nessuna anomalia termica o HBA attiva correlata al sync flood; dettagli nella sezione seguente.

---

## Verifica Diagnostica Approfondita (2026-12-22 07:25 CET)

### 1. Aggiornamenti BIOS (`TUF GAMING B550M-PLUS`)
- **Installato:** `3607` (`03/22/2024`, AGESA ComboV2PI `1.2.0.Ca`).
- **Disponibili (ASUS):**
  - `3611` (`2024/11/04`): AGESA `1.2.0.Cc`, fix eccezione CPU su sleep/hibernate/soft-off.
  - `3621` (`2025/04/01`): AGESA `1.2.0.E`, security update.
  - `3631` *(Beta, `2025/08/14`)*: AGESA `1.2.0.F`, security update.
  - Release successive 2025/2026 segnalate: `3634`, `3636`, `3644`, `3645` (verificare ultima stabile su pagina ASUS prima del flash).

### 2. Step 3 — Controllo Boot & Reset (`journalctl`)
- Uptime al controllo: `8 min` (boot `0` iniziato alle `07:17:43` CET), `39` boot totali nel journal.
- Ultimi 10 boot: **7/10** `0x08000800` sync flood, **3/10** `0x00200800` ACPI pulito.
- Nota: `boot -3` (`2026-12-21 10:03:53`) ha registrato un arresto pulito (`systemd-shutdown`) alle `16:16:23`; `boot -1` (`2026-12-22 05:06:18`) si è invece interrotto bruscamente alle `07:11:46` senza shutdown, causando il sync flood del boot `0`.

### 3. Step 4 — Kernel/HBA, Termica & SMART
- **Log Kernel / HBA (`boot 0`, `-1`, `-3`, `-4`, `-5`):** nessun errore `MCE`, `EDAC`, `AER`, `PCIe Bus Error`, `mpt2sas` fault/reset, `ata`/`nvme` error, `oops`, `panic` o `hung_task`.
- **Pool ZFS:** `zpool status -x` → `all pools are healthy`.
- **Temperature (`sensors` / `hwmon`):** tutte nella norma:
  - CPU `k10temp` `Tctl` / `TSI0_TEMP`: `+35.6°C` (`CPUTIN` `+27.5°C`)
  - Motherboard (`SYSTIN`, `AUXTIN1-4`): `26–34°C`
  - iGPU `amdgpu edge`: `+29.0°C` (`PPT: 9.0 W`)
  - NIC `r8169`: `+36.0°C`
  - RAM `jc42` (4 DIMM): `29.8–31.2°C`
  - NVMe: `nvme0n1` `31°C` (S2 `38°C`), `nvme1n1` `33°C` (S2 `34°C`)
  - HDD/SSD SAS (`drivetemp`): `29–36°C`
  - *Nota `nct6798`:* `AUXTIN0: +90.0°C (ALARM)` fisso (ingresso non collegato/floating tipico ASUS B550/nct6798); gli `ALARM` su `in1..in14` hanno soglie `min=0, max=0`.
- **SMART (10/10 dischi `PASSED`, 0 `Pending` / `Offline_Uncorrectable`):** contatori storici da monitorare (non necessariamente correlati al sync flood):
  - `/dev/sdc` (`CT2000MX500SSD1`): `UDMA_CRC_Error_Count = 3852` (max storica `71°C`, attuale `30°C`).
  - `/dev/sdf` (`WDC WUH721414ALE6L1`): `UDMA_CRC_Error_Count = 273` (max storica `72°C`, attuale `33°C`).
  - `/dev/sdd` (`ST16000NM001G-2KK103`): `Reallocated_Sector_Ct = 8`.
  - `/dev/sdb` (`MK000960GWUGH`): `Reallocated_Sector_Ct = 3`.
  - `/dev/nvme1n1` (`Samsung SSD 990 PRO 4TB`): `Warning Comp. Temperature Time = 40969` (storico; ora `33°C`, `Media Errors = 0`, `6%` used).
