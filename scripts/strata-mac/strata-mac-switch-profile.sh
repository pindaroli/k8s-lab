#!/usr/bin/env bash
# Seleziona un profilo Strata salvato, aggiorna il plist launchd e riavvia il servizio
set -euo pipefail
source "$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/_common.sh"

echo "=== Profili Strata disponibili ==="
profiles_json=$("$STRATA_BIN" profile list --output json 2>/dev/null || echo "[]")
mapfile -t profiles < <(echo "$profiles_json" | jq -r 'if type=="array" then .[].id // .[] else (.profiles // [])[].id end' 2>/dev/null || ls -1 "${HOME}/.config/strata/profiles/" | sed 's/\.json$//' | grep -v '^\.')

if [[ ${#profiles[@]} -eq 0 ]]; then
  echo "❌ Nessun profilo trovato in ~/.config/strata/profiles/"
  exit 1
fi

export PATH="/opt/homebrew/bin:/usr/local/bin:$PATH"
SCRIPTS_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
chosen="$(
  SCRIPTS_DIR="$SCRIPTS_DIR" python3 - "${profiles[@]}" <<'PY'
import os, sys
sys.path.insert(0, os.environ["SCRIPTS_DIR"])
from utils.menu import BackToMenu, choose
opts = sys.argv[1:]
try:
    idx = choose("Seleziona profilo Strata (Esc per uscire)", opts)
except BackToMenu:
    sys.exit(130)
print(opts[idx])
PY
)" || exit 0
echo "🔄 Switch profilo a: ${chosen}"

python3 -c '
import plistlib, sys, os
path = os.path.expanduser(sys.argv[1])
chosen = sys.argv[2]
with open(path, "rb") as f:
    pl = plistlib.load(f)
args = pl["ProgramArguments"]
idx = args.index("--profile")
args[idx + 1] = chosen
with open(path, "wb") as f:
    plistlib.dump(pl, f)
' "$PLIST_PATH" "$chosen"

uid="$(id -u)"
launchctl bootout "gui/${uid}/${PLIST_LABEL}" 2>/dev/null || true
sleep 1
launchctl bootstrap "gui/${uid}" "$PLIST_PATH"

echo "⏳ Attesa readiness profilo ${chosen}..."
for _ in $(seq 1 30); do
  if st=$(query_strata_status "http://127.0.0.1:8080"); then
    echo "✅ Profilo attivo: $(echo "$st" | jq -c '{model, loaded}')"
    exit 0
  fi
  sleep 2
done
echo "❌ Timeout readiness dopo switch profilo."
exit 1
