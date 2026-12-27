#!/usr/bin/env python3
"""Daily 08:00 TrueNAS sync-flood digest (runs under Hermes cron --no-agent).

Prints a concise summary to stdout (for Telegram delivery) and sends the full
digest via SMTP email using credentials from HERMES_HOME/.env.
"""

from __future__ import annotations

import argparse
import datetime as dt
from email.message import EmailMessage
import json
import os
from pathlib import Path
import smtplib
from zoneinfo import ZoneInfo

HERMES_HOME = Path(os.environ.get("HERMES_HOME") or Path(__file__).resolve().parent.parent)
TZ = ZoneInfo("Europe/Rome")
SYNC_FLOOD_CODE = "0x08000800"
DEFAULT_RECIPIENT = "o.pindaro@gmail.com"
BASELINE_TS = dt.datetime.fromisoformat("2026-12-26T18:40:00+01:00")
BASELINE_NOTE = (
    "2026-12-26 18:40 CET (2x16GB Micron A2/B2, VSOC 1.025V, Power Down Disabled, "
    "cpufreq.default_governor=performance, nvme_core.default_ps_max_latency_us=0, BIOS 3645)"
)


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


def load_all_history(state_dir: Path, fixture_history: str | None) -> list[dict]:
    files = [Path(fixture_history)] if fixture_history else sorted(state_dir.glob("history-*.jsonl"))
    out: list[dict] = []
    for p in files:
        if not p.is_file():
            continue
        for line in p.read_text(encoding="utf-8", errors="replace").splitlines():
            line = line.strip()
            if not line:
                continue
            try:
                out.append(json.loads(line))
            except Exception:
                continue
    out.sort(key=lambda r: r.get("timestamp", ""))
    return out


def send_email(subject: str, body: str, recipient: str = DEFAULT_RECIPIENT) -> None:
    host = os.environ["SMTP_HOST"].strip()
    port = int(os.environ["SMTP_PORT"].strip())
    user = os.environ["SMTP_USER"].strip()
    password = os.environ["SMTP_PASS"]
    sender = os.environ["SMTP_FROM"].strip()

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


def fmt_range(vals: list, unit: str = "") -> str:
    return f"min {min(vals)}{unit} / max {max(vals)}{unit}" if vals else "n/d"


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--state-dir", default=str(HERMES_HOME / "diag"))
    ap.add_argument("--fixture-history", default=None)
    ap.add_argument("--force", action="store_true")
    ap.add_argument("--no-email", action="store_true")
    args = ap.parse_args()

    load_dotenv(HERMES_HOME / ".env")
    now = dt.datetime.now(TZ)
    state_dir = Path(args.state_dir)
    state_path = state_dir / "state.json"

    state = {}
    if state_path.is_file():
        try:
            state = json.loads(state_path.read_text(encoding="utf-8"))
        except Exception:
            state = {}

    today_str = now.strftime("%Y-%m-%d")
    if not args.force and state.get("last_digest_date") == today_str:
        return 0

    history = load_all_history(state_dir, args.fixture_history)
    cutoff = now - dt.timedelta(hours=24)
    recent: list[dict] = []
    last_sf_ts: dt.datetime | None = None

    for r in history:
        ts_raw = r.get("timestamp")
        if not ts_raw:
            continue
        try:
            ts = dt.datetime.fromisoformat(ts_raw).astimezone(TZ)
        except Exception:
            continue
        r0 = (r.get("reset_reasons") or {}).get("0") or ""
        if r.get("ssh_ok") and SYNC_FLOOD_CODE in r0:
            if last_sf_ts is None or ts > last_sf_ts:
                last_sf_ts = ts
        if ts >= cutoff:
            recent.append(r)

    ref_ts = last_sf_ts if last_sf_ts is not None else BASELINE_TS
    if ref_ts < BASELINE_TS:
        ref_ts = BASELINE_TS
    days_clean = max(0, (now - ref_ts).days)

    total_runs = len(recent)
    expected_off_runs = sum(1 for r in recent if r.get("expected_off"))
    collector_err_runs = sum(1 for r in recent if r.get("collector_error"))
    down_runs = sum(
        1 for r in recent
        if (not r.get("ssh_ok")) and (not r.get("expected_off")) and (not r.get("collector_error"))
    )

    boot_ids: list[str] = []
    sync_flood_boots: list[str] = []
    seen_boots: set[str] = set()
    tctls, nvmes, vcores, mem_pcts, uptimes = [], [], [], [], []
    for r in recent:
        if not r.get("ssh_ok"):
            continue
        bid = r.get("boot_id")
        if bid and bid not in seen_boots:
            seen_boots.add(bid)
            boot_ids.append(bid)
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
    subject = (
        f"[TrueNAS Diag 24h] {today_str} — "
        f"Giorno {days_clean}/7, {len(sync_flood_boots)} sync flood, {len(boot_ids)} boot, {down_runs} down"
    )
    full_lines = [
        f"Riepilogo diagnostico TrueNAS — ultime 24h ({now.strftime('%Y-%m-%d %H:%M %Z')})",
        f"Giorno {days_clean} senza sync flood (obiettivo: 7 giorni consecutivi)",
        f"Baseline: {BASELINE_NOTE}",
        "",
        f"- Controlli eseguiti: {total_runs} (down: {down_runs}, expected_off: {expected_off_runs}, collector_error: {collector_err_runs})",
        f"- Boot distinti osservati: {len(boot_ids)}",
        f"- Sync flood ({SYNC_FLOOD_CODE}): {len(sync_flood_boots)}",
    ]
    if sync_flood_boots:
        full_lines.append("  Orari rilevamento sync flood:")
        for t in sync_flood_boots:
            full_lines.append(f"  * {t}")
    full_lines += [
        "",
        "Metriche ultime 24h:",
        f"- CPU Tctl: {fmt_range(tctls, '°C')}",
        f"- NVMe max: {fmt_range(nvmes, '°C')}",
        f"- Vcore: {fmt_range(vcores, ' V')}",
        f"- MemAvailable: {fmt_range(mem_pcts, '%')}",
        f"- Uptime max osservato: {round(max(uptimes)/3600, 2)} h" if uptimes else "- Uptime max: n/d",
        "",
        "Ultimo stato noto:",
        f"- Modalità dichiarata (DNS): {latest.get('declared_mode', 'n/d')}",
        f"- ZFS: {latest.get('zpool_status_x', 'n/d')}",
        f"- EDAC CE/UE: {latest.get('edac_ce')}/{latest.get('edac_ue')}",
        f"- Servizi: {latest.get('services', 'n/d')}",
        f"- UPS: {latest.get('ups')}",
        f"- Driver CPU / Gov / EPP: {latest.get('scaling_driver')} / {latest.get('scaling_governor')} / {latest.get('epp')} ({latest.get('cpu_freq_mhz')} MHz)",
        f"- NVMe APST max latency: {latest.get('nvme_apst_latency_us')} us",
        f"- ARC / max: {latest.get('zfs_arc_size_gib')} / {latest.get('zfs_arc_max_gib')} GiB",
        f"- Alert TrueNAS attivi: {len(latest.get('alerts') or [])}",
    ]
    full_body = "\n".join(full_lines)

    email_status = "skipped"
    if not args.no_email:
        try:
            send_email(subject, full_body)
            email_status = "OK"
        except Exception as exc:
            email_status = f"ERRORE: {exc}"

    state["last_digest_date"] = today_str
    state_dir.mkdir(parents=True, exist_ok=True)
    tmp_path = state_path.with_suffix(".json.tmp")
    tmp_path.write_text(json.dumps(state, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    os.replace(tmp_path, state_path)

    tg_lines = [
        f"📊 [TrueNAS Digest 24h] {today_str} — Giorno {days_clean}/7 senza sync flood",
        f"Run: {total_runs} | Down: {down_runs} | Off atteso: {expected_off_runs} | Err sensore: {collector_err_runs}",
        f"Boot: {len(boot_ids)} | Sync flood: {len(sync_flood_boots)} | Uptime max: {round(max(uptimes)/3600, 1) if uptimes else 'n/d'}h",
        f"Tctl: {fmt_range(tctls, '°C')} | NVMe: {fmt_range(nvmes, '°C')}",
        f"Vcore: {fmt_range(vcores, 'V')} | MemAvail: {fmt_range(mem_pcts, '%')}",
        f"ZFS: {latest.get('zpool_status_x', 'n/d')} | EDAC: {latest.get('edac_ce')}/{latest.get('edac_ue')} | Mode: {latest.get('declared_mode', 'n/d')}",
        f"Email: {email_status}",
    ]
    print("\n".join(tg_lines))
    return 0 if email_status in ("OK", "skipped") else 1


if __name__ == "__main__":
    raise SystemExit(main())
