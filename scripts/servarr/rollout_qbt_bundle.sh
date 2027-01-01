#!/usr/bin/env bash
# Rollout guidato qbt-config-bundle (qb-fw e qbittorrent)
# @requires: darwin
set -euo pipefail

# Anti-container guard (must run exclusively from Mac Studio CLI)
if [[ -f /.dockerenv ]] || [[ -f /run/.containerenv ]]; then
    echo "[FATAL] rollout_qbt_bundle.sh cannot be executed inside a container!" >&2
    exit 1
fi

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ROOT_DIR="$(cd "$SCRIPT_DIR/../.." && pwd)"
cd "$ROOT_DIR" || exit 1

QB_FW_HOST="${QB_FW_HOST:-olindo@10.10.20.10}"
QB_FW_DIR="/opt/qb-fw"
COMPOSE_FILE="docker/qb-fw/docker-compose.yaml"
VALUES_FILE="servarr/arr-values.yaml"
VERSION_FILE="docker/qbt-config-bundle/VERSION"
GHCR_REPO="pindaroli/qbt-config-bundle"
GHCR_IMAGE="ghcr.io/${GHCR_REPO}"
CHART_PATH="../pindaroli-arr-helm/charts/servarr"

ACTION="status"
TARGET=""
REQUESTED_TAG=""
ASSUME_YES=false

usage() {
    cat <<'EOF'
rollout_qbt_bundle.sh — Gestione e rollout dichiarativo di qbt-config-bundle (qb-fw & servarr-qbittorrent)

UTILIZZO:
  scripts/servarr/rollout_qbt_bundle.sh                    # Default: --status (read-only)
  scripts/servarr/rollout_qbt_bundle.sh --status           # Confronta VERSION, GHCR, qb-fw e servarr-qbittorrent
  scripts/servarr/rollout_qbt_bundle.sh --sync-env         # Proietta /opt/qb-fw/init.env (600) da SOPS via SSH stdin
  scripts/servarr/rollout_qbt_bundle.sh --target qb-fw [--tag X.Y.Z]
  scripts/servarr/rollout_qbt_bundle.sh --target qb [--tag X.Y.Z]
  scripts/servarr/rollout_qbt_bundle.sh --mode canary [--tag X.Y.Z] [--yes]
EOF
}

while [[ $# -gt 0 ]]; do
    case "$1" in
        --status)
            ACTION="status"
            shift
            ;;
        --sync-env)
            ACTION="sync-env"
            shift
            ;;
        --mode)
            if [[ "${2:-}" != "canary" ]]; then
                echo "[ERROR] Unsupported --mode value: '${2:-}' (expected: canary)" >&2
                exit 1
            fi
            ACTION="canary"
            shift 2
            ;;
        --target)
            TARGET="${2:-}"
            if [[ "$TARGET" != "qb-fw" && "$TARGET" != "qb" ]]; then
                echo "[ERROR] Unsupported --target value: '$TARGET' (expected: qb-fw | qb)" >&2
                exit 1
            fi
            ACTION="target"
            shift 2
            ;;
        --tag)
            REQUESTED_TAG="${2:-}"
            if [[ -z "$REQUESTED_TAG" ]]; then
                echo "[ERROR] --tag requires a SemVer value (e.g. 1.0.1)" >&2
                exit 1
            fi
            shift 2
            ;;
        --yes|-y)
            ASSUME_YES=true
            shift
            ;;
        -h|--help)
            usage
            exit 0
            ;;
        *)
            echo "[ERROR] Unknown argument: $1" >&2
            usage >&2
            exit 1
            ;;
    esac
done

read_local_version() {
    tr -d ' \t\n\r' < "$VERSION_FILE"
}

extract_compose_tag() {
    sed -nE "s|.*${GHCR_IMAGE}:([^[:space:]\"']+).*|\1|p" "$COMPOSE_FILE" | head -n 1
}

extract_values_tag() {
    sed -nE "s|.*${GHCR_IMAGE}:([^[:space:]\"']+).*|\1|p" "$VALUES_FILE" | head -n 1
}

check_ghcr_tag() {
    local tag="$1"
    local token code
    token="$(curl -fsS "https://ghcr.io/token?service=ghcr.io&scope=repository:${GHCR_REPO}:pull" \
        | python3 -c "import sys,json; print(json.load(sys.stdin).get('token',''))" 2>/dev/null || true)"
    if [[ -z "$token" ]]; then
        echo "TOKEN_ERR"
        return 1
    fi
    code="$(curl -sS -o /dev/null -w '%{http_code}' -I \
        -H "Authorization: Bearer ${token}" \
        -H "Accept: application/vnd.oci.image.index.v1+json, application/vnd.docker.distribution.manifest.v2+json, application/vnd.oci.image.manifest.v1+json" \
        "https://ghcr.io/v2/${GHCR_REPO}/manifests/${tag}" 2>/dev/null || echo "000")"
    echo "$code"
    [[ "$code" == "200" ]]
}

detect_lab_mode() {
    local raw
    raw="$("$ROOT_DIR/scripts/infrastructure/lab_mode_status.sh" --raw 2>/dev/null | tail -n 1 | tr -d '[:space:]' || true)"
    echo "${raw:-UNKNOWN}"
}

get_live_qbfw_tag() {
    ssh -o BatchMode=yes "$QB_FW_HOST" "docker inspect -f '{{.Config.Image}}' qb-fw-init 2>/dev/null || echo MISSING" \
        | sed -nE "s|.*${GHCR_IMAGE}:(.+)|\1|p; s|^(MISSING)$|\1|p" | head -n 1
}

get_live_qb_tag() {
    kubectl -n arr get deploy servarr-qbittorrent \
        -o jsonpath='{.spec.template.spec.initContainers[?(@.name=="qbt-config-bundle")].image}' 2>/dev/null \
        | sed -nE "s|.*${GHCR_IMAGE}:(.+)|\1|p" || true
}

require_clean_git_for_files() {
    local file
    for file in "$@"; do
        if [[ -n "$(git status --porcelain -- "$file")" ]]; then
            echo "[ERROR] Working tree not clean for '$file'. Commit or stash changes before bumping tag." >&2
            exit 1
        fi
    done
}

bump_tag_in_file() {
    local file="$1"
    local new_tag="$2"
    python3 - "$file" "$GHCR_IMAGE" "$new_tag" <<'PY'
import re, sys
from pathlib import Path

path = Path(sys.argv[1])
image = re.escape(sys.argv[2])
new_tag = sys.argv[3]
text = path.read_text(encoding="utf-8")
updated, count = re.subn(rf"({image}:)([^\s\"']+)", rf"\g<1>{new_tag}", text)
if count != 1:
    raise SystemExit(f"[ERROR] Expected 1 occurrence of {sys.argv[2]} in {path}, found {count}")
path.write_text(updated, encoding="utf-8")
PY
}

sync_init_env() {
    echo "[INFO] Projecting ${QB_FW_DIR}/init.env (0600) from SOPS to ${QB_FW_HOST} via SSH stdin..."
    python3 - "$QB_FW_HOST" "$QB_FW_DIR" <<'PY'
import json, subprocess, sys

host, remote_dir = sys.argv[1], sys.argv[2]
api = json.loads(subprocess.check_output(["sops", "-d", "--output-type", "json", "secrets-sops/servarr-api-keys.enc.yaml"]))["stringData"]
smtp = json.loads(subprocess.check_output(["sops", "-d", "--output-type", "json", "secrets-sops/smtp-creds.enc.yaml"]))["stringData"]

pairs = [
    ("PROWLARR_API_KEY", api["prowlarr-api-key"]),
    ("SMTP_HOST", smtp["smtp-host"]),
    ("SMTP_PORT", str(smtp["smtp-port"])),
    ("SMTP_USER", smtp["smtp-user"]),
    ("SMTP_PASS", smtp["smtp-pass"]),
    ("SMTP_FROM", smtp["smtp-from"]),
]
for k, v in pairs:
    if "\n" in v or "\r" in v:
        raise SystemExit(f"[ERROR] Invalid newline in secret {k}")

payload = "\n".join(f"{k}={v}" for k, v in pairs) + "\n"
cmd = [
    "ssh", "-o", "BatchMode=yes", host,
    f"umask 077 && cat > {remote_dir}/init.env && chmod 600 {remote_dir}/init.env && stat -c '%a %U:%G %n' {remote_dir}/init.env"
]
res = subprocess.run(cmd, input=payload.encode("utf-8"), check=True, capture_output=True)
print("[OK]", res.stdout.decode().strip())
PY
}

do_status() {
    local local_ver compose_tag values_tag ghcr_code qbfw_live qb_live lab_mode
    local_ver="$(read_local_version)"
    compose_tag="$(extract_compose_tag)"
    values_tag="$(extract_values_tag)"
    ghcr_code="$(check_ghcr_tag "$local_ver" || true)"
    qbfw_live="$(get_live_qbfw_tag || echo "UNREACHABLE")"
    lab_mode="$(detect_lab_mode)"
    if [[ "$lab_mode" == "OFF" ]]; then
        qb_live="OFF(skipped)"
    else
        qb_live="$(get_live_qb_tag)"
        qb_live="${qb_live:-MISSING}"
    fi

    echo "=== qbt-config-bundle status ==="
    echo "  VERSION (git):          ${local_ver}"
    echo "  GHCR OCI v2 (${local_ver}):   HTTP ${ghcr_code}"
    echo "  compose tag (qb-fw):    ${compose_tag:-MISSING}"
    echo "  values tag (qb):        ${values_tag:-MISSING}"
    echo "  live qb-fw (VM 101):    ${qbfw_live}"
    echo "  live servarr-qb (K8s):  ${qb_live}"
    echo "  lab mode:               ${lab_mode}"

    if [[ "$qbfw_live" != "$qb_live" && "$qb_live" != "OFF(skipped)" ]]; then
        echo "  [WARN] Split-state detected: qb-fw=${qbfw_live} vs servarr-qb=${qb_live}"
    elif [[ "$qbfw_live" == "$local_ver" && ( "$qb_live" == "$local_ver" || "$qb_live" == "OFF(skipped)" ) ]]; then
        echo "  [OK] All active targets aligned on ${local_ver}"
    fi
}

rollout_qb_fw() {
    local tag="$1"
    echo "[INFO] Checking GHCR OCI v2 for ${GHCR_IMAGE}:${tag}..."
    local code
    code="$(check_ghcr_tag "$tag" || true)"
    if [[ "$code" != "200" ]]; then
        echo "[ERROR] Tag ${tag} not available anonymously on GHCR (HTTP ${code}). Aborting." >&2
        exit 1
    fi

    echo "[INFO] Syncing ${COMPOSE_FILE} to ${QB_FW_HOST}:${QB_FW_DIR}/docker-compose.yaml..."
    scp -o BatchMode=yes "$COMPOSE_FILE" "${QB_FW_HOST}:${QB_FW_DIR}/docker-compose.yaml"

    echo "[INFO] Executing stop-before-init rollout on qb-fw (${tag})..."
    ssh -o BatchMode=yes "$QB_FW_HOST" "
        set -euo pipefail
        cd ${QB_FW_DIR}
        docker compose pull qb-fw-init
        docker compose stop qb-fw
        docker compose up -d --force-recreate qb-fw-init qb-fw
        for i in \$(seq 1 20); do
            st=\$(docker inspect -f '{{.State.Health.Status}}' qb-fw)
            [ \"\$st\" = 'healthy' ] && break
            sleep 3
        done
        rc=\$(docker inspect -f '{{.State.ExitCode}}' qb-fw-init)
        test \"\$rc\" = '0'
        unauth=\$(curl -sS -o /dev/null -w '%{http_code}' http://127.0.0.1:8085/api/v2/app/preferences)
        echo \"[GATE qb-fw] init_exit=\$rc unauth_http=\$unauth health=\$(docker inspect -f '{{.State.Health.Status}}' qb-fw)\"
        test \"\$unauth\" = '403'
        docker logs qb-fw-init | tail -n 5
    "
}

rollout_qb() {
    local tag="$1"
    local lab_mode
    lab_mode="$(detect_lab_mode)"
    if [[ "$lab_mode" == "OFF" ]]; then
        echo "[WARN] Lab is currently in OFF mode (talos-truenas powered down)."
        echo "       Resume later when lab is ECO/FULL with:"
        echo "       scripts/servarr/rollout_qbt_bundle.sh --target qb"
        return 0
    fi

    echo "[INFO] Checking GHCR OCI v2 for ${GHCR_IMAGE}:${tag}..."
    local code
    code="$(check_ghcr_tag "$tag" || true)"
    if [[ "$code" != "200" ]]; then
        echo "[ERROR] Tag ${tag} not available anonymously on GHCR (HTTP ${code}). Aborting." >&2
        exit 1
    fi

    echo "[INFO] Running helm template validation..."
    helm template servarr "$CHART_PATH" -f "$VALUES_FILE" -n arr > /dev/null

    echo "[INFO] Upgrading servarr release in namespace arr..."
    helm upgrade servarr "$CHART_PATH" -f "$VALUES_FILE" -n arr --wait --timeout 180s
    kubectl -n arr rollout status deployment/servarr-qbittorrent --timeout=120s
    local pod
    pod="$(kubectl -n arr get pod -l app.kubernetes.io/name=qbittorrent -o jsonpath='{.items[0].metadata.name}')"
    kubectl -n arr logs "$pod" -c qbt-config-bundle | tail -n 5
}

confirm_promote_qb() {
    local tag="$1"
    if [[ "$ASSUME_YES" == "true" ]]; then
        return 0
    fi
    if [[ ! -t 0 ]]; then
        echo "[INFO] Non-interactive shell: canary succeeded on qb-fw."
        echo "       Run 'scripts/servarr/rollout_qbt_bundle.sh --target qb' to promote servarr-qbittorrent."
        return 1
    fi
    python3 - "$ROOT_DIR/scripts" "$tag" <<'PY'
import sys
sys.path.insert(0, sys.argv[1])
from utils.menu import confirm
ok = confirm(f"Canary qb-fw OK. Promuovere servarr-qbittorrent a {sys.argv[2]}?", default=False)
raise SystemExit(0 if ok else 1)
PY
}

case "$ACTION" in
    status)
        do_status
        ;;
    sync-env)
        sync_init_env
        ;;
    target)
        TAG="${REQUESTED_TAG:-$(read_local_version)}"
        if [[ "$TARGET" == "qb-fw" ]]; then
            if [[ -n "$REQUESTED_TAG" && "$(extract_compose_tag)" != "$TAG" ]]; then
                require_clean_git_for_files "$COMPOSE_FILE"
                bump_tag_in_file "$COMPOSE_FILE" "$TAG"
                echo "[INFO] Bumped ${COMPOSE_FILE} to ${TAG} (remember to commit git diff)."
            fi
            rollout_qb_fw "$(extract_compose_tag)"
        else
            if [[ -n "$REQUESTED_TAG" && "$(extract_values_tag)" != "$TAG" ]]; then
                require_clean_git_for_files "$VALUES_FILE"
                bump_tag_in_file "$VALUES_FILE" "$TAG"
                echo "[INFO] Bumped ${VALUES_FILE} to ${TAG} (remember to commit git diff)."
            fi
            rollout_qb "$(extract_values_tag)"
        fi
        ;;
    canary)
        TAG="${REQUESTED_TAG:-$(read_local_version)}"
        CURRENT_COMPOSE="$(extract_compose_tag)"
        CURRENT_VALUES="$(extract_values_tag)"
        if [[ "$CURRENT_COMPOSE" != "$TAG" || "$CURRENT_VALUES" != "$TAG" ]]; then
            require_clean_git_for_files "$COMPOSE_FILE" "$VALUES_FILE"
            bump_tag_in_file "$COMPOSE_FILE" "$TAG"
            bump_tag_in_file "$VALUES_FILE" "$TAG"
            echo "[INFO] Bumped tag to ${TAG} in ${COMPOSE_FILE} and ${VALUES_FILE} (git diff ready to commit)."
        fi
        rollout_qb_fw "$TAG"
        LAB_MODE="$(detect_lab_mode)"
        if [[ "$LAB_MODE" == "OFF" ]]; then
            echo "[WARN] Canary qb-fw updated to ${TAG}, but lab is in OFF mode (split-state)."
            echo "       When lab returns to ECO/FULL run: scripts/servarr/rollout_qbt_bundle.sh --target qb"
            exit 0
        fi
        if confirm_promote_qb "$TAG"; then
            rollout_qb "$TAG"
        else
            echo "[INFO] Split-state intentionally kept (qb-fw=${TAG}, servarr-qbittorrent unchanged)."
        fi
        ;;
esac
