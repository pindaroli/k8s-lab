"""Generic deterministic monitoring tick engine (Piano A — v1 mechanics + condition-key reset).

Domain rules, alert formatting, and condition-key classification are injected by the
system module (`scripts/<system>/rules.py`). Zero domain text lives in this engine.
"""

from __future__ import annotations

import datetime as dt
import json
import os
from pathlib import Path
from typing import Any, Protocol
import urllib.error
import urllib.request
from zoneinfo import ZoneInfo

from common import diag_io, envelope

TZ = ZoneInfo("Europe/Rome")
UNREACHABLE_COOLDOWN_SEC = 7200
MAX_SENT_ANOMALY_KEYS = 200
WARN_STREAK_THRESHOLD = 3
SIGNATURE_RATE_WINDOW_SEC = 21600  # 6h
SIGNATURE_RATE_MAX_CHANGES = 4


def _build_signature(
    epoch_id: str | None,
    critical_keys: list[str],
    warn_streak_keys: list[str],
    currently_down: bool,
) -> str:
    """Deterministic key-only signature (no timestamps or volatile numeric values)."""
    parts = [
        f"epoch={epoch_id or 'none'}",
        f"down={1 if currently_down else 0}",
        f"crit={','.join(sorted(set(critical_keys))) or 'none'}",
        f"warn3={','.join(sorted(set(warn_streak_keys))) or 'none'}",
    ]
    return "|".join(parts)


def _maybe_update_signature(
    state_dir: Path,
    state: dict[str, Any],
    sig: str,
    now_epoch: float,
) -> None:
    sig_path = state_dir / "signature.txt"
    prev_sig = state.get("last_signature")
    if prev_sig == sig and sig_path.is_file():
        return
    cutoff = now_epoch - SIGNATURE_RATE_WINDOW_SEC
    recent = [float(t) for t in (state.get("signature_change_timestamps") or []) if float(t) >= cutoff]
    if prev_sig != sig and len(recent) >= SIGNATURE_RATE_MAX_CHANGES:
        # Rate-limited: keep old signature.txt & old last_signature
        state["signature_change_timestamps"] = recent
        return
    tmp = sig_path.with_name(f".{sig_path.name}.tmp.{os.getpid()}")
    tmp.write_text(sig + "\n", encoding="utf-8")
    os.replace(tmp, sig_path)
    if prev_sig != sig:
        recent.append(now_epoch)
    state["last_signature"] = sig
    state["signature_change_timestamps"] = recent


class SystemRulesModule(Protocol):
    SYSTEM_NAME: str
    EXECUTOR_URL: str

    def evaluate_anomalies(self, env: dict[str, Any], raw_rec: dict[str, Any], state: dict[str, Any]) -> list[dict[str, Any]]: ...
    def is_condition_key(self, key: str) -> bool: ...
    def format_collector_error(self, now: dt.datetime, err_msg: str) -> str: ...
    def format_down(self, now: dt.datetime, consec: int, declared_mode: str, raw_rec: dict[str, Any]) -> str: ...
    def format_recovery(self, now: dt.datetime, raw_rec: dict[str, Any]) -> str: ...
    def format_alerts(self, now: dt.datetime, to_send: list[dict[str, Any]], raw_rec: dict[str, Any]) -> str: ...
    def format_unreachable_anomaly(self, declared_mode: str, consec: int) -> dict[str, Any]: ...


def call_executor(executor_url: str, timeout: int = 60) -> tuple[dict[str, Any] | None, str | None]:
    token = os.environ.get("EXECUTOR_RO_TOKEN", "").strip()
    if not token:
        return None, "EXECUTOR_RO_TOKEN non configurato"
    req = urllib.request.Request(
        executor_url,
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
        err = outer.get("stderr") or outer.get("stdout") or outer.get("status") or "executor error"
        return None, f"executor status={outer.get('status')} rc={outer.get('returncode')}: {str(err)[:200]}"
    try:
        rec = json.loads(outer.get("stdout") or "")
    except Exception as exc:
        return None, f"invalid sensor JSON: {exc}"
    if not isinstance(rec, dict):
        return None, "sensor payload is not a JSON object"
    return rec, None


def run_tick(
    module: SystemRulesModule,
    *,
    state_dir: Path,
    lock_path: Path,
    env_path: Path | None = None,
    fixture_path: str | None = None,
    now_iso: str | None = None,
    force_exception: bool = False,
    timeout: int = 60,
) -> tuple[int, list[str]]:
    """Run one deterministic monitoring tick and return `(exit_code, messages)`."""
    if env_path is not None:
        diag_io.load_dotenv(env_path)

    if force_exception:
        raise RuntimeError("forced test exception")

    now = dt.datetime.fromisoformat(now_iso).astimezone(TZ) if now_iso else dt.datetime.now(TZ)

    # 1. Fetch sensor payload (outside flock so network latency does not block readers/backup)
    if fixture_path:
        raw = json.loads(Path(fixture_path).read_text(encoding="utf-8"))
        if "_http_error" in raw:
            rec, err_msg = None, str(raw["_http_error"])
        else:
            rec, err_msg = raw, None
    else:
        rec, err_msg = call_executor(module.EXECUTOR_URL, timeout=timeout)

    state_path = state_dir / "state.json"
    messages: list[str] = []

    with diag_io.diag_lock(lock_path, exclusive=True):
        state = diag_io.load_state(state_path)

        # 2. Collector / executor unreachable path
        if err_msg is not None or rec is None:
            err_rec = {
                "timestamp": now.isoformat(timespec="seconds"),
                "ssh_ok": False,
                "collector_error": err_msg,
            }
            diag_io.append_history(state_dir, err_rec, now)
            diag_io.prune_old_history(state_dir, now)
            last_err_ts = float(state.get("last_collector_err_ts") or 0)
            if now.timestamp() - last_err_ts >= UNREACHABLE_COOLDOWN_SEC:
                messages.append(module.format_collector_error(now, str(err_msg)))
                state["last_collector_err_ts"] = now.timestamp()
            state["last_run_ts"] = err_rec["timestamp"]
            diag_io.save_state_atomic(state_path, state)
            return 0, messages

        # Ensure timestamp is present and normalize into in-memory envelope
        if envelope.is_envelope(rec):
            rec.setdefault("collected_at", now.isoformat(timespec="seconds"))
        else:
            rec.setdefault("timestamp", now.isoformat(timespec="seconds"))
        env = envelope.normalize_record(rec, default_system=module.SYSTEM_NAME)
        flat = envelope.to_flat_v1(env)
        reachable = bool(env["reachable"])
        declared_mode = str(env["declared_mode"])

        if not reachable:
            if declared_mode == "OFF":
                rec["expected_off"] = True
                rec["anomalies"] = []
            else:
                consec = int(state.get("consecutive_down") or 0) + 1
                state["consecutive_down"] = consec
                down_alert_sent = bool(state.get("down_alert_sent", False))
                last_down_alert_ts = float(state.get("last_down_alert_ts") or 0)
                rec["anomalies"] = [module.format_unreachable_anomaly(declared_mode, consec)]
                if consec >= 2 and (
                    (not down_alert_sent) or (now.timestamp() - last_down_alert_ts >= UNREACHABLE_COOLDOWN_SEC)
                ):
                    messages.append(module.format_down(now, consec, declared_mode, flat))
                    state["down_alert_sent"] = True
                    state["currently_down"] = True
                    state["last_down_alert_ts"] = now.timestamp()
        else:
            if bool(state.get("down_alert_sent", False)):
                messages.append(module.format_recovery(now, flat))
            state["consecutive_down"] = 0
            state["down_alert_sent"] = False
            state["currently_down"] = False

            anomalies = module.evaluate_anomalies(env, flat, state)
            # Persist anomaly list on record (v1 or native v2 envelope)
            rec["anomalies"] = [
                {"key": a["key"], "severity": a["severity"], "msg": a["msg"]}
                for a in anomalies
            ]

            current_keys = {a["key"] for a in anomalies}
            sent_keys = set(state.get("sent_anomaly_keys") or [])

            # Approved bugfix (I3 / G4-bis): clear resolved scope="condition" keys when reachable
            # so a future recurrence of the same state anomaly triggers a fresh alert.
            # Epoch-scoped keys (e.g. sync_flood:<boot_id>, reboot:<boot_id>) remain deduplicated.
            sent_keys = {
                k for k in sent_keys
                if (not module.is_condition_key(k)) or (k in current_keys)
            }

            to_send = [
                a for a in anomalies
                if bool(a.get("notify_immediate", a.get("severity") == "CRITICAL"))
                and a["key"] not in sent_keys
            ]
            if to_send:
                messages.append(module.format_alerts(now, to_send, flat))
                for a in to_send:
                    sent_keys.add(a["key"])

            state["sent_anomaly_keys"] = sorted(sent_keys)[-MAX_SENT_ANOMALY_KEYS:]
            if env.get("epoch_id"):
                state["last_boot_id"] = env["epoch_id"]

            # B2: WARN streak tracking (frozen on unreachable / expected_off)
            current_warn_keys = {
                a["key"] for a in anomalies if a.get("severity") == "WARN"
            }
            prev_streaks = state.get("warn_streaks") if isinstance(state.get("warn_streaks"), dict) else {}
            new_streaks = {
                k: int(prev_streaks.get(k) or 0) + 1
                for k in sorted(current_warn_keys)
            }
            state["warn_streaks"] = new_streaks
            crit_keys = [a["key"] for a in anomalies if a.get("severity") == "CRITICAL"]
            warn3_keys = [k for k, v in new_streaks.items() if v >= WARN_STREAK_THRESHOLD]
            sig = _build_signature(
                env.get("epoch_id") or state.get("last_boot_id"),
                crit_keys,
                warn3_keys,
                currently_down=False,
            )
            _maybe_update_signature(state_dir, state, sig, now.timestamp())

        if not reachable and declared_mode != "OFF" and bool(state.get("currently_down", False)):
            sig = _build_signature(
                state.get("last_boot_id"),
                ["unreachable"],
                [k for k, v in (state.get("warn_streaks") or {}).items() if int(v) >= WARN_STREAK_THRESHOLD],
                currently_down=True,
            )
            _maybe_update_signature(state_dir, state, sig, now.timestamp())

        diag_io.append_history(state_dir, rec, now)
        diag_io.prune_old_history(state_dir, now)
        state["last_run_ts"] = rec.get("collected_at") or rec.get("timestamp")
        diag_io.save_state_atomic(state_path, state)

    return 0, messages
