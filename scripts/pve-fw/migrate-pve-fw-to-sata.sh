#!/usr/bin/env bash
# ==============================================================================
# Modular, idempotent SSH migration script for pve-fw (Red Team hardened):
#   NVMe (LVM/ext4 + local-lvm) -> Crucial 2TB SATA (EFI + 127G LVM + ZFS)
#                                + Intel 512GB NVMe (full ZFS)
#
# Designed to be orchestrated step-by-step by Antigravity from Mac Studio.
# Every subcommand is atomic, fail-fast (set -euo pipefail), and includes
# pre-checks and post-verification gates.
#
# Plan SSoT: wiki/plans/pve-fw-sata-nvme-zfs-migration.md
# ==============================================================================

set -euo pipefail

PVE_HOST="${PVE_HOST:-192.168.100.2}"
PVE_USER="${PVE_USER:-root}"
SSH_OPTS=(
  -o BatchMode=yes
  -o ConnectTimeout=10
  -o ServerAliveInterval=15
  -o ServerAliveCountMax=8
  -o StrictHostKeyChecking=accept-new
)

NVME_BY_ID_DEFAULT="/dev/disk/by-id/nvme-SSDPEMKF512G8_NVMe_INTEL_512GB_BTHP9525074Q512C"
OLD_NVME_EFI_PARTUUID="d5002601-59f8-4f6a-b32e-c60ecd2fbca4"
AHCI_PCI_DEV="0000:00:17.0"
BACKUP_DIR="/Users/olindo/devices-backup/proxmox-cluster-config"

SATA_POOL="zfs-sata"
SATA_STORAGE="local-zfs-sata"
NVME_POOL="zfs-nvme"
NVME_STORAGE="local-zfs-nvme"
ZFS_ARC_MAX_BYTES="1073741824" # 1.0 GiB

# Optional overrides via CLI flags
SATA_DISK_OVERRIDE=""
DRY_RUN=0
CONFIRM_PARTITION_SATA=0
CONFIRM_WIPE_NVME=0
ALLOW_OPNSENSE_BRIEF_STOP=0
SKIP_PBS=0

log()  { printf '[%s] [INFO]  %s\n' "$(date +%H:%M:%S)" "$*"; }
warn() { printf '[%s] [WARN]  %s\n' "$(date +%H:%M:%S)" "$*" >&2; }
err()  { printf '[%s] [ERROR] %s\n' "$(date +%H:%M:%S)" "$*" >&2; exit 1; }

remote() {
  ssh "${SSH_OPTS[@]}" "${PVE_USER}@${PVE_HOST}" bash -s -- "$@"
}

usage() {
  cat <<'EOF'
Usage: migrate-pve-fw-to-sata.sh <subcommand> [options]

Subcommands (run in order):
  status             Read-only snapshot of disks, LVM, ZFS, UEFI boot, AHCI PM, VMs and cluster
  preflight          Detect Crucial SATA disk (bus=sata), check SMART, dmesg ATA, binaries & safety guards
  backup             Backup /etc/pve + local /etc to Mac Studio (verified tar -tzf) + PBS backup of 100/101/102
  harden-sata-pm     Exclude SATA AHCI (00:17.0 / 0x0106*) from Runtime PM auto in pve-idle-power.sh + apply live
  partition-sata     Partition Crucial SATA (1M BIOS, 1G EFI, 127G LVM, rest ZFS) [--dry-run | --confirm-partition-sata]
  create-zfs-sata    Apply live zfs_arc_max=1G, create zfs-sata on SATA part4, verify zpool.cache, add local-zfs-sata
  move-vms-to-sata   Move VM 100 (scsi0 online; efidisk0 online or brief stop), VM 101 (scsi0 online + brief stop for ide2 cloudinit), CT 102 -> local-zfs-sata
  remove-local-lvm   Verify zero refs/unused/PENDING, remove local-lvm, lvremove pve/data + hidden lvol0_pmspare
  pvmove-root        pvcreate SATA part3, vgextend pve, online pvmove root+swap (resumable), vgreduce+pvremove NVMe
  install-grub-efi   Switch /boot/efi to SATA part2, debconf extra-removable, grub-install (--bootloader-id=proxmox --force-extra-removable), update-grub/initramfs, set BootOrder by PARTUUID
  verify-boot        POST-REBOOT GATE: verify BootCurrent==SATA PARTUUID, /boot/efi==SATA, LVM==SATA, NVMe unused, ZFS/ARC/AHCI/VMs/quorum OK
  create-zfs-nvme    (Runs verify-boot) Wipe NVMe, create zfs-nvme, verify zpool.cache, add local-zfs-nvme [--confirm-wipe-nvme]
  move-vms-to-nvme   Move VM 100, VM 101 (+ ide2 cloudinit), CT 102 from local-zfs-sata -> local-zfs-nvme
  cleanup            Verify zfs-sata empty & zero unused/PENDING, remove stale NVMe UEFI boot entries, update-initramfs, final report

Options:
  --sata-disk <path>          Explicit /dev/disk/by-id/ata-... path (overrides auto-detection)
  --dry-run                   Preview actions without modifying disk (for partition-sata)
  --confirm-partition-sata    Required safety flag for partition-sata
  --confirm-wipe-nvme         Required safety flag for create-zfs-nvme
  --allow-opnsense-brief-stop Allow ~15-20s graceful shutdown/start of VM 100 ONLY if live move of 4M pflash efidisk0 is rejected by QEMU
  --skip-pbs                  Skip PBS backup in 'backup' (only if PBS/TrueNAS is intentionally offline)
  -h, --help                  Show this help
EOF
}

# Resolve Crucial SATA /dev/disk/by-id/ata-... path on remote host.
# Strictly requires TYPE=disk AND TRAN=sata (excludes USB WD My Passport /dev/sda).
detect_sata_by_id() {
  if [[ -n "$SATA_DISK_OVERRIDE" ]]; then
    remote "$SATA_DISK_OVERRIDE" <<'EOF'
set -euo pipefail
TARGET="$1"
[[ -b "$TARGET" ]] || { echo "Specified SATA disk does not exist: $TARGET" >&2; exit 1; }
REAL="$(readlink -f "$TARGET")"
TRAN="$(lsblk -dnpo TRAN "$REAL" | tr -d '[:space:]')"
TYPE="$(lsblk -dnpo TYPE "$REAL" | tr -d '[:space:]')"
[[ "$TYPE" == "disk" && "$TRAN" == "sata" ]] \
  || { echo "Refusing $TARGET ($REAL): type='$TYPE' tran='$TRAN', expected disk/sata" >&2; exit 1; }
echo "$TARGET"
EOF
    return
  fi

  remote <<'EOF'
set -euo pipefail
CANDIDATES=()
while IFS= read -r line; do
  eval "$line"
  [[ "${TYPE:-}" == "disk" ]] || continue
  [[ "${TRAN:-}" == "sata" ]] || continue
  byid=""
  for link in /dev/disk/by-id/ata-*; do
    [[ -L "$link" ]] || continue
    [[ "$link" == *-part* ]] && continue
    if [[ "$(readlink -f "$link")" == "${NAME}" ]]; then
      byid="$link"
      break
    fi
  done
  [[ -n "$byid" ]] && CANDIDATES+=("$byid")
done < <(lsblk -dPpo NAME,TYPE,TRAN,SIZE,MODEL,SERIAL)

if [[ ${#CANDIDATES[@]} -eq 0 ]]; then
  echo "NO_SATA_DISK_FOUND" >&2
  exit 2
elif [[ ${#CANDIDATES[@]} -gt 1 ]]; then
  echo "MULTIPLE_SATA_DISKS_FOUND: ${CANDIDATES[*]}" >&2
  echo "Pass --sata-disk /dev/disk/by-id/ata-... explicitly." >&2
  exit 3
fi

echo "${CANDIDATES[0]}"
EOF
}

cmd_status() {
  log "Reading live state from ${PVE_USER}@${PVE_HOST}..."
  remote "$AHCI_PCI_DEV" <<'EOF'
set -euo pipefail
AHCI="$1"
echo "=== DISKS (lsblk) ==="
lsblk -o NAME,TRAN,SIZE,TYPE,FSTYPE,PARTLABEL,MOUNTPOINTS,MODEL,SERIAL
echo "=== BY-ID (ata / nvme) ==="
ls -la /dev/disk/by-id/ | grep -E "ata-|nvme-" | grep -v "eui\." || true
echo "=== LVM (pvs / lvs -a) ==="
pvs -o pv_name,vg_name,pv_size,pv_used,pv_free
lvs -a -o lv_name,vg_name,lv_size,pool_lv,data_percent,devices
echo "=== ZFS ==="
zpool status 2>&1 || true
zfs list 2>&1 || true
ls -la /etc/zfs/zpool.cache 2>&1 || true
echo "=== PVE STORAGE ==="
pvesm status
echo "=== UEFI / FSTAB ==="
findmnt -o TARGET,SOURCE,FSTYPE,UUID /
findmnt -o TARGET,SOURCE,FSTYPE,UUID /boot/efi || true
efibootmgr -v
cat /etc/fstab
echo "=== ZFS ARC & AHCI PM ==="
cat /etc/modprobe.d/zfs.conf 2>/dev/null || echo "no zfs.conf"
cat /sys/module/zfs/parameters/zfs_arc_max 2>/dev/null || true
printf 'AHCI %s power/control: %s\n' "$AHCI" "$(cat "/sys/bus/pci/devices/${AHCI}/power/control" 2>/dev/null || echo unknown)"
echo "=== VMs / CTs / CLUSTER / RAM ==="
qm list
pct list
pvecm status | grep -E "Quorate:|Total votes:|Nodes:"
free -h
EOF
}

cmd_preflight() {
  log "Running preflight checks on ${PVE_HOST}..."
  local sata_by_id
  if ! sata_by_id="$(detect_sata_by_id)"; then
    err "Could not uniquely detect the Crucial 2TB SATA SSD on bus=sata. Is it physically installed and visible in BIOS/Linux?"
  fi
  log "Detected SATA disk: ${sata_by_id}"

  remote "$sata_by_id" "$NVME_BY_ID_DEFAULT" "$AHCI_PCI_DEV" <<'EOF'
set -euo pipefail
SATA_BY_ID="$1"
NVME_BY_ID="$2"
AHCI="$3"
SATA_REAL="$(readlink -f "$SATA_BY_ID")"
NVME_REAL="$(readlink -f "$NVME_BY_ID")"

echo "--- 1. Required tools ---"
for bin in sgdisk partx udevadm mkfs.vfat blkid grub-install update-grub update-initramfs efibootmgr debconf-set-selections zpool zfs pvesm qm pct pvmove pvcreate vgextend vgreduce pvremove lvremove wipefs vzdump findmnt lsblk smartctl strings; do
  command -v "$bin" >/dev/null || { echo "MISSING tool: $bin" >&2; exit 1; }
done
echo "All required binaries present."

echo "--- 2. UEFI, ZFS service & Cluster quorum ---"
[[ -d /sys/firmware/efi ]] || { echo "Host is NOT booted in UEFI mode!" >&2; exit 1; }
pvecm status | grep -q "Quorate:.*Yes" || { echo "Cluster is NOT quorate!" >&2; exit 1; }
systemctl is-enabled zfs-import-cache >/dev/null || { echo "zfs-import-cache.service is NOT enabled!" >&2; exit 1; }
echo "UEFI active, zfs-import-cache enabled, cluster quorate."

echo "--- 3. Disk identity, size & SMART ---"
[[ -b "$NVME_BY_ID" ]] || { echo "Expected NVMe not found: $NVME_BY_ID" >&2; exit 1; }
[[ "$SATA_REAL" != "$NVME_REAL" ]] || { echo "SATA and NVMe resolved to the same device!" >&2; exit 1; }
SATA_BYTES="$(blockdev --getsize64 "$SATA_REAL")"
SATA_GIB="$((SATA_BYTES / 1024 / 1024 / 1024))"
echo "SATA: $SATA_BY_ID -> $SATA_REAL (${SATA_GIB} GiB)"
echo "NVMe: $NVME_BY_ID -> $NVME_REAL"
(( SATA_GIB >= 1500 )) || { echo "SATA disk (${SATA_GIB} GiB) is smaller than expected 2TB Crucial (~1863 GiB)!" >&2; exit 1; }

smartctl -iH "$SATA_REAL" | grep -E "Model Family|Device Model|Serial Number|Firmware Version|User Capacity|overall-health" || true
smartctl -H "$SATA_REAL" | grep -qiE "PASSED|OK" || { echo "SMART health check did NOT pass on $SATA_REAL!" >&2; exit 1; }

echo "--- 4. SATA usage & dmesg ATA error check ---"
lsblk -o NAME,TRAN,SIZE,TYPE,FSTYPE,PARTLABEL,MOUNTPOINTS,MODEL,SERIAL "$SATA_REAL"
if lsblk -no MOUNTPOINTS "$SATA_REAL" | grep -qE '\S'; then
  echo "WARNING: SATA disk currently has mounted partitions (OK only if resuming after partition-sata/install-grub-efi)."
fi
ATA_ERRS="$(dmesg | grep -iE 'COMRESET failed|ata[0-9]+\..*(exception Emask|failed command|resetting link)' | tail -n 10 || true)"
if [[ -n "$ATA_ERRS" ]]; then
  echo "WARNING: ATA/AHCI errors detected in dmesg:" >&2
  echo "$ATA_ERRS" >&2
else
  echo "Zero ATA/AHCI reset errors in dmesg."
fi
printf 'Current AHCI %s power/control: %s\n' "$AHCI" "$(cat "/sys/bus/pci/devices/${AHCI}/power/control" 2>/dev/null || echo unknown)"

echo "--- 5. PBS status ---"
pvesm status -storage pbs || echo "WARNING: PBS storage is not active right now."
EOF
  log "Preflight PASSED. Target SATA disk: ${sata_by_id}"
}

cmd_backup() {
  local ts
  ts="$(date +%Y%m%d-%H%M%S)"
  mkdir -p "${BACKUP_DIR}/global" "${BACKUP_DIR}/pve-fw"

  log "Backing up /etc/pve and local host configs to ${BACKUP_DIR}..."
  remote "$ts" <<'EOF'
set -euo pipefail
TS="$1"
tar -czf "/tmp/proxmox_cluster_backup_${TS}.tar.gz" --exclude='/etc/pve/priv/authorized_keys' /etc/pve

LOCAL_FILES=()
for f in \
  /etc/hostname /etc/hosts /etc/network/interfaces /etc/resolv.conf /etc/fstab \
  /etc/modprobe.d/zfs.conf /etc/default/grub \
  /etc/systemd/system/pve-idle-power.service /usr/local/sbin/pve-idle-power.sh; do
  [[ -e "$f" ]] && LOCAL_FILES+=("$f")
done
(( ${#LOCAL_FILES[@]} > 0 )) || { echo "No local config files found to back up!" >&2; exit 1; }
tar -czf "/tmp/pve-fw_local_etc_${TS}.tar.gz" "${LOCAL_FILES[@]}"
ls -lh "/tmp/proxmox_cluster_backup_${TS}.tar.gz" "/tmp/pve-fw_local_etc_${TS}.tar.gz"
EOF

  scp "${SSH_OPTS[@]}" "${PVE_USER}@${PVE_HOST}:/tmp/proxmox_cluster_backup_${ts}.tar.gz" "${BACKUP_DIR}/global/"
  scp "${SSH_OPTS[@]}" "${PVE_USER}@${PVE_HOST}:/tmp/pve-fw_local_etc_${ts}.tar.gz" "${BACKUP_DIR}/pve-fw/"
  remote "$ts" <<'EOF'
rm -f "/tmp/proxmox_cluster_backup_$1.tar.gz" "/tmp/pve-fw_local_etc_$1.tar.gz"
EOF

  # Verify tarball integrity locally on Mac Studio (M2)
  tar -tzf "${BACKUP_DIR}/global/proxmox_cluster_backup_${ts}.tar.gz" >/dev/null
  tar -tzf "${BACKUP_DIR}/pve-fw/pve-fw_local_etc_${ts}.tar.gz" >/dev/null
  ls -lh "${BACKUP_DIR}/global/proxmox_cluster_backup_${ts}.tar.gz" "${BACKUP_DIR}/pve-fw/pve-fw_local_etc_${ts}.tar.gz"

  if [[ "$SKIP_PBS" -eq 1 ]]; then
    warn "Skipping PBS backups (--skip-pbs)."
    return 0
  fi

  log "Running fresh PBS backups for VM 100 (opnsense), VM 101 (mcp-host), CT 102 (antigravity)..."
  remote <<'EOF'
set -euo pipefail
pvesm status -storage pbs | awk 'NR==2 && $3=="active" {ok=1} END {exit ok?0:1}' \
  || { echo "PBS storage is not active! Start TrueNAS/PBS or pass --skip-pbs." >&2; exit 1; }
for id in 100 101 102; do
  echo ">>> vzdump $id -> pbs"
  vzdump "$id" --storage pbs --mode snapshot --notes-template "{{guestname}}-pre-sata-migration"
done
EOF
  log "Backup Gate PASSED."
}

cmd_harden_sata_pm() {
  log "Hardening SATA AHCI (${AHCI_PCI_DEV}) Runtime PM & ALPM in /usr/local/sbin/pve-idle-power.sh (no BIOS changes)..."
  remote "$AHCI_PCI_DEV" <<'EOF'
set -euo pipefail
AHCI="$1"
SCRIPT="/usr/local/sbin/pve-idle-power.sh"
MARKER="# SATA AHCI protection (pve-fw boot/ZFS stability)"

[[ -f "$SCRIPT" ]] || { echo "Missing $SCRIPT" >&2; exit 1; }
[[ -f "${SCRIPT}.pre-sata-migration.bak" ]] || cp -a "$SCRIPT" "${SCRIPT}.pre-sata-migration.bak"

if grep -qF "$MARKER" "$SCRIPT"; then
  echo "SATA AHCI protection already present in $SCRIPT."
else
  cat >> "$SCRIPT" <<'PATCH'

# SATA AHCI protection (pve-fw boot/ZFS stability)
# Keep Intel Alder Lake-S SATA AHCI controller (00:17.0 / class 0x0106*) in D0 ('on')
# and SATA ALPM in max_performance to prevent Crucial SSD COMRESET/link resets on root & ZFS.
for dev in /sys/bus/pci/devices/*; do
  [ -d "$dev" ] || continue
  cls=$(cat "$dev/class" 2>/dev/null || echo "")
  case "$cls" in
    0x0106*)
      [ -w "$dev/power/control" ] && echo "on" > "$dev/power/control" 2>/dev/null || true
      ;;
  esac
done
for pol in /sys/class/scsi_host/host*/link_power_management_policy; do
  [ -w "$pol" ] && echo "max_performance" > "$pol" 2>/dev/null || true
done
PATCH
  chmod 0755 "$SCRIPT"
  echo "Appended SATA AHCI protection block to $SCRIPT."
fi

# Apply immediately
"$SCRIPT"

echo "=== GATE VERIFICATION: AHCI POWER MANAGEMENT ==="
CUR_PM="$(cat "/sys/bus/pci/devices/${AHCI}/power/control")"
printf 'AHCI %s power/control = %s\n' "$AHCI" "$CUR_PM"
[[ "$CUR_PM" == "on" ]] || { echo "Expected AHCI power/control=on, got $CUR_PM" >&2; exit 1; }
grep -H . /sys/class/scsi_host/host*/link_power_management_policy
EOF
  log "harden-sata-pm PASSED."
}

cmd_partition_sata() {
  local sata_by_id
  sata_by_id="$(detect_sata_by_id)"
  log "Target SATA disk: ${sata_by_id}"

  if [[ "$DRY_RUN" -eq 1 ]]; then
    log "[DRY-RUN] Would partition ${sata_by_id} with GPT:"
    log "  part1 (pve-bios):     1 MiB   (ef02)"
    log "  part2 (pve-efi):      1 GiB   (ef00, FAT32 label PVE-EFI)"
    log "  part3 (pve-lvm):    127 GiB   (8e00, LVM PV for VG pve)"
    log "  part4 (pve-zfs-sata): rest    (bf00, ~1.73 TiB ZFS pool zfs-sata)"
    remote "$sata_by_id" <<'EOF'
set -euo pipefail
lsblk -o NAME,TRAN,SIZE,TYPE,FSTYPE,PARTLABEL,MOUNTPOINTS,MODEL,SERIAL "$(readlink -f "$1")"
EOF
    return 0
  fi

  [[ "$CONFIRM_PARTITION_SATA" -eq 1 ]] || err "Refusing destructive partitioning without --confirm-partition-sata (use --dry-run to inspect first)."

  remote "$sata_by_id" <<'EOF'
set -euo pipefail
SATA_BY_ID="$1"
SATA_REAL="$(readlink -f "$SATA_BY_ID")"

# Idempotency check: if our 4 expected partlabels already exist on this disk, skip partitioning
LABELS="$(lsblk -no PARTLABEL "$SATA_REAL" | tr '\n' ' ')"
if [[ "$LABELS" == *"pve-bios"* && "$LABELS" == *"pve-efi"* && "$LABELS" == *"pve-lvm"* && "$LABELS" == *"pve-zfs-sata"* ]]; then
  echo "Expected GPT layout (pve-bios, pve-efi, pve-lvm, pve-zfs-sata) already exists on $SATA_REAL. Skipping sgdisk."
else
  if lsblk -no MOUNTPOINTS "$SATA_REAL" | grep -qE '\S'; then
    echo "Refusing to wipe $SATA_REAL: has mounted filesystems!" >&2; exit 1
  fi
  if pvs --noheadings -o pv_name 2>/dev/null | grep -q "^[[:space:]]*${SATA_REAL}"; then
    echo "Refusing to wipe $SATA_REAL: contains active LVM PV!" >&2; exit 1
  fi
  if zpool status -LP 2>/dev/null | grep -q "${SATA_REAL}"; then
    echo "Refusing to wipe $SATA_REAL: contains active ZFS member!" >&2; exit 1
  fi

  echo "Wiping and partitioning $SATA_REAL..."
  wipefs -a "$SATA_REAL"
  sgdisk --zap-all "$SATA_REAL"
  sgdisk \
    -a 1 -n 1:34:2047       -t 1:ef02 -c 1:pve-bios \
    -a 2048 -n 2:2048:+1G   -t 2:ef00 -c 2:pve-efi \
    -n 3:0:+127G            -t 3:8e00 -c 3:pve-lvm \
    -n 4:0:0                -t 4:bf00 -c 4:pve-zfs-sata \
    "$SATA_REAL"
  partx -u "$SATA_REAL" || blockdev --rereadpt "$SATA_REAL"
  udevadm settle
fi

EFI_PART="${SATA_BY_ID}-part2"
[[ -b "$EFI_PART" ]] || { echo "EFI partition missing: $EFI_PART" >&2; exit 1; }
CUR_FSTYPE="$(blkid -s TYPE -o value "$EFI_PART" 2>/dev/null || true)"
CUR_LABEL="$(blkid -s LABEL -o value "$EFI_PART" 2>/dev/null || true)"
if [[ "$CUR_FSTYPE" == "vfat" && "$CUR_LABEL" == "PVE-EFI" ]]; then
  echo "EFI partition $EFI_PART already formatted as vfat (PVE-EFI)."
else
  mkfs.vfat -F32 -n PVE-EFI "$EFI_PART"
  udevadm settle
fi

echo "=== GATE VERIFICATION: SATA PARTITIONS ==="
sgdisk -p "$SATA_REAL"
lsblk -o NAME,SIZE,TYPE,FSTYPE,PARTLABEL,UUID,PARTUUID "$SATA_REAL"
EOF
  log "partition-sata PASSED."
}

cmd_create_zfs_sata() {
  local sata_by_id
  sata_by_id="$(detect_sata_by_id)"

  remote "$sata_by_id" "$SATA_POOL" "$SATA_STORAGE" "$ZFS_ARC_MAX_BYTES" <<'EOF'
set -euo pipefail
SATA_BY_ID="$1"
POOL="$2"
STORAGE="$3"
ARC_MAX="$4"
ZFS_PART="${SATA_BY_ID}-part4"

[[ -b "$ZFS_PART" ]] || { echo "Missing ZFS partition: $ZFS_PART" >&2; exit 1; }

# H2: Apply 1.0 GiB ZFS ARC limit LIVE and persistently BEFORE writing any data to ZFS
printf 'options zfs zfs_arc_max=%s\n' "$ARC_MAX" > /etc/modprobe.d/zfs.conf
if [[ -w /sys/module/zfs/parameters/zfs_arc_max ]]; then
  echo "$ARC_MAX" > /sys/module/zfs/parameters/zfs_arc_max
fi
CUR_ARC="$(cat /sys/module/zfs/parameters/zfs_arc_max)"
[[ "$CUR_ARC" == "$ARC_MAX" ]] || { echo "Failed to apply live zfs_arc_max=$ARC_MAX (got $CUR_ARC)" >&2; exit 1; }
echo "Live zfs_arc_max set to $CUR_ARC bytes (1.0 GiB)."

if zpool list -H -o name "$POOL" >/dev/null 2>&1; then
  echo "ZFS pool $POOL already exists."
else
  zpool create -f \
    -o ashift=12 \
    -o autotrim=on \
    -o cachefile=/etc/zfs/zpool.cache \
    -O compression=lz4 \
    -O atime=off \
    -O xattr=sa \
    -O dnodesize=auto \
    "$POOL" "$ZFS_PART"
fi

# M1: Ensure /etc/zfs/zpool.cache is populated and contains the pool
zpool set cachefile=/etc/zfs/zpool.cache "$POOL"
[[ -s /etc/zfs/zpool.cache ]] || { echo "/etc/zfs/zpool.cache is missing or empty!" >&2; exit 1; }
strings /etc/zfs/zpool.cache | grep -qx "$POOL" || { echo "$POOL not found in /etc/zfs/zpool.cache!" >&2; exit 1; }

if pvesm status -storage "$STORAGE" >/dev/null 2>&1; then
  echo "Proxmox storage $STORAGE already registered."
else
  pvesm add zfspool "$STORAGE" \
    --pool "$POOL" \
    --content images,rootdir \
    --nodes pve-fw \
    --sparse 1 \
    --blocksize 16k
fi

echo "=== GATE VERIFICATION: zfs-sata ==="
zpool status "$POOL"
pvesm status -storage "$STORAGE"
ls -la /etc/zfs/zpool.cache
EOF
  log "create-zfs-sata PASSED."
}

# Helper to move VM 100, VM 101 (+ offline ide2 cloudinit swap), CT 102 to target ZFS storage.
# Incorporates Red Team fixes C1 (VM 101 ide2) and C2 (VM 100 efidisk0 pflash fallback).
move_all_workloads() {
  local target_storage="$1"
  remote "$target_storage" "$ALLOW_OPNSENSE_BRIEF_STOP" <<'EOF'
set -euo pipefail
TARGET="$1"
ALLOW_OPNSENSE_STOP="$2"

pvesm status -storage "$TARGET" | awk 'NR==2 && $3=="active" {ok=1} END {exit ok?0:1}' \
  || { echo "Target storage $TARGET is not active!" >&2; exit 1; }

move_vm_disk_if_needed() {
  local vmid="$1"
  local disk="$2"
  local cur
  cur="$(qm config "$vmid" | awk -F': ' -v d="$disk" '$1==d {print $2}')"
  if [[ -z "$cur" ]]; then
    echo "VM $vmid has no $disk, skipping."
    return 0
  fi
  if [[ "$cur" == "${TARGET}:"* ]]; then
    echo "VM $vmid $disk already on $TARGET ($cur)."
    return 0
  fi
  echo ">>> Moving VM $vmid $disk ($cur) -> $TARGET..."
  qm disk move "$vmid" "$disk" "$TARGET" --delete 1
}

# --- VM 100 (opnsense): move large 40G scsi0 ONLINE first ---
move_vm_disk_if_needed 100 scsi0

# C2: VM 100 efidisk0 (4M OVMF pflash) — try online first, fall back to brief stop only if authorized
CUR_EFI100="$(qm config 100 | awk -F': ' '$1=="efidisk0" {print $2}')"
if [[ -n "$CUR_EFI100" && "$CUR_EFI100" != "${TARGET}:"* ]]; then
  echo ">>> Attempting live move of VM 100 efidisk0 ($CUR_EFI100) -> $TARGET..."
  if ! qm disk move 100 efidisk0 "$TARGET" --delete 1; then
    if [[ "$ALLOW_OPNSENSE_STOP" != "1" ]]; then
      echo "ACTION_REQUIRED: QEMU/PVE rejected online move of VM 100 efidisk0 (4M OVMF pflash)." >&2
      echo "Re-run this subcommand with --allow-opnsense-brief-stop after user confirmation (~15-20s OPNsense stop; OOB 192.168.100.2 stays reachable)." >&2
      exit 42
    fi
    echo ">>> Live move rejected; performing brief graceful shutdown of VM 100 to move 4M efidisk0..."
    WAS_RUNNING_100=0
    qm status 100 | grep -q "status: running" && WAS_RUNNING_100=1
    if [[ "$WAS_RUNNING_100" == "1" ]]; then
      qm shutdown 100 --timeout 60
      for _ in $(seq 1 30); do
        qm status 100 | grep -q "status: stopped" && break
        sleep 2
      done
      qm status 100 | grep -q "status: stopped" || { echo "VM 100 did not stop cleanly!" >&2; exit 1; }
    fi
    qm disk move 100 efidisk0 "$TARGET" --delete 1
    if [[ "$WAS_RUNNING_100" == "1" ]]; then
      qm start 100
      for _ in $(seq 1 20); do
        qm status 100 | grep -q "status: running" && break
        sleep 1
      done
    fi
  fi
else
  echo "VM 100 efidisk0 already on $TARGET."
fi

# --- VM 101 (mcp-host): move large 50G scsi0 ONLINE first ---
move_vm_disk_if_needed 101 scsi0

# C1: VM 101 ide2 (cloudinit) — IDE cannot hot-unplug in QEMU; do brief offline swap (~15-20s)
CUR_IDE2="$(qm config 101 | awk -F': ' '$1=="ide2" {print $2}')"
if [[ "$CUR_IDE2" == "${TARGET}:vm-101-cloudinit"* ]] && ! qm config 101 | grep -q '^\[PENDING\]'; then
  echo "VM 101 ide2 cloudinit already on $TARGET with zero PENDING changes."
else
  echo ">>> Swapping VM 101 ide2 cloudinit -> $TARGET offline (~15-20s mcp-host restart)..."
  WAS_RUNNING_101=0
  qm status 101 | grep -q "status: running" && WAS_RUNNING_101=1
  if [[ "$WAS_RUNNING_101" == "1" ]]; then
    qm shutdown 101 --timeout 60
    for _ in $(seq 1 30); do
      qm status 101 | grep -q "status: stopped" && break
      sleep 2
    done
    qm status 101 | grep -q "status: stopped" || { echo "VM 101 did not stop cleanly!" >&2; exit 1; }
  fi
  # Remove any stale ide2 and recreate on TARGET
  if qm config 101 | grep -q '^ide2:'; then
    qm set 101 --delete ide2
  fi
  qm set 101 --ide2 "${TARGET}:cloudinit"
  if qm config 101 | grep -q '^\[PENDING\]'; then
    echo "ERROR: VM 101 still has [PENDING] changes after offline ide2 swap!" >&2
    qm config 101 >&2
    exit 1
  fi
  if [[ "$WAS_RUNNING_101" == "1" ]]; then
    qm start 101
    for _ in $(seq 1 20); do
      qm status 101 | grep -q "status: running" && break
      sleep 1
    done
  fi
fi

# --- CT 102 (antigravity, stopped): rootfs ---
CUR_ROOTFS="$(pct config 102 | awk -F': ' '$1=="rootfs" {print $2}')"
if [[ "$CUR_ROOTFS" == "${TARGET}:"* ]]; then
  echo "CT 102 rootfs already on $TARGET."
else
  echo ">>> Moving CT 102 rootfs ($CUR_ROOTFS) -> $TARGET..."
  pct move-volume 102 rootfs "$TARGET" --delete 1
fi

echo "=== GATE VERIFICATION: WORKLOAD CONFIGS & STATUS ==="
for id in 100 101; do
  echo "--- VM $id ---"
  qm config "$id" | grep -E "^(efidisk0|scsi0|ide2|unused|name|\[PENDING\])" || true
  if qm config "$id" | grep -qE '^(unused[0-9]+:|\[PENDING\])'; then
    echo "ERROR: VM $id has leftover unused disks or [PENDING] changes!" >&2
    exit 1
  fi
  qm status "$id"
done
echo "--- CT 102 ---"
pct config 102 | grep -E "^(rootfs|hostname):"
pct status 102
EOF
}

cmd_move_vms_to_sata() {
  log "Moving VM 100, VM 101, CT 102 to ${SATA_STORAGE}..."
  move_all_workloads "$SATA_STORAGE"
  log "move-vms-to-sata PASSED."
}

cmd_remove_local_lvm() {
  log "Removing empty local-lvm storage, pve/data thinpool, and hidden lvol0_pmspare (C3)..."
  remote <<'EOF'
set -euo pipefail

# M3: Guard against any remaining local-lvm ref, unused disk, or [PENDING] change
if grep -rn "local-lvm:" /etc/pve/nodes/pve-fw/qemu-server/ /etc/pve/nodes/pve-fw/lxc/ 2>/dev/null; then
  echo "Refusing to remove local-lvm: still referenced by VM/CT configs above!" >&2
  exit 1
fi

if lvs --noheadings -o lv_name pve | grep -qE '^\s*vm-'; then
  echo "Refusing to remove pve/data: vm-* logical volumes still exist in VG pve!" >&2
  lvs -a pve
  exit 1
fi

if pvesm status -storage local-lvm >/dev/null 2>&1; then
  pvesm remove local-lvm
fi

if lvs /dev/pve/data >/dev/null 2>&1; then
  lvremove -y /dev/pve/data
fi

# C3: Remove hidden thin-pool metadata spare LV [lvol0_pmspare] if left behind by LVM
if lvs -a --noheadings -o lv_name pve | tr -d ' []' | grep -qx "lvol0_pmspare"; then
  echo "Removing hidden LVM metadata spare LV pve/lvol0_pmspare..."
  lvremove -y /dev/pve/lvol0_pmspare
fi

echo "=== GATE VERIFICATION: VG pve LVs (lvs -a) ==="
lvs -a -o lv_name,vg_name,lv_size,devices pve
REMAINING="$(lvs -a --noheadings -o lv_name pve | tr -d ' []' | sort | paste -sd, -)"
[[ "$REMAINING" == "root,swap" ]] \
  || { echo "Expected ONLY root,swap in VG pve, found: $REMAINING" >&2; exit 1; }
EOF
  log "remove-local-lvm PASSED."
}

cmd_pvmove_root() {
  local sata_by_id
  sata_by_id="$(detect_sata_by_id)"
  log "Moving VG pve (root + swap) online from NVMe -> ${sata_by_id}-part3..."

  remote "$sata_by_id" "$NVME_BY_ID_DEFAULT" <<'EOF'
set -euo pipefail
SATA_BY_ID="$1"
NVME_BY_ID="$2"
SATA_LVM="${SATA_BY_ID}-part3"
NVME_LVM="$(readlink -f "${NVME_BY_ID}-part3" 2>/dev/null || echo "/dev/nvme0n1p3")"
SATA_LVM_REAL="$(readlink -f "$SATA_LVM")"

[[ -b "$SATA_LVM" ]] || { echo "Missing SATA LVM partition: $SATA_LVM" >&2; exit 1; }

# Guard: ensure only root,swap (or an in-progress pvmove0) exist in VG pve
if lvs /dev/pve/data >/dev/null 2>&1; then
  echo "pve/data still exists! Run remove-local-lvm first." >&2
  exit 1
fi
if lvs -a --noheadings -o lv_name pve | tr -d ' []' | grep -qx "lvol0_pmspare"; then
  echo "Hidden lvol0_pmspare still exists! Run remove-local-lvm first." >&2
  exit 1
fi

if ! pvs --noheadings -o pv_name | grep -qw "$SATA_LVM_REAL"; then
  pvcreate "$SATA_LVM_REAL"
fi
if ! pvs --noheadings -o pv_name,vg_name | awk -v p="$SATA_LVM_REAL" '$1==p && $2=="pve" {ok=1} END {exit ok?0:1}'; then
  vgextend pve "$SATA_LVM_REAL"
fi

# H4: If a previous pvmove is already running (e.g. after SSH reconnect), resume watching it cleanly
if lvs -a --noheadings -o lv_name pve | grep -q "pvmove"; then
  echo ">>> Resuming in-progress pvmove..."
  pvmove -i 10
fi

if pvs --noheadings -o pv_name,vg_name | awk -v p="$NVME_LVM" '$1==p && $2=="pve" {ok=1} END {exit ok?0:1}'; then
  USED_BYTES="$(pvs --noheadings --units b --nosuffix -o pv_used "$NVME_LVM" | tr -d '[:space:]')"
  if [[ "${USED_BYTES:-0}" != "0" ]]; then
    echo ">>> Running online pvmove from $NVME_LVM -> $SATA_LVM_REAL (104 GiB; may take 4-25 min depending on SSD)..."
    pvmove -i 10 "$NVME_LVM" "$SATA_LVM_REAL"
  fi
  echo ">>> Removing $NVME_LVM from VG pve..."
  vgreduce pve "$NVME_LVM"
  pvremove "$NVME_LVM"
else
  echo "NVMe PV $NVME_LVM is already removed from VG pve."
fi

echo "=== GATE VERIFICATION: PVS & LVS ==="
pvs -o pv_name,vg_name,pv_size,pv_used,pv_free
lvs -a -o lv_name,vg_name,lv_size,devices pve
EOF
  log "pvmove-root PASSED."
}

cmd_install_grub_efi() {
  local sata_by_id
  sata_by_id="$(detect_sata_by_id)"
  log "Installing canonical UEFI GRUB (--bootloader-id=proxmox --force-extra-removable) on ${sata_by_id}-part2..."

  remote "$sata_by_id" "$ZFS_ARC_MAX_BYTES" "$SATA_POOL" <<'EOF'
set -euo pipefail
SATA_BY_ID="$1"
ARC_MAX="$2"
SATA_POOL="$3"
SATA_EFI="${SATA_BY_ID}-part2"
SATA_EFI_REAL="$(readlink -f "$SATA_EFI")"

[[ -b "$SATA_EFI" ]] || { echo "Missing SATA EFI partition: $SATA_EFI" >&2; exit 1; }

if pvs --noheadings -o pv_name -S vg_name=pve | grep -q "nvme"; then
  echo "VG pve still has an NVMe PV! Complete pvmove-root first." >&2
  exit 1
fi

NEW_EFI_UUID="$(blkid -s UUID -o value "$SATA_EFI_REAL")"
SATA_EFI_PARTUUID="$(blkid -s PARTUUID -o value "$SATA_EFI_REAL" | tr '[:upper:]' '[:lower:]')"
[[ -n "$NEW_EFI_UUID" && -n "$SATA_EFI_PARTUUID" ]] \
  || { echo "Failed to read UUID/PARTUUID of $SATA_EFI_REAL" >&2; exit 1; }
echo "Target SATA EFI: $SATA_EFI_REAL (UUID=$NEW_EFI_UUID PARTUUID=$SATA_EFI_PARTUUID)"

# Ensure zfs_arc_max=1G & zpool.cache are both intact before update-initramfs
printf 'options zfs zfs_arc_max=%s\n' "$ARC_MAX" > /etc/modprobe.d/zfs.conf
zpool set cachefile=/etc/zfs/zpool.cache "$SATA_POOL"
[[ -s /etc/zfs/zpool.cache ]] && strings /etc/zfs/zpool.cache | grep -qx "$SATA_POOL" \
  || { echo "$SATA_POOL missing from /etc/zfs/zpool.cache!" >&2; exit 1; }

# Switch /boot/efi mount to SATA EFI partition
CUR_EFI_SRC="$(findmnt -no SOURCE /boot/efi 2>/dev/null || true)"
if [[ "$CUR_EFI_SRC" != "$SATA_EFI_REAL" ]]; then
  if mountpoint -q /boot/efi; then
    umount /boot/efi
  fi
  cp -a /etc/fstab "/etc/fstab.bak.$(date +%Y%m%d-%H%M%S)"
  sed -i -E "s|^UUID=[0-9A-Fa-f-]+[[:space:]]+/boot/efi[[:space:]]+vfat|UUID=${NEW_EFI_UUID} /boot/efi vfat|" /etc/fstab
  systemctl daemon-reload
  mount /boot/efi
fi

MOUNTED_EFI="$(findmnt -no SOURCE /boot/efi)"
[[ "$MOUNTED_EFI" == "$SATA_EFI_REAL" ]] || { echo "/boot/efi is mounted from $MOUNTED_EFI, expected $SATA_EFI_REAL!" >&2; exit 1; }

# C4: Persist --force-extra-removable in debconf so future apt upgrades keep /EFI/BOOT/BOOTX64.EFI in sync
echo "grub-efi-amd64 grub-efi-amd64/force_efi_extra_removable boolean true" | debconf-set-selections

# C4: Canonical --bootloader-id=proxmox + --force-extra-removable
grub-install --target=x86_64-efi --efi-directory=/boot/efi --bootloader-id=proxmox --force-extra-removable --recheck
update-grub
update-initramfs -u -k all

# Place the UEFI entry matching SATA part2 GPT PARTUUID FIRST in BootOrder
SATA_BOOTNUM="$(efibootmgr -v | awk -v pu="$SATA_EFI_PARTUUID" 'tolower($0) ~ pu {sub(/^Boot/,"",$1); sub(/\*$/,"",$1); print $1; exit}')"
[[ -n "$SATA_BOOTNUM" ]] || { echo "No UEFI BootEntry found matching SATA EFI PARTUUID $SATA_EFI_PARTUUID!" >&2; efibootmgr -v >&2; exit 1; }
CUR_ORDER="$(efibootmgr | awk -F': ' '/^BootOrder:/ {print $2}')"
CLEAN_ORDER="$(echo "$CUR_ORDER" | tr ',' '\n' | grep -vx "$SATA_BOOTNUM" | paste -sd, -)"
efibootmgr -o "${SATA_BOOTNUM}${CLEAN_ORDER:+,${CLEAN_ORDER}}" >/dev/null

echo "=== GATE VERIFICATION: PRE-REBOOT BOOTLOADER ==="
findmnt -o TARGET,SOURCE,FSTYPE,UUID /boot/efi
grep "/boot/efi" /etc/fstab
mount -a
cat /boot/efi/EFI/proxmox/grub.cfg
ls -la /boot/efi/EFI/BOOT/ /boot/efi/EFI/proxmox/
efibootmgr -v
EOF
  log "install-grub-efi PASSED. Ready for single reboot of pve-fw!"
}

cmd_verify_boot() {
  local sata_by_id
  sata_by_id="$(detect_sata_by_id)"
  log "Running POST-REBOOT verification gate (including BootCurrent PARTUUID check) on ${PVE_HOST}..."

  remote "$sata_by_id" "$NVME_BY_ID_DEFAULT" "$SATA_POOL" "$ZFS_ARC_MAX_BYTES" "$AHCI_PCI_DEV" <<'EOF'
set -euo pipefail
SATA_BY_ID="$1"
NVME_BY_ID="$2"
SATA_POOL="$3"
ARC_MAX="$4"
AHCI="$5"

SATA_EFI_REAL="$(readlink -f "${SATA_BY_ID}-part2")"
SATA_LVM_REAL="$(readlink -f "${SATA_BY_ID}-part3")"
NVME_REAL="$(readlink -f "$NVME_BY_ID")"
SATA_EFI_PARTUUID="$(blkid -s PARTUUID -o value "$SATA_EFI_REAL" | tr '[:upper:]' '[:lower:]')"

BOOT_CURRENT="$(efibootmgr -v | awk -F': ' '/^BootCurrent:/ {print $2}' | tr -d '[:space:]')"
BOOT_CURRENT_LINE="$(efibootmgr -v | grep -iE "^Boot${BOOT_CURRENT}\*?" || true)"

FAIL=0
check() {
  local label="$1"
  shift
  if "$@"; then
    printf '[PASS] %s\n' "$label"
  else
    printf '[FAIL] %s\n' "$label" >&2
    FAIL=1
  fi
}

# H1: Deterministic proof firmware booted from Crucial SATA EFI (zero NVMe-EFI false positives)
check "UEFI BootCurrent (Boot${BOOT_CURRENT}) matches SATA part2 PARTUUID (${SATA_EFI_PARTUUID})" \
  bash -c "echo '$BOOT_CURRENT_LINE' | tr '[:upper:]' '[:lower:]' | grep -qF '$SATA_EFI_PARTUUID'"

check "/boot/efi mounted from SATA part2 ($SATA_EFI_REAL)" \
  test "$(findmnt -no SOURCE /boot/efi)" = "$SATA_EFI_REAL"

check "VG pve PV is ONLY SATA part3 ($SATA_LVM_REAL)" \
  test "$(pvs --noheadings -o pv_name -S vg_name=pve | xargs)" = "$SATA_LVM_REAL"

check "Zero mounted filesystems on NVMe ($NVME_REAL)" \
  bash -c "! lsblk -no MOUNTPOINTS '$NVME_REAL' | grep -qE '\S'"

check "ZFS pool $SATA_POOL is ONLINE" \
  bash -c "zpool list -H -o health '$SATA_POOL' | grep -qx ONLINE"

check "Active zfs_arc_max == $ARC_MAX" \
  test "$(cat /sys/module/zfs/parameters/zfs_arc_max)" = "$ARC_MAX"

check "AHCI controller $AHCI power/control == on" \
  test "$(cat "/sys/bus/pci/devices/${AHCI}/power/control")" = "on"

check "Zero ATA/AHCI reset errors in dmesg" \
  bash -c "! dmesg | grep -qiE 'COMRESET failed|ata[0-9]+\..*(exception Emask|failed command|resetting link)'"

check "Corosync cluster is Quorate" \
  bash -c "pvecm status | grep -q 'Quorate:.*Yes'"

check "VM 100 (opnsense) is running" \
  bash -c "qm status 100 | grep -q 'status: running'"

check "VM 101 (mcp-host) is running" \
  bash -c "qm status 101 | grep -q 'status: running'"

echo "--- BootCurrent details ---"
echo "BootCurrent: $BOOT_CURRENT"
echo "$BOOT_CURRENT_LINE"

exit "$FAIL"
EOF
  log "verify-boot GATE PASSED 100%! Confirmed firmware booted from Crucial SATA. Safe for Phase 2 (NVMe ZFS)."
}

cmd_create_zfs_nvme() {
  [[ "$CONFIRM_WIPE_NVME" -eq 1 ]] || err "Refusing to wipe NVMe without --confirm-wipe-nvme."

  log "Enforcing verify-boot gate before touching NVMe..."
  cmd_verify_boot

  log "Wiping NVMe and creating ZFS pool ${NVME_POOL} + storage ${NVME_STORAGE}..."
  remote "$NVME_BY_ID_DEFAULT" "$NVME_POOL" "$NVME_STORAGE" <<'EOF'
set -euo pipefail
NVME_BY_ID="$1"
POOL="$2"
STORAGE="$3"
NVME_REAL="$(readlink -f "$NVME_BY_ID")"

if zpool list -H -o name "$POOL" >/dev/null 2>&1; then
  echo "ZFS pool $POOL already exists."
else
  if lsblk -no MOUNTPOINTS "$NVME_REAL" | grep -qE '\S'; then
    echo "ABORT: NVMe has mounted filesystems!" >&2; exit 1
  fi
  if pvs --noheadings -o pv_name 2>/dev/null | grep -q "nvme"; then
    echo "ABORT: NVMe still listed as an LVM PV!" >&2; exit 1
  fi

  wipefs -a "$NVME_REAL"
  sgdisk --zap-all "$NVME_REAL"
  partx -u "$NVME_REAL" 2>/dev/null || blockdev --rereadpt "$NVME_REAL" || true
  udevadm settle

  zpool create -f \
    -o ashift=12 \
    -o autotrim=on \
    -o cachefile=/etc/zfs/zpool.cache \
    -O compression=lz4 \
    -O atime=off \
    -O xattr=sa \
    -O dnodesize=auto \
    "$POOL" "$NVME_BY_ID"
fi

# M1: Ensure /etc/zfs/zpool.cache contains zfs-nvme
zpool set cachefile=/etc/zfs/zpool.cache "$POOL"
strings /etc/zfs/zpool.cache | grep -qx "$POOL" || { echo "$POOL not found in /etc/zfs/zpool.cache!" >&2; exit 1; }

if pvesm status -storage "$STORAGE" >/dev/null 2>&1; then
  echo "Proxmox storage $STORAGE already registered."
else
  pvesm add zfspool "$STORAGE" \
    --pool "$POOL" \
    --content images,rootdir \
    --nodes pve-fw \
    --sparse 1 \
    --blocksize 16k
fi

echo "=== GATE VERIFICATION: zfs-nvme ==="
zpool status "$POOL"
pvesm status -storage "$STORAGE"
EOF
  log "create-zfs-nvme PASSED."
}

cmd_move_vms_to_nvme() {
  log "Moving VM 100, VM 101, CT 102 back to ${NVME_STORAGE}..."
  move_all_workloads "$NVME_STORAGE"
  log "move-vms-to-nvme PASSED."
}

cmd_cleanup() {
  local sata_by_id
  sata_by_id="$(detect_sata_by_id)"
  log "Running final cleanup and end-to-end verification..."

  remote "$sata_by_id" "$SATA_POOL" "$NVME_POOL" "$OLD_NVME_EFI_PARTUUID" <<'EOF'
set -euo pipefail
SATA_BY_ID="$1"
SATA_POOL="$2"
NVME_POOL="$3"
OLD_PARTUUID="$4"
SATA_EFI_PARTUUID="$(blkid -s PARTUUID -o value "$(readlink -f "${SATA_BY_ID}-part2")" | tr '[:upper:]' '[:lower:]')"

echo "--- 1. Verify zfs-sata is clean (zero child volumes) & zero unused/PENDING in VMs ---"
CHILDREN="$(zfs list -H -o name -r "$SATA_POOL" | tail -n +2 || true)"
if [[ -n "$CHILDREN" ]]; then
  echo "ERROR: Remaining datasets/zvols on $SATA_POOL:" >&2
  echo "$CHILDREN" >&2
  exit 1
fi
for id in 100 101; do
  if qm config "$id" | grep -qE '^(unused[0-9]+:|\[PENDING\])'; then
    echo "ERROR: VM $id has leftover unused disks or [PENDING] changes!" >&2
    qm config "$id" >&2
    exit 1
  fi
done
echo "$SATA_POOL is 100% clean/empty and VM configs are clean."

echo "--- 2. Clean stale NVMe UEFI boot entries (guarded against active SATA PARTUUID) ---"
if [[ "$OLD_PARTUUID" == "$SATA_EFI_PARTUUID" ]]; then
  echo "ABORT: Stale PARTUUID matches active SATA PARTUUID!" >&2
  exit 1
fi
while IFS= read -r bootnum; do
  [[ -n "$bootnum" ]] || continue
  echo "Removing stale NVMe UEFI entry Boot${bootnum}..."
  efibootmgr -b "$bootnum" -B >/dev/null
done < <(efibootmgr -v | awk -v pu="$OLD_PARTUUID" 'tolower($0) ~ pu {sub(/^Boot/,"",$1); sub(/\*$/,"",$1); print $1}')

echo "--- 3. Verify zpool.cache & refresh initramfs ---"
for p in "$SATA_POOL" "$NVME_POOL"; do
  zpool set cachefile=/etc/zfs/zpool.cache "$p"
  strings /etc/zfs/zpool.cache | grep -qx "$p" || { echo "$p missing in zpool.cache!" >&2; exit 1; }
done
update-initramfs -u -k all

echo "=== FINAL REPORT ==="
zpool status
zfs list
pvesm status
qm list
pct list
pvecm status | grep -E "Quorate:|Total votes:"
efibootmgr -v
free -h
EOF
  log "cleanup & final verification PASSED!"
}

# --- Main CLI Dispatch ---
[[ $# -ge 1 ]] || { usage; exit 1; }
SUBCMD="$1"
shift

while [[ $# -gt 0 ]]; do
  case "$1" in
    --sata-disk)                 SATA_DISK_OVERRIDE="${2:?Missing value for --sata-disk}"; shift 2 ;;
    --dry-run)                   DRY_RUN=1; shift ;;
    --confirm-partition-sata)    CONFIRM_PARTITION_SATA=1; shift ;;
    --confirm-wipe-nvme)         CONFIRM_WIPE_NVME=1; shift ;;
    --allow-opnsense-brief-stop) ALLOW_OPNSENSE_BRIEF_STOP=1; shift ;;
    --skip-pbs)                  SKIP_PBS=1; shift ;;
    -h|--help)                   usage; exit 0 ;;
    *)                           err "Unknown option: $1" ;;
  esac
done

case "$SUBCMD" in
  status)           cmd_status ;;
  preflight)        cmd_preflight ;;
  backup)           cmd_backup ;;
  harden-sata-pm)   cmd_harden_sata_pm ;;
  partition-sata)   cmd_partition_sata ;;
  create-zfs-sata)  cmd_create_zfs_sata ;;
  move-vms-to-sata) cmd_move_vms_to_sata ;;
  remove-local-lvm) cmd_remove_local_lvm ;;
  pvmove-root)      cmd_pvmove_root ;;
  install-grub-efi) cmd_install_grub_efi ;;
  verify-boot)      cmd_verify_boot ;;
  create-zfs-nvme)  cmd_create_zfs_nvme ;;
  move-vms-to-nvme) cmd_move_vms_to_nvme ;;
  cleanup)          cmd_cleanup ;;
  -h|--help)        usage ;;
  *)                err "Unknown subcommand: $SUBCMD (use --help)" ;;
esac
