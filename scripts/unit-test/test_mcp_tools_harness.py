#!/usr/bin/env python3
"""Unit tests for the homelab-executor catalog, validator, and command builder."""

from __future__ import annotations

import copy
import sys
import tempfile
import unittest
from pathlib import Path

import yaml

REPO_ROOT = Path(__file__).resolve().parents[2]
SERVER_DIR = REPO_ROOT / "docker" / "homelab-executor" / "server"
VALIDATOR_DIR = REPO_ROOT / "scripts" / "mcp"
for _d in (SERVER_DIR, VALIDATOR_DIR):
    if str(_d) not in sys.path:
        sys.path.insert(0, str(_d))

from catalog import (  # noqa: E402
    CatalogValidationError,
    build_tool_command,
    load_raw_catalog,
    load_tools_catalog,
)
from validate_mcp_tools import validate_catalog  # noqa: E402

REAL_CATALOG = REPO_ROOT / "scripts" / "mcp_tools.yaml"
REAL_SCHEMA = REPO_ROOT / "schemas" / "mcp-tools.schema.json"


def _write_temp_catalog(tmpdir: Path, tools: list[dict]) -> Path:
    catalog_path = tmpdir / "mcp_tools.yaml"
    payload = {
        "version": "2.0",
        "server": {"name": "test-mcp", "description": "test"},
        "tools": tools,
    }
    catalog_path.write_text(yaml.safe_dump(payload), encoding="utf-8")
    return catalog_path


def _base_tool(name: str = "sample_tool", **overrides) -> dict:
    tool = {
        "name": name,
        "description": "Sample tool",
        "type": "python",
        "path": "sample.py",
        "profiles": ["mac_local"],
        "read_only": True,
        "async_capable": False,
        "executionType": "direct",
        "timeout_seconds": 30,
        "parameters": {"type": "object", "properties": {}, "required": []},
    }
    tool.update(overrides)
    return tool


class TestRealCatalog(unittest.TestCase):
    def test_real_catalog_passes_validation(self) -> None:
        errors = validate_catalog(REAL_CATALOG, REAL_SCHEMA, REPO_ROOT)
        self.assertEqual(errors, [], f"Unexpected validation errors: {errors}")

    def test_real_catalog_has_22_tools(self) -> None:
        data = load_raw_catalog(REAL_CATALOG)
        self.assertEqual(len(data["tools"]), 22)

    def test_ro_profile_exposes_only_expected_tools(self) -> None:
        tools = load_tools_catalog(REAL_CATALOG, "ro")
        self.assertEqual([t["name"] for t in tools], ["truenas_sync_flood_diag", "collect_h24_metrics"])

    def test_mac_local_profile_rejected_in_container_loader(self) -> None:
        with self.assertRaises(CatalogValidationError):
            load_tools_catalog(REAL_CATALOG, "mac_local")

    def test_pve3_removed_from_enums(self) -> None:
        data = load_raw_catalog(REAL_CATALOG)
        by_name = {t["name"]: t for t in data["tools"]}
        self.assertNotIn("pve3", by_name["wake_on_lan_node"]["parameters"]["properties"]["node"]["enum"])
        self.assertNotIn(
            "pve3",
            by_name["audit_proxmox_smart_disks"]["parameters"]["properties"]["target_node"]["enum"],
        )

    def test_check_docker_updates_cli_mapping(self) -> None:
        data = load_raw_catalog(REAL_CATALOG)
        tool = next(t for t in data["tools"] if t["name"] == "check_docker_updates")
        cmd = build_tool_command(tool, {"target": "mcp-host"}, REPO_ROOT)
        self.assertEqual(
            cmd,
            ["/bin/bash", str(REPO_ROOT / "scripts/docker/check_docker_updates.sh"), "--target", "mcp-host"],
        )


class TestCatalogGuardrails(unittest.TestCase):
    def test_future_ops_profile_filters_correctly(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "a.py").write_text("", encoding="utf-8")
            (root / "b.py").write_text("", encoding="utf-8")
            cat = _write_temp_catalog(
                root,
                [
                    _base_tool("ro_sensor", path="a.py", profiles=["ro", "mac_local"], read_only=True),
                    _base_tool("ops_action", path="b.py", profiles=["ops", "mac_local"], read_only=False),
                ],
            )
            self.assertEqual(validate_catalog(cat, REAL_SCHEMA, root), [])
            self.assertEqual([t["name"] for t in load_tools_catalog(cat, "ro")], ["ro_sensor"])
            self.assertEqual([t["name"] for t in load_tools_catalog(cat, "ops")], ["ops_action"])

    def test_ro_with_read_only_false_fails_closed(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "sample.py").write_text("", encoding="utf-8")
            cat = _write_temp_catalog(
                root,
                [_base_tool("unsafe_ro", profiles=["ro"], read_only=False)],
            )
            with self.assertRaises(CatalogValidationError):
                load_tools_catalog(cat, "ro")
            errors = validate_catalog(cat, REAL_SCHEMA, root)
            self.assertTrue(any("read_only" in e for e in errors), errors)

    def test_missing_profiles_fails_fast(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "sample.py").write_text("", encoding="utf-8")
            t = _base_tool("no_profiles")
            del t["profiles"]
            cat = _write_temp_catalog(root, [t])
            with self.assertRaises(CatalogValidationError):
                load_tools_catalog(cat, "ro")
            self.assertTrue(validate_catalog(cat, REAL_SCHEMA, root))

    def test_legacy_http_surface_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "sample.py").write_text("", encoding="utf-8")
            t = _base_tool("legacy_tool", http_surface=True)
            cat = _write_temp_catalog(root, [t])
            with self.assertRaises(CatalogValidationError):
                load_tools_catalog(cat, "ro")
            errors = validate_catalog(cat, REAL_SCHEMA, root)
            self.assertTrue(any("http_surface" in e for e in errors), errors)

    def test_forbidden_self_update_tool_in_container_profile(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "sample.py").write_text("", encoding="utf-8")
            cat = _write_temp_catalog(
                root,
                [_base_tool("update_homelab_executor", profiles=["ops"], read_only=False)],
            )
            with self.assertRaises(CatalogValidationError):
                load_tools_catalog(cat, "ops")
            errors = validate_catalog(cat, REAL_SCHEMA, root)
            self.assertTrue(any("update_homelab_executor" in e for e in errors), errors)

    def test_missing_path_and_unmapped_param_and_duplicate_name(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "ok.sh").write_text("", encoding="utf-8")
            cat = _write_temp_catalog(
                root,
                [
                    _base_tool("dup_tool", path="missing.py"),
                    _base_tool(
                        "dup_tool",
                        type="python",
                        path="ok.sh",
                        parameters={
                            "type": "object",
                            "properties": {"target": {"type": "string"}},
                            "required": [],
                        },
                    ),
                ],
            )
            errors = validate_catalog(cat, REAL_SCHEMA, root)
            joined = "\n".join(errors)
            self.assertIn("Duplicate tool name", joined)
            self.assertIn("does not exist", joined)
            self.assertIn("does not end with '.py'", joined)
            self.assertIn("without cli_mapping/ansible_mapping binding", joined)


class TestBuildToolCommand(unittest.TestCase):
    def test_cli_mapping_positional_option_and_boolean_flag(self) -> None:
        tool = _base_tool(
            "wake",
            path="scripts/network/wake_node.py",
            cli_mapping={
                "args": [
                    {"flag": "{{ node }}", "type": "positional"},
                    {"flag": "--mode", "bind": "mode", "type": "option"},
                    {"flag": "--dry-run", "bind": "dry_run", "type": "boolean_flag"},
                ]
            },
        )
        cmd = build_tool_command(
            tool,
            {"node": "pve1", "mode": "fast", "dry_run": True},
            Path("/repo"),
        )
        self.assertEqual(
            cmd,
            ["python3", "/repo/scripts/network/wake_node.py", "pve1", "--mode", "fast", "--dry-run"],
        )

    def test_ansible_mapping_limit(self) -> None:
        tool = _base_tool(
            "smart",
            type="ansible",
            path="ansible/playbooks/infrastructure/proxmox_smart_audit.yml",
            ansible_mapping={"limit": "{{ target_node }}"},
        )
        self.assertEqual(
            build_tool_command(tool, {"target_node": "pve1"}, Path("/repo")),
            [
                "ansible-playbook",
                "/repo/ansible/playbooks/infrastructure/proxmox_smart_audit.yml",
                "-l",
                "pve1",
            ],
        )
        self.assertEqual(
            build_tool_command(tool, {"target_node": "all"}, Path("/repo")),
            [
                "ansible-playbook",
                "/repo/ansible/playbooks/infrastructure/proxmox_smart_audit.yml",
            ],
        )

    def test_dry_run_default_fallback(self) -> None:
        tool = copy.deepcopy(_base_tool("sync_tool", path="scripts/sync.py"))
        self.assertEqual(
            build_tool_command(tool, {"dry_run": True}, Path("/repo")),
            ["python3", "/repo/scripts/sync.py", "--dry-run"],
        )


class TestGoMenusValidation(unittest.TestCase):
    def test_valid_go_menus_ignored_by_ro_profile_loader(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "ro_tool.py").write_text("", encoding="utf-8")
            script = root / "scripts" / "demo.sh"
            script.parent.mkdir(parents=True)
            script.write_text("#!/usr/bin/env bash\n", encoding="utf-8")
            script.chmod(0o755)
            cat = root / "mcp_tools.yaml"
            payload = {
                "version": "2.0",
                "server": {"name": "test-mcp", "description": "test"},
                "tools": [_base_tool("ro_sensor", path="ro_tool.py", profiles=["ro"], read_only=True)],
                "go_menus": {
                    "scripts/demo.sh": {
                        "title": "Demo",
                        "items": [
                            {"label": "Status", "args": ["status"]},
                            {
                                "label": "Adv",
                                "submenu": {
                                    "title": "Adv",
                                    "items": [
                                        {
                                            "label": "Force",
                                            "args": ["--force"],
                                            "confirm_before_run": "Sicuro?",
                                        }
                                    ],
                                },
                            },
                        ],
                    }
                },
            }
            cat.write_text(yaml.safe_dump(payload), encoding="utf-8")
            self.assertEqual(validate_catalog(cat, REAL_SCHEMA, root), [])
            self.assertEqual([t["name"] for t in load_tools_catalog(cat, "ro")], ["ro_sensor"])

    def test_invalid_go_menus_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "ok.py").write_text("", encoding="utf-8")
            non_exec = root / "scripts" / "nonexec.sh"
            non_exec.parent.mkdir(parents=True)
            non_exec.write_text("#!/usr/bin/env bash\n", encoding="utf-8")
            non_exec.chmod(0o644)
            cat = root / "mcp_tools.yaml"
            payload = {
                "version": "2.0",
                "server": {"name": "test-mcp", "description": "test"},
                "tools": [_base_tool("ro_sensor", path="ok.py", profiles=["ro"], read_only=True)],
                "go_menus": {
                    "scripts/missing.sh": {
                        "title": "Missing",
                        "items": [
                            {
                                "label": "Both",
                                "args": ["a"],
                                "submenu": {"title": "Sub", "items": [{"label": "X", "args": []}]},
                            }
                        ],
                    },
                    "scripts/nonexec.sh": {
                        "title": "NonExec",
                        "items": [{"label": "Run", "args": []}],
                    },
                },
            }
            cat.write_text(yaml.safe_dump(payload), encoding="utf-8")
            errors = validate_catalog(cat, REAL_SCHEMA, root)
            joined = "\n".join(errors)
            self.assertIn("does not exist", joined)
            self.assertIn("not executable", joined)
            self.assertIn("cannot define both 'submenu' and 'args'", joined)


if __name__ == "__main__":
    unittest.main()
