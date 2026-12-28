---
title: "NUT UPS Architecture & Monitoring"
last_updated: "2026-12-28"
confidence: "High"
tags:
  - "#infrastructure"
  - "#ups"
  - "#nut"
  - "#truenas"
  - "#proxmox"
  - "#power"
provenance:
  - "ansible/playbooks/infrastructure/setup_ups.yml"
  - "wiki/plans/nut-distributed-ups-orchestration.md"
---

# NUT UPS Architecture & Monitoring

Questo nodo documenta l'architettura di alimentazione di continuità e lo spegnimento ordinato (Graceful Shutdown) del lab tramite **NUT (Network UPS Tools)**.

## 1. Hardware e Collegamento Fisico
- **Dispositivo**: UPS Tecnoware Exa 1000.
- **Interfaccia**: USB HID (Vendor ID `0665`, Product ID `5161`, Chip Cypress Semiconductor USB-to-Serial).
- **Host Master**: **TrueNAS SCALE** (`10.10.20.50`, Bare Metal). Il cavo USB è attestato fisicamente su TrueNAS.
- **Host Client Compute (Slave)**: **PVE1** (`10.10.10.11`) e **PVE2** (`10.10.10.21`), che monitorano lo stato energetico tramite il demone NUT `upsd` esposto da TrueNAS sulla porta standard `3493`.
- **Host Infrastructure H24**: **`pve-fw`** (`192.168.100.2` / `10.10.10.31`, gruppo `[proxmox_fw]`) ospita `OPNsense` (VM `100`) e `mcp-host` (VM `101`) ed è **escluso** dal rollout automatico di spegnimento compute in `setup_ups.yml` (sostituisce il precedente `pve3`, dismesso il `2026-12-21`).

## 2. Topologia Runtime Master / Client Distribuita
```mermaid
sequenceDiagram
    autonumber
    participant UPS as UPS Tecnoware Exa 1000
    participant TN as TrueNAS (Master USB 10.10.20.50)
    participant PVE1 as PVE1 (Client upsmon)
    participant PVE2 as PVE2 (Client upsmon)

    UPS->>TN: Blackout prolungato: Carica < 40% (ignorelb) o timer 30s
    TN->>TN: TrueNAS attiva evento FSD (Forced Shutdown)
    par Broadcast Telemetria ai nodi Proxmox compute
        TN->>PVE1: Segnale FSD via LAN (:3493)
        TN->>PVE2: Segnale FSD via LAN (:3493)
    end
    par Spegnimento Parallelo Deterministico (Polling Attivo qm status, max 45s)
        PVE1->>PVE1: qm shutdown 1300 (Talos CP01) -> attesa stop reale -> poweroff
        PVE2->>PVE2: qm shutdown 2300 (Talos CP02), 2301 (Talos CP03), 2400 (olilab-worker) -> attesa stop reale -> poweroff
    end
    Note over TN: TrueNAS monitora le sessioni TCP (upsd :3493) fino a HOSTSYNC 120s
    TN->>TN: Rilevata disconnessione dei nodi Proxmox compute (sessioni TCP = 0)
    TN->>TN: Flush pool ZFS (zpool sync) e spegnimento pulito TrueNAS
```

## 3. Configurazione su TrueNAS (Master)
- **Servizio**: Servizio UPS nativo di TrueNAS SCALE abilitato in modalità Master (`mode: MASTER`).
- **Driver**: `nutdrv_qx$(Various USB)` con porta `auto`.
- **Soglia Software Batteria Cautelativa**:
  - `ignorelb`: ignora il flag hardware dell'inverter che scatterebbe a 10.40V (collasso imminente).
  - `override.battery.charge.low = 40`: dichiara lo stato `LOWBATT` via software non appena la batteria scende sotto il 40%, garantendo diversi minuti di riserva energetica durante lo shutdown.
- **Sincronizzazione Master-Slave (`hostsync: 120`)**:
  - NUT master monitora i socket TCP dei client. Appena tutti i client si scollegano a seguito del poweroff, TrueNAS si arresta immediatamente.
  - In caso di rallentamenti, concede fino a 120 secondi prima dello spegnimento forzato.
- **Ascolto di Rete**: Porta `3493` aperta (`rmonitor: true`) per la rete server.
- **Credenziali**: Utente `upsmon` locale e utente secondario `pvemon` per il cluster Proxmox (gestite tramite SOPS in `secrets-sops/nut-ups-secrets.enc.yaml`).

## 4. Configurazione sui Nodi Proxmox Compute (Client PVE1, PVE2)
- **Modalità**: `MODE=netclient` in `/etc/nut/nut.conf`.
- **Monitoraggio**: `/etc/nut/upsmon.conf` configurato per monitorare `ups@10.10.20.50:3493` con utente `pvemon`.
- **Script di Shutdown Deterministico (`/etc/nut/shutdown_sequence.sh`)**:
  - Ciascun nodo riceve il segnale `FSD` e lancia lo spegnimento parallelo delle proprie VM locali (`1300` su `pve1`; `2300`, `2301`, `2400` su `pve2`).
  - Implementa un loop attivo su `qm status` (ogni 2s con timeout a 45s) che esegue `poweroff` non appena tutte le VM risultano ferme, eliminando i tempi morti.

## 5. Monitoraggio & Automazione
- **Provisioning dichiarativo**: `ansible/playbooks/infrastructure/setup_ups.yml` (credenziali SOPS da `secrets-sops/nut-ups-secrets.enc.yaml`).
- **Diagnostica live TrueNAS**: `scripts/truenas/collect_truenas_diag.py` (`upsc ups@localhost`).
- **Alerting Hermes Telegram**: `scripts/hermes/telegram-ro/scripts/truenas/rules.py` (`ups.status != OL`) e `digest.py`.
- **Orchestrazione programmata/manuale**: vedi [[Power_Sequence]] (`scripts/infrastructure/lab_mode_{full,eco,off,status}.sh`).

## Relazioni
- Master: [[TrueNAS]] (`10.10.20.50`)
- Client Compute: PVE1 (`10.10.10.11`), PVE2 (`10.10.10.21`)
- Infrastruttura H24 (esclusa): `pve-fw` (`10.10.10.31` / `192.168.100.2`)
- Piani archiviati: [[nut-distributed-ups-orchestration]], [[setup-ups-nut-orchestration]]
