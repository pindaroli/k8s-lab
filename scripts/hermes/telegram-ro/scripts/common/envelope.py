"""Sensor envelope validation, v1 adapter, and v1/v2 transparent normalizer (I3).

Pure Python stdlib so it runs without third-party packages inside Hermes cron.
"""

from __future__ import annotations

import re
from typing import Any

SYSTEM_RE = re.compile(r"^[a-z0-9][a-z0-9_-]*$")
VALID_DECLARED_MODES = frozenset({"FULL", "ECO", "OFF", "UNKNOWN"})
REQUIRED_TOP_KEYS = (
    "system",
    "schema_version",
    "collected_at",
    "reachable",
    "declared_mode",
    "epoch_id",
    "sections",
    "probe_hashes",
)
REQUIRED_SECTION_KEYS = frozenset({"ok", "ms", "error", "data"})


def is_envelope(raw: Any) -> bool:
    """Return True if raw already has the native v2+ envelope shape."""
    return (
        isinstance(raw, dict)
        and "sections" in raw
        and "collected_at" in raw
        and "reachable" in raw
        and "system" in raw
    )


def validate_envelope(env: Any) -> list[str]:
    """Validate an envelope dict against sensor-envelope.schema.json rules.

    Returns a list of error strings (empty list means valid).
    """
    errors: list[str] = []
    if not isinstance(env, dict):
        return ["envelope must be a JSON object"]

    for key in REQUIRED_TOP_KEYS:
        if key not in env:
            errors.append(f"missing required key: {key}")

    system = env.get("system")
    if not isinstance(system, str) or not SYSTEM_RE.match(system):
        errors.append(f"invalid system: {system!r}")

    sv = env.get("schema_version")
    if isinstance(sv, bool) or not isinstance(sv, int) or sv < 1:
        errors.append(f"invalid schema_version: {sv!r}")

    collected_at = env.get("collected_at")
    if not isinstance(collected_at, str) or len(collected_at) < 10:
        errors.append(f"invalid collected_at: {collected_at!r}")

    if not isinstance(env.get("reachable"), bool):
        errors.append(f"invalid reachable: {env.get('reachable')!r}")

    mode = env.get("declared_mode")
    if mode not in VALID_DECLARED_MODES:
        errors.append(f"invalid declared_mode: {mode!r}")

    epoch_id = env.get("epoch_id")
    if epoch_id is not None and not isinstance(epoch_id, str):
        errors.append(f"invalid epoch_id: {epoch_id!r}")

    sections = env.get("sections")
    if not isinstance(sections, dict):
        errors.append("sections must be an object")
    else:
        for sec_name, sec_val in sections.items():
            if not isinstance(sec_val, dict):
                errors.append(f"section {sec_name!r} must be an object")
                continue
            extra = set(sec_val.keys()) - REQUIRED_SECTION_KEYS
            missing = REQUIRED_SECTION_KEYS - set(sec_val.keys())
            if missing:
                errors.append(f"section {sec_name!r} missing keys: {sorted(missing)}")
            if extra:
                errors.append(f"section {sec_name!r} unexpected keys: {sorted(extra)}")
            if "ok" in sec_val and not isinstance(sec_val["ok"], bool):
                errors.append(f"section {sec_name!r}.ok must be boolean")
            if "ms" in sec_val and (
                isinstance(sec_val["ms"], bool)
                or not isinstance(sec_val["ms"], int)
                or sec_val["ms"] < 0
            ):
                errors.append(f"section {sec_name!r}.ms must be non-negative int")
            if "error" in sec_val and sec_val["error"] is not None and not isinstance(sec_val["error"], str):
                errors.append(f"section {sec_name!r}.error must be string or null")

    probe_hashes = env.get("probe_hashes")
    if not isinstance(probe_hashes, dict):
        errors.append("probe_hashes must be an object")
    else:
        for k, v in probe_hashes.items():
            if not isinstance(k, str) or (v is not None and not isinstance(v, str)):
                errors.append(f"invalid probe_hashes entry: {k!r}={v!r}")

    return errors


def from_v1(rec: dict[str, Any], system: str = "truenas") -> dict[str, Any]:
    """Adapt a flat v1 sensor/history record into a validated in-memory envelope."""
    declared = rec.get("declared_mode")
    if declared not in VALID_DECLARED_MODES:
        declared = "UNKNOWN"

    reachable = bool(rec.get("ssh_ok", False))
    duration_raw = rec.get("collector_duration_ms")
    try:
        duration_ms = max(0, int(duration_raw)) if duration_raw is not None else 0
    except (TypeError, ValueError):
        duration_ms = 0

    err = rec.get("collector_error") or rec.get("ssh_error")
    err_str = str(err) if err is not None else None

    sv_raw = rec.get("schema_version")
    try:
        sv = int(sv_raw) if sv_raw is not None and not isinstance(sv_raw, bool) else 1
    except (TypeError, ValueError):
        sv = 1
    if sv < 1:
        sv = 1

    epoch_raw = rec.get("boot_id")
    epoch_id = str(epoch_raw) if epoch_raw is not None else None

    env: dict[str, Any] = {
        "system": system,
        "schema_version": sv,
        "collected_at": str(rec.get("timestamp") or "1970-01-01T00:00:00+00:00"),
        "reachable": reachable,
        "declared_mode": declared,
        "epoch_id": epoch_id,
        "sections": {
            "core": {
                "ok": reachable,
                "ms": duration_ms,
                "error": err_str,
                "data": dict(rec),
            }
        },
        "probe_hashes": {},
    }
    if rec.get("expected_off") is not None:
        env["expected_off"] = bool(rec["expected_off"])
    if rec.get("collector_error") is not None:
        env["collector_error"] = str(rec["collector_error"])
    return env


def normalize_record(raw: dict[str, Any], default_system: str = "truenas") -> dict[str, Any]:
    """Read either a flat v1 JSONL record or a native v2+ envelope transparently."""
    if is_envelope(raw):
        out = dict(raw)
        if out.get("declared_mode") not in VALID_DECLARED_MODES:
            out["declared_mode"] = "UNKNOWN"
        out.setdefault("probe_hashes", {})
        out.setdefault("epoch_id", None)
        return out
    return from_v1(raw, system=default_system)


def to_flat_v1(env: dict[str, Any]) -> dict[str, Any]:
    """Extract a flat v1-compatible view from a normalized envelope (v1 or v2+)."""
    core_sec = (env.get("sections") or {}).get("core") or {}
    core = core_sec.get("data")
    flat: dict[str, Any] = dict(core) if isinstance(core, dict) else {}
    flat.setdefault("timestamp", env.get("collected_at"))
    flat.setdefault("ssh_ok", bool(env.get("reachable", False)))
    flat.setdefault("declared_mode", env.get("declared_mode", "UNKNOWN"))
    if "ssh_error" not in flat and core_sec.get("error") is not None:
        flat["ssh_error"] = core_sec.get("error")
    if "anomalies" in env and isinstance(env["anomalies"], list):
        flat["anomalies"] = list(env["anomalies"])
    if env.get("epoch_id") is not None:
        flat.setdefault("boot_id", env["epoch_id"])
    if env.get("expected_off"):
        flat["expected_off"] = True
    if env.get("collector_error"):
        flat["collector_error"] = env["collector_error"]
    return flat
