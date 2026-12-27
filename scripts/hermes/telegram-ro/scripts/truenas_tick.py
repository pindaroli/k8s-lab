#!/usr/bin/env python3
"""Flat cron entrypoint for TrueNAS deterministic tick (`scripts/truenas_tick.py`).

Uses `HERMES_HOME/diag/truenas/` for state/history and `HERMES_HOME/diag/.diag.lock`
as the shared profile lock. Empty stdout = silent (no Telegram message).
"""

from __future__ import annotations

import argparse
import os
from pathlib import Path

from common import engine
from truenas import rules

HERMES_HOME = Path(os.environ.get("HERMES_HOME") or Path(__file__).resolve().parent.parent)


def main() -> int:
    default_state_dir = HERMES_HOME / "diag" / "truenas"
    default_lock_file = HERMES_HOME / "diag" / ".diag.lock"

    ap = argparse.ArgumentParser()
    ap.add_argument("--state-dir", default=None)
    ap.add_argument("--lock-file", default=None)
    ap.add_argument("--fixture", default=None, help="JSON file to bypass REST call")
    ap.add_argument("--now", default=None, help="Override ISO timestamp (for tests)")
    ap.add_argument("--force-exception", action="store_true", help="Raise unhandled exception (for tests)")
    args = ap.parse_args()

    if args.state_dir is not None:
        state_dir = Path(args.state_dir)
        lock_path = Path(args.lock_file) if args.lock_file else (state_dir / ".diag.lock")
    else:
        state_dir = default_state_dir
        lock_path = Path(args.lock_file) if args.lock_file else default_lock_file

    rc, messages = engine.run_tick(
        rules,
        state_dir=state_dir,
        lock_path=lock_path,
        env_path=HERMES_HOME / ".env",
        fixture_path=args.fixture,
        now_iso=args.now,
        force_exception=args.force_exception,
    )
    if messages:
        print("\n\n".join(messages))
    return rc


if __name__ == "__main__":
    raise SystemExit(main())
