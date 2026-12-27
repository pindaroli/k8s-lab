#!/usr/bin/env python3
"""Flat-entrypoint read-only MCP stdio server for Hermes monitoring history & playbooks.

Pure Python stdlib (JSON-RPC 2.0 over stdio, newline-delimited).
Confines all filesystem reads with realpath + Path.is_relative_to() under
HERMES_HOME/diag/<system>/ and HERMES_HOME/skills/.
"""

from __future__ import annotations

import datetime as dt
import json
import os
from pathlib import Path
import re
import sys
from typing import Any

SCRIPTS_DIR = Path(__file__).resolve().parent
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

from common import diag_io, envelope  # noqa: E402

SYSTEM_RE = re.compile(r"^[a-z0-9][a-z0-9_-]*$")
MAX_RESPONSE_BYTES = 32768
MAX_HOURS = 8760
MAX_DAYS = 365


def get_hermes_home() -> Path:
    env_home = os.environ.get("HERMES_HOME", "").strip()
    if env_home:
        return Path(os.path.realpath(env_home))
    return Path(os.path.realpath(SCRIPTS_DIR.parent))


def _safe_resolve_under(base: Path, *parts: str) -> Path:
    base_real = Path(os.path.realpath(base))
    target = Path(os.path.realpath(base_real.joinpath(*parts)))
    if not target.is_relative_to(base_real):
        raise ValueError(f"path traversal blocked: {parts!r}")
    return target


def _validate_system(system: str, *, allow_all: bool = False, allow_topology: bool = False) -> str:
    if not isinstance(system, str):
        raise ValueError("system must be a string")
    s = system.strip()
    if allow_all and s == "all":
        return s
    if allow_topology and s == "lab-topology":
        return s
    if not SYSTEM_RE.match(s):
        raise ValueError(f"invalid system name: {s!r}")
    return s


def _clamp_int(val: Any, name: str, lo: int, hi: int) -> int:
    if isinstance(val, bool):
        raise ValueError(f"{name} must be an integer")
    try:
        n = int(val)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{name} must be an integer") from exc
    if n < lo or n > hi:
        raise ValueError(f"{name} out of range [{lo}, {hi}]")
    return n


def _cap_payload(data: dict[str, Any]) -> dict[str, Any]:
    raw = json.dumps(data, ensure_ascii=False).encode("utf-8")
    if len(raw) <= MAX_RESPONSE_BYTES:
        return data
    out = dict(data)
    out["truncated"] = True
    for key in ("records", "anomalies", "boots", "notes", "events"):
        if key in out and isinstance(out[key], list):
            items = list(out[key])
            while items and len(json.dumps({**out, key: items}, ensure_ascii=False).encode("utf-8")) > MAX_RESPONSE_BYTES - 128:
                items = items[1:]
            out[key] = items
            if len(json.dumps(out, ensure_ascii=False).encode("utf-8")) <= MAX_RESPONSE_BYTES:
                return out
    if "content" in out and isinstance(out["content"], str):
        budget = MAX_RESPONSE_BYTES - 512
        out["content"] = out["content"][:budget]
    return out


def _read_system_history(home: Path, system: str) -> list[dict[str, Any]]:
    diag_root = _safe_resolve_under(home, "diag")
    sys_dir = _safe_resolve_under(diag_root, system)
    if not sys_dir.is_dir():
        return []
    lock_path = diag_root / ".diag.lock"
    with diag_io.diag_lock(lock_path, exclusive=False):
        raw_records = diag_io.load_all_history(sys_dir)
    return [envelope.normalize_record(r, default_system=system) for r in raw_records]


def _list_systems(home: Path) -> list[str]:
    diag_root = _safe_resolve_under(home, "diag")
    if not diag_root.is_dir():
        return []
    out = []
    for entry in sorted(diag_root.iterdir()):
        if entry.is_dir() and not entry.is_symlink() and SYSTEM_RE.match(entry.name):
            out.append(entry.name)
    return out


def _parse_ts(env: dict[str, Any]) -> dt.datetime | None:
    raw = env.get("collected_at")
    if not isinstance(raw, str) or not raw:
        return None
    try:
        parsed = dt.datetime.fromisoformat(raw)
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=dt.timezone.utc)
        return parsed
    except Exception:
        return None


def tool_get_window_stats(system: str, hours: int = 24) -> dict[str, Any]:
    sys_name = _validate_system(system)
    h = _clamp_int(hours, "hours", 1, MAX_HOURS)
    home = get_hermes_home()
    envs = _read_system_history(home, sys_name)
    cutoff = dt.datetime.now(dt.timezone.utc) - dt.timedelta(hours=h)
    recent = [(e, envelope.to_flat_v1(e)) for e in envs if (_parse_ts(e) or cutoff - dt.timedelta(seconds=1)) >= cutoff]

    tctls, nvmes, vcores, mems, boots = [], [], [], [], set()
    down = off = err = 0
    anom_counts: dict[str, int] = {}
    for e, f in recent:
        if not f.get("ssh_ok"):
            if f.get("expected_off"):
                off += 1
            elif f.get("collector_error"):
                err += 1
            else:
                down += 1
        else:
            if f.get("boot_id"):
                boots.add(f["boot_id"])
            s = f.get("sensors") or {}
            if s.get("cpu_tctl_c") is not None:
                tctls.append(float(s["cpu_tctl_c"]))
            if s.get("nvme_max_c") is not None:
                nvmes.append(float(s["nvme_max_c"]))
            if s.get("vcore_v") is not None:
                vcores.append(float(s["vcore_v"]))
            if f.get("mem_avail_pct") is not None:
                mems.append(float(f["mem_avail_pct"]))
        for a in f.get("anomalies") or []:
            if isinstance(a, dict) and a.get("key"):
                sev = str(a.get("severity") or "INFO")
                anom_counts[sev] = anom_counts.get(sev, 0) + 1

    def rng(vals: list[float]) -> dict[str, float] | None:
        return {"min": round(min(vals), 3), "max": round(max(vals), 3), "avg": round(sum(vals) / len(vals), 3)} if vals else None

    return _cap_payload({
        "system": sys_name,
        "hours": h,
        "samples": len(recent),
        "distinct_boots": len(boots),
        "down": down,
        "expected_off": off,
        "collector_error": err,
        "anomaly_counts_by_severity": anom_counts,
        "cpu_tctl_c": rng(tctls),
        "nvme_max_c": rng(nvmes),
        "vcore_v": rng(vcores),
        "mem_avail_pct": rng(mems),
    })


def tool_get_boot_timeline(system: str, days: int = 7) -> dict[str, Any]:
    sys_name = _validate_system(system)
    d = _clamp_int(days, "days", 1, MAX_DAYS)
    home = get_hermes_home()
    envs = _read_system_history(home, sys_name)
    cutoff = dt.datetime.now(dt.timezone.utc) - dt.timedelta(days=d)
    boots: list[dict[str, Any]] = []
    by_id: dict[str, dict[str, Any]] = {}
    for e in envs:
        ts = _parse_ts(e)
        if ts is None or ts < cutoff or not e.get("reachable"):
            continue
        f = envelope.to_flat_v1(e)
        bid = f.get("boot_id") or e.get("epoch_id")
        if not bid:
            continue
        if bid not in by_id:
            item = {
                "boot_id": bid,
                "first_seen": e.get("collected_at"),
                "last_seen": e.get("collected_at"),
                "reset_reason_0": (f.get("reset_reasons") or {}).get("0"),
                "prev_boot_clean_shutdown": (f.get("prev_boot_shutdown") or {}).get("prev_boot_clean_shutdown"),
                "estimated_downtime_sec": (f.get("prev_boot_shutdown") or {}).get("estimated_downtime_sec"),
                "samples": 0,
            }
            by_id[bid] = item
            boots.append(item)
        by_id[bid]["last_seen"] = e.get("collected_at")
        by_id[bid]["samples"] += 1
    return _cap_payload({"system": sys_name, "days": d, "boots": boots[-30:]})


def tool_get_precrash_context(system: str, epoch_id: str, hours: int = 6) -> dict[str, Any]:
    sys_name = _validate_system(system)
    h = _clamp_int(hours, "hours", 1, 168)
    if not isinstance(epoch_id, str) or not epoch_id.strip():
        raise ValueError("epoch_id must be a non-empty string")
    target_id = epoch_id.strip()
    home = get_hermes_home()
    envs = _read_system_history(home, sys_name)
    idx_first = None
    for i, e in enumerate(envs):
        if e.get("epoch_id") == target_id or envelope.to_flat_v1(e).get("boot_id") == target_id:
            idx_first = i
            break
    if idx_first is None:
        return {"system": sys_name, "epoch_id": target_id, "found": False, "records": []}
    ref_ts = _parse_ts(envs[idx_first])
    cutoff = (ref_ts - dt.timedelta(hours=h)) if ref_ts else None
    pre = []
    for e in envs[:idx_first]:
        ts = _parse_ts(e)
        if cutoff is not None and (ts is None or ts < cutoff):
            continue
        f = envelope.to_flat_v1(e)
        s = f.get("sensors") or {}
        pre.append({
            "ts": e.get("collected_at"),
            "boot_id": f.get("boot_id"),
            "reachable": e.get("reachable"),
            "tctl_c": s.get("cpu_tctl_c"),
            "nvme_c": s.get("nvme_max_c"),
            "vcore_v": s.get("vcore_v"),
            "mem_avail_pct": f.get("mem_avail_pct"),
            "anomalies": [a.get("key") for a in (f.get("anomalies") or []) if isinstance(a, dict)],
        })
    first_flat = envelope.to_flat_v1(envs[idx_first])
    return _cap_payload({
        "system": sys_name,
        "epoch_id": target_id,
        "found": True,
        "first_seen": envs[idx_first].get("collected_at"),
        "reset_reason_0": (first_flat.get("reset_reasons") or {}).get("0"),
        "prev_boot_shutdown": first_flat.get("prev_boot_shutdown"),
        "prev_boot_tail": (first_flat.get("prev_boot_tail") or [])[-10:],
        "records": pre[-24:],
    })


def tool_get_recent_anomalies(system: str = "all", hours: int = 24) -> dict[str, Any]:
    sys_name = _validate_system(system, allow_all=True)
    h = _clamp_int(hours, "hours", 1, MAX_HOURS)
    home = get_hermes_home()
    cutoff = dt.datetime.now(dt.timezone.utc) - dt.timedelta(hours=h)
    systems = _list_systems(home) if sys_name == "all" else [sys_name]
    items: list[dict[str, Any]] = []
    for s in systems:
        for e in _read_system_history(home, s):
            ts = _parse_ts(e)
            if ts is None or ts < cutoff:
                continue
            f = envelope.to_flat_v1(e)
            for a in f.get("anomalies") or []:
                if isinstance(a, dict):
                    items.append({
                        "system": s,
                        "ts": e.get("collected_at"),
                        "key": a.get("key"),
                        "severity": a.get("severity"),
                        "msg": str(a.get("msg") or "")[:240],
                    })
    return _cap_payload({"system": sys_name, "hours": h, "anomalies": items[-100:]})


def tool_get_field_notes(system: str, days: int = 30) -> dict[str, Any]:
    sys_name = _validate_system(system)
    d = _clamp_int(days, "days", 1, MAX_DAYS)
    home = get_hermes_home()
    diag_root = _safe_resolve_under(home, "diag")
    notes_path = _safe_resolve_under(diag_root, sys_name, "field-notes.jsonl")
    if not notes_path.is_file():
        return {"system": sys_name, "days": d, "notes": []}
    cutoff = dt.datetime.now(dt.timezone.utc) - dt.timedelta(days=d)
    notes: list[dict[str, Any]] = []
    with diag_io.diag_lock(diag_root / ".diag.lock", exclusive=False):
        for line in notes_path.read_text(encoding="utf-8", errors="replace").splitlines():
            line = line.strip()
            if not line:
                continue
            try:
                obj = json.loads(line)
            except Exception:
                continue
            ts_raw = obj.get("ts")
            if isinstance(ts_raw, str):
                try:
                    ts = dt.datetime.fromisoformat(ts_raw)
                    if ts.tzinfo is None:
                        ts = ts.replace(tzinfo=dt.timezone.utc)
                    if ts < cutoff:
                        continue
                except Exception:
                    pass
            notes.append(obj)
    return _cap_payload({"system": sys_name, "days": d, "notes": notes[-100:]})


def tool_get_playbook(system: str) -> dict[str, Any]:
    sys_name = _validate_system(system, allow_topology=True)
    home = get_hermes_home()
    skills_root = _safe_resolve_under(home, "skills")
    rel_dir = "lab-topology" if sys_name == "lab-topology" else f"{sys_name}-diag"
    skill_path = _safe_resolve_under(skills_root, rel_dir, "SKILL.md")
    if not skill_path.is_file():
        return {"system": sys_name, "found": False, "content": ""}
    content = skill_path.read_text(encoding="utf-8", errors="replace")
    return _cap_payload({"system": sys_name, "found": True, "path": f"skills/{rel_dir}/SKILL.md", "content": content})


TOOLS = [
    {
        "name": "get_window_stats",
        "description": "Statistiche aggregate su una finestra oraria per un sistema monitorato (temp, vcore, mem, down, anomalie).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "system": {"type": "string"},
                "hours": {"type": "integer", "minimum": 1, "maximum": MAX_HOURS, "default": 24},
            },
            "required": ["system"],
        },
    },
    {
        "name": "get_boot_timeline",
        "description": "Timeline dei boot/epoch recenti per un sistema monitorato con reset reason e stato di spegnimento precedente.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "system": {"type": "string"},
                "days": {"type": "integer", "minimum": 1, "maximum": MAX_DAYS, "default": 7},
            },
            "required": ["system"],
        },
    },
    {
        "name": "get_precrash_context",
        "description": "Contesto telemetrico precedente a uno specifico epoch_id/boot_id (incluso prev_boot_tail).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "system": {"type": "string"},
                "epoch_id": {"type": "string"},
                "hours": {"type": "integer", "minimum": 1, "maximum": 168, "default": 6},
            },
            "required": ["system", "epoch_id"],
        },
    },
    {
        "name": "get_recent_anomalies",
        "description": "Anomalie recenti per un sistema o 'all' nelle ultime N ore.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "system": {"type": "string", "default": "all"},
                "hours": {"type": "integer", "minimum": 1, "maximum": MAX_HOURS, "default": 24},
            },
        },
    },
    {
        "name": "get_field_notes",
        "description": "Note operative del diario di campo (field-notes.jsonl) degli ultimi N giorni.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "system": {"type": "string"},
                "days": {"type": "integer", "minimum": 1, "maximum": MAX_DAYS, "default": 30},
            },
            "required": ["system"],
        },
    },
    {
        "name": "get_playbook",
        "description": "Legge il playbook diagnostico skills/<system>-diag/SKILL.md oppure skills/lab-topology/SKILL.md ('lab-topology').",
        "inputSchema": {
            "type": "object",
            "properties": {"system": {"type": "string"}},
            "required": ["system"],
        },
    },
]


def dispatch_tool(name: str, args: dict[str, Any]) -> dict[str, Any]:
    if name == "get_window_stats":
        return tool_get_window_stats(args.get("system", ""), args.get("hours", 24))
    if name == "get_boot_timeline":
        return tool_get_boot_timeline(args.get("system", ""), args.get("days", 7))
    if name == "get_precrash_context":
        return tool_get_precrash_context(args.get("system", ""), args.get("epoch_id", ""), args.get("hours", 6))
    if name == "get_recent_anomalies":
        return tool_get_recent_anomalies(args.get("system", "all"), args.get("hours", 24))
    if name == "get_field_notes":
        return tool_get_field_notes(args.get("system", ""), args.get("days", 30))
    if name == "get_playbook":
        return tool_get_playbook(args.get("system", ""))
    raise ValueError(f"unknown tool: {name!r}")


def _send(msg: dict[str, Any]) -> None:
    sys.stdout.write(json.dumps(msg, ensure_ascii=False) + "\n")
    sys.stdout.flush()


def main() -> int:
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        try:
            req = json.loads(line)
        except Exception:
            continue
        req_id = req.get("id")
        method = req.get("method")
        params = req.get("params") or {}
        if method == "initialize":
            _send({
                "jsonrpc": "2.0",
                "id": req_id,
                "result": {
                    "protocolVersion": params.get("protocolVersion") or "2024-11-05",
                    "capabilities": {"tools": {}},
                    "serverInfo": {"name": "hermes-history-ro", "version": "1.0.0"},
                },
            })
        elif method in ("notifications/initialized", "initialized"):
            continue
        elif method == "tools/list":
            _send({"jsonrpc": "2.0", "id": req_id, "result": {"tools": TOOLS}})
        elif method == "tools/call":
            tname = params.get("name", "")
            targs = params.get("arguments") or {}
            try:
                res = dispatch_tool(tname, targs)
                _send({
                    "jsonrpc": "2.0",
                    "id": req_id,
                    "result": {"content": [{"type": "text", "text": json.dumps(res, ensure_ascii=False)}], "isError": False},
                })
            except Exception as exc:
                _send({
                    "jsonrpc": "2.0",
                    "id": req_id,
                    "result": {"content": [{"type": "text", "text": f"error: {exc}"}], "isError": True},
                })
        elif req_id is not None:
            _send({"jsonrpc": "2.0", "id": req_id, "error": {"code": -32601, "message": f"Method not found: {method}"}})
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
