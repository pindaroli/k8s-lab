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
  for i in "${!runs[@]}"; do
    echo "  $((i+1))) $(basename "${runs[$i]}")"
  done
  echo "  D) Mostra documentazione (--doc)"
  read -r -p "Seleziona BASELINE [1]: " b_sel
  b_sel="${b_sel:-1}"
  if [[ "$b_sel" =~ ^[Dd]$ ]]; then show_doc; exit 0; fi
  read -r -p "Seleziona CANDIDATE [2]: " c_sel
  c_sel="${c_sel:-2}"
  if [[ "$c_sel" =~ ^[Dd]$ ]]; then show_doc; exit 0; fi

  BASELINE="${runs[$((b_sel-1))]}"
  CANDIDATE="${runs[$((c_sel-1))]}"
fi

echo "📊 Confronto:"
echo "  Baseline : $(basename "$BASELINE")"
echo "  Candidate: $(basename "$CANDIDATE")"
echo ""
"$STRATA_BIN" bench compare "$BASELINE" "$CANDIDATE"
