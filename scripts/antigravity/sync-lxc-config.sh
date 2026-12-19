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

# Ensure remote directories exist
ssh -o BatchMode=yes "${LXC_TARGET}" 'mkdir -p ~/.gemini/config/skills'

# 1. Sync global rules (GEMINI.md)
if [[ -f "${SRC_GLOBAL_RULE}" ]]; then
  echo "  -> Syncing ~/.gemini/GEMINI.md"
  rsync -avz --checksum "${SRC_GLOBAL_RULE}" "${LXC_TARGET}:~/.gemini/GEMINI.md"
else
  echo "  ! Warning: ${SRC_GLOBAL_RULE} not found, skipping"
fi

# 2. Sync skills (follow symlinks safely, skip .DS_Store)
if [[ -d "${SRC_SKILLS}" ]]; then
  echo "  -> Syncing ~/.gemini/config/skills/"
  rsync -avzL --delete --exclude '.DS_Store' "${SRC_SKILLS}/" "${LXC_TARGET}:~/.gemini/config/skills/"
else
  echo "  ! Warning: ${SRC_SKILLS} not found, skipping"
fi

# 3. Filter mcp_config.json for Linux headless (HTTP/HTTPS MCPs only, excluding macOS-only servers)
if [[ -f "${SRC_MCP_CONFIG}" ]]; then
  echo "  -> Filtering and syncing ~/.gemini/config/mcp_config.json"
  TMP_MCP="$(mktemp)"
  trap 'rm -f "${TMP_MCP}"' EXIT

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
