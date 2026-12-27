#!/usr/bin/env python3
"""Deterministic TrueNAS sync-flood monitor tick (runs under Hermes cron --no-agent).

Calls homelab-executor RO REST API, persists monthly JSONL history and atomic
state.json, and prints to stdout ONLY when a Telegram alert should be delivered
(empty stdout = silent).
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import os
from pathlib import Path
import sys
import urllib.error
import urllib.request
from zoneinfo import ZoneInfo

HERMES_HOME = Path(os.environ.get("HERMES_HOME") or Path(__file__).resolve().parent.parent)
EXECUTOR_URL = "http://10.10.20.10:8100/executor/api/run/truenas_sync_flood_diag"
TZ = ZoneInfo("Europe/Rome")
UNREACHABLE_COOLDOWN_SEC = 7200
SYNC_FLOOD_CODE = "0x08000800"
RETENTION_MONTHS = 12


def load_dotenv(env_path: Path) -> None:
    if not env_path.is_file():
        return
    for raw in env_path.read_text(encoding="utf-8", errors="replace").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        k = k.strip()
        if k and k not in os.environ:
            os.environ[k] = v.strip()


def load_state(state_path: Path) -> dict:
    if state_path.is_file():
        try:
            return json.loads(state_path.read_text(encoding="utf-8"))
        except Exception:
            pass
    return {}


def save_state_atomic(state_path: Path, state: dict) -> None:
    state_path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = state_path.with_suffix(".json.tmp")
    tmp_path.write_text(json.dumps(state, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    os.replace(tmp_path, state_path)


def append_history(state_dir: Path, record: dict, now: dt.datetime) -> Path:
    state_dir.mkdir(parents=True, exist_ok=True)
    hist_path = state_dir / f"history-{now.strftime('%Y-%m')}.jsonl"
    with hist_path.open("a", encoding="utf-8") as f:
        f.write(json.dumps(record, ensure_ascii=False, separators=(",", ":")) + "\n")
    return hist_path


def prune_old_history(state_dir: Path, now: dt.datetime) -> None:
    if not state_dir.is_dir():
        return
    cur_ym = now.year * 12 + (now.month - 1)
    for p in state_dir.glob("history-????-??.jsonl"):
        stem = p.stem  # history-YYYY-MM
        try:
            parts = stem.split("-")
            y, m = int(parts[1]), int(parts[2])
            if cur_ym - (y * 12 + (m - 1)) >= RETENTION_MONTHS:
                p.unlink(missing_ok=True)
        except Exception:
            continue


def call_executor(timeout: int = 60) -> tuple[dict | None, str | None]:
    token = os.environ.get("EXECUTOR_RO_TOKEN", "").strip()
    if not token:
        return None, "EXECUTOR_RO_TOKEN non configurato"
    req = urllib.request.Request(
        EXECUTOR_URL,
        data=b"{}",
        headers={
            "Authorization": f"Bearer {token}",
            "Content-Type": "application/json",
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            if resp.status != 200:
                return None, f"HTTP {resp.status}"
            outer = json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        return None, f"HTTP {exc.code}: {exc.reason}"
    except Exception as exc:
        return None, str(exc)[:250]

    if outer.get("status") != "success" or outer.get("returncode") != 0:
        err = (outer.get("stderr") or outer.get("stdout") or outer.get("status") or "executor error")
        return None, f"executor status={outer.get('status')} rc={outer.get('returncode')}: {str(err)[:200]}"
    try:
        rec = json.loads(outer.get("stdout") or "")
    except Exception as exc:
        return None, f"invalid sensor JSON: {exc}"
    if not isinstance(rec, dict):
        return None, "sensor payload is not a JSON object"
    return rec, None


def evaluate_anomalies(rec: dict, state: dict) -> list[dict]:
    anomalies: list[dict] = []
    boot_id = rec.get("boot_id")
    last_boot_id = state.get("last_boot_id")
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

    ups_status = (rec.get("ups") or {}).get("ups.status", "")
    if ups_status and not ups_status.startswith("OL"):
        anomalies.append({
            "key": f"ups:{ups_status}",
            "severity": "CRITICAL",
            "msg": f"UPS non in linea (OL): status={ups_status}, carica={(rec.get('ups') or {}).get('battery.charge')}%",
        })

    # WARN (digest-only, not alerted immediately on Telegram)
    hw_errs = rec.get("kernel_hw_errors") or []
    if hw_errs:
        anomalies.append({
            "key": f"hwerr:{boot_id}:{len(hw_errs)}",
            "severity": "WARN",
            "msg": f"Rilevati {len(hw_errs)} errori kernel HW/I-O nel boot corrente: {hw_errs[-1][:160]}",
        })

    mem_pct = rec.get("mem_avail_pct")
    if mem_pct is not None and mem_pct < 12.0:
        anomalies.append({
            "key": f"mem:{boot_id}",
            "severity": "WARN",
            "msg": f"Memoria disponibile bassa: {rec.get('mem_avail_gib')} GiB ({mem_pct}%)",
        })

    sensors = rec.get("sensors") or {}
    tctl = sensors.get("cpu_tctl_c")
    if tctl is not None and float(tctl) >= 90.0:
        anomalies.append({
            "key": f"temp_cpu:{boot_id}",
            "severity": "WARN",
            "msg": f"Temperatura CPU Tctl elevata: {tctl}°C",
        })

    nvme_max = sensors.get("nvme_max_c")
    if nvme_max is not None and float(nvme_max) >= 75.0:
        anomalies.append({
            "key": f"temp_nvme:{boot_id}",
            "severity": "WARN",
            "msg": f"Temperatura NVMe elevata: {nvme_max}°C",
        })

    return anomalies


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--state-dir", default=str(HERMES_HOME / "diag"))
    ap.add_argument("--fixture", default=None, help="JSON file to bypass REST call")
    ap.add_argument("--now", default=None, help="Override ISO timestamp (for tests)")
    ap.add_argument("--force-exception", action="store_true", help="Raise unhandled exception (for tests)")
    args = ap.parse_args()

    load_dotenv(HERMES_HOME / ".env")

    if args.force_exception:
        raise RuntimeError("forced test exception")

    now = dt.datetime.fromisoformat(args.now).astimezone(TZ) if args.now else dt.datetime.now(TZ)
    state_dir = Path(args.state_dir)
    state_path = state_dir / "state.json"
    state = load_state(state_path)

    messages: list[str] = []

    # 1. Fetch sensor payload (or fixture)
    if args.fixture:
        raw = json.loads(Path(args.fixture).read_text(encoding="utf-8"))
        if "_http_error" in raw:
            rec, err_msg = None, str(raw["_http_error"])
        else:
            rec, err_msg = raw, None
    else:
        rec, err_msg = call_executor(timeout=60)

    # 2. Collector / executor unreachable path
    if err_msg is not None or rec is None:
        err_rec = {
            "timestamp": now.isoformat(timespec="seconds"),
            "ssh_ok": False,
            "collector_error": err_msg,
        }
        append_history(state_dir, err_rec, now)
        prune_old_history(state_dir, now)
        last_err_ts = float(state.get("last_collector_err_ts") or 0)
        if now.timestamp() - last_err_ts >= UNREACHABLE_COOLDOWN_SEC:
            messages.append(
                f"🚨 [TrueNAS Diag] Sensore irraggiungibile (homelab-executor)\n"
                f"Ora: {now.strftime('%Y-%m-%d %H:%M %Z')}\n"
                f"Errore: {err_msg}"
            )
            state["last_collector_err_ts"] = now.timestamp()
        state["last_run_ts"] = err_rec["timestamp"]
        save_state_atomic(state_path, state)
        if messages:
            print("\n\n".join(messages))
        return 0

    # Ensure timestamp is present
    rec.setdefault("timestamp", now.isoformat(timespec="seconds"))
    ssh_ok = bool(rec.get("ssh_ok", False))
    declared_mode = rec.get("declared_mode") or "UNKNOWN"

    if not ssh_ok:
        if declared_mode == "OFF":
            rec["expected_off"] = True
            rec["anomalies"] = []
        else:
            consec = int(state.get("consecutive_down") or 0) + 1
            state["consecutive_down"] = consec
            down_alert_sent = bool(state.get("down_alert_sent", False))
            last_down_alert_ts = float(state.get("last_down_alert_ts") or 0)
            reach = rec.get("reachability") or {}
            rec["anomalies"] = [{
                "key": "unreachable",
                "severity": "CRITICAL",
                "msg": f"TrueNAS irraggiungibile (declared_mode={declared_mode}, consecutive_down={consec})",
            }]
            if consec >= 2 and ((not down_alert_sent) or (now.timestamp() - last_down_alert_ts >= UNREACHABLE_COOLDOWN_SEC)):
                messages.append(
                    f"🚨 [TrueNAS Diag] TrueNAS IRRAGGIUNGIBILE ({consec} tick consecutivi)\n"
                    f"Ora: {now.strftime('%Y-%m-%d %H:%M %Z')}\n"
                    f"Modalità dichiarata (DNS): {declared_mode}\n"
                    f"LAN: ping={reach.get('lan_ping')}, ssh={reach.get('lan_ssh_port')}\n"
                    f"OOB: ping={reach.get('oob_ping')}, ssh={reach.get('oob_ssh_port')}\n"
                    f"Errore: {rec.get('ssh_error')}"
                )
                state["down_alert_sent"] = True
                state["currently_down"] = True
                state["last_down_alert_ts"] = now.timestamp()
    else:
        if bool(state.get("down_alert_sent", False)):
            messages.append(
                f"✅ [TrueNAS Diag] TrueNAS tornato raggiungibile ({now.strftime('%Y-%m-%d %H:%M %Z')})\n"
                f"Uptime: {rec.get('uptime_human')}\n"
                f"Reset reason: {(rec.get('reset_reasons') or {}).get('0')}"
            )
        state["consecutive_down"] = 0
        state["down_alert_sent"] = False
        state["currently_down"] = False

        anomalies = evaluate_anomalies(rec, state)
        rec["anomalies"] = anomalies

        sent_keys = set(state.get("sent_anomaly_keys") or [])
        to_send = [
            a for a in anomalies
            if (a["severity"] == "CRITICAL" or a["key"].startswith("reboot:"))
            and a["key"] not in sent_keys
        ]
        if to_send:
            header = f"🚨 [TrueNAS Diag] {len(to_send)} anomalia/e rilevata/e ({now.strftime('%Y-%m-%d %H:%M %Z')})"
            lines = [header] + [f"- [{a['severity']}] {a['msg']}" for a in to_send]
            sensors = rec.get("sensors") or {}
            lines.append(
                f"Pool: {rec.get('zpool_status_x')} | "
                f"Tctl: {sensors.get('cpu_tctl_c')}°C | "
                f"Vcore: {sensors.get('vcore_v')}V | "
                f"MemAvail: {rec.get('mem_avail_pct')}%"
            )
            messages.append("\n".join(lines))
            for a in to_send:
                sent_keys.add(a["key"])
        state["sent_anomaly_keys"] = sorted(sent_keys)[-200:]
        if rec.get("boot_id"):
            state["last_boot_id"] = rec["boot_id"]

    append_history(state_dir, rec, now)
    prune_old_history(state_dir, now)
    state["last_run_ts"] = rec["timestamp"]
    save_state_atomic(state_path, state)

    if messages:
        print("\n\n".join(messages))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
