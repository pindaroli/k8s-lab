#!/usr/bin/env python3
"""Validate MCP server references in GEMINI.md against live MCP configs.

Checks that every MCP server listed on the `- **Stato Live**:` line in GEMINI.md:
1. Exists and is not disabled in ~/.gemini/config/mcp_config.json (if present locally).
2. Matches an enabled client in docker/mcp/bifrost/config.json (by client name/id
   or by matching the MCP endpoint path from mcp_config.json).
"""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path
from typing import Dict, List, Set, Tuple
from urllib.parse import urlparse

REPO_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_GEMINI_MD = REPO_ROOT / "GEMINI.md"
DEFAULT_BIFROST_CONFIG = REPO_ROOT / "docker" / "mcp" / "bifrost" / "config.json"
DEFAULT_MCP_CONFIG = Path.home() / ".gemini" / "config" / "mcp_config.json"

STATO_LIVE_RE = re.compile(r"^\s*-\s*\*\*Stato Live\*\*.*?\(([^)]+)\)", re.MULTILINE)
BACKTICK_RE = re.compile(r"`([a-zA-Z0-9._-]+)`")


def _extract_gemini_mcp_refs(gemini_md_path: Path) -> List[str]:
    text = gemini_md_path.read_text(encoding="utf-8")
    match = STATO_LIVE_RE.search(text)
    if not match:
        raise ValueError(
            f"Impossibile trovare la riga '- **Stato Live**: (...)' in {gemini_md_path}"
        )
    refs = BACKTICK_RE.findall(match.group(1))
    if not refs:
        raise ValueError(
            f"Nessun server MCP tra backtick trovato nella riga 'Stato Live' di {gemini_md_path}"
        )
    return refs


def _load_mcp_config(mcp_config_path: Path) -> Tuple[Dict[str, dict], Set[str]]:
    data = json.loads(mcp_config_path.read_text(encoding="utf-8"))
    servers = data.get("mcpServers", {})
    enabled = {
        name for name, cfg in servers.items() if isinstance(cfg, dict) and not cfg.get("disabled", False)
    }
    return servers, enabled


def _load_bifrost_clients(bifrost_config_path: Path) -> Tuple[Set[str], Set[str]]:
    data = json.loads(bifrost_config_path.read_text(encoding="utf-8"))
    clients = data.get("mcp", {}).get("client_configs", [])
    names: Set[str] = set()
    paths: Set[str] = set()
    for client in clients:
        if not isinstance(client, dict) or client.get("disabled", False):
            continue
        for key in ("client_id", "name"):
            val = client.get(key)
            if isinstance(val, str) and val:
                names.add(val)
        conn = client.get("connection_string")
        if isinstance(conn, str) and conn:
            parsed = urlparse(conn)
            if parsed.path:
                paths.add(parsed.path.rstrip("/"))
    return names, paths


def _endpoint_path(server_cfg: dict) -> str:
    url = server_cfg.get("serverUrl") or server_cfg.get("url") or ""
    if not isinstance(url, str) or not url:
        return ""
    return urlparse(url).path.rstrip("/")


def validate_refs(
    gemini_md_path: Path = DEFAULT_GEMINI_MD,
    bifrost_config_path: Path = DEFAULT_BIFROST_CONFIG,
    mcp_config_path: Path = DEFAULT_MCP_CONFIG,
) -> List[str]:
    errors: List[str] = []

    try:
        refs = _extract_gemini_mcp_refs(gemini_md_path)
    except (OSError, ValueError) as exc:
        return [str(exc)]

    if not bifrost_config_path.is_file():
        return [f"File mancante: {bifrost_config_path}"]

    bifrost_names, bifrost_paths = _load_bifrost_clients(bifrost_config_path)

    mcp_servers: Dict[str, dict] = {}
    mcp_enabled: Set[str] = set()
    has_mcp_config = mcp_config_path.is_file()
    if has_mcp_config:
        mcp_servers, mcp_enabled = _load_mcp_config(mcp_config_path)

    for ref in refs:
        if has_mcp_config:
            if ref not in mcp_servers:
                errors.append(
                    f"[mcp_config.json] Server '{ref}' citato in GEMINI.md non trovato."
                )
            elif ref not in mcp_enabled:
                errors.append(
                    f"[mcp_config.json] Server '{ref}' citato in GEMINI.md è disabilitato."
                )

        matched_bifrost = ref in bifrost_names
        if not matched_bifrost and ref in mcp_servers:
            path = _endpoint_path(mcp_servers[ref])
            if path and path in bifrost_paths:
                matched_bifrost = True

        if not matched_bifrost:
            errors.append(
                f"[bifrost/config.json] Server '{ref}' citato in GEMINI.md non corrisponde ad alcun client attivo."
            )

    return errors


def main() -> int:
    errors = validate_refs()
    if errors:
        print("FAIL: disallineamento riferimenti MCP in GEMINI.md:", file=sys.stderr)
        for err in errors:
            print(f"  - {err}", file=sys.stderr)
        return 1
    print("OK: tutti i server MCP citati in GEMINI.md sono presenti e attivi.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
