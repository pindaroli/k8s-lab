---
title: "Tdarr (Distributed Transcoding)"
last_updated: "2026-12-25"
confidence: "High"
tags:
  - "#app"
  - "#media"
  - "#transcoding"
provenance:
  - "tdarr/configs/Tdarr_Node_Config.json"
  - "scripts/tdarr/tdarr_watcher.py"
---

# Tdarr (Distributed Media Processing)

Tdarr è il sistema di transcodifica distribuito utilizzato per convertire la libreria media in formato HEVC (H265) in modo automatizzato.

## 1. Architettura
Il sistema è diviso in due componenti principali:
1.  **Tdarr Server (`3.14.00`, motore Rust)**: Gira nel [[Talos_Cluster]] nel namespace **`tdarr`**, gestito via release **Helm** (`helm-charts/tdarr/` `0.1.0`, override `tdarr/tdarr-values.yaml`, `appVersion: "3.14.00"`). Gestisce database SQLite (clean slate v3), API (`:8266`) e WebUI (`:8265`, `auth: "false"` dietro OAuth2 esterno).
2.  **External Node (Mac Studio)**: Un nodo esterno ad alte prestazioni (`10.10.20.100`, `MacStudio-Node` `3.14.00`) che utilizza la potenza della GPU/VideoToolbox del Mac Studio M2 Ultra.

### Risorse Kubernetes (Helm release `tdarr`, namespace `tdarr`)
- **Chart**: `helm-charts/tdarr/` (`Chart.yaml` SemVer `0.1.0`, `appVersion: "3.14.00"`).
- **Override**: `tdarr/tdarr-values.yaml` (nessun manifest loose YAML; `PV/pv-tdarr-config` e `PVC/tdarr-config` protetti da `helm.sh/resource-policy: keep`).
- **Service**: `tdarr-service` LoadBalancer su `10.10.20.61` (pool MetalLB `tdarr-api-pool`, reference `metallb/tdarr-api-pool.yaml`), porte `8266` (API) e `8265` (WebUI).
- **IngressRoute Traefik**: `tdarr-ui-external` (`tdarr.pindaroli.org`, protetto da `traefik/oauth2-auth` e regola `CF-Ray || RFC1918`) e `tdarr-ui-internal` (`tdarr-internal.pindaroli.org`); entrambi instradano `PathPrefix(/api)` → `:8266` e `/` → `:8265` usando `ServersTransport/tdarr-transport` (`dialTimeout: 30s`, `responseHeaderTimeout: 0s`, `idleConnTimeout: 0s` per Socket.IO/WebSocket).
- **Storage NFS (TrueNAS `10.10.50.50`)**: config `/mnt/stripe/k8s-arr/tdarr-config` (`subPath: configs` su `/app/configs`, permessi `777` `olindo:k8s`), media `/mnt/oliraid/arrdata/media` (RO su `/media`), cache `/mnt/stripe/k8s-arr/tdarr-cache` (RW su `/temp`).

## 2. Configurazione Nodo Mac Studio
- **Binari**: `~/Applications/tdarr-node/` (`Tdarr_Node`, `patch_axios_errors.js`).
- **Configurazione (SSoT Git)**: symlink `~/Applications/configs` → `/Users/olindo/prj/lab/k8s-lab/tdarr/configs` (così `Tdarr_Node` risolve `../configs/Tdarr_Node_Config.json` restando tracciato in Git).
- **Automazione (`LaunchAgent` mode-aware)**: `~/Library/LaunchAgents/org.pindaroli.tdarr-node.plist` (`RunAtLoad: true`, `StartInterval: 15`) esegue `/bin/bash -c '/usr/bin/python3 /Users/olindo/prj/lab/k8s-lab/scripts/tdarr/tdarr_watcher.py; exit $?'` nella sessione GUI utente (accesso a VideoToolbox/GPU Apple Silicon e mount utente). *Nota macOS 27.3*: il wrapper `/bin/bash` senza `exec` implicito + `/usr/bin/python3` evita il blocco *Local Network Privacy* (`Errno 65: No route to host`) che `launchd` applica a `/opt/homebrew/bin/python3` o Python invocato direttamente.
- **Path Translators**: Mappa i percorsi interni del server (`/media`, `/temp`) con quelli locali del Mac (`/Volumes/arrdata/media`, `/tmp/tdarr-cache`).
- **Automazione Mount**: Utilizza `sudo -n` con `/bin/mkdir` e `/sbin/mount` consentiti in `sudoers` (`NOPASSWD: /sbin/mount, /sbin/umount, /bin/mkdir`) per montare `10.10.20.50:/mnt/oliraid/arrdata/media` su `/Volumes/arrdata/media` (Vedi [[TrueNAS]]).

## 3. Logica del Watcher (`scripts/tdarr/tdarr_watcher.py`)
1. **File-lock**: utilizza `fcntl.flock` su `~/.local/state/tdarr-node/watcher.lock` per evitare sovrapposizioni tra cicli da 15s.
2. **Polling TCP**: verifica TrueNAS **`10.10.20.50:2049`** e Tdarr Server **`tdarr-api.pindaroli.org:8266`**.
3. **Auto-start**: se `Tdarr_Node` è fermo, il flag `~/.local/state/tdarr-node/paused` non esiste ed entrambi gli endpoint rispondono:
   - Verifica/esegue il mount NFS con `sudo -n`.
   - Crea `/tmp/tdarr-cache` e ruota `~/Library/Logs/tdarr-node.log` a `.1` se supera 10 MB.
   - Avvia `./Tdarr_Node` in nuova sessione (`start_new_session=True`) con `NODE_OPTIONS="--require /Users/olindo/Applications/tdarr-node/patch_axios_errors.js"` e `PATH` con `/opt/homebrew/bin`.
   - Invia notifica **Telegram** (`🟢 Tdarr MacStudio-Node avviato`) tramite `scripts/infrastructure/utils.sh` (segreti SOPS).
4. **Auto-stop con debounce**: se un endpoint TCP risulta offline per **2 fallimenti consecutivi (~30s)**, ferma `Tdarr_Node` con `SIGTERM` (fallback `SIGKILL` dopo 10s), lascia `/Volumes/arrdata/media` montato e notifica su Telegram.
5. **Pausa manuale**: la presenza di `~/.local/state/tdarr-node/paused` ferma il nodo (se attivo) e sospende l'auto-start finché non viene riavviato manualmente.
6. **Errori deduplicati**: gli errori vengono notificati su Telegram una sola volta finché cambia la chiave in `~/.local/state/tdarr-node/last_error`.

## 4. Script Operativi (`./go` — `scripts/tdarr/`)
- `tdarr_worker_start.sh` — Rimuove il flag `paused`, avvia il worker e riabilita l'auto-start.
- `tdarr_worker_stop.sh` — Crea il flag `paused` e ferma il worker sospendendo l'auto-start.
- `tdarr_worker_status.sh` — Mostra stato worker (PID/RAM/CPU), `paused`, `LaunchAgent`, raggiungibilità endpoint, mount NFS e ultimi log.
- `tdarr_worker_logs.sh` — Segue in tempo reale `~/Library/Logs/tdarr-node.log` e `~/Library/Logs/tdarr-watcher.log`.
- `tdarr_worker_upgrade.sh` — Allinea `Tdarr_Node` sul Mac Studio alla versione del server K8s (idempotente via `~/.local/state/tdarr-node/installed_version`, verifica HTTP 200 dello zip, preserva `patch_axios_errors.js`, backup e rollback automatico).

## 5. Storage e Cache
- **Libreria**: `/Volumes/arrdata/media` (NFS `10.10.20.50:/mnt/oliraid/arrdata/media` su TrueNAS).
- **Cache (Local SSD macOS)**: `/tmp/tdarr-cache`. Sfrutta l'SSD NVMe ad alte prestazioni del Mac Studio per transcodificare a banda ultra-larga. Viene ripulita automaticamente da macOS ad ogni riavvio del sistema.

## 6. Logica di Transcodifica (Flows)
- Si utilizzano i **Tdarr Flows** invece dei plugin classici per una gestione più granulare.
- Workflow: `Check Health` -> `Backup` -> `HEVC Transcode` -> `Verify` -> `Replace`.

## 7. Ottimizzazione Log (Axios Error Patch)
Per evitare che gli errori di connessione Axios generino dump JSON chilometrici che intasano i log all'avvio, viene applicata una patch dinamica a runtime:

- **File Patch**: `~/Applications/tdarr-node/patch_axios_errors.js`.
- **Iniezione**: Caricata tramite `NODE_OPTIONS="--require /Users/olindo/Applications/tdarr-node/patch_axios_errors.js"` dal watcher.
- **Comportamento**: Durante i primi **120 secondi**, intercetta `AxiosError` per renderne non enumerabili le proprietà pesanti (`config`, `request`, `response`) e compattarne `.toJSON()`. Trascorsi 2 minuti, ripristina il comportamento di default.

## Relazioni
- Dashboard accessibile via: [[Traefik]] (`tdarr-internal.pindaroli.org`).
- Dipende da: [[TrueNAS]] (`10.10.20.50:2049`) per i file sorgente.
- Comunica con: API Server su `tdarr-api.pindaroli.org` (Porta 8266).
