#!/usr/bin/env python3
"""Idempotent declarative config initializer for qBittorrent (servarr-qbittorrent & qb-fw).

100% Python stdlib, zero external dependencies.
Uses a line-preserving Qt INI parser/writer (no configparser) so unmanaged keys,
escaped sequences (%23Session\\Interface, Cookies=@Invalid(), SmartEpisodeFilter,
Password_PBKDF2, Session\\SSL\\Port, MigrationVersion, etc.) remain untouched.
"""

from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import re
import sys
from typing import Dict, List, Mapping, Optional, Sequence, Tuple

SMTP_ENCRYPTION_BY_PORT: Dict[str, str] = {
    "465": "SMTPS",
    "587": "STARTTLS",
    "25": "None",
}

SENSITIVE_KEY_RE = re.compile(
    r"(password|pbkdf2|api_key|token|mailnotification\\(email|sender|username|password)|smtp_server)",
    re.IGNORECASE,
)

SECTION_RE = re.compile(r"^\[([^\]]+)\]$")
PRESERVED_ENGINE_FILES = frozenset({"__init__.py", "prowlarr.json"})
PRESERVED_ENGINE_DIRS = frozenset({"__pycache__"})


class ConfigBundleError(RuntimeError):
    """Raised when required bundle inputs or runtime secrets are missing/invalid."""


def is_sensitive_key(key: str) -> bool:
    return bool(SENSITIVE_KEY_RE.search(key))


def redact_value(key: str, value: str) -> str:
    return "<REDACTED>" if is_sensitive_key(key) else value


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def ensure_owner_and_mode(
    path: Path,
    mode: int,
    uid: int,
    gid: int,
    *,
    is_dir: bool = False,
) -> bool:
    """Apply mode/uid/gid only when different from current state. Returns True if changed."""
    st = os.stat(path)
    changed = False
    cur_mode = st.st_mode & 0o777
    if cur_mode != mode:
        os.chmod(path, mode)
        changed = True
    if os.geteuid() == 0 and (st.st_uid != uid or st.st_gid != gid):
        os.chown(path, uid, gid)
        changed = True
    elif not is_dir and os.geteuid() != 0 and (st.st_uid != uid or st.st_gid != gid):
        # Running unprivileged (e.g. unit tests): skip chown cleanly.
        pass
    return changed


def ensure_dir(path: Path, mode: int, uid: int, gid: int) -> bool:
    if path.exists():
        return ensure_owner_and_mode(path, mode, uid, gid, is_dir=True)
    path.mkdir(parents=True, exist_ok=True)
    ensure_owner_and_mode(path, mode, uid, gid, is_dir=True)
    return True


def atomic_write_bytes(
    target: Path,
    content: bytes,
    mode: int,
    uid: int,
    gid: int,
) -> bool:
    """Write atomically in target's directory only when content differs.

    If content already matches, only adjusts mode/ownership if drifted.
    Returns True if file content or metadata changed.
    """
    if target.exists():
        existing = target.read_bytes()
        if existing == content:
            return ensure_owner_and_mode(target, mode, uid, gid)

    tmp_path = target.parent / f".{target.name}.tmp.{os.getpid()}"
    fd = os.open(
        str(tmp_path),
        os.O_WRONLY | os.O_CREAT | os.O_TRUNC,
        mode,
    )
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(content)
            handle.flush()
            os.fsync(handle.fileno())
        os.chmod(tmp_path, mode)
        if os.geteuid() == 0:
            os.chown(tmp_path, uid, gid)
        os.replace(tmp_path, target)
    except Exception:
        if tmp_path.exists():
            try:
                tmp_path.unlink()
            except OSError:
                pass
        raise
    return True


def deep_merge_prefs(
    base: Mapping[str, Mapping[str, str]],
    override: Mapping[str, Mapping[str, str]],
) -> Dict[str, Dict[str, str]]:
    merged: Dict[str, Dict[str, str]] = {
        section: dict(entries) for section, entries in base.items()
    }
    for section, entries in override.items():
        merged.setdefault(section, {}).update(entries)
    return merged


def build_smtp_prefs(env: Mapping[str, str]) -> Dict[str, str]:
    required = ("SMTP_HOST", "SMTP_PORT", "SMTP_USER", "SMTP_PASS", "SMTP_FROM")
    missing = [name for name in required if not env.get(name, "").strip()]
    if missing:
        raise ConfigBundleError(
            f"Missing required SMTP environment variable(s): {', '.join(missing)}"
        )

    smtp_port = env["SMTP_PORT"].strip()
    encryption = SMTP_ENCRYPTION_BY_PORT.get(smtp_port)
    if encryption is None:
        allowed = ", ".join(sorted(SMTP_ENCRYPTION_BY_PORT.keys()))
        raise ConfigBundleError(
            f"Unsupported SMTP_PORT value '{smtp_port}' (expected one of: {allowed})"
        )

    smtp_host = env["SMTP_HOST"].strip()
    smtp_user = env["SMTP_USER"].strip()
    smtp_pass = env["SMTP_PASS"]
    smtp_from = env["SMTP_FROM"].strip()

    return {
        "MailNotification\\SMTPEncryptionType": encryption,
        "MailNotification\\email": smtp_user,
        "MailNotification\\enabled": "true",
        "MailNotification\\password": smtp_pass,
        "MailNotification\\req_auth": "true",
        "MailNotification\\sender": smtp_from,
        "MailNotification\\smtp_server": smtp_host,
        "MailNotification\\username": smtp_user,
    }


def subtract_deprecated_tags(raw_value: str, prefixes: Sequence[str]) -> Tuple[str, bool]:
    if not raw_value.strip() or not prefixes:
        return raw_value, False
    tags = [t.strip() for t in raw_value.split(",") if t.strip()]
    kept = [t for t in tags if not any(t.startswith(p) for p in prefixes)]
    if len(kept) == len(tags):
        return raw_value, False
    return ", ".join(kept), True


def _split_line_ending(line: str) -> Tuple[str, str]:
    if line.endswith("\r\n"):
        return line[:-2], "\r\n"
    if line.endswith("\n"):
        return line[:-1], "\n"
    return line, ""


def patch_qt_ini(
    text: str,
    desired_sections: Mapping[str, Mapping[str, str]],
    purge_key_prefixes: Optional[Mapping[str, Sequence[str]]] = None,
    deprecated_tag_prefixes: Optional[Sequence[str]] = None,
) -> Tuple[str, List[str]]:
    """Line-preserving Qt INI patcher.

    Returns (new_text, changed_key_labels). Unmanaged lines remain byte-for-byte identical.
    """
    purge_key_prefixes = purge_key_prefixes or {}
    deprecated_tag_prefixes = tuple(deprecated_tag_prefixes or ())

    raw_lines = text.splitlines(keepends=True)
    # Detect dominant line ending; default to LF.
    eol = "\n"
    for rl in raw_lines:
        if rl.endswith("\r\n"):
            eol = "\r\n"
            break

    # First pass: locate sections and check if WebUI\Password_PBKDF2 exists under [WebUI].
    has_webui_pbkdf2 = False
    cur_sec: Optional[str] = None
    for rl in raw_lines:
        body, _ = _split_line_ending(rl)
        m = SECTION_RE.match(body)
        if m:
            cur_sec = m.group(1)
            continue
        if cur_sec == "WebUI" and body.startswith("Password_PBKDF2="):
            has_webui_pbkdf2 = True

    # Group lines into preamble + ordered list of (section_name, list_of_lines)
    preamble: List[str] = []
    sections: List[Tuple[str, List[str]]] = []
    sec_index: Dict[str, int] = {}

    cur_idx: Optional[int] = None
    for rl in raw_lines:
        body, _ = _split_line_ending(rl)
        m = SECTION_RE.match(body)
        if m:
            name = m.group(1)
            if name in sec_index:
                cur_idx = sec_index[name]
                # Keep duplicate header out only when merging; preserve if unmanaged.
            else:
                sec_index[name] = len(sections)
                sections.append((name, [rl]))
                cur_idx = sec_index[name]
            continue
        if cur_idx is None:
            preamble.append(rl)
        else:
            sections[cur_idx][1].append(rl)

    changed_labels: List[str] = []

    def _insert_lines_before_trailing_blanks(lines: List[str], new_items: List[str]) -> None:
        if not new_items:
            return
        # Ensure the last non-blank line ends with a newline.
        insert_pos = len(lines)
        while insert_pos > 1 and _split_line_ending(lines[insert_pos - 1])[0] == "":
            insert_pos -= 1
        if insert_pos > 0 and not lines[insert_pos - 1].endswith(("\n", "\r\n")):
            lines[insert_pos - 1] = lines[insert_pos - 1] + eol
        lines[insert_pos:insert_pos] = new_items

    # Second pass: update/purge existing sections.
    for s_idx, (sec_name, sec_lines) in enumerate(sections):
        desired = desired_sections.get(sec_name, {})
        purge_prefixes = tuple(purge_key_prefixes.get(sec_name, ()))
        seen_keys: set[str] = set()
        new_sec_lines: List[str] = [sec_lines[0]]  # header line

        for rl in sec_lines[1:]:
            body, line_eol = _split_line_ending(rl)
            if "=" not in body or body.lstrip().startswith(("#", ";")):
                new_sec_lines.append(rl)
                continue

            key, cur_val = body.split("=", 1)

            # Check purge prefixes (e.g. stale WebUI\* under [Preferences]).
            if purge_prefixes and any(key.startswith(p) for p in purge_prefixes):
                # Safeguard: never drop Password_PBKDF2 from [Preferences] if absent in [WebUI].
                if sec_name == "Preferences" and key == "WebUI\\Password_PBKDF2" and not has_webui_pbkdf2:
                    new_sec_lines.append(rl)
                    continue
                changed_labels.append(f"PURGE [{sec_name}] {key}")
                continue

            # Set-subtraction for deprecated tags under [BitTorrent] Session\Tags.
            if sec_name == "BitTorrent" and key == "Session\\Tags" and deprecated_tag_prefixes:
                updated_tags, tags_changed = subtract_deprecated_tags(cur_val, deprecated_tag_prefixes)
                if tags_changed:
                    out_eol = line_eol if line_eol else eol
                    new_sec_lines.append(f"{key}={updated_tags}{out_eol}")
                    changed_labels.append(f"SET [{sec_name}] {key}")
                else:
                    new_sec_lines.append(rl)
                seen_keys.add(key)
                continue

            if key in desired:
                if key in seen_keys:
                    # Deduplicate managed key inside the same section.
                    changed_labels.append(f"DEDUP [{sec_name}] {key}")
                    continue
                seen_keys.add(key)
                target_val = desired[key]
                if cur_val != target_val:
                    out_eol = line_eol if line_eol else eol
                    new_sec_lines.append(f"{key}={target_val}{out_eol}")
                    changed_labels.append(f"SET [{sec_name}] {key}={redact_value(key, target_val)}")
                else:
                    new_sec_lines.append(rl)
            else:
                new_sec_lines.append(rl)

        missing_items: List[str] = []
        for key in sorted(desired.keys()):
            if key not in seen_keys:
                val = desired[key]
                missing_items.append(f"{key}={val}{eol}")
                changed_labels.append(f"ADD [{sec_name}] {key}={redact_value(key, val)}")
        _insert_lines_before_trailing_blanks(new_sec_lines, missing_items)

        sections[s_idx] = (sec_name, new_sec_lines)

    # Third pass: append brand-new sections that did not exist yet (sorted deterministically).
    for sec_name in sorted(desired_sections.keys()):
        if sec_name in sec_index:
            continue
        desired = desired_sections[sec_name]
        if not desired:
            continue
        block: List[str] = [f"[{sec_name}]{eol}"]
        for key in sorted(desired.keys()):
            val = desired[key]
            block.append(f"{key}={val}{eol}")
            changed_labels.append(f"ADD [{sec_name}] {key}={redact_value(key, val)}")
        if sections:
            # Ensure blank line before appended section.
            last_lines = sections[-1][1]
            if last_lines and _split_line_ending(last_lines[-1])[0] != "":
                if not last_lines[-1].endswith(("\n", "\r\n")):
                    last_lines[-1] = last_lines[-1] + eol
                last_lines.append(eol)
        elif preamble and _split_line_ending(preamble[-1])[0] != "":
            if not preamble[-1].endswith(("\n", "\r\n")):
                preamble[-1] = preamble[-1] + eol
            preamble.append(eol)
        sections.append((sec_name, block))
        sec_index[sec_name] = len(sections) - 1

    output_parts: List[str] = list(preamble)
    for _, sec_lines in sections:
        output_parts.extend(sec_lines)
    return "".join(output_parts), changed_labels


def sync_json_file(
    target: Path,
    desired_obj: object,
    mode: int,
    uid: int,
    gid: int,
    *,
    compact: bool = False,
) -> bool:
    """Write JSON only if parsed object differs from target file; else keep mtime untouched."""
    if target.exists():
        try:
            existing_obj = json.loads(target.read_text(encoding="utf-8"))
            if existing_obj == desired_obj:
                return ensure_owner_and_mode(target, mode, uid, gid)
        except (ValueError, OSError):
            pass

    if compact:
        payload = json.dumps(desired_obj, separators=(",", ":"), sort_keys=True) + "\n"
    else:
        payload = json.dumps(desired_obj, indent=4, sort_keys=True) + "\n"
    return atomic_write_bytes(target, payload.encode("utf-8"), mode, uid, gid)


def sync_engines(
    src_dir: Path,
    dst_dir: Path,
    uid: int,
    gid: int,
) -> Tuple[int, int]:
    """Strictly mirror bundle engines into dst_dir (SHA-256 check, zero-write if clean).

    Preserves __init__.py, prowlarr.json, and __pycache__.
    Returns (synced_count, removed_count).
    """
    ensure_dir(dst_dir, 0o755, uid, gid)

    managed: Dict[str, Path] = {}
    for entry in sorted(src_dir.iterdir()):
        if entry.is_file():
            managed[entry.name] = entry

    synced = 0
    for name, src_path in managed.items():
        dst_path = dst_dir / name
        src_bytes = src_path.read_bytes()
        if dst_path.exists():
            dst_bytes = dst_path.read_bytes()
            if sha256_bytes(dst_bytes) == sha256_bytes(src_bytes):
                if ensure_owner_and_mode(dst_path, 0o644, uid, gid):
                    synced += 1
                continue
        atomic_write_bytes(dst_path, src_bytes, 0o644, uid, gid)
        synced += 1

    removed = 0
    for entry in sorted(dst_dir.iterdir()):
        if entry.is_dir():
            if entry.name in PRESERVED_ENGINE_DIRS:
                continue
            continue
        if entry.name in managed or entry.name in PRESERVED_ENGINE_FILES:
            continue
        entry.unlink()
        removed += 1

    return synced, removed


def run_init(
    bundle_dir: Path,
    config_dir: Path,
    profile_name: str,
    env: Mapping[str, str],
    uid: int = 1000,
    gid: int = 1000,
) -> Dict[str, object]:
    version_file = bundle_dir / "VERSION"
    version = version_file.read_text(encoding="utf-8").strip() if version_file.exists() else "unknown"

    common_path = bundle_dir / "common.json"
    profile_path = bundle_dir / "profiles" / f"{profile_name}.json"
    web_clientdata_path = bundle_dir / "web_clientdata.json"
    engines_src_dir = bundle_dir / "engines"

    if not profile_path.is_file():
        raise ConfigBundleError(f"Unknown QBT_PROFILE='{profile_name}' (missing {profile_path.name})")

    prowlarr_api_key = env.get("PROWLARR_API_KEY", "").strip()
    if not prowlarr_api_key:
        raise ConfigBundleError("Missing required environment variable: PROWLARR_API_KEY")

    common = json.loads(common_path.read_text(encoding="utf-8"))
    profile = json.loads(profile_path.read_text(encoding="utf-8"))
    web_clientdata = json.loads(web_clientdata_path.read_text(encoding="utf-8"))

    smtp_prefs = build_smtp_prefs(env)

    desired_prefs = deep_merge_prefs(common.get("preferences", {}), profile.get("preferences", {}))
    desired_prefs.setdefault("Preferences", {}).update(smtp_prefs)

    ensure_dir(config_dir, 0o755, uid, gid)
    ensure_dir(config_dir / "logs", 0o755, uid, gid)
    ensure_dir(config_dir / "nova3", 0o755, uid, gid)

    changed_total = 0

    # 1. qBittorrent.conf (0600, atomic line-preserving patch)
    conf_path = config_dir / "qBittorrent.conf"
    existing_conf = conf_path.read_text(encoding="utf-8") if conf_path.exists() else ""
    new_conf, conf_changes = patch_qt_ini(
        existing_conf,
        desired_prefs,
        purge_key_prefixes=common.get("purge_key_prefixes", {}),
        deprecated_tag_prefixes=common.get("deprecated_tag_prefixes", []),
    )
    conf_changed = atomic_write_bytes(conf_path, new_conf.encode("utf-8"), 0o600, uid, gid)
    if conf_changed:
        changed_total += 1
        for label in conf_changes:
            print(f"[qbt-init] conf: {label}")

    # 2. categories.json (0644)
    cats_changed = sync_json_file(
        config_dir / "categories.json",
        common.get("categories", {}),
        0o644,
        uid,
        gid,
        compact=False,
    )
    if cats_changed:
        changed_total += 1
        print("[qbt-init] categories.json updated")

    # 3. web_clientdata.json (0644)
    wcd_changed = sync_json_file(
        config_dir / "web_clientdata.json",
        web_clientdata,
        0o644,
        uid,
        gid,
        compact=True,
    )
    if wcd_changed:
        changed_total += 1
        print("[qbt-init] web_clientdata.json updated")

    # 4. nova3/engines/ strict mirror (0644)
    engines_dst_dir = config_dir / "nova3" / "engines"
    engines_synced, engines_removed = sync_engines(engines_src_dir, engines_dst_dir, uid, gid)
    changed_total += engines_synced + engines_removed
    if engines_synced or engines_removed:
        print(f"[qbt-init] engines: synced={engines_synced} removed={engines_removed}")

    # 5. nova3/engines/prowlarr.json (0600, generated from profile + env API key)
    prowlarr_cfg = {
        "api_key": prowlarr_api_key,
        "tracker_first": bool(common.get("prowlarr", {}).get("tracker_first", False)),
        "url": str(profile["prowlarr"]["url"]).rstrip("/"),
    }
    prowlarr_changed = sync_json_file(
        engines_dst_dir / "prowlarr.json",
        prowlarr_cfg,
        0o600,
        uid,
        gid,
        compact=False,
    )
    if prowlarr_changed:
        changed_total += 1
        print(f"[qbt-init] prowlarr.json updated (url={prowlarr_cfg['url']}, api_key=<REDACTED>)")

    summary: Dict[str, object] = {
        "profile": profile_name,
        "version": version,
        "changed": changed_total,
        "conf_changed": conf_changed,
        "categories_changed": cats_changed,
        "web_clientdata_changed": wcd_changed,
        "engines_synced": engines_synced,
        "engines_removed": engines_removed,
        "prowlarr_changed": prowlarr_changed,
    }
    print(
        "[qbt-init] done: "
        f"profile={profile_name} version={version} changed={changed_total} "
        f"engines_synced={engines_synced} engines_removed={engines_removed}"
    )
    return summary


def main() -> int:
    bundle_dir = Path(os.environ.get("QBT_BUNDLE_DIR", Path(__file__).resolve().parent))
    config_dir = Path(os.environ.get("QBT_CONFIG_DIR", "/config/qBittorrent"))
    profile_name = os.environ.get("QBT_PROFILE", "").strip()
    uid = int(os.environ.get("QBT_UID", os.environ.get("PUID", "1000")))
    gid = int(os.environ.get("QBT_GID", os.environ.get("PGID", "1000")))

    if not profile_name:
        print("[qbt-init] ERROR: QBT_PROFILE must be set (e.g. 'qb' or 'qb-fw')", file=sys.stderr)
        return 1

    try:
        run_init(bundle_dir, config_dir, profile_name, os.environ, uid=uid, gid=gid)
    except ConfigBundleError as exc:
        print(f"[qbt-init] ERROR: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
