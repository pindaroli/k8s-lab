#!/usr/bin/env python3
"""Flat-entrypoint append-only MCP stdio server for Hermes field notes.

Pure Python stdlib (JSON-RPC 2.0 over stdio, newline-delimited).
Exposes only `add_field_note(system, text, category)`.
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

from common import diag_io  # noqa: E402

SYSTEM_RE = re.compile(r"^[a-z0-9][a-z0-9_-]*$")
ALLOWED_CATEGORIES = frozenset({"hw_change", "bios", "observation", "maintenance", "incident"})
MAX_TEXT_CHARS = 1000
MAX_NOTES_PER_DAY_UTC = 20

_REDACT_RULES = [
    (re.compile(r"(Authorization\s*:\s*(?:Bearer|Basic|Token)\s+)[^\s\"']+", re.I), r"\1[REDACTED]"),
    (re.compile(r"([a-z][a-z0-9+.-]*://[^/\s:@]+:)[^@\s/]+(@)", re.I), r"\1[REDACTED]\2"),
    (
        re.compile(
            r"(\b[A-Z0-9_]*(?:KEY|TOKEN|SECRET|PASSWORD|PASSWD|CREDENTIAL)[A-Z0-9_]*\s*[=:]\s*)([^\s\"',;}]+|\"[^\"]*\"|'[^']*')",
            re.I,
        ),
        r"\1[REDACTED]",
    ),
    (re.compile(r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----[\s\S]*?-----END [A-Z0-9 ]*PRIVATE KEY-----"), "[REDACTED_PRIVATE_KEY]"),
]


def redact(text: str) -> str:
    out = text
    for pat, repl in _REDACT_RULES:
        out = pat.sub(repl, out)
    return out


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


def add_field_note(system: str, text: str, category: str) -> dict[str, Any]:
    if not isinstance(system, str) or not SYSTEM_RE.match(system.strip()):
        raise ValueError(f"invalid system name: {system!r}")
    sys_name = system.strip()

    if not isinstance(category, str) or category.strip() not in ALLOWED_CATEGORIES:
        raise ValueError(f"invalid category: {category!r} (allowed: {sorted(ALLOWED_CATEGORIES)})")
    cat = category.strip()

    if not isinstance(text, str) or not text.strip():
        raise ValueError("text must be a non-empty string")
    if len(text) > MAX_TEXT_CHARS:
        raise ValueError(f"text exceeds max length ({MAX_TEXT_CHARS} chars)")
    cleaned_text = redact(text.strip())

    home = get_hermes_home()
    diag_root = _safe_resolve_under(home, "diag")
    sys_dir = _safe_resolve_under(diag_root, sys_name)
    if not sys_dir.is_dir():
        raise ValueError(f"system directory does not exist: diag/{sys_name}")
    notes_path = _safe_resolve_under(sys_dir, "field-notes.jsonl")

    now_utc = dt.datetime.now(dt.timezone.utc)
    today_prefix = now_utc.strftime("%Y-%m-%d")

    entry = {
        "ts": now_utc.isoformat(timespec="seconds"),
        "system": sys_name,
        "category": cat,
        "text": cleaned_text,
    }
    line_bytes = (json.dumps(entry, ensure_ascii=False) + "\n").encode("utf-8")

    with diag_io.diag_lock(diag_root / ".diag.lock", exclusive=True):
        count_today = 0
        if notes_path.is_file():
            for line in notes_path.read_text(encoding="utf-8", errors="replace").splitlines():
                line = line.strip()
                if not line:
                    continue
                try:
                    obj = json.loads(line)
                except Exception:
                    continue
                if str(obj.get("ts") or "").startswith(today_prefix):
                    count_today += 1
        if count_today >= MAX_NOTES_PER_DAY_UTC:
            raise ValueError(f"daily rate limit reached ({MAX_NOTES_PER_DAY_UTC} notes/day UTC)")

        fd = os.open(str(notes_path), os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o644)
        try:
            os.write(fd, line_bytes)
            os.fsync(fd)
        finally:
            os.close(fd)

    return {"ok": True, "entry": entry, "count_today_utc": count_today + 1}


TOOLS = [
    {
        "name": "add_field_note",
        "description": "Appende una nota operativa al diario di campo diag/<system>/field-notes.jsonl (solo append, max 20/giorno UTC).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "system": {"type": "string"},
                "text": {"type": "string", "maxLength": MAX_TEXT_CHARS},
                "category": {"type": "string", "enum": sorted(ALLOWED_CATEGORIES)},
            },
            "required": ["system", "text", "category"],
        },
    }
]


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
                    "serverInfo": {"name": "hermes-notes-append", "version": "1.0.0"},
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
                if tname != "add_field_note":
                    raise ValueError(f"unknown tool: {tname!r}")
                res = add_field_note(targs.get("system", ""), targs.get("text", ""), targs.get("category", ""))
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
