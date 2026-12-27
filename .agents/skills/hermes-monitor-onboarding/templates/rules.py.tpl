"""Template: anomaly rules & alert formatters for __SYSTEM__."""

from __future__ import annotations

import datetime as dt
from typing import Any

SYSTEM_NAME = "__SYSTEM__"
EXECUTOR_URL = "http://10.10.20.10:8100/executor/api/run/__SYSTEM___diag"
CONDITION_KEY_PREFIXES = ("service:",)


def is_condition_key(key: str) -> bool:
    return key.startswith(CONDITION_KEY_PREFIXES)


def evaluate_anomalies(env: dict[str, Any], raw_rec: dict[str, Any], state: dict[str, Any]) -> list[dict[str, Any]]:
    anomalies: list[dict[str, Any]] = []
    if raw_rec.get("status") == "degraded":
        anomalies.append({
            "key": "service:main:degraded",
            "severity": "CRITICAL",
            "scope": "condition",
            "notify_immediate": True,
            "msg": f"Servizio principale {SYSTEM_NAME} degradato.",
        })
    return anomalies


def format_unreachable_anomaly(declared_mode: str, consec: int) -> dict[str, Any]:
    return {"key": "unreachable", "severity": "CRITICAL", "msg": f"{SYSTEM_NAME} irraggiungibile ({declared_mode}, {consec})"}


def format_collector_error(now: dt.datetime, err_msg: str) -> str:
    return f"🚨 [{SYSTEM_NAME}] Sensore irraggiungibile ({now.strftime('%H:%M')}): {err_msg}"


def format_down(now: dt.datetime, consec: int, declared_mode: str, raw_rec: dict[str, Any]) -> str:
    return f"🚨 [{SYSTEM_NAME}] Irraggiungibile ({consec} tick, mode={declared_mode})"


def format_recovery(now: dt.datetime, raw_rec: dict[str, Any]) -> str:
    return f"✅ [{SYSTEM_NAME}] Tornato raggiungibile ({now.strftime('%H:%M')})"


def format_alerts(now: dt.datetime, to_send: list[dict[str, Any]], raw_rec: dict[str, Any]) -> str:
    return "\n".join([f"🚨 [{SYSTEM_NAME}] {len(to_send)} anomalia/e"] + [f"- [{a['severity']}] {a['msg']}" for a in to_send])
