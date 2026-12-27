#!/usr/bin/env python3
"""Read-only diagnostic collector for TrueNAS AMD data fabric sync flood tracking.

Runs on the Mac Studio (survives TrueNAS reboots/hangs), appends one JSON line per
run to scratch/truenas-sync-flood-history.jsonl, tracks deduplication/digest state
in scratch/truenas-sync-flood-state.json, sends immediate Telegram alerts via SOPS
on critical anomalies, and sends a daily SMTP digest (08:00 Europe/Rome window).
"""

from __future__ import annotations

import argparse
import datetime as dt
from email.message import EmailMessage
import json
import os
from pathlib import Path
import smtplib
import socket
import subprocess
import sys
import time
import urllib.parse
import urllib.request
from zoneinfo import ZoneInfo

REPO_ROOT = Path("/Users/olindo/prj/lab/k8s-lab")
HISTORY_PATH = REPO_ROOT / "scratch" / "truenas-sync-flood-history.jsonl"
STATE_PATH = REPO_ROOT / "scratch" / "truenas-sync-flood-state.json"
SMTP_SECRET_PATH = REPO_ROOT / "secrets-sops" / "smtp-creds.enc.yaml"
TG_SECRET_PATH = REPO_ROOT / "secrets-sops" / "alertmanager-telegram.enc.yaml"
SCHEMA_VERSION = 1
SSH_ALIAS = "truenas"
LAN_IP = "10.10.20.50"
OOB_IP = "192.168.100.50"
SSH_TARGET = os.environ.get("TRUENAS_SSH_TARGET", f"olindo@{LAN_IP}")
OPNSENSE_DNS_IP = "10.10.20.1"
DECLARED_MODE_HOST = "home-internal.pindaroli.org"
DECLARED_MODE_MAP = {
    "10.10.20.56": "FULL",
    "10.10.20.50": "ECO",
    "10.10.20.100": "OFF",
}
TZ = ZoneInfo("Europe/Rome")
UNREACHABLE_COOLDOWN_SEC = 7200  # 2h repeat while still down
DIGEST_HOUR = 8
SYNC_FLOOD_CODE = "0x08000800"
DEFAULT_RECIPIENT = "o.pindaro@gmail.com"
BASELINE_NOTE = "2026-12-26 18:40 CET (2x16GB Micron A2/B2, VSOC 1.025V, Power Down Disabled, cpufreq.default_governor=performance, nvme_core.default_ps_max_latency_us=0, BIOS 3645)"

REMOTE_SCRIPT = r"""
import json, os, re, subprocess

def run(cmd, timeout=15):
    try:
        p = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, check=False)
        return p.returncode, p.stdout, p.stderr
    except Exception as e:
        return -1, "", str(e)

def read_first(path):
    try:
        with open(path, "r", encoding="utf-8", errors="replace") as f:
            return f.read().strip()
    except Exception:
        return None

data = {}
data["host_time"] = run(["date", "-Is"])[1].strip()
data["boot_id"] = read_first("/proc/sys/kernel/random/boot_id")
uptime_raw = read_first("/proc/uptime")
data["uptime_sec"] = int(float(uptime_raw.split()[0])) if uptime_raw else None
data["uptime_human"] = run(["uptime"])[1].strip()
data["loadavg"] = [float(x) for x in (read_first("/proc/loadavg") or "0 0 0").split()[:3]]
data["kernel"] = run(["uname", "-r"])[1].strip()
data["cmdline"] = read_first("/proc/cmdline")
data["bios_version"] = read_first("/sys/class/dmi/id/bios_version")
data["bios_date"] = read_first("/sys/class/dmi/id/bios_date")
data["board_name"] = read_first("/sys/class/dmi/id/board_name")

# CPU freq & idle + NVMe APST
data["scaling_driver"] = read_first("/sys/devices/system/cpu/cpu0/cpufreq/scaling_driver")
data["scaling_governor"] = read_first("/sys/devices/system/cpu/cpu0/cpufreq/scaling_governor")
data["epp"] = read_first("/sys/devices/system/cpu/cpu0/cpufreq/energy_performance_preference")
cur_freq_raw = read_first("/sys/devices/system/cpu/cpu0/cpufreq/scaling_cur_freq")
data["cpu_freq_mhz"] = round(int(cur_freq_raw) / 1000) if (cur_freq_raw and cur_freq_raw.isdigit()) else None
nvme_apst_raw = read_first("/sys/module/nvme_core/parameters/default_ps_max_latency_us")
data["nvme_apst_latency_us"] = int(nvme_apst_raw) if (nvme_apst_raw and nvme_apst_raw.lstrip("-").isdigit()) else nvme_apst_raw
data["cpuidle_driver"] = read_first("/sys/devices/system/cpu/cpuidle/current_driver")
cpuidle_states = sorted(
    d for d in (os.listdir("/sys/devices/system/cpu/cpu0/cpuidle")
                if os.path.isdir("/sys/devices/system/cpu/cpu0/cpuidle") else [])
    if d.startswith("state")
)
data["cpuidle_states"] = cpuidle_states

# 1s CPU idle sample
rc, out, _ = run(["vmstat", "1", "2"], timeout=10)
if rc == 0:
    lines = [l.strip() for l in out.splitlines() if l.strip()]
    if len(lines) >= 2:
        parts = lines[-1].split()
        if len(parts) >= 15:
            try:
                data["cpu_idle_pct"] = int(parts[14])
                data["cpu_iowait_pct"] = int(parts[15]) if len(parts) >= 16 else None
            except ValueError:
                pass

# Memory & ARC
meminfo = {}
for line in (read_first("/proc/meminfo") or "").splitlines():
    m = re.match(r"^(\w+):\s+(\d+)", line)
    if m:
        meminfo[m.group(1)] = int(m.group(2)) * 1024
mem_total = meminfo.get("MemTotal")
mem_avail = meminfo.get("MemAvailable")
data["mem_total_gib"] = round(mem_total / (1024**3), 2) if mem_total else None
data["mem_avail_gib"] = round(mem_avail / (1024**3), 2) if mem_avail else None
data["mem_avail_pct"] = round(100.0 * mem_avail / mem_total, 1) if (mem_total and mem_avail is not None) else None

arc_max_raw = read_first("/sys/module/zfs/parameters/zfs_arc_max")
data["zfs_arc_max_gib"] = round(int(arc_max_raw) / (1024**3), 2) if (arc_max_raw and arc_max_raw.isdigit()) else None
arc_size = None
for line in (read_first("/proc/spl/kstat/zfs/arcstats") or "").splitlines():
    if line.startswith("size "):
        try:
            arc_size = int(line.split()[2])
        except Exception:
            pass
        break
data["zfs_arc_size_gib"] = round(arc_size / (1024**3), 2) if arc_size is not None else None

# Reset reasons & recent boots
boots = []
rc, out, _ = run(["sudo", "journalctl", "--list-boots", "--no-pager"], timeout=10)
if rc == 0:
    lines = [l.strip() for l in out.splitlines() if l.strip()]
    for l in lines[-6:]:
        boots.append(l)
data["recent_boots"] = boots

reset_reasons = {}
for idx in ("0", "-1", "-2", "-3"):
    rc, out, _ = run(["sudo", "journalctl", "-b", idx, "-k", "--no-pager"], timeout=10)
    found = None
    if rc == 0:
        for l in out.splitlines():
            if "Previous system reset reason" in l:
                found = l.split("Previous system reset reason", 1)[1].strip()
                break
    reset_reasons[idx] = found
data["reset_reasons"] = reset_reasons

# Kernel hardware/error grep for current boot
rc, out, _ = run(["sudo", "journalctl", "-b", "0", "-k", "--no-pager"], timeout=15)
hw_errs = []
if rc == 0:
    pat = re.compile(r"(hardware error|\[Hardware Error\]|\bAER:|\bPCIe Bus Error\b|mpt2sas.*\b(fault|reset|error)\b|nvme.*\b(error|reset|timeout)\b|oom-killer|out of memory|kernel panic|hung_task|MCE:.*\berror\b|mce: \[Hardware)", re.I)
    for l in out.splitlines():
        if pat.search(l):
            hw_errs.append(l.strip()[:220])
data["kernel_hw_errors"] = hw_errs[-20:]

# Previous boot tail (helpful right after a new crash)
rc, out, _ = run(["sudo", "journalctl", "-b", "-1", "-n", "12", "--no-pager"], timeout=10)
if rc == 0:
    data["prev_boot_tail"] = [l.strip()[:220] for l in out.splitlines() if l.strip()][-10:]

# EDAC counters
edac_ce = read_first("/sys/devices/system/edac/mc/mc0/ce_count")
edac_ue = read_first("/sys/devices/system/edac/mc/mc0/ue_count")
data["edac_ce"] = int(edac_ce) if (edac_ce and edac_ce.isdigit()) else None
data["edac_ue"] = int(edac_ue) if (edac_ue and edac_ue.isdigit()) else None
dimm_errs = []
mc_dir = "/sys/devices/system/edac/mc/mc0"
if os.path.isdir(mc_dir):
    for name in sorted(os.listdir(mc_dir)):
        if name.startswith("rank"):
            rdir = os.path.join(mc_dir, name)
            ce = read_first(os.path.join(rdir, "dimm_ce_count"))
            ue = read_first(os.path.join(rdir, "dimm_ue_count"))
            lbl = read_first(os.path.join(rdir, "dimm_label"))
            if (ce and ce != "0") or (ue and ue != "0"):
                dimm_errs.append({"rank": name, "label": lbl, "ce": ce, "ue": ue})
data["edac_dimm_errors"] = dimm_errs

# Sensors (temps & Vcore)
sensors = {"cpu_tctl_c": None, "vcore_v": None, "nvme_c": {}, "dimm_c": [], "drive_c": []}
rc, out, _ = run(["sensors", "-j"], timeout=10)
if rc == 0:
    try:
        sj = json.loads(out)
        for chip, vals in sj.items():
            if not isinstance(vals, dict):
                continue
            if chip.startswith("k10temp"):
                t = vals.get("Tctl", {}).get("temp1_input")
                if t is not None:
                    sensors["cpu_tctl_c"] = round(float(t), 1)
            elif chip.startswith("nvme"):
                t = vals.get("Composite", {}).get("temp1_input")
                if t is not None:
                    sensors["nvme_c"][chip] = round(float(t), 1)
            elif chip.startswith("jc42"):
                t = vals.get("temp1", {}).get("temp1_input")
                if t is not None:
                    sensors["dimm_c"].append(round(float(t), 1))
            elif chip.startswith("drivetemp"):
                t = vals.get("temp1", {}).get("temp1_input")
                if t is not None:
                    sensors["drive_c"].append(round(float(t), 1))
            elif chip.startswith("nct"):
                v = vals.get("in0", {}).get("in0_input")
                if v is not None:
                    sensors["vcore_v"] = round(float(v), 3)
    except Exception:
        pass
sensors["drive_max_c"] = max(sensors["drive_c"]) if sensors["drive_c"] else None
sensors["dimm_max_c"] = max(sensors["dimm_c"]) if sensors["dimm_c"] else None
sensors["nvme_max_c"] = max(sensors["nvme_c"].values()) if sensors["nvme_c"] else None
data["sensors"] = sensors

# UPS
ups = {}
rc, out, _ = run(["upsc", "ups@localhost"], timeout=8)
if rc == 0:
    for l in out.splitlines():
        if ":" in l:
            k, v = l.split(":", 1)
            k = k.strip()
            if k in ("ups.status", "battery.charge", "input.voltage", "ups.load"):
                ups[k] = v.strip()
data["ups"] = ups

# ZFS pools
data["zpool_status_x"] = run(["sudo", "zpool", "status", "-x"], timeout=10)[1].strip()
rc, out, _ = run(["sudo", "zpool", "list", "-H", "-o", "name,health,cap"], timeout=10)
pools = []
if rc == 0:
    for l in out.splitlines():
        parts = l.split("\t")
        if len(parts) == 3:
            pools.append({"name": parts[0], "health": parts[1], "cap": parts[2]})
data["pools"] = pools

# Services
svcs = {}
for s in ("middlewared", "smbd", "nfs-server", "docker"):
    rc, out, _ = run(["systemctl", "is-active", s], timeout=5)
    svcs[s] = out.strip() or f"rc={rc}"
data["services"] = svcs

# TrueNAS alerts (non-dismissed)
alerts = []
rc, out, _ = run(["sudo", "midclt", "call", "alert.list"], timeout=10)
if rc == 0 and out.strip():
    try:
        for a in json.loads(out):
            if not a.get("dismissed"):
                alerts.append({
                    "level": a.get("level"),
                    "klass": a.get("klass"),
                    "formatted": (a.get("formatted") or "")[:180],
                })
    except Exception:
        pass
data["alerts"] = alerts

# Replications
reps = []
rc, out, _ = run(["sudo", "midclt", "call", "replication.query"], timeout=10)
if rc == 0 and out.strip():
    try:
        for r in json.loads(out):
            st = r.get("state") or {}
            reps.append({
                "id": r.get("id"),
                "name": r.get("name"),
                "enabled": r.get("enabled"),
                "state": st.get("state"),
                "error": (st.get("error") or "")[:160] if st.get("error") else None,
            })
    except Exception:
        pass
data["replications"] = reps

# Tail sync-flood-check.log
rc, out, _ = run(["sudo", "tail", "-n", "5", "/mnt/oliraid/bin/sync-flood-check.log"], timeout=8)
if rc == 0:
    data["sync_flood_log_tail"] = [l.strip() for l in out.splitlines() if l.strip()]

print(json.dumps(data, ensure_ascii=False))
"""


def tcp_reachable(host: str, port: int = 22, timeout: float = 3.0) -> bool:
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except OSError:
        return False


def ping_reachable(host: str) -> bool:
    cmd = (
        ["/sbin/ping", "-c", "1", "-W", "2000", host]
        if sys.platform == "darwin"
        else ["ping", "-c", "1", "-W", "2", host]
    )
    try:
        p = subprocess.run(
            cmd,
            capture_output=True,
            timeout=5,
            check=False,
        )
        return p.returncode == 0
    except Exception:
        return False


def get_declared_mode() -> str:
    try:
        p = subprocess.run(
            ["dig", "+short", "+time=2", "+tries=1", DECLARED_MODE_HOST, f"@{OPNSENSE_DNS_IP}"],
            capture_output=True,
            text=True,
            timeout=4,
            check=False,
        )
        if p.returncode != 0:
            return "UNKNOWN"
        for line in p.stdout.splitlines():
            ip = line.strip()
            if ip:
                return DECLARED_MODE_MAP.get(ip, "UNKNOWN")
        return "UNKNOWN"
    except Exception:
        return "UNKNOWN"


def load_sops_json(path: Path) -> dict:
    p = subprocess.run(
        ["sops", "-d", "--output-type", "json", str(path)],
        capture_output=True,
        text=True,
        timeout=15,
        check=True,
    )
    return json.loads(p.stdout)["stringData"]


def send_telegram(text: str) -> None:
    cfg = load_sops_json(TG_SECRET_PATH)
    token = cfg["token"].strip()
    chat_id = str(cfg["chat_id"]).strip()
    url = f"https://api.telegram.org/bot{token}/sendMessage"
    payload = urllib.parse.urlencode(
        {"chat_id": chat_id, "text": text, "disable_web_page_preview": "true"}
    ).encode("utf-8")
    req = urllib.request.Request(url, data=payload, method="POST")
    with urllib.request.urlopen(req, timeout=15) as resp:
        if resp.status != 200:
            raise RuntimeError(f"Telegram HTTP {resp.status}")


def send_email(subject: str, body: str, recipient: str = DEFAULT_RECIPIENT) -> None:
    cfg = load_sops_json(SMTP_SECRET_PATH)
    host = cfg["smtp-host"].strip()
    port = int(str(cfg["smtp-port"]).strip())
    user = cfg["smtp-user"].strip()
    password = cfg["smtp-pass"]
    sender = cfg["smtp-from"].strip()

    msg = EmailMessage()
    msg["From"] = sender
    msg["To"] = recipient
    msg["Subject"] = subject
    msg.set_content(body)

    if port == 465:
        with smtplib.SMTP_SSL(host, port, timeout=20) as srv:
            srv.login(user, password)
            srv.send_message(msg)
    else:
        with smtplib.SMTP(host, port, timeout=20) as srv:
            srv.starttls()
            srv.login(user, password)
            srv.send_message(msg)


def load_state() -> dict:
    if STATE_PATH.exists():
        try:
            return json.loads(STATE_PATH.read_text(encoding="utf-8"))
        except Exception:
            pass
    return {}


def save_state(state: dict) -> None:
    STATE_PATH.parent.mkdir(parents=True, exist_ok=True)
    STATE_PATH.write_text(json.dumps(state, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


def load_history(limit: int = 200) -> list[dict]:
    if not HISTORY_PATH.exists():
        return []
    lines = HISTORY_PATH.read_text(encoding="utf-8", errors="replace").splitlines()
    out = []
    for line in lines[-limit:]:
        line = line.strip()
        if not line:
            continue
        try:
            out.append(json.loads(line))
        except Exception:
            continue
    return out


def append_history(record: dict) -> None:
    HISTORY_PATH.parent.mkdir(parents=True, exist_ok=True)
    with HISTORY_PATH.open("a", encoding="utf-8") as f:
        f.write(json.dumps(record, ensure_ascii=False) + "\n")


def collect_remote() -> tuple[dict | None, str | None]:
    cmd = [
        "ssh",
        "-o", "BatchMode=yes",
        "-o", "ConnectTimeout=5",
        SSH_TARGET,
        "python3 -",
    ]
    try:
        p = subprocess.run(cmd, input=REMOTE_SCRIPT, capture_output=True, text=True, timeout=40, check=False)
    except Exception as e:
        return None, str(e)
    if p.returncode != 0:
        return None, (p.stderr or p.stdout or f"ssh rc={p.returncode}").strip()[:300]
    try:
        return json.loads(p.stdout), None
    except Exception as e:
        return None, f"invalid JSON from remote: {e}"


def evaluate_anomalies(rec: dict, prev_rec: dict | None, state: dict) -> list[dict]:
    anomalies: list[dict] = []
    if not rec.get("ssh_ok"):
        anomalies.append({
            "key": "unreachable",
            "severity": "CRITICAL",
            "msg": f"TrueNAS irraggiungibile via SSH ({SSH_ALIAS}): {rec.get('ssh_error')}. LAN ping={rec['reachability']['lan_ping']}, OOB ping={rec['reachability']['oob_ping']}.",
        })
        return anomalies

    boot_id = rec.get("boot_id")
    last_boot_id = state.get("last_boot_id") or (prev_rec.get("boot_id") if prev_rec else None)
    r0 = (rec.get("reset_reasons") or {}).get("0") or ""
    if last_boot_id and boot_id and boot_id != last_boot_id:
        if SYNC_FLOOD_CODE in r0:
            anomalies.append({
                "key": f"sync_flood:{boot_id}",
                "severity": "CRITICAL",
                "msg": f"Nuovo SYNC FLOOD ({SYNC_FLOOD_CODE})! Uptime={rec.get('uptime_human')}. Reset reason: {r0}",
            })
        else:
            anomalies.append({
                "key": f"reboot:{boot_id}",
                "severity": "WARN",
                "msg": f"Nuovo boot rilevato (non sync flood): {r0 or 'sconosciuto'} | uptime={rec.get('uptime_sec')}s",
            })
    elif (not last_boot_id) and (SYNC_FLOOD_CODE in r0):
        # First baseline capture: record state without treating historical boot as brand-new alert
        pass

    zps = (rec.get("zpool_status_x") or "").strip()
    if zps and zps != "all pools are healthy":
        anomalies.append({
            "key": f"zpool:{zps[:60]}",
            "severity": "CRITICAL",
            "msg": f"Stato pool ZFS anomalo: {zps[:200]}",
        })

    for svc, st in (rec.get("services") or {}).items():
        if st != "active":
            anomalies.append({
                "key": f"service:{svc}:{st}",
                "severity": "CRITICAL",
                "msg": f"Servizio core TrueNAS `{svc}` non attivo ({st}).",
            })

    if (rec.get("edac_ce") or 0) > 0 or (rec.get("edac_ue") or 0) > 0:
        anomalies.append({
            "key": f"edac:{rec.get('edac_ce')}:{rec.get('edac_ue')}",
            "severity": "CRITICAL",
            "msg": f"Errori EDAC RAM rilevati: CE={rec.get('edac_ce')}, UE={rec.get('edac_ue')}, dimm={rec.get('edac_dimm_errors')}",
        })

    hw_errs = rec.get("kernel_hw_errors") or []
    if hw_errs:
        anomalies.append({
            "key": f"hwerr:{boot_id}:{len(hw_errs)}",
            "severity": "WARN",
            "msg": f"Rilevati {len(hw_errs)} errori kernel HW/I-O nel boot corrente: {hw_errs[-1][:160]}",
        })

    ups_status = (rec.get("ups") or {}).get("ups.status", "")
    if ups_status and not ups_status.startswith("OL"):
        anomalies.append({
            "key": f"ups:{ups_status}",
            "severity": "CRITICAL",
            "msg": f"UPS non in linea (OL): status={ups_status}, carica={(rec.get('ups') or {}).get('battery.charge')}%",
        })

    mem_pct = rec.get("mem_avail_pct")
    if mem_pct is not None and mem_pct < 12.0:
        anomalies.append({
            "key": f"mem:{boot_id}",
            "severity": "WARN",
            "msg": f"Memoria disponibile bassa: {rec.get('mem_avail_gib')} GiB ({mem_pct}%)",
        })

    return anomalies


def build_daily_digest(history: list[dict], now: dt.datetime) -> tuple[str, str]:
    cutoff = now - dt.timedelta(hours=24)
    recent = []
    for r in history:
        try:
            ts = dt.datetime.fromisoformat(r["timestamp"])
            if ts >= cutoff:
                recent.append(r)
        except Exception:
            continue

    total_runs = len(recent)
    down_runs = sum(1 for r in recent if not r.get("ssh_ok"))
    boot_ids = []
    sync_flood_boots = []
    tctls, nvmes, vcores, mem_pcts, uptimes = [], [], [], [], []
    seen_boots = set()
    for r in recent:
        if not r.get("ssh_ok"):
            continue
        bid = r.get("boot_id")
        if bid and bid not in seen_boots:
            seen_boots.add(bid)
            boot_ids.append((r["timestamp"], bid, (r.get("reset_reasons") or {}).get("0") or ""))
            if SYNC_FLOOD_CODE in ((r.get("reset_reasons") or {}).get("0") or ""):
                sync_flood_boots.append(r["timestamp"])
        s = r.get("sensors") or {}
        if s.get("cpu_tctl_c") is not None:
            tctls.append(s["cpu_tctl_c"])
        if s.get("nvme_max_c") is not None:
            nvmes.append(s["nvme_max_c"])
        if s.get("vcore_v") is not None:
            vcores.append(s["vcore_v"])
        if r.get("mem_avail_pct") is not None:
            mem_pcts.append(r["mem_avail_pct"])
        if r.get("uptime_sec") is not None:
            uptimes.append(r["uptime_sec"])

    latest = recent[-1] if recent else (history[-1] if history else {})
    def fmt_range(vals, unit=""):
        return f"min {min(vals)}{unit} / max {max(vals)}{unit}" if vals else "n/d"

    subject = (
        f"[TrueNAS Diag 24h] {now.strftime('%Y-%m-%d')} — "
        f"{len(sync_flood_boots)} sync flood, {len(boot_ids)} boot, {down_runs} down"
    )
    lines = [
        f"Riepilogo diagnostico TrueNAS — ultime 24h ({now.strftime('%Y-%m-%d %H:%M %Z')})",
        f"Baseline: {BASELINE_NOTE}",
        "",
        f"- Controlli eseguiti: {total_runs} (irraggiungibile: {down_runs})",
        f"- Boot distinti osservati: {len(boot_ids)}",
        f"- Sync flood ({SYNC_FLOOD_CODE}): {len(sync_flood_boots)}",
    ]
    if sync_flood_boots:
        lines.append("  Orari rilevamento sync flood:")
        for t in sync_flood_boots:
            lines.append(f"  * {t}")
    lines += [
        "",
        "Metriche ultime 24h:",
        f"- CPU Tctl: {fmt_range(tctls, '°C')}",
        f"- NVMe max: {fmt_range(nvmes, '°C')}",
        f"- Vcore: {fmt_range(vcores, ' V')}",
        f"- MemAvailable: {fmt_range(mem_pcts, '%')}",
        f"- Uptime max osservato: {round(max(uptimes)/3600, 2)} h" if uptimes else "- Uptime max: n/d",
        "",
        "Ultimo stato noto:",
        f"- ZFS: {latest.get('zpool_status_x', 'n/d')}",
        f"- Servizi: {latest.get('services', 'n/d')}",
        f"- Driver CPU / Gov / EPP: {latest.get('scaling_driver')} / {latest.get('scaling_governor')} / {latest.get('epp')} ({latest.get('cpu_freq_mhz')} MHz)",
        f"- NVMe APST max latency: {latest.get('nvme_apst_latency_us')} us",
        f"- ARC / max: {latest.get('zfs_arc_size_gib')} / {latest.get('zfs_arc_max_gib')} GiB",
        f"- EDAC CE/UE: {latest.get('edac_ce')}/{latest.get('edac_ue')}",
        f"- UPS: {latest.get('ups')}",
        f"- Alert TrueNAS attivi: {len(latest.get('alerts') or [])}",
    ]
    for a in (latest.get("alerts") or []):
        lines.append(f"  * [{a.get('level')}] {a.get('klass')}: {a.get('formatted')}")
    lines += [
        "",
        f"Storico completo JSONL: {HISTORY_PATH}",
        "Nota incidente: /Users/olindo/prj/lab/k8s-lab/wiki/incidents/2026-12-22-truenas-amd-data-fabric-sync-flood-reboots.md",
    ]
    return subject, "\n".join(lines)


def main() -> int:
    t0 = time.monotonic()
    ap = argparse.ArgumentParser()
    ap.add_argument("--stateless", action="store_true", help="Stateless sensor mode: emit full JSON to stdout, no files, no notifications")
    ap.add_argument("--no-notify", action="store_true", help="Do not send Telegram or Email notifications")
    ap.add_argument("--force-digest", action="store_true", help="Send daily email digest now regardless of hour")
    ap.add_argument("--print-digest", action="store_true", help="Print digest body to stdout without sending")
    ap.add_argument("--test-telegram", action="store_true", help="Send a one-line test Telegram message")
    ap.add_argument("--test-email", action="store_true", help="Send a one-line test Email digest")
    args = ap.parse_args()

    now = dt.datetime.now(TZ)

    if args.stateless:
        reach = {
            "lan_ping": ping_reachable(LAN_IP),
            "lan_ssh_port": tcp_reachable(LAN_IP, 22),
            "oob_ping": ping_reachable(OOB_IP),
            "oob_ssh_port": tcp_reachable(OOB_IP, 22),
        }
        declared_mode = get_declared_mode()
        remote, ssh_err = collect_remote()
        rec: dict = {
            "schema_version": SCHEMA_VERSION,
            "stateless": True,
            "timestamp": now.isoformat(timespec="seconds"),
            "declared_mode": declared_mode,
            "ssh_ok": remote is not None,
            "ssh_error": ssh_err,
            "reachability": reach,
        }
        if remote:
            rec.update(remote)
        rec["collector_duration_ms"] = int((time.monotonic() - t0) * 1000)
        print(json.dumps(rec, ensure_ascii=False))
        return 0

    state = load_state()
    prev_history = load_history(limit=200)
    prev_rec = prev_history[-1] if prev_history else None

    if args.test_telegram:
        send_telegram(f"[TrueNAS Diag TEST] Connessione Telegram OK ({now.strftime('%Y-%m-%d %H:%M %Z')}).")
        print(json.dumps({"test_telegram": "OK"}))
        return 0

    reach = {
        "lan_ping": ping_reachable(LAN_IP),
        "lan_ssh_port": tcp_reachable(LAN_IP, 22),
        "oob_ping": ping_reachable(OOB_IP),
        "oob_ssh_port": tcp_reachable(OOB_IP, 22),
    }

    remote, ssh_err = collect_remote()
    rec: dict = {
        "timestamp": now.isoformat(timespec="seconds"),
        "ssh_ok": remote is not None,
        "ssh_error": ssh_err,
        "reachability": reach,
    }
    if remote:
        rec.update(remote)

    anomalies = evaluate_anomalies(rec, prev_rec, state)
    rec["anomalies"] = anomalies

    # Determine if previous unreachable recovered
    was_down = bool(state.get("currently_down", False))
    is_down = not rec["ssh_ok"]
    notifications: list[str] = []

    if not args.no_notify:
        # Telegram immediate alerts (critical anomalies + recovery)
        if is_down:
            last_down_alert = state.get("last_down_alert_ts", 0)
            if (not was_down) or (now.timestamp() - last_down_alert >= UNREACHABLE_COOLDOWN_SEC):
                msg = (
                    f"🚨 [TrueNAS Diag] TrueNAS IRRAGGIUNGIBILE\n"
                    f"Ora: {now.strftime('%Y-%m-%d %H:%M %Z')}\n"
                    f"LAN {LAN_IP}: ping={reach['lan_ping']}, ssh={reach['lan_ssh_port']}\n"
                    f"OOB {OOB_IP}: ping={reach['oob_ping']}, ssh={reach['oob_ssh_port']}\n"
                    f"Errore: {ssh_err}"
                )
                try:
                    send_telegram(msg)
                    state["last_down_alert_ts"] = now.timestamp()
                    notifications.append("telegram:unreachable")
                except Exception as e:
                    notifications.append(f"telegram_error:{e}")
        else:
            if was_down:
                try:
                    send_telegram(
                        f"✅ [TrueNAS Diag] TrueNAS tornato raggiungibile ({now.strftime('%Y-%m-%d %H:%M %Z')})\n"
                        f"Uptime: {rec.get('uptime_human')}\n"
                        f"Reset reason: {(rec.get('reset_reasons') or {}).get('0')}"
                    )
                    notifications.append("telegram:recovery")
                except Exception as e:
                    notifications.append(f"telegram_error:{e}")

            sent_keys = set(state.get("sent_anomaly_keys") or [])
            crit_to_send = [a for a in anomalies if a["severity"] == "CRITICAL" and a["key"] not in sent_keys]
            if crit_to_send:
                lines = [
                    f"🚨 [TrueNAS Diag] {len(crit_to_send)} anomalia/e critica/e ({now.strftime('%Y-%m-%d %H:%M %Z')})",
                ]
                for a in crit_to_send:
                    lines.append(f"- {a['msg']}")
                lines.append(f"Pool: {rec.get('zpool_status_x')} | Tctl: {(rec.get('sensors') or {}).get('cpu_tctl_c')}°C | Vcore: {(rec.get('sensors') or {}).get('vcore_v')}V | MemAvail: {rec.get('mem_avail_pct')}%")
                try:
                    send_telegram("\n".join(lines))
                    for a in crit_to_send:
                        sent_keys.add(a["key"])
                    notifications.append(f"telegram:anomalies:{len(crit_to_send)}")
                except Exception as e:
                    notifications.append(f"telegram_error:{e}")
            state["sent_anomaly_keys"] = sorted(sent_keys)[-100:]

    # Update state & append history before building digest so digest includes current run
    rec["notifications"] = notifications
    append_history(rec)

    if rec["ssh_ok"]:
        state["last_boot_id"] = rec.get("boot_id")
    state["currently_down"] = is_down
    state["last_run_ts"] = rec["timestamp"]

    all_history = prev_history + [rec]
    today_str = now.strftime("%Y-%m-%d")
    want_digest = args.force_digest or args.test_email or (
        now.hour == DIGEST_HOUR and state.get("last_digest_date") != today_str
    )
    digest_sent = False
    if args.print_digest:
        subj, body = build_daily_digest(all_history, now)
        print(f"SUBJECT: {subj}\n\n{body}\n")
    elif want_digest and not args.no_notify:
        subj, body = build_daily_digest(all_history, now)
        if args.test_email:
            subj = "[TEST] " + subj
        try:
            send_email(subj, body)
            if not args.test_email:
                state["last_digest_date"] = today_str
            digest_sent = True
            notifications.append("email:digest")
        except Exception as e:
            notifications.append(f"email_error:{e}")

    save_state(state)

    summary = {
        "timestamp": rec["timestamp"],
        "ssh_ok": rec["ssh_ok"],
        "ssh_error": rec["ssh_error"],
        "reachability": reach,
        "boot_id": rec.get("boot_id"),
        "new_boot": bool(prev_rec and rec.get("boot_id") and prev_rec.get("boot_id") and rec["boot_id"] != prev_rec["boot_id"]),
        "uptime_sec": rec.get("uptime_sec"),
        "reset_reason_0": (rec.get("reset_reasons") or {}).get("0"),
        "scaling_driver": rec.get("scaling_driver"),
        "scaling_governor": rec.get("scaling_governor"),
        "epp": rec.get("epp"),
        "cpu_freq_mhz": rec.get("cpu_freq_mhz"),
        "nvme_apst_latency_us": rec.get("nvme_apst_latency_us"),
        "loadavg": rec.get("loadavg"),
        "cpu_idle_pct": rec.get("cpu_idle_pct"),
        "sensors": rec.get("sensors"),
        "mem_avail_gib": rec.get("mem_avail_gib"),
        "mem_avail_pct": rec.get("mem_avail_pct"),
        "zfs_arc_size_gib": rec.get("zfs_arc_size_gib"),
        "zfs_arc_max_gib": rec.get("zfs_arc_max_gib"),
        "edac_ce": rec.get("edac_ce"),
        "edac_ue": rec.get("edac_ue"),
        "ups": rec.get("ups"),
        "zpool_status_x": rec.get("zpool_status_x"),
        "services": rec.get("services"),
        "alerts_count": len(rec.get("alerts") or []),
        "anomalies": anomalies,
        "notifications": notifications,
        "digest_sent": digest_sent,
        "history_path": str(HISTORY_PATH),
    }
    print(json.dumps(summary, indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
