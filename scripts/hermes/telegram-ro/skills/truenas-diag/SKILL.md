---
name: truenas-diag
description: Playbook diagnostico TrueNAS (storia sync flood, baseline HW/BIOS 3645, caso unclean_reboot, falsi positivi noti, checklist)
---

# Playbook Diagnostico TrueNAS (`10.10.20.50`)

## Storia Sintetica Incidente
- Da dicembre 2026 TrueNAS (`27.01`, piattaforma AMD Ryzen / DDR4 ECC) ha manifestato riavvii improvvisi AMD Data Fabric **sync flood** (`reset_reason: 0x08000800`).
- Mitigazioni attive (**baseline BIOS `3645`**):
  - RAM: 48 GB ECC (2×16 GB Micron in slot A2/B2 + 2×8 GB SK Hynix in slot A1/B1 @ 2400 MT/s, reinseriti 2026-12-29), `VSOC 1.025V`, `Power Down Disabled`.
  - Kernel/OS: `cpufreq.default_governor=performance`, `nvme_core.default_ps_max_latency_us=0`.
- **Evento `2026-12-27` (riferimento `unclean_reboot`)**: boot `-1` (`5f1cf929…`) terminato senza marker di shutdown regolare alle `17:00:14 CET`; nuovo boot `d6050501…` alle `17:09:37 CET` (fermo stimato `562s` ~9m22s), `reset_reasons["0"] = null`. Da Piano B è classificato **CRITICAL `unclean_reboot:<boot_id>`** e azzera `days_clean` nel digest.

## Falsi Positivi Noti (Ignorare)
- `AUXTIN0 ~90°C` dai sensori SuperIO: lettura non calibrata, ignorare se `cpu_tctl_c` e `nvme_max_c` sono nella norma.
- **Replication Task `#2` (`zroot - oliraid/opnsense-disk-backup`)**: `enabled=False`, stato storico `ERROR` — ignorata intenzionalmente.
- Container senza healthcheck (`health=null`, es. `bitmagnet`, `minimserver`, `oauth2-proxy`): non sono anomalie finché `state == "running"`.
- Container one-shot puliti (`state=exited`, `exit_code=0`, `restart_policy=no`): attesi.

## Checklist Rapida su Anomalia
1. **`sync_flood` / `unclean_reboot`**: verificare `get_precrash_context` (Tctl, Vcore, MemAvailable, `prev_boot_tail`), controllare `get_field_notes("truenas", 30)` per test HW/BIOS recenti.
2. **`backup:<kind>:<id>`**: distinguere tra singolo `WARN` su task orari (`replication`/`snapshot`, recuperato al retry) e `CRITICAL` per persistenza (`>=2` tick), flapping (`>=2` episodi/24h) o task non orari (`rsync`/`cloudsync`); verificare `failed_jobs_24h` e continuità snapshot. Se ricompare `failed to create mountpoint: Read-only file system` su `oliraid/backup-stripe/*`, segnalare regressione `canmount=on` sul dataset figlio (mai ignorare `Read-only file system` altrove).
3. **`os_health.journal_err_35m` (`nfsdcld` / `Broken pipe`)**: verificare `uptime_sec` vs finestra sensore (`2100s` = 35m), stato `systemd_failed` e persistenza al tick successivo. Se gli errori continuano con `uptime_sec > 2100` o `nfsdcld.service` è failed, classificare come **anomalia attiva** (rischio NFSv4.1 su PVC K8s `k8s-arr`/`k8s-n8n`).
4. **`container:<name>:*`**: distinguere OOM (`oom_killed`), unhealthy, stopped e `restart_loop` (delta ≥3 restart in 1h sullo stesso `id[:12]`).
5. **`probe_hash:truenas-diag-root-probe`**: possibili drift tra repo e wrapper su TrueNAS (verificare ultimo deploy `provision_diag_ro.py`).
6. **`declared_mode == OFF`**: spegnimento programmato; NON segnalare come down.
