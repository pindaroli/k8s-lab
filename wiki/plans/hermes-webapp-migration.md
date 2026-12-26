---
title: "Migrazione Hermes Agent: da Web Dashboard deprecata a Gateway Webapp (porta 9119)"
date: "2026-12-26"
reviewed_at: "2026-12-26"
completed_at: "2026-12-26"
status: archived
certified_for_ai: false
tags:
  - "#plan"
  - "#hermes"
  - "#mcp-host"
  - "#webapp"
  - "#docker"
provenance:
  - "docker/mcp/docker-compose.yaml"
  - "docker/mcp/dynamic.yaml"
  - "docker/hermes/s6/99-hermes-terminal.sh"
  - "rete.json"
  - "storage.json"
---

# Piano Operativo: Migrazione Hermes Agent da Web Dashboard a Gateway Webapp

## 1. Obiettivo & Decisioni Architetturali (`/grill-me` + Red Team Audit)

Eliminare la dipendenza dalla **Web Dashboard standalone deprecata** (`HERMES_DASHBOARD=1` / slot `s6 dashboard`) su **Hermes Agent v1.0.8** (`hermes-main`, host `mcp-host` `10.10.20.10`), passando alla **Webapp integrata nel gateway** (`webapp.enabled: true`) e sostituendo lo stack custom `ttyd` + monkey-patch FastAPI/HTML con il **Host Terminal nativo** della Webapp (`/api/host-terminal`).

| Area | Decisione | Motivazione & Evidenza Tecnica |
| :--- | :--- | :--- |
| **Host & Compose** | `mcp-host` (`10.10.20.10`), container `hermes-main` (`nousresearch/hermes-agent:v1.0.8`); Compose live in **`/opt/mcp-fleet/docker-compose.yaml`** (SSoT Git: `docker/mcp/docker-compose.yaml`) | Istanza H24 unica dopo la dismissione del failover OrbStack (2026-12-25). Directory verificata via `docker inspect`. |
| **Porta & Accesso** | **Mantenere porta `9119`** (`webapp.host: "0.0.0.0"`, `webapp.port: 9119`), **senza `webapp.public_url`** | Zero modifiche a Traefik (`docker/mcp/dynamic.yaml`), Homepage (`lab_mode_{full,eco,off}`), `rete.json` e firewall. Funzionano entrambi gli alias LAN/WireGuard (`hermes-internal.pindaroli.org` e `hermes.pindaroli.org`, entrambi solo Unbound interno `192.168.2.254` → `10.10.20.10`, nessun record pubblico Cloudflare). |
| **Reverse Proxy & Cookie/CSRF** | Aggiungere **`dashboard.trusted_proxies: ["172.20.0.1", "172.20.0.0/16"]`** in `config.yaml` | `mcp-traefik` (`172.18.0.8`) inoltra a `10.10.20.10:9119` arrivando a `hermes-main` dal bridge gateway `172.20.0.1`. Senza `trusted_proxies`, uvicorn ignora `X-Forwarded-Proto`/`For`, emette cookie senza `Secure`/`__Host-`, accorpa il rate-limit login su un solo IP e rischia `403` CSRF (`own_origin_cookie_writes=True`) sui client privi di `Sec-Fetch-Site`. |
| **Autenticazione** | Provider bundled `plugins/dashboard_auth/basic` alimentato **unicamente** da `env_file: /opt/hermes/.env` (`HERMES_DASHBOARD_BASIC_AUTH_{USERNAME,PASSWORD,SECRET}`) | Le variabili sono già in `/run/s6/container_environment/` ed ereditate da `gateway-default` (`#!/command/with-contenv sh`). **Nessuna copia ridondante** in `/opt/hermes/HermesMain/.env` (evita shadowing e duplicazione nei backup TrueNAS). Rimozione delle env var legacy/no-op (`HERMES_DASHBOARD`, `HERMES_DASHBOARD_HOST`, `HERMES_DASHBOARD_PORT`, `HERMES_AUTH_PROVIDER`). |
| **Web Terminal** | **Host Terminal nativo** della Webapp (`SurfacePolicy("webapp").host_terminal = True`, `/api/host-terminal`, UID `1000` `hermes`) | Elimina completamente `ttyd`, `ttyd-run.sh`, `terminal_proxy.py`, `terminal-inject.js` e i monkey-patch su `web_server.py`, `dashboard_auth/middleware.py` e `index.html` (che peraltro avrebbero rotto `apps/desktop/dist-webapp` e la receipt `hermes-build.json`). |
| **Accesso CLI (`kubectl`/`talosctl`)** | Spostare i mount `kubeconfig` e `talosconfig` da `/root/.*` a **`/opt/data/.kube/config:ro`** e **`/opt/data/.talos/config:ro`** (aggiornando `KUBECONFIG` e `TALOSCONFIG`) | Verificato live: `/root` è `0700 root:root`, quindi da UID `1000` (`hermes`) `/root/.kube/config` e `/root/.talos/config` danno `Permission denied`. I file host in `/opt/mcp-fleet/{kubernetes,talos}/` sono già `644 1000:1000`. |
| **Accesso Remoto VPN** | **WireGuard nativo OPNsense (`wg0`, `10.10.90.0/24`)** | I peer WireGuard (`pixel9`, `ipad`, `macfreud`) usano DNS `192.168.2.254` e instradano `10.10.20.0/24`: `https://hermes-internal.pindaroli.org` (e `https://hermes.pindaroli.org`) sono raggiungibili via Traefik senza esposizione Cloudflare. |

### Stato Live Verificato (2026-12-26)
- Versione: `Hermes Agent v1.0.8 (2026.9.24) · upstream a6a70598` (Docker, Python 3.14.9).
- Processo legacy attivo: `s6 dashboard` su `0.0.0.0:9119 --no-open --external-supervisor`; gateway supervisionato da s6 in `/run/hermes-service/gateway-default` (`hermes gateway run --replace`, UID `1000` `hermes`).
- Bundle Webapp già incluso e integro nell'immagine: `/opt/hermes/apps/desktop/dist-webapp` (`index.html` + `hermes-build.json`).
- `/opt/hermes/HermesMain/config.yaml` (`640 1000:1000`) non contiene ancora né `webapp:` né `dashboard:`.
- `/api/health` è in `PUBLIC_API_PATHS` (`dashboard_auth/public_paths.py:12`) e risponde `HTTP 200` senza autenticazione anche in modalità `webapp`.
- **Nota critica UID su `gateway.sock`**: `gateway/control_socket.py:483-496` impone `uid == os.getuid()` (`1000`). Tutti i comandi `docker exec` verso `hermes webapp ...` devono usare **`docker exec -u hermes`** (da `root` UID 0 falliscono).
- **Nota critica Silent Fallback**: in caso di errore di avvio del listener Webapp (`gateway/run_runtime_listener.py:179-203`), il gateway cattura l'eccezione, logga `Webapp unavailable: ...` in `/opt/hermes/HermesMain/logs/gateways/default/current` e ripiega silenziosamente su `127.0.0.1:<porta-effimera>`.

---

## 2. Fasi Operative & Gate di Test Bloccanti

### Fase 0 — Backup Preventivo & Audit Allineamento (Read-Only sul runtime)
1. Creare una directory di backup timestamped su `mcp-host` (`/opt/hermes/backup-webapp-migration-$(date +%Y%m%d-%H%M%S)`) e copiare in modalità preservata (`cp -a`):
   - `/opt/hermes/HermesMain/config.yaml`
   - `/opt/hermes/.env`
   - `/opt/mcp-fleet/docker-compose.yaml`
   - `/opt/hermes/s6/99-hermes-terminal.sh` e `/opt/hermes/s6/ttyd-run.sh`
   - `/opt/hermes/web/terminal_proxy.py` e `/opt/hermes/web/terminal-inject.js`
2. Verificare che:
   - i file in Git (`docker/mcp/docker-compose.yaml`, `docker/hermes/s6/99-hermes-terminal.sh`) abbiano lo stesso `sha256sum` delle copie live su `mcp-host`;
   - le 3 chiavi auth (`HERMES_DASHBOARD_BASIC_AUTH_USERNAME`, `_PASSWORD`, `_SECRET`) siano presenti in `/run/s6/container_environment/` (solo nomi chiave, **mai** stampare valori);
   - `/opt/mcp-fleet/kubernetes/kubeconfig` e `/opt/mcp-fleet/talos/talosconfig` abbiano permessi leggibili da UID `1000` (`644` o `640` con owner/group `1000`).

**Gate G0 (bloccante):**
```bash
ssh -o BatchMode=yes olindo@10.10.20.10 '
  BK=$(ls -1dt /opt/hermes/backup-webapp-migration-* | head -n1)
  echo "BACKUP_DIR=$BK" && ls -la "$BK"
  echo "--- s6 auth env keys (names only) ---"
  docker exec hermes-main sh -c "ls -1 /run/s6/container_environment/ | grep -E \"^HERMES_DASHBOARD_BASIC_AUTH_(USERNAME|PASSWORD|SECRET)$\" | sort"
  echo "--- kube/talos config perms ---"
  stat -c "%a %u:%g %n" /opt/mcp-fleet/kubernetes/kubeconfig /opt/mcp-fleet/talos/talosconfig /opt/hermes/HermesMain/config.yaml
'
```
- **Pass**: Backup completo presente e non vuoto (7 file); tutte e 3 le chiavi `HERMES_DASHBOARD_BASIC_AUTH_{USERNAME,PASSWORD,SECRET}` presenti in `/run/s6/container_environment/`; `kubeconfig` e `talosconfig` leggibili da UID `1000`.
- **Fail**: Fermarsi prima di modificare qualsiasi file.

---

### Fase 1 — Configurazione `webapp` & `dashboard.trusted_proxies` in `config.yaml`
1. Aggiornare `/opt/hermes/HermesMain/config.yaml` su `mcp-host` (preservando `chmod 640` e owner `1000:1000`) aggiungendo i due blocchi:
   ```yaml
   webapp:
     enabled: true
     host: "0.0.0.0"
     port: 9119
   dashboard:
     trusted_proxies:
       - "172.20.0.1"
       - "172.20.0.0/16"
   ```
   - Non impostare `webapp.public_url` (così Traefik serve correttamente sia `hermes-internal.pindaroli.org` sia `hermes.pindaroli.org` con cookie `__Host-*`/`Secure` e senza conflitti CSRF).
2. **Non** modificare né duplicare `/opt/hermes/.env` o `/opt/hermes/HermesMain/.env`.
3. Non riavviare ancora il container finché la Fase 2 non supera il Gate G2.

**Gate G1 (bloccante):**
```bash
ssh -o BatchMode=yes olindo@10.10.20.10 '
  docker exec -u hermes hermes-main python3 -c "
import yaml
d = yaml.safe_load(open(\"/opt/data/config.yaml\"))
w = d.get(\"webapp\") or {}
tp = (d.get(\"dashboard\") or {}).get(\"trusted_proxies\") or []
assert w.get(\"enabled\") is True and w.get(\"host\") == \"0.0.0.0\" and w.get(\"port\") == 9119, w
assert \"public_url\" not in w or not w[\"public_url\"], w
assert \"172.20.0.1\" in tp and \"172.20.0.0/16\" in tp, tp
print(\"OK:\", {\"webapp\": w, \"trusted_proxies\": tp})
" && stat -c "%a %u:%g %n" /opt/hermes/HermesMain/config.yaml
'
```
- **Pass**: `OK: {'webapp': {'enabled': True, 'host': '0.0.0.0', 'port': 9119}, 'trusted_proxies': ['172.20.0.1', '172.20.0.0/16']}` e `640 1000:1000 /opt/hermes/HermesMain/config.yaml`.
- **Fail**: Ripristinare `/opt/hermes/HermesMain/config.yaml` dal backup di Fase 0.

---

### Fase 2 — Snellimento `99-hermes-terminal.sh` & Aggiornamento `docker-compose.yaml` (Git + Sync)
1. **Aggiornare `docker/hermes/s6/99-hermes-terminal.sh` in Git**:
   - **Mantenere** invarianti di bootstrap 1–5:
     - symlink idempotente `/hermesAgent/common` → `/opt/data/common`;
     - convergenza UID/GID `hermes` → `1000:1000`;
     - bonifica socket UNIX/lock orfani + `chown` selettivo `/opt/data` (escluso `/opt/data/common`);
     - self-healing SQLite `journal_mode=DELETE`;
     - `/etc/profile.d/hermes_env.sh` (`umask 0002`, `HERMES_NODE`, prompt dinamico `hermes@${HERMES_NODE}` per UID non-zero / `root@${HERMES_NODE}` per UID 0, `git safe.directory '*'`) agganciato **anche a `/opt/data/.bashrc`** (owner `1000:1000`) per il Host Terminal nativo che gira come `hermes`.
   - **Rimuovere** gli step 6–8 del vecchio stack `ttyd`:
     - rimozione `sed -i` su `/opt/hermes/hermes_cli/web_dist/index.html`;
     - rimozione chiamata `python3 /opt/hermes/hermes_cli/terminal_proxy.py --install-hook`;
     - rimozione avvio servizio s6 `/run/service/ttyd`.
   - *(Non eliminare ancora `ttyd-run.sh`, `terminal_proxy.py`, `terminal-inject.js` dal repo o da `mcp-host`: restano pronti per rollback immediato fino alla Fase 4.)*
2. **Aggiornare `docker/mcp/docker-compose.yaml` in Git** (servizio `hermes-agent`):
   - **Rimuovere** le variabili d'ambiente legacy/morte:
     - `HERMES_DASHBOARD: "1"`
     - `HERMES_DASHBOARD_HOST: "0.0.0.0"`
     - `HERMES_DASHBOARD_PORT: "9119"`
     - `HERMES_AUTH_PROVIDER: "password"`
   - **Aggiornare** le variabili CLI per UID `1000`:
     - `KUBECONFIG: "/opt/data/.kube/config"`
     - `TALOSCONFIG: "/opt/data/.talos/config"`
   - **Aggiornare** i volume mount:
     - `/opt/mcp-fleet/kubernetes/kubeconfig:/opt/data/.kube/config:ro`
     - `/opt/mcp-fleet/talos/talosconfig:/opt/data/.talos/config:ro`
   - **Rimuovere** i 4 mount del vecchio Web Terminal custom:
     - `/opt/hermes/bin/ttyd:/usr/local/bin/ttyd:ro`
     - `/opt/hermes/s6/ttyd-run.sh:/etc/services.d/ttyd/run:ro`
     - `/opt/hermes/web/terminal_proxy.py:/opt/hermes/hermes_cli/terminal_proxy.py:ro`
     - `/opt/hermes/web/terminal-inject.js:/opt/hermes/hermes_cli/web_dist/terminal-inject.js:ro`
   - **Mantenere invariati**:
     - `ports: ["10.10.20.10:9119:9119"]`
     - `env_file: ["/opt/hermes/.env"]`
     - `command: ["hermes", "gateway", "run"]`
     - mount `/opt/hermes/HermesMain:/opt/data`, `/opt/hermes/common:/opt/data/common`, `kubectl:ro`, `talosctl:ro`, `99-hermes-terminal.sh:ro`
     - `healthcheck.test: ["CMD", "curl", "-fsS", "http://localhost:9119/api/health"]`, aumentando `start_period` da `30s` a **`45s`** (per assorbire il cold start completo del gateway + plugin discovery).
3. **Sincronizzare i due file su `mcp-host`**:
   ```bash
   scp docker/hermes/s6/99-hermes-terminal.sh olindo@10.10.20.10:/opt/hermes/s6/99-hermes-terminal.sh
   scp docker/mcp/docker-compose.yaml olindo@10.10.20.10:/opt/mcp-fleet/docker-compose.yaml
   ssh -o BatchMode=yes olindo@10.10.20.10 "chmod 755 /opt/hermes/s6/99-hermes-terminal.sh"
   ```

**Gate G2 (bloccante):**
```bash
bash -n docker/hermes/s6/99-hermes-terminal.sh && \
sha256sum docker/hermes/s6/99-hermes-terminal.sh docker/mcp/docker-compose.yaml && \
ssh -o BatchMode=yes olindo@10.10.20.10 '
  sha256sum /opt/hermes/s6/99-hermes-terminal.sh /opt/mcp-fleet/docker-compose.yaml && \
  cd /opt/mcp-fleet && docker compose config --quiet && echo "COMPOSE_VALID=OK"
'
```
- **Pass**: `bash -n` exit 0; checksum SHA-256 identici tra repo locale e `mcp-host`; `docker compose config --quiet` exit 0 (`COMPOSE_VALID=OK`).
- **Fail**: Correggere la sintassi o ripristinare i file dal backup di Fase 0 prima di procedere al cutover.

---

### Fase 3 — Cutover su `mcp-host` & Verifica End-to-End
1. Ricreare il solo container `hermes-agent` dalla directory `/opt/mcp-fleet`:
   ```bash
   ssh -o BatchMode=yes olindo@10.10.20.10 "cd /opt/mcp-fleet && docker compose up -d --no-deps --force-recreate hermes-agent"
   ```
2. Attendere che `hermes-main` diventi `healthy` (fino a ~60s).

**Gate G3 (bloccante):**
```bash
ssh -o BatchMode=yes olindo@10.10.20.10 '
  echo "=== 1. Container Health ==="
  docker inspect -f "{{.State.Health.Status}}" hermes-main
  echo "=== 2. Webapp Status (as UID 1000 hermes!) ==="
  docker exec -u hermes hermes-main hermes webapp --status
  echo "=== 3. Gateway s6 Log Audit (check no silent fallback) ==="
  tail -n 30 /opt/hermes/HermesMain/logs/gateways/default/current
  echo "=== 4. Active Processes ==="
  docker exec hermes-main ps aux | grep -E "dashboard|ttyd|gateway" | grep -v grep
  echo "=== 5. /api/health Direct & Traefik + Redirect Check ==="
  curl -fsS http://10.10.20.10:9119/api/health && echo ""
  curl -fsS https://hermes-internal.pindaroli.org/api/health && echo ""
  curl -sSI https://hermes-internal.pindaroli.org/ | grep -iE "^(HTTP/|location:)"
  echo "=== 6. CLI Access as UID 1000 hermes (Host Terminal readiness) ==="
  docker exec -u hermes hermes-main sh -c "id && test -r \"\$KUBECONFIG\" && test -r \"\$TALOSCONFIG\" && kubectl version --client --short 2>/dev/null || kubectl version --client && talosctl version --client --short"
'
```
- **Pass**:
  1. `hermes-main` è **`healthy`**.
  2. `docker exec -u hermes hermes-main hermes webapp --status` conferma stato attivo su `0.0.0.0:9119` (exit 0).
  3. Il log `/opt/hermes/HermesMain/logs/gateways/default/current` **non** riporta `Webapp unavailable` né `DashboardAuthRefusal`.
  4. Processo `hermes gateway run --replace` attivo; **nessun** processo `hermes dashboard --host 0.0.0.0 --port 9119` né `ttyd` attivo.
  5. `/api/health` risponde `HTTP 200` JSON (`"ok": true`, `"auth_required": true`) sia su `http://10.10.20.10:9119/api/health` sia via Traefik `https://hermes-internal.pindaroli.org/api/health`; `GET https://hermes-internal.pindaroli.org/` risponde `302` → `/login` (nessun redirect loop).
  6. Da UID `1000` (`hermes`), `$KUBECONFIG` e `$TALOSCONFIG` sono leggibili e `kubectl`/`talosctl` rispondono senza errori.
  7. **Verifica manuale utente da browser (LAN + test WireGuard)**:
     - Login con password su `https://hermes-internal.pindaroli.org` (e opzionale verifica alias `https://hermes.pindaroli.org`).
     - **Banner di deprecazione scomparso**.
     - DevTools → Application → Cookies: presenti `__Host-hermes_session_at_*` e `__Host-hermes_webapp_signin_*` con attributi **`Secure; HttpOnly; SameSite=Lax`** (conferma che `dashboard.trusted_proxies` è attivo).
     - Test operazione `POST` autenticata (es. invio messaggio chat o salvataggio preferenza) → nessun errore `403` da `own_origin_cookie_writes`.
     - Apertura **Host Terminal nativo** dalla UI Webapp: shell funzionante in `/opt/data` come `uid=1000(hermes)`, `kubectl get nodes` e `talosctl version --client` operativi.
- **Fail**: Eseguire immediatamente il Rollback (§3).

---

### Fase 4 — Consolidamento Documentazione, Cleanup & Chiusura
1. Verificare che le card Homepage (`lab_mode_full`, `lab_mode_eco`, `lab_mode_off`) mostrino Hermes verde (`siteMonitor: http://10.10.20.10:9119/api/health`).
2. Dopo conferma positiva di Gate G3 (o soak test), rimuovere i file obsoleti dello stack `ttyd` non più montati:
   - in Git: `docker/hermes/s6/ttyd-run.sh`, `docker/hermes/web/terminal_proxy.py`, `docker/hermes/web/terminal-inject.js`;
   - su `mcp-host`: `/opt/hermes/s6/ttyd-run.sh`, `/opt/hermes/web/`, `/opt/hermes/bin/ttyd` *(previa conferma utente prima di rimozioni definitive su host)*.
3. Aggiornare eventuali riferimenti obsoleti a `HERMES_DASHBOARD=1` e `ttyd` nelle entità wiki pertinenti.
4. Archiviare questo piano (`status: archived`, `certified_for_ai: false`, `completed_at: <data>`).
5. Eseguire validazione prima del commit:
   ```bash
   python3 scripts/network/validate_network.py && python3 scripts/wiki/build_wiki_context.py
   ```

---

## 3. Piano di Rollback

Se un qualsiasi gate (G1–G3) fallisce o emergono regressioni critiche nella UI Webapp o nel Host Terminal nativo:

*(Nota: le modifiche in-container sul layer writable dell'immagine, come `web_server.py` / `middleware.py` / `web_dist/index.html`, vengono rigenerate da zero al `--force-recreate`, mentre `ttyd-run.sh`, `terminal_proxy.py` e `terminal-inject.js` non vengono rimossi prima della Fase 4.)*

1. Ripristinare su `mcp-host` i 3 file dal backup di Fase 0 (mantenendo owner e permessi):
   ```bash
   ssh -o BatchMode=yes olindo@10.10.20.10 '
     BK=$(ls -1dt /opt/hermes/backup-webapp-migration-* | head -n1)
     cp -a "$BK/config.yaml" /opt/hermes/HermesMain/config.yaml
     chown 1000:1000 /opt/hermes/HermesMain/config.yaml && chmod 640 /opt/hermes/HermesMain/config.yaml
     cp -a "$BK/docker-compose.yaml" /opt/mcp-fleet/docker-compose.yaml
     cp -a "$BK/99-hermes-terminal.sh" /opt/hermes/s6/99-hermes-terminal.sh
     chmod 755 /opt/hermes/s6/99-hermes-terminal.sh
   '
   ```
2. Ricreare il container in `/opt/mcp-fleet`:
   ```bash
   ssh -o BatchMode=yes olindo@10.10.20.10 "cd /opt/mcp-fleet && docker compose up -d --no-deps --force-recreate hermes-agent"
   ```
3. Allineare il working tree Git locale (`git checkout -- docker/mcp/docker-compose.yaml docker/hermes/s6/99-hermes-terminal.sh`).
4. Verificare il ripristino completo:
   ```bash
   ssh -o BatchMode=yes olindo@10.10.20.10 '
     docker inspect -f "{{.State.Health.Status}}" hermes-main && \
     curl -fsS http://10.10.20.10:9119/api/health && echo "" && \
     docker exec hermes-main ps aux | grep -E "dashboard|ttyd|gateway" | grep -v grep
   '
   ```
   - **Criterio di Rollback riuscito**: `hermes-main` = `healthy`, `/api/health` = `200`, processi `hermes dashboard --host 0.0.0.0 --port 9119` e `ttyd` nuovamente attivi.
