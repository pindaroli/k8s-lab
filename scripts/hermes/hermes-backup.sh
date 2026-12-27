#!/usr/bin/env bash
# Backup orario consistente di Hermes Agent su VM 101 (mcp-host).
# - rsync verso staging escludendo DB SQLite, journal, socket e lock
# - copia consistente dei file *.db tramite API SQLite backup()
# - rotazione locale delle ultime 24 copie orarie (spool con hardlink)
set -euo pipefail

SRC_ROOT="${HERMES_BACKUP_SRC:-/opt/hermes}"
BACKUP_ROOT="${HERMES_BACKUP_ROOT:-/opt/hermes-backup}"
STAGING_DIR="${BACKUP_ROOT}/staging"
HOURLY_DIR="${BACKUP_ROOT}/hourly"
LOCK_FILE="${BACKUP_ROOT}/.backup.lock"
DIAG_DIR="${SRC_ROOT}/HermesMain/profiles/telegram-ro/diag"
DIAG_LOCK="${DIAG_DIR}/.diag.lock"
KEEP_HOURLY=24

mkdir -p "${STAGING_DIR}/HermesMain" "${STAGING_DIR}/common" "${HOURLY_DIR}"

exec 9>"${LOCK_FILE}"
if ! flock -n 9; then
  echo "[hermes-backup] Altro backup già in corso, uscita." >&2
  exit 0
fi

run_rsync_subdir() {
  local subdir="$1"
  rsync -a --delete --numeric-ids \
    --exclude='.env' \
    --exclude='*.db' \
    --exclude='*.db-journal' \
    --exclude='*.db-wal' \
    --exclude='*.db-shm' \
    --exclude='*.sock' \
    --exclude='*.sock.*' \
    --exclude='*.lock' \
    --exclude='gateway-locks/' \
    --exclude='.local/state/hermes/gateway-locks/' \
    "${SRC_ROOT}/${subdir}/" "${STAGING_DIR}/${subdir}/"
}

# 1. rsync file non-SQLite verso staging (esclude .env, DB, journal, WAL/SHM, socket e lock)
for subdir in HermesMain common; do
  if [ -d "${SRC_ROOT}/${subdir}" ]; then
    if [ "${subdir}" = "HermesMain" ] && [ -d "${DIAG_DIR}" ]; then
      # Lock condiviso con il tick/lettori su diag/.diag.lock (creato come olindo:olindo se assente)
      touch "${DIAG_LOCK}"
      (
        flock -s -w 30 8 || {
          echo "[hermes-backup] Timeout acquisizione shared lock su ${DIAG_LOCK}" >&2
          exit 1
        }
        run_rsync_subdir "${subdir}"
      ) 8<"${DIAG_LOCK}"
    else
      run_rsync_subdir "${subdir}"
    fi
  fi
done

# 1b. Bonifica attiva di eventuali .env preesistenti in staging/
find "${STAGING_DIR}" -name '.env' -type f -delete

# 2. Backup consistente dei database SQLite via backup() API nativa Python
python3 - "${SRC_ROOT}" "${STAGING_DIR}" <<'PYEOF'
import os
import sqlite3
import sys
from pathlib import Path

src_root = Path(sys.argv[1])
staging_root = Path(sys.argv[2])

expected_dsts: set[Path] = set()

for subdir in ("HermesMain", "common"):
    base = src_root / subdir
    if not base.is_dir():
        continue
    for dirpath, dirnames, filenames in os.walk(base):
        dirnames[:] = [d for d in dirnames if d != "gateway-locks"]
        for fname in filenames:
            if not fname.endswith(".db"):
                continue
            src = Path(dirpath) / fname
            rel = src.relative_to(src_root)
            dst = staging_root / rel
            dst.parent.mkdir(parents=True, exist_ok=True)
            tmp = dst.with_suffix(dst.suffix + ".tmp")
            if tmp.exists():
                tmp.unlink()
            src_conn = sqlite3.connect(str(src), timeout=30.0)
            dst_conn = sqlite3.connect(str(tmp), timeout=30.0)
            try:
                src_conn.backup(dst_conn)
                dst_conn.commit()
            finally:
                dst_conn.close()
                src_conn.close()
            # Permessi preservati, replace atomico (nuovo inode -> sicuro con hardlink hourly)
            try:
                st = src.stat()
                os.chmod(tmp, st.st_mode & 0o777)
            except OSError:
                pass
            os.replace(tmp, dst)
            expected_dsts.add(dst.resolve())

# Rimuove eventuali *.db rimasti in staging ma eliminati dalla sorgente
for subdir in ("HermesMain", "common"):
    sbase = staging_root / subdir
    if not sbase.is_dir():
        continue
    for dirpath, _, filenames in os.walk(sbase):
        for fname in filenames:
            if fname.endswith(".db"):
                p = (Path(dirpath) / fname).resolve()
                if p not in expected_dsts:
                    p.unlink(missing_ok=True)
PYEOF

# 3. Snapshot orario locale in hourly/ con hardlink sullo snapshot precedente
STAMP="$(date +%Y%m%d-%H%M%S)"
DEST="${HOURLY_DIR}/${STAMP}"
DEST_TMP="${DEST}.tmp"
LATEST="$(find "${HOURLY_DIR}" -mindepth 1 -maxdepth 1 -type d -name '[0-9]*' ! -name '*.tmp' | sort | tail -n 1 || true)"

rm -rf "${DEST_TMP}"
mkdir -p "${DEST_TMP}"
if [ -n "${LATEST}" ] && [ -d "${LATEST}" ]; then
  rsync -a --numeric-ids --link-dest="${LATEST}" "${STAGING_DIR}/" "${DEST_TMP}/"
else
  rsync -a --numeric-ids "${STAGING_DIR}/" "${DEST_TMP}/"
fi
mv "${DEST_TMP}" "${DEST}"

# 4. Rotazione: mantiene solo le ultime KEEP_HOURLY copie
mapfile -t SNAPSHOTS < <(find "${HOURLY_DIR}" -mindepth 1 -maxdepth 1 -type d -name '[0-9]*' ! -name '*.tmp' | sort)
COUNT="${#SNAPSHOTS[@]}"
if [ "${COUNT}" -gt "${KEEP_HOURLY}" ]; then
  REMOVE_COUNT=$((COUNT - KEEP_HOURLY))
  for ((i = 0; i < REMOVE_COUNT; i++)); do
    rm -rf "${SNAPSHOTS[i]}"
  done
fi

echo "[hermes-backup] OK snapshot=${STAMP} (retained=${KEEP_HOURLY})"
