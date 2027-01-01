#!/usr/bin/env python3
"""Sensore stateless RO per metriche H24 su talos-fw (vmauth-h24 10.10.20.12:8427 → vmsingle-vm).

Allineato a wiki/patterns/hermes-external-monitor-pattern.md:
- Solo raccolta dati (nessuna valutazione, nessuna notifica, nessuno stato).
- Envelope Schema v2 (schemas/hermes-monitor/sensor-envelope.schema.json).
- Query PromQL fisse e pre-validate (zero PromQL libera dall'LLM).
- Bearer Token letto solo da /run/profile-secrets/vmauth_ro_token (o env VMAUTH_RO_TOKEN)
  con redazione attiva di eventuali token/secret negli errori.
"""

from __future__ import annotations

import datetime as dt
import json
import os
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

VMAUTH_URL = os.environ.get("H24_VMAUTH_URL", "http://10.10.20.12:8427").rstrip("/")
TOKEN_PATHS = [
    Path(os.environ.get("H24_VMAUTH_TOKEN_FILE", "/home/executor-ro/.vmauth_ro_token")),
    Path("/run/profile-secrets/vmauth_ro_token"),
    Path("/opt/mcp-fleet/secrets/executor-ro/vmauth_ro_token"),
]
TIMEOUT_SEC = float(os.environ.get("H24_QUERY_TIMEOUT", "6"))

FIXED_QUERIES: dict[str, dict[str, str]] = {
    "docker_summary": {
        "containers_by_host": 'count by (host)(container_memory_working_set_bytes{source="docker-h24"})',
        "memory_bytes_by_host": 'sum by (host)(container_memory_working_set_bytes{source="docker-h24"})',
        "cpu_rate_by_host": 'sum by (host)(rate(container_cpu_usage_seconds_total{source="docker-h24"}[5m]))',
    },
    "proxmox_summary": {
        "pve_up_total": "count(pve_up)",
        "pve_nodes_up": 'pve_up{id=~"node/.*"}',
        "pve_guests_up": 'sum(pve_up{id=~"(qemu|lxc)/.*"})',
    },
    "collector_health": {
        "scrape_targets_up": "sum(up)",
        "scrape_targets_down": "count(up == 0) or vector(0)",
    },
}

_REDACT_RE = re.compile(
    r"(Bearer\s+[A-Za-z0-9._\-+/=]+|[A-Fa-f0-9]{32,}|PVEAPIToken=[^\s\"']+)",
    re.IGNORECASE,
)


def _redact(text: str | None) -> str | None:
    if not text:
        return text
    return _REDACT_RE.sub("[REDACTED]", text)


def _load_token() -> str:
    env_tok = os.environ.get("VMAUTH_RO_TOKEN", "").strip()
    if env_tok:
        return env_tok
    for p in TOKEN_PATHS:
        try:
            if p.is_file():
                return p.read_text(encoding="utf-8").strip()
        except OSError:
            continue
    return ""


def _vm_query(token: str, promql: str) -> list[dict]:
    url = f"{VMAUTH_URL}/api/v1/query?query={urllib.parse.quote(promql, safe='')}"
    req = urllib.request.Request(
        url,
        headers={"Authorization": f"Bearer {token}", "Accept": "application/json"},
        method="GET",
    )
    with urllib.request.urlopen(req, timeout=TIMEOUT_SEC) as resp:
        payload = json.loads(resp.read().decode("utf-8"))
    if payload.get("status") != "success":
        raise RuntimeError(f"vmauth status={payload.get('status')}")
    return payload.get("data", {}).get("result", [])


def _simplify_result(rows: list[dict]) -> list[dict]:
    out: list[dict] = []
    for row in rows:
        val = row.get("value", [None, None])
        metric = row.get("metric", {})
        out.append({"metric": metric, "value": val[1] if len(val) >= 2 else None})
    return out


def _detect_declared_mode() -> str:
    mode = os.environ.get("DECLARED_LAB_MODE", "").strip().upper()
    if mode in {"FULL", "ECO", "OFF", "UNKNOWN"}:
        return mode
    return "UNKNOWN"


def collect() -> dict:
    now = dt.datetime.now(dt.timezone.utc).astimezone().isoformat(timespec="seconds")
    token = _load_token()
    sections: dict[str, dict] = {}
    reachable = False

    if not token:
        for sec_name in FIXED_QUERIES:
            sections[sec_name] = {
                "ok": False,
                "ms": 0,
                "error": "vmauth_ro_token missing",
                "data": None,
            }
        return {
            "system": "h24-monitoring",
            "schema_version": 2,
            "collected_at": now,
            "reachable": False,
            "declared_mode": _detect_declared_mode(),
            "epoch_id": None,
            "sections": sections,
            "probe_hashes": {},
        }

    for sec_name, qmap in FIXED_QUERIES.items():
        t0 = time.monotonic()
        data: dict[str, list[dict]] = {}
        err: str | None = None
        ok = True
        try:
            for key, promql in qmap.items():
                data[key] = _simplify_result(_vm_query(token, promql))
            reachable = True
        except urllib.error.HTTPError as exc:
            ok = False
            err = _redact(f"HTTP {exc.code}")
        except Exception as exc:
            ok = False
            err = _redact(f"{type(exc).__name__}: {exc}")
        ms = int((time.monotonic() - t0) * 1000)
        sections[sec_name] = {
            "ok": ok,
            "ms": ms,
            "error": err,
            "data": data if ok else None,
        }

    return {
        "system": "h24-monitoring",
        "schema_version": 2,
        "collected_at": now,
        "reachable": reachable,
        "declared_mode": _detect_declared_mode(),
        "epoch_id": None,
        "sections": sections,
        "probe_hashes": {},
    }


def main() -> int:
    envelope = collect()
    print(json.dumps(envelope, ensure_ascii=False))
    return 0 if envelope["reachable"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
