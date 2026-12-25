#!/usr/bin/env bash
# Stato worker Tdarr, LaunchAgent, server K8s e mount NFS
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
UID_NUM="$(id -u)"

echo "=== Tdarr MacStudio-Node — Stato ==="
/usr/bin/python3 "${SCRIPT_DIR}/tdarr_watcher.py" --check-only

echo ""
echo "=== Processo Tdarr_Node (PID / RAM / CPU) ==="
ps -axo pid=,rss=,pcpu=,etime=,args= | awk '
  {
    cmd=$5
    n=split(cmd, a, "/")
    if (a[n] == "Tdarr_Node") {
      printf "PID=%s  RAM=%.1f MB  CPU=%s%%  UP=%s  CMD=%s\n", $1, $2/1024, $3, $4, $5
      found=1
    }
  }
  END { if (!found) print "Nessun processo Tdarr_Node attivo." }
'

echo ""
echo "=== LaunchAgent (org.pindaroli.tdarr-node) ==="
if launchctl print "gui/${UID_NUM}/org.pindaroli.tdarr-node" >/dev/null 2>&1; then
    launchctl print "gui/${UID_NUM}/org.pindaroli.tdarr-node" | grep -E "state =|runs =|last exit code =|pid =" | sed 's/^[[:space:]]*/  /' || true
else
    echo "  NON caricato"
fi

echo ""
echo "=== Ultimi 5 log watcher ==="
tail -n 5 "${HOME}/Library/Logs/tdarr-watcher.log" 2>/dev/null || echo "  (vuoto)"

echo ""
echo "=== Ultimi 5 log Tdarr_Node ==="
tail -n 5 "${HOME}/Library/Logs/tdarr-node.log" 2>/dev/null || echo "  (vuoto)"
