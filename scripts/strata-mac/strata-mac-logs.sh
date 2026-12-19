#!/usr/bin/env bash
# Tail log launchd + engine log del profilo Strata attivo su Mac Studio
set -euo pipefail
source "$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/_common.sh"

ENGINE_LOG=""
if [[ -f "${HOME}/.local/state/strata/launch/q2_0-128k.engine.log" ]]; then
  ENGINE_LOG="${HOME}/.local/state/strata/launch/q2_0-128k.engine.log"
fi

echo "📜 Tail log Strata (Ctrl+C per uscire)..."
files=("${HOME}/Library/Logs/strata.log" "${HOME}/Library/Logs/strata.err.log")
[[ -n "$ENGINE_LOG" ]] && files+=("$ENGINE_LOG")
tail -n 40 -f "${files[@]}"
