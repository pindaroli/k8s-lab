#!/usr/bin/env python3
"""Idempotent, fail-safe drain worker from qb-fw (VM 101) to TrueNAS servarr-qbittorrent.

Uses only Python stdlib. Designed to be run by systemd timer with flock.
"""

from __future__ import annotations

import http.cookiejar
import json
import logging
import os
from pathlib import Path
import socket
import ssl
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid

NORMALIZER_CATEGORIES = frozenset(
    {"video-filebot", "lidarr-classical", "autobrr-classical"}
)
ACTIVE_SEEDING_STATES = frozenset(
    {"uploading", "stalledup", "queuedup", "forcedup"}
)
TRANSIENT_HTTP_CODES = frozenset({502, 503, 504})
TRANSIENT_RSYNC_CODES = frozenset({10, 12, 30, 255})
FAILED_TAG = "drain-failed"


class TransientError(Exception):
    """Temporary network/rack-shutdown error; retry on next cycle without tagging drain-failed."""


class IntegrityError(Exception):
    """Deterministic integrity mismatch after recheck; tag drain-failed and alert."""


def env_bool(name: str, default: bool = False) -> bool:
    raw = os.environ.get(name)
    if raw is None:
        return default
    return raw.strip().lower() in {"1", "true", "yes", "on"}


def load_config() -> dict:
    return {
        "qbfw_url": os.environ.get("QBFW_URL", "http://127.0.0.1:8085").rstrip("/"),
        "qbfw_user": os.environ.get("QBFW_USER", "admin"),
        "qbfw_pass": os.environ.get("QBFW_PASS", ""),
        "tn_url": os.environ.get(
            "QBT_TN_URL", "https://qbittorrent-internal.pindaroli.org"
        ).rstrip("/"),
        "tn_user": os.environ.get("QBT_TN_USER", "admin"),
        "tn_pass": os.environ.get("QBT_TN_PASS", ""),
        "tn_verify_tls": env_bool("QBT_TN_VERIFY_TLS", True),
        "truenas_host": os.environ.get("TRUENAS_HOST", "10.10.20.50"),
        "truenas_user": os.environ.get("TRUENAS_USER", "olindo"),
        "truenas_ssh_key": os.environ.get(
            "TRUENAS_SSH_KEY", "/home/olindo/.ssh/id_ed25519_qbfw_truenas"
        ),
        "truenas_downloads": os.environ.get(
            "TRUENAS_MEDIA_DOWNLOADS", "/mnt/oliraid/arrdata/media/downloads"
        ).rstrip("/"),
        "local_downloads": os.environ.get(
            "LOCAL_MEDIA_DOWNLOADS", "/srv/qb-fw/downloads"
        ).rstrip("/"),
        "container_downloads": os.environ.get(
            "CONTAINER_MEDIA_DOWNLOADS", "/media/downloads"
        ).rstrip("/"),
        "normalizer_url": os.environ.get(
            "NORMALIZER_URL",
            "https://normalizer-internal.pindaroli.org/hooks/normalize",
        ),
        # Verified in Gate 4 (2026-12-31): servarr-qbittorrent [AutoRun] fires automatically
        # on rechecked complete torrents (10.244.5.46 -> webhook-normalizer). Keep disabled
        # by default to prevent duplicate concurrent FileBot/SongKong runs.
        "trigger_normalizer": env_bool("TRIGGER_NORMALIZER", False),
        "telegram_token": os.environ.get("TELEGRAM_TOKEN", ""),
        "telegram_chat_id": os.environ.get("TELEGRAM_CHAT_ID", ""),
        "http_timeout": int(os.environ.get("HTTP_TIMEOUT_SEC", "20")),
        "check_timeout": int(os.environ.get("CHECK_TIMEOUT_SEC", "1800")),
        "dry_run": env_bool("DRY_RUN", False),
    }


def parse_tags(raw: str | None) -> list[str]:
    if not raw:
        return []
    return [t.strip() for t in raw.split(",") if t.strip()]


def encode_multipart(
    fields: list[tuple[str, str]],
    files: list[tuple[str, str, str, bytes]],
) -> tuple[bytes, str]:
    boundary = f"----qbfwdrain{uuid.uuid4().hex}"
    chunks: list[bytes] = []
    for name, value in fields:
        chunks.append(f"--{boundary}\r\n".encode())
        chunks.append(
            f'Content-Disposition: form-data; name="{name}"\r\n\r\n'.encode()
        )
        chunks.append(value.encode("utf-8"))
        chunks.append(b"\r\n")
    for field_name, filename, content_type, data in files:
        chunks.append(f"--{boundary}\r\n".encode())
        chunks.append(
            (
                f'Content-Disposition: form-data; name="{field_name}"; '
                f'filename="{filename}"\r\n'
            ).encode("utf-8")
        )
        chunks.append(f"Content-Type: {content_type}\r\n\r\n".encode())
        chunks.append(data)
        chunks.append(b"\r\n")
    chunks.append(f"--{boundary}--\r\n".encode())
    return b"".join(chunks), f"multipart/form-data; boundary={boundary}"


class QbitClient:
    def __init__(
        self,
        base_url: str,
        username: str,
        password: str,
        timeout: int = 20,
        verify_tls: bool = True,
        name: str = "qbt",
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.username = username
        self.password = password
        self.timeout = timeout
        self.name = name
        self.cj = http.cookiejar.CookieJar()
        handlers: list[urllib.request.BaseHandler] = [
            urllib.request.HTTPCookieProcessor(self.cj)
        ]
        if base_url.startswith("https://"):
            ctx = ssl.create_default_context()
            if not verify_tls:
                ctx.check_hostname = False
                ctx.verify_mode = ssl.CERT_NONE
            handlers.append(urllib.request.HTTPSHandler(context=ctx))
        self.opener = urllib.request.build_opener(*handlers)
        self._logged_in = False

    def _request(
        self,
        method: str,
        path: str,
        data: bytes | None = None,
        headers: dict[str, str] | None = None,
        raw: bool = False,
    ) -> bytes | str:
        url = f"{self.base_url}{path}"
        req = urllib.request.Request(url, data=data, method=method)
        for k, v in (headers or {}).items():
            req.add_header(k, v)
        try:
            with self.opener.open(req, timeout=self.timeout) as resp:
                body = resp.read()
                return body if raw else body.decode("utf-8", errors="replace")
        except urllib.error.HTTPError as exc:
            if exc.code in TRANSIENT_HTTP_CODES:
                raise TransientError(
                    f"[{self.name}] HTTP {exc.code} on {path}"
                ) from exc
            detail = exc.read().decode("utf-8", errors="replace")[:300]
            raise RuntimeError(
                f"[{self.name}] HTTP {exc.code} on {path}: {detail}"
            ) from exc
        except (
            urllib.error.URLError,
            TimeoutError,
            socket.timeout,
            ConnectionError,
            OSError,
        ) as exc:
            raise TransientError(
                f"[{self.name}] connection error on {path}: {exc}"
            ) from exc

    def login(self) -> None:
        payload = urllib.parse.urlencode(
            {"username": self.username, "password": self.password}
        ).encode("utf-8")
        req = urllib.request.Request(
            f"{self.base_url}/api/v2/auth/login",
            data=payload,
            method="POST",
            headers={
                "Content-Type": "application/x-www-form-urlencoded",
                "Origin": self.base_url,
                "Referer": f"{self.base_url}/",
            },
        )
        try:
            with self.opener.open(req, timeout=self.timeout) as resp:
                status = resp.status
                body = resp.read().decode("utf-8", errors="replace").strip()
        except urllib.error.HTTPError as exc:
            if exc.code in TRANSIENT_HTTP_CODES:
                raise TransientError(
                    f"[{self.name}] HTTP {exc.code} on /api/v2/auth/login"
                ) from exc
            detail = exc.read().decode("utf-8", errors="replace")[:300]
            raise RuntimeError(
                f"[{self.name}] HTTP {exc.code} on /api/v2/auth/login: {detail}"
            ) from exc
        except (
            urllib.error.URLError,
            TimeoutError,
            socket.timeout,
            ConnectionError,
            OSError,
        ) as exc:
            raise TransientError(
                f"[{self.name}] connection error on /api/v2/auth/login: {exc}"
            ) from exc

        # qBittorrent 5.3.1 returns 204 No Content with QBT_SID_<port> cookie; older versions return 200 "Ok."
        if (status == 204 and len(self.cj) > 0) or (status == 200 and body == "Ok."):
            self._logged_in = True
            return
        raise RuntimeError(
            f"[{self.name}] login failed: status={status} body={body!r} cookies={[c.name for c in self.cj]}"
        )

    def ensure_login(self) -> None:
        if not self._logged_in:
            self.login()

    def version(self) -> str:
        self.ensure_login()
        return str(self._request("GET", "/api/v2/app/version")).strip()

    def torrents_info(
        self, filter_name: str | None = None, hashes: str | None = None
    ) -> list[dict]:
        self.ensure_login()
        params = {}
        if filter_name:
            params["filter"] = filter_name
        if hashes:
            params["hashes"] = hashes
        qs = f"?{urllib.parse.urlencode(params)}" if params else ""
        body = str(self._request("GET", f"/api/v2/torrents/info{qs}"))
        return json.loads(body)

    def torrent_by_hash(self, h: str) -> dict | None:
        rows = self.torrents_info(hashes=h)
        for row in rows:
            if row.get("hash", "").lower() == h.lower():
                return row
        return None

    def files(self, h: str) -> list[dict]:
        self.ensure_login()
        qs = urllib.parse.urlencode({"hash": h})
        body = str(self._request("GET", f"/api/v2/torrents/files?{qs}"))
        return json.loads(body)

    def export_torrent(self, h: str) -> bytes:
        self.ensure_login()
        qs = urllib.parse.urlencode({"hash": h})
        return bytes(
            self._request("GET", f"/api/v2/torrents/export?{qs}", raw=True)
        )

    def _post_form(self, path: str, form: dict[str, str]) -> str:
        self.ensure_login()
        data = urllib.parse.urlencode(form).encode("utf-8")
        return str(
            self._request(
                "POST",
                path,
                data=data,
                headers={"Content-Type": "application/x-www-form-urlencoded"},
            )
        )

    def stop(self, h: str) -> None:
        self._post_form("/api/v2/torrents/stop", {"hashes": h})

    def start(self, h: str) -> None:
        self._post_form("/api/v2/torrents/start", {"hashes": h})

    def recheck(self, h: str) -> None:
        self._post_form("/api/v2/torrents/recheck", {"hashes": h})

    def delete(self, h: str, delete_files: bool) -> None:
        self._post_form(
            "/api/v2/torrents/delete",
            {"hashes": h, "deleteFiles": "true" if delete_files else "false"},
        )

    def add_tags(self, h: str, tags: str) -> None:
        self._post_form("/api/v2/torrents/addTags", {"hashes": h, "tags": tags})

    def remove_tags(self, h: str, tags: str) -> None:
        self._post_form("/api/v2/torrents/removeTags", {"hashes": h, "tags": tags})

    def set_file_prio(self, h: str, file_ids: list[str], priority: int) -> None:
        if not file_ids:
            return
        self._post_form(
            "/api/v2/torrents/filePrio",
            {"hash": h, "id": "|".join(file_ids), "priority": str(priority)},
        )

    def add_torrent(
        self,
        filename: str,
        torrent_bytes: bytes,
        category: str,
        tags: list[str],
        content_layout: str,
        container_downloads: str,
    ) -> str:
        self.ensure_login()
        fields = [
            ("stopped", "true"),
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
        body, content_type = encode_multipart(
            fields,
            [("torrents", filename, "application/x-bittorrent", torrent_bytes)],
        )
        return str(
            self._request(
                "POST",
                "/api/v2/torrents/add",
                data=body,
                headers={"Content-Type": content_type},
            )
        ).strip()


def send_telegram(cfg: dict, text: str) -> None:
    token = cfg["telegram_token"]
    chat_id = cfg["telegram_chat_id"]
    if not token or not chat_id:
        logging.debug("Telegram not configured; skipping notification.")
        return
    url = f"https://api.telegram.org/bot{token}/sendMessage"
    data = urllib.parse.urlencode(
        {"chat_id": chat_id, "text": text, "disable_web_page_preview": "true"}
    ).encode("utf-8")
    req = urllib.request.Request(
        url,
        data=data,
        method="POST",
        headers={"Content-Type": "application/x-www-form-urlencoded"},
    )
    try:
        with urllib.request.urlopen(req, timeout=10) as resp:
            resp.read()
    except Exception as exc:
        logging.warning("Telegram notification failed: %s", exc)


def check_truenas_ssh(cfg: dict) -> None:
    cmd = [
        "ssh",
        "-o",
        "BatchMode=yes",
        "-o",
        "ConnectTimeout=5",
        "-o",
        "StrictHostKeyChecking=accept-new",
        "-i",
        cfg["truenas_ssh_key"],
        f"{cfg['truenas_user']}@{cfg['truenas_host']}",
        "true",
    ]
    try:
        proc = subprocess.run(
            cmd, capture_output=True, text=True, timeout=12, check=False
        )
    except (subprocess.TimeoutExpired, OSError) as exc:
        raise TransientError(f"TrueNAS SSH probe failed: {exc}") from exc
    if proc.returncode != 0:
        raise TransientError(
            f"TrueNAS SSH unavailable (rc={proc.returncode}): {proc.stderr.strip()}"
        )


def compute_paths(cfg: dict, torrent: dict) -> tuple[str, Path, str, str]:
    """Return (rel_top, local_src, remote_dest_dir, container_content_path)."""
    container_root = Path(cfg["container_downloads"])
    save_path = Path(torrent["save_path"])
    content_path = Path(torrent["content_path"])

    try:
        rel_sub = save_path.relative_to(container_root)
    except ValueError as exc:
        raise IntegrityError(
            f"save_path {save_path} is outside {container_root}"
        ) from exc

    try:
        rel_parts = content_path.relative_to(save_path).parts
    except ValueError as exc:
        raise IntegrityError(
            f"content_path {content_path} is outside save_path {save_path}"
        ) from exc

    if not rel_parts:
        raise IntegrityError(
            f"Empty relative path for content_path={content_path}, save_path={save_path}"
        )

    rel_top = rel_parts[0]
    category = (torrent.get("category") or "").strip()

    local_src = Path(cfg["local_downloads"]) / rel_sub / rel_top
    if str(rel_sub) == ".":
        remote_dest_dir = f"{cfg['truenas_downloads']}/"
        container_content_path = f"{cfg['container_downloads']}/{rel_top}"
    else:
        sub_posix = rel_sub.as_posix()
        remote_dest_dir = f"{cfg['truenas_downloads']}/{sub_posix}/"
        container_content_path = (
            f"{cfg['container_downloads']}/{sub_posix}/{rel_top}"
        )

    # Double-check category consistency expectation
    if category and str(rel_sub) == ".":
        remote_dest_dir = f"{cfg['truenas_downloads']}/{category}/"
        container_content_path = (
            f"{cfg['container_downloads']}/{category}/{rel_top}"
        )

    return rel_top, local_src, remote_dest_dir, container_content_path


def run_rsync(cfg: dict, local_src: Path, remote_dest_dir: str) -> None:
    ssh_cmd = (
        f"ssh -o BatchMode=yes -o ConnectTimeout=10 "
        f"-o ServerAliveInterval=15 -o ServerAliveCountMax=3 "
        f"-o StrictHostKeyChecking=accept-new "
        f"-i {cfg['truenas_ssh_key']}"
    )
    remote_target = f"{cfg['truenas_user']}@{cfg['truenas_host']}:{remote_dest_dir}"
    cmd = [
        "rsync",
        "-rltD",
        "--no-perms",
        "--chown=:k8s",
        "--partial",
        "--exclude=*.!qB",
        "-e",
        ssh_cmd,
        str(local_src),
        remote_target,
    ]
    logging.info("Running rsync: %s -> %s", local_src, remote_target)
    try:
        proc = subprocess.run(
            cmd, capture_output=True, text=True, timeout=3300, check=False
        )
    except (subprocess.TimeoutExpired, OSError) as exc:
        raise TransientError(f"rsync execution error: {exc}") from exc

    if proc.returncode == 0:
        return
    if proc.returncode in TRANSIENT_RSYNC_CODES:
        raise TransientError(
            f"rsync transient failure (rc={proc.returncode}): {proc.stderr.strip()[:400]}"
        )
    raise RuntimeError(
        f"rsync failed (rc={proc.returncode}): {proc.stderr.strip()[:400]}"
    )


def trigger_normalizer(cfg: dict, container_content_path: str, category: str) -> None:
    if not cfg.get("trigger_normalizer", False):
        logging.info(
            "Skipping explicit normalizer trigger (handled by servarr-qbittorrent [AutoRun]) for cat=%r",
            category,
        )
        return
    if category not in NORMALIZER_CATEGORIES:
        logging.info("Skipping normalizer for category=%r", category)
        return
    url = cfg["normalizer_url"]
    data = urllib.parse.urlencode(
        {"path": container_content_path, "category": category}
    ).encode("utf-8")
    ctx = ssl.create_default_context()
    if not cfg["tn_verify_tls"]:
        ctx.check_hostname = False
        ctx.verify_mode = ssl.CERT_NONE
    req = urllib.request.Request(
        url,
        data=data,
        method="POST",
        headers={"Content-Type": "application/x-www-form-urlencoded"},
    )
    try:
        with urllib.request.urlopen(req, timeout=30, context=ctx) as resp:
            body = resp.read().decode("utf-8", errors="replace").strip()
            logging.info(
                "Normalizer triggered (HTTP %s) path=%s cat=%s body=%s",
                resp.status,
                container_content_path,
                category,
                body[:200],
            )
    except Exception as exc:
        logging.warning(
            "Normalizer trigger failed (non-fatal after verified import) path=%s cat=%s: %s",
            container_content_path,
            category,
            exc,
        )


def wait_for_state(
    client: QbitClient,
    h: str,
    predicate,
    timeout: int,
    interval: float = 1.0,
) -> dict:
    deadline = time.monotonic() + timeout
    last: dict | None = None
    while time.monotonic() < deadline:
        info = client.torrent_by_hash(h)
        if info is not None:
            last = info
            if predicate(info):
                return info
        time.sleep(interval)
    raise TransientError(
        f"[{client.name}] timed out waiting for state on {h}; last={last}"
    )


def wait_for_resume_data(tn: QbitClient, h: str, timeout: int = 60) -> dict:
    """Wait until initial checkingResumeData finishes after torrents/add."""
    deadline = time.monotonic() + timeout
    last: dict | None = None
    while time.monotonic() < deadline:
        info = tn.torrent_by_hash(h)
        if info is not None:
            last = info
            state_l = str(info.get("state", "")).lower()
            if state_l != "checkingresumedata":
                return info
        time.sleep(0.5)
    raise TransientError(
        f"[truenas] timed out waiting for checkingResumeData on {h}; last={last}"
    )


def wait_for_check_complete(
    tn: QbitClient, h: str, timeout: int, trigger_recheck: bool = True
) -> dict:
    """Wait for a real piece-hash recheck to complete on TrueNAS.

    In qBittorrent 5.3.1, adding a torrent with stopped=true runs
    checkingResumeData and lands in stoppedDL without hashing disk files.
    Always wait out checkingResumeData and call recheck() explicitly.
    """
    wait_for_resume_data(tn, h, timeout=min(timeout, 60))
    if trigger_recheck:
        logging.info("Triggering explicit recheck on TrueNAS for %s", h)
        tn.recheck(h)

    deadline = time.monotonic() + timeout
    recheck_at = time.monotonic()
    saw_real_check = False
    while time.monotonic() < deadline:
        info = tn.torrent_by_hash(h)
        if info is None:
            time.sleep(1.0)
            continue
        state = str(info.get("state", ""))
        state_l = state.lower()
        amount_left = int(info.get("amount_left", -1))

        if state_l.startswith("checking") or state_l in {"allocating", "moving"}:
            if state_l != "checkingresumedata":
                saw_real_check = True
            time.sleep(1.5)
            continue

        if state == "stoppedUP" and amount_left == 0:
            return info

        # For tiny files, recheck may transition stoppedDL -> checkingDL -> stoppedDL
        # faster than the poll interval; allow a brief grace window before concluding.
        if saw_real_check or (time.monotonic() - recheck_at) >= 5.0:
            return info

        time.sleep(0.5)
    raise TransientError(f"[truenas] timed out waiting for recheck on {h}")


def wait_for_files(tn: QbitClient, h: str, timeout: int = 60) -> list[dict]:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        files = tn.files(h)
        if files:
            return files
        time.sleep(1.0)
    raise TransientError(f"[truenas] files list empty after add for {h}")


def safe_resume_qbfw(qbfw: QbitClient, h: str) -> None:
    try:
        qbfw.start(h)
        logging.info("Resumed seeding on qb-fw for %s", h)
    except Exception as exc:
        logging.warning("Failed to resume seeding on qb-fw for %s: %s", h, exc)


def drain_one(
    cfg: dict, qbfw: QbitClient, tn: QbitClient, torrent: dict
) -> None:
    h = torrent["hash"].lower()
    name = torrent.get("name", h)
    category = (torrent.get("category") or "").strip()
    tags = parse_tags(torrent.get("tags"))
    root_path = (torrent.get("root_path") or "").strip()
    content_layout = "Subfolder" if root_path else "NoSubfolder"

    rel_top, local_src, remote_dest_dir, container_content_path = compute_paths(
        cfg, torrent
    )
    logging.info(
        "Draining %s (%s) cat=%r layout=%s rel_top=%r tags=%s",
        name,
        h,
        category,
        content_layout,
        rel_top,
        tags,
    )

    if cfg["dry_run"]:
        logging.info(
            "[DRY_RUN] Would transfer %s -> %s%s and import on TrueNAS",
            local_src,
            remote_dest_dir,
            rel_top,
        )
        return

    # 1. Idempotency check on TrueNAS
    existing = tn.torrent_by_hash(h)
    if existing is not None:
        ex_state = str(existing.get("state", ""))
        ex_left = int(existing.get("amount_left", -1))
        logging.info(
            "Torrent %s already exists on TrueNAS: state=%s amount_left=%s",
            h,
            ex_state,
            ex_left,
        )
        if ex_state.lower().startswith("checking"):
            existing = wait_for_check_complete(
                tn, h, cfg["check_timeout"], trigger_recheck=False
            )
            ex_state = str(existing.get("state", ""))
            ex_left = int(existing.get("amount_left", -1))

        if ex_left == 0 and ex_state.lower() in ACTIVE_SEEDING_STATES:
            logging.info(
                "Already seeding complete on TrueNAS; cleaning up qb-fw %s", h
            )
            qbfw.delete(h, delete_files=True)
            send_telegram(
                cfg,
                f"✅ qb-fw drain (cleanup idempotente): {name} [{category or 'no-cat'}] già in seeding su TrueNAS.",
            )
            return

        if ex_left == 0 and ex_state == "stoppedUP":
            logging.info(
                "Complete stoppedUP on TrueNAS (interrupted prior cycle); starting %s",
                h,
            )
            tn.start(h)
            trigger_normalizer(cfg, container_content_path, category)
            qbfw.delete(h, delete_files=True)
            send_telegram(
                cfg,
                f"✅ qb-fw drain (resume idempotente): {name} [{category or 'no-cat'}] avviato su TrueNAS e rimosso da qb-fw.",
            )
            return

        # Incomplete on TrueNAS: remove reference only and re-transfer
        logging.warning(
            "Incomplete existing entry on TrueNAS (%s, left=%s); removing reference only",
            ex_state,
            ex_left,
        )
        tn.stop(h)
        tn.delete(h, delete_files=False)
        time.sleep(1.0)

    # 2. Stop on qb-fw (anti-double-announce)
    qbfw.stop(h)
    wait_for_state(
        qbfw,
        h,
        lambda info: str(info.get("state", "")) == "stoppedUP",
        timeout=60,
        interval=1.0,
    )

    # 3. Export metadata & file priorities
    if not local_src.exists():
        raise IntegrityError(f"Local source path does not exist: {local_src}")
    torrent_bytes = qbfw.export_torrent(h)
    src_files = qbfw.files(h)
    prio_zero_ids = [
        str(f["index"]) for f in src_files if int(f.get("priority", 1)) == 0
    ]

    # 4. Transfer payload over 10G SSH rsync
    run_rsync(cfg, local_src, remote_dest_dir)

    # 5. Import blocked + filePrio + Recheck on TrueNAS
    add_res = tn.add_torrent(
        filename=f"{h}.torrent",
        torrent_bytes=torrent_bytes,
        category=category,
        tags=tags,
        content_layout=content_layout,
        container_downloads=cfg["container_downloads"],
    )
    if add_res not in {"Ok.", ""}:
        add_ok = False
        try:
            add_json = json.loads(add_res)
            if (
                isinstance(add_json, dict)
                and int(add_json.get("success_count", 0)) >= 1
                and int(add_json.get("failure_count", 0)) == 0
            ):
                add_ok = True
        except json.JSONDecodeError:
            pass
        if not add_ok:
            raise RuntimeError(f"[truenas] torrents/add failed for {h}: {add_res!r}")

    wait_for_resume_data(tn, h, timeout=60)
    wait_for_files(tn, h, timeout=60)
    if prio_zero_ids:
        logging.info(
            "Replicating priority=0 for %d excluded file(s) on %s",
            len(prio_zero_ids),
            h,
        )
        tn.set_file_prio(h, prio_zero_ids, 0)
        # Re-read briefly to confirm qBittorrent applied priorities
        deadline = time.monotonic() + 15
        while time.monotonic() < deadline:
            tn_files = tn.files(h)
            zero_set = {
                str(f["index"]) for f in tn_files if int(f.get("priority", 1)) == 0
            }
            if set(prio_zero_ids).issubset(zero_set):
                break
            time.sleep(0.5)

    final_info = wait_for_check_complete(tn, h, cfg["check_timeout"])
    final_state = str(final_info.get("state", ""))
    final_left = int(final_info.get("amount_left", -1))
    logging.info(
        "Recheck complete on TrueNAS for %s: state=%s amount_left=%s",
        h,
        final_state,
        final_left,
    )

    # 6. Blocking integrity gate
    if final_state != "stoppedUP" or final_left != 0:
        raise IntegrityError(
            f"Recheck gate failed on TrueNAS for {h}: state={final_state}, amount_left={final_left}"
        )

    # PASS: start seeding, trigger normalizer (only allowed categories), delete from qb-fw
    tn.start(h)
    trigger_normalizer(cfg, container_content_path, category)
    qbfw.delete(h, delete_files=True)
    send_telegram(
        cfg,
        f"✅ qb-fw drain OK: {name} [{category or 'no-cat'}] -> TrueNAS seeding attivo, rimosso da qb-fw.",
    )
    logging.info("Drain completed cleanly for %s (%s)", name, h)


def main() -> int:
    logging.basicConfig(
        level=os.environ.get("LOG_LEVEL", "INFO").upper(),
        format="%(asctime)s %(levelname)s %(message)s",
    )
    cfg = load_config()
    if not cfg["qbfw_pass"]:
        logging.error("QBFW_PASS is required")
        return 1

    # Local fast-exit check BEFORE contacting TrueNAS
    qbfw = QbitClient(
        cfg["qbfw_url"],
        cfg["qbfw_user"],
        cfg["qbfw_pass"],
        timeout=min(cfg["http_timeout"], 10),
        verify_tls=True,
        name="qb-fw",
    )
    completed = qbfw.torrents_info(filter_name="completed")
    candidates = [
        t
        for t in completed
        if FAILED_TAG not in parse_tags(t.get("tags"))
        and float(t.get("progress", 0.0)) >= 1.0
        and int(t.get("amount_left", 1)) == 0
    ]
    if not candidates:
        logging.info("No completed qb-fw candidates; fast-exit.")
        return 0

    logging.info("Found %d candidate torrent(s) to drain.", len(candidates))

    if not cfg["tn_pass"]:
        logging.error("QBT_TN_PASS is required when candidates are present")
        return 1

    # Verify TrueNAS reachability only when candidates exist
    tn = QbitClient(
        cfg["tn_url"],
        cfg["tn_user"],
        cfg["tn_pass"],
        timeout=cfg["http_timeout"],
        verify_tls=cfg["tn_verify_tls"],
        name="truenas",
    )
    try:
        if not cfg["dry_run"]:
            check_truenas_ssh(cfg)
        tn_ver = tn.version()
        logging.info("TrueNAS qBittorrent reachable: %s", tn_ver)
    except TransientError as exc:
        logging.info("TrueNAS unreachable (%s); skipping cycle without error.", exc)
        return 0

    had_fatal = False
    for torrent in candidates:
        h = torrent["hash"].lower()
        name = torrent.get("name", h)
        try:
            drain_one(cfg, qbfw, tn, torrent)
        except TransientError as exc:
            logging.warning(
                "Transient error draining %s (%s): %s — resuming on qb-fw, NO drain-failed tag.",
                name,
                h,
                exc,
            )
            safe_resume_qbfw(qbfw, h)
            # Stop processing further candidates if TrueNAS is going down
            break
        except IntegrityError as exc:
            logging.error(
                "Integrity error draining %s (%s): %s — removing ref from TrueNAS and tagging %s.",
                name,
                h,
                exc,
                FAILED_TAG,
            )
            try:
                tn_existing = tn.torrent_by_hash(h)
                if tn_existing is not None:
                    tn.stop(h)
                    tn.delete(h, delete_files=False)
            except Exception as cleanup_exc:
                logging.error(
                    "Failed cleaning up TrueNAS reference for %s: %s", h, cleanup_exc
                )
            try:
                qbfw.add_tags(h, FAILED_TAG)
            except Exception as tag_exc:
                logging.error("Failed tagging %s as %s: %s", h, FAILED_TAG, tag_exc)
            safe_resume_qbfw(qbfw, h)
            send_telegram(
                cfg,
                f"🚨 qb-fw drain FAILED (integrità): {name} ({h[:8]}). Rimosso riferimento su TrueNAS (deleteFiles=false), taggato {FAILED_TAG} su qb-fw (dati intatti).\nMotivo: {exc}",
            )
            had_fatal = True
        except Exception as exc:
            logging.exception("Unexpected error draining %s (%s): %s", name, h, exc)
            safe_resume_qbfw(qbfw, h)
            send_telegram(
                cfg,
                f"⚠️ qb-fw drain errore imprevisto su {name} ({h[:8]}): {exc}",
            )
            had_fatal = True

    return 1 if had_fatal else 0


if __name__ == "__main__":
    sys.exit(main())
