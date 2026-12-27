#!/usr/bin/env python3
"""Template: stateless read-only diagnostic sensor (Schema v2 envelope)."""

from __future__ import annotations

import datetime as dt
import json
import re
from zoneinfo import ZoneInfo

SYSTEM_NAME = "__SYSTEM__"
SCHEMA_VERSION = 2
TZ = ZoneInfo("Europe/Rome")

_REDACT_RULES = [
    (re.compile(r"(Authorization\s*:\s*(?:Bearer|Basic|Token)\s+)[^\s\"']+", re.I), r"\1[REDACTED]"),
    (re.compile(r"([a-z][a-z0-9+.-]*://[^/\s:@]+:)[^@\s/]+(@)", re.I), r"\1[REDACTED]\2"),
    (re.compile(r"(\b[A-Z0-9_]*(?:KEY|TOKEN|SECRET|PASSWORD|PASSWD|CREDENTIAL)[A-Z0-9_]*\s*[=:]\s*)([^\s\"',;}]+|\"[^\"]*\"|'[^']*')", re.I), r"\1[REDACTED]"),
]


def redact(text: str) -> str:
    out = text
    for pat, repl in _REDACT_RULES:
        out = pat.sub(repl, out)
    return out


def collect() -> dict:
    now = dt.datetime.now(TZ)
    return {
        "system": SYSTEM_NAME,
        "schema_version": SCHEMA_VERSION,
        "collected_at": now.isoformat(timespec="seconds"),
        "reachable": True,
        "declared_mode": "ECO",
        "epoch_id": "epoch-1",
        "sections": {
            "core": {
                "ok": True,
                "ms": 1,
                "error": None,
                "data": {"status": "ok"},
            }
        },
        "probe_hashes": {},
    }


def main() -> int:
    print(json.dumps(collect(), ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
