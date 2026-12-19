#!/usr/bin/env bash
# Wrapper guidato per strata tune (plan, auto, apply, rollback, report) su Mac o lxc-strata
set -euo pipefail

if [[ "$(uname -s)" != "Darwin" ]]; then
  echo "❌ Errore: questo script è riservato esclusivamente a macOS (Darwin)." >&2
  exit 1
fi

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
STRATA_BIN="${HOME}/.local/bin/strata"
DOC_FILE="${SCRIPT_DIR}/docs/strata-tune.md"

show_doc() {
  cat "$DOC_FILE"
}

NODE=""
ACTION=""

while [[ $# -gt 0 ]]; do
  case "$1" in
    --doc) show_doc; exit 0 ;;
    -n|--node) NODE="$2"; shift 2 ;;
    -a|--action) ACTION="$2"; shift 2 ;;
    -h|--help)
      echo "Uso: $(basename "$0") [--node mac-studio|lxc-strata] [--action plan|auto|apply|rollback|report] [--doc]"
      exit 0
      ;;
    *)
      if [[ -z "$ACTION" && "$1" =~ ^(plan|auto|apply|rollback|report)$ ]]; then
        ACTION="$1"; shift
      else
        echo "Argomento sconosciuto: $1" >&2; exit 2
      fi
      ;;
  esac
done

if [[ -z "$NODE" ]]; then
  echo "=== Strata Tune Wrapper ==="
  echo "  1) mac-studio (Metal)"
  echo "  2) lxc-strata (ROCm HIP via SSH)"
  echo "  D) Mostra documentazione (--doc)"
  read -r -p "Nodo [1]: " choice
  choice="${choice:-1}"
  case "$choice" in
    1) NODE="mac-studio" ;;
    2) NODE="lxc-strata" ;;
    [Dd]) show_doc; exit 0 ;;
    *) echo "❌ Scelta non valida." >&2; exit 1 ;;
  esac
fi

if [[ -z "$ACTION" ]]; then
  echo "Azioni disponibili:"
  echo "  1) plan     (sola lettura: mostra piano di tuning)"
  echo "  2) report   (sola lettura: mostra ultimo report)"
  echo "  3) auto     (INVASIVO: ~20 min sweep GPU + salvataggio preset)"
  echo "  4) apply    (applica raccomandazione verificata)"
  echo "  5) rollback (ripristina configurazione precedente)"
  read -r -p "Azione [1]: " a_sel
  a_sel="${a_sel:-1}"
  case "$a_sel" in
    1) ACTION="plan" ;;
    2) ACTION="report" ;;
    3) ACTION="auto" ;;
    4) ACTION="apply" ;;
    5) ACTION="rollback" ;;
    *) echo "❌ Azione non valida." >&2; exit 1 ;;
  esac
fi

if [[ "$ACTION" == "auto" ]]; then
  echo "⚠️  ATTENZIONE: 'strata tune auto' esegue uno sweep intensivo (~20 min) sulla GPU e può occupare/riavviare l'engine."
  read -r -p "Confermi di voler procedere su ${NODE}? [y/N]: " confirm
  if [[ ! "$confirm" =~ ^[Yy]$ ]]; then
    echo "Operazione annullata."
    exit 0
  fi
fi

if [[ "$NODE" == "mac-studio" ]]; then
  ENGINE_BIN=$(find "${HOME}/.local/share/strata/components/engine" -maxdepth 2 -name strata -type f 2>/dev/null | head -n1 || true)
  if [[ "$ACTION" == "plan" ]]; then
    if [[ -z "$ENGINE_BIN" ]]; then
      echo "❌ Engine strata non trovato in ~/.local/share/strata/components/engine" >&2
      exit 1
    fi
    "$STRATA_BIN" tune plan --engine "$ENGINE_BIN" --backend metal --model qwen3.8-flash-next-q2_0
  else
    "$STRATA_BIN" tune "$ACTION"
  fi
elif [[ "$NODE" == "lxc-strata" ]]; then
  if [[ "$ACTION" == "plan" ]]; then
    ssh -o BatchMode=yes root@10.10.20.33 \
      "/root/.local/bin/strata tune plan --engine /opt/Strata/terminal/engine/strata --backend hip --model qwen3.6-35b-a3b-ud-q4_k_xl"
  else
    ssh -o BatchMode=yes root@10.10.20.33 "/root/.local/bin/strata tune ${ACTION}"
  fi
else
  echo "❌ Nodo non riconosciuto: ${NODE}" >&2
  exit 1
fi
