"""TrueNAS v1 anomaly rules and Telegram alert formatting (1:1 port of legacy tick)."""

from __future__ import annotations

import datetime as dt
from typing import Any

SYSTEM_NAME = "truenas"
EXECUTOR_URL = "http://10.10.20.10:8100/executor/api/run/truenas_sync_flood_diag"
SYNC_FLOOD_CODE = "0x08000800"

# Keys whose scope is "condition" (cleared from sent_anomaly_keys once healthy)
CONDITION_KEY_PREFIXES = ("zpool:", "service:", "edac:", "ups:")


def is_condition_key(key: str) -> bool:
    return key.startswith(CONDITION_KEY_PREFIXES)


def evaluate_anomalies(env: dict[str, Any], raw_rec: dict[str, Any], state: dict[str, Any]) -> list[dict[str, Any]]:
    anomalies: list[dict[str, Any]] = []
    boot_id = env.get("epoch_id") or raw_rec.get("boot_id")
    last_boot_id = state.get("last_boot_id")
    r0 = (raw_rec.get("reset_reasons") or {}).get("0") or ""

    if last_boot_id and boot_id and boot_id != last_boot_id:
        if SYNC_FLOOD_CODE in r0:
            anomalies.append({
                "key": f"sync_flood:{boot_id}",
                "severity": "CRITICAL",
                "scope": "epoch",
                "notify_immediate": True,
                "msg": f"Nuovo SYNC FLOOD ({SYNC_FLOOD_CODE})! Uptime={raw_rec.get('uptime_human')}. Reset reason: {r0}",
            })
        else:
            anomalies.append({
                "key": f"reboot:{boot_id}",
                "severity": "WARN",
                "scope": "epoch",
                "notify_immediate": True,
                "msg": f"Nuovo boot rilevato (non sync flood): {r0 or 'sconosciuto'} | uptime={raw_rec.get('uptime_sec')}s",
            })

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

    # WARN (digest-only, not alerted immediately on Telegram)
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
