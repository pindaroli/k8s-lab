---
title: "Migrazione Proxmox pve-fw da NVMe a Crucial SATA 2 TB e Conversione NVMe+SATA a ZFS"
type: plan
status: archived
certified_for_ai: false
created_at: 2026-12-26
archived_at: 2026-12-26
tags:
  - "#proxmox"
  - "#storage"
  - "#zfs"
  - "#core"
---

# Piano: Migrazione Proxmox `pve-fw` su Crucial SATA 2 TB + ZFS (SATA & NVMe)

> [!NOTE]
> Piano e script sottoposti a **contro-revisione Red Team** (`2026-12-26`) con 11 correzioni critiche/alte integrate (`C1–C4`, `H1–H4`, `M1–M3`), inclusa protezione del controller SATA AHCI `00:17.0` lato OS senza alcuna modifica al BIOS.

## 1. Obiettivo e Architettura Target

Spostare l'installazione del sistema operativo Proxmox VE 9.3.1 su [[PVE_FW]] (`192.168.100.2`) dall'attuale NVMe Intel 512 GB (`/dev/nvme0n1`) all'**SSD SATA Crucial MX500 2 TB** (`CT2000MX500SSD1`, serial `2308E6B092EE`, firmware `M3CR045`, `/dev/disk/by-id/ata-CT2000MX500SSD1_2308E6B092EE` → `/dev/sda`, spostato da [[TrueNAS]] il `2026-12-26`), senza reinstallare Proxmox, senza perdere il quorum Corosync (`quorum_votes=3`), senza toccare il BIOS e con un **singolo riavvio dell'host (~2 minuti di downtime)** (più eventuali ~15–20 s su VM `101` per swap `ide2` cloud-init e ~15–20 s su VM `100` solo se QEMU rifiuta il live move del `pflash` `efidisk0`).

### Strategia Approvata (esito `/grill-me` + Red Team Review)
- **Metodo di migrazione**: Migrazione live online via **LVM `pvmove`** (`VG pve` con `root` ext4 + `swap` invariati, GRUB UEFI nativo) + spostamento dei dischi VM/CT (`qm disk move` / `pct move-volume`). Zero ISO/monitor, zero rejoin del cluster, zero riconfigurazione rete/firewall.
- **Orchestrazione**: Coordinata da Antigravity via script SSH modulare con micro-fasi atomiche e idempotenti (`scripts/pve-fw/migrate-pve-fw-to-sata.sh`), con keepalive SSH (`ServerAliveInterval=15`), fail-fast (`set -euo pipefail`) e ripresa sicura su errore.
- **Layout Target Dischi**:
  1. **Crucial MX500 2 TB (`1863 GiB` / `1.82 TiB`)** (`/dev/disk/by-id/ata-CT2000MX500SSD1_2308E6B092EE` → `/dev/sda`, serial `2308E6B092EE`, firmware `M3CR045`, WWN `0x500a0751e6b092ee`, bus `sata`, porta AHCI `ata8`, SMART `PASSED` `87%` vita residua, `UDMA_CRC_Error_Count=3852` storico):
     - `part1` (`pve-bios`): `1 MiB` BIOS boot (`ef02`)
     - `part2` (`pve-efi`): `1 GiB` EFI System (`ef00`, FAT32 label `PVE-EFI`, `/boot/efi`, GRUB canonico `--bootloader-id=proxmox --force-extra-removable` + persistenza debconf per futuri `apt upgrade`)
     - `part3` (`pve-lvm`): `127 GiB` Linux LVM (`8e00`, `VG pve`: `pve/root` 96 GiB + `pve/swap` 8 GiB + ~23 GiB margine)
     - `part4` (`pve-zfs-sata`): `~1.73 TiB` Solaris/ZFS (`bf00`) → pool ZFS **`zfs-sata`**, storage Proxmox **`local-zfs-sata`** (`images,rootdir`, `sparse=1`, `blocksize=16k`)
  2. **Intel NVMe 512 GB (`476.9 GiB`)** (`/dev/disk/by-id/nvme-SSDPEMKF512G8_NVMe_INTEL_512GB_BTHP9525074Q512C`):
     - Azzerato **solo dopo** il gate post-reboot `verify-boot` (inclusa verifica crittografica/deterministica di `BootCurrent` su `PARTUUID` di SATA `part2`).
     - Intero disco dedicato al pool ZFS **`zfs-nvme`**, storage Proxmox **`local-zfs-nvme`** (`images,rootdir`, `sparse=1`, `blocksize=16k`).
- **Posizionamento Finale Carichi**:
  - `VM 100` (`opnsense`, 40G + 4M EFI), `VM 101` (`mcp-host`, 50G + 4M cloudinit) e `CT 102` (`antigravity`, 25G, standby) tutte su **`local-zfs-nvme`** (~55 GiB reali su ~460 GiB).
  - **`local-zfs-sata`** lasciato **100% vuoto e pulito** (~1.73 TiB) per nuovi carichi e storage dati futuri.
  - Storage legacy `local-lvm` (`pve/data` + volume nascosto `[lvol0_pmspare]`) rimosso.
- **Tuning ZFS, RAM (16 GB) & Stabilità SATA AHCI**:
  - `/etc/modprobe.d/zfs.conf`: `options zfs zfs_arc_max=1073741824` (**1.0 GiB**, applicato **a caldo** già in Fase 2 prima di scrivere dati su ZFS, evitando picchi OOM/swap durante Fase 3–4).
  - Proprietà ZFS su entrambi i pool: `ashift=12`, `autotrim=on`, `compression=lz4`, `atime=off`, `xattr=sa`, `dnodesize=auto`, `cachefile=/etc/zfs/zpool.cache`.
  - **Protezione controller SATA AHCI `00:17.0` (`pve-idle-power.sh`, zero modifiche BIOS)**: `/usr/local/sbin/pve-idle-power.sh` oggi imposta PCIe Runtime PM `auto` su tutti i dispositivi `0x01*` (incluso AHCI `0x010601`). Prima di spostare dati e root su SATA, `harden-sata-pm` esclude la sottoclasse SATA AHCI (`0x0106*` / `0000:00:17.0`) impostando `power/control = on` e `max_performance` su `link_power_management_policy` (mantenendo `auto` sull'NVMe e il tuning CPU/EPP invariato), azzerando il rischio di link reset ATA (`COMRESET`) sul disco di root e su ZFS (~0.2–0.5 W di delta).

### Vincoli e Guardrail Red Team
- **Filtro bus `TRAN=sata` & stato residuo `/dev/sda`**: lo script filtra **esclusivamente dischi con `TRAN=sata`** (rifiutando eventuali dispositivi USB come il precedente WD My Passport, ora scollegato). Su `/dev/sda` (`ata-CT2000MX500SSD1_2308E6B092EE`) è presente una partizione residua `sda1` (`892.3 GiB`, `zfs_member`, PARTUUID `49bcf4bc-cc98-46b3-bc36-c1633cf074e5`, ex special vdev `oliraid` su TrueNAS, non montata) che verrà azzerata in Fase 2. Baseline SMART da monitorare post-migrazione: `UDMA_CRC_Error_Count = 3852` (storico invariato rispetto a TrueNAS — deve restare fisso a `3852`).
- **`VM 101` `ide2` cloud-init (`C1`)**: IDE non supporta hot-unplug su QEMU. Lo script sposta `scsi0` **online**, poi esegue un breve ciclo `qm shutdown 101` → swap `ide2` → verifica zero `[PENDING]` → `qm start 101` (~15–20 s).
- **`VM 100` `efidisk0` OVMF `pflash` (`C2`)**: lo script sposta `scsi0` (40 GB) **online**, poi tenta il live move di `efidisk0` (4 MB). Se PVE rifiuta il live move su `pflash`, richiede esplicitamente il flag `--allow-opnsense-brief-stop` (previa conferma utente) per un brevissimo stop/start di VM `100` (~15–20 s, gestito in sicurezza su OOB VLAN 99 `192.168.100.2`).
- **LVM `[lvol0_pmspare]` (`C3`)**: `remove-local-lvm` rimuove sia `pve/data` sia il volume nascosto `pve/lvol0_pmspare` (`3.56 GiB`) e valida con `lvs -a` che restino solo `root` e `swap`.
- **GRUB canonico + `BootCurrent` PARTUUID (`C4`, `H1`)**: installa con `--bootloader-id=proxmox --force-extra-removable` + `debconf-set-selections`, ordina per `PARTUUID` di SATA `part2`, e nel gate post-reboot `verify-boot` verifica che **`BootCurrent`** corrisponda esattamente al `PARTUUID` di SATA `part2` (impedendo falsi positivi da boot residuo su NVMe EFI).
- **`/etc/zfs/zpool.cache` (`M1`)**: `zfs-import-cache.service` è attivo con `ConditionFileNotEmpty=/etc/zfs/zpool.cache` (mentre `zfs-import-scan` è disabilitato). Lo script verifica esplicitamente la presenza del pool in `/etc/zfs/zpool.cache` prima di `update-initramfs` e del reboot.
- **`partprobe` assente su `pve-fw`**: lo script usa `partx -u` + `udevadm settle`.
- **Sync `storage.cfg` nel cluster (`M4`)**: `pve-fw` ha `quorum_votes=3/5`, quindi le modifiche a `/etc/pve/storage.cfg` (`local-lvm` rimosso, `local-zfs-sata`/`local-zfs-nvme` aggiunti con `nodes pve-fw`) si replicheranno automaticamente su `pve1`/`pve2` alla prossima accensione in modalità `FULL`.

---

## 2. Sequenza Operativa e Gate di Verifica Bloccanti

Lo script orchestrato da Antigravity si trova in `scripts/pve-fw/migrate-pve-fw-to-sata.sh` (eseguito dal Mac Studio via `ssh -o BatchMode=yes root@192.168.100.2`).

### Fase 0 — Prerequisito Hardware (Utente) — ✅ COMPLETATA (`2026-12-26`)
- [x] SSD SATA **Crucial MX500 2 TB** (`CT2000MX500SSD1`, serial `2308E6B092EE`, firmware `M3CR045`, spostato da [[TrueNAS]]) installato fisicamente su `pve-fw` (porta AHCI `ata8`, link SATA 6.0 Gbps, `/dev/disk/by-id/ata-CT2000MX500SSD1_2308E6B092EE` → `/dev/sda`).
- [x] `pve-fw`, `VM 100` (`opnsense`), `VM 101` (`mcp-host`) online; `preflight` superato (`SMART PASSED`, `87%` vita residua, `0` errori ATA in `dmesg`, `UDMA_CRC_Error_Count=3852` storico invariato, partizione residua `sda1` `892.3G` `zfs_member` ex `oliraid` non montata; WD My Passport USB rimosso).

### Fase 1 — Pre-Flight & Backup Completi (Read-Only + Backup)
```bash
scripts/pve-fw/migrate-pve-fw-to-sata.sh preflight
scripts/pve-fw/migrate-pve-fw-to-sata.sh backup
```
- **Azioni**:
  - `preflight` (**già superato il `2026-12-26`**): rilevato univocamente `/dev/disk/by-id/ata-CT2000MX500SSD1_2308E6B092EE` → `/dev/sda` (`1863 GiB`, Crucial MX500 `CT2000MX500SSD1`, serial `2308E6B092EE`, firmware `M3CR045`), SMART `PASSED` (`87%` vita residua, `0` blocchi riallocati/pending), zero errori ATA/AHCI in `dmesg`, tutti i binari presenti, `pbs` attivo (`32.64%`).
  - Salva su Mac Studio in `/Users/olindo/devices-backup/proxmox-cluster-config/` gli archivi di `/etc/pve` (escluse `authorized_keys`) e dei file locali di `pve-fw` (verificando l'integrità con `tar -tzf`, senza mascherare errori).
  - Esegue backup fresco su **`pbs`** (`10.10.10.100`) per `VM 100`, `VM 101` e `CT 102` (se `pbs` è attivo).
- **Gate Bloccante 1**:
  - [x] Crucial MX500 SATA (`ata-CT2000MX500SSD1_2308E6B092EE`) rilevato univocamente su bus `sata`, SMART `PASSED`, zero errori ATA in `dmesg`.
  - [x] Archivi `/etc/pve` e `/etc` validati su Mac Studio (`tar -tzf` OK).
  - [x] Backup PBS completato senza errori per `100`, `101`, `102`.

### Fase 2 — Protezione AHCI, Partizionamento Crucial SATA 2 TB & Pool `zfs-sata`
> [!CAUTION]
> **Gate di conferma utente obbligatorio** prima di partizionare il Crucial SATA rilevato.

```bash
# 1. Protezione AHCI 00:17.0 (zero modifiche BIOS) + dry-run partizioni
scripts/pve-fw/migrate-pve-fw-to-sata.sh harden-sata-pm
scripts/pve-fw/migrate-pve-fw-to-sata.sh partition-sata --dry-run

# 2. Dopo conferma utente:
scripts/pve-fw/migrate-pve-fw-to-sata.sh partition-sata --confirm-partition-sata
scripts/pve-fw/migrate-pve-fw-to-sata.sh create-zfs-sata
```
- **Azioni**:
  - `harden-sata-pm`: aggiorna `/usr/local/sbin/pve-idle-power.sh` (con backup) per mantenere il controller SATA AHCI `00:17.0` (`0x0106*`) in `power/control = on` e `link_power_management_policy = max_performance`, applicando subito a caldo.
  - `partition-sata`: crea GPT sul Crucial SATA (`1:pve-bios` 1M, `2:pve-efi` 1G FAT32 `PVE-EFI`, `3:pve-lvm` 127G, `4:pve-zfs-sata` resto ~1.73 TiB), ricarica con `partx -u` + `udevadm settle`.
  - `create-zfs-sata`: applica **subito a caldo** `zfs_arc_max = 1073741824` (1.0 GiB) in `/sys/module/zfs/parameters/zfs_arc_max` e in `/etc/modprobe.d/zfs.conf`, crea il pool `zfs-sata` su `part4`, verifica `/etc/zfs/zpool.cache`, e registra lo storage Proxmox `local-zfs-sata`.
- **Gate Bloccante 2**:
  - `0000:00:17.0/power/control` è `on` e `link_power_management_policy` sulle porte SATA è `max_performance`.
  - `/sys/module/zfs/parameters/zfs_arc_max` vale `1073741824`.
  - `zpool status zfs-sata` è `ONLINE`, `zfs-sata` presente in `/etc/zfs/zpool.cache`, `pvesm status -storage local-zfs-sata` è `active`.

### Fase 3 — Spostamento VM/CT su `local-zfs-sata` e Rimozione `local-lvm`
```bash
scripts/pve-fw/migrate-pve-fw-to-sata.sh move-vms-to-sata
# (Solo se PVE rifiuta il live move del 4M pflash efidisk0 di VM 100, dopo conferma utente:)
# scripts/pve-fw/migrate-pve-fw-to-sata.sh move-vms-to-sata --allow-opnsense-brief-stop

scripts/pve-fw/migrate-pve-fw-to-sata.sh remove-local-lvm
```
- **Azioni**:
  - Sposta verso `local-zfs-sata` (`--delete 1`):
    - `VM 100`: `scsi0` (40G) **online**; `efidisk0` (4M) online se supportato, altrimenti breve ciclo offline solo con `--allow-opnsense-brief-stop`.
    - `VM 101`: `scsi0` (50G) **online**; poi breve stop/start (~15–20 s) per ricreare `ide2` (`local-zfs-sata:cloudinit`) senza lasciare modifiche `[PENDING]`.
    - `CT 102` (ferma): `rootfs` (25G).
  - Verifica zero riferimenti `local-lvm`, zero `unused*` e zero `[PENDING]` nelle config VM/CT.
  - Rimuove `local-lvm` da `storage.cfg`, rimuove `pve/data` **e il volume nascosto `pve/lvol0_pmspare`**.
- **Gate Bloccante 3**:
  - `qm config 100`, `qm config 101`, `pct config 102` non contengono `local-lvm`, `unused*` né `[PENDING]`.
  - `VM 100` (`opnsense`) e `VM 101` (`mcp-host`) sono `running`.
  - `lvs -a --noheadings -o lv_name pve` mostra **esclusivamente** `root` e `swap`.

### Fase 4 — Migrazione Live LVM (`pvmove`) e Bootloader GRUB UEFI su SATA
```bash
scripts/pve-fw/migrate-pve-fw-to-sata.sh pvmove-root
scripts/pve-fw/migrate-pve-fw-to-sata.sh install-grub-efi
```
- **Azioni**:
  - `pvmove-root`: `pvcreate` su SATA `part3`, `vgextend pve`, esegue `pvmove -i 10` (con supporto a ripresa idempotente se SSH cade, spostando `pve/root` 96G + `pve/swap` 8G online), poi `vgreduce pve /dev/nvme0n1p3 && pvremove /dev/nvme0n1p3`.
  - `install-grub-efi`: smonta `/boot/efi` (NVMe), aggiorna `/etc/fstab` con l'UUID di SATA `part2`, rimonta `/boot/efi` da SATA, imposta debconf `grub-efi-amd64/force_efi_extra_removable=true`, esegue `grub-install --target=x86_64-efi --efi-directory=/boot/efi --bootloader-id=proxmox --force-extra-removable --recheck`, `update-grub`, `update-initramfs -u -k all` (verificando `/etc/zfs/zpool.cache`), e mette la entry con **GPT `PARTUUID` di SATA `part2`** prima nel `BootOrder` UEFI.
- **Gate Bloccante 4 (Pre-Reboot)**:
  - `pvs` mostra **solo** SATA `part3` in `VG pve` (zero PV su `nvme0n1`).
  - `findmnt -no SOURCE /boot/efi` punta a SATA `part2`; `mount -a` passa senza errori.
  - `/boot/efi/EFI/proxmox/grub.cfg` e `/boot/efi/EFI/BOOT/BOOTX64.EFI` esistono.
  - `efibootmgr -v` ha come prima voce in `BootOrder` la entry corrispondente al `PARTUUID` di SATA `part2`.
  - `/etc/zfs/zpool.cache` contiene `zfs-sata`.
  - Zero errori ATA/AHCI reset in `dmesg`.

### Fase 5 — Singolo Riavvio e Verifica Deterministica Boot da SATA
> [!IMPORTANT]
> **Gate di conferma utente obbligatorio** prima del riavvio (unico downtime completo dell'host: ~2 minuti per `pve-fw`, `opnsense` e `mcp-host`).

```bash
# Dopo conferma utente:
ssh -o BatchMode=yes root@192.168.100.2 "reboot"
# Al rientro online (~2 min):
scripts/pve-fw/migrate-pve-fw-to-sata.sh verify-boot
```
- **Gate Bloccante 5 (Post-Reboot — OBBLIGATORIO prima di toccare l'NVMe)**:
  - **`BootCurrent` in `efibootmgr -v` contiene esattamente il GPT `PARTUUID` di SATA `part2`** (dimostrazione certa del boot UEFI da Crucial SATA, zero falsi positivi da NVMe EFI!).
  - `findmnt -no SOURCE /boot/efi` è SATA `part2`.
  - `pvs` mostra solo SATA `part3`.
  - `lsblk -no MOUNTPOINTS /dev/nvme0n1` è completamente vuoto (zero mount/holder sull'NVMe).
  - `zpool status zfs-sata` è `ONLINE`.
  - `/sys/module/zfs/parameters/zfs_arc_max` vale `1073741824`.
  - `0000:00:17.0/power/control` è `on` e zero errori ATA/AHCI reset in `dmesg`.
  - `pvecm status` riporta `Quorate: Yes` (`Total votes: 3`).
  - `VM 100` (`opnsense`) e `VM 101` (`mcp-host`) sono `running` e la rete LAN/WAN è operativa.

### Fase 6 — Wipe NVMe, Creazione Pool `zfs-nvme`, Ritorno VM/CT su NVMe e Pulizia
> [!CAUTION]
> **Gate di conferma utente obbligatorio** prima di azzerare `/dev/nvme0n1`.

```bash
# Esegue automaticamente verify-boot prima di azzerare l'NVMe
scripts/pve-fw/migrate-pve-fw-to-sata.sh create-zfs-nvme --confirm-wipe-nvme
scripts/pve-fw/migrate-pve-fw-to-sata.sh move-vms-to-nvme
# (Solo se necessario per efidisk0 di VM 100, dopo conferma utente:)
# scripts/pve-fw/migrate-pve-fw-to-sata.sh move-vms-to-nvme --allow-opnsense-brief-stop
scripts/pve-fw/migrate-pve-fw-to-sata.sh cleanup
```
- **Azioni**:
  - Azzera `nvme0n1` (`wipefs -a` + `sgdisk --zap-all`), crea pool `zfs-nvme` su `/dev/disk/by-id/nvme-SSDPEMKF512G8_NVMe_INTEL_512GB_BTHP9525074Q512C`, verifica `/etc/zfs/zpool.cache`, e registra `local-zfs-nvme`.
  - Riporta `VM 100`, `VM 101` (+ `ide2` cloudinit) e `CT 102` su `local-zfs-nvme` (`--delete 1`).
  - Verifica `zfs-sata` 100% vuoto e zero `unused*`/`[PENDING]`, rimuove le vecchie entry UEFI dell'NVMe (verificando che il PARTUUID non coincida mai con quello del SATA), aggiorna `initramfs` e stampa il report finale.
- **Gate Bloccante 6 (Chiusura)**:
  - `zpool status` mostra sia `zfs-nvme` sia `zfs-sata` `ONLINE` con 0 errori.
  - `zfs list -r zfs-nvme` contiene tutti i volumi di `100`, `101`, `102`; `zfs list -r zfs-sata` è vuoto.
  - `VM 100` e `VM 101` `running`, Internet/DNS/MCP operativi, `pvecm status` `Quorate: Yes`, RAM libera adeguata, zero errori ATA in `dmesg`.
  - Test backup manuale PBS su `VM 100` o `VM 101` riuscito dal nuovo storage `local-zfs-nvme`.

### Fase 7 — Consolidamento Documentazione (SSoT)
- [x] Censimento hardware iniziale completato il `2026-12-26` (`rete.json` `pve-fw.disks` + `truenas.disks`, [[PVE_FW]], [[TrueNAS]], [[Storage_Registry]]).
- [x] Aggiornare `rete.json` (nota finale su `CT2000MX500SSD1` / `nvme0n1`), [[PVE_FW]] e [[Storage_Registry]] con il layout definitivo post-migrazione (boot SATA + `local-zfs-sata` + `local-zfs-nvme` + `zfs_arc_max=1G` + protezione AHCI `00:17.0` in `pve-idle-power.sh`).
- [x] Archiviare questo piano (`status: archived`, `certified_for_ai: false`, `archived_at: 2026-12-26`).
- [x] Eseguire `python3 scripts/network/validate_network.py && python3 scripts/wiki/build_wiki_context.py`.

---

## 3. Piano di Rollback

| Punto di Fallimento | Stato Dischi | Procedura di Ripristino |
| :--- | :--- | :--- |
| **Fasi 1–3** (prima di `pvmove-root`) | `pve/root` e boot ancora intatti su NVMe | Rimuovere `local-zfs-sata` / `zpool destroy zfs-sata` (dopo aver riportato eventuali VM su `local-lvm`). Nessun impatto sul boot. |
| **Fase 4** (`pvmove` interrotto a metà) | LVM `pvmove` è crash-safe (mirror temporaneo `pvmove0`) | Rieseguire `migrate-pve-fw-to-sata.sh pvmove-root` per completare oppure `pvmove --abort` per tornare su `nvme0n1p3` senza perdita dati. |
| **Fase 5** (`verify-boot` fallisce o mancato boot da SATA) | `pve/root` intatto su SATA `part3`, NVMe **non ancora cancellato** | Se `BootCurrent` era ancora l'NVMe: sistemare `efibootmgr -o` / `grub-install` sul SATA e riavviare di nuovo prima di Fase 6. Se non fa boot: Boot Menu MSI (`F11`) → `UEFI OS` sul Crucial SATA (o vecchia entry NVMe, che avvia comunque `pve/root` su SATA via FS UUID). |
| **Catastrofe totale** | Backup freschi Fase 1 su `pbs` + Mac Studio | Reinstallare Proxmox sul Crucial SATA, ripristinare `/etc/pve` e `/etc/network/interfaces` da `/Users/olindo/devices-backup/proxmox-cluster-config/` (vedi [[Node_Maintenance]]) e ripristinare VM `100`, `101`, `102` da `pbs`. |

---

## 💾 Stato di Ripristino (AI Save-State)
- **Fase Attiva**: Completato e archiviato (`2026-12-26`)
- **Ultima Azione Completata**: Migrazione integrale completata con successo — `BootCurrent: 0000` su Crucial SATA `part2`, `VG pve` su `/dev/sda3`, `zfs-sata` (`local-zfs-sata`, `1.64T` liberi) vuoto e pulito, `zfs-nvme` (`local-zfs-nvme`) con `VM 100`, `VM 101` (+ `ide2` cloudinit) e `CT 102`, `zfs_arc_max=1G` live+persistente, protezione AHCI `00:17.0`, `UDMA_CRC_Error_Count=3852` invariato, backup PBS post-migrazione riuscito e SSoT aggiornati.
- **Prossimo Passo Operativo**: Nessuno (piano archiviato).
- **Blocchi/Decisioni Pendenti**: Nessuno.
