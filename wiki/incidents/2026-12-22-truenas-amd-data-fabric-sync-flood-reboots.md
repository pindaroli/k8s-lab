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

### Statistica Storica dei Riavvii (ultimi 10 giorni: 2026-12-12 → 2026-12-22)
Analizzando `journalctl --list-boots` (39 entry totali, 38 boot con `Previous system reset reason` ispezionati da `boot 0` a `boot -37`):

| Causa Reset | Conteggio | Percentuale |
| :--- | ---: | ---: |
| `0x08000800` — Data Fabric Sync Flood (uncorrected error) | **32** | **84.2%** |
| `0x00200800` — Transizione ACPI pulita | 5 | 13.2% |
| Altro / non registrato | 1 | 2.6% |
| **Totale** | **38** | **100%** |

### Ultimi 12 Boot (Dettaglio Temporale)
| IDX | Boot Start (CET) | Last Entry (CET) | Reset Reason Precedente |
| :--- | :--- | :--- | :--- |
| `0` | `2026-12-22 07:17:43` | *(in corso)* | **`0x08000800` sync flood** |
| `-1` | `2026-12-22 05:06:18` | `2026-12-22 07:11:46` | `0x00200800` ACPI |
| `-2` | `2026-12-21 16:32:21` | `2026-12-21 20:41:15` | `0x00200800` ACPI |
| `-3` | `2026-12-21 10:03:53` | `2026-12-21 16:16:23` | **`0x08000800` sync flood** |
| `-4` | `2026-12-21 07:18:06` | `2026-12-21 10:02:17` | **`0x08000800` sync flood** |
| `-5` | `2026-12-21 01:52:55` | `2026-12-21 07:16:55` | **`0x08000800` sync flood** |
| `-6` | `2026-12-20 19:09:42` | `2026-12-21 01:50:02` | `0x00200800` ACPI |
| `-7` | `2026-12-20 12:16:10` | `2026-12-20 19:05:46` | **`0x08000800` sync flood** |
| `-8` | `2026-12-20 12:04:28` | `2026-12-20 12:11:21` | **`0x08000800` sync flood** |
| `-9` | `2026-12-20 11:49:20` | `2026-12-20 12:01:49` | **`0x08000800` sync flood** |
| `-10` | `2026-12-20 11:05:08` | `2026-12-20 11:47:35` | **`0x08000800` sync flood** |
| `-11` | `2026-12-20 10:12:09` | `2026-12-20 11:03:03` | **`0x08000800` sync flood** |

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
- [ ] **Step 1 (BIOS):** verificare e impostare:
  - `Power Supply Idle Control` = `Typical Current Idle`
  - `Global C-state Control` = `Disabled` (test di stabilità)
  - Verificare se è disponibile un aggiornamento BIOS successivo a `3607` per `TUF GAMING B550M-PLUS`.
- [ ] **Step 2 (RAM):** se i reset persistono, testare isolando un solo kit omogeneo alla volta (prima solo i `2x16 GB Micron` in `A2`/`B2`, poi verificare se emergono errori con `memtest86+` su USB).
- [ ] **Step 3 (Monitoraggio):** monitorare la frequenza dei reset `0x08000800` su `journalctl --list-boots` dopo ogni variazione hardware/BIOS (obiettivo: **0 sync flood per ≥ 7 giorni consecutivi**).
- [ ] **Step 4 (I/O & Termica):** verificare log SMART/HBA, temperature CPU/VRM/HBA e alimentatore se i punti 1 e 2 non risolvono.
