#!/usr/bin/env python3
"""Unit tests for Piano B2: TrueNAS rules v2, digest v2, warn_streaks & signature rate-limit."""

from __future__ import annotations

import hashlib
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
TICK_SCRIPT = DIST_ROOT / "scripts" / "truenas_tick.py"
DIGEST_SCRIPT = DIST_ROOT / "scripts" / "truenas_digest.py"
WRAPPER_LOCAL = REPO_ROOT / "scripts" / "truenas" / "diag-ro" / "truenas-diag-root-probe"

sys.path.insert(0, str(DIST_ROOT / "scripts"))
from truenas import rules as rules_mod  # noqa: E402


def make_v2_env(
    *,
    boot_id: str = "boot-aaa",
    r0: str | None = "[0x00080800]: software wrote 0x6 to reset control register 0xCF9",
    prev_boot_shutdown: dict | None = None,
    tasks: list[dict] | None = None,
    docker_ok: bool = True,
    containers: list[dict] | None = None,
    systemd_failed: list[str] | None = None,
    root_fs_used_pct: int = 12,
    probe_sha: str | None = rules_mod.EXPECTED_ROOT_PROBE_SHA256,
    reachable: bool = True,
    declared_mode: str = "ECO",
    mem_avail_pct: float = 50.0,
    zpool: str = "all pools are healthy",
    services: dict | None = None,
    collected_at: str = "2026-12-27T17:15:00+01:00",
    uptime_sec: int = 300,
) -> dict:
    return {
        "system": "truenas",
        "schema_version": 2,
        "collected_at": collected_at,
        "reachable": reachable,
        "declared_mode": declared_mode,
        "epoch_id": boot_id if reachable else None,
        "sections": {
            "core": {
                "ok": reachable,
                "ms": 200,
                "error": None if reachable else "ssh timeout",
                "data": {
                    "boot_id": boot_id,
                    "uptime_sec": uptime_sec,
                    "uptime_human": f"up {uptime_sec}s",
                    "reset_reasons": {"0": r0, "-1": None, "-2": None, "-3": None},
                    "prev_boot_shutdown": prev_boot_shutdown or {},
                    "kernel_hw_errors": [],
                    "zpool_status_x": zpool,
                    "services": services or {"middlewared": "active", "smbd": "active", "nfs-server": "active", "docker": "active"},
                    "edac_ce": 0,
                    "edac_ue": 0,
                    "edac_dimm_errors": [],
                    "ups": {"ups.status": "OL", "battery.charge": "100"},
                    "sensors": {"cpu_tctl_c": 45.0, "vcore_v": 0.9, "nvme_max_c": 38.0},
                    "mem_avail_pct": mem_avail_pct,
                    "mem_avail_gib": 20.0,
                    "reachability": {"lan_ping": reachable, "lan_ssh_port": reachable, "oob_ping": reachable, "oob_ssh_port": reachable},
                    "ssh_ok": reachable,
                    "ssh_error": None if reachable else "ssh timeout",
                },
            },
            "backup_tasks": {
                "ok": True,
                "ms": 100,
                "error": None,
                "data": {"tasks": tasks or [], "failed_jobs_24h": []},
            },
            "docker_containers": {
                "ok": docker_ok,
                "ms": 0,
                "error": None if docker_ok else "docker failed",
                "data": {"docker_ok": docker_ok, "items": containers or []},
            },
            "os_health": {
                "ok": True,
                "ms": 10,
                "error": None,
                "data": {
                    "systemd_failed": systemd_failed or [],
                    "services": {"truenas_s3": "active", "nut_server": "active"},
                    "root_fs_used_pct": root_fs_used_pct,
                    "journal_err_35m": {"ok": True, "counts_by_unit": {}, "samples": []},
                },
            },
        },
        "probe_hashes": {"truenas_diag_root_probe": probe_sha} if probe_sha is not None else {},
    }


class TestRulesEngineV2B2(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp(prefix="hermes-b2-test-"))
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
            env = os.environ.copy()
            env["HERMES_HOME"] = str(state_dir.parent)
            proc = subprocess.run(
                [sys.executable, str(TICK_SCRIPT), "--state-dir", str(state_dir), "--fixture", str(fx), "--now", now_iso],
                capture_output=True, text=True, env=env, check=False,
            )
            self.assertEqual(proc.returncode, 0, proc.stderr)
            outs.append(proc.stdout)
        final_state = json.loads((state_dir / "state.json").read_text(encoding="utf-8"))
        return outs, final_state, state_dir

    def test_expected_root_probe_sha256_matches_repo(self) -> None:
        actual = hashlib.sha256(WRAPPER_LOCAL.read_bytes()).hexdigest()
        self.assertEqual(rules_mod.EXPECTED_ROOT_PROBE_SHA256, actual)

    def test_unclean_reboot_real_case_2026_12_27(self) -> None:
        pbs = {
            "prev_boot_id": "5f1cf9296b7a4702860f7d4e3b436a65",
            "prev_boot_last_ts": "2026-12-27T17:00:14+01:00",
            "curr_boot_start_ts": "2026-12-27T17:09:37+01:00",
            "prev_boot_clean_shutdown": False,
            "prev_boot_shutdown_evidence": None,
            "estimated_downtime_sec": 563,
        }
        fx = make_v2_env(
            boot_id="d6050501-9a52-40cd-a663-29d3a7c02dd3",
            r0=None,
            prev_boot_shutdown=pbs,
            collected_at="2026-12-27T17:15:00+01:00",
        )
        outs, st, _ = self._run_ticks(
            [(fx, "2026-12-27T17:15:00+01:00"), (fx, "2026-12-27T17:45:00+01:00")],
            {"last_boot_id": "5f1cf929-6b7a-4702-860f-7d4e3b436a65"},
        )
        self.assertEqual([bool(o.strip()) for o in outs], [True, False])
        self.assertIn("[CRITICAL]", outs[0])
        self.assertNotIn("[WARN]", outs[0])
        self.assertIn("563s", outs[0])
        self.assertIn("9m23s", outs[0])
        self.assertIn("unclean_reboot:d6050501-9a52-40cd-a663-29d3a7c02dd3", st["sent_anomaly_keys"])

    def test_unclean_reboot_counter_fixtures_true_and_none(self) -> None:
        for idx, clean_flag in enumerate((True, None)):
            fx = make_v2_env(
                boot_id=f"boot-clean-{idx}",
                r0=None,
                prev_boot_shutdown={"prev_boot_clean_shutdown": clean_flag},
            )
            sub_tmp = self.tmp / f"cf_{idx}"
            sub_tmp.mkdir()
            (sub_tmp / "state.json").write_text(json.dumps({"last_boot_id": "boot-prev"}), encoding="utf-8")
            fxp = sub_tmp / "fx.json"
            fxp.write_text(json.dumps(fx), encoding="utf-8")
            env = os.environ.copy()
            env["HERMES_HOME"] = str(sub_tmp.parent)
            proc = subprocess.run(
                [sys.executable, str(TICK_SCRIPT), "--state-dir", str(sub_tmp), "--fixture", str(fxp), "--now", "2026-12-27T18:00:00+01:00"],
                capture_output=True, text=True, env=env, check=False,
            )
            self.assertEqual(proc.returncode, 0, proc.stderr)
            self.assertIn("[WARN]", proc.stdout)
            self.assertNotIn("unclean_reboot", proc.stdout)

    def test_hard_reset_nonzero_r0_not_sync_flood(self) -> None:
        fx = make_v2_env(
            boot_id="boot-wd",
            r0="[0x00020000]: watchdog",
            prev_boot_shutdown={"prev_boot_clean_shutdown": False, "estimated_downtime_sec": 45},
        )
        outs, st, _ = self._run_ticks([(fx, "2026-12-27T18:00:00+01:00")], {"last_boot_id": "boot-prev"})
        self.assertIn("[CRITICAL]", outs[0])
        self.assertIn("unclean_reboot:boot-wd", st["sent_anomaly_keys"])

    def test_backup_tasks_and_digest_unclean_reset(self) -> None:
        tasks = [
            {"kind": "replication", "id": 2, "name": "zroot", "enabled": False, "state": "ERROR", "error": "disabled"},
            {"kind": "cloudsync", "id": 1, "name": "gdrive", "enabled": True, "state": "FAILED", "error": "quota"},
        ]
        fx_bad = make_v2_env(boot_id="boot-aaa", tasks=tasks, collected_at="2026-12-28T07:09:00+01:00")
        fx_ok = make_v2_env(boot_id="boot-aaa", tasks=[tasks[0]], collected_at="2026-12-28T07:39:00+01:00")
        outs, st, sdir = self._run_ticks(
            [
                (fx_bad, "2026-12-28T07:09:00+01:00"),
                (fx_ok, "2026-12-28T07:39:00+01:00"),
                (fx_bad, "2026-12-28T08:09:00+01:00"),
            ],
            {"last_boot_id": "boot-aaa"},
        )
        self.assertEqual([bool(o.strip()) for o in outs], [True, False, True])
        self.assertIn("Backup task cloudsync #1", outs[0])
        self.assertNotIn("replication", outs[0])

        # Verify digest lists enabled FAILED backup AND resets days_clean on unclean_reboot
        rec_unclean = make_v2_env(
            boot_id="boot-uc",
            r0=None,
            prev_boot_shutdown={"prev_boot_clean_shutdown": False},
            tasks=tasks,
            collected_at="2026-12-29T07:00:00+01:00",
        )
        rec_unclean["anomalies"] = [{"key": "unclean_reboot:boot-uc", "severity": "CRITICAL", "msg": "blocco"}]
        d_dir = self.tmp / "dig"
        d_dir.mkdir()
        (d_dir / "history-2026-12.jsonl").write_text(json.dumps(rec_unclean) + "\n", encoding="utf-8")
        env = os.environ.copy()
        env["HERMES_HOME"] = str(d_dir.parent)
        proc = subprocess.run(
            [sys.executable, str(DIGEST_SCRIPT), "--state-dir", str(d_dir), "--no-email", "--now", "2026-12-29T08:00:00+01:00"],
            capture_output=True, text=True, env=env, check=False,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn("Giorno 0/7", proc.stdout)
        self.assertIn("Unclean: 1", proc.stdout)
        self.assertIn("cloudsync#1", proc.stdout)
        self.assertNotIn("replication#2", proc.stdout)

    def test_docker_matrix_oneshot_restart_loop_and_id_change(self) -> None:
        base_c = [
            {"name": "oneshot", "id": "111111111111", "state": "exited", "health": None, "restart_count": 0, "restart_policy": "no", "oom_killed": False, "exit_code": 0},
            {"name": "healthy-no-hc", "id": "222222222222", "state": "running", "health": None, "restart_count": 0, "restart_policy": "unless-stopped", "oom_killed": False, "exit_code": 0},
        ]
        c_oom = base_c + [
            {"name": "app", "id": "aaaaaaaaaaaa", "state": "running", "health": "unhealthy", "restart_count": 0, "restart_policy": "unless-stopped", "oom_killed": True, "exit_code": 137},
        ]
        c_loop = base_c + [
            {"name": "app", "id": "aaaaaaaaaaaa", "state": "running", "health": "healthy", "restart_count": 4, "restart_policy": "unless-stopped", "oom_killed": False, "exit_code": 0},
        ]
        c_recreated = base_c + [
            {"name": "app", "id": "bbbbbbbbbbbb", "state": "running", "health": "healthy", "restart_count": 10, "restart_policy": "unless-stopped", "oom_killed": False, "exit_code": 0},
        ]
        steps = [
            (make_v2_env(containers=c_oom, collected_at="2026-12-27T18:00:00+01:00"), "2026-12-27T18:00:00+01:00"),
            (make_v2_env(containers=c_loop, collected_at="2026-12-27T18:30:00+01:00"), "2026-12-27T18:30:00+01:00"),
            (make_v2_env(containers=c_recreated, collected_at="2026-12-27T19:00:00+01:00"), "2026-12-27T19:00:00+01:00"),
        ]
        outs, _, _ = self._run_ticks(steps, {"last_boot_id": "boot-aaa"})
        # Tick 1: grouped 1 message with OOM + unhealthy
        self.assertIn("2 anomalia/e", outs[0])
        self.assertIn("OOMKilled=true", outs[0])
        self.assertIn("unhealthy", outs[0])
        self.assertNotIn("oneshot", outs[0])
        self.assertNotIn("healthy-no-hc", outs[0])
        # Tick 2: restart delta 0->4 in 30m triggers restart_loop
        self.assertIn("restart-loop", outs[1])
        # Tick 3: new container id resets baseline -> silent
        self.assertEqual(outs[2].strip(), "")

    def test_systemd_failed_probe_hash_and_root_fs(self) -> None:
        fx = make_v2_env(systemd_failed=["foo.service"], probe_sha="badbadbad", root_fs_used_pct=90)
        outs, st, _ = self._run_ticks([(fx, "2026-12-27T18:00:00+01:00")], {"last_boot_id": "boot-aaa"})
        self.assertIn("foo.service", outs[0])
        self.assertIn("truenas-diag-root-probe", outs[0])
        self.assertIn("fs_root:boot-aaa", st["warn_streaks"])

    def test_warn_streaks_freeze_and_signature_rate_limit(self) -> None:
        warn_fx = make_v2_env(mem_avail_pct=5.0)
        down_fx = make_v2_env(reachable=False, declared_mode="ECO")
        off_fx = make_v2_env(reachable=False, declared_mode="OFF")
        ok_fx = make_v2_env(mem_avail_pct=50.0)
        steps = [
            (warn_fx, "2026-12-27T10:00:00+01:00"),  # streak 1 -> no warn3
            (warn_fx, "2026-12-27T10:30:00+01:00"),  # streak 2 -> no warn3
            (down_fx, "2026-12-27T11:00:00+01:00"),  # frozen at 2
            (off_fx, "2026-12-27T11:30:00+01:00"),   # frozen at 2
            (warn_fx, "2026-12-27T12:00:00+01:00"),  # streak 3 -> enters signature!
            (ok_fx, "2026-12-27T12:30:00+01:00"),    # cleared
        ]
        _, st, sdir = self._run_ticks(steps, {"last_boot_id": "boot-aaa"})
        self.assertEqual(st["warn_streaks"], {})
        sig_text = (sdir / "signature.txt").read_text(encoding="utf-8").strip()
        self.assertEqual(sig_text, "epoch=boot-aaa|down=0|crit=none|warn3=none")

        # Rate-limit: 6 distinct signature changes in 1h -> capped at 4 updates
        rl_dir = self.tmp / "rl"
        rl_dir.mkdir()
        init = {"last_boot_id": "b0"}
        (rl_dir / "state.json").write_text(json.dumps(init), encoding="utf-8")
        changes = 0
        prev_sig = None
        for i in range(6):
            fx = make_v2_env(boot_id=f"b{i+1}")
            fxp = self.tmp / f"rl_{i}.json"
            fxp.write_text(json.dumps(fx), encoding="utf-8")
            env = os.environ.copy()
            env["HERMES_HOME"] = str(rl_dir.parent)
            subprocess.run(
                [sys.executable, str(TICK_SCRIPT), "--state-dir", str(rl_dir), "--fixture", str(fxp), "--now", f"2026-12-27T13:{i*5:02d}:00+01:00"],
                capture_output=True, text=True, env=env, check=True,
            )
            cur = (rl_dir / "signature.txt").read_text(encoding="utf-8").strip()
            if cur != prev_sig:
                changes += 1
                prev_sig = cur
        self.assertEqual(changes, 4)

    def test_hourly_backup_first_error_is_warn_then_escalates_on_persistence(self) -> None:
        rep_err = [{"kind": "replication", "id": 3, "name": "stripe-backup", "enabled": True, "state": "ERROR", "last_run_ts": "2026-12-29T02:00:00+01:00", "error": "snapshot mismatch"}]
        rep_ok = [{"kind": "replication", "id": 3, "name": "stripe-backup", "enabled": True, "state": "FINISHED", "last_run_ts": "2026-12-29T03:00:00+01:00", "error": None}]
        steps = [
            (make_v2_env(tasks=rep_err, collected_at="2026-12-29T02:09:00+01:00"), "2026-12-29T02:09:00+01:00"),
            (make_v2_env(tasks=rep_err, collected_at="2026-12-29T02:39:00+01:00"), "2026-12-29T02:39:00+01:00"),
            (make_v2_env(tasks=rep_ok, collected_at="2026-12-29T03:09:00+01:00"), "2026-12-29T03:09:00+01:00"),
        ]
        outs, st, sdir = self._run_ticks(steps, {"last_boot_id": "boot-aaa"})
        # Tick 1: WARN only (no immediate Telegram alert)
        self.assertEqual(outs[0].strip(), "")
        # Tick 2: persistent (>=2 ticks) -> CRITICAL immediate alert
        self.assertIn("[CRITICAL]", outs[1])
        self.assertIn("persistente (2 tick)", outs[1])
        self.assertIn("Backup task replication #3", outs[1])
        # Tick 3: recovered -> silent, consecutive_ticks reset to 0, 24h history retained
        self.assertEqual(outs[2].strip(), "")
        self.assertEqual(st["backup_error_state"]["backup:replication:3"]["consecutive_ticks"], 0)
        self.assertEqual(len(st["backup_error_state"]["backup:replication:3"]["error_events_24h"]), 1)
        # Verify tick 1 WARN was persisted in history
        hist_lines = (sdir / "history-2026-12.jsonl").read_text(encoding="utf-8").splitlines()
        rec0 = json.loads(hist_lines[0])
        self.assertEqual(rec0["anomalies"][0]["severity"], "WARN")
        self.assertEqual(rec0["anomalies"][0]["key"], "backup:replication:3")

    def test_hourly_backup_flapping_24h_escalates_critical(self) -> None:
        rep_err1 = [{"kind": "replication", "id": 3, "name": "stripe-backup", "enabled": True, "state": "ERROR", "last_run_ts": "2026-12-29T02:00:00+01:00", "error": "err1"}]
        rep_ok = [{"kind": "replication", "id": 3, "name": "stripe-backup", "enabled": True, "state": "FINISHED", "last_run_ts": "2026-12-29T03:00:00+01:00", "error": None}]
        rep_err2 = [{"kind": "replication", "id": 3, "name": "stripe-backup", "enabled": True, "state": "ERROR", "last_run_ts": "2026-12-29T04:00:00+01:00", "error": "err2"}]
        steps = [
            (make_v2_env(tasks=rep_err1, collected_at="2026-12-29T02:09:00+01:00"), "2026-12-29T02:09:00+01:00"),
            (make_v2_env(tasks=rep_ok, collected_at="2026-12-29T03:09:00+01:00"), "2026-12-29T03:09:00+01:00"),
            (make_v2_env(tasks=rep_err2, collected_at="2026-12-29T04:09:00+01:00"), "2026-12-29T04:09:00+01:00"),
        ]
        outs, st, _ = self._run_ticks(steps, {"last_boot_id": "boot-aaa"})
        self.assertEqual(outs[0].strip(), "")
        self.assertEqual(outs[1].strip(), "")
        # Tick 3: 2nd distinct episode within 24h -> CRITICAL immediately despite consecutive_ticks == 1
        self.assertIn("[CRITICAL]", outs[2])
        self.assertIn("flapping (2 episodi/24h)", outs[2])
        self.assertIn("backup:replication:3", st["sent_anomaly_keys"])

    def test_non_hourly_backup_first_error_is_immediate_critical(self) -> None:
        rsync_err = [{"kind": "rsync", "id": 1, "name": "hermes-pull", "enabled": True, "state": "FAILED", "error": "ssh fail"}]
        outs, _, _ = self._run_ticks(
            [(make_v2_env(tasks=rsync_err, collected_at="2026-12-29T05:09:00+01:00"), "2026-12-29T05:09:00+01:00")],
            {"last_boot_id": "boot-aaa"},
        )
        self.assertIn("[CRITICAL]", outs[0])
        self.assertIn("Backup task rsync #1", outs[0])


if __name__ == "__main__":
    unittest.main(verbosity=2)
