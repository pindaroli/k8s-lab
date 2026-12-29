"""Daily 08:00 TrueNAS sync-flood digest (v2: unclean_reboot + failed backups).

Reads monthly history transparently via `common.envelope.normalize_record`, acquires
the shared profile lock `diag/.diag.lock`, prints Telegram summary to stdout, and
sends the full SMTP digest email.
"""

from __future__ import annotations

import datetime as dt
from email.message import EmailMessage
import os
from pathlib import Path
import smtplib
from typing import Any
from zoneinfo import ZoneInfo

from common import diag_io, envelope

TZ = ZoneInfo("Europe/Rome")
SYNC_FLOOD_CODE = "0x08000800"
CLEAN_RESET_CODES = ("0x00080800", "0x00200800")
DEFAULT_RECIPIENT = "o.pindaro@gmail.com"
BASELINE_TS = dt.datetime.fromisoformat("2026-12-27T17:09:37+01:00")
BASELINE_NOTE = (
    "2026-12-27 17:09 CET (riavvio post-blocco ~9m22s senza reset reason; "
    "VSOC 1.025V, Power Down Disabled, BIOS 3645; "
    "48GB ECC: 2x16GB Micron A2/B2 + 2x8GB SK Hynix A1/B1 reinseriti 2026-12-29)"
)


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


def fmt_range(vals: list[Any], unit: str = "") -> str:
    return f"min {min(vals)}{unit} / max {max(vals)}{unit}" if vals else "n/d"


def _is_unclean_reboot_record(r: dict[str, Any]) -> bool:
    for a in r.get("anomalies") or []:
        if isinstance(a, dict) and str(a.get("key") or "").startswith("unclean_reboot:"):
            return True
    r0 = (r.get("reset_reasons") or {}).get("0") or ""
    pbs = r.get("prev_boot_shutdown") if isinstance(r.get("prev_boot_shutdown"), dict) else {}
    return (
        bool(r.get("ssh_ok"))
        and SYNC_FLOOD_CODE not in r0
        and not any(c in r0 for c in CLEAN_RESET_CODES)
        and pbs.get("prev_boot_clean_shutdown") is False
    )


def _extract_failed_backups(raw_env: dict[str, Any] | None) -> list[str]:
    if not raw_env:
        return []
    bt = ((raw_env.get("sections") or {}).get("backup_tasks") or {}).get("data") or {}
    failed: list[str] = []
    for t in bt.get("tasks") or []:
        if not isinstance(t, dict) or not t.get("enabled"):
            continue
        st = str(t.get("state") or "").upper()
        if st in ("FAILED", "ERROR"):
            failed.append(f"{t.get('kind')}#{t.get('id')} {t.get('name')} ({st})")
    return failed


def build_digest_parts(raw_history: list[dict[str, Any]], now: dt.datetime) -> tuple[str, str, list[str]]:
    """Build `(email_subject, email_body, telegram_lines_without_email_status)`."""
    envs = [envelope.normalize_record(r, default_system="truenas") for r in raw_history]
    history = [envelope.to_flat_v1(e) for e in envs]
    today_str = now.strftime("%Y-%m-%d")
    cutoff = now - dt.timedelta(hours=24)
    recent: list[dict[str, Any]] = []
    recent_envs: list[dict[str, Any]] = []
    last_crash_ts: dt.datetime | None = None

    for env_item, r in zip(envs, history):
        ts_raw = r.get("timestamp")
        if not ts_raw:
            continue
        try:
            ts = dt.datetime.fromisoformat(ts_raw).astimezone(TZ)
        except Exception:
            continue
        r0 = (r.get("reset_reasons") or {}).get("0") or ""
        if (r.get("ssh_ok") and SYNC_FLOOD_CODE in r0) or _is_unclean_reboot_record(r):
            if last_crash_ts is None or ts > last_crash_ts:
                last_crash_ts = ts
        if ts >= cutoff:
            recent.append(r)
            recent_envs.append(env_item)

    ref_ts = last_crash_ts if last_crash_ts is not None else BASELINE_TS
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
    unclean_boots: list[str] = []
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
            elif _is_unclean_reboot_record(r):
                unclean_boots.append(r["timestamp"])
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
    latest_env = recent_envs[-1] if recent_envs else (envs[-1] if envs else None)
    failed_backups = _extract_failed_backups(latest_env)

    subject = (
        f"[TrueNAS Diag 24h] {today_str} — "
        f"Giorno {days_clean}/7, {len(sync_flood_boots)} sync flood, {len(unclean_boots)} unclean, "
        f"{len(boot_ids)} boot, {down_runs} down"
    )
    full_lines = [
        f"Riepilogo diagnostico TrueNAS — ultime 24h ({now.strftime('%Y-%m-%d %H:%M %Z')})",
        f"Giorno {days_clean} senza crash / sync flood (obiettivo: 7 giorni consecutivi)",
        f"Baseline: {BASELINE_NOTE}",
        "",
        f"- Controlli eseguiti: {total_runs} (down: {down_runs}, expected_off: {expected_off_runs}, collector_error: {collector_err_runs})",
        f"- Boot distinti osservati: {len(boot_ids)}",
        f"- Sync flood ({SYNC_FLOOD_CODE}): {len(sync_flood_boots)}",
        f"- Riavvii non puliti / blocchi: {len(unclean_boots)}",
    ]
    if sync_flood_boots:
        full_lines.append("  Orari rilevamento sync flood:")
        for t in sync_flood_boots:
            full_lines.append(f"  * {t}")
    if unclean_boots:
        full_lines.append("  Orari rilevamento unclean reboot:")
        for t in unclean_boots:
            full_lines.append(f"  * {t}")
    if failed_backups:
        full_lines.append(f"- Backup task abilitati in FAILED/ERROR ({len(failed_backups)}):")
        for fb in failed_backups:
            full_lines.append(f"  * {fb}")
    else:
        full_lines.append("- Backup task abilitati in FAILED/ERROR: 0")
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

    tg_lines = [
        f"📊 [TrueNAS Digest 24h] {today_str} — Giorno {days_clean}/7 senza crash/sync flood",
        f"Run: {total_runs} | Down: {down_runs} | Off atteso: {expected_off_runs} | Err sensore: {collector_err_runs}",
        f"Boot: {len(boot_ids)} | Sync flood: {len(sync_flood_boots)} | Unclean: {len(unclean_boots)} | Uptime max: {round(max(uptimes)/3600, 1) if uptimes else 'n/d'}h",
        f"Tctl: {fmt_range(tctls, '°C')} | NVMe: {fmt_range(nvmes, '°C')}",
        f"Vcore: {fmt_range(vcores, 'V')} | MemAvail: {fmt_range(mem_pcts, '%')}",
        f"ZFS: {latest.get('zpool_status_x', 'n/d')} | EDAC: {latest.get('edac_ce')}/{latest.get('edac_ue')} | Mode: {latest.get('declared_mode', 'n/d')}",
    ]
    if failed_backups:
        tg_lines.append(f"⚠️ Backup FAILED/ERROR: {', '.join(failed_backups[:4])}")
    return subject, full_body, tg_lines


def run_digest(
    *,
    state_dir: Path,
    lock_path: Path,
    env_path: Path | None = None,
    fixture_history: str | None = None,
    force: bool = False,
    no_email: bool = False,
    now_iso: str | None = None,
) -> tuple[int, str, str, str]:
    """Run daily digest. Returns `(exit_code, telegram_stdout, email_subject, email_body)`."""
    if env_path is not None:
        diag_io.load_dotenv(env_path)

    now = dt.datetime.fromisoformat(now_iso).astimezone(TZ) if now_iso else dt.datetime.now(TZ)
    state_path = state_dir / "state.json"
    today_str = now.strftime("%Y-%m-%d")

    with diag_io.diag_lock(lock_path, exclusive=False):
        state = diag_io.load_state(state_path)
        if not force and state.get("last_digest_date") == today_str:
            return 0, "", "", ""
        raw_history = diag_io.load_all_history(state_dir, fixture_history)

    subject, full_body, tg_lines = build_digest_parts(raw_history, now)

    email_status = "skipped"
    if not no_email:
        try:
            send_email(subject, full_body)
            email_status = "OK"
        except Exception as exc:
            email_status = f"ERRORE: {exc}"

    with diag_io.diag_lock(lock_path, exclusive=True):
        fresh_state = diag_io.load_state(state_path)
        fresh_state["last_digest_date"] = today_str
        diag_io.save_state_atomic(state_path, fresh_state)

    tg_lines.append(f"Email: {email_status}")
    tg_text = "\n".join(tg_lines)
    rc = 0 if email_status in ("OK", "skipped") else 1
    return rc, tg_text, subject, full_body
