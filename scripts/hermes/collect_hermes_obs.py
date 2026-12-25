#!/usr/bin/env python3
"""Collector diagnostico read-only per osservazione post-migrazione Hermes Agent su VM 101."""
from __future__ import annotations

import argparse
import json
import socket
import subprocess
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

ROOT_DIR = Path(__file__).resolve().parents[2]
HISTORY_FILE = ROOT_DIR / "scratch" / "hermes-vm101-obs-history.jsonl"
STATE_FILE = ROOT_DIR / "scratch" / "hermes-vm101-obs-state.json"
TG_SECRET_PATH = ROOT_DIR / "secrets-sops" / "alertmanager-telegram.enc.yaml"
ALERT_COOLDOWN_SEC = 21600  # 6h repeat while the same anomalies persist

VM101_HOST = "olindo@10.10.20.10"
PVE_FW_HOST = "root@192.168.100.2"
TRUENAS_IP = "10.10.20.50"
TRUENAS_HOST = f"olindo@{TRUENAS_IP}"


def run_ssh(host: str, cmd: str, timeout: int = 20) -> tuple[int, str, str]:
    proc = subprocess.run(
        ["ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=5", host, cmd],
        capture_output=True,
        text=True,
        timeout=timeout,
    )
    return proc.returncode, proc.stdout.strip(), proc.stderr.strip()


def tcp_open(ip: str, port: int, timeout: float = 3.0) -> bool:
    try:
        with socket.create_connection((ip, port), timeout=timeout):
            return True
    except OSError:
        return False


def http_health(url: str, timeout: float = 5.0) -> dict:
    try:
        with urllib.request.urlopen(url, timeout=timeout) as resp:
            body = resp.read().decode("utf-8", errors="replace")[:300]
            return {"ok": resp.status == 200, "status": resp.status, "body": body}
    except urllib.error.HTTPError as exc:
        return {"ok": False, "status": exc.code, "error": str(exc)}
    except Exception as exc:
        return {"ok": False, "status": None, "error": str(exc)}


def collect_vm101(anomalies: list[str]) -> dict:
    script = r"""
python3 - <<'PY'
import json, pathlib, sqlite3, subprocess, time

def sh(cmd):
    p = subprocess.run(cmd, shell=True, capture_output=True, text=True)
    return p.returncode, p.stdout.strip(), p.stderr.strip()

containers = {}
for name in ("hermes-main", "bifrost", "mcp-traefik", "homelab-executor"):
    rc, out, _ = sh(f"docker inspect -f '{{{{.State.Status}}}}|{{{{if .State.Health}}}}{{{{.State.Health.Status}}}}{{{{else}}}}none{{{{end}}}}|{{{{.RestartCount}}}}' {name}")
    if rc == 0 and out:
        st, hl, rs = out.split("|", 2)
        containers[name] = {"status": st, "health": hl, "restarts": int(rs)}
    else:
        containers[name] = {"status": "missing", "health": "missing", "restarts": None}

stats = {}
_, sout, _ = sh("docker stats --no-stream --format '{{.Name}}|{{.CPUPerc}}|{{.MemUsage}}|{{.MemPerc}}' hermes-main bifrost")
for line in sout.splitlines():
    parts = line.split("|")
    if len(parts) == 4:
        stats[parts[0]] = {"cpu": parts[1], "mem": parts[2], "mem_pct": parts[3]}

mem = {}
_, fout, _ = sh("free -m")
for line in fout.splitlines():
    if line.startswith("Mem:"):
        cols = line.split()
        mem["total_mb"], mem["used_mb"], mem["available_mb"] = int(cols[1]), int(cols[2]), int(cols[6])
    elif line.startswith("Swap:"):
        cols = line.split()
        mem["swap_total_mb"], mem["swap_used_mb"] = int(cols[1]), int(cols[2])

_, oom_out, _ = sh("journalctl -k --since '3 hours ago' --no-pager 2>/dev/null | grep -iE 'oom-killer|out of memory|killed process' | tail -n 5 || true")
oom_lines = [l for l in oom_out.splitlines() if l.strip()]

_, t_en, _ = sh("systemctl is-enabled hermes-backup.timer 2>/dev/null || echo unknown")
_, t_ac, _ = sh("systemctl is-active hermes-backup.timer 2>/dev/null || echo unknown")
_, s_res, _ = sh("systemctl show hermes-backup.service -p Result --value 2>/dev/null || echo unknown")

db_path = pathlib.Path("/opt/hermes-backup/staging/HermesMain/state.db")
staging_db = {"exists": db_path.exists(), "integrity": None, "age_s": None}
if db_path.exists():
    staging_db["age_s"] = int(time.time() - db_path.stat().st_mtime)
    con = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    staging_db["integrity"] = con.execute("PRAGMA integrity_check;").fetchone()[0]
    con.close()

hourly_dir = pathlib.Path("/opt/hermes-backup/hourly")
hourly_count = len([p for p in hourly_dir.iterdir() if p.is_dir()]) if hourly_dir.is_dir() else 0

print(json.dumps({
    "containers": containers,
    "stats": stats,
    "memory": mem,
    "oom_count": len(oom_lines),
    "oom_sample": oom_lines,
    "backup_timer": {"enabled": t_en, "active": t_ac, "last_result": s_res},
    "staging_db": staging_db,
    "hourly_snapshots": hourly_count,
}))
PY
"""
    rc, out, err = run_ssh(VM101_HOST, script, timeout=25)
    if rc != 0:
        anomalies.append(f"vm101_ssh_error: {err or out}")
        return {"reachable": False, "error": err or out}
    data = json.loads(out)
    data["reachable"] = True

    for cname, info in data["containers"].items():
        if info["status"] != "running" or info["health"] not in ("healthy", "none"):
            anomalies.append(f"vm101_container_{cname}: status={info['status']} health={info['health']}")
    mem = data.get("memory", {})
    if mem.get("available_mb", 9999) < 1024:
        anomalies.append(f"vm101_low_mem_available: {mem.get('available_mb')} MiB")
    if mem.get("swap_used_mb", 0) > 512:
        anomalies.append(f"vm101_high_swap_used: {mem.get('swap_used_mb')} MiB")
    if data.get("oom_count", 0) > 0:
        anomalies.append(f"vm101_oom_detected: {data['oom_count']} line(s)")
    bt = data.get("backup_timer", {})
    if bt.get("active") != "active" or bt.get("last_result") not in ("success", ""):
        anomalies.append(f"vm101_backup_timer: active={bt.get('active')} last_result={bt.get('last_result')}")
    if data.get("staging_db", {}).get("integrity") != "ok":
        anomalies.append(f"vm101_staging_db_integrity: {data.get('staging_db', {}).get('integrity')}")
    return data


def collect_pve_fw(anomalies: list[str]) -> dict:
    script = r"""
python3 - <<'PY'
import json, subprocess

def sh(cmd):
    p = subprocess.run(cmd, shell=True, capture_output=True, text=True)
    return p.returncode, p.stdout.strip(), p.stderr.strip()

_, load_out, _ = sh("cat /proc/loadavg")
mem = {}
_, fout, _ = sh("free -m")
for line in fout.splitlines():
    if line.startswith("Mem:"):
        cols = line.split()
        mem["total_mb"], mem["used_mb"], mem["available_mb"] = int(cols[1]), int(cols[2]), int(cols[6])

_, vm100, _ = sh("qm status 100")
_, vm101, _ = sh("qm status 101")
_, w100, _ = sh("systemctl show 100.scope -p CPUWeight --value")
_, w101, _ = sh("systemctl show 101.scope -p CPUWeight --value")

print(json.dumps({
    "loadavg": load_out,
    "memory": mem,
    "vm100": vm100,
    "vm101": vm101,
    "cpu_weight": {"100": w100, "101": w101},
}))
PY
"""
    rc, out, err = run_ssh(PVE_FW_HOST, script, timeout=20)
    if rc != 0:
        anomalies.append(f"pve_fw_ssh_error: {err or out}")
        return {"reachable": False, "error": err or out}
    data = json.loads(out)
    data["reachable"] = True
    if "running" not in data.get("vm100", "") or "running" not in data.get("vm101", ""):
        anomalies.append(f"pve_fw_vm_status: vm100={data.get('vm100')} vm101={data.get('vm101')}")
    if data.get("memory", {}).get("available_mb", 9999) < 1024:
        anomalies.append(f"pve_fw_low_mem_available: {data['memory'].get('available_mb')} MiB")
    return data


def collect_truenas(anomalies: list[str]) -> dict:
    if not tcp_open(TRUENAS_IP, 22, timeout=3.0):
        return {"status": "offline_expected_in_off_mode", "reachable": False}

    script = r"""
sudo -n python3 - <<'PY'
import json, pathlib, sqlite3, subprocess, time

def midclt(*args):
    p = subprocess.run(["midclt", "call", *args], capture_output=True, text=True)
    if p.returncode != 0:
        return None
    return json.loads(p.stdout) if p.stdout.strip() else None

task = midclt("rsynctask.get_instance", "1")
job_info = None
if task:
    j = task.get("job")
    if isinstance(j, dict):
        job_info = {
            "id": j.get("id"),
            "state": j.get("state"),
            "error": j.get("error"),
            "time_finished": j.get("time_finished"),
        }
    else:
        jobs = midclt("core.get_jobs", json.dumps([["method", "=", "rsynctask.run"], ["arguments", "=", [1]]])) or []
        if jobs:
            last = sorted(jobs, key=lambda x: x.get("id", 0))[-1]
            job_info = {
                "id": last.get("id"),
                "state": last.get("state"),
                "error": last.get("error"),
                "time_finished": last.get("time_finished"),
            }

db_path = pathlib.Path("/mnt/stripe/hermesAgent/HermesMain/state.db")
db_info = {"exists": db_path.exists(), "integrity": None, "age_s": None}
if db_path.exists():
    db_info["age_s"] = int(time.time() - db_path.stat().st_mtime)
    con = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    db_info["integrity"] = con.execute("PRAGMA integrity_check;").fetchone()[0]
    con.close()

snaps = subprocess.run(
    ["zfs", "list", "-H", "-t", "snapshot", "-o", "name", "-r", "stripe/hermesAgent"],
    capture_output=True, text=True,
)
snap_lines = [l for l in snaps.stdout.splitlines() if l.strip()] if snaps.returncode == 0 else []

print(json.dumps({
    "rsync_task_1_enabled": task.get("enabled") if task else None,
    "rsync_last_job": job_info,
    "state_db": db_info,
    "snapshot_count": len(snap_lines),
    "latest_snapshot": snap_lines[-1] if snap_lines else None,
}))
PY
"""
    rc, out, err = run_ssh(TRUENAS_HOST, script, timeout=25)
    if rc != 0:
        anomalies.append(f"truenas_ssh_error: {err or out}")
        return {"status": "error", "reachable": True, "error": err or out}
    data = json.loads(out)
    data["status"] = "online"
    data["reachable"] = True
    last_state = (data.get("rsync_last_job") or {}).get("state")
    if last_state and last_state not in ("SUCCESS", "RUNNING"):
        anomalies.append(f"truenas_rsync_task_1_state: {last_state}")
    if data.get("state_db", {}).get("integrity") != "ok":
        anomalies.append(f"truenas_state_db_integrity: {data.get('state_db', {}).get('integrity')}")
    return data


def load_telegram_config() -> tuple[str, str]:
    proc = subprocess.run(
        ["sops", "-d", "--output-type", "json", str(TG_SECRET_PATH)],
        capture_output=True,
        text=True,
        timeout=15,
        check=True,
    )
    cfg = json.loads(proc.stdout)["stringData"]
    return cfg["token"].strip(), str(cfg["chat_id"]).strip()


def send_telegram(text: str) -> None:
    token, chat_id = load_telegram_config()
    url = f"https://api.telegram.org/bot{token}/sendMessage"
    payload = urllib.parse.urlencode(
        {"chat_id": chat_id, "text": text, "disable_web_page_preview": "true"}
    ).encode("utf-8")
    req = urllib.request.Request(url, data=payload, method="POST")
    with urllib.request.urlopen(req, timeout=15) as resp:
        if resp.status != 200:
            raise RuntimeError(f"Telegram HTTP {resp.status}")


def load_state() -> dict:
    if not STATE_FILE.exists():
        return {"active_anomalies": [], "last_alert_epoch": 0}
    try:
        return json.loads(STATE_FILE.read_text(encoding="utf-8"))
    except Exception:
        return {"active_anomalies": [], "last_alert_epoch": 0}


def save_state(state: dict) -> None:
    STATE_FILE.parent.mkdir(parents=True, exist_ok=True)
    STATE_FILE.write_text(json.dumps(state, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def format_metrics_summary(record: dict) -> str:
    vm = record.get("vm101", {})
    mem = vm.get("memory", {})
    st = vm.get("stats", {})
    pve = record.get("pve_fw", {})
    tn = record.get("truenas", {})
    tn_label = (
        f"Rsync#1={(tn.get('rsync_last_job') or {}).get('state')}"
        if tn.get("status") == "online"
        else str(tn.get("status"))
    )
    return (
        f"VM101: MemAvail={mem.get('available_mb')} MiB, Swap={mem.get('swap_used_mb')} MiB, "
        f"OOM={vm.get('oom_count')}, hermes={st.get('hermes-main', {}).get('mem', '?')}, "
        f"bifrost={st.get('bifrost', {}).get('mem', '?')}\n"
        f"pve-fw: MemAvail={pve.get('memory', {}).get('available_mb')} MiB, load={pve.get('loadavg', '?')}\n"
        f"TrueNAS: {tn_label} | bge-m3: ok={record.get('mac_bge_m3', {}).get('ok')}"
    )


def handle_telegram_notifications(record: dict) -> dict:
    notif: dict = {"telegram": "none"}
    state = load_state()
    prev_anomalies = sorted(state.get("active_anomalies") or [])
    curr_anomalies = sorted(record.get("anomalies") or [])
    last_epoch = int(state.get("last_alert_epoch") or 0)
    now_epoch = int(time.time())

    if curr_anomalies:
        should_send = (curr_anomalies != prev_anomalies) or ((now_epoch - last_epoch) >= ALERT_COOLDOWN_SEC)
        if should_send:
            bullets = "\n".join(f"- {a}" for a in curr_anomalies)
            msg = (
                f"🚨 [Hermes VM 101] Anomalie rilevate ({record['ts_rome']})\n"
                f"{bullets}\n\n{format_metrics_summary(record)}"
            )
            try:
                send_telegram(msg)
                notif["telegram"] = "alert_sent"
                state["last_alert_epoch"] = now_epoch
            except Exception as exc:
                notif["telegram"] = "alert_failed"
                notif["telegram_error"] = str(exc)
        else:
            notif["telegram"] = "suppressed_cooldown"
        state["active_anomalies"] = curr_anomalies
    elif prev_anomalies:
        msg = (
            f"✅ [Hermes VM 101] Recovery — tutto rientrato ({record['ts_rome']})\n\n"
            f"{format_metrics_summary(record)}"
        )
        try:
            send_telegram(msg)
            notif["telegram"] = "recovery_sent"
        except Exception as exc:
            notif["telegram"] = "recovery_failed"
            notif["telegram_error"] = str(exc)
        state["active_anomalies"] = []
        state["last_alert_epoch"] = 0

    state["last_run_rome"] = record["ts_rome"]
    save_state(state)
    return notif


def main() -> int:
    parser = argparse.ArgumentParser(description="Read-only observation collector for Hermes Agent on VM 101")
    parser.add_argument("--test-telegram", action="store_true", help="Send a test Telegram alert and exit")
    args = parser.parse_args()

    if args.test_telegram:
        send_telegram("ℹ️ [Hermes VM 101] Test notifica Telegram da collect_hermes_obs.py")
        print(json.dumps({"telegram_test": "sent"}))
        return 0

    anomalies: list[str] = []
    now_rome = datetime.now(ZoneInfo("Europe/Rome")).isoformat(timespec="seconds")
    now_utc = datetime.now(timezone.utc).isoformat(timespec="seconds")

    vm101 = collect_vm101(anomalies)
    pve_fw = collect_pve_fw(anomalies)
    truenas = collect_truenas(anomalies)
    mac_bge_m3 = http_health("http://10.10.20.100:8081/health")
    hermes_api = http_health("http://10.10.20.10:9119/api/health")

    if not mac_bge_m3["ok"]:
        anomalies.append(f"mac_bge_m3_down: {mac_bge_m3}")
    if not hermes_api["ok"]:
        anomalies.append(f"hermes_api_down: {hermes_api}")

    record = {
        "ts_rome": now_rome,
        "ts_utc": now_utc,
        "vm101": vm101,
        "pve_fw": pve_fw,
        "truenas": truenas,
        "mac_bge_m3": mac_bge_m3,
        "hermes_api": hermes_api,
        "anomalies": anomalies,
    }
    record["notifications"] = handle_telegram_notifications(record)

    HISTORY_FILE.parent.mkdir(parents=True, exist_ok=True)
    with HISTORY_FILE.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(record, ensure_ascii=False) + "\n")

    print(json.dumps(record, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
