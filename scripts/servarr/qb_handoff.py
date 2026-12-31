#!/usr/bin/env python3
"""Move never-started torrents from TrueNAS servarr-qbittorrent to qb-fw (VM 101).

Strictly refuses torrents that have downloaded/uploaded any byte, have progress > 0,
or are in active/missing/error states. Uses qb_fw_drain.py helpers (stdlib only).

Once a torrent completes on qb-fw, qb-fw-drain.timer drains it back to TrueNAS.

Examples (run on VM 101 with /opt/qb-fw/drain.env loaded):
  # Preview all never-started candidates
  python3 /opt/qb-fw/handoff.py --list

  # Dry-run moving up to 3 never-started video-filebot torrents
  python3 /opt/qb-fw/handoff.py --category video-filebot --limit 3 --dry-run

  # Move only torrents tagged 'to-fw' in TrueNAS WebUI (strips 'to-fw' on qb-fw)
  python3 /opt/qb-fw/handoff.py --tag to-fw

  # Move specific hashes
  python3 /opt/qb-fw/handoff.py --hashes abc123,def456
"""

from __future__ import annotations

import argparse
import logging
import os
from pathlib import Path
import shutil
import sys
import time

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

try:
    import qb_fw_drain as qd
except ImportError:
    import drain as qd  # deployed on VM 101 as /opt/qb-fw/drain.py

ALLOWED_NEVER_STARTED_STATES = frozenset(
    {"queuedDL", "stoppedDL", "stalledDL", "metaDL", "forcedMetaDL"}
)
MIN_FREE_BYTES_GUARD = 50 * 1024**3  # keep >= 50 GiB safety margin on /srv/qb-fw
METADATA_SAFETY_BUFFER = 20 * 1024**3  # extra headroom for known-size torrents


def is_never_started(t: dict) -> tuple[bool, str]:
    """Return (eligible, reason_if_rejected)."""
    state = str(t.get("state", ""))
    if state not in ALLOWED_NEVER_STARTED_STATES:
        return False, f"state={state!r} not in allowed never-started states"
    progress = float(t.get("progress", 1.0))
    if progress != 0.0:
        return False, f"progress={progress}"
    for field in ("downloaded", "completed", "uploaded", "dlspeed", "upspeed"):
        val = int(t.get(field, 1))
        if val != 0:
            return False, f"{field}={val}"
    return True, ""


def has_metadata(t: dict) -> bool:
    hm = t.get("has_metadata")
    if hm is not None:
        return bool(hm)
    return int(t.get("size", 0)) > 0


def format_size(num_bytes: int) -> str:
    if num_bytes <= 0:
        return "magnet(size=?)"
    gb = num_bytes / (1024**3)
    if gb >= 1.0:
        return f"{gb:.1f} GiB"
    return f"{num_bytes / (1024**2):.1f} MiB"


def add_magnet(
    client: qd.QbitClient,
    magnet_uri: str,
    category: str,
    tags: list[str],
    content_layout: str,
    container_downloads: str,
    stopped: bool,
) -> str:
    client.ensure_login()
    form = {
        "urls": magnet_uri,
        "stopped": "true" if stopped else "false",
        "contentLayout": content_layout,
    }
    if tags:
        form["tags"] = ",".join(tags)
    if category:
        form["category"] = category
        form["autoTMM"] = "true"
    else:
        form["autoTMM"] = "false"
        form["savepath"] = container_downloads
    return client._post_form("/api/v2/torrents/add", form).strip()


def add_torrent_file(
    client: qd.QbitClient,
    filename: str,
    torrent_bytes: bytes,
    category: str,
    tags: list[str],
    content_layout: str,
    container_downloads: str,
    stopped: bool,
) -> str:
    client.ensure_login()
    fields = [
        ("stopped", "true" if stopped else "false"),
        ("skip_checking", "false"),
        ("useDownloadPath", "false"),
        ("contentLayout", content_layout),
    ]
    if tags:
        fields.append(("tags", ",".join(tags)))
    if category:
        fields.append(("category", category))
        fields.append(("autoTMM", "true"))
    else:
        fields.append(("autoTMM", "false"))
        fields.append(("savepath", container_downloads))
    body, content_type = qd.encode_multipart(
        fields,
        [("torrents", filename, "application/x-bittorrent", torrent_bytes)],
    )
    return str(
        client._request(
            "POST",
            "/api/v2/torrents/add",
            data=body,
            headers={"Content-Type": content_type},
        )
    ).strip()


def verify_add_response(res: str, h: str, target_name: str) -> None:
    if res in {"Ok.", ""}:
        return
    import json

    try:
        payload = json.loads(res)
        if (
            isinstance(payload, dict)
            and int(payload.get("success_count", 0)) >= 1
            and int(payload.get("failure_count", 0)) == 0
        ):
            return
    except json.JSONDecodeError:
        pass
    raise RuntimeError(f"[{target_name}] torrents/add failed for {h}: {res!r}")


def wait_present(client: qd.QbitClient, h: str, timeout: int = 20) -> dict:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        info = client.torrent_by_hash(h)
        if info is not None:
            return info
        time.sleep(0.5)
    raise RuntimeError(f"[{client.name}] hash {h} did not appear after add")


def move_one(
    cfg: dict,
    tn: qd.QbitClient,
    qbfw: qd.QbitClient,
    t: dict,
    strip_tag: str | None,
    start_stopped: bool,
    dry_run: bool,
) -> bool:
    h = t["hash"].lower()
    name = t.get("name", h)
    category = (t.get("category") or "").strip()
    tags = [x for x in qd.parse_tags(t.get("tags")) if x != strip_tag]
    meta_ready = has_metadata(t)
    size_bytes = int(t.get("size", 0))
    mode = "torrent" if meta_ready else "magnet"
    content_layout = "Subfolder" if (t.get("root_path") or "").strip() else "Subfolder"

    # If already present on qb-fw, do not duplicate blindly
    if qbfw.torrent_by_hash(h) is not None:
        logging.warning("SKIP %s (%s): already present on qb-fw", name, h[:8])
        return False

    ok, reason = is_never_started(t)
    if not ok:
        logging.warning("SKIP %s (%s): %s", name, h[:8], reason)
        return False

    if dry_run:
        logging.info(
            "[DRY_RUN] WOULD MOVE [%s] %s (%s) cat=%r size=%s tags=%s",
            mode,
            name,
            h[:8],
            category,
            format_size(size_bytes),
            tags,
        )
        return True

    # Pause source briefly so it cannot start downloading while being exported/added
    was_stopped = str(t.get("state", "")) == "stoppedDL"
    if not was_stopped:
        tn.stop(h)
        time.sleep(0.5)

    # Re-verify never-started after stopping
    fresh = tn.torrent_by_hash(h)
    if fresh is None:
        logging.warning("SKIP %s (%s): vanished from TrueNAS", name, h[:8])
        return False
    ok, reason = is_never_started(fresh)
    if not ok:
        logging.warning(
            "ABORT %s (%s): started before handoff (%s); resuming on TrueNAS",
            name,
            h[:8],
            reason,
        )
        if not was_stopped:
            tn.start(h)
        return False

    if meta_ready:
        root_path = (fresh.get("root_path") or "").strip()
        content_layout = "Subfolder" if root_path else "NoSubfolder"
        torrent_bytes = tn.export_torrent(h)
        src_files = tn.files(h)
        prio_zero_ids = [
            str(f["index"]) for f in src_files if int(f.get("priority", 1)) == 0
        ]
        # Add stopped first if excluded files need filePrio before downloading starts
        add_stopped = start_stopped or bool(prio_zero_ids)
        res = add_torrent_file(
            qbfw,
            f"{h}.torrent",
            torrent_bytes,
            category,
            tags,
            content_layout,
            cfg["container_downloads"],
            stopped=add_stopped,
        )
        verify_add_response(res, h, "qb-fw")
        wait_present(qbfw, h, timeout=20)
        if prio_zero_ids:
            qd.wait_for_resume_data(qbfw, h, timeout=30)
            qd.wait_for_files(qbfw, h, timeout=30)
            qbfw.set_file_prio(h, prio_zero_ids, 0)
            time.sleep(0.5)
        if not start_stopped and add_stopped:
            qbfw.start(h)
    else:
        magnet_uri = (fresh.get("magnet_uri") or "").strip()
        if not magnet_uri.startswith("magnet:"):
            if not was_stopped:
                tn.start(h)
            raise RuntimeError(f"Missing magnet_uri for metadata-less torrent {h}")
        res = add_magnet(
            qbfw,
            magnet_uri,
            category,
            tags,
            content_layout,
            cfg["container_downloads"],
            stopped=start_stopped,
        )
        verify_add_response(res, h, "qb-fw")
        wait_present(qbfw, h, timeout=20)

    # Final race-safety check on TrueNAS before deleting reference
    final_tn = tn.torrent_by_hash(h)
    if final_tn is not None:
        ok, reason = is_never_started(final_tn)
        if not ok:
            logging.error(
                "RACE ABORT %s (%s): TrueNAS changed (%s). Rolling back qb-fw copy.",
                name,
                h[:8],
                reason,
            )
            qbfw.stop(h)
            qbfw.delete(h, delete_files=True)
            if not was_stopped:
                tn.start(h)
            return False
        tn.delete(h, delete_files=False)

    logging.info(
        "MOVED [%s] %s (%s) cat=%r size=%s -> qb-fw (removed ref on TrueNAS)",
        mode,
        name,
        h[:8],
        category,
        format_size(size_bytes),
    )
    return True


def parse_args() -> argparse.Namespace:
    p = argparse.ArgumentParser(
        description=(
            "Sposta torrent mai partiti (0%%, zero byte scaricati/caricati) "
            "da TrueNAS servarr-qbittorrent verso qb-fw (VM 101)."
        ),
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=(
            "Esempi:\n"
            "  handoff.py --list\n"
            "  handoff.py --category video-filebot --limit 3 --dry-run\n"
            "  handoff.py --tag to-fw\n"
            "  handoff.py --hashes a25c4234,5a4b7b62\n"
        ),
    )
    p.add_argument(
        "--list",
        action="store_true",
        help="Elenca i torrent mai partiti su TrueNAS ed esce (sola lettura).",
    )
    p.add_argument(
        "--list-json",
        action="store_true",
        help="Come --list, ma in JSON con spazio libero su qb-fw (usato da ./go).",
    )
    p.add_argument(
        "--category",
        help="Only match torrents in this exact category (e.g. video-filebot).",
    )
    p.add_argument(
        "--tag",
        help="Only match torrents carrying this tag (tag is stripped on qb-fw).",
    )
    p.add_argument(
        "--hashes",
        help="Comma-separated exact torrent hashes (full 40-char or unique prefix).",
    )
    p.add_argument(
        "--limit",
        type=int,
        help="Maximum number of torrents to move (FIFO by added_on).",
    )
    p.add_argument(
        "--all",
        action="store_true",
        help="Allow moving all matching never-started torrents without --tag/--hashes/--limit.",
    )
    p.add_argument(
        "--queued-only",
        action="store_true",
        help="Restrict strictly to state=queuedDL (exclude stalledDL/metaDL/stoppedDL).",
    )
    p.add_argument(
        "--stopped",
        action="store_true",
        help="Add moved torrents in stopped state on qb-fw.",
    )
    p.add_argument(
        "--allow-low-space",
        action="store_true",
        help="Bypass the 50 GiB free-space guard on LOCAL_MEDIA_DOWNLOADS.",
    )
    p.add_argument(
        "--dry-run",
        action="store_true",
        help="Preview actions without modifying either qBittorrent instance.",
    )
    return p.parse_args()


def main() -> int:
    logging.basicConfig(
        level=os.environ.get("LOG_LEVEL", "INFO").upper(),
        format="%(asctime)s %(levelname)s %(message)s",
    )
    args = parse_args()
    cfg = qd.load_config()
    if not cfg["tn_pass"] or not cfg["qbfw_pass"]:
        logging.error("QBT_TN_PASS and QBFW_PASS are required (load /opt/qb-fw/drain.env)")
        return 1

    # Explicit selector guard when actually moving
    if not (args.list or args.list_json) and not (args.tag or args.hashes or args.limit or args.all):
        logging.error(
            "Refusing to run without a selector. Pass --list, --tag, --hashes, --limit, or --all."
        )
        return 2

    tn = qd.QbitClient(
        cfg["tn_url"],
        cfg["tn_user"],
        cfg["tn_pass"],
        timeout=cfg["http_timeout"],
        verify_tls=cfg["tn_verify_tls"],
        name="truenas",
    )
    qbfw = qd.QbitClient(
        cfg["qbfw_url"],
        cfg["qbfw_user"],
        cfg["qbfw_pass"],
        timeout=min(cfg["http_timeout"], 10),
        verify_tls=True,
        name="qb-fw",
    )

    all_rows = tn.torrents_info()
    hash_filters = (
        [x.strip().lower() for x in args.hashes.split(",") if x.strip()]
        if args.hashes
        else []
    )

    candidates: list[dict] = []
    rejected_explicit: list[tuple[str, str]] = []

    for t in all_rows:
        h = t["hash"].lower()
        cat = (t.get("category") or "").strip()
        tags = qd.parse_tags(t.get("tags"))

        if args.category is not None and cat != args.category:
            continue
        if args.tag and args.tag not in tags:
            continue
        if hash_filters and not any(h == f or h.startswith(f) for f in hash_filters):
            continue

        ok, reason = is_never_started(t)
        if ok and args.queued_only and str(t.get("state", "")) != "queuedDL":
            ok, reason = False, f"state={t.get('state')!r} (--queued-only)"

        if not ok:
            if args.tag or hash_filters:
                rejected_explicit.append((f"{t.get('name', h)} ({h[:8]})", reason))
            continue
        candidates.append(t)

    # FIFO order (oldest queued first)
    candidates.sort(key=lambda x: (int(x.get("added_on", 0)), x.get("name", "")))
    if args.limit is not None:
        candidates = candidates[: max(0, args.limit)]

    for label, reason in rejected_explicit:
        logging.warning("REJECTED (not never-started): %s -> %s", label, reason)

    if args.list_json:
        import json

        local_dir = Path(cfg["local_downloads"])
        free_bytes = shutil.disk_usage(local_dir).free if local_dir.exists() else None
        payload = {
            "free_bytes": free_bytes,
            "candidates": [
                {
                    "hash": t["hash"].lower(),
                    "short": t["hash"].lower()[:8],
                    "name": t.get("name", ""),
                    "state": t.get("state", ""),
                    "size": int(t.get("size", 0)),
                    "has_metadata": has_metadata(t),
                    "category": (t.get("category") or "").strip(),
                    "tags": qd.parse_tags(t.get("tags")),
                    "added_on": int(t.get("added_on", 0)),
                }
                for t in candidates
            ],
        }
        print(json.dumps(payload))
        return 0

    if args.list:
        print(f"Found {len(candidates)} never-started torrent(s) on TrueNAS:")
        for t in candidates:
            mode = "torrent" if has_metadata(t) else "magnet"
            print(
                f"  - [{mode:7s}] {t['hash'][:8]}  {t.get('state',''):9s}  "
                f"{format_size(int(t.get('size',0))):>14s}  cat={t.get('category','')!r:16s}  "
                f"{t.get('name','')}"
            )
        return 0

    if not candidates:
        logging.info("No matching never-started torrents to move.")
        return 0

    # Disk space guard on local /srv/qb-fw
    local_dir = Path(cfg["local_downloads"])
    if local_dir.exists() and not args.allow_low_space:
        free_bytes = shutil.disk_usage(local_dir).free
        known_sum = sum(int(t.get("size", 0)) for t in candidates if has_metadata(t))
        if free_bytes < MIN_FREE_BYTES_GUARD:
            logging.error(
                "Disk guard: %s has %.1f GiB free (< 50 GiB). Use --allow-low-space to override.",
                local_dir,
                free_bytes / 1024**3,
            )
            return 1
        if known_sum > max(0, free_bytes - METADATA_SAFETY_BUFFER):
            logging.error(
                "Disk guard: known candidate size %.1f GiB exceeds safe space (%.1f GiB free). "
                "Use --limit or --allow-low-space.",
                known_sum / 1024**3,
                free_bytes / 1024**3,
            )
            return 1
        if any(not has_metadata(t) for t in candidates):
            logging.warning(
                "Note: %d magnet candidate(s) have unknown size (%.1f GiB currently free on %s).",
                sum(1 for t in candidates if not has_metadata(t)),
                free_bytes / 1024**3,
                local_dir,
            )

    moved = 0
    errors = 0
    for t in candidates:
        try:
            if move_one(
                cfg,
                tn,
                qbfw,
                t,
                strip_tag=args.tag,
                start_stopped=args.stopped,
                dry_run=args.dry_run,
            ):
                moved += 1
        except Exception as exc:
            logging.exception("Failed moving %s (%s): %s", t.get("name"), t["hash"][:8], exc)
            errors += 1

    logging.info("Done: moved=%d skipped=%d errors=%d (dry_run=%s)", moved, len(candidates) - moved - errors, errors, args.dry_run)
    return 1 if errors else 0


if __name__ == "__main__":
    sys.exit(main())
