"""Shared I/O primitives for Hermes External Monitor modules (I3, I6).

- Single profile-level flock (`diag/.diag.lock`): exclusive for ticks, shared for readers/backup
- Tolerant JSONL monthly history reader/writer with 12-month retention
- Atomic `state.json` persistence (`tmp` + `os.replace`)
"""

from __future__ import annotations

from contextlib import contextmanager
import datetime as dt
import fcntl
import json
import os
from pathlib import Path
import time
from typing import Any, Iterator

DEFAULT_RETENTION_MONTHS = 12


def load_dotenv(env_path: Path) -> None:
    if not env_path.is_file():
        return
    for raw in env_path.read_text(encoding="utf-8", errors="replace").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        k = k.strip()
        if k and k not in os.environ:
            os.environ[k] = v.strip()


@contextmanager
def diag_lock(lock_path: Path, exclusive: bool = True, timeout: float = 30.0) -> Iterator[None]:
    """Acquire an advisory flock on the shared profile lock file."""
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(str(lock_path), os.O_CREAT | os.O_RDWR, 0o644)
    flags = fcntl.LOCK_EX if exclusive else fcntl.LOCK_SH
    deadline = time.monotonic() + timeout
    try:
        while True:
            try:
                fcntl.flock(fd, flags | fcntl.LOCK_NB)
                break
            except BlockingIOError:
                if time.monotonic() >= deadline:
                    raise TimeoutError(f"Timeout acquiring flock ({'EX' if exclusive else 'SH'}) on {lock_path}")
                time.sleep(0.1)
        yield
    finally:
        try:
            fcntl.flock(fd, fcntl.LOCK_UN)
        finally:
            os.close(fd)


def load_state(state_path: Path) -> dict[str, Any]:
    if state_path.is_file():
        try:
            data = json.loads(state_path.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                return data
        except Exception:
            pass
    return {}


def save_state_atomic(state_path: Path, state: dict[str, Any]) -> None:
    state_path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = state_path.with_suffix(".json.tmp")
    tmp_path.write_text(json.dumps(state, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    os.replace(tmp_path, state_path)


def append_history(state_dir: Path, record: dict[str, Any], now: dt.datetime) -> Path:
    state_dir.mkdir(parents=True, exist_ok=True)
    hist_path = state_dir / f"history-{now.strftime('%Y-%m')}.jsonl"
    with hist_path.open("a", encoding="utf-8") as f:
        f.write(json.dumps(record, ensure_ascii=False, separators=(",", ":")) + "\n")
    return hist_path


def load_all_history(state_dir: Path, fixture_history: str | None = None) -> list[dict[str, Any]]:
    """Read monthly JSONL files tolerantly (ignoring blank or truncated lines)."""
    files = [Path(fixture_history)] if fixture_history else sorted(state_dir.glob("history-*.jsonl"))
    out: list[dict[str, Any]] = []
    for p in files:
        if not p.is_file():
            continue
        for line in p.read_text(encoding="utf-8", errors="replace").splitlines():
            line = line.strip()
            if not line:
                continue
            try:
                obj = json.loads(line)
                if isinstance(obj, dict):
                    out.append(obj)
            except Exception:
                continue
    out.sort(key=lambda r: r.get("timestamp") or r.get("collected_at") or "")
    return out


def prune_old_history(state_dir: Path, now: dt.datetime, retention_months: int = DEFAULT_RETENTION_MONTHS) -> None:
    if not state_dir.is_dir():
        return
    cur_ym = now.year * 12 + (now.month - 1)
    for p in state_dir.glob("history-????-??.jsonl"):
        stem = p.stem  # history-YYYY-MM
        try:
            parts = stem.split("-")
            y, m = int(parts[1]), int(parts[2])
            if cur_ym - (y * 12 + (m - 1)) >= retention_months:
                p.unlink(missing_ok=True)
        except Exception:
            continue
