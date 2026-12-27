#!/usr/bin/env python3
"""Flat cron monitor_script entrypoint for cross-system `anomaly-analyst` (c0ffee000001).

Reads all `HERMES_HOME/diag/*/signature.txt` under shared flock and emits a
strictly deterministic, timestamp-free snapshot on stdout for Hermes cron/monitor.py.
Never emits raw logs.
"""

from __future__ import annotations

import os
from pathlib import Path
import re
import sys

SCRIPTS_DIR = Path(__file__).resolve().parent
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

from common import diag_io  # noqa: E402

SYSTEM_RE = re.compile(r"^[a-z0-9][a-z0-9_-]*$")


def get_hermes_home() -> Path:
    env_home = os.environ.get("HERMES_HOME", "").strip()
    if env_home:
        return Path(os.path.realpath(env_home))
    return Path(os.path.realpath(SCRIPTS_DIR.parent))


def build_snapshot(home: Path) -> str:
    diag_root = home / "diag"
    if not diag_root.is_dir():
        return "systems=none"
    lock_path = diag_root / ".diag.lock"
    lines: list[str] = []
    with diag_io.diag_lock(lock_path, exclusive=False):
        for entry in sorted(diag_root.iterdir(), key=lambda p: p.name):
            if not entry.is_dir() or entry.is_symlink() or not SYSTEM_RE.match(entry.name):
                continue
            sig_path = entry / "signature.txt"
            if not sig_path.is_file() or sig_path.is_symlink():
                continue
            sig = sig_path.read_text(encoding="utf-8", errors="replace").strip().splitlines()
            if sig:
                lines.append(f"{entry.name}:{sig[0].strip()}")
    return "\n".join(lines) if lines else "systems=none"


def main() -> int:
    print(build_snapshot(get_hermes_home()))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
