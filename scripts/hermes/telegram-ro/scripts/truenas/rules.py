"""TrueNAS v2 anomaly rules and Telegram alert formatting."""

from __future__ import annotations

import datetime as dt
from typing import Any

SYSTEM_NAME = "truenas"
EXECUTOR_URL = "http://10.10.20.10:8100/executor/api/run/truenas_sync_flood_diag"
SYNC_FLOOD_CODE = "0x08000800"
CLEAN_RESET_CODES = ("0x00080800", "0x00200800")

# Verified against scripts/truenas/diag-ro/truenas-diag-root-probe by unit test.
EXPECTED_ROOT_PROBE_SHA256 = "1ea16ca184480153f60e60293a138153ee4a950a3326fad1723e7c67b5e73c23"

# S5: baselines live here (never in Hermes config.yaml).
SYSTEMD_FAILED_BASELINE: frozenset[str] = frozenset()
# R5-3A: empty allowlist by default.
DOCKER_IGNORED_CONTAINERS: frozenset[str] = frozenset()

RESTART_LOOP_WINDOW_SEC = 3600
RESTART_LOOP_MIN_DELTA = 3
ROOT_FS_WARN_PCT = 85

# High-frequency backup tasks (hourly with automatic retry):
# 1st error tick -> WARN (history + digest); >=2 consecutive ticks OR >=2 episodes in 24h -> CRITICAL.
HOURLY_BACKUP_KINDS: frozenset[str] = frozenset({"replication", "snapshot"})
BACKUP_HOURLY_PERSIST_TICKS = 2
BACKUP_FLAP_WINDOW_SEC = 86400
BACKUP_FLAP_MIN_EVENTS = 2

# Keys whose scope is "condition" (cleared from sent_anomaly_keys once healthy)
CONDITION_KEY_PREFIXES = (
    "zpool:",
    "service:",
    "edac:",
    "ups:",
    "backup:",
    "container:",
    "systemd_failed:",
    "probe_hash:",
)


def is_condition_key(key: str) -> bool:
    return key.startswith(CONDITION_KEY_PREFIXES)


def _format_downtime(sec: int | None) -> str:
    if sec is None:
        return "n/d"
    mins, rem = divmod(max(0, int(sec)), 60)
    hours, mins = divmod(mins, 60)
    if hours:
        return f"{hours}h{mins:02d}m{rem:02d}s ({sec}s)"
    return f"{mins}m{rem:02d}s ({sec}s)"


def _parse_ts_epoch(env: dict[str, Any], raw_rec: dict[str, Any]) -> float:
    ts_raw = env.get("collected_at") or raw_rec.get("timestamp")
    if isinstance(ts_raw, str) and ts_raw:
        try:
            return dt.datetime.fromisoformat(ts_raw).timestamp()
        except Exception:
            pass
    return dt.datetime.now(dt.timezone.utc).timestamp()


def _is_clean_oneshot(c: dict[str, Any]) -> bool:
    return (
        str(c.get("state") or "").lower() == "exited"
        and int(c.get("exit_code") or 0) == 0
        and str(c.get("restart_policy") or "no").lower() == "no"
    )


def evaluate_anomalies(env: dict[str, Any], raw_rec: dict[str, Any], state: dict[str, Any]) -> list[dict[str, Any]]:
    anomalies: list[dict[str, Any]] = []
    boot_id = env.get("epoch_id") or raw_rec.get("boot_id")
    last_boot_id = state.get("last_boot_id")
    r0 = (raw_rec.get("reset_reasons") or {}).get("0") or ""
    pbs = raw_rec.get("prev_boot_shutdown") if isinstance(raw_rec.get("prev_boot_shutdown"), dict) else {}

    # 1. Reboot / sync flood / unclean reboot (RT3)
    if last_boot_id and boot_id and boot_id != last_boot_id:
        if SYNC_FLOOD_CODE in r0:
            anomalies.append({
                "key": f"sync_flood:{boot_id}",
                "severity": "CRITICAL",
                "scope": "epoch",
                "notify_immediate": True,
                "msg": f"Nuovo SYNC FLOOD ({SYNC_FLOOD_CODE})! Uptime={raw_rec.get('uptime_human')}. Reset reason: {r0}",
            })
        elif (
            not any(code in r0 for code in CLEAN_RESET_CODES)
            and pbs.get("prev_boot_clean_shutdown") is False
        ):
            dt_str = _format_downtime(pbs.get("estimated_downtime_sec"))
            anomalies.append({
                "key": f"unclean_reboot:{boot_id}",
                "severity": "CRITICAL",
                "scope": "epoch",
                "notify_immediate": True,
                "msg": (
                    f"Riavvio NON pulito / blocco rilevato! Fermo stimato (journal): {dt_str} | "
                    f"prev_last={pbs.get('prev_boot_last_ts') or 'n/d'} -> "
                    f"curr_start={pbs.get('curr_boot_start_ts') or 'n/d'} | "
                    f"r0={r0 or 'assente'} | uptime={raw_rec.get('uptime_sec')}s"
                ),
            })
        else:
            anomalies.append({
                "key": f"reboot:{boot_id}",
                "severity": "WARN",
                "scope": "epoch",
                "notify_immediate": True,
                "msg": f"Nuovo boot rilevato (non sync flood): {r0 or 'sconosciuto'} | uptime={raw_rec.get('uptime_sec')}s",
            })

    # 2. Core v1 checks
    zps = (raw_rec.get("zpool_status_x") or "").strip()
    if zps and zps != "all pools are healthy":
        anomalies.append({
            "key": f"zpool:{zps[:60]}",
            "severity": "CRITICAL",
            "scope": "condition",
            "notify_immediate": True,
            "msg": f"Stato pool ZFS anomalo: {zps[:200]}",
        })

    for svc, st in (raw_rec.get("services") or {}).items():
        if st != "active":
            anomalies.append({
                "key": f"service:{svc}:{st}",
                "severity": "CRITICAL",
                "scope": "condition",
                "notify_immediate": True,
                "msg": f"Servizio core TrueNAS `{svc}` non attivo ({st}).",
            })

    if (raw_rec.get("edac_ce") or 0) > 0 or (raw_rec.get("edac_ue") or 0) > 0:
        anomalies.append({
            "key": f"edac:{raw_rec.get('edac_ce')}:{raw_rec.get('edac_ue')}",
            "severity": "CRITICAL",
            "scope": "condition",
            "notify_immediate": True,
            "msg": f"Errori EDAC RAM rilevati: CE={raw_rec.get('edac_ce')}, UE={raw_rec.get('edac_ue')}, dimm={raw_rec.get('edac_dimm_errors')}",
        })

    ups_status = (raw_rec.get("ups") or {}).get("ups.status", "")
    if ups_status and not ups_status.startswith("OL"):
        anomalies.append({
            "key": f"ups:{ups_status}",
            "severity": "CRITICAL",
            "scope": "condition",
            "notify_immediate": True,
            "msg": f"UPS non in linea (OL): status={ups_status}, carica={(raw_rec.get('ups') or {}).get('battery.charge')}%",
        })

    # 3. Backup tasks (R5-1A: enabled only, scope=condition;
    # hourly kinds degrade 1st isolated tick to WARN, escalating on persistence >=2 ticks or >=2 episodes/24h)
    sections = env.get("sections") or {}
    bt_data = (sections.get("backup_tasks") or {}).get("data") or {}
    now_ts_bt = _parse_ts_epoch(env, raw_rec)
    bt_cutoff = now_ts_bt - BACKUP_FLAP_WINDOW_SEC
    raw_bt_state = state.get("backup_error_state")
    bt_state: dict[str, dict[str, Any]] = dict(raw_bt_state) if isinstance(raw_bt_state, dict) else {}
    active_failed_keys: set[str] = set()

    for task in bt_data.get("tasks") or []:
        if not isinstance(task, dict) or not task.get("enabled"):
            continue
        t_state = str(task.get("state") or "").upper()
        if t_state not in ("FAILED", "ERROR"):
            continue
        kind = str(task.get("kind") or "task").lower()
        tid = task.get("id")
        name = task.get("name") or f"{kind}-{tid}"
        err = task.get("error") or ""
        last_run_ts = task.get("last_run_ts")
        bkey = f"backup:{kind}:{tid}"
        active_failed_keys.add(bkey)

        if kind in HOURLY_BACKUP_KINDS:
            entry = bt_state.get(bkey) if isinstance(bt_state.get(bkey), dict) else {}
            prev_consec = int(entry.get("consecutive_ticks") or 0)
            prev_run_ts = entry.get("last_err_run_ts")
            events = [
                float(t) for t in (entry.get("error_events_24h") or [])
                if isinstance(t, (int, float)) and float(t) >= bt_cutoff
            ]
            if prev_consec == 0 or (last_run_ts and last_run_ts != prev_run_ts):
                events.append(now_ts_bt)
            consec = prev_consec + 1
            bt_state[bkey] = {
                "consecutive_ticks": consec,
                "last_err_run_ts": last_run_ts,
                "error_events_24h": events[-24:],
            }

            is_persistent = consec >= BACKUP_HOURLY_PERSIST_TICKS
            is_flapping = len(events) >= BACKUP_FLAP_MIN_EVENTS
            if is_persistent or is_flapping:
                reason = (
                    f"persistente ({consec} tick)"
                    if is_persistent
                    else f"flapping ({len(events)} episodi/24h)"
                )
                anomalies.append({
                    "key": bkey,
                    "severity": "CRITICAL",
                    "scope": "condition",
                    "notify_immediate": True,
                    "msg": f"Backup task {kind} #{tid} (`{name}`) in stato {t_state} [{reason}]: {err[:140]}",
                })
            else:
                anomalies.append({
                    "key": bkey,
                    "severity": "WARN",
                    "scope": "condition",
                    "notify_immediate": False,
                    "msg": f"Backup task {kind} #{tid} (`{name}`) in stato {t_state} [1° tick, monitorato]: {err[:140]}",
                })
        else:
            anomalies.append({
                "key": bkey,
                "severity": "CRITICAL",
                "scope": "condition",
                "notify_immediate": True,
                "msg": f"Backup task {kind} #{tid} (`{name}`) in stato {t_state}: {err[:140]}",
            })

    # Reset consecutive counter for recovered tasks while preserving 24h flapping window
    cleaned_bt_state: dict[str, dict[str, Any]] = {}
    for bkey, entry in bt_state.items():
        if not isinstance(entry, dict):
            continue
        events = [
            float(t) for t in (entry.get("error_events_24h") or [])
            if isinstance(t, (int, float)) and float(t) >= bt_cutoff
        ]
        if bkey in active_failed_keys:
            cleaned_bt_state[bkey] = entry
        elif events:
            cleaned_bt_state[bkey] = {
                "consecutive_ticks": 0,
                "last_err_run_ts": entry.get("last_err_run_ts"),
                "error_events_24h": events[-24:],
            }
    state["backup_error_state"] = cleaned_bt_state

    # 4. Docker containers (R5-3A + RT3 cumulative restart delta in 1h)
    dc_data = (sections.get("docker_containers") or {}).get("data") or {}
    if dc_data.get("docker_ok") is True:
        now_ts = _parse_ts_epoch(env, raw_rec)
        restart_hist = state.get("container_restart_history")
        if not isinstance(restart_hist, dict) or (last_boot_id and boot_id and boot_id != last_boot_id):
            restart_hist = {}
        cutoff = now_ts - RESTART_LOOP_WINDOW_SEC

        for c in dc_data.get("items") or []:
            if not isinstance(c, dict):
                continue
            name = str(c.get("name") or "").strip()
            if not name or name in DOCKER_IGNORED_CONTAINERS:
                continue
            cid = str(c.get("id") or "")[:12]
            c_state = str(c.get("state") or "unknown").lower()
            health = str(c.get("health") or "").lower()
            oom = bool(c.get("oom_killed", False))
            rcount = int(c.get("restart_count") or 0)

            if oom:
                anomalies.append({
                    "key": f"container:{name}:oom_killed",
                    "severity": "CRITICAL",
                    "scope": "condition",
                    "notify_immediate": True,
                    "msg": f"Container `{name}` terminato per OOM (OOMKilled=true).",
                })
            if health == "unhealthy":
                anomalies.append({
                    "key": f"container:{name}:unhealthy",
                    "severity": "CRITICAL",
                    "scope": "condition",
                    "notify_immediate": True,
                    "msg": f"Container `{name}` in stato `unhealthy`.",
                })
            if c_state != "running" and not _is_clean_oneshot(c):
                anomalies.append({
                    "key": f"container:{name}:stopped",
                    "severity": "CRITICAL",
                    "scope": "condition",
                    "notify_immediate": True,
                    "msg": f"Container `{name}` fermo (state={c_state}, exit_code={c.get('exit_code')}, policy={c.get('restart_policy')}).",
                })

            # Cumulative restart-loop detection over 1h window for same container ID[:12]
            samples = restart_hist.get(name) if isinstance(restart_hist.get(name), list) else []
            kept = [
                s for s in samples
                if isinstance(s, list) and len(s) == 3 and s[1] == cid and float(s[0]) >= cutoff and int(s[2]) <= rcount
            ]
            if kept:
                min_prev = min(int(s[2]) for s in kept)
                if rcount - min_prev >= RESTART_LOOP_MIN_DELTA:
                    anomalies.append({
                        "key": f"container:{name}:restart_loop",
                        "severity": "CRITICAL",
                        "scope": "condition",
                        "notify_immediate": True,
                        "msg": f"Container `{name}` in restart-loop (+{rcount - min_prev} restart in 1h, totale={rcount}).",
                    })
            kept.append([now_ts, cid, rcount])
            restart_hist[name] = kept[-12:]

        state["container_restart_history"] = restart_hist

    # 5. OS health (S5 baseline + root FS warning)
    os_data = (sections.get("os_health") or {}).get("data") or {}
    for unit in os_data.get("systemd_failed") or []:
        if unit and unit not in SYSTEMD_FAILED_BASELINE:
            anomalies.append({
                "key": f"systemd_failed:{unit}",
                "severity": "CRITICAL",
                "scope": "condition",
                "notify_immediate": True,
                "msg": f"Unit systemd fallita fuori baseline: `{unit}`.",
            })

    root_pct = os_data.get("root_fs_used_pct")
    if root_pct is not None and int(root_pct) >= ROOT_FS_WARN_PCT:
        anomalies.append({
            "key": f"fs_root:{boot_id}",
            "severity": "WARN",
            "scope": "epoch",
            "notify_immediate": False,
            "msg": f"Spazio filesystem `/` elevato: {root_pct}%.",
        })

    # 6. Probe hash integrity check (v2 envelopes carrying probe_hashes)
    probe_hashes = env.get("probe_hashes") or {}
    if "truenas_diag_root_probe" in probe_hashes:
        actual_sha = probe_hashes.get("truenas_diag_root_probe")
        if actual_sha != EXPECTED_ROOT_PROBE_SHA256:
            anomalies.append({
                "key": "probe_hash:truenas_diag_root_probe",
                "severity": "CRITICAL",
                "scope": "condition",
                "notify_immediate": True,
                "msg": (
                    f"Hash wrapper truenas-diag-root-probe inatteso: "
                    f"live={str(actual_sha)[:12]} expected={EXPECTED_ROOT_PROBE_SHA256[:12]}."
                ),
            })

    # 7. WARN (digest-only, not alerted immediately on Telegram)
    hw_errs = raw_rec.get("kernel_hw_errors") or []
    if hw_errs:
        anomalies.append({
            "key": f"hwerr:{boot_id}:{len(hw_errs)}",
            "severity": "WARN",
            "scope": "epoch",
            "notify_immediate": False,
            "msg": f"Rilevati {len(hw_errs)} errori kernel HW/I-O nel boot corrente: {hw_errs[-1][:160]}",
        })

    mem_pct = raw_rec.get("mem_avail_pct")
    if mem_pct is not None and mem_pct < 12.0:
        anomalies.append({
            "key": f"mem:{boot_id}",
            "severity": "WARN",
            "scope": "epoch",
            "notify_immediate": False,
            "msg": f"Memoria disponibile bassa: {raw_rec.get('mem_avail_gib')} GiB ({mem_pct}%)",
        })

    sensors = raw_rec.get("sensors") or {}
    tctl = sensors.get("cpu_tctl_c")
    if tctl is not None and float(tctl) >= 90.0:
        anomalies.append({
            "key": f"temp_cpu:{boot_id}",
            "severity": "WARN",
            "scope": "epoch",
            "notify_immediate": False,
            "msg": f"Temperatura CPU Tctl elevata: {tctl}°C",
        })

    nvme_max = sensors.get("nvme_max_c")
    if nvme_max is not None and float(nvme_max) >= 75.0:
        anomalies.append({
            "key": f"temp_nvme:{boot_id}",
            "severity": "WARN",
            "scope": "epoch",
            "notify_immediate": False,
            "msg": f"Temperatura NVMe elevata: {nvme_max}°C",
        })

    return anomalies


def format_unreachable_anomaly(declared_mode: str, consec: int) -> dict[str, Any]:
    return {
        "key": "unreachable",
        "severity": "CRITICAL",
        "msg": f"TrueNAS irraggiungibile (declared_mode={declared_mode}, consecutive_down={consec})",
    }


def format_collector_error(now: dt.datetime, err_msg: str) -> str:
    return (
        f"🚨 [TrueNAS Diag] Sensore irraggiungibile (homelab-executor)\n"
        f"Ora: {now.strftime('%Y-%m-%d %H:%M %Z')}\n"
        f"Errore: {err_msg}"
    )


def format_down(now: dt.datetime, consec: int, declared_mode: str, raw_rec: dict[str, Any]) -> str:
    reach = raw_rec.get("reachability") or {}
    return (
        f"🚨 [TrueNAS Diag] TrueNAS IRRAGGIUNGIBILE ({consec} tick consecutivi)\n"
        f"Ora: {now.strftime('%Y-%m-%d %H:%M %Z')}\n"
        f"Modalità dichiarata (DNS): {declared_mode}\n"
        f"LAN: ping={reach.get('lan_ping')}, ssh={reach.get('lan_ssh_port')}\n"
        f"OOB: ping={reach.get('oob_ping')}, ssh={reach.get('oob_ssh_port')}\n"
        f"Errore: {raw_rec.get('ssh_error')}"
    )


def format_recovery(now: dt.datetime, raw_rec: dict[str, Any]) -> str:
    return (
        f"✅ [TrueNAS Diag] TrueNAS tornato raggiungibile ({now.strftime('%Y-%m-%d %H:%M %Z')})\n"
        f"Uptime: {raw_rec.get('uptime_human')}\n"
        f"Reset reason: {(raw_rec.get('reset_reasons') or {}).get('0')}"
    )


def format_alerts(now: dt.datetime, to_send: list[dict[str, Any]], raw_rec: dict[str, Any]) -> str:
    header = f"🚨 [TrueNAS Diag] {len(to_send)} anomalia/e rilevata/e ({now.strftime('%Y-%m-%d %H:%M %Z')})"
    lines = [header] + [f"- [{a['severity']}] {a['msg']}" for a in to_send]
    sensors = raw_rec.get("sensors") or {}
    lines.append(
        f"Pool: {raw_rec.get('zpool_status_x')} | "
        f"Tctl: {sensors.get('cpu_tctl_c')}°C | "
        f"Vcore: {sensors.get('vcore_v')}V | "
        f"MemAvail: {raw_rec.get('mem_avail_pct')}%"
    )
    return "\n".join(lines)
