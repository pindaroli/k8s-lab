#!/usr/bin/env python3
"""Unit tests for scripts/utils/menu.py (gum mocks, fallback, declarative menus)."""

from __future__ import annotations

import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

SCRIPTS_DIR = Path(__file__).resolve().parents[1]
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

from utils import menu  # noqa: E402


def _completed(rc: int = 0, stdout: str = "") -> subprocess.CompletedProcess[str]:
    return subprocess.CompletedProcess(args=["gum"], returncode=rc, stdout=stdout, stderr="")


class TestMenuPrimitivesGum(unittest.TestCase):
    def test_choose_returns_selected_index(self) -> None:
        with mock.patch.object(menu, "_find_bin", return_value="/opt/homebrew/bin/gum"):
            with mock.patch.object(menu.subprocess, "run", return_value=_completed(0, "Beta\n")) as mrun:
                idx = menu.choose("Pick one", ["Alpha", "Beta", "Gamma"])
        self.assertEqual(idx, 1)
        cmd = mrun.call_args.args[0]
        self.assertEqual(cmd[1], "choose")

    def test_choose_searchable_uses_filter(self) -> None:
        with mock.patch.object(menu, "_find_bin", return_value="/opt/homebrew/bin/gum"):
            with mock.patch.object(menu.subprocess, "run", return_value=_completed(0, "Gamma\n")) as mrun:
                idx = menu.choose("Search", ["Alpha", "Beta", "Gamma"], searchable=True)
        self.assertEqual(idx, 2)
        cmd = mrun.call_args.args[0]
        self.assertEqual(cmd[1], "filter")

    def test_choose_esc_raises_back_to_menu(self) -> None:
        with mock.patch.object(menu, "_find_bin", return_value="/opt/homebrew/bin/gum"):
            with mock.patch.object(menu.subprocess, "run", return_value=_completed(130, "")):
                with self.assertRaises(menu.BackToMenu):
                    menu.choose("Pick one", ["Alpha"])

    def test_choose_multi_returns_indices(self) -> None:
        with mock.patch.object(menu, "_find_bin", return_value="/opt/homebrew/bin/gum"):
            with mock.patch.object(
                menu.subprocess, "run", return_value=_completed(0, "Alpha\nGamma\n")
            ) as mrun:
                indices = menu.choose_multi("Pick many", ["Alpha", "Beta", "Gamma"])
        self.assertEqual(indices, [0, 2])
        self.assertIn("--no-limit", mrun.call_args.args[0])

    def test_ask_with_default_and_esc(self) -> None:
        with mock.patch.object(menu, "_find_bin", return_value="/opt/homebrew/bin/gum"):
            with mock.patch.object(menu.subprocess, "run", return_value=_completed(0, "abc\n")) as mrun:
                self.assertEqual(menu.ask("Label", default="def"), "abc")
                self.assertIn("--value", mrun.call_args.args[0])
            with mock.patch.object(menu.subprocess, "run", return_value=_completed(130, "")):
                with self.assertRaises(menu.BackToMenu):
                    menu.ask("Label")

    def test_confirm_default_false_and_esc(self) -> None:
        with mock.patch.object(menu, "_find_bin", return_value="/opt/homebrew/bin/gum"):
            with mock.patch.object(menu.subprocess, "run", return_value=_completed(0)) as mrun:
                self.assertTrue(menu.confirm("Procedere?", default=False))
                self.assertNotIn("--default", mrun.call_args.args[0])
            with mock.patch.object(menu.subprocess, "run", return_value=_completed(1)):
                self.assertFalse(menu.confirm("Procedere?", default=False))
            with mock.patch.object(menu.subprocess, "run", return_value=_completed(130)):
                with self.assertRaises(menu.BackToMenu):
                    menu.confirm("Procedere?", default=False)


class TestFallbackWithoutGum(unittest.TestCase):
    def test_fallback_choose_and_back(self) -> None:
        with mock.patch.object(menu, "_find_bin", return_value=None):
            with mock.patch.object(menu, "ask", side_effect=["2"]):
                self.assertEqual(menu.choose("Menu", ["A", "B"]), 1)
            with mock.patch.object(menu, "ask", side_effect=["0"]):
                with self.assertRaises(menu.BackToMenu):
                    menu.choose("Menu", ["A", "B"])

    def test_fallback_confirm_default_safe(self) -> None:
        with mock.patch.object(menu, "_find_bin", return_value=None):
            with mock.patch.object(menu, "_fallback_ask", return_value=""):
                self.assertFalse(menu.confirm("Sicuro?", default=False))
                self.assertTrue(menu.confirm("Sicuro?", default=True))
            with mock.patch.object(menu, "_fallback_ask", return_value="s"):
                self.assertTrue(menu.confirm("Sicuro?", default=False))

    def test_load_go_menus_with_yaml(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "mcp_tools.yaml"
            p.write_text(
                'go_menus:\n  "scripts/foo.sh":\n    title: "Foo"\n    items:\n      - label: "Run"\n        args: ["--ok"]\n',
                encoding="utf-8",
            )
            loaded = menu.load_go_menus(p)
        self.assertIn("scripts/foo.sh", loaded)
        self.assertEqual(loaded["scripts/foo.sh"]["title"], "Foo")


class TestDeclarativeMenu(unittest.TestCase):
    def setUp(self) -> None:
        self.menu_def = {
            "title": "Root",
            "items": [
                {"label": "Status", "args": ["status"]},
                {
                    "label": "Advanced",
                    "submenu": {
                        "title": "Adv",
                        "items": [
                            {
                                "label": "Force down",
                                "args": ["down", "--force"],
                                "confirm_before_run": "Confermi?",
                            },
                            {
                                "label": "Custom",
                                "args": ["{{ target }}"],
                                "prompts": [
                                    {
                                        "name": "target",
                                        "type": "choice",
                                        "prompt": "Nodo?",
                                        "choices": ["pve1", "pve2"],
                                    },
                                    {
                                        "name": "count",
                                        "type": "int",
                                        "prompt": "Quanti?",
                                        "default": "3",
                                        "flag": "--count",
                                    },
                                    {
                                        "name": "note",
                                        "type": "text",
                                        "prompt": "Nota?",
                                        "flag": "--note",
                                        "optional": True,
                                    },
                                    {
                                        "name": "dry",
                                        "type": "confirm",
                                        "prompt": "Dry run?",
                                        "default": False,
                                        "flag": "--dry-run",
                                    },
                                ],
                            },
                        ],
                    },
                },
            ],
        }

    def test_submenu_back_and_return_to_root(self) -> None:
        # Enter Advanced (1), press Esc in Adv (BackToMenu), then pick Status (0)
        with mock.patch.object(menu, "choose", side_effect=[1, menu.BackToMenu(), 0]):
            self.assertEqual(menu.run_declarative_menu(self.menu_def), ["status"])

    def test_esc_at_root_raises_back_to_menu(self) -> None:
        with mock.patch.object(menu, "choose", side_effect=[menu.BackToMenu()]):
            with self.assertRaises(menu.BackToMenu):
                menu.run_declarative_menu(self.menu_def)

    def test_confirm_before_run_cancel_stays_in_submenu(self) -> None:
        # Enter Adv (1), pick Force down (0), cancel confirm (False), pick Force down (0), confirm (True)
        with mock.patch.object(menu, "choose", side_effect=[1, 0, 0]):
            with mock.patch.object(menu, "confirm", side_effect=[False, True]) as mconf:
                args = menu.run_declarative_menu(self.menu_def)
        self.assertEqual(args, ["down", "--force"])
        self.assertEqual(mconf.call_args.kwargs.get("default"), False)

    def test_prompts_all_types_and_optional_omission(self) -> None:
        # Enter Adv (1), pick Custom (1), choose pve2 (1), int invalid then "5", optional note "", dry True
        with mock.patch.object(menu, "choose", side_effect=[1, 1, 1]):
            with mock.patch.object(menu, "ask", side_effect=["nope", "5", ""]):
                with mock.patch.object(menu, "confirm", return_value=True):
                    args = menu.run_declarative_menu(self.menu_def)
        self.assertEqual(args, ["pve2", "--count", "5", "--dry-run"])


if __name__ == "__main__":
    unittest.main()
