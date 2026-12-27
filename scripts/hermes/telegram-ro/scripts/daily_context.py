#!/usr/bin/env python3
"""Flat cron script entrypoint for cross-system `daily-analyst` (c0ffee000002).

Aggregates compact 24h/7d numeric metrics, enabled FAILED/ERROR backup tasks,
and recent field notes across all `HERMES_HOME/diag/*/` under shared flock.
Cap < 6000 chars. NEVER emits raw free text from journal_err_35m or prev_boot_tail
to prevent false-positive CronPromptInjectionBlocked DoS (RT4).
"""

from __future__ import annotations

import datetime as dt
import json
import os
from pathlib import Path
import re
import sys
from typing import Any

SCRIPTS_DIR = Path(__file__).resolve().parent
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

from common import diag_io, envelope  # noqa: E402

SYSTEM_RE = re.compile(r"^[a-z0-9][a-z0-9_-]*$")
MAX_OUTPUT_CHARS = 5800


def get_hermes_home() -> Path:
    env_home = os.environ.get("HERMES_HOME", "").strip()
    if env_home:
        return Path(os.path.realpath(env_home))
    return Path(os.path.realpath(SCRIPTS_DIR.parent))


def _parse_ts(env: dict[str, Any]) -> dt.datetime | None:
    raw = env.get("collected_at")
    if not isinstance(raw, str) or not raw:
        return None
    try:
        parsed = dt.datetime.fromisoformat(raw)
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=dt.timezone.utc)
        return parsed
    except Exception:
        return None


def _rng(vals: list[float], unit: str = "") -> str:
    if not vals:
        return "n/d"
    return f"{min(vals):.1f}-{max(vals):.1f}{unit}"


def _clean_short(text: str, max_len: int = 120) -> str:
    one_line = " ".join(str(text).split())
    return one_line[:max_len]


def build_context(home: Path, now: dt.datetime | None = None) -> str:
    ref_now = now or dt.datetime.now(dt.timezone.utc)
    cutoff_24h = ref_now - dt.timedelta(hours=24)
    cutoff_7d = ref_now - dt.timedelta(days=7)
    diag_root = home / "diag"
    if not diag_root.is_dir():
        return "Contesto giornaliero: nessun sistema in diag/."

    sections: list[str] = [f"Contesto metrico aggregato ({ref_now.strftime('%Y-%m-%d %H:%M UTC')}):"]
    lock_path = diag_root / ".diag.lock"
    with diag_io.diag_lock(lock_path, exclusive=False):
        for entry in sorted(diag_root.iterdir(), key=lambda p: p.name):
            if not entry.is_dir() or entry.is_symlink() or not SYSTEM_RE.match(entry.name):
                continue
            sys_name = entry.name
            raw_hist = diag_io.load_all_history(entry)
            envs = [envelope.normalize_record(r, default_system=sys_name) for r in raw_hist]
            envs_24 = [e for e in envs if (_parse_ts(e) or cutoff_7d - dt.timedelta(seconds=1)) >= cutoff_24h]
            envs_7d = [e for e in envs if (_parse_ts(e) or cutoff_7d - dt.timedelta(seconds=1)) >= cutoff_7d]

            boots_24, boots_7d = set(), set()
            tctl_24, nvme_24, vcore_24, mem_24 = [], [], [], []
            down_24 = off_24 = err_24 = 0
            anom_keys_24: dict[str, int] = {}

            for e in envs_7d:
                if e.get("reachable") and e.get("epoch_id"):
                    boots_7d.add(e["epoch_id"])
            for e in envs_24:
                f = envelope.to_flat_v1(e)
                if not f.get("ssh_ok"):
                    if f.get("expected_off"):
                        off_24 += 1
                    elif f.get("collector_error"):
                        err_24 += 1
                    else:
                        down_24 += 1
                else:
                    if e.get("epoch_id"):
                        boots_24.add(e["epoch_id"])
                    s = f.get("sensors") or {}
                    if s.get("cpu_tctl_c") is not None:
                        tctl_24.append(float(s["cpu_tctl_c"]))
                    if s.get("nvme_max_c") is not None:
                        nvme_24.append(float(s["nvme_max_c"]))
                    if s.get("vcore_v") is not None:
                        vcore_24.append(float(s["vcore_v"]))
                    if f.get("mem_avail_pct") is not None:
                        mem_24.append(float(f["mem_avail_pct"]))
                for a in f.get("anomalies") or []:
                    if isinstance(a, dict) and a.get("key"):
                        k = str(a["key"])[:64]
                        anom_keys_24[k] = anom_keys_24.get(k, 0) + 1

            lines = [
                f"\n[{sys_name}]",
                f"- 24h: run={len(envs_24)}, down={down_24}, off={off_24}, err={err_24}, boot={len(boots_24)} (7g: {len(boots_7d)})",
                f"- Sensori 24h: Tctl={_rng(tctl_24, 'C')}, NVMe={_rng(nvme_24, 'C')}, Vcore={_rng(vcore_24, 'V')}, MemAvail={_rng(mem_24, '%')}",
            ]
            if anom_keys_24:
                top_k = sorted(anom_keys_24.items(), key=lambda kv: (-kv[1], kv[0]))[:8]
                lines.append("- Chiavi anomalia 24h: " + ", ".join(f"{k}({v})" for k, v in top_k))
            else:
                lines.append("- Chiavi anomalia 24h: nessuna")

            # Enabled FAILED/ERROR backup tasks from latest envelope (Decision 1A)
            if envs:
                latest_bt = ((envs[-1].get("sections") or {}).get("backup_tasks") or {}).get("data") or {}
                failed_bt = [
                    f"{t.get('kind')}#{t.get('id')} {_clean_short(str(t.get('name') or ''), 40)} ({t.get('state')})"
                    for t in (latest_bt.get("tasks") or [])
                    if isinstance(t, dict) and t.get("enabled") and str(t.get("state") or "").upper() in ("FAILED", "ERROR")
                ]
                if failed_bt:
                    lines.append("- Backup abilitati FAILED/ERROR: " + "; ".join(failed_bt[:6]))
                else:
                    lines.append("- Backup abilitati FAILED/ERROR: 0")

            # Recent field notes (last 7 days, capped)
            notes_path = entry / "field-notes.jsonl"
            if notes_path.is_file() and not notes_path.is_symlink():
                recent_notes: list[str] = []
                for line in notes_path.read_text(encoding="utf-8", errors="replace").splitlines():
                    line = line.strip()
                    if not line:
                        continue
                    try:
                        obj = json.loads(line)
                    except Exception:
                        continue
                    ts_raw = str(obj.get("ts") or "")
                    try:
                        nts = dt.datetime.fromisoformat(ts_raw)
                        if nts.tzinfo is None:
                            nts = nts.replace(tzinfo=dt.timezone.utc)
                        if nts < cutoff_7d:
                            continue
                    except Exception:
                        pass
                    recent_notes.append(f"{ts_raw[:10]} [{obj.get('category')}] {_clean_short(obj.get('text', ''), 100)}")
                if recent_notes:
                    lines.append("- Note di campo 7g:")
                    for rn in recent_notes[-5:]:
                        lines.append(f"  * {rn}")
            sections.append("\n".join(lines))

    out = "\n".join(sections)
    return out[:MAX_OUTPUT_CHARS]


def main() -> int:
    print(build_context(get_hermes_home()))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
