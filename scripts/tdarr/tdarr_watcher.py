#!/usr/bin/python3
"""
Watcher mode-aware per il worker Tdarr sul Mac Studio (MacStudio-Node).
Invocato periodicamente da LaunchAgent (org.pindaroli.tdarr-node) o dagli script go.
"""

import argparse
import fcntl
import os
import signal
import socket
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path

NFS_HOST = "10.10.20.50"
NFS_PORT = 2049
NFS_EXPORT = "10.10.20.50:/mnt/oliraid/arrdata/media"
MOUNT_POINT = "/Volumes/arrdata/media"
TDARR_HOST = "tdarr-api.pindaroli.org"
TDARR_PORT = 8266
FAIL_THRESHOLD = 2
MAX_LOG_BYTES = 10 * 1024 * 1024

HOME = Path("/Users/olindo")
NODE_DIR = HOME / "Applications" / "tdarr-node"
NODE_BIN = NODE_DIR / "Tdarr_Node"
PATCH_JS = NODE_DIR / "patch_axios_errors.js"
LOG_DIR = HOME / "Library" / "Logs"
NODE_LOG = LOG_DIR / "tdarr-node.log"
WATCHER_LOG = LOG_DIR / "tdarr-watcher.log"
STATE_DIR = HOME / ".local" / "state" / "tdarr-node"
PAUSED_FLAG = STATE_DIR / "paused"
FAIL_COUNT_FILE = STATE_DIR / "fail_count"
LAST_ERROR_FILE = STATE_DIR / "last_error"
LOCK_FILE = STATE_DIR / "watcher.lock"
CACHE_DIR = Path("/tmp/tdarr-cache")
UTILS_SH = Path("/Users/olindo/prj/lab/k8s-lab/scripts/infrastructure/utils.sh")
SOPS_AGE_KEY_FILE = "/Users/olindo/.config/sops/age/keys.txt"


def log(msg: str) -> None:
    ts = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    line = f"[{ts}] {msg}"
    print(line, flush=True)
    # Quando lanciato manualmente da CLI (TTY), replica nel file di log del watcher.
    if sys.stdout.isatty():
        try:
            LOG_DIR.mkdir(parents=True, exist_ok=True)
            with open(WATCHER_LOG, "a", encoding="utf-8") as f:
                f.write(line + "\n")
        except OSError:
            pass


def send_telegram(message: str, title: str = "Tdarr Worker") -> None:
    if not UTILS_SH.is_file():
        log(f"WARN: utils.sh non trovato ({UTILS_SH}), notifica Telegram saltata.")
        return
    env = os.environ.copy()
    env.setdefault("SOPS_AGE_KEY_FILE", SOPS_AGE_KEY_FILE)
    env["PATH"] = f"/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin:/sbin:/usr/sbin:{env.get('PATH', '')}"
    try:
        subprocess.run(
            ["/bin/bash", "-c", 'source "$1" && send_telegram "$2" "$3"', "_", str(UTILS_SH), message, title],
            env=env,
            timeout=10,
            check=False,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
    except subprocess.TimeoutExpired:
        log("WARN: timeout invio notifica Telegram (10s).")
    except Exception as exc:
        log(f"WARN: errore invio notifica Telegram: {exc}")


def check_tcp(host: str, port: int, timeout: float = 3.0) -> bool:
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except OSError:
        return False


def is_nfs_mounted() -> bool:
    try:
        res = subprocess.run(["/sbin/mount"], capture_output=True, text=True, timeout=5, check=False)
        for line in res.stdout.splitlines():
            if f" on {MOUNT_POINT} (" in line:
                return True
        return False
    except Exception:
        return False


def mount_nfs() -> tuple[bool, str]:
    if is_nfs_mounted():
        return True, "già montato"
    try:
        res_mkdir = subprocess.run(
            ["/usr/bin/sudo", "-n", "/bin/mkdir", "-p", MOUNT_POINT],
            capture_output=True,
            text=True,
            timeout=10,
            check=False,
        )
        if res_mkdir.returncode != 0:
            return False, f"mkdir fallito: {res_mkdir.stderr.strip() or res_mkdir.stdout.strip()}"

        res_mount = subprocess.run(
            [
                "/usr/bin/sudo",
                "-n",
                "/sbin/mount",
                "-t",
                "nfs",
                "-o",
                "rw,resvport,nolocks,locallocks",
                NFS_EXPORT,
                MOUNT_POINT,
            ],
            capture_output=True,
            text=True,
            timeout=20,
            check=False,
        )
        if res_mount.returncode != 0:
            return False, f"mount NFS fallito: {res_mount.stderr.strip() or res_mount.stdout.strip()}"
        if not is_nfs_mounted():
            return False, "mount NFS terminato con exit 0 ma share non visibile in /sbin/mount"
        return True, "montato"
    except subprocess.TimeoutExpired:
        return False, "timeout durante mount NFS"
    except Exception as exc:
        return False, str(exc)


def get_tdarr_pids() -> list[int]:
    pids: list[int] = []
    try:
        res = subprocess.run(["/bin/ps", "-axo", "pid=,args="], capture_output=True, text=True, timeout=5, check=False)
        for line in res.stdout.splitlines():
            line = line.strip()
            if not line:
                continue
            parts = line.split(None, 1)
            if len(parts) < 2:
                continue
            pid_str, args = parts
            cmd0 = args.split()[0]
            base = os.path.basename(cmd0)
            if base == "Tdarr_Node" and pid_str.isdigit():
                pids.append(int(pid_str))
    except Exception:
        pass
    return pids


def read_fail_count() -> int:
    try:
        return int(FAIL_COUNT_FILE.read_text(encoding="utf-8").strip())
    except Exception:
        return 0


def write_fail_count(count: int) -> None:
    STATE_DIR.mkdir(parents=True, exist_ok=True)
    FAIL_COUNT_FILE.write_text(str(count), encoding="utf-8")


def notify_error_once(error_key: str, message: str) -> None:
    STATE_DIR.mkdir(parents=True, exist_ok=True)
    last = ""
    if LAST_ERROR_FILE.is_file():
        last = LAST_ERROR_FILE.read_text(encoding="utf-8").strip()
    if last != error_key:
        LAST_ERROR_FILE.write_text(error_key, encoding="utf-8")
        log(f"ERROR: {message}")
        send_telegram(f"🔴 {message}")


def clear_last_error() -> None:
    if LAST_ERROR_FILE.is_file():
        try:
            LAST_ERROR_FILE.unlink()
        except OSError:
            pass


def rotate_node_log() -> None:
    if NODE_LOG.is_file() and NODE_LOG.stat().st_size > MAX_LOG_BYTES:
        backup = NODE_LOG.with_suffix(".log.1")
        try:
            NODE_LOG.replace(backup)
            log(f"Log ruotato: {NODE_LOG} -> {backup}")
        except OSError as exc:
            log(f"WARN: rotazione log fallita: {exc}")


def stop_node(reason: str, notify: bool = False, message: str = "") -> bool:
    pids = get_tdarr_pids()
    if not pids:
        return True
    log(f"Arresto Tdarr_Node (PID {pids}): {reason}")
    for pid in pids:
        try:
            os.kill(pid, signal.SIGTERM)
        except ProcessLookupError:
            pass

    deadline = time.time() + 10.0
    while time.time() < deadline:
        if not get_tdarr_pids():
            break
        time.sleep(0.5)

    remaining = get_tdarr_pids()
    if remaining:
        log(f"WARN: Tdarr_Node non risponde a SIGTERM (PID {remaining}), invio SIGKILL.")
        for pid in remaining:
            try:
                os.kill(pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
        time.sleep(0.5)

    write_fail_count(0)
    still_alive = get_tdarr_pids()
    if not still_alive:
        log("Tdarr_Node fermato.")
        if notify and message:
            send_telegram(message)
        return True
    log(f"ERROR: impossibile fermare Tdarr_Node (PID ancora attivi: {still_alive}).")
    return False


def start_node() -> bool:
    if get_tdarr_pids():
        return True
    if not NODE_BIN.is_file() or not os.access(NODE_BIN, os.X_OK):
        notify_error_once("missing_bin", f"Tdarr MacStudio-Node: binario mancante o non eseguibile ({NODE_BIN})")
        return False

    config_path = HOME / "Applications" / "configs" / "Tdarr_Node_Config.json"
    if not config_path.is_file():
        notify_error_once("missing_cfg", f"Tdarr MacStudio-Node: config mancante ({config_path})")
        return False

    ok, detail = mount_nfs()
    if not ok:
        notify_error_once("nfs_mount_fail", f"Tdarr MacStudio-Node: mount NFS fallito ({detail})")
        return False

    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    LOG_DIR.mkdir(parents=True, exist_ok=True)
    rotate_node_log()

    env = os.environ.copy()
    env["PATH"] = f"/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin:/sbin:/usr/sbin:{env.get('PATH', '')}"
    env["HOME"] = str(HOME)
    env["NODE_OPTIONS"] = f"--require {PATCH_JS}"
    env["handbrakePath"] = "/opt/homebrew/bin/HandBrakeCLI"
    env["mkvpropeditPath"] = "/opt/homebrew/bin/mkvpropedit"

    with open(NODE_LOG, "ab") as log_fh:
        proc = subprocess.Popen(
            ["./Tdarr_Node"],
            cwd=str(NODE_DIR),
            env=env,
            stdin=subprocess.DEVNULL,
            stdout=log_fh,
            stderr=subprocess.STDOUT,
            start_new_session=True,
        )

    time.sleep(1.0)
    if proc.poll() is not None:
        notify_error_once("early_exit", f"Tdarr MacStudio-Node terminato subito dopo l'avvio (exit {proc.returncode}).")
        return False

    write_fail_count(0)
    clear_last_error()
    log(f"Tdarr_Node avviato (PID {proc.pid}).")
    send_telegram("🟢 Tdarr MacStudio-Node avviato")
    return True


def run_check_only() -> int:
    nfs_ok = check_tcp(NFS_HOST, NFS_PORT)
    tdarr_ok = check_tcp(TDARR_HOST, TDARR_PORT)
    mounted = is_nfs_mounted()
    pids = get_tdarr_pids()
    paused = PAUSED_FLAG.is_file()
    fails = read_fail_count()
    print(f"NFS {NFS_HOST}:{NFS_PORT}        : {'UP' if nfs_ok else 'DOWN'}")
    print(f"Tdarr {TDARR_HOST}:{TDARR_PORT}: {'UP' if tdarr_ok else 'DOWN'}")
    print(f"Mount {MOUNT_POINT}       : {'MOUNTED' if mounted else 'NOT MOUNTED'}")
    print(f"Tdarr_Node PID               : {pids if pids else 'STOPPED'}")
    print(f"Flag paused                  : {'ACTIVE' if paused else 'OFF'}")
    print(f"Fail count                   : {fails}/{FAIL_THRESHOLD}")
    return 0


def run_cycle() -> int:
    nfs_ok = check_tcp(NFS_HOST, NFS_PORT)
    tdarr_ok = check_tcp(TDARR_HOST, TDARR_PORT)
    pids = get_tdarr_pids()
    paused = PAUSED_FLAG.is_file()

    if paused:
        if pids:
            stop_node("pausa manuale attiva", notify=False)
        write_fail_count(0)
        return 0

    if nfs_ok and tdarr_ok:
        write_fail_count(0)
        if not pids:
            return 0 if start_node() else 1
        return 0

    # Almeno un endpoint è offline
    down_parts = []
    if not nfs_ok:
        down_parts.append(f"NFS {NFS_HOST}:{NFS_PORT}")
    if not tdarr_ok:
        down_parts.append(f"Tdarr {TDARR_HOST}:{TDARR_PORT}")
    down_str = ", ".join(down_parts)

    if pids:
        fails = read_fail_count() + 1
        write_fail_count(fails)
        log(f"WARN: endpoint offline ({down_str}) [{fails}/{FAIL_THRESHOLD}]")
        if fails >= FAIL_THRESHOLD:
            stop_node(
                f"endpoint offline ({down_str})",
                notify=True,
                message=f"🟡 Tdarr MacStudio-Node fermato: server K8s/NFS offline ({down_str})",
            )
    else:
        write_fail_count(0)
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description="Watcher Tdarr MacStudio-Node")
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--check-only", action="store_true", help="Diagnostica read-only senza modificare stato")
    group.add_argument("--force-start", action="store_true", help="Rimuove pausa e avvia Tdarr_Node se endpoint UP")
    group.add_argument("--force-stop", action="store_true", help="Crea pausa e ferma Tdarr_Node")
    args = parser.parse_args()

    STATE_DIR.mkdir(parents=True, exist_ok=True)
    LOG_DIR.mkdir(parents=True, exist_ok=True)

    if args.check_only:
        return run_check_only()

    with open(LOCK_FILE, "w", encoding="utf-8") as lock_fh:
        try:
            fcntl.flock(lock_fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return 0

        if args.force_stop:
            PAUSED_FLAG.write_text(datetime.now().isoformat() + "\n", encoding="utf-8")
            ok = stop_node(
                "stop manuale (--force-stop)",
                notify=True,
                message="🟡 Tdarr MacStudio-Node fermato manualmente (auto-start in pausa)",
            )
            return 0 if ok else 1

        if args.force_start:
            if PAUSED_FLAG.is_file():
                PAUSED_FLAG.unlink()
            nfs_ok = check_tcp(NFS_HOST, NFS_PORT)
            tdarr_ok = check_tcp(TDARR_HOST, TDARR_PORT)
            if not (nfs_ok and tdarr_ok):
                log(
                    f"WARN: impossibile avviare subito — endpoint offline "
                    f"(NFS={nfs_ok}, Tdarr={tdarr_ok}). Auto-start riabilitato."
                )
                return 1
            return 0 if start_node() else 1

        return run_cycle()


if __name__ == "__main__":
    sys.exit(main())
