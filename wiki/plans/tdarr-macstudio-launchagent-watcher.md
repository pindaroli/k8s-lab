---
title: "Piano: Automazione Worker Tdarr Mac Studio (LaunchAgent Watcher + Script go)"
type: plan
status: archived
certified_for_ai: false
resolved: true
resolved_at: 2026-12-25
created_at: 2026-12-25
last_updated: 2026-12-25
tags:
  - "#plan"
  - "#tdarr"
  - "#macos"
  - "#launchd"
  - "#automation"
---

# Piano: Automazione Worker Tdarr Mac Studio (`MacStudio-Node`)

Piano definito tramite `/grill-me` per sostituire l'avvio manuale legacy (`start_node.sh` + `tadarr-script.applescript`) con un **`LaunchAgent` utente macOS mode-aware** (polling ogni 15s verso `tdarr-api.pindaroli.org:8266` e TrueNAS `10.10.20.50:2049`), accompagnato da script parlanti in `scripts/tdarr/` esposti automaticamente in `./go`.

---

## 1. Decisioni Architetturali Confermate (`/grill-me`)

| Decisione | Scelta |
| :--- | :--- |
| **Trigger automatico** | User `LaunchAgent` (`~/Library/LaunchAgents/org.pindaroli.tdarr-node.plist`, `StartInterval: 15`, `RunAtLoad: true`) nella sessione GUI utente (accesso a VideoToolbox/GPU Apple Silicon e mount utente). |
| **Controllo manuale & `./go`** | 4 script eseguibili `.sh` con nomi e descrizioni parlanti in `scripts/tdarr/` (scoperti automaticamente da `scripts/go.py`). `stop` crea un flag di pausa `~/.local/state/tdarr-node/paused` che il watcher rispetta finché non viene eseguito `start`. |
| **Polling & shutdown** | Controllo TCP verso TrueNAS **`10.10.20.50:2049`** *(fix vecchio IP `10.10.10.50`)* e K8s Tdarr Server **`tdarr-api.pindaroli.org:8266`**. Debounce di **2 fallimenti consecutivi (~30s)** → arresto pulito con `SIGTERM` (fallback `SIGKILL` solo se bloccato). Il mount NFS `/Volumes/arrdata/media` resta montato (nessun auto-umount). |
| **Layout binari & config** | Binari in `~/Applications/tdarr-node/` (già spostati). Symlink **`~/Applications/configs` → `/Users/olindo/prj/lab/k8s-lab/tdarr/configs`** così `Tdarr_Node` trova `../configs/Tdarr_Node_Config.json` mantenendo la config come SSoT in Git. |
| **Log & notifiche** | Log locali (`~/Library/Logs/tdarr-node.log` con rotazione >10 MB + `~/Library/Logs/tdarr-watcher.log`) + notifiche **Telegram** sulle transizioni (`start`, `stop`, `error`) riusando `scripts/infrastructure/utils.sh` (`send_telegram`, segreti via `sops` con `SOPS_AGE_KEY_FILE=/Users/olindo/.config/sops/age/keys.txt`). Deduplica errori su `~/.local/state/tdarr-node/last_error`. |
| **Bonifica legacy** | Rimozione tramite `/usr/bin/trash` di `k8s-lab/tdarr/tadarr-script.applescript` e `~/Applications/tdarr-node/start_node.sh`. Aggiornamento commento in `~/Applications/tdarr-node/patch_axios_errors.js`. |

---

## 2. File da Creare, Modificare o Rimuovere

### Nuovi file
- `scripts/tdarr/tdarr_watcher.py` *(Python stdlib, NON `.sh` così non sporca il menu di `./go`)*
- `scripts/tdarr/tdarr_worker_start.sh` — `# Avvia il worker Tdarr sul Mac Studio e riabilita l'auto-start`
- `scripts/tdarr/tdarr_worker_stop.sh` — `# Ferma il worker Tdarr sul Mac Studio e mette in pausa l'auto-start`
- `scripts/tdarr/tdarr_worker_status.sh` — `# Stato worker Tdarr, LaunchAgent, server K8s e mount NFS`
- `scripts/tdarr/tdarr_worker_logs.sh` — `# Mostra in tempo reale i log del worker Tdarr e del watcher`
- `~/Library/LaunchAgents/org.pindaroli.tdarr-node.plist`
- Symlink `~/Applications/configs` → `/Users/olindo/prj/lab/k8s-lab/tdarr/configs`

### File da aggiornare
- `~/Applications/tdarr-node/patch_axios_errors.js` (riga 1: commento path aggiornato)
- `rete.json` (riga ~734: `config_file` → `/Users/olindo/prj/lab/k8s-lab/scripts/tdarr/tdarr_worker_start.sh`, nota sul `LaunchAgent`)
- `wiki/entities/Tdarr.md` (documentare architettura `LaunchAgent`, `scripts/tdarr/`, `~/Applications/tdarr-node/`, symlink `configs`, IP `10.10.20.50`)

### File da cestinare (`/usr/bin/trash`)
- `tdarr/tadarr-script.applescript`
- `~/Applications/tdarr-node/start_node.sh`

---

## 3. Fasi Operative e Gate di Test Bloccanti

### Fase 1 — Symlink Config & Preparazione Ambiente
1. Creare directory di stato e log: `mkdir -p ~/.local/state/tdarr-node ~/Library/Logs /tmp/tdarr-cache`.
2. Creare symlink `ln -sfn /Users/olindo/prj/lab/k8s-lab/tdarr/configs /Users/olindo/Applications/configs`.
3. Aggiornare il commento riga 1 di `~/Applications/tdarr-node/patch_axios_errors.js`.
4. **Verifica preliminare `sudo -n`**: testare il mount NFS non interattivo (`sudo -n true` o verifica `/etc/sudoers.d/` se accessibile) per assicurarsi che il `LaunchAgent` non resti bloccato su richiesta password.

**Gate 1 (Bloccante)**:
- `test -f /Users/olindo/Applications/configs/Tdarr_Node_Config.json` → exit `0`
- `test -x /Users/olindo/Applications/tdarr-node/Tdarr_Node` → exit `0`
- `test -f /Users/olindo/.config/sops/age/keys.txt` → exit `0`

### Fase 2 — Watcher Python & Script `./go`
1. Scrivere `scripts/tdarr/tdarr_watcher.py` (Python stdlib, eseguibile, file-lock via `fcntl.flock` per evitare sovrapposizioni tra giri da 15s):
   - Supporta `--check-only` (diagnostica read-only), `--force-start`, `--force-stop` e modalità default (ciclo watcher chiamato da `launchd`).
   - Costanti: `NFS_HOST="10.10.20.50"`, `NFS_PORT=2049`, `NFS_EXPORT="10.10.20.50:/mnt/oliraid/arrdata/media"`, `MOUNT_POINT="/Volumes/arrdata/media"`, `TDARR_HOST="tdarr-api.pindaroli.org"`, `TDARR_PORT=8266`, `FAIL_THRESHOLD=2`, `MAX_LOG_BYTES=10*1024*1024`.
   - Se `Tdarr_Node` non è in esecuzione e `paused` non esiste e entrambi gli endpoint TCP rispondono:
     - Verifica/esegue mount NFS con `sudo -n` (se fallisce: log + alert Telegram deduplicato su `last_error`, nessun avvio di `Tdarr_Node`).
     - Crea `/tmp/tdarr-cache`.
     - Ruota `~/Library/Logs/tdarr-node.log` a `.1` se supera 10 MB.
     - Avvia `./Tdarr_Node` con `cwd=/Users/olindo/Applications/tdarr-node`, `NODE_OPTIONS="--require /Users/olindo/Applications/tdarr-node/patch_axios_errors.js"`, `PATH` con `/opt/homebrew/bin`, `start_new_session=True`.
     - Azzera `fail_count` e `last_error`; invia notifica Telegram (`🟢 Tdarr MacStudio-Node avviato`).
   - Se `Tdarr_Node` è in esecuzione e un endpoint TCP è down:
     - Incrementa `fail_count`; quando `fail_count >= 2`: invia `SIGTERM` (attesa max 10s, poi `SIGKILL`), azzera `fail_count`, lascia `/Volumes/arrdata/media` montato, invia notifica Telegram (`🟡 Tdarr MacStudio-Node fermato: server K8s/NFS offline`).
   - Se `paused` esiste: ferma `Tdarr_Node` se attivo (senza inviare errore) e esce con `0`.
   - Invio Telegram: richiama `bash -c 'source "$1" && send_telegram "$2" "$3"' _ scripts/infrastructure/utils.sh "<msg>" "Tdarr Worker"` con `SOPS_AGE_KEY_FILE` garantito e timeout breve (es. 10s).
2. Scrivere i 4 script `.sh` eseguibili (`chmod +x`) in `scripts/tdarr/` con prima riga di commento descrittiva per `scripts/go.py`:
   - `tdarr_worker_start.sh`: rimuove `paused`, esegue `tdarr_watcher.py --force-start` (o avvia subito il ciclo).
   - `tdarr_worker_stop.sh`: crea `paused`, esegue `tdarr_watcher.py --force-stop` e conferma stato fermo.
   - `tdarr_worker_status.sh`: stampa stato `Tdarr_Node` (PID/RAM), stato flag `paused`, stato `launchctl`, raggiungibilità `10.10.20.50:2049` e `tdarr-api.pindaroli.org:8266`, stato mount `/Volumes/arrdata/media`, ultimi log.
   - `tdarr_worker_logs.sh`: `tail -f ~/Library/Logs/tdarr-node.log ~/Library/Logs/tdarr-watcher.log`.

**Gate 2 (Bloccante)**:
- `python3 -m py_compile scripts/tdarr/tdarr_watcher.py` → exit `0`
- `bash -n scripts/tdarr/tdarr_worker_*.sh` → exit `0`
- Verifica presenza di tutti e 4 gli script nel menu generato da `scripts/go.py` (`ls -l scripts/tdarr/*.sh` eseguibili).

### Fase 3 — Installazione `LaunchAgent`, Pulizia Legacy & SSoT
1. Creare `~/Library/LaunchAgents/org.pindaroli.tdarr-node.plist`:
   - `Label`: `org.pindaroli.tdarr-node`
   - `ProgramArguments`: `["/opt/homebrew/bin/python3", "/Users/olindo/prj/lab/k8s-lab/scripts/tdarr/tdarr_watcher.py"]` *(verificare `command -v python3` prima di scrivere)*
   - `StartInterval`: `15`, `RunAtLoad`: `true`
   - `EnvironmentVariables`: `PATH=/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin:/sbin:/usr/sbin`, `HOME=/Users/olindo`, `SOPS_AGE_KEY_FILE=/Users/olindo/.config/sops/age/keys.txt`
   - `StandardOutPath` / `StandardErrorPath`: `/Users/olindo/Library/Logs/tdarr-watcher.log`
2. Validare con `plutil -lint ~/Library/LaunchAgents/org.pindaroli.tdarr-node.plist`.
3. Caricare il `LaunchAgent`: `launchctl bootout "gui/$(id -u)" ~/Library/LaunchAgents/org.pindaroli.tdarr-node.plist 2>/dev/null || true; launchctl bootstrap "gui/$(id -u)" ~/Library/LaunchAgents/org.pindaroli.tdarr-node.plist`.
4. Cestinare con `/usr/bin/trash`: `tdarr/tadarr-script.applescript` e `~/Applications/tdarr-node/start_node.sh`.
5. Aggiornare `rete.json` e `wiki/entities/Tdarr.md`.

**Gate 3 (Bloccante)**:
- `plutil -lint ~/Library/LaunchAgents/org.pindaroli.tdarr-node.plist` → `OK`
- `launchctl print "gui/$(id -u)/org.pindaroli.tdarr-node"` → caricato senza errori
- `python3 scripts/network/validate_network.py && python3 scripts/wiki/build_wiki_context.py` → exit `0`

### Fase 4 — Verifica End-to-End Live (Test-Driven)
1. **Test auto-start live** (con `10.10.20.50:2049` e `tdarr-api.pindaroli.org:8266` UP):
   - Attendere 1 ciclo (≤ 20s) e lanciare `scripts/tdarr/tdarr_worker_status.sh` → verificare `/Volumes/arrdata/media` montato, `Tdarr_Node` attivo, connessione OK in `~/Library/Logs/tdarr-node.log` (nessun errore path `Tdarr_Node_Config.json`), e notifica Telegram ricevuta.
2. **Test pausa manuale (`stop` + persistenza oltre 15s)**:
   - Eseguire `scripts/tdarr/tdarr_worker_stop.sh` → verificare `Tdarr_Node` fermo e flag `paused` presente.
   - Attendere 20s → verificare che il `LaunchAgent` **non** abbia riavviato `Tdarr_Node`.
3. **Test ripresa (`start`)**:
   - Eseguire `scripts/tdarr/tdarr_worker_start.sh` → verificare flag rimosso e `Tdarr_Node` riavviato pulitamente.
4. *(Chiusura)*: archiviare questo piano (`status: archived`, `certified_for_ai: false`, `resolved: true`, `resolved_at: <data>`) e rieseguire `build_wiki_context.py`.

---

## 4. Piano di Rollback
1. Scaricare e rimuovere il `LaunchAgent`:
   `launchctl bootout "gui/$(id -u)" ~/Library/LaunchAgents/org.pindaroli.tdarr-node.plist` e cestinare il plist.
2. Fermare `Tdarr_Node` (`pkill -TERM -f Tdarr_Node || true`).
3. Ripristinare `tadarr-script.applescript` e `start_node.sh` dal Cestino (`~/.Trash/`) se necessario.
4. Rimuovere `scripts/tdarr/`, il symlink `~/Applications/configs` e `~/.local/state/tdarr-node/`.
5. Fare `git checkout -- rete.json wiki/entities/Tdarr.md` (o `git revert` se già committato) e rilanciare `validate_network.py && build_wiki_context.py`.
