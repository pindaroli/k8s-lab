#!/usr/bin/env bash
# Confronto interattivo o CLI tra due run salvati in reports/strata-bench/
set -euo pipefail

if [[ "$(uname -s)" != "Darwin" ]]; then
  echo "❌ Errore: questo script è riservato esclusivamente a macOS (Darwin)." >&2
  exit 1
fi

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "${SCRIPT_DIR}/../.." && pwd)"
STRATA_BIN="${HOME}/.local/bin/strata"
DOC_FILE="${SCRIPT_DIR}/docs/strata-bench-compare.md"
REPORTS_BASE="${REPO_ROOT}/reports/strata-bench"

show_doc() {
  cat "$DOC_FILE"
}

for arg in "$@"; do
  case "$arg" in
    --doc) show_doc; exit 0 ;;
    -h|--help)
      echo "Uso: $(basename "$0") [<baseline_dir> <candidate_dir>] [--doc]"
      exit 0
      ;;
  esac
done

BASELINE="${1:-}"
CANDIDATE="${2:-}"

if [[ -z "$BASELINE" || -z "$CANDIDATE" ]]; then
  if [[ ! -d "$REPORTS_BASE" ]]; then
    echo "❌ Nessuna directory ${REPORTS_BASE} trovata. Esegui prima strata-bench-run.sh." >&2
    exit 1
  fi
  mapfile -t runs < <(find "$REPORTS_BASE" -mindepth 1 -maxdepth 1 -type d | sort -r)
  if [[ ${#runs[@]} -lt 2 ]]; then
    echo "❌ Servono almeno 2 run in ${REPORTS_BASE} (trovati: ${#runs[@]})." >&2
    exit 1
  fi
  echo "=== Strata Benchmark Compare ==="
  export PATH="/opt/homebrew/bin:/usr/local/bin:$PATH"
  SCRIPTS_DIR="$(cd "${SCRIPT_DIR}/.." && pwd)"
  mapfile -t picked < <(
    SCRIPTS_DIR="$SCRIPTS_DIR" REPORTS_BASE="$REPORTS_BASE" python3 - <<'PY'
import os, sys
from pathlib import Path
sys.path.insert(0, os.environ["SCRIPTS_DIR"])
from utils.menu import BackToMenu, choose
base = Path(os.environ["REPORTS_BASE"])
runs = sorted([p for p in base.iterdir() if p.is_dir()], reverse=True)
labels = [p.name for p in runs]
try:
    b_idx = choose("Seleziona BASELINE (Esc per uscire)", labels, searchable=len(labels) > 10)
    c_idx = choose("Seleziona CANDIDATE (Esc per uscire)", labels, searchable=len(labels) > 10)
except BackToMenu:
    sys.exit(130)
print(str(runs[b_idx]))
print(str(runs[c_idx]))
PY
  ) || exit 0
  BASELINE="${picked[0]}"
  CANDIDATE="${picked[1]}"
fi

echo "📊 Confronto:"
echo "  Baseline : $(basename "$BASELINE")"
echo "  Candidate: $(basename "$CANDIDATE")"
echo ""
"$STRATA_BIN" bench compare "$BASELINE" "$CANDIDATE"
