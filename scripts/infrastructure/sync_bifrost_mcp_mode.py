#!/usr/bin/env python3
"""
Synchronize Bifrost MCP client enabled/disabled state according to homelab power mode.

Modes:
  - full: all MCP servers enabled
  - eco:  H24 + TrueNAS/arrstack enabled; K8s/Talos/RAGFlow disabled
  - off:  only H24 MCP servers enabled; TrueNAS/arrstack/K8s/Talos/RAGFlow disabled
"""

from __future__ import annotations

import argparse
import base64
import json
import os
import subprocess
import sys
import urllib.error
import urllib.request
from typing import Any

SCRIPT_DIR = os.path.dirname(os.path.realpath(__file__))
ROOT_DIR = os.path.abspath(os.path.join(SCRIPT_DIR, "..", ".."))

DEFAULT_BIFROST_URL = os.environ.get("BIFROST_URL", "http://10.10.20.10:4000").rstrip("/")
DEFAULT_SOPS_FILE = os.path.join(ROOT_DIR, "secrets-sops", "bifrost-secrets.enc.yaml")

# Matrice SSoT allineata a wiki/plans/bifrost-h24-mcp-gateway-mode-aware.md
MCP_MODE_MATRIX: dict[str, list[str]] = {
    "h24": [
        "opnsense",
        "kef",
        "github",
        "meross",
        "tuya",
        "gemini_deepsearch",
        "google_contacts",
        "executor_ro",
        "kubernetes",
        "talos",
        "victorialogs_k8s",
        "victoriametrics_k8s",
        "victoriametrics_h24",
        "ragflow",
    ],
    "truenas": [
        "truenas",
        "arrstack",
    ],
    "k8s": [],
}

ENABLED_GROUPS_BY_MODE: dict[str, set[str]] = {
    "full": {"h24", "truenas", "k8s"},
    "eco": {"h24", "truenas"},
    "off": {"h24"},
}


def desired_disabled_map(mode: str) -> dict[str, bool]:
    active_groups = ENABLED_GROUPS_BY_MODE[mode]
    result: dict[str, bool] = {}
    for group, names in MCP_MODE_MATRIX.items():
        should_enable = group in active_groups
        for name in names:
            result[name] = not should_enable
    return result


def load_bifrost_credentials(sops_file: str) -> tuple[str, str]:
    user = os.environ.get("BIFROST_UI_USERNAME", "").strip()
    pwd = os.environ.get("BIFROST_UI_PASSWORD", "").strip()
    if user and pwd:
        return user, pwd

    if not os.path.isfile(sops_file):
        raise RuntimeError(f"File segreti Bifrost non trovato: {sops_file}")

    def extract(key: str) -> str:
        proc = subprocess.run(
            ["sops", "-d", "--extract", f'["stringData"]["{key}"]', sops_file],
            capture_output=True,
            text=True,
            check=True,
        )
        return proc.stdout.strip()

    return extract("BIFROST_UI_USERNAME"), extract("BIFROST_UI_PASSWORD")


class BifrostClient:
    def __init__(self, base_url: str, username: str, password: str):
        self.base_url = base_url.rstrip("/")
        self.username = username
        self.password = password
        self.headers: dict[str, str] = {
            "Accept": "application/json",
            "Content-Type": "application/json",
        }
        self._authenticate()

    def _authenticate(self) -> None:
        # Prova prima login session token (/api/session/login), fallback Basic Auth
        login_url = f"{self.base_url}/api/session/login"
        payload = json.dumps({"username": self.username, "password": self.password}).encode("utf-8")
        req = urllib.request.Request(login_url, data=payload, headers=self.headers, method="POST")
        try:
            with urllib.request.urlopen(req, timeout=10) as resp:
                data = json.loads(resp.read().decode("utf-8") or "{}")
                token = data.get("token") or data.get("access_token")
                if token:
                    self.headers["Authorization"] = f"Bearer {token}"
                    return
                cookie = resp.headers.get("Set-Cookie")
                if cookie:
                    self.headers["Cookie"] = cookie.split(";", 1)[0]
                    return
        except urllib.error.HTTPError:
            pass
        except Exception:
            pass

        basic = base64.b64encode(f"{self.username}:{self.password}".encode("utf-8")).decode("ascii")
        self.headers["Authorization"] = f"Basic {basic}"

    def request(self, method: str, path: str, payload: dict[str, Any] | None = None) -> Any:
        url = f"{self.base_url}{path}"
        data = json.dumps(payload).encode("utf-8") if payload is not None else None
        req = urllib.request.Request(url, data=data, headers=self.headers, method=method)
        try:
            with urllib.request.urlopen(req, timeout=20) as resp:
                raw = resp.read().decode("utf-8")
                return json.loads(raw) if raw else {}
        except urllib.error.HTTPError as exc:
            body = exc.read().decode("utf-8", errors="replace")
            raise RuntimeError(f"HTTP {exc.code} {method} {path}: {body}") from exc

    def list_mcp_clients(self) -> list[dict[str, Any]]:
        res = self.request("GET", "/api/mcp/clients")
        if isinstance(res, list):
            return res
        if isinstance(res, dict):
            return res.get("clients") or res.get("data") or []
        return []

    def set_client_disabled(self, client_id: str, client_obj: dict[str, Any], disabled: bool) -> Any:
        # Alcune versioni di Bifrost accettano patch parziale {"disabled": bool},
        # altre richiedono l'intero config; partiamo con il config minimo e fallback.
        payload: dict[str, Any] = {"disabled": disabled}
        try:
            return self.request("PUT", f"/api/mcp/client/{client_id}", payload)
        except RuntimeError as exc:
            if "400" not in str(exc) and "422" not in str(exc):
                raise
            merged = dict(client_obj.get("config", client_obj))
            merged["disabled"] = disabled
            return self.request("PUT", f"/api/mcp/client/{client_id}", merged)


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Sincronizza lo stato dei server MCP in Bifrost in base alla modalità del lab."
    )
    parser.add_argument("--mode", required=True, choices=["full", "eco", "off"])
    parser.add_argument("--bifrost-url", default=DEFAULT_BIFROST_URL)
    parser.add_argument("--sops-file", default=DEFAULT_SOPS_FILE)
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()

    target_map = desired_disabled_map(args.mode)
    user, pwd = load_bifrost_credentials(args.sops_file)
    client = BifrostClient(args.bifrost_url, user, pwd)

    clients = client.list_mcp_clients()
    if not clients:
        print(f"⚠️  Nessun client MCP trovato su {args.bifrost_url}/api/mcp/clients", file=sys.stderr)
        return 1

    print(f"🔌 [Bifrost MCP Mode] Target: {args.mode.upper()} ({args.bifrost_url})")
    changed = 0
    for entry in clients:
        cfg = entry.get("config", entry)
        cid = cfg.get("client_id") or entry.get("id") or entry.get("client_id")
        name = cfg.get("name") or entry.get("name") or cid
        key = name if name in target_map else cid
        if key not in target_map:
            print(f"ℹ️  [SKIP] {name} (id={cid}): non gestito dalla matrice mode-aware")
            continue

        desired_disabled = target_map[key]
        current_disabled = bool(cfg.get("disabled", entry.get("disabled", False)))
        state_label = "OFF" if desired_disabled else "ON"

        if current_disabled == desired_disabled:
            print(f"✅ [IDEMPOTENT] {name}: già {state_label}")
            continue

        if args.dry_run:
            print(f"🔍 [DRY-RUN] {name} (id={cid}): {'OFF' if current_disabled else 'ON'} -> {state_label}")
            changed += 1
            continue

        print(f"🔄 {name} (id={cid}): {'OFF' if current_disabled else 'ON'} -> {state_label}")
        client.set_client_disabled(cid, entry, desired_disabled)
        changed += 1

    print(f"✨ Completato (modifiche: {changed}, dry_run={args.dry_run})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
