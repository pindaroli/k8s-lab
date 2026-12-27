#!/usr/bin/env python3
"""Unit tests for Piano B3: history_mcp, notes_mcp, path confinement & skill size caps."""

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
SCRIPTS_DIR = DIST_ROOT / "scripts"
sys.path.insert(0, str(SCRIPTS_DIR))

import history_mcp  # noqa: E402
import notes_mcp  # noqa: E402


class TestMcpAndSkillsB3(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp(prefix="hermes-b3-test-"))
        self.addCleanup(lambda: shutil.rmtree(self.tmp, ignore_errors=True))
        self.home = self.tmp / "profile"
        (self.home / "diag" / "truenas").mkdir(parents=True)
        (self.home / "skills" / "lab-topology").mkdir(parents=True)
        (self.home / "skills" / "truenas-diag").mkdir(parents=True)
        shutil.copy2(DIST_ROOT / "skills" / "lab-topology" / "SKILL.md", self.home / "skills" / "lab-topology" / "SKILL.md")
        shutil.copy2(DIST_ROOT / "skills" / "truenas-diag" / "SKILL.md", self.home / "skills" / "truenas-diag" / "SKILL.md")
        # Secret outside profile
        self.secret_file = self.tmp / "outside-secret.txt"
        self.secret_file.write_text("TOP_SECRET", encoding="utf-8")
        # Symlink escape attempt
        os.symlink(str(self.secret_file), str(self.home / "diag" / "truenas" / "field-notes.jsonl"))
        self._old_home = os.environ.get("HERMES_HOME")
        os.environ["HERMES_HOME"] = str(self.home)

    def tearDown(self) -> None:
        if self._old_home is None:
            os.environ.pop("HERMES_HOME", None)
        else:
            os.environ["HERMES_HOME"] = self._old_home

    def test_traversal_and_symlink_blocked(self) -> None:
        for bad in ("../.env", "../../", "/proc/self/environ", "truenas/../default"):
            with self.assertRaises(ValueError):
                history_mcp.tool_get_window_stats(bad, 24)
            with self.assertRaises(ValueError):
                notes_mcp.add_field_note(bad, "hello", "observation")
        # Symlink field-notes.jsonl points outside diag/truenas -> blocked!
        with self.assertRaises(ValueError):
            history_mcp.tool_get_field_notes("truenas", 30)
        with self.assertRaises(ValueError):
            notes_mcp.add_field_note("truenas", "hello", "observation")

    def test_history_caps_and_playbooks(self) -> None:
        with self.assertRaises(ValueError):
            history_mcp.tool_get_window_stats("truenas", 0)
        with self.assertRaises(ValueError):
            history_mcp.tool_get_window_stats("truenas", 99999)
        with self.assertRaises(ValueError):
            history_mcp.tool_get_boot_timeline("truenas", 999)

        pb_tn = history_mcp.tool_get_playbook("truenas")
        self.assertTrue(pb_tn["found"])
        self.assertIn("sync flood", pb_tn["content"].lower())

        pb_topo = history_mcp.tool_get_playbook("lab-topology")
        self.assertTrue(pb_topo["found"])
        self.assertIn("opnsense", pb_topo["content"].lower())

        # Large output capped <= 32 KB
        big_msg = "x" * 240
        rec = {
            "system": "truenas",
            "schema_version": 2,
            "collected_at": "2026-12-27T20:00:00+00:00",
            "reachable": True,
            "declared_mode": "ECO",
            "epoch_id": "boot-1",
            "sections": {"core": {"ok": True, "ms": 1, "error": None, "data": {}}},
            "probe_hashes": {},
            "anomalies": [{"key": f"k{i}", "severity": "WARN", "msg": big_msg} for i in range(200)],
        }
        # Override now reference by setting timestamp close to now
        import datetime as dt
        rec["collected_at"] = dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")
        (self.home / "diag" / "truenas" / "history-2026-12.jsonl").write_text(json.dumps(rec) + "\n", encoding="utf-8")
        res = history_mcp.tool_get_recent_anomalies("truenas", 24)
        self.assertLessEqual(len(json.dumps(res, ensure_ascii=False).encode("utf-8")), history_mcp.MAX_RESPONSE_BYTES)

    def test_notes_validation_redaction_and_rate_limit(self) -> None:
        # Remove symlink created in setUp for normal notes testing
        (self.home / "diag" / "truenas" / "field-notes.jsonl").unlink()

        with self.assertRaises(ValueError):
            notes_mcp.add_field_note("truenas", "note", "invalid_cat")
        with self.assertRaises(ValueError):
            notes_mcp.add_field_note("nonexistent", "note", "observation")
        with self.assertRaises(ValueError):
            notes_mcp.add_field_note("truenas", "a" * 1001, "observation")

        res = notes_mcp.add_field_note("truenas", "Changed BIOS; PASSWORD=supersecret ok", "bios")
        self.assertTrue(res["ok"])
        self.assertNotIn("supersecret", res["entry"]["text"])
        self.assertIn("[REDACTED]", res["entry"]["text"])

        # Add 19 more notes to reach daily limit of 20
        for i in range(19):
            notes_mcp.add_field_note("truenas", f"note {i}", "observation")
        with self.assertRaises(ValueError):
            notes_mcp.add_field_note("truenas", "note 21", "observation")

        read_back = history_mcp.tool_get_field_notes("truenas", 7)
        self.assertEqual(len(read_back["notes"]), 20)

    def test_skill_size_caps(self) -> None:
        tn_size = (DIST_ROOT / "skills" / "truenas-diag" / "SKILL.md").stat().st_size
        topo_size = (DIST_ROOT / "skills" / "lab-topology" / "SKILL.md").stat().st_size
        self.assertLessEqual(tn_size, 6 * 1024, f"truenas-diag too large: {tn_size}")
        self.assertLessEqual(tn_size + topo_size, 30 * 1024, f"skills total too large: {tn_size + topo_size}")

    def test_stdio_protocol_smoke(self) -> None:
        (self.home / "diag" / "truenas" / "field-notes.jsonl").unlink()
        env = os.environ.copy()
        env["HERMES_HOME"] = str(self.home)
        for script in (SCRIPTS_DIR / "history_mcp.py", SCRIPTS_DIR / "notes_mcp.py"):
            inp = "\n".join([
                json.dumps({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}}),
                json.dumps({"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}}),
            ]) + "\n"
            proc = subprocess.run([sys.executable, str(script)], input=inp, capture_output=True, text=True, env=env, check=False)
            self.assertEqual(proc.returncode, 0, proc.stderr)
            lines = [json.loads(l) for l in proc.stdout.splitlines() if l.strip()]
            self.assertEqual(len(lines), 2)
            self.assertIn("tools", lines[1]["result"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
