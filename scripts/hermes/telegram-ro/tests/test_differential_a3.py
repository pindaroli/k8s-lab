#!/usr/bin/env python3
"""Regression test suite for Hermes External Monitor (TrueNAS module v1, Piano A3).

Verifies:
1. All 10 G4 matrix cases (deterministic alerting, dedupe, cooldown, expected_off, recovery, exceptions).
2. Case G4-bis (approved condition-key reset bugfix):
   `service:docker:inactive` -> healthy tick -> `service:docker:inactive` emits 2 alerts,
   while epoch keys (`sync_flood:*`, `reboot:*`) stay deduplicated.
3. Daily digest generation (Telegram summary + email subject/body + `--now` determinism).
4. Envelope JSON Schema validation (`from_v1()` + `validate_envelope()`) and
   round-trip `normalize_record()` on v1 records and synthetic v2 envelopes.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

REPO_ROOT = Path(__file__).resolve().parents[4]
DIST_ROOT = REPO_ROOT / "scripts" / "hermes" / "telegram-ro"
NEW_TICK = DIST_ROOT / "scripts" / "truenas_tick.py"
NEW_DIGEST = DIST_ROOT / "scripts" / "truenas_digest.py"
SCHEMA_PATH = REPO_ROOT / "schemas" / "hermes-monitor" / "sensor-envelope.schema.json"
A0_SNAPSHOT_DIR = REPO_ROOT / "scratch" / "hermes-A0-snapshot"

sys.path.insert(0, str(DIST_ROOT / "scripts"))
from common import envelope  # noqa: E402
from truenas import digest as digest_mod  # noqa: E402


def make_healthy_payload(
    *,
    boot_id: str = "boot-aaa",
    r0: str = "[0x00080800]: software wrote 0x6 to reset control register 0xCF9",
    zpool: str = "all pools are healthy",
    services: dict | None = None,
    edac_ce: int = 0,
    edac_ue: int = 0,
    ups_status: str = "OL",
    declared_mode: str = "ECO",
    ssh_ok: bool = True,
    timestamp: str | None = None,
) -> dict:
    rec = {
        "schema_version": 1,
        "stateless": True,
        "declared_mode": declared_mode,
        "ssh_ok": ssh_ok,
        "ssh_error": None if ssh_ok else "ssh: connect to host 10.10.20.50: Connection timed out",
        "reachability": {
            "lan_ping": ssh_ok,
            "lan_ssh_port": ssh_ok,
            "oob_ping": ssh_ok,
            "oob_ssh_port": ssh_ok,
        },
        "boot_id": boot_id,
        "uptime_sec": 3600,
        "uptime_human": " 10:00:00 up  1:00,  0 users,  load average: 0.10, 0.10, 0.10",
        "reset_reasons": {"0": r0, "-1": None, "-2": None, "-3": None},
        "kernel_hw_errors": [],
        "zpool_status_x": zpool,
        "services": services or {"middlewared": "active", "smbd": "active", "nfs-server": "active", "docker": "active"},
        "edac_ce": edac_ce,
        "edac_ue": edac_ue,
        "edac_dimm_errors": [],
        "ups": {"ups.status": ups_status, "battery.charge": "100", "input.voltage": "231.0", "ups.load": "0"},
        "sensors": {"cpu_tctl_c": 48.0, "vcore_v": 1.01, "nvme_max_c": 42.0},
        "mem_avail_pct": 45.0,
        "mem_avail_gib": 21.0,
        "collector_duration_ms": 2000,
    }
    if timestamp is not None:
        rec["timestamp"] = timestamp
    return rec


def run_script(
    script: Path,
    *,
    state_dir: Path,
    fixture: Path | None = None,
    now: str | None = None,
    extra_args: list[str] | None = None,
) -> subprocess.CompletedProcess:
    cmd = [sys.executable, str(script), "--state-dir", str(state_dir)]
    if fixture is not None:
        cmd += ["--fixture", str(fixture)]
    if now is not None:
        cmd += ["--now", now]
    if extra_args:
        cmd += extra_args
    env = os.environ.copy()
    env["HERMES_HOME"] = str(state_dir.parent)
    return subprocess.run(cmd, capture_output=True, text=True, env=env, check=False)


class TestMonitorA3(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp(prefix="hermes-a3-test-"))
        self.addCleanup(lambda: shutil.rmtree(self.tmp, ignore_errors=True))

    def _run_ticks(self, steps: list[tuple[dict, str]], init_state: dict | None = None) -> tuple[list[str], dict, Path]:
        state_dir = self.tmp / "truenas"
        state_dir.mkdir(parents=True, exist_ok=True)
        if init_state is not None:
            (state_dir / "state.json").write_text(json.dumps(init_state, indent=2) + "\n", encoding="utf-8")

        outs = []
        for idx, (payload, now_iso) in enumerate(steps):
            fx = self.tmp / f"fx_{idx}.json"
            fx.write_text(json.dumps(payload), encoding="utf-8")
            proc = run_script(NEW_TICK, state_dir=state_dir, fixture=fx, now=now_iso)
            self.assertEqual(proc.returncode, 0, proc.stderr)
            outs.append(proc.stdout)

        final_state = json.loads((state_dir / "state.json").read_text(encoding="utf-8"))
        return outs, final_state, state_dir

    def test_g4_1_tick_ok_x5(self) -> None:
        steps = [(make_healthy_payload(), f"2026-12-27T10:{i:02d}:00+01:00") for i in range(0, 50, 10)]
        outs, _, _ = self._run_ticks(steps, {"last_boot_id": "boot-aaa"})
        self.assertEqual(sum(1 for o in outs if o.strip()), 0)

    def test_g4_2_sync_flood_then_2_ticks_same_boot(self) -> None:
        sf = make_healthy_payload(boot_id="boot-sf1", r0="[0x08000800]: data fabric sync flood")
        steps = [
            (sf, "2026-12-27T10:09:00+01:00"),
            (sf, "2026-12-27T10:39:00+01:00"),
            (sf, "2026-12-27T11:09:00+01:00"),
        ]
        outs, st, _ = self._run_ticks(steps, {"last_boot_id": "boot-aaa"})
        self.assertEqual([bool(o.strip()) for o in outs], [True, False, False])
        self.assertIn("[CRITICAL]", outs[0])
        self.assertIn("sync_flood:boot-sf1", st["sent_anomaly_keys"])

    def test_g4_3_clean_reboot_warn_immediate(self) -> None:
        rb = make_healthy_payload(boot_id="boot-clean2", r0="[0x00080800]: software reset")
        outs, st, _ = self._run_ticks([(rb, "2026-12-27T10:09:00+01:00")], {"last_boot_id": "boot-aaa"})
        self.assertEqual([bool(o.strip()) for o in outs], [True])
        self.assertIn("[WARN]", outs[0])
        self.assertIn("reboot:boot-clean2", st["sent_anomaly_keys"])

    def test_g4_4_down_expected_off_x3(self) -> None:
        down_off = make_healthy_payload(ssh_ok=False, declared_mode="OFF")
        steps = [(down_off, f"2026-12-27T10:{i:02d}:00+01:00") for i in (9, 39, 59)]
        outs, _, sdir = self._run_ticks(steps)
        self.assertEqual(sum(1 for o in outs if o.strip()), 0)
        hist = [json.loads(l) for l in (sdir / "history-2026-12.jsonl").read_text().splitlines()]
        self.assertTrue(all(r.get("expected_off") is True for r in hist))

    def test_g4_5_down_eco_x3_within_2h(self) -> None:
        down_eco = make_healthy_payload(ssh_ok=False, declared_mode="ECO")
        steps = [
            (down_eco, "2026-12-27T10:09:00+01:00"),
            (down_eco, "2026-12-27T10:39:00+01:00"),
            (down_eco, "2026-12-27T11:09:00+01:00"),
        ]
        outs, _, _ = self._run_ticks(steps)
        self.assertEqual([bool(o.strip()) for o in outs], [False, True, False])

    def test_g4_6_down_unknown_x2(self) -> None:
        down_unk = make_healthy_payload(ssh_ok=False, declared_mode="UNKNOWN")
        steps = [
            (down_unk, "2026-12-27T10:09:00+01:00"),
            (down_unk, "2026-12-27T10:39:00+01:00"),
        ]
        outs, _, _ = self._run_ticks(steps)
        self.assertEqual([bool(o.strip()) for o in outs], [False, True])

    def test_g4_7_recovery_after_down_alert(self) -> None:
        down_eco = make_healthy_payload(ssh_ok=False, declared_mode="ECO")
        up = make_healthy_payload(boot_id="boot-aaa")
        steps = [
            (down_eco, "2026-12-27T10:09:00+01:00"),
            (down_eco, "2026-12-27T10:39:00+01:00"),
            (up, "2026-12-27T11:09:00+01:00"),
        ]
        outs, st, _ = self._run_ticks(steps, {"last_boot_id": "boot-aaa"})
        self.assertEqual([bool(o.strip()) for o in outs], [False, True, True])
        self.assertIn("tornato raggiungibile", outs[2])
        self.assertFalse(st["down_alert_sent"])

    def test_g4_8_zpool_degraded_x2(self) -> None:
        deg = make_healthy_payload(zpool="pool 'oliraid' is DEGRADED")
        steps = [
            (deg, "2026-12-27T10:09:00+01:00"),
            (deg, "2026-12-27T10:39:00+01:00"),
        ]
        outs, _, _ = self._run_ticks(steps, {"last_boot_id": "boot-aaa"})
        self.assertEqual([bool(o.strip()) for o in outs], [True, False])

    def test_g4_9_executor_http_error_cooldown(self) -> None:
        err = {"_http_error": "HTTP 502: Bad Gateway"}
        steps = [
            (err, "2026-12-27T10:09:00+01:00"),
            (err, "2026-12-27T10:39:00+01:00"),
            (err, "2026-12-27T12:15:00+01:00"),
        ]
        outs, _, _ = self._run_ticks(steps)
        self.assertEqual([bool(o.strip()) for o in outs], [True, False, True])

    def test_g4_10_forced_exception_nonzero_rc(self) -> None:
        sdir = self.tmp / "exc"
        sdir.mkdir()
        proc = run_script(NEW_TICK, state_dir=sdir, extra_args=["--force-exception"])
        self.assertNotEqual(proc.returncode, 0)
        self.assertIn("forced test exception", proc.stderr)

    def test_g4_bis_condition_key_reset(self) -> None:
        """G4-bis: condition-scoped keys clear on healthy tick so recurrence alerts again."""
        init = {
            "last_boot_id": "boot-aaa",
            "sent_anomaly_keys": ["reboot:boot-aaa", "sync_flood:boot-old"],
        }
        bad = make_healthy_payload(services={"middlewared": "active", "smbd": "active", "nfs-server": "active", "docker": "inactive"})
        good = make_healthy_payload()
        steps = [
            (bad, "2026-12-27T10:09:00+01:00"),
            (good, "2026-12-27T10:39:00+01:00"),
            (bad, "2026-12-27T11:09:00+01:00"),
            (good, "2026-12-27T11:39:00+01:00"),
        ]
        outs, st, _ = self._run_ticks(steps, init)
        self.assertEqual([bool(o.strip()) for o in outs], [True, False, True, False])
        self.assertNotIn("service:docker:inactive", st["sent_anomaly_keys"])
        self.assertIn("reboot:boot-aaa", st["sent_anomaly_keys"])
        self.assertIn("sync_flood:boot-old", st["sent_anomaly_keys"])

    def test_digest_deterministic_now(self) -> None:
        sdir = self.tmp / "dig"
        sdir.mkdir()
        rec1 = make_healthy_payload(timestamp="2026-12-27T20:09:00+01:00")
        rec2 = make_healthy_payload(timestamp="2026-12-28T07:39:00+01:00")
        (sdir / "history-2026-12.jsonl").write_text(
            "\n".join(json.dumps(r) for r in (rec1, rec2)) + "\n", encoding="utf-8"
        )
        proc = run_script(NEW_DIGEST, state_dir=sdir, extra_args=["--no-email", "--now", "2026-12-28T08:00:00+01:00"])
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn("[TrueNAS Digest 24h] 2026-12-28", proc.stdout)
        self.assertIn("Run: 2", proc.stdout)
        # Second run same day without --force is silent (dedupe)
        proc2 = run_script(NEW_DIGEST, state_dir=sdir, extra_args=["--no-email", "--now", "2026-12-28T08:05:00+01:00"])
        self.assertEqual(proc2.returncode, 0)
        self.assertEqual(proc2.stdout, "")

    def test_envelope_schema_and_roundtrip(self) -> None:
        schema = json.loads(SCHEMA_PATH.read_text(encoding="utf-8"))
        self.assertEqual(schema["type"], "object")

        records = [make_healthy_payload(timestamp="2026-12-27T20:09:00+01:00")]
        hist_src = A0_SNAPSHOT_DIR / "history-2026-12.jsonl"
        if hist_src.is_file():
            records = [json.loads(l) for l in hist_src.read_text(encoding="utf-8").splitlines() if l.strip()]

        for idx, rec in enumerate(records):
            env = envelope.from_v1(rec, system="truenas")
            self.assertEqual(envelope.validate_envelope(env), [], f"Record #{idx} invalid")
            self.assertEqual(envelope.normalize_record(rec), envelope.normalize_record(env))
            flat = envelope.to_flat_v1(env)
            self.assertEqual(flat.get("timestamp"), rec.get("timestamp"))
            self.assertEqual(flat.get("ssh_ok"), bool(rec.get("ssh_ok", False)))

        v2_env = {
            "system": "opnsense",
            "schema_version": 2,
            "collected_at": "2026-12-27T20:00:00+01:00",
            "reachable": True,
            "declared_mode": "ECO",
            "epoch_id": "opnsense-boottime-1798300000",
            "sections": {
                "core": {"ok": True, "ms": 120, "error": None, "data": {"gateways": "online"}},
            },
            "probe_hashes": {"wrapper": "abc123"},
        }
        self.assertEqual(envelope.validate_envelope(v2_env), [])
        self.assertEqual(envelope.normalize_record(v2_env), v2_env)


if __name__ == "__main__":
    unittest.main(verbosity=2)
