#!/usr/bin/env python3
"""Stateless read-only diagnostic sensor for TrueNAS (Schema v2 envelope).

Collects host telemetry over SSH using the dedicated non-root `diag-ro` identity
(with a single no-arg root wrapper `/mnt/stripe/diag-bin/truenas-diag-root-probe`
for journalctl & docker inspect queries) and emits a native Schema v2 envelope
conforming to `schemas/hermes-monitor/sensor-envelope.schema.json`.
No evaluation, no state persistence, no notifications, no SOPS access.
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import re
import socket
import subprocess
import sys
import time
from zoneinfo import ZoneInfo

SCHEMA_VERSION = 2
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
REMOTE_BUDGET_SEC = 35

# Secret-only redaction (R5 / §1.3)
_REDACT_RULES = [
    (re.compile(r"(Authorization\s*:\s*(?:Bearer|Basic|Token)\s+)[^\s\"']+", re.I), r"\1[REDACTED]"),
    (re.compile(r"([a-z][a-z0-9+.-]*://[^/\s:@]+:)[^@\s/]+(@)", re.I), r"\1[REDACTED]\2"),
    (
        re.compile(
            r"(\b[A-Z0-9_]*(?:KEY|TOKEN|SECRET|PASSWORD|PASSWD|CREDENTIAL)[A-Z0-9_]*\s*[=:]\s*)([^\s\"',;}]+|\"[^\"]*\"|'[^']*')",
            re.I,
        ),
        r"\1[REDACTED]",
    ),
    (re.compile(r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----[\s\S]*?-----END [A-Z0-9 ]*PRIVATE KEY-----"), "[REDACTED_PRIVATE_KEY]"),
]


def redact(text: str) -> str:
    out = text
    for pat, repl in _REDACT_RULES:
        out = pat.sub(repl, out)
    return out


def redact_obj(obj: object) -> object:
    if isinstance(obj, str):
        return redact(obj)
    if isinstance(obj, list):
        return [redact_obj(x) for x in obj]
    if isinstance(obj, dict):
        return {k: redact_obj(v) for k, v in obj.items()}
    return obj


REMOTE_SCRIPT = r"""
import datetime, hashlib, json, os, re, subprocess, time

BUDGET_SEC = 35.0
T0 = time.monotonic()

_REDACT_RULES = [
    (re.compile(r"(Authorization\s*:\s*(?:Bearer|Basic|Token)\s+)[^\s\"']+", re.I), r"\1[REDACTED]"),
    (re.compile(r"([a-z][a-z0-9+.-]*://[^/\s:@]+:)[^@\s/]+(@)", re.I), r"\1[REDACTED]\2"),
    (
        re.compile(
            r"(\b[A-Z0-9_]*(?:KEY|TOKEN|SECRET|PASSWORD|PASSWD|CREDENTIAL)[A-Z0-9_]*\s*[=:]\s*)([^\s\"',;}]+|\"[^\"]*\"|'[^']*')",
            re.I,
        ),
        r"\1[REDACTED]",
    ),
    (re.compile(r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----[\s\S]*?-----END [A-Z0-9 ]*PRIVATE KEY-----"), "[REDACTED_PRIVATE_KEY]"),
]

def redact(text):
    if not isinstance(text, str):
        return text
    out = text
    for pat, repl in _REDACT_RULES:
        out = pat.sub(repl, out)
    return out

def remaining(cap):
    rem = BUDGET_SEC - (time.monotonic() - T0)
    if rem <= 0.5:
        return 0.0
    return min(cap, rem)

def run(cmd, timeout=15):
    t = remaining(timeout)
    if t <= 0:
        return -2, "", "remote budget exhausted"
    try:
        p = subprocess.run(cmd, capture_output=True, text=True, timeout=t, check=False)
        return p.returncode, p.stdout, p.stderr
    except subprocess.TimeoutExpired:
        return -3, "", f"timeout after {t:.1f}s"
    except Exception as e:
        return -1, "", str(e)

def read_first(path):
    try:
        with open(path, "r", encoding="utf-8", errors="replace") as f:
            return f.read().strip()
    except Exception:
        return None

def ts_from_midclt_date(val):
    if isinstance(val, dict) and "$date" in val:
        val = val["$date"]
    if isinstance(val, (int, float)) and val > 0:
        # TrueNAS midclt returns milliseconds since epoch
        sec = val / 1000.0 if val > 1e11 else float(val)
        return datetime.datetime.fromtimestamp(sec, tz=datetime.timezone.utc).astimezone().isoformat(timespec="seconds")
    if isinstance(val, str) and val:
        return val
    return None

def sha256_path(path):
    try:
        with open(path, "rb") as f:
            return hashlib.sha256(f.read()).hexdigest()
    except OSError:
        return None

sections = {}
probe_hashes = {
    "truenas_diag_root_probe": sha256_path("/mnt/stripe/diag-bin/truenas-diag-root-probe"),
}

# ---- Section 1: core (runs first) ----
t_sec = time.monotonic()
core = {}
core_err = None
probe_docker = {"docker_ok": False, "items": []}
probe_journal = {"ok": False, "counts_by_unit": {}, "samples": []}
try:
    core["host_time"] = run(["date", "-Is"], timeout=5)[1].strip()
    core["boot_id"] = read_first("/proc/sys/kernel/random/boot_id")
    uptime_raw = read_first("/proc/uptime")
    core["uptime_sec"] = int(float(uptime_raw.split()[0])) if uptime_raw else None
    core["uptime_human"] = run(["uptime"], timeout=5)[1].strip()
    core["loadavg"] = [float(x) for x in (read_first("/proc/loadavg") or "0 0 0").split()[:3]]
    core["kernel"] = run(["uname", "-r"], timeout=5)[1].strip()
    core["cmdline"] = read_first("/proc/cmdline")
    core["bios_version"] = read_first("/sys/class/dmi/id/bios_version")
    core["bios_date"] = read_first("/sys/class/dmi/id/bios_date")
    core["board_name"] = read_first("/sys/class/dmi/id/board_name")

    # CPU freq & idle + NVMe APST
    core["scaling_driver"] = read_first("/sys/devices/system/cpu/cpu0/cpufreq/scaling_driver")
    core["scaling_governor"] = read_first("/sys/devices/system/cpu/cpu0/cpufreq/scaling_governor")
    core["epp"] = read_first("/sys/devices/system/cpu/cpu0/cpufreq/energy_performance_preference")
    cur_freq_raw = read_first("/sys/devices/system/cpu/cpu0/cpufreq/scaling_cur_freq")
    core["cpu_freq_mhz"] = round(int(cur_freq_raw) / 1000) if (cur_freq_raw and cur_freq_raw.isdigit()) else None
    nvme_apst_raw = read_first("/sys/module/nvme_core/parameters/default_ps_max_latency_us")
    core["nvme_apst_latency_us"] = int(nvme_apst_raw) if (nvme_apst_raw and nvme_apst_raw.lstrip("-").isdigit()) else nvme_apst_raw
    core["cpuidle_driver"] = read_first("/sys/devices/system/cpu/cpuidle/current_driver")
    cpuidle_states = sorted(
        d for d in (os.listdir("/sys/devices/system/cpu/cpu0/cpuidle")
                    if os.path.isdir("/sys/devices/system/cpu/cpu0/cpuidle") else [])
        if d.startswith("state")
    )
    core["cpuidle_states"] = cpuidle_states

    # 1s CPU idle sample
    rc, out, _ = run(["vmstat", "1", "2"], timeout=8)
    if rc == 0:
        lines = [l.strip() for l in out.splitlines() if l.strip()]
        if len(lines) >= 2:
            parts = lines[-1].split()
            if len(parts) >= 15:
                try:
                    core["cpu_idle_pct"] = int(parts[14])
                    core["cpu_iowait_pct"] = int(parts[15]) if len(parts) >= 16 else None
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
    core["mem_total_gib"] = round(mem_total / (1024**3), 2) if mem_total else None
    core["mem_avail_gib"] = round(mem_avail / (1024**3), 2) if mem_avail else None
    core["mem_avail_pct"] = round(100.0 * mem_avail / mem_total, 1) if (mem_total and mem_avail is not None) else None

    arc_max_raw = read_first("/sys/module/zfs/parameters/zfs_arc_max")
    core["zfs_arc_max_gib"] = round(int(arc_max_raw) / (1024**3), 2) if (arc_max_raw and arc_max_raw.isdigit()) else None
    arc_size = None
    for line in (read_first("/proc/spl/kstat/zfs/arcstats") or "").splitlines():
        if line.startswith("size "):
            try:
                arc_size = int(line.split()[2])
            except Exception:
                pass
            break
    core["zfs_arc_size_gib"] = round(arc_size / (1024**3), 2) if arc_size is not None else None

    # Root probe (single zero-arg sudo call)
    core["recent_boots"] = []
    core["reset_reasons"] = {"0": None, "-1": None, "-2": None, "-3": None}
    core["kernel_hw_errors"] = []
    core["prev_boot_tail"] = []
    core["prev_boot_shutdown"] = {}
    rc, out, err = run(["sudo", "-n", "/mnt/stripe/diag-bin/truenas-diag-root-probe"], timeout=22)
    if rc == 0 and out.strip():
        try:
            probe = json.loads(out)
            if isinstance(probe.get("recent_boots"), list):
                core["recent_boots"] = probe["recent_boots"]
            if isinstance(probe.get("reset_reasons"), dict):
                core["reset_reasons"] = probe["reset_reasons"]
            if isinstance(probe.get("kernel_hw_errors"), list):
                core["kernel_hw_errors"] = probe["kernel_hw_errors"]
            if isinstance(probe.get("prev_boot_tail"), list):
                core["prev_boot_tail"] = [redact(str(x))[:220] for x in probe["prev_boot_tail"]]
            if isinstance(probe.get("prev_boot_shutdown"), dict):
                core["prev_boot_shutdown"] = probe["prev_boot_shutdown"]
            if isinstance(probe.get("docker_containers"), dict):
                probe_docker = probe["docker_containers"]
            if isinstance(probe.get("journal_err_35m"), dict):
                probe_journal = probe["journal_err_35m"]
        except Exception as e:
            core_err = f"probe json parse error: {e}"
    elif rc != 0:
        core_err = f"probe rc={rc}: {redact(err or out)[:180]}"

    # EDAC counters
    edac_ce = read_first("/sys/devices/system/edac/mc/mc0/ce_count")
    edac_ue = read_first("/sys/devices/system/edac/mc/mc0/ue_count")
    core["edac_ce"] = int(edac_ce) if (edac_ce and edac_ce.isdigit()) else None
    core["edac_ue"] = int(edac_ue) if (edac_ue and edac_ue.isdigit()) else None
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
    core["edac_dimm_errors"] = dimm_errs

    # Sensors (temps & Vcore)
    sensors = {"cpu_tctl_c": None, "vcore_v": None, "nvme_c": {}, "dimm_c": [], "drive_c": []}
    rc, out, _ = run(["sensors", "-j"], timeout=8)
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
    core["sensors"] = sensors

    # UPS
    ups = {}
    rc, out, _ = run(["upsc", "ups@localhost"], timeout=6)
    if rc == 0:
        for l in out.splitlines():
            if ":" in l:
                k, v = l.split(":", 1)
                k = k.strip()
                if k in ("ups.status", "battery.charge", "input.voltage", "ups.load"):
                    ups[k] = v.strip()
    core["ups"] = ups

    # ZFS pools
    core["zpool_status_x"] = run(["zpool", "status", "-x"], timeout=8)[1].strip()
    rc, out, _ = run(["zpool", "list", "-H", "-o", "name,health,cap"], timeout=8)
    pools = []
    if rc == 0:
        for l in out.splitlines():
            parts = l.split("\t")
            if len(parts) == 3:
                pools.append({"name": parts[0], "health": parts[1], "cap": parts[2]})
    core["pools"] = pools

    # Core services
    svcs = {}
    for s in ("middlewared", "smbd", "nfs-server", "docker"):
        rc, out, _ = run(["systemctl", "is-active", s], timeout=4)
        svcs[s] = out.strip() or f"rc={rc}"
    core["services"] = svcs

    # TrueNAS alerts (non-dismissed, redacted)
    alerts = []
    rc, out, _ = run(["midclt", "call", "alert.list"], timeout=8)
    if rc == 0 and out.strip():
        try:
            for a in json.loads(out):
                if not a.get("dismissed"):
                    alerts.append({
                        "level": a.get("level"),
                        "klass": a.get("klass"),
                        "formatted": redact(a.get("formatted") or "")[:180],
                    })
        except Exception:
            pass
    core["alerts"] = alerts

    # Tail sync-flood-check.log
    try:
        with open("/mnt/oliraid/bin/sync-flood-check.log", "r", encoding="utf-8", errors="replace") as f:
            lines = [redact(l.strip()) for l in f.read().splitlines() if l.strip()]
        core["sync_flood_log_tail"] = lines[-5:]
    except OSError:
        pass
except Exception as e:
    core_err = redact(str(e))[:200]

# ---- Section 2: backup_tasks (best-effort, single replication.query) ----
t_bt = time.monotonic()
bt_tasks = []
bt_failed_jobs = []
bt_errors = []
core_reps = []

def add_task(kind, tid, name, enabled, state, last_run_ts, error):
    bt_tasks.append({
        "kind": kind,
        "id": tid,
        "name": str(name or f"{kind}-{tid}")[:80],
        "enabled": bool(enabled),
        "state": str(state).upper() if state else "UNKNOWN",
        "last_run_ts": last_run_ts,
        "error": redact(str(error))[:200] if error else None,
    })

def call_midclt_json(method, args=None, timeout=6):
    cmd = ["midclt", "call", method] + [json.dumps(a) for a in (args or [])]
    rc, out, err = run(cmd, timeout=timeout)
    if rc != 0:
        bt_errors.append(f"{method}: rc={rc} {redact(err or out)[:80]}")
        return None
    if not out.strip():
        return []
    try:
        return json.loads(out)
    except Exception as e:
        bt_errors.append(f"{method}: json {e}")
        return None

if remaining(2.0) > 0:
    reps_raw = call_midclt_json("replication.query", timeout=6)
    if isinstance(reps_raw, list):
        for r in reps_raw:
            st = r.get("state") or {}
            err_txt = redact(st.get("error") or "")[:160] if st.get("error") else None
            core_reps.append({
                "id": r.get("id"),
                "name": r.get("name"),
                "enabled": r.get("enabled"),
                "state": st.get("state"),
                "error": err_txt,
            })
            add_task(
                "replication",
                r.get("id"),
                r.get("name"),
                r.get("enabled"),
                st.get("state"),
                ts_from_midclt_date(st.get("datetime")),
                st.get("error"),
            )

if remaining(2.0) > 0:
    rsync_raw = call_midclt_json("rsynctask.query", timeout=6)
    if isinstance(rsync_raw, list):
        for r in rsync_raw:
            job = r.get("job") if isinstance(r.get("job"), dict) else {}
            st = r.get("state") if isinstance(r.get("state"), dict) else {}
            state_val = job.get("state") or st.get("state")
            last_ts = ts_from_midclt_date(job.get("time_finished") or st.get("datetime"))
            err_val = job.get("error") or st.get("error")
            name = r.get("desc") or r.get("dataset") or r.get("path")
            add_task("rsync", r.get("id"), name, r.get("enabled"), state_val, last_ts, err_val)

if remaining(2.0) > 0:
    cs_raw = call_midclt_json("cloudsync.query", timeout=6)
    if isinstance(cs_raw, list):
        for r in cs_raw:
            job = r.get("job") if isinstance(r.get("job"), dict) else {}
            st = r.get("state") if isinstance(r.get("state"), dict) else {}
            state_val = job.get("state") or st.get("state")
            last_ts = ts_from_midclt_date(job.get("time_finished") or st.get("datetime"))
            err_val = job.get("error") or st.get("error")
            name = r.get("description") or r.get("path")
            add_task("cloudsync", r.get("id"), name, r.get("enabled"), state_val, last_ts, err_val)

if remaining(2.0) > 0:
    snap_raw = call_midclt_json("pool.snapshottask.query", timeout=6)
    if isinstance(snap_raw, list):
        for r in snap_raw:
            st = r.get("state") if isinstance(r.get("state"), dict) else {}
            add_task(
                "snapshot",
                r.get("id"),
                r.get("dataset"),
                r.get("enabled"),
                st.get("state"),
                ts_from_midclt_date(st.get("datetime")),
                st.get("error"),
            )

if remaining(2.0) > 0:
    jobs_raw = call_midclt_json(
        "core.get_jobs",
        [[["state", "=", "FAILED"]], {"select": ["id", "method", "state", "time_finished", "error"]}],
        timeout=6,
    )
    if isinstance(jobs_raw, list):
        cutoff = time.time() - 86400
        for j in jobs_raw:
            tf = j.get("time_finished")
            sec = None
            if isinstance(tf, dict) and "$date" in tf:
                v = tf["$date"]
                sec = v / 1000.0 if v > 1e11 else float(v)
            elif isinstance(tf, (int, float)):
                sec = tf / 1000.0 if tf > 1e11 else float(tf)
            if sec is not None and sec >= cutoff:
                bt_failed_jobs.append({
                    "id": j.get("id"),
                    "method": j.get("method"),
                    "state": j.get("state"),
                    "time_finished": ts_from_midclt_date(tf),
                    "error": redact(str(j.get("error") or ""))[:200] or None,
                })

core["replications"] = core_reps
sections["core"] = {
    "ok": core_err is None,
    "ms": max(0, int((time.monotonic() - t_sec) * 1000)),
    "error": core_err,
    "data": core,
}
sections["backup_tasks"] = {
    "ok": len(bt_errors) == 0,
    "ms": max(0, int((time.monotonic() - t_bt) * 1000)),
    "error": "; ".join(bt_errors)[:250] if bt_errors else None,
    "data": {
        "tasks": bt_tasks,
        "failed_jobs_24h": bt_failed_jobs[:20],
    },
}

# ---- Section 3: docker_containers (from root probe) ----
sections["docker_containers"] = {
    "ok": bool(probe_docker.get("docker_ok", False)),
    "ms": 0,
    "error": None if probe_docker.get("docker_ok") else "docker inspect failed",
    "data": probe_docker,
}

# ---- Section 4: os_health (best-effort, unprivileged + journal_err_35m from probe) ----
t_os = time.monotonic()
os_err = []
systemd_failed = []
rc, out, err = run(["systemctl", "--failed", "--no-legend", "--no-pager"], timeout=5)
if rc == 0:
    for line in out.splitlines():
        parts = line.split()
        if parts:
            unit = parts[0].lstrip("●*")
            if unit:
                systemd_failed.append(unit)
else:
    os_err.append(f"systemctl --failed rc={rc}")

os_svcs = {}
for label, unit in (("truenas_s3", "truenas_s3.service"), ("nut_server", "nut-server.service")):
    rc, out, _ = run(["systemctl", "is-active", unit], timeout=4)
    os_svcs[label] = out.strip() or f"rc={rc}"

root_fs_used_pct = None
rc, out, _ = run(["df", "-P", "/"], timeout=4)
if rc == 0:
    lines = [l.strip() for l in out.splitlines() if l.strip()]
    if len(lines) >= 2:
        parts = lines[-1].split()
        if len(parts) >= 5 and parts[4].endswith("%"):
            try:
                root_fs_used_pct = int(parts[4].rstrip("%"))
            except ValueError:
                pass

sections["os_health"] = {
    "ok": len(os_err) == 0 and bool(probe_journal.get("ok", True)),
    "ms": max(0, int((time.monotonic() - t_os) * 1000)),
    "error": "; ".join(os_err)[:200] if os_err else (None if probe_journal.get("ok", True) else "journal_err_35m failed"),
    "data": {
        "systemd_failed": sorted(systemd_failed),
        "services": os_svcs,
        "root_fs_used_pct": root_fs_used_pct,
        "journal_err_35m": probe_journal,
    },
}

print(json.dumps({
    "sections": sections,
    "probe_hashes": probe_hashes,
    "epoch_id": core.get("boot_id"),
}, ensure_ascii=False))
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
        return None, redact(str(e))
    if p.returncode != 0:
        return None, redact((p.stderr or p.stdout or f"ssh rc={p.returncode}").strip())[:300]
    try:
        return json.loads(p.stdout), None
    except Exception as e:
        return None, f"invalid JSON from remote: {e}"


def main() -> int:
    t0 = time.monotonic()
    ap = argparse.ArgumentParser(description="Stateless read-only TrueNAS diagnostic sensor (Schema v2)")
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
    duration_ms = max(0, int((time.monotonic() - t0) * 1000))

    if remote is not None and isinstance(remote.get("sections"), dict):
        sections = remote["sections"]
        core_sec = sections.get("core")
        if isinstance(core_sec, dict) and isinstance(core_sec.get("data"), dict):
            core_sec["data"]["reachability"] = reach
            core_sec["data"]["ssh_ok"] = True
            core_sec["data"]["ssh_error"] = None
            core_sec["data"]["collector_duration_ms"] = duration_ms
        envelope = {
            "system": "truenas",
            "schema_version": SCHEMA_VERSION,
            "collected_at": now.isoformat(timespec="seconds"),
            "reachable": True,
            "declared_mode": declared_mode,
            "epoch_id": remote.get("epoch_id"),
            "sections": redact_obj(sections),
            "probe_hashes": remote.get("probe_hashes") or {},
        }
    else:
        envelope = {
            "system": "truenas",
            "schema_version": SCHEMA_VERSION,
            "collected_at": now.isoformat(timespec="seconds"),
            "reachable": False,
            "declared_mode": declared_mode,
            "epoch_id": None,
            "sections": {
                "core": {
                    "ok": False,
                    "ms": duration_ms,
                    "error": redact(ssh_err or "unreachable"),
                    "data": {
                        "reachability": reach,
                        "ssh_ok": False,
                        "ssh_error": redact(ssh_err or "unreachable"),
                        "collector_duration_ms": duration_ms,
                    },
                }
            },
            "probe_hashes": {},
        }

    print(json.dumps(envelope, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
