#!/usr/bin/env python3
"""Unit tests for Piano B1: Schema v2 envelope shim, root probe, and sensor redaction."""

from __future__ import annotations

import importlib.machinery
import importlib.util
import json
from pathlib import Path
import sys
import unittest
from unittest import mock

REPO_ROOT = Path(__file__).resolve().parents[4]
DIST_ROOT = REPO_ROOT / "scripts" / "hermes" / "telegram-ro"
sys.path.insert(0, str(DIST_ROOT / "scripts"))

from common import envelope  # noqa: E402


def _load_module(name: str, path: Path):
    loader = importlib.machinery.SourceFileLoader(name, str(path))
    spec = importlib.util.spec_from_loader(name, loader)
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


PROBE_PATH = REPO_ROOT / "scripts" / "truenas" / "diag-ro" / "truenas-diag-root-probe"
SENSOR_PATH = REPO_ROOT / "scripts" / "truenas" / "collect_truenas_diag.py"

probe_mod = _load_module("truenas_diag_root_probe", PROBE_PATH)
sensor_mod = _load_module("collect_truenas_diag", SENSOR_PATH)


class TestSensorV2B1(unittest.TestCase):
    def test_to_flat_v1_preserves_anomalies_and_unreachable_error(self) -> None:
        v2_up = {
            "system": "truenas",
            "schema_version": 2,
            "collected_at": "2026-12-27T21:00:00+01:00",
            "reachable": True,
            "declared_mode": "ECO",
            "epoch_id": "boot-xyz",
            "sections": {
                "core": {"ok": True, "ms": 100, "error": None, "data": {"boot_id": "boot-xyz"}},
            },
            "probe_hashes": {"truenas_diag_root_probe": "abc"},
            "anomalies": [{"key": "unclean_reboot:boot-xyz", "severity": "CRITICAL", "msg": "blocco"}],
        }
        self.assertEqual(envelope.validate_envelope(v2_up), [])
        flat = envelope.to_flat_v1(envelope.normalize_record(v2_up))
        self.assertEqual(flat["anomalies"][0]["key"], "unclean_reboot:boot-xyz")
        self.assertEqual(flat["boot_id"], "boot-xyz")

        v2_down = {
            "system": "truenas",
            "schema_version": 2,
            "collected_at": "2026-12-27T21:30:00+01:00",
            "reachable": False,
            "declared_mode": "ECO",
            "epoch_id": None,
            "sections": {
                "core": {
                    "ok": False,
                    "ms": 5000,
                    "error": "ssh timeout",
                    "data": {"reachability": {"lan_ping": False, "oob_ping": False}},
                },
            },
            "probe_hashes": {},
        }
        self.assertEqual(envelope.validate_envelope(v2_down), [])
        flat_down = envelope.to_flat_v1(envelope.normalize_record(v2_down))
        self.assertEqual(flat_down["ssh_error"], "ssh timeout")
        self.assertEqual(flat_down["reachability"]["lan_ping"], False)

    def test_redaction_removes_only_secrets(self) -> None:
        raw = (
            "PASSWORD=hunter2 Authorization: Bearer abc123def "
            "url=https://admin:superpass@10.10.20.50/api API_KEY=xyz987 "
            "unit=middlewared.service rc=1"
        )
        for fn in (probe_mod.redact, sensor_mod.redact):
            cleaned = fn(raw)
            for secret in ("hunter2", "abc123def", "superpass", "xyz987"):
                self.assertNotIn(secret, cleaned)
            self.assertIn("10.10.20.50", cleaned)
            self.assertIn("middlewared.service", cleaned)
            self.assertIn("rc=1", cleaned)

    def test_probe_docker_empty_and_missing_prev_boot(self) -> None:
        with mock.patch.object(probe_mod, "run", return_value=(0, "")):
            res = probe_mod.collect_docker_containers()
            self.assertEqual(res, {"docker_ok": True, "items": []})

        def fake_list_boots(cmd, timeout=15):
            if "--list-boots" in cmd:
                return 0, json.dumps([{"index": 0, "boot_id": "only-boot", "first_entry": 1798387777000000, "last_entry": 1798388000000000}])
            return -1, ""

        with mock.patch.object(probe_mod, "run", side_effect=fake_list_boots):
            res = probe_mod.collect_prev_boot_shutdown()
            self.assertIsNone(res["prev_boot_clean_shutdown"])
            self.assertIsNone(res["prev_boot_id"])

        def fake_prev_boot_fail(cmd, timeout=15):
            if "--list-boots" in cmd:
                return 0, json.dumps([
                    {"index": -1, "boot_id": "b-prev", "first_entry": 1000000, "last_entry": 5000000},
                    {"index": 0, "boot_id": "b-curr", "first_entry": 10000000, "last_entry": 11000000},
                ])
            return 1, ""

        with mock.patch.object(probe_mod, "run", side_effect=fake_prev_boot_fail):
            res = probe_mod.collect_prev_boot_shutdown()
            self.assertIsNone(res["prev_boot_clean_shutdown"])
            self.assertEqual(res["estimated_downtime_sec"], 5)

    def test_sensor_partial_failure_keeps_core_intact(self) -> None:
        fake_remote = {
            "epoch_id": "boot-123",
            "probe_hashes": {"truenas_diag_root_probe": "deadbeef"},
            "sections": {
                "core": {"ok": True, "ms": 200, "error": None, "data": {"boot_id": "boot-123"}},
                "backup_tasks": {"ok": False, "ms": 6000, "error": "replication.query: rc=-3 timeout", "data": {"tasks": [], "failed_jobs_24h": []}},
                "docker_containers": {"ok": True, "ms": 0, "error": None, "data": {"docker_ok": True, "items": []}},
                "os_health": {"ok": True, "ms": 50, "error": None, "data": {"systemd_failed": [], "services": {"truenas_s3": "active"}, "root_fs_used_pct": 12}},
            },
        }
        with mock.patch.object(sensor_mod, "ping_reachable", return_value=True), \
             mock.patch.object(sensor_mod, "tcp_reachable", return_value=True), \
             mock.patch.object(sensor_mod, "get_declared_mode", return_value="ECO"), \
             mock.patch.object(sensor_mod, "collect_remote", return_value=(fake_remote, None)), \
             mock.patch("sys.argv", ["collect_truenas_diag.py"]):
            from io import StringIO
            buf = StringIO()
            with mock.patch("sys.stdout", buf):
                rc = sensor_mod.main()
            self.assertEqual(rc, 0)
            env = json.loads(buf.getvalue())
            self.assertEqual(envelope.validate_envelope(env), [])
            self.assertTrue(env["sections"]["core"]["ok"])
            self.assertFalse(env["sections"]["backup_tasks"]["ok"])
            self.assertIn("timeout", env["sections"]["backup_tasks"]["error"])
            self.assertEqual(env["probe_hashes"]["truenas_diag_root_probe"], "deadbeef")


if __name__ == "__main__":
    unittest.main(verbosity=2)
