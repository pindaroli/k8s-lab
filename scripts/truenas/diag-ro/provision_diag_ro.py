#!/usr/bin/env python3
"""Idempotent provisioning & drift check for TrueNAS read-only diagnostic identity `diag-ro`.

Usage:
  python3 scripts/truenas/diag-ro/provision_diag_ro.py --check
  python3 scripts/truenas/diag-ro/provision_diag_ro.py --apply
  python3 scripts/truenas/diag-ro/provision_diag_ro.py --remove

Implements Invariant I5 (hermes-external-monitor-pattern):
- Step 1: root-owned directory chain (/ -> /mnt -> /mnt/stripe -> diag-bin & homes,
          all uid=0 gid=0 with (mode & 0o022) == 0) + wrapper truenas-diag-root-probe (0755)
- Step 2: TrueNAS middleware persistent local group `diag-ro` and passwordless user `diag-ro`
          in built-in group `truenas_readonly_administrators`, restricted SSH pubkey
          (`restrict,from="10.10.20.10"`), and no-arg sudo command for the wrapper only.
"""

from __future__ import annotations

import argparse
import base64
import hashlib
import json
from pathlib import Path
import shlex
import subprocess
import sys

REPO_ROOT = Path(__file__).resolve().parents[3]
WRAPPER_LOCAL = REPO_ROOT / "scripts" / "truenas" / "diag-ro" / "truenas-diag-root-probe"
POSTINIT_LOCAL = REPO_ROOT / "scripts" / "truenas" / "postinit" / "check-sync-flood.py"
SOPS_SECRET_FILE = REPO_ROOT / "secrets-sops" / "truenas-diag-ro.enc.yaml"

DEFAULT_HOST = "olindo@10.10.20.50"
ALLOWED_FROM_IP = "10.10.20.10"

DIAG_USER = "diag-ro"
DIAG_GROUP = "diag-ro"
DIAG_FULL_NAME = "Hermes Diagnostic Read-Only"
RO_ADMIN_GROUP = "truenas_readonly_administrators"

DIAG_BIN_DIR = "/mnt/stripe/diag-bin"
DIAG_WRAPPER_REMOTE = f"{DIAG_BIN_DIR}/truenas-diag-root-probe"
DIAG_HOMES_DIR = "/mnt/stripe/homes"
DIAG_HOME_REMOTE = f"{DIAG_HOMES_DIR}/{DIAG_USER}"
POSTINIT_REMOTE = "/mnt/oliraid/bin/check-sync-flood.py"
SUDO_NOPASSWD_CMD = f'{DIAG_WRAPPER_REMOTE} ""'

ANCESTOR_PATHS = [
    "/",
    "/mnt",
    "/mnt/stripe",
    DIAG_BIN_DIR,
    DIAG_WRAPPER_REMOTE,
    DIAG_HOMES_DIR,
]


def sha256_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def load_expected_sshpubkey() -> str:
    proc = subprocess.run(
        ["sops", "-d", "--output-type", "json", str(SOPS_SECRET_FILE)],
        capture_output=True,
        text=True,
        check=True,
        timeout=20,
    )
    data = json.loads(proc.stdout)["stringData"]
    pub = data["DIAG_RO_SSH_PUBLIC_KEY"].strip()
    if not pub.startswith("ssh-ed25519 "):
        raise RuntimeError("DIAG_RO_SSH_PUBLIC_KEY does not look like an ssh-ed25519 public key")
    return f'restrict,from="{ALLOWED_FROM_IP}" {pub}'


def ssh_run(host: str, remote_cmd: str, stdin_data: str | None = None, timeout: int = 30) -> subprocess.CompletedProcess:
    cmd = ["ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=8", host, remote_cmd]
    return subprocess.run(cmd, input=stdin_data, capture_output=True, text=True, timeout=timeout, check=False)


def ssh_run_py(host: str, script: str, payload: dict, sudo: bool = False, timeout: int = 40) -> subprocess.CompletedProcess:
    prefix = "sudo -n " if sudo else ""
    remote_cmd = f"{prefix}python3 -c {shlex.quote(script)}"
    return ssh_run(host, remote_cmd, stdin_data=json.dumps(payload), timeout=timeout)


def midclt_call(host: str, method: str, *args: object) -> object:
    py = (
        "import json, subprocess, sys\n"
        "payload = json.loads(sys.stdin.read())\n"
        "cmd = ['midclt', 'call', payload['method']] + [json.dumps(a) for a in payload['args']]\n"
        "p = subprocess.run(cmd, capture_output=True, text=True)\n"
        "if p.returncode != 0:\n"
        "    sys.stderr.write((p.stderr or p.stdout or f'rc={p.returncode}').strip() + '\\n')\n"
        "    sys.exit(p.returncode)\n"
        "sys.stdout.write(p.stdout)\n"
    )
    proc = ssh_run_py(host, py, {"method": method, "args": list(args)}, sudo=True, timeout=40)
    if proc.returncode != 0:
        raise RuntimeError(f"midclt call {method} failed (rc={proc.returncode}): {proc.stderr.strip()}")
    out = proc.stdout.strip()
    return json.loads(out) if out else None


def inspect_remote_fs(host: str) -> dict:
    py = r"""
import hashlib, json, os, stat, sys
req = json.loads(sys.stdin.read())
res = {"paths": {}, "hashes": {}}
for p in req["paths"]:
    try:
        st = os.lstat(p)
        res["paths"][p] = {
            "exists": True,
            "uid": st.st_uid,
            "gid": st.st_gid,
            "mode": stat.S_IMODE(st.st_mode),
            "is_dir": stat.S_ISDIR(st.st_mode),
            "is_file": stat.S_ISREG(st.st_mode),
            "is_link": stat.S_ISLNK(st.st_mode),
        }
    except FileNotFoundError:
        res["paths"][p] = {"exists": False}
for p in req["hash_paths"]:
    try:
        with open(p, "rb") as f:
            res["hashes"][p] = hashlib.sha256(f.read()).hexdigest()
    except OSError:
        res["hashes"][p] = None
print(json.dumps(res))
"""
    proc = ssh_run_py(
        host,
        py,
        {"paths": ANCESTOR_PATHS, "hash_paths": [DIAG_WRAPPER_REMOTE, POSTINIT_REMOTE]},
        sudo=True,
    )
    if proc.returncode != 0:
        raise RuntimeError(f"Remote fs inspect failed: {proc.stderr.strip()}")
    return json.loads(proc.stdout)


def check_ancestor_chain(fs_info: dict, require_all_exist: bool = True) -> list[str]:
    issues: list[str] = []
    for p in ANCESTOR_PATHS:
        meta = fs_info["paths"].get(p, {"exists": False})
        if not meta.get("exists"):
            if require_all_exist:
                issues.append(f"path missing: {p}")
            continue
        if meta.get("is_link"):
            issues.append(f"path must not be symlink: {p}")
        if meta["uid"] != 0 or meta["gid"] != 0:
            issues.append(f"path owner drift on {p}: {meta['uid']}:{meta['gid']} (expected 0:0)")
        if (meta["mode"] & 0o022) != 0:
            issues.append(f"path group/world writable on {p}: mode {oct(meta['mode'])}")
        if p == DIAG_WRAPPER_REMOTE and meta["mode"] != 0o755:
            issues.append(f"wrapper mode drift on {p}: {oct(meta['mode'])} (expected 0o755)")
    return issues


def query_middleware_state(host: str) -> dict:
    ro_groups = midclt_call(host, "group.query", [["group", "=", RO_ADMIN_GROUP]])
    if not ro_groups:
        raise RuntimeError(f"Built-in group {RO_ADMIN_GROUP!r} not found on TrueNAS")
    ro_group = ro_groups[0]

    diag_groups = midclt_call(host, "group.query", [["group", "=", DIAG_GROUP]])
    diag_users = midclt_call(host, "user.query", [["username", "=", DIAG_USER]])
    return {
        "ro_group": ro_group,
        "diag_group": diag_groups[0] if diag_groups else None,
        "diag_user": diag_users[0] if diag_users else None,
    }


def compute_drift(host: str) -> tuple[list[str], dict]:
    expected_pubkey = load_expected_sshpubkey()
    expected_wrapper_sha = sha256_file(WRAPPER_LOCAL)
    expected_postinit_sha = sha256_file(POSTINIT_LOCAL)

    fs_info = inspect_remote_fs(host)
    mw = query_middleware_state(host)
    drift: list[str] = []

    drift.extend(check_ancestor_chain(fs_info, require_all_exist=True))

    remote_wrapper_sha = fs_info["hashes"].get(DIAG_WRAPPER_REMOTE)
    if remote_wrapper_sha != expected_wrapper_sha:
        drift.append(
            f"wrapper sha256 mismatch: remote={remote_wrapper_sha} expected={expected_wrapper_sha}"
        )

    remote_postinit_sha = fs_info["hashes"].get(POSTINIT_REMOTE)
    if remote_postinit_sha != expected_postinit_sha:
        drift.append(
            f"postinit check-sync-flood.py sha256 mismatch: remote={remote_postinit_sha} expected={expected_postinit_sha}"
        )

    dg = mw["diag_group"]
    if dg is None:
        drift.append(f"group missing: {DIAG_GROUP}")
    else:
        if dg.get("smb") is not False:
            drift.append(f"group {DIAG_GROUP} smb={dg.get('smb')} (expected False)")

    du = mw["diag_user"]
    ro_gid_id = mw["ro_group"]["id"]
    if du is None:
        drift.append(f"user missing: {DIAG_USER}")
    else:
        if dg is not None and (du.get("group") or {}).get("id") != dg["id"]:
            drift.append(f"user {DIAG_USER} primary group id={(du.get('group') or {}).get('id')} (expected {dg['id']})")
        if sorted(du.get("groups") or []) != [ro_gid_id]:
            drift.append(f"user {DIAG_USER} auxiliary groups={du.get('groups')} (expected [{ro_gid_id}])")
        if du.get("home") != DIAG_HOME_REMOTE:
            drift.append(f"user {DIAG_USER} home={du.get('home')} (expected {DIAG_HOME_REMOTE})")
        if du.get("shell") != "/usr/bin/bash":
            drift.append(f"user {DIAG_USER} shell={du.get('shell')} (expected /usr/bin/bash)")
        if du.get("password_disabled") is not True:
            drift.append(f"user {DIAG_USER} password_disabled={du.get('password_disabled')} (expected True)")
        if du.get("ssh_password_enabled") is not False:
            drift.append(f"user {DIAG_USER} ssh_password_enabled={du.get('ssh_password_enabled')} (expected False)")
        if du.get("smb") is not False:
            drift.append(f"user {DIAG_USER} smb={du.get('smb')} (expected False)")
        if (du.get("sshpubkey") or "").strip() != expected_pubkey:
            drift.append(f"user {DIAG_USER} sshpubkey mismatch")
        if list(du.get("sudo_commands") or []) != []:
            drift.append(f"user {DIAG_USER} sudo_commands={du.get('sudo_commands')} (expected [])")
        if list(du.get("sudo_commands_nopasswd") or []) != [SUDO_NOPASSWD_CMD]:
            drift.append(
                f"user {DIAG_USER} sudo_commands_nopasswd={du.get('sudo_commands_nopasswd')} "
                f"(expected {[SUDO_NOPASSWD_CMD]})"
            )

    ctx = {
        "expected_pubkey": expected_pubkey,
        "expected_wrapper_sha": expected_wrapper_sha,
        "expected_postinit_sha": expected_postinit_sha,
        "fs_info": fs_info,
        "mw": mw,
    }
    return drift, ctx


def do_check(host: str) -> int:
    drift, ctx = compute_drift(host)
    summary = {
        "mode": "check",
        "host": host,
        "drift_count": len(drift),
        "drift": drift,
        "wrapper_sha256": ctx["fs_info"]["hashes"].get(DIAG_WRAPPER_REMOTE),
        "postinit_sha256": ctx["fs_info"]["hashes"].get(POSTINIT_REMOTE),
        "ro_admin_group_id": ctx["mw"]["ro_group"]["id"],
        "ro_admin_group_gid": ctx["mw"]["ro_group"]["gid"],
    }
    print(json.dumps(summary, indent=2, ensure_ascii=False))
    return 0 if not drift else 1


def do_apply(host: str) -> int:
    changes: list[str] = []
    expected_pubkey = load_expected_sshpubkey()
    wrapper_bytes = WRAPPER_LOCAL.read_bytes()
    expected_wrapper_sha = hashlib.sha256(wrapper_bytes).hexdigest()

    # Step 1: Verify existing parent chain (/ -> /mnt -> /mnt/stripe) before touching filesystem
    fs_info = inspect_remote_fs(host)
    for base in ("/", "/mnt", "/mnt/stripe"):
        meta = fs_info["paths"].get(base, {"exists": False})
        if not meta.get("exists") or meta["uid"] != 0 or meta["gid"] != 0 or (meta["mode"] & 0o022) != 0:
            raise RuntimeError(f"Unsafe base directory {base}: {meta}")

    need_fs_install = (
        not fs_info["paths"].get(DIAG_BIN_DIR, {}).get("exists")
        or not fs_info["paths"].get(DIAG_HOMES_DIR, {}).get("exists")
        or fs_info["hashes"].get(DIAG_WRAPPER_REMOTE) != expected_wrapper_sha
        or bool(check_ancestor_chain(fs_info, require_all_exist=True))
    )
    if need_fs_install:
        py = r"""
import base64, hashlib, json, os, sys
req = json.loads(sys.stdin.read())
for d in (req["bin_dir"], req["homes_dir"]):
    os.makedirs(d, mode=0o755, exist_ok=True)
    os.chown(d, 0, 0)
    os.chmod(d, 0o755)
raw = base64.b64decode(req["wrapper_b64"])
dst = req["wrapper_path"]
tmp = dst + ".tmp"
with open(tmp, "wb") as f:
    f.write(raw)
os.chown(tmp, 0, 0)
os.chmod(tmp, 0o755)
os.replace(tmp, dst)
actual = hashlib.sha256(open(dst, "rb").read()).hexdigest()
if actual != req["expected_sha"]:
    raise SystemExit(f"sha mismatch after install: {actual}")
print("FS_INSTALLED_OK")
"""
        proc = ssh_run_py(
            host,
            py,
            {
                "bin_dir": DIAG_BIN_DIR,
                "homes_dir": DIAG_HOMES_DIR,
                "wrapper_path": DIAG_WRAPPER_REMOTE,
                "wrapper_b64": base64.b64encode(wrapper_bytes).decode("ascii"),
                "expected_sha": expected_wrapper_sha,
            },
            sudo=True,
        )
        if proc.returncode != 0:
            raise RuntimeError(f"Step 1 wrapper install failed: {proc.stderr.strip()}")
        changes.append("install_root_probe_and_dirs")

    # Re-verify full root:root 0755 ancestor chain before touching middleware
    fs_after = inspect_remote_fs(host)
    chain_issues = check_ancestor_chain(fs_after, require_all_exist=True)
    if chain_issues:
        raise RuntimeError(f"Unsafe path chain after Step 1: {chain_issues}")

    # Step 2: Middleware group & user (only after wrapper exists with +x)
    mw = query_middleware_state(host)
    ro_group_id = mw["ro_group"]["id"]

    dg = mw["diag_group"]
    if dg is None:
        dg_id = midclt_call(host, "group.create", {"name": DIAG_GROUP, "smb": False})
        changes.append(f"create_group:{DIAG_GROUP}(id={dg_id})")
        mw = query_middleware_state(host)
        dg = mw["diag_group"]
    elif dg.get("smb") is not False:
        midclt_call(host, "group.update", dg["id"], {"smb": False})
        changes.append(f"update_group:{DIAG_GROUP}(smb=false)")

    assert dg is not None
    du = mw["diag_user"]
    desired_user_fields = {
        "group": dg["id"],
        "groups": [ro_group_id],
        "home": DIAG_HOME_REMOTE,
        "shell": "/usr/bin/bash",
        "password_disabled": True,
        "ssh_password_enabled": False,
        "smb": False,
        "sshpubkey": expected_pubkey,
        "sudo_commands": [],
        "sudo_commands_nopasswd": [SUDO_NOPASSWD_CMD],
    }

    if du is None:
        create_payload = {
            "username": DIAG_USER,
            "full_name": DIAG_FULL_NAME,
            "group_create": False,
            "home_create": True,
            "home_mode": "700",
            **desired_user_fields,
            # TrueNAS user.create with home_create=True takes the parent directory
            # and automatically creates <home>/<username>.
            "home": DIAG_HOMES_DIR,
        }
        uid_id = midclt_call(host, "user.create", create_payload)
        changes.append(f"create_user:{DIAG_USER}(id={uid_id})")
    else:
        patch: dict[str, object] = {}
        if (du.get("group") or {}).get("id") != dg["id"]:
            patch["group"] = dg["id"]
        if sorted(du.get("groups") or []) != [ro_group_id]:
            patch["groups"] = [ro_group_id]
        if du.get("home") != DIAG_HOME_REMOTE:
            patch["home"] = DIAG_HOME_REMOTE
            patch["home_mode"] = "700"
        if du.get("shell") != "/usr/bin/bash":
            patch["shell"] = "/usr/bin/bash"
        if du.get("password_disabled") is not True:
            patch["password_disabled"] = True
        if du.get("ssh_password_enabled") is not False:
            patch["ssh_password_enabled"] = False
        if du.get("smb") is not False:
            patch["smb"] = False
        if (du.get("sshpubkey") or "").strip() != expected_pubkey:
            patch["sshpubkey"] = expected_pubkey
        if list(du.get("sudo_commands") or []) != []:
            patch["sudo_commands"] = []
        if list(du.get("sudo_commands_nopasswd") or []) != [SUDO_NOPASSWD_CMD]:
            patch["sudo_commands_nopasswd"] = [SUDO_NOPASSWD_CMD]

        if patch:
            midclt_call(host, "user.update", du["id"], patch)
            changes.append(f"update_user:{DIAG_USER}({','.join(sorted(patch.keys()))})")

    drift, _ = compute_drift(host)
    summary = {
        "mode": "apply",
        "host": host,
        "changes_count": len(changes),
        "changes": changes,
        "post_apply_drift_count": len(drift),
        "post_apply_drift": drift,
    }
    print(json.dumps(summary, indent=2, ensure_ascii=False))
    return 0 if not drift else 1


def do_remove(host: str) -> int:
    changes: list[str] = []
    mw = query_middleware_state(host)
    du = mw["diag_user"]
    if du is not None:
        midclt_call(host, "user.delete", du["id"], {"delete_group": False})
        changes.append(f"delete_user:{DIAG_USER}(id={du['id']})")
    dg = mw["diag_group"]
    if dg is not None:
        midclt_call(host, "group.delete", dg["id"], {"delete_users": False})
        changes.append(f"delete_group:{DIAG_GROUP}(id={dg['id']})")

    py = r"""
import json, os, shutil, sys
req = json.loads(sys.stdin.read())
removed = []
if os.path.exists(req["wrapper"]):
    os.unlink(req["wrapper"])
    removed.append(req["wrapper"])
if os.path.isdir(req["home"]):
    shutil.rmtree(req["home"])
    removed.append(req["home"])
for d in (req["bin_dir"], req["homes_dir"]):
    if os.path.isdir(d) and not os.listdir(d):
        os.rmdir(d)
        removed.append(d)
print(json.dumps(removed))
"""
    proc = ssh_run_py(
        host,
        py,
        {
            "wrapper": DIAG_WRAPPER_REMOTE,
            "home": DIAG_HOME_REMOTE,
            "bin_dir": DIAG_BIN_DIR,
            "homes_dir": DIAG_HOMES_DIR,
        },
        sudo=True,
    )
    if proc.returncode != 0:
        raise RuntimeError(f"Filesystem cleanup failed: {proc.stderr.strip()}")
    removed = json.loads(proc.stdout)
    changes.extend([f"rm:{p}" for p in removed])
    print(json.dumps({"mode": "remove", "host": host, "changes": changes}, indent=2, ensure_ascii=False))
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(description="Provision/check TrueNAS diag-ro read-only identity")
    group = ap.add_mutually_exclusive_group(required=True)
    group.add_argument("--check", action="store_true", help="Read-only drift & security chain verification")
    group.add_argument("--apply", action="store_true", help="Idempotently apply wrapper, group, and user")
    group.add_argument("--remove", action="store_true", help="Remove diag-ro user, group, and wrapper (rollback)")
    ap.add_argument("--host", default=DEFAULT_HOST, help=f"SSH target for TrueNAS admin (default: {DEFAULT_HOST})")
    args = ap.parse_args()

    if args.check:
        return do_check(args.host)
    if args.apply:
        return do_apply(args.host)
    if args.remove:
        return do_remove(args.host)
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
