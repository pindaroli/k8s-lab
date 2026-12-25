#!/usr/bin/env bash
# Controllo unificato aggiornamenti immagini Docker (OCI V2) su:
#   - truenas   (10.10.20.50, SSH)
#   - mcp-host  (10.10.20.10, SSH)
#   - orbstack  (locale Mac Studio)

set -euo pipefail

export PATH="/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin:$PATH"

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$SCRIPT_DIR/../.." && pwd)"
PYTHON_SCRIPT="$SCRIPT_DIR/utils/check_docker_registry_updates.py"

TRUENAS_HOST="${TRUENAS_HOST:-10.10.20.50}"
TRUENAS_USER="${TRUENAS_USER:-olindo}"
MCP_HOST="${MCP_HOST:-10.10.20.10}"
MCP_USER="${MCP_USER:-olindo}"
ORBSTACK_COMPOSE="${ORBSTACK_COMPOSE:-$REPO_ROOT/docker/orbstack/docker-compose.yaml}"

MODE="running"
TARGET="all"
JSON_FLAG=""

show_help() {
    cat <<EOF
Uso: $(basename "$0") [OPZIONI]

Controlla gli aggiornamenti disponibili nei registri OCI V2 (Docker Hub, GHCR,
LinuxServer.io, Quay) per gli stack Docker del lab.

Opzioni:
  --target <TARGET>   Stack da controllare: all (default), truenas, mcp-host (o mcp), orbstack
  --compose           Analizza i servizi dichiarati nei file docker-compose.yaml
  --all               Combina container in esecuzione e servizi dichiarati nei compose
  --json              Restituisce l'output in formato JSON strutturato (stacks + results)
  -h, --help          Mostra questo messaggio di aiuto ed esce
EOF
}

while [[ $# -gt 0 ]]; do
    case "$1" in
        --target)
            if [[ $# -lt 2 ]]; then
                echo "Errore: --target richiede un valore (all|truenas|mcp-host|orbstack)" >&2
                exit 1
            fi
            TARGET="$2"
            shift 2
            ;;
        --target=*)
            TARGET="${1#*=}"
            shift
            ;;
        --compose)
            MODE="compose"
            shift
            ;;
        --all)
            MODE="all"
            shift
            ;;
        --json)
            JSON_FLAG="--json"
            shift
            ;;
        -h|--help)
            show_help
            exit 0
            ;;
        *)
            echo "Errore: Opzione non riconosciuta '$1'" >&2
            show_help >&2
            exit 1
            ;;
    esac
done

case "$TARGET" in
    all|truenas|mcp-host|mcp|orbstack)
        [[ "$TARGET" == "mcp" ]] && TARGET="mcp-host"
        ;;
    *)
        echo "Errore: target non valido '$TARGET' (attesi: all, truenas, mcp-host, orbstack)" >&2
        exit 1
        ;;
esac

if [[ ! -f "$PYTHON_SCRIPT" ]]; then
    echo "Errore: Motore Python non trovato in $PYTHON_SCRIPT" >&2
    exit 1
fi

read -r -d '' COLLECTOR_PY << 'EOF' || true
import sys
import json
import subprocess
import re
import os

stack = sys.argv[1]
mode = sys.argv[2]
use_sudo = sys.argv[3] == "1"
compose_files = sys.argv[4:]

docker_cmd = (["sudo", "-n", "docker"] if use_sudo else ["docker"])
items = []
seen = set()

def get_repo_digests(image_name):
    try:
        return subprocess.check_output(
            docker_cmd + ["image", "inspect", image_name, "--format", "{{json .RepoDigests}}"],
            stderr=subprocess.DEVNULL,
            text=True,
        ).strip()
    except Exception:
        return ""

if mode in ("running", "all"):
    ps_out = subprocess.check_output(
        docker_cmd + ["ps", "--no-trunc", "--format", "{{json .}}"],
        stderr=subprocess.PIPE,
        text=True,
    )
    for line in ps_out.splitlines():
        if not line.strip():
            continue
        obj = json.loads(line)
        name = obj.get("Names", "")
        img = obj.get("Image", "")
        img_id = obj.get("ID", "")
        digests = get_repo_digests(img)
        items.append({
            "Stack": stack,
            "Names": name,
            "Image": img,
            "ImageID": f"{img_id} {digests}".strip(),
        })
        seen.add(name)

if mode in ("compose", "all"):
    for cfile in compose_files:
        if not os.path.isfile(cfile):
            continue
        with open(cfile, "r", encoding="utf-8") as f:
            lines = f.readlines()
        current_service = None
        container_name = None
        image_val = None
        for line in lines:
            if line.strip().startswith("#"):
                continue
            m_svc = re.match(r"^  ([a-zA-Z0-9_-]+):\s*$", line)
            if m_svc:
                if current_service and image_val:
                    cname = container_name or current_service
                    if cname not in seen:
                        items.append({
                            "Stack": stack,
                            "Names": cname,
                            "Image": image_val,
                            "ImageID": get_repo_digests(image_val),
                        })
                        seen.add(cname)
                current_service = m_svc.group(1)
                container_name = None
                image_val = None
                continue
            m_cname = re.match(r"^\s+container_name:\s*(.+?)\s*$", line)
            if m_cname:
                container_name = m_cname.group(1).strip("'\"")
            m_img = re.match(r"^\s+image:\s*(.+?)\s*$", line)
            if m_img:
                image_val = m_img.group(1).strip("'\"")
        if current_service and image_val:
            cname = container_name or current_service
            if cname not in seen:
                items.append({
                    "Stack": stack,
                    "Names": cname,
                    "Image": image_val,
                    "ImageID": get_repo_digests(image_val),
                })
                seen.add(cname)

print(json.dumps(items))
EOF

TMP_DIR="$(mktemp -d)"
trap 'rm -rf "$TMP_DIR"' EXIT
echo "[]" > "$TMP_DIR/all_items.json"
echo "[]" > "$TMP_DIR/stacks.json"

append_items() {
    local stack="$1"
    local items_json="$2"
    local count
    count="$(python3 - "$TMP_DIR/all_items.json" "$TMP_DIR/stacks.json" "$stack" "$items_json" << 'PY'
import json, sys
all_path, stacks_path, stack, raw = sys.argv[1:5]
items = json.loads(raw)
with open(all_path, "r", encoding="utf-8") as f:
    acc = json.load(f)
acc.extend(items)
with open(all_path, "w", encoding="utf-8") as f:
    json.dump(acc, f)
with open(stacks_path, "r", encoding="utf-8") as f:
    st = json.load(f)
st.append({"stack": stack, "status": "OK", "count": len(items)})
with open(stacks_path, "w", encoding="utf-8") as f:
    json.dump(st, f)
print(len(items))
PY
)"
    return 0
}

mark_skipped() {
    local stack="$1"
    local reason="$2"
    python3 - "$TMP_DIR/stacks.json" "$stack" "$reason" << 'PY'
import json, sys
stacks_path, stack, reason = sys.argv[1:4]
with open(stacks_path, "r", encoding="utf-8") as f:
    st = json.load(f)
st.append({"stack": stack, "status": "SKIPPED", "count": 0, "reason": reason})
with open(stacks_path, "w", encoding="utf-8") as f:
    json.dump(st, f)
PY
}

collect_remote() {
    local stack="$1"
    local user="$2"
    local host="$3"
    shift 3
    local compose_files=("$@")

    if ! ping -c 1 -W 2 "$host" >/dev/null 2>&1; then
        mark_skipped "$stack" "host $host non raggiungibile"
        return 0
    fi

    local raw_out
    if raw_out="$(ssh -o BatchMode=yes -o ConnectTimeout=5 "${user}@${host}" python3 - "$stack" "$MODE" 1 "${compose_files[@]}" <<< "$COLLECTOR_PY" 2>/dev/null)"; then
        append_items "$stack" "$raw_out"
    else
        mark_skipped "$stack" "SSH o Docker fallito su $host"
    fi
}

collect_local_orbstack() {
    if ! command -v docker >/dev/null 2>&1; then
        mark_skipped "orbstack" "docker CLI assente"
        return 0
    fi

    if [[ "$MODE" == "compose" ]]; then
        if [[ ! -f "$ORBSTACK_COMPOSE" ]]; then
            mark_skipped "orbstack" "compose non trovato"
            return 0
        fi
        local raw_out
        if raw_out="$(python3 - "orbstack" "compose" 0 "$ORBSTACK_COMPOSE" <<< "$COLLECTOR_PY" 2>/dev/null)"; then
            append_items "orbstack" "$raw_out"
        else
            mark_skipped "orbstack" "errore parsing compose"
        fi
        return 0
    fi

    if ! docker info >/dev/null 2>&1; then
        mark_skipped "orbstack" "daemon Docker/OrbStack non attivo"
        return 0
    fi

    local raw_out
    if raw_out="$(python3 - "orbstack" "$MODE" 0 "$ORBSTACK_COMPOSE" <<< "$COLLECTOR_PY" 2>/dev/null)"; then
        append_items "orbstack" "$raw_out"
    else
        mark_skipped "orbstack" "errore lettura docker locale"
    fi
}

if [[ "$TARGET" == "all" || "$TARGET" == "truenas" ]]; then
    collect_remote "truenas" "$TRUENAS_USER" "$TRUENAS_HOST" \
        "/mnt/stripe/truenas-docker/docker-compose.yaml" \
        "/mnt/stripe/truenas-docker/traefik/docker-compose.yaml"
fi

if [[ "$TARGET" == "all" || "$TARGET" == "mcp-host" ]]; then
    collect_remote "mcp-host" "$MCP_USER" "$MCP_HOST" \
        "/opt/mcp-fleet/docker-compose.yaml"
fi

if [[ "$TARGET" == "all" || "$TARGET" == "orbstack" ]]; then
    collect_local_orbstack
fi

OK_COUNT="$(python3 -c 'import json,sys; st=json.load(open(sys.argv[1])); print(sum(1 for s in st if s["status"]=="OK"))' "$TMP_DIR/stacks.json")"
if [[ "$OK_COUNT" -eq 0 ]]; then
    echo "Errore: nessuno stack Docker raggiungibile o disponibile." >&2
    if [[ -n "$JSON_FLAG" ]]; then
        python3 -c 'import json,sys; print(json.dumps({"stacks": json.load(open(sys.argv[1])), "results": []}, indent=2))' "$TMP_DIR/stacks.json"
    fi
    exit 1
fi

COMBINED="$(python3 -c 'import json,sys; print(json.dumps({"stacks": json.load(open(sys.argv[1])), "items": json.load(open(sys.argv[2]))}))' "$TMP_DIR/stacks.json" "$TMP_DIR/all_items.json")"

if [[ -n "$JSON_FLAG" ]]; then
    printf "%s\n" "$COMBINED" | python3 "$PYTHON_SCRIPT" --json
else
    printf "%s\n" "$COMBINED" | python3 "$PYTHON_SCRIPT"
fi
