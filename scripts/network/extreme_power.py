#!/usr/bin/env python3
"""Helper CLI per il controllo alimentazione dello Switch Extreme X620-10X.

Legge la configurazione dichiarativa `power_control` dal nodo `extreme` in
`rete.json` e comunica con il gateway REST locale (`tuya-mcp` o `meross-mcp`)
su TrueNAS / OrbStack senza credenziali hardcoded.
"""

from __future__ import annotations

import argparse
import json
import socket
import sys
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

EXIT_OK = 0
EXIT_ERROR = 1
EXIT_PROTECTED_DEVICE = 2
EXIT_MANUAL_MODE = 10

REPO_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_RETE_JSON = REPO_ROOT / "rete.json"

DEFAULT_PROTECTED_NAMES = {"ups", "presa-ups"}
DEFAULT_PROTECTED_UUIDS = {
    "2303168327141751200348e1e9bf25d7",
    "bf09d52ba044d7607dpstd",
}


class ProtectedDeviceError(RuntimeError):
    """Raised when an operation targets a protected power device (e.g. UPS)."""


def load_extreme_config(rete_path: Path) -> tuple[str, dict[str, Any]]:
    """Carica management_ip e power_control del nodo `extreme` da rete.json."""
    data = json.loads(rete_path.read_text(encoding="utf-8"))
    for nodo in data.get("nodi", []):
        if nodo.get("id") == "extreme":
            mgmt_ip = nodo.get("management_ip") or nodo.get("ip") or "192.168.2.1"
            power_cfg = nodo.get("power_control") or {}
            return mgmt_ip, power_cfg
    raise RuntimeError(f"Nodo 'extreme' non trovato in {rete_path}")


def is_tcp_reachable(host: str, port: int, timeout: float = 2.0) -> bool:
    """Verifica connettivita TCP verso host:port."""
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except OSError:
        return False


def assert_not_protected(
    device_id: str | None,
    device_name: str | None,
    power_cfg: dict[str, Any],
) -> None:
    """Guardrail anti-disastro: rifiuta tassativamente operazioni su presa `ups`."""
    protected_names = {
        str(n).strip().lower()
        for n in (power_cfg.get("protected_device_names") or DEFAULT_PROTECTED_NAMES)
    } | DEFAULT_PROTECTED_NAMES
    protected_uuids = {
        str(u).strip().lower()
        for u in (power_cfg.get("protected_device_uuids") or DEFAULT_PROTECTED_UUIDS)
    } | DEFAULT_PROTECTED_UUIDS

    if device_name and device_name.strip().lower() in protected_names:
        raise ProtectedDeviceError(
            f"BLOCCATO DAL GUARDRAIL: il dispositivo '{device_name}' e protetto (UPS)."
        )
    if device_id and device_id.strip().lower() in protected_uuids:
        raise ProtectedDeviceError(
            f"BLOCCATO DAL GUARDRAIL: l'UUID '{device_id}' appartiene a un dispositivo protetto (UPS)."
        )


def _http_json(url: str, method: str = "GET", timeout: float = 4.0) -> Any:
    req = urllib.request.Request(url, method=method)
    if method == "POST":
        req.data = b""
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8"))


def discover_gateway_base(provider_type: str) -> str | None:
    """Rileva l'endpoint attivo del gateway REST (`tuya` o `meross`)."""
    prefix = provider_type.strip().lower()
    candidates = [
        f"http://mcp.pindaroli.org:8100/{prefix}",
        f"http://10.10.20.50:8100/{prefix}",
        f"http://10.10.20.100:8100/{prefix}",
    ]
    for base in candidates:
        try:
            res = _http_json(f"{base}/healthz", method="GET", timeout=2.0)
            if isinstance(res, dict) and res.get("status") == "ok":
                return base
        except (urllib.error.URLError, TimeoutError, OSError, json.JSONDecodeError):
            continue
    return None


def resolve_device(base_url: str, power_cfg: dict[str, Any]) -> dict[str, Any]:
    """Risolve il dispositivo target dal gateway REST e applica il guardrail."""
    target_uuid = str(power_cfg.get("device_uuid") or "").strip()
    target_name = str(power_cfg.get("device_name") or "").strip()
    assert_not_protected(target_uuid, target_name, power_cfg)

    devices = _http_json(f"{base_url}/api/v1/devices?update=false", method="GET", timeout=10.0)
    if not isinstance(devices, list):
        raise RuntimeError(f"Risposta inattesa da {base_url}/api/v1/devices: {devices}")

    matched: dict[str, Any] | None = None
    if target_uuid:
        for dev in devices:
            if str(dev.get("uuid", "")).lower() == target_uuid.lower():
                matched = dev
                break
    if matched is None and target_name:
        for dev in devices:
            if str(dev.get("name", "")).lower() == target_name.lower():
                matched = dev
                break

    if matched is None:
        raise RuntimeError(
            f"Dispositivo smart plug non trovato su {base_url} "
            f"(uuid='{target_uuid}', name='{target_name}')."
        )

    assert_not_protected(matched.get("uuid"), matched.get("name"), power_cfg)
    return matched


def build_status_payload(mgmt_ip: str, power_cfg: dict[str, Any]) -> dict[str, Any]:
    provider = str(power_cfg.get("type") or "tuya").strip().lower()
    enabled = bool(power_cfg.get("enabled", False))
    ssh_up = is_tcp_reachable(mgmt_ip, 22, timeout=2.0)

    payload: dict[str, Any] = {
        "switch_ip": mgmt_ip,
        "switch_ssh_up": ssh_up,
        "provider": provider,
        "enabled": enabled,
        "device_name": power_cfg.get("device_name", ""),
        "device_uuid": power_cfg.get("device_uuid", ""),
        "host": power_cfg.get("host", ""),
        "manual_wait_timeout_seconds": int(power_cfg.get("manual_wait_timeout_seconds", 300)),
        "boot_timeout_seconds": int(power_cfg.get("boot_timeout_seconds", 180)),
        "stabilization_seconds": int(power_cfg.get("stabilization_seconds", 10)),
        "save_config_before_off": bool(power_cfg.get("save_config_before_off", True)),
        "gateway_url": None,
        "plug_online": None,
        "plug_is_on": None,
        "power_w": None,
    }

    if enabled:
        base_url = discover_gateway_base(provider)
        payload["gateway_url"] = base_url
        if base_url:
            try:
                dev = resolve_device(base_url, power_cfg)
                payload["plug_online"] = dev.get("online")
                channels = dev.get("channels") or []
                if channels:
                    payload["plug_is_on"] = channels[0].get("is_on")
                try:
                    pwr = _http_json(f"{base_url}/api/v1/devices/{dev['uuid']}/power", timeout=4.0)
                    payload["power_w"] = pwr.get("power_w")
                except Exception:
                    pass
            except ProtectedDeviceError:
                raise
            except Exception as exc:
                payload["gateway_error"] = str(exc)

    return payload


def run_action(
    action: str,
    power_cfg: dict[str, Any],
    dry_run: bool = False,
) -> tuple[int, dict[str, Any]]:
    provider = str(power_cfg.get("type") or "tuya").strip().lower()
    enabled = bool(power_cfg.get("enabled", False))
    target_uuid = str(power_cfg.get("device_uuid") or "").strip()
    target_name = str(power_cfg.get("device_name") or "").strip()
    channel = int(power_cfg.get("channel", 0))

    assert_not_protected(target_uuid, target_name, power_cfg)

    if not enabled:
        return EXIT_MANUAL_MODE, {
            "status": "MANUAL_MODE",
            "action": action,
            "message": "power_control.enabled=false in rete.json: richiesta gestione manuale.",
        }

    base_url = discover_gateway_base(provider)
    if not base_url:
        raise RuntimeError(f"Nessun gateway REST '{provider}' raggiungibile su :8100.")

    dev = resolve_device(base_url, power_cfg)
    device_id = dev["uuid"]
    assert_not_protected(device_id, dev.get("name"), power_cfg)

    if dry_run:
        return EXIT_OK, {
            "status": "DRY_RUN",
            "action": action,
            "provider": provider,
            "gateway_url": base_url,
            "device_id": device_id,
            "device_name": dev.get("name"),
            "channel": channel,
        }

    res = _http_json(
        f"{base_url}/api/v1/devices/{device_id}/{action}?channel={channel}",
        method="POST",
        timeout=8.0,
    )
    channels = res.get("channels") or []
    is_on = channels[0].get("is_on") if channels else None
    return EXIT_OK, {
        "status": "OK",
        "action": action,
        "provider": provider,
        "gateway_url": base_url,
        "device_id": device_id,
        "device_name": res.get("name"),
        "is_on": is_on,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Controllo alimentazione Switch Extreme X620-10X")
    parser.add_argument("--rete-json", type=Path, default=DEFAULT_RETE_JSON)
    parser.add_argument("--status", action="store_true", help="Mostra stato switch e presa smart")
    parser.add_argument("--action", choices=["on", "off"], help="Accende o spegne la presa smart")
    parser.add_argument("--dry-run", action="store_true", help="Simula l'azione senza inviare comandi")
    parser.add_argument("--json", action="store_true", help="Output in formato JSON")
    args = parser.parse_args(argv)

    if not args.status and not args.action:
        args.status = True

    try:
        mgmt_ip, power_cfg = load_extreme_config(args.rete_json)

        if args.status and not args.action:
            payload = build_status_payload(mgmt_ip, power_cfg)
            if args.json:
                print(json.dumps(payload, indent=2))
            else:
                print(f"Switch Extreme ({payload['switch_ip']}): SSH={'UP' if payload['switch_ssh_up'] else 'DOWN'}")
                print(
                    f"Power Control: provider={payload['provider']}, enabled={payload['enabled']}, "
                    f"device={payload['device_name']} ({payload['device_uuid']})"
                )
                print(
                    f"Gateway: {payload['gateway_url'] or 'non raggiungibile'} | "
                    f"Plug online={payload['plug_online']}, is_on={payload['plug_is_on']}, power_w={payload['power_w']}"
                )
            return EXIT_OK

        code, result = run_action(args.action, power_cfg, dry_run=args.dry_run)
        if args.json:
            print(json.dumps(result, indent=2))
        else:
            print(f"[{result['status']}] action={result['action']} -> {result}")
        return code

    except ProtectedDeviceError as exc:
        if args.json:
            print(json.dumps({"status": "BLOCKED", "error": str(exc)}))
        else:
            print(f"❌ {exc}", file=sys.stderr)
        return EXIT_PROTECTED_DEVICE
    except Exception as exc:
        if args.json:
            print(json.dumps({"status": "ERROR", "error": str(exc)}))
        else:
            print(f"❌ Errore: {exc}", file=sys.stderr)
        return EXIT_ERROR


if __name__ == "__main__":
    sys.exit(main())
