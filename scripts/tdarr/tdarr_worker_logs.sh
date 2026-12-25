#!/usr/bin/env bash
# Mostra in tempo reale i log del worker Tdarr e del watcher
set -euo pipefail

mkdir -p "${HOME}/Library/Logs"
touch "${HOME}/Library/Logs/tdarr-node.log" "${HOME}/Library/Logs/tdarr-watcher.log"
exec tail -f "${HOME}/Library/Logs/tdarr-node.log" "${HOME}/Library/Logs/tdarr-watcher.log"
