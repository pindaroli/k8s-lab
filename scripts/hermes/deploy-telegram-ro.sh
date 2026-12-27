#!/usr/bin/env bash
# GitOps deploy & drift check for Hermes Profile Distribution `telegram-ro`.
# Implements Invariant I1 & I6:
# - Always runs Hermes CLI as runtime user `hermes` (uid=1000), never root.
# - Prunes retired top-level entries in scripts/ and skills/ (Hermes _merge_dir does not delete).
# - Performs idempotent one-time atomic migration diag/ -> diag/truenas/ outside tick windows.
# - `--check` verifies SHA-256 of all distributed files, normalized JOB_DEFINITION_FIELDS in
#   cron/jobs.json, 0 orphans in cron/scripts/skills, and 0 files owned by uid != 1000.

set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DIST_SRC="${SCRIPT_DIR}/telegram-ro"
SSH_HOST="mcp-host"
REMOTE_DIST_DIR="/opt/hermes/dist/telegram-ro"
REMOTE_PROFILE_DIR="/opt/hermes/HermesMain/profiles/telegram-ro"
CONTAINER_DIST_DIR="/opt/dist/telegram-ro"
CONTAINER_NAME="hermes-main"
PROFILE_NAME="telegram-ro"
MODE=""

usage() {
  echo "Usage: $0 (--check | --apply) [--host <ssh-host>]" >&2
  exit 2
}

while [ $# -gt 0 ]; do
  case "$1" in
    --check) MODE="check" ;;
    --apply) MODE="apply" ;;
    --host) shift; SSH_HOST="${1:-}" ;;
    -h|--help) usage ;;
    *) echo "Unknown arg: $1" >&2; usage ;;
  esac
  shift
done

[ -n "$MODE" ] || usage
[ -d "$DIST_SRC" ] || { echo "Distribution source not found: $DIST_SRC" >&2; exit 1; }

build_manifest_json() {
  python3 - "$DIST_SRC" <<'PYEOF'
import hashlib, json, os, sys
from pathlib import Path

root = Path(sys.argv[1])
files = {}
top_scripts = set()
top_skills = set()

for rel_top in ("SOUL.md", "config.yaml"):
    p = root / rel_top
    if p.is_file():
        files[rel_top] = hashlib.sha256(p.read_bytes()).hexdigest()

for sub, top_set in (("scripts", top_scripts), ("skills", top_skills)):
    base = root / sub
    if not base.is_dir():
        continue
    for entry in base.iterdir():
        if entry.name == "__pycache__" or entry.name.startswith("."):
            continue
        top_set.add(entry.name)
    for dirpath, dirnames, filenames in os.walk(base):
        dirnames[:] = [d for d in dirnames if d != "__pycache__" and not d.startswith(".")]
        for fn in filenames:
            if fn.endswith(".pyc") or fn.startswith("."):
                continue
            full = Path(dirpath) / fn
            rel = full.relative_to(root).as_posix()
            files[rel] = hashlib.sha256(full.read_bytes()).hexdigest()

jobs_data = json.loads((root / "cron" / "jobs.json").read_text(encoding="utf-8"))
dist_yaml_text = (root / "distribution.yaml").read_text(encoding="utf-8")
print(json.dumps({
    "files": files,
    "top_scripts": sorted(top_scripts),
    "top_skills": sorted(top_skills),
    "jobs": jobs_data.get("jobs", []),
    "distribution_yaml": dist_yaml_text,
}, ensure_ascii=False))
PYEOF
}

do_check() {
  local expected_b64
  expected_b64="$(build_manifest_json | base64 | tr -d '\n')"

  ssh -o BatchMode=yes "$SSH_HOST" "python3 - '$REMOTE_PROFILE_DIR'" <<PYEOF
import base64, hashlib, json, os, pwd, sys
from pathlib import Path

profile_dir = Path(sys.argv[1])
expected = json.loads(base64.b64decode("${expected_b64}").decode("utf-8"))

JOB_DEF_FIELDS = frozenset({
    "grace_minutes", "skill", "reasoning_effort", "deliver", "wrap_response",
    "model", "schedule", "prompt", "monitor_script", "monitor_url", "catch_up",
    "skills", "base_url", "timezone", "schedule_display", "no_agent",
    "failure_deliver", "script", "attach_to_session", "workdir", "provider",
    "jitter_seconds", "context_from", "origin", "name", "enabled_toolsets",
})

drift = []
orphans = []

# 1. SHA-256 check for all distributed files (SOUL.md, config.yaml, scripts/**, skills/**)
for rel, exp_sha in sorted(expected["files"].items()):
    live_path = profile_dir / rel
    if not live_path.is_file():
        drift.append(f"missing: {rel}")
        continue
    actual_sha = hashlib.sha256(live_path.read_bytes()).hexdigest()
    if actual_sha != exp_sha:
        drift.append(f"sha256_mismatch: {rel} (live={actual_sha[:12]} expected={exp_sha[:12]})")

# 1b. Semantic check for distribution.yaml (Hermes write_manifest adds runtime installed_at/updated_at)
live_dist_path = profile_dir / "distribution.yaml"
if not live_dist_path.is_file():
    drift.append("missing: distribution.yaml")
else:
    import subprocess
    py_cmp = (
        "import json, sys, yaml\n"
        "req = json.loads(sys.stdin.read())\n"
        "def norm(d):\n"
        "    d = dict(d or {})\n"
        "    d.pop('installed_at', None)\n"
        "    d.pop('updated_at', None)\n"
        "    if 'version' in d: d['version'] = str(d['version'])\n"
        "    if 'env_requires' in d:\n"
        "        d['env_requires'] = [{'name': e['name'], 'description': e.get('description', ''), 'required': bool(e.get('required', True))} for e in d['env_requires']]\n"
        "    return d\n"
        "exp = norm(yaml.safe_load(req['exp']))\n"
        "live = norm(yaml.safe_load(req['live']))\n"
        "print(json.dumps({'equal': exp == live, 'exp': exp, 'live': live}))\n"
    )
    p_cmp = subprocess.run(
        ["docker", "exec", "-i", "-u", "hermes", "hermes-main", "python3", "-c", py_cmp],
        input=json.dumps({"exp": expected["distribution_yaml"], "live": live_dist_path.read_text(encoding="utf-8")}),
        capture_output=True, text=True, check=False,
    )
    if p_cmp.returncode != 0:
        drift.append(f"distribution.yaml compare error: {p_cmp.stderr.strip()}")
    else:
        cmp_res = json.loads(p_cmp.stdout)
        if not cmp_res.get("equal"):
            drift.append("semantic_mismatch: distribution.yaml")

# 2. Orphans in scripts/ (top-level & nested, excluding __pycache__ and dotfiles)
expected_rel_set = set(expected["files"].keys())
scripts_dir = profile_dir / "scripts"
if scripts_dir.is_dir():
    for entry in sorted(scripts_dir.iterdir()):
        if entry.name == "__pycache__" or entry.name.startswith("."):
            continue
        if entry.name not in set(expected["top_scripts"]):
            orphans.append(f"scripts/{entry.name}")
    for dirpath, dirnames, filenames in os.walk(scripts_dir):
        dirnames[:] = [d for d in dirnames if d != "__pycache__" and not d.startswith(".")]
        for fn in filenames:
            if fn.endswith(".pyc") or fn.startswith("."):
                continue
            rel = (Path(dirpath) / fn).relative_to(profile_dir).as_posix()
            if rel not in expected_rel_set:
                orphans.append(rel)

# 3. Orphans in skills/ (excluding dotfiles and Hermes category artifacts containing only DESCRIPTION.md)
def is_hermes_category_artifact(p):
    if not p.is_dir() or p.is_symlink():
        return False
    try:
        entries = list(p.iterdir())
    except OSError:
        return False
    return len(entries) == 1 and entries[0].name == "DESCRIPTION.md" and entries[0].is_file()

skills_dir = profile_dir / "skills"
if skills_dir.is_dir():
    artifact_dirs = set()
    for entry in sorted(skills_dir.iterdir()):
        if entry.name.startswith(".") or entry.name == "__pycache__":
            continue
        if is_hermes_category_artifact(entry):
            artifact_dirs.add(entry.name)
            continue
        if entry.name not in set(expected["top_skills"]):
            orphans.append(f"skills/{entry.name}")
    for dirpath, dirnames, filenames in os.walk(skills_dir):
        if Path(dirpath) == skills_dir:
            dirnames[:] = [
                d for d in dirnames
                if d != "__pycache__" and not d.startswith(".") and d not in artifact_dirs
            ]
        else:
            dirnames[:] = [d for d in dirnames if d != "__pycache__" and not d.startswith(".")]
        for fn in filenames:
            if fn.endswith(".pyc") or fn.startswith("."):
                continue
            rel = (Path(dirpath) / fn).relative_to(profile_dir).as_posix()
            if rel not in expected_rel_set:
                orphans.append(rel)

# 4. Normalized JOB_DEFINITION_FIELDS comparison in cron/jobs.json + orphan jobs
live_jobs_path = profile_dir / "cron" / "jobs.json"
if not live_jobs_path.is_file():
    drift.append("missing: cron/jobs.json")
else:
    live_jobs_raw = json.loads(live_jobs_path.read_text(encoding="utf-8")).get("jobs", [])
    live_by_id = {j["id"]: j for j in live_jobs_raw if isinstance(j, dict) and "id" in j}
    exp_by_id = {j["id"]: j for j in expected["jobs"]}

    for jid in sorted(set(live_by_id.keys()) - set(exp_by_id.keys())):
        orphans.append(f"cron/job:{jid}")
    for jid, exp_j in sorted(exp_by_id.items()):
        if jid not in live_by_id:
            drift.append(f"cron/job_missing:{jid}")
            continue
        live_j = live_by_id[jid]
        for field in sorted(JOB_DEF_FIELDS):
            exp_val = exp_j.get(field)
            live_val = live_j.get(field)
            if exp_val != live_val:
                drift.append(f"cron/job:{jid}.{field} live={live_val!r} expected={exp_val!r}")

# 5. Ownership check (all files under profile_dir must belong to uid 1000 / olindo)
olindo_uid = pwd.getpwnam("olindo").pw_uid
wrong_owner = []
for dirpath, dirnames, filenames in os.walk(profile_dir):
    for name in dirnames + filenames:
        p = Path(dirpath) / name
        try:
            st = os.lstat(p)
            if st.st_uid != olindo_uid:
                wrong_owner.append(f"{p.relative_to(profile_dir)} (uid={st.st_uid})")
        except OSError:
            pass

# 6. Check legacy root diag/ files migrated to diag/truenas/
diag_root = profile_dir / "diag"
unmigrated_diag = []
if diag_root.is_dir():
    for p in sorted(diag_root.iterdir()):
        if p.name == "state.json" or (p.name.startswith("history-") and p.name.endswith(".jsonl")):
            unmigrated_diag.append(f"diag/{p.name}")

summary = {
    "mode": "check",
    "profile": str(profile_dir),
    "drift_count": len(drift),
    "drift": drift,
    "orphan_count": len(orphans),
    "orphans": orphans,
    "wrong_owner_count": len(wrong_owner),
    "wrong_owner": wrong_owner[:20],
    "unmigrated_diag": unmigrated_diag,
}
print(json.dumps(summary, indent=2, ensure_ascii=False))
ok = (len(drift) == 0 and len(orphans) == 0 and len(wrong_owner) == 0 and len(unmigrated_diag) == 0)
sys.exit(0 if ok else 1)
PYEOF
}

do_apply() {
  echo "[deploy] 1. Syncing distribution to ${SSH_HOST}:${REMOTE_DIST_DIR}/"
  ssh -o BatchMode=yes "$SSH_HOST" "mkdir -p '${REMOTE_DIST_DIR}'"
  rsync -a --delete --checksum \
    --exclude='legacy/' \
    --exclude='tests/' \
    --exclude='__pycache__/' \
    --exclude='*.pyc' \
    --chmod=Du=rwx,Dg=rx,Do=rx,Fu=rw,Fg=r,Fo=r \
    -e "ssh -o BatchMode=yes" \
    "${DIST_SRC}/" "${SSH_HOST}:${REMOTE_DIST_DIR}/"

  echo "[deploy] 2. Applying Hermes Profile Distribution as user hermes (uid=1000)"
  ssh -o BatchMode=yes "$SSH_HOST" "
    set -euo pipefail
    if [ ! -f '${REMOTE_PROFILE_DIR}/distribution.yaml' ]; then
      echo '[deploy] First install: hermes profile install ${CONTAINER_DIST_DIR} --force -y'
      docker exec -u hermes '${CONTAINER_NAME}' hermes profile install '${CONTAINER_DIST_DIR}' --force -y
    else
      echo '[deploy] Update: hermes profile update ${PROFILE_NAME} --force-config -y'
      docker exec -u hermes '${CONTAINER_NAME}' hermes profile update '${PROFILE_NAME}' --force-config -y
    fi
  "

  echo "[deploy] 3. Pruning retired entries in scripts/ and skills/"
  local expected_b64
  expected_b64="$(build_manifest_json | base64 | tr -d '\n')"
  ssh -o BatchMode=yes "$SSH_HOST" "python3 - '$REMOTE_PROFILE_DIR'" <<PYEOF
import base64, json, os, shutil, sys
from pathlib import Path

profile_dir = Path(sys.argv[1])
expected = json.loads(base64.b64decode("${expected_b64}").decode("utf-8"))
expected_rel_set = set(expected["files"].keys())
removed = []

def is_hermes_category_artifact(p):
    if not p.is_dir() or p.is_symlink():
        return False
    try:
        entries = list(p.iterdir())
    except OSError:
        return False
    return len(entries) == 1 and entries[0].name == "DESCRIPTION.md" and entries[0].is_file()

def prune_nested(base_dir, skip_top=None):
    skip_top = skip_top or set()
    for dirpath, dirnames, filenames in os.walk(base_dir, topdown=False):
        dp = Path(dirpath)
        rel_parts = dp.relative_to(base_dir).parts
        if rel_parts and (rel_parts[0] == "__pycache__" or rel_parts[0].startswith(".") or rel_parts[0] in skip_top):
            continue
        for fn in filenames:
            if fn.endswith(".pyc") or fn.startswith("."):
                continue
            full = dp / fn
            rel = full.relative_to(profile_dir).as_posix()
            if rel not in expected_rel_set:
                full.unlink()
                removed.append(rel)
        if dp != base_dir and dp.is_dir():
            try:
                if not any(dp.iterdir()):
                    dp.rmdir()
                    removed.append(dp.relative_to(profile_dir).as_posix())
            except OSError:
                pass

scripts_dir = profile_dir / "scripts"
if scripts_dir.is_dir():
    allowed_top = set(expected["top_scripts"]) | {"__pycache__"}
    for entry in sorted(scripts_dir.iterdir()):
        if entry.name.startswith(".") or entry.name in allowed_top:
            continue
        if entry.is_dir() and not entry.is_symlink():
            shutil.rmtree(entry)
        else:
            entry.unlink()
        removed.append(f"scripts/{entry.name}")
    prune_nested(scripts_dir)

skills_dir = profile_dir / "skills"
if skills_dir.is_dir():
    allowed_skills = set(expected["top_skills"]) | {"__pycache__"}
    artifact_dirs = set()
    for entry in sorted(skills_dir.iterdir()):
        if entry.name.startswith("."):
            continue
        if is_hermes_category_artifact(entry):
            artifact_dirs.add(entry.name)
            continue
        if entry.name in allowed_skills:
            continue
        if entry.is_dir() and not entry.is_symlink():
            shutil.rmtree(entry)
        else:
            entry.unlink()
        removed.append(f"skills/{entry.name}")
    prune_nested(skills_dir, skip_top=artifact_dirs)

print(f"[deploy] Pruned {len(removed)} retired entries: {removed}")
PYEOF

  echo "[deploy] 4. Checking one-time idempotent diag/ -> diag/truenas/ migration"
  ssh -o BatchMode=yes "$SSH_HOST" "
    set -euo pipefail
    DIAG_ROOT='${REMOTE_PROFILE_DIR}/diag'
    NEED_MIG=0
    if [ -f \"\${DIAG_ROOT}/state.json\" ] || compgen -G \"\${DIAG_ROOT}/history-*.jsonl\" >/dev/null; then
      NEED_MIG=1
    fi
    if [ \"\$NEED_MIG\" -eq 1 ]; then
      MIN=\$(date +%M)
      MIN_NUM=\$((10#\$MIN))
      if { [ \"\$MIN_NUM\" -ge 8 ] && [ \"\$MIN_NUM\" -le 10 ]; } || { [ \"\$MIN_NUM\" -ge 38 ] && [ \"\$MIN_NUM\" -le 40 ]; }; then
        echo \"[deploy] Refusing diag/ migration during tick window (minute \$MIN). Retry outside :08-:10 / :38-:40.\" >&2
        exit 1
      fi
      echo '[deploy] Pausing cron jobs before atomic diag/ -> diag/truenas/ migration...'
      docker exec -u hermes '${CONTAINER_NAME}' hermes -p '${PROFILE_NAME}' cron pause 2d3c6750ed00 || true
      docker exec -u hermes '${CONTAINER_NAME}' hermes -p '${PROFILE_NAME}' cron pause 33b32262b297 || true
      mkdir -p \"\${DIAG_ROOT}/truenas\"
      shopt -s nullglob
      for f in \"\${DIAG_ROOT}\"/history-*.jsonl \"\${DIAG_ROOT}/state.json\"; do
        [ -e \"\$f\" ] && mv \"\$f\" \"\${DIAG_ROOT}/truenas/\"
      done
      touch \"\${DIAG_ROOT}/.diag.lock\"
      echo '[deploy] Resuming cron jobs after migration...'
      docker exec -u hermes '${CONTAINER_NAME}' hermes -p '${PROFILE_NAME}' cron resume 2d3c6750ed00
      docker exec -u hermes '${CONTAINER_NAME}' hermes -p '${PROFILE_NAME}' cron resume 33b32262b297
      echo '[deploy] Migration diag/ -> diag/truenas/ completed.'
    else
      mkdir -p \"\${DIAG_ROOT}/truenas\"
      touch \"\${DIAG_ROOT}/.diag.lock\"
      echo '[deploy] diag/truenas/ already migrated (no-op).'
    fi
  "

  echo "[deploy] 5. Post-apply drift verification (--check)"
  do_check
}

if [ "$MODE" = "check" ]; then
  do_check
else
  do_apply
fi
