#!/usr/bin/env python3
"""Flat cron entrypoint for TrueNAS daily 08:00 digest (`scripts/truenas_digest.py`).

Uses `HERMES_HOME/diag/truenas/` for state/history and `HERMES_HOME/diag/.diag.lock`
as the shared profile lock.
"""

from __future__ import annotations

import argparse
import os
from pathlib import Path

from truenas import digest

HERMES_HOME = Path(os.environ.get("HERMES_HOME") or Path(__file__).resolve().parent.parent)


def main() -> int:
    default_state_dir = HERMES_HOME / "diag" / "truenas"
    default_lock_file = HERMES_HOME / "diag" / ".diag.lock"

    ap = argparse.ArgumentParser()
    ap.add_argument("--state-dir", default=None)
    ap.add_argument("--lock-file", default=None)
    ap.add_argument("--fixture-history", default=None)
    ap.add_argument("--force", action="store_true")
    ap.add_argument("--no-email", action="store_true")
    ap.add_argument("--now", default=None, help="Override ISO timestamp (for tests)")
    args = ap.parse_args()

    if args.state_dir is not None:
        state_dir = Path(args.state_dir)
        lock_path = Path(args.lock_file) if args.lock_file else (state_dir / ".diag.lock")
    else:
        state_dir = default_state_dir
        lock_path = Path(args.lock_file) if args.lock_file else default_lock_file

    rc, tg_text, _, _ = digest.run_digest(
        state_dir=state_dir,
        lock_path=lock_path,
        env_path=HERMES_HOME / ".env",
        fixture_history=args.fixture_history,
        force=args.force,
        no_email=args.no_email,
        now_iso=args.now,
    )
    if tg_text:
        print(tg_text)
    return rc


if __name__ == "__main__":
    raise SystemExit(main())
