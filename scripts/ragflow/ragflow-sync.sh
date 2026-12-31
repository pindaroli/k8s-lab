#!/usr/bin/env bash
# Wrapper sync manuale RAGFlow -> ragflow_ro (pgvector).
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ROOT_DIR="$(cd "$SCRIPT_DIR/../.." && pwd)"
cd "$ROOT_DIR" || exit 1

exec "$SCRIPT_DIR/ragflow-ctl.sh" sync "$@"
