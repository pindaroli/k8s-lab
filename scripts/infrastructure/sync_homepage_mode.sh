#!/usr/bin/env bash
# Sincronizza in modo idempotente la dashboard K8s H24 homepage-local sulla modalità corrente (full|eco|off).
set -Eeuo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ROOT_DIR="$(cd "$SCRIPT_DIR/../.." && pwd)"
MODE=""

while [[ $# -gt 0 ]]; do
    case "$1" in
        --mode)
            MODE="${2:-}"
            shift 2
            ;;
        full|eco|off)
            MODE="$1"
            shift
            ;;
        *)
            echo "❌ Argomento non valido: $1 (usa --mode full|eco|off)" >&2
            exit 1
            ;;
    esac
done

case "$MODE" in
    full|eco|off) ;;
    *)
        echo "❌ Modalità obbligatoria: --mode full|eco|off" >&2
        exit 1
        ;;
esac

OVERLAY_DIR="${ROOT_DIR}/homepage/overlays/${MODE}"
if [[ ! -f "${OVERLAY_DIR}/kustomization.yaml" ]]; then
    echo "❌ Overlay Kustomize non trovato: ${OVERLAY_DIR}/kustomization.yaml" >&2
    exit 1
fi

export KUBECONFIG="${KUBECONFIG:-$HOME/.kube/config}"

RENDERED="$(mktemp /tmp/homepage-local-${MODE}.XXXXXX.yaml)"
trap 'rm -f "$RENDERED"' EXIT

# kustomize standalone (se presente) o kubectl kustomize con LoadRestrictionsNone per file condivisi in homepage/lab_mode_<mode>/
if command -v kustomize >/dev/null 2>&1; then
    kustomize build --load-restrictor=LoadRestrictionsNone "$OVERLAY_DIR" > "$RENDERED"
else
    kubectl kustomize --load-restrictor=LoadRestrictionsNone "$OVERLAY_DIR" > "$RENDERED"
fi

DESIRED_CM="$(grep -m1 -oE 'homepage-local-[a-z0-9]{10}' "$RENDERED" || true)"
CURRENT_CM="$(kubectl get deploy homepage-local -n default -o jsonpath='{.spec.template.spec.volumes[?(@.name=="homepage-config")].configMap.name}' 2>/dev/null || true)"

if [[ -n "$DESIRED_CM" && "$DESIRED_CM" == "$CURRENT_CM" ]]; then
    echo "✅ [IDEMPOTENT] homepage-local è già allineata a modalità ${MODE} (ConfigMap: ${CURRENT_CM})."
    exit 0
fi

echo "🔄 [Homepage Mode] Aggiornamento homepage-local: ${CURRENT_CM:-none} -> ${DESIRED_CM} (mode=${MODE})..."
kubectl apply -f "$RENDERED"
kubectl rollout status deployment/homepage-local -n default --timeout=90s
echo "✅ homepage-local aggiornata e pronta in modalità ${MODE} (${DESIRED_CM})."
