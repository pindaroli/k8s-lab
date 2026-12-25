---
title: "Piano: Upgrade Tdarr 2.70.01 → 3.14.00, Migrazione Helm-First e Script Upgrade Mac Studio"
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
  - "#helm"
  - "#kubernetes"
  - "#upgrade"
---

# Piano: Upgrade Tdarr `2.70.01` → `3.14.00` (Clean Slate + Helm-First + Mac Studio Sync)

Piano definito tramite `/grill-me` e sottoposto a revisione critica su stato live del cluster, TrueNAS e manifest OCI di `ghcr.io/haveagitgat/tdarr:3.14.00`. Aggiorna Tdarr dalla `2.70.01` (Node.js) alla **`3.14.00`** (motore nativo Rust) ripartendo da un DB vergine (*clean slate*), migra il workload Kubernetes dai manifest YAML sparsi (`tdarr/k8s/`) a un **Micro Project Chart Helm** in `k8s-lab` conforme alla Golden Rule *Helm-First*, e introduce uno script ripetibile `./go` per mantenere sincronizzato il worker `MacStudio-Node`.

---

## 1. Decisioni Architetturali Confermate (`/grill-me` + Revisione Critica)

| Decisione | Scelta |
| :--- | :--- |
| **Target release** | **`3.14.00`** — Server K8s `ghcr.io/haveagitgat/tdarr:3.14.00`, Worker Mac Studio `https://storage.tdarr.io/versions/3.14.00/darwin_arm64/Tdarr_Node.zip`. |
| **Packaging K8s (Helm-First)** | Micro Project Chart in `k8s-lab/helm-charts/tdarr/` (`Chart.yaml` SemVer `0.1.0`, `appVersion: "3.14.00"`) + override `k8s-lab/tdarr/tdarr-values.yaml`, release Helm `tdarr` nel namespace `tdarr`. Tutto resta dentro `k8s-lab` (nessun repo separato, nessuna dipendenza `bjw-s`). |
| **Porte & Env v3** | Allineamento alla porta WebUI nativa di `3.14.00` (**`8265`**, `WEB_UI_PORT: "8265"` e `webUIPort: "8265"`, evitando la collisione con `NODE_PORT=8267` del manifest OCI `3.14.00`), API su **`8266`** (`SERVER_PORT: "8266"` e `serverPort: "8266"`), `serverIP: "0.0.0.0"`, `internalNode: "false"`, `inContainer: "true"`, `auth: "false"`, `enableDockerAutoUpdater: "false"`. `revisionHistoryLimit: 3`. `initWaitForInternet` opzionale (`enabled: false` di default per evitare blocchi su `busybox` HTTPS/WAN). |
| **Ingress Traefik & WebSocket** | Unificazione in `ingressroute.yaml`: sia `tdarr-ui-external` (`tdarr.pindaroli.org`, con middleware `traefik/oauth2-auth` e regola `CF-Ray \|\| RFC1918`) sia `tdarr-ui-internal` (`tdarr-internal.pindaroli.org`) instradano `PathPrefix(/api)` → `:8266` e `/` → `:8265`. `ServersTransport/tdarr-transport` con `dialTimeout: 30s` e **nessun `responseHeaderTimeout` / `idleConnTimeout` restrittivo** (`0s`) per non interrompere Socket.IO/WebSocket. |
| **Storage PV/PVC & Clean Slate** | Stop `MacStudio-Node` → scale-down `tdarr-server` a `0` → **snapshot ZFS leggera** su TrueNAS `stripe/k8s-arr@pre-tdarr-3.14.00` (via SSH `olindo@10.10.20.50` con `sudo -n zfs snapshot` o MCP `truenas-master-mcp`) → svuotamento con `sudo -n` di `/mnt/stripe/k8s-arr/tdarr-config` (rimuove anche `perm/puid` e `perm/pgid` `root:root`) e `tdarr-cache` → ricreazione esplicita di `/mnt/stripe/k8s-arr/tdarr-config/configs` con permessi **`777`** e owner **`olindo:k8s`** (evita che `subPath: configs` venga creato `root:root 755`). In Helm, `PV/pv-tdarr-config` e `PVC/tdarr-config` protetti da `helm.sh/resource-policy: keep`. |
| **Pulizia manifest sparsi & SSoT** | Cestinazione di `tdarr/k8s/{tdarr-deployment.yaml,tdarr.yaml,tdarr-traefik-tweaks.yaml,metallb-tdarr.yaml}` via `/usr/bin/trash`. Spostamento della reference MetalLB in `metallb/tdarr-api-pool.yaml` (allineata ai `nodeSelectors` live `talos-cp-01/02`) senza toccare live `metallb-system`. Fix del widget rotto in `homepage/external/services.yaml` (`tdarr-server` → `tdarr-service.tdarr.svc.cluster.local:8266`) e pulizia campo obsoleto `unmappedNodeCache` in `tdarr/configs/Tdarr_Node_Config.json`. |
| **Worker Mac Studio** | Nuovo script eseguibile `scripts/tdarr/tdarr_worker_upgrade.sh` (visibile in `./go`): legge la versione target da `$1` o `http://tdarr-api.pindaroli.org:8266/api/v2/status`, supporta **idempotenza** (salta se già alla stessa versione salvo `--force`, tracciata in `~/.local/state/tdarr-node/installed_version`), verifica HTTP 200 dello zip prima di fermare il nodo, esegue `chmod +x` + `xattr -dr com.apple.quarantine` + `test -x Tdarr_Node`, preserva `patch_axios_errors.js`, mantiene backup `~/Applications/tdarr-node.bak-<ts>` e implementa **rollback automatico** se l'avvio del nuovo binario fallisce. |

---

## 2. File da Creare, Modificare o Rimuovere

### Nuovi file
- `helm-charts/tdarr/Chart.yaml` (`version: 0.1.0`, `appVersion: "3.14.00"`)
- `helm-charts/tdarr/values.yaml` (default parametrici, nessun IP hardcoded nei template)
- `helm-charts/tdarr/templates/_helpers.tpl`
- `helm-charts/tdarr/templates/storage.yaml` (`PV/pv-tdarr-config` con `ReclaimPolicy: Retain` + `PVC/tdarr-config`, entrambi con `helm.sh/resource-policy: keep`)
- `helm-charts/tdarr/templates/deployment.yaml` (`Deployment/tdarr-server` con `strategy: Recreate`, `revisionHistoryLimit: 3`, porte `8265`/`8266`, env v3 `auth=false`, `serverIP=0.0.0.0`, `internalNode=false`, `initContainer` opzionale, volumi NFS `media` RO e `cache` RW, readiness/liveness probe HTTP/TCP su `8266`)
- `helm-charts/tdarr/templates/service.yaml` (`Service/tdarr-service` LoadBalancer su `tdarr-api-pool` / `10.10.20.61`, porte `8266` API e `8265` WebUI)
- `helm-charts/tdarr/templates/ingressroute.yaml` (`ServersTransport/tdarr-transport` WebSocket-safe + `IngressRoute/tdarr-ui-external` con `oauth2-auth` + `/api` `:8266` + `/` `:8265` + `IngressRoute/tdarr-ui-internal` con `/api` `:8266` + `/` `:8265`)
- `tdarr/tdarr-values.yaml` (override homelab)
- `metallb/tdarr-api-pool.yaml` (reference allineata al live `metallb-system` con `nodeSelectors: talos-cp-01, talos-cp-02`)
- `scripts/tdarr/tdarr_worker_upgrade.sh` — `# Aggiorna Tdarr_Node sul Mac Studio alla versione del server K8s`

### File da aggiornare
- `tdarr/configs/Tdarr_Node_Config.json` (pulizia campo legacy `unmappedNodeCache` → `"/tmp/tdarr-cache/unmapped"`)
- `homepage/external/services.yaml` (fix widget Tdarr: `http://tdarr-service.tdarr.svc.cluster.local:8266` al posto di `tdarr-server`)
- `wiki/entities/Tdarr.md` (versione `3.14.00` motore Rust, release Helm `helm-charts/tdarr/` + `tdarr/tdarr-values.yaml`, porta `8265`, `auth=false`, `tdarr_worker_upgrade.sh`)

### File da cestinare (`/usr/bin/trash`)
- `tdarr/k8s/tdarr-deployment.yaml`
- `tdarr/k8s/tdarr.yaml`
- `tdarr/k8s/tdarr-traefik-tweaks.yaml`
- `tdarr/k8s/metallb-tdarr.yaml` (dopo spostamento in `metallb/tdarr-api-pool.yaml`) e la directory vuota `tdarr/k8s/`

---

## 3. Fasi Operative e Gate di Test Bloccanti

### Fase 1 — Creazione Project Chart Helm & Script Upgrade Mac Studio (Zero impatto live)
1. Creare il Micro Project Chart in `helm-charts/tdarr/` (`Chart.yaml`, `values.yaml`, `templates/{_helpers.tpl,storage.yaml,deployment.yaml,service.yaml,ingressroute.yaml}`).
2. Creare `tdarr/tdarr-values.yaml` con:
   - `image`: `repository: ghcr.io/haveagitgat/tdarr`, `tag: "3.14.00"`
   - `env`: `TZ: "Europe/Rome"`, `PUID: "1000"`, `PGID: "1000"`, `serverIP: "0.0.0.0"`, `serverPort: "8266"`, `SERVER_PORT: "8266"`, `webUIPort: "8265"`, `WEB_UI_PORT: "8265"`, `internalNode: "false"`, `inContainer: "true"`, `auth: "false"`, `enableDockerAutoUpdater: "false"`
   - `initWaitForInternet.enabled: false`
   - `resources`: `requests: {cpu: 100m, memory: 256Mi}`, `limits: {cpu: "1", memory: 1Gi}`
   - `storage`: `nfsServer: "10.10.50.50"`, `configShare: "/mnt/stripe/k8s-arr/tdarr-config"`, `mediaShare: "/mnt/oliraid/arrdata/media"`, `cacheShare: "/mnt/stripe/k8s-arr/tdarr-cache"`
   - `service`: `loadBalancerIP: "10.10.20.61"`, `metallbPool: "tdarr-api-pool"`, `apiPort: 8266`, `webUIPort: 8265`
   - `ingress`: `externalHost: tdarr.pindaroli.org` (con `oauth2-auth` e regola `CF-Ray || RFC1918`, route `/api` → `:8266` e `/` → `:8265`), `internalHost: tdarr-internal.pindaroli.org` (route `/api` → `:8266` e `/` → `:8265`), `tlsSecret: pindaroli-wildcard-tls`, `serversTransport` con `dialTimeout: 30s` (senza `responseHeaderTimeout`/`idleConnTimeout` restrittivi)
3. Creare `metallb/tdarr-api-pool.yaml` allineato alle risorse live in `metallb-system`.
4. Aggiornare `unmappedNodeCache` in `tdarr/configs/Tdarr_Node_Config.json`.
5. Creare `scripts/tdarr/tdarr_worker_upgrade.sh` (`chmod +x`) con:
   - Supporto argomenti: `[versione_target]` e `--force`.
   - Rilevazione versione server da `http://tdarr-api.pindaroli.org:8266/api/v2/status` (`.version`).
   - Check idempotenza confrontando con `~/.local/state/tdarr-node/installed_version` (se uguale e senza `--force`, esce con `0` senza riscaricare ~440 MB).
   - Verifica `curl -fsI https://storage.tdarr.io/versions/<ver>/darwin_arm64/Tdarr_Node.zip` prima di fermare il worker.
   - Download con `curl -fSL --retry 3` in directory temporanea, `unzip -q`, `chmod +x Tdarr_Node Tdarr_Node_Tray`, `xattr -dr com.apple.quarantine` (difensivo), verifica `test -x Tdarr_Node`, copia `patch_axios_errors.js` dalla directory corrente.
   - Stop worker (`tdarr_worker_stop.sh`), swap atomico `~/Applications/tdarr-node` → `~/Applications/tdarr-node.bak-<ts>` e `new` → `~/Applications/tdarr-node`, riavvio (`tdarr_worker_start.sh`).
   - Verifica avvio + log `Node version <ver> matches Server version <ver>` (solo sulle nuove righe di `tdarr-node.log` aggiunte dopo il timestamp di avvio); in caso di fallimento, **rollback automatico** a `tdarr-node.bak-<ts>` e exit `1`.
   - In caso di successo, scrive `<ver>` in `~/.local/state/tdarr-node/installed_version`.

**Gate 1 (Bloccante — Validazione statica)**:
- `helm lint helm-charts/tdarr -f tdarr/tdarr-values.yaml` → exit `0`
- `helm template tdarr helm-charts/tdarr -f tdarr/tdarr-values.yaml -n tdarr > /tmp/tdarr-rendered.yaml` → exit `0`, verificando: `PV`/`PVC` con `helm.sh/resource-policy: keep`, `Deployment` (`3.14.00`, `auth: "false"`, `WEB_UI_PORT: "8265"`, `serverIP: "0.0.0.0"`, `revisionHistoryLimit: 3`), `Service` (`10.10.20.61`, porte `8266` e `8265`), `ServersTransport`, `IngressRoute` (`tdarr-ui-external` con `oauth2-auth` + `/api` e `tdarr-ui-internal` con `/api`)
- `bash -n scripts/tdarr/tdarr_worker_upgrade.sh` → exit `0` e visibile nel menu di `./go`

---

### Fase 2 — Stop Servizi, Snapshot ZFS Paracadute & Clean Slate Storage
> [!CAUTION]
> **Gate di conferma distruttiva**: prima di eseguire la pulizia di `/mnt/stripe/k8s-arr/tdarr-config` e `/mnt/stripe/k8s-arr/tdarr-cache`, verificare che la snapshot ZFS `stripe/k8s-arr@pre-tdarr-3.14.00` esista davvero su TrueNAS e mostrare il listing esatto del perimetro.

1. Fermare il worker Mac Studio e mettere in pausa il watcher:
   `scripts/tdarr/tdarr_worker_stop.sh`
2. Scalare a `0` il deployment legacy su K8s e attendere la terminazione effettiva del pod:
   `kubectl scale deployment/tdarr-server -n tdarr --replicas=0 && kubectl wait --for=delete pod -l app=tdarr-server -n tdarr --timeout=60s`
3. Creare la snapshot ZFS paracadute su TrueNAS (`stripe/k8s-arr@pre-tdarr-3.14.00`):
   - Via SSH passwordless `ssh -o BatchMode=yes olindo@10.10.20.50 "sudo -n zfs snapshot stripe/k8s-arr@pre-tdarr-3.14.00 && zfs list -t snapshot stripe/k8s-arr@pre-tdarr-3.14.00"` (o MCP `truenas-master-mcp` `create_snapshot`).
4. Su TrueNAS (`ssh -o BatchMode=yes olindo@10.10.20.50`), svuotare con `sudo -n` il contenuto di `/mnt/stripe/k8s-arr/tdarr-config` (inclusi `perm/puid`, `perm/pgid` `root:root`) e `/mnt/stripe/k8s-arr/tdarr-cache`, ricreare `/mnt/stripe/k8s-arr/tdarr-config/configs` e allineare permessi/owner secondo la Golden Rule NFS Storage Schema:
   - `sudo -n rm -rf /mnt/stripe/k8s-arr/tdarr-config/* /mnt/stripe/k8s-arr/tdarr-config/.[!.]* /mnt/stripe/k8s-arr/tdarr-cache/* 2>/dev/null || true`
   - `sudo -n mkdir -p /mnt/stripe/k8s-arr/tdarr-config/configs /mnt/stripe/k8s-arr/tdarr-cache`
   - `sudo -n chown -R olindo:k8s /mnt/stripe/k8s-arr/tdarr-config /mnt/stripe/k8s-arr/tdarr-cache`
   - `sudo -n chmod -R 777 /mnt/stripe/k8s-arr/tdarr-config /mnt/stripe/k8s-arr/tdarr-cache`

**Gate 2 (Bloccante)**:
- `scripts/tdarr/tdarr_worker_status.sh` → `Tdarr_Node PID: STOPPED` e `Flag paused: ACTIVE`
- `kubectl get pods -n tdarr` → nessun pod `tdarr-server` attivo (eventuali vecchi pod `Completed` saranno rimossi dal `delete deploy`)
- `zfs list -t snapshot stripe/k8s-arr@pre-tdarr-3.14.00` → presente su TrueNAS
- `ls -ld /mnt/stripe/k8s-arr/tdarr-config /mnt/stripe/k8s-arr/tdarr-config/configs /mnt/stripe/k8s-arr/tdarr-cache` → esistenti, `drwxrwxrwx olindo k8s`, vuote

---

### Fase 3 — Cutover Helm (`3.14.00`) nel Namespace `tdarr` & Pulizia Legacy
1. Rimuovere ordinatamente le vecchie risorse loose YAML nel namespace `tdarr` (mantenendo namespace `tdarr`, Secret TLS `pindaroli-wildcard-tls` e risorse `metallb-system`):
   - `kubectl delete deploy/tdarr-server svc/tdarr-service ingressroute/tdarr-ui-external ingressroute/tdarr-ui-internal serverstransport/tdarr-transport -n tdarr --wait=true`
   - `kubectl delete pvc/tdarr-config -n tdarr --wait=true`
   - `kubectl delete pv/pv-tdarr-config --wait=true` *(eseguito solo dopo la sparizione del PVC, evitando blocchi sul finalizer `pv-protection`; `ReclaimPolicy: Retain` non tocca i dati NFS)*
2. Installare la release Helm `tdarr`:
   `helm upgrade --install tdarr helm-charts/tdarr -f tdarr/tdarr-values.yaml -n tdarr`
3. Attendere il rollout completo del pod `tdarr-server`:
   `kubectl rollout status deployment/tdarr-server -n tdarr --timeout=180s`
4. Cestinare via `/usr/bin/trash` i vecchi manifest in `tdarr/k8s/` e la directory vuota `tdarr/k8s/`.

**Gate 3 (Bloccante — Server `3.14.00` UP & Healthy)**:
- `helm list -n tdarr` → `tdarr`, status `deployed`, chart `tdarr-0.1.0`, appVersion `3.14.00`
- `kubectl get pvc tdarr-config -n tdarr` → `Bound` su `pv-tdarr-config`
- `kubectl get svc tdarr-service -n tdarr` → `EXTERNAL-IP: 10.10.20.61`, porte `8266` e `8265`
- `curl -sS http://tdarr-api.pindaroli.org:8266/api/v2/status` → `"status":"good"` e `"version":"3.14.00"`
- `curl -sSI https://tdarr-internal.pindaroli.org` → HTTP `200` (WebUI su `8265`, nessun blocco login grazie ad `auth=false`)
- `curl -sS https://tdarr-internal.pindaroli.org/api/v2/status` → `"version":"3.14.00"` (route `/api` funzionante)
- `curl -sSI https://tdarr.pindaroli.org` → protetto da OAuth2 (`302` / `401`, mai aperto pubblicamente senza auth)
- `kubectl logs -n tdarr deploy/tdarr-server --tail=50` → avvio pulito su motore Rust v3 senza errori permessi o crash loop

---

### Fase 4 — Upgrade Worker Mac Studio (`3.14.00`), Fix Homepage, Verifica E2E & Chiusura SSoT
1. Eseguire lo script `scripts/tdarr/tdarr_worker_upgrade.sh` *(rileva `3.14.00`, scarica `darwin_arm64/Tdarr_Node.zip`, aggiorna `~/Applications/tdarr-node/`, preserva `patch_axios_errors.js`, riavvia il nodo e registra `3.14.00` in `installed_version`)*.
2. Verificare idempotenza: rilanciare `scripts/tdarr/tdarr_worker_upgrade.sh` senza `--force` → deve uscire subito con messaggio "già aggiornato a 3.14.00" (zero download).
3. Verificare stabilità sotto `LaunchAgent`: attendere >20s (almeno 1 ciclo di `org.pindaroli.tdarr-node`) e lanciare `scripts/tdarr/tdarr_worker_status.sh` + confermare notifica Telegram.
4. Correggere il widget Tdarr in `homepage/external/services.yaml` (`http://tdarr-service.tdarr.svc.cluster.local:8266`) — rollout Homepage secondo skill `homepage-manager` se richiesto/attivo.
5. Aggiornare `wiki/entities/Tdarr.md` (versione `3.14.00`, motore Rust, chart Helm `helm-charts/tdarr/`, porta `8265`, `auth=false`, `tdarr_worker_upgrade.sh`).
6. Validare SSoT e rigenerare wiki:
   `python3 scripts/network/validate_network.py && python3 scripts/wiki/build_wiki_context.py`
7. *(Chiusura)*: archiviare questo piano (`status: archived`, `certified_for_ai: false`, `resolved: true`, `resolved_at: <data>`) e rieseguire `build_wiki_context.py`. *(La cartella `~/Applications/tdarr-node.bak-*` e la snapshot ZFS `stripe/k8s-arr@pre-tdarr-3.14.00` restano disponibili come paracadute per qualche giorno prima della pulizia manuale.)*

**Gate 4 (Bloccante — E2E Finale)**:
- `scripts/tdarr/tdarr_worker_status.sh` → `NFS: UP`, `Tdarr: UP`, `MOUNTED`, `Tdarr_Node` attivo, `paused: OFF`, `LaunchAgent last exit code = 0`
- Nuove righe post-avvio di `~/Library/Logs/tdarr-node.log` contengono `Node version 3.14.00 matches Server version 3.14.00` (nessun falso positivo da log storici `2.70.01`, zero `401/403` o `ENOENT`)
- Seconda esecuzione di `scripts/tdarr/tdarr_worker_upgrade.sh` (senza `--force`) → exit `0` senza download (idempotenza verificata)
- `python3 scripts/network/validate_network.py && python3 scripts/wiki/build_wiki_context.py` → exit `0`

---

## 4. Piano di Rollback
1. **Rollback Mac Studio Node (<30s)**:
   - `scripts/tdarr/tdarr_worker_stop.sh`
   - Ripristinare `~/Applications/tdarr-node.bak-<timestamp>` → `~/Applications/tdarr-node` e rimuovere `~/.local/state/tdarr-node/installed_version`.
2. **Rollback Server K8s + DB (<2 min)**:
   - Scalare a `0` `tdarr-server`: `kubectl scale deployment/tdarr-server -n tdarr --replicas=0 && kubectl wait --for=delete pod -l app=tdarr-server -n tdarr --timeout=60s`.
   - Ripristinare i dati `tdarr-config` dalla snapshot ZFS TrueNAS `stripe/k8s-arr@pre-tdarr-3.14.00`:
     `ssh -o BatchMode=yes olindo@10.10.20.50 "sudo -n rm -rf /mnt/stripe/k8s-arr/tdarr-config/* && sudo -n cp -a /mnt/stripe/k8s-arr/.zfs/snapshot/pre-tdarr-3.14.00/tdarr-config/. /mnt/stripe/k8s-arr/tdarr-config/"`
   - Riportare il server a `2.70.01` via Helm (`helm upgrade tdarr helm-charts/tdarr -f tdarr/tdarr-values.yaml --set image.tag=2.70.01 --set service.webUIPort=8267 --set env.webUIPort=8267 -n tdarr`) oppure `helm uninstall tdarr -n tdarr` + ripristino manifest da Git/Cestino.
3. **Ripresa worker**: `scripts/tdarr/tdarr_worker_start.sh` e verifica `Node version 2.70.01 matches Server version 2.70.01`.
