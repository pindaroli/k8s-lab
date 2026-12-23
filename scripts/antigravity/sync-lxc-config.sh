#!/usr/bin/env bash
set -euo pipefail

LXC_USER="${LXC_USER:-olindo}"
LXC_HOST="${LXC_HOST:-10.10.20.11}"
LXC_TARGET="${LXC_USER}@${LXC_HOST}"

SRC_GEMINI="${HOME}/.gemini"
SRC_SKILLS="${SRC_GEMINI}/config/skills"
SRC_GLOBAL_RULE="${SRC_GEMINI}/GEMINI.md"
SRC_MCP_CONFIG="${SRC_GEMINI}/config/mcp_config.json"

EXCLUDED_MCPS=("office_mac" "macos_automator" "chrome-bookmarks")

echo "==> Syncing Antigravity config from Mac Studio to ${LXC_TARGET}"

TMP_DIR="$(mktemp -d)"
trap 'rm -rf "${TMP_DIR}"' EXIT

rewrite_macos_paths() {
  python3 - "$1" <<'PY'
import sys
from pathlib import Path

target = Path(sys.argv[1])
files = [target] if target.is_file() else [p for p in target.rglob("*") if p.is_file() and not p.is_symlink()]
for p in files:
    raw = p.read_bytes()
    if b"\x00" in raw:
        continue
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError:
        continue
    updated = text.replace("/Users/olindo/", "/home/olindo/")
    if updated != text:
        p.write_text(updated, encoding="utf-8")
PY
}

# Ensure remote directories exist
ssh -o BatchMode=yes "${LXC_TARGET}" 'mkdir -p ~/.gemini/config/skills'

# 1. Sync global rules (GEMINI.md) with portable /home/olindo/ paths
if [[ -f "${SRC_GLOBAL_RULE}" ]]; then
  echo "  -> Syncing ~/.gemini/GEMINI.md (rewriting /Users/olindo/ -> /home/olindo/)"
  TMP_RULE="${TMP_DIR}/GEMINI.md"
  cp "${SRC_GLOBAL_RULE}" "${TMP_RULE}"
  rewrite_macos_paths "${TMP_RULE}"
  rsync -avz --checksum "${TMP_RULE}" "${LXC_TARGET}:~/.gemini/GEMINI.md"
else
  echo "  ! Warning: ${SRC_GLOBAL_RULE} not found, skipping"
fi

# 2. Sync skills (follow symlinks safely, skip .DS_Store, rewrite text files, guard count before --delete)
if [[ -d "${SRC_SKILLS}" ]]; then
  echo "  -> Staging and syncing ~/.gemini/config/skills/"
  TMP_SKILLS="${TMP_DIR}/skills"
  mkdir -p "${TMP_SKILLS}"
  rsync -aL --exclude '.DS_Store' "${SRC_SKILLS}/" "${TMP_SKILLS}/"
  rewrite_macos_paths "${TMP_SKILLS}"

  SRC_COUNT="$(find -L "${SRC_SKILLS}" -type f ! -name '.DS_Store' | wc -l | tr -d ' ')"
  TMP_COUNT="$(find "${TMP_SKILLS}" -type f ! -name '.DS_Store' | wc -l | tr -d ' ')"
  if [[ "${SRC_COUNT}" -eq 0 || "${SRC_COUNT}" -ne "${TMP_COUNT}" ]]; then
    echo "  ! ERROR: staged skills file count mismatch (src=${SRC_COUNT}, tmp=${TMP_COUNT}); aborting rsync --delete" >&2
    exit 1
  fi
  echo "     Verified ${TMP_COUNT} skill file(s) staged."
  rsync -avz --delete --exclude '.DS_Store' "${TMP_SKILLS}/" "${LXC_TARGET}:~/.gemini/config/skills/"
else
  echo "  ! Warning: ${SRC_SKILLS} not found, skipping"
fi

# 3. Filter mcp_config.json for Linux headless (HTTP/HTTPS MCPs only, excluding macOS-only servers)
if [[ -f "${SRC_MCP_CONFIG}" ]]; then
  echo "  -> Filtering and syncing ~/.gemini/config/mcp_config.json"
  TMP_MCP="${TMP_DIR}/mcp_config.json"

  EXCLUDE_JSON="$(printf '%s\n' "${EXCLUDED_MCPS[@]}" | jq -R . | jq -s .)"
  jq --argjson excluded "${EXCLUDE_JSON}" '
    .mcpServers |= (
      to_entries
      | map(
          select(
            (.key as $k | ($excluded | index($k)) == null)
            and (((.value.url // .value.serverUrl // "") | test("^https?://")))
          )
        )
      | from_entries
    )
  ' "${SRC_MCP_CONFIG}" > "${TMP_MCP}"

  COUNT="$(jq '.mcpServers | length' "${TMP_MCP}")"
  echo "     Keeping ${COUNT} HTTP MCP server(s):"
  jq -r '.mcpServers | keys[] | "       - " + .' "${TMP_MCP}"

  scp -q "${TMP_MCP}" "${LXC_TARGET}:~/.gemini/config/mcp_config.json"
  ssh -o BatchMode=yes "${LXC_TARGET}" 'chmod 600 ~/.gemini/config/mcp_config.json'
else
  echo "  ! Warning: ${SRC_MCP_CONFIG} not found, skipping"
fi

echo "==> Sync complete."
