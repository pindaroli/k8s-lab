#!/usr/bin/env python3
"""Stateless read-only diagnostic sensor for TrueNAS (Schema v1).

Collects host telemetry over SSH using the dedicated non-root `diag-ro` identity
(with a single no-arg root wrapper `/mnt/stripe/diag-bin/truenas-diag-root-probe`
for journalctl queries) and emits a single JSON record on stdout.
No evaluation, no state persistence, no notifications, no SOPS access.
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import socket
import subprocess
import sys
import time
from zoneinfo import ZoneInfo

SCHEMA_VERSION = 1
LAN_IP = "10.10.20.50"
OOB_IP = "192.168.100.50"
SSH_TARGET = os.environ.get("TRUENAS_SSH_TARGET", f"diag-ro@{LAN_IP}")
OPNSENSE_DNS_IP = "10.10.20.1"
DECLARED_MODE_HOST = "home-internal.pindaroli.org"
DECLARED_MODE_MAP = {
    "10.10.20.56": "FULL",
    "10.10.20.50": "ECO",
    "10.10.20.100": "OFF",
}
TZ = ZoneInfo("Europe/Rome")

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

# Journal queries via single no-arg root wrapper (/mnt/stripe/diag-bin/truenas-diag-root-probe)
data["recent_boots"] = []
data["reset_reasons"] = {"0": None, "-1": None, "-2": None, "-3": None}
data["kernel_hw_errors"] = []
rc, out, _ = run(["sudo", "-n", "/mnt/stripe/diag-bin/truenas-diag-root-probe"], timeout=25)
if rc == 0 and out.strip():
    try:
        probe = json.loads(out)
        if isinstance(probe.get("recent_boots"), list):
            data["recent_boots"] = probe["recent_boots"]
        if isinstance(probe.get("reset_reasons"), dict):
            data["reset_reasons"] = probe["reset_reasons"]
        if isinstance(probe.get("kernel_hw_errors"), list):
            data["kernel_hw_errors"] = probe["kernel_hw_errors"]
        if isinstance(probe.get("prev_boot_tail"), list):
            data["prev_boot_tail"] = probe["prev_boot_tail"]
    except Exception:
        pass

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

# ZFS pools (unprivileged via /dev/zfs 0666)
data["zpool_status_x"] = run(["zpool", "status", "-x"], timeout=10)[1].strip()
rc, out, _ = run(["zpool", "list", "-H", "-o", "name,health,cap"], timeout=10)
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

# TrueNAS alerts (non-dismissed, unprivileged via truenas_readonly_administrators)
alerts = []
rc, out, _ = run(["midclt", "call", "alert.list"], timeout=10)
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

# Replications (unprivileged via truenas_readonly_administrators)
reps = []
rc, out, _ = run(["midclt", "call", "replication.query"], timeout=10)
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

# Tail sync-flood-check.log (direct unprivileged Python read, file is 0644)
try:
    with open("/mnt/oliraid/bin/sync-flood-check.log", "r", encoding="utf-8", errors="replace") as f:
        lines = [l.strip() for l in f.read().splitlines() if l.strip()]
    data["sync_flood_log_tail"] = lines[-5:]
except OSError:
    pass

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
        p = subprocess.run(cmd, capture_output=True, timeout=5, check=False)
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


def main() -> int:
    t0 = time.monotonic()
    ap = argparse.ArgumentParser(description="Stateless read-only TrueNAS diagnostic sensor (v1)")
    ap.add_argument("--stateless", action="store_true", help="Compatibility no-op (always stateless)")
    ap.add_argument("--no-notify", action="store_true", help="Compatibility no-op (never sends notifications)")
    ap.parse_args()

    now = dt.datetime.now(TZ)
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


if __name__ == "__main__":
    raise SystemExit(main())
