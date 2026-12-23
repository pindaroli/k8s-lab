---
title: "Piano Operativo: Aggiornamento Progressivo degli Stack Docker (TrueNAS, MCP Fleet, OrbStack) + Allineamento K8s"
type: plan
status: archived
certified_for_ai: false
created_at: 2026-12-22
archived_at: 2026-12-23
resolved: true
tags:
  - "#plan"
  - "#docker"
  - "#upgrade"
  - "#truenas"
  - "#mcp-fleet"
  - "#orbstack"
  - "#traefik"
  - "#hermes"
  - "#postgres"
  - "#kubernetes"
---

# Piano Operativo: Aggiornamento Progressivo degli Stack Docker (+ Allineamento K8s)

> [!IMPORTANT]
> **Prerequisito Obbligatorio (Strada 1)**: completare prima il piano [[stripe-zfs-dataset-rationalization]], in modo da avere `stripe/hermesAgent` e `stripe/bitmagnet-postgres` come dataset ZFS dedicati (`recordsize=16K`) con snapshot e replica su `oliraid/backup-stripe` già attivi prima di avviare gli upgrade.

## 1. Obiettivo e Perimetro
Aggiornare in modo **graduale, verificabile (Test-Driven) e reversibile** tutti i componenti di terze parti presenti nei 4 stack Docker Compose del repository, portandoli alle ultime release stabili verificate al `2026-12-22`, seguito da una **Onda 5 dedicata** all'allineamento delle istanze Kubernetes (`Homepage`, `Traefik`, verifica `OAuth2 Proxy`) una volta validati `ECO` e `OFF`:

- `docker/truenas/docker-compose.yaml` (host TrueNAS `10.10.20.50`)
- `docker/truenas/traefik/docker-compose.yaml` (host TrueNAS `10.10.20.50`)
- `docker/mcp/docker-compose.yaml` (host `mcp-host` `10.10.20.10`)
- `docker/orbstack/docker-compose.yaml` (Mac Studio `10.10.20.100`, failover `lab_mode_off`)
- *(Onda 5 in coda)* `homepage/k8s/{external,internal}-deploy.yaml` e `traefik/traefik-values.yaml` (Talos K8s)

> [!NOTE]
> - Le 13 immagini custom `ghcr.io/pindaroli/*` (incluso `webhook-normalizer` e gli MCP server interni) sono escluse da questo piano perché gestite tramite CI/CD interno.
> - **Confermati invariati**: `minimworld/minimserver:2.2` (nessuna release più recente) e `ghcr.io/bitmagnet-io/bitmagnet:v0.10.1` (verificato live su GHCR: digest `sha256:b6373349...` identico a `:latest`).
> - **Disallineamento temporaneo K8s approvato**: durante le Onde 1–4 le istanze Kubernetes di `Homepage` (`v2.4.0`) e `Traefik` (`v3.6.14`) restano invariate e vengono allineate in **Onda 5** dopo la validazione completa di `ECO` e `OFF`.

---

## 2. Principi e Decisioni Architetturali (Consolidati dopo Consulto SRE)
1. **Onde progressive rimodulate per rischio reale (`Onda 0` → `Onda 5`)**:
   - `scrutiny` (stateful SQLite + InfluxDB + `privileged: true`) spostato da Onda 1 a **Onda 2**.
   - `mcp-socket-proxy` e `orbstack-socket-proxy` (dipendenze Tier-0 di Traefik Docker provider) spostati da Onda 1 in testa a **Onda 3**, lasciando in Onda 1 solo `truenas-socket-proxy` (usato solo da Dozzle).
2. **Stop preventivo autorizzato**: prima di ogni backup, migrazione DB o upgrade stateful è consentito arrestare preventivamente i container interessati per garantire quiescenza totale.
3. **Eliminazione tag floating**: `prowlarr:latest` e `bifrost:latest` pinnati a tag espliciti; `kubernetes-mcp-server` e `llama.cpp` pinnati a digest aggiornato (`@sha256:...`).
4. **Allineamento Traefik cross-stack**: tutti e 3 gli stack Docker (`orbstack`, `mcp-fleet`, `truenas-traefik`) portati a **`traefik:v3.8.3`** (e K8s in Onda 5).
5. **PostgreSQL fissato a `postgres:17-alpine`** *(scelta KISS)*: evita il breaking change `PGDATA` (`/var/lib/postgresql/18/docker`) introdotto in PostgreSQL 18, tramite `pg_dump -Fc` + `pg_restore --exit-on-error` sul dataset dedicato `stripe/bitmagnet-postgres` (`recordsize=16K`).
6. **Pulizia Jellyfin concordata (Opzione B)**: rimozione di `/mnt/stripe/truenas-docker/jellyfin/custom-cont-init.d/01-permissions.sh` (dopo verifica ownership `1000:1000` su tutti i file) e rimozione del bind-mount superfluo `/custom-cont-init.d:ro` da `webhook-normalizer`.
7. **Pipeline di sync Git → Host deterministica & anti-drift**:
   - Sempre `diff` preventivo tra Git e file live sull'host prima di ogni `rsync`.
   - Su TrueNAS sincronizzare **solo** i `docker-compose.yaml` (mai sovrascrivere ciecamente `/mnt/stripe/truenas-docker/traefik/dynamic.yaml`, mutato dinamicamente da `orbstack_failover.yml` tra `FULL` ed `ECO`).
   - Deploy mirato per singolo servizio con `docker compose pull <svc> && docker compose up -d --no-deps <svc>` (evitando restart a cascata sui 13 container `ghcr.io/pindaroli/*`).
   - **Divieto di `docker image prune`** fino alla chiusura completa del piano (mantiene le immagini precedenti in cache locale per rollback istantaneo).
   - Tutte le operazioni su `mcp-host` vanno eseguite **via SSH diretto** (`ssh -o BatchMode=yes olindo@10.10.20.10`), mai dipendendo dai tool MCP in corso di riavvio.

---

## 3. Strategia di Backup & Rollback Pre-Onda

### 3.1 TrueNAS (`10.10.20.50`) — prima di ogni onda che tocca TrueNAS
```bash
TS=$(date +%Y%m%d-%H%M%S)
ssh -o BatchMode=yes olindo@10.10.20.50 "
  sudo -n zfs snapshot -r stripe/truenas-docker@pre-upgrade-${TS} &&
  sudo -n zfs snapshot -r stripe/hermesAgent@pre-upgrade-${TS} &&
  sudo -n zfs snapshot stripe/bitmagnet-postgres@pre-upgrade-${TS}
"
```
*(Richiede il completamento di [[stripe-zfs-dataset-rationalization]]. Verifica: `sudo -n zfs list -t snapshot -r stripe | grep pre-upgrade-${TS}`.)*

### 3.2 `mcp-host` (`10.10.20.10`) — prima di ogni onda che tocca `mcp-fleet`
Backup in directory **persistente** (`/var/backups/mcp-fleet`, non `/tmp`) con backup sicuro SQLite di `bifrost/config.db`:
```bash
TS=$(date +%Y%m%d-%H%M%S)
ssh -o BatchMode=yes olindo@10.10.20.10 "
  set -euo pipefail
  sudo -n mkdir -p /var/backups/mcp-fleet
  cd /opt/mcp-fleet
  sudo -n docker compose stop bifrost
  sudo -n tar -czf /var/backups/mcp-fleet/mcp-fleet-backup-${TS}.tgz \
    /opt/mcp-fleet/docker-compose.yaml \
    /opt/mcp-fleet/dynamic.yaml \
    /opt/mcp-fleet/acme \
    /opt/mcp-fleet/bifrost \
    /opt/mcp-fleet/kubernetes
  sudo -n docker compose start bifrost
  ls -lh /var/backups/mcp-fleet/mcp-fleet-backup-${TS}.tgz
"
```

### 3.3 Mac Studio (`orbstack-failover`) — prima di Onda 1, Onda 3 e Onda 4B
Include **esplicitamente** i database SQLite reali di Hermes in `~/hermesAgent/HermesMain` (a container `hermes-main` fermo!):
```bash
TS=$(date +%Y%m%d-%H%M%S)
mkdir -p ~/backups/homelab-failover
docker ps --filter "name=hermes-main" --filter "status=running" -q 2>/dev/null | grep -q . && { echo "ERRORE: ferma hermes-main prima del backup!"; exit 1; }
tar -czf ~/backups/homelab-failover/homelab-failover-backup-${TS}.tgz \
  ~/.homelab-failover/acme \
  ~/.homelab-failover/dozzle \
  ~/.homelab-failover/hermes \
  ~/.homelab-failover/docker-compose.yaml \
  ~/hermesAgent/HermesMain
ls -lh ~/backups/homelab-failover/homelab-failover-backup-${TS}.tgz
```

### 3.4 Procedura di Rollback Rapido
1. **Rollback immagine/config**: `git revert <commit-onda>` → `rsync` del `docker-compose.yaml` revertito sull'host target → `docker compose up -d --no-deps <servizio>` (le vecchie immagini restano in cache locale).
2. **Rollback dati granulare su TrueNAS**:
   - Per servizi con **dataset ZFS dedicato** (`jellyfin`, `prowlarr`, `qbittorrent`, `homepage`, `hermesAgent`, `bitmagnet-postgres`): stop container → conferma esplicita utente → `sudo -n zfs rollback <dataset>@pre-upgrade-${TS}` → start container.
   - Per servizi **condivisi dentro `stripe/truenas-docker`** (`scrutiny`, `dozzle`, `oauth2-proxy`, `traefik`): **MAI** `zfs rollback` sull'intero parent `truenas-docker`; usare ripristino selettivo a container fermo:
     ```bash
     sudo -n rsync -a --delete /mnt/stripe/truenas-docker/.zfs/snapshot/pre-upgrade-${TS}/<svc>/ /mnt/stripe/truenas-docker/<svc>/
     ```
3. **Rollback `mcp-host`**: stop servizio → estrazione selettiva da `/var/backups/mcp-fleet/mcp-fleet-backup-${TS}.tgz` → ripristino compose → `docker compose up -d --no-deps <svc>`.

---

## 4. Onde di Aggiornamento Progressive

### Onda 0 — Baseline, Riconciliazione OCI, Spazio & Pre-Check (100% Read-Only)
Nessuna modifica ai container.

- [ ] **0.1 Verifica prerequisito ZFS e spazio disco** su TrueNAS e `mcp-host` (VM 5 GB RAM / 50 GB LVM-thin):
  ```bash
  ssh -o BatchMode=yes olindo@10.10.20.50 "sudo -n zfs list -r -o name,used,avail,recordsize stripe && df -h /var/lib/docker"
  ssh -o BatchMode=yes olindo@10.10.20.10 "df -h / /var/lib/docker && free -h"
  ```
- [ ] **0.2 Verifica digest/tag live su `mcp-host` e TrueNAS**:
  ```bash
  ssh -o BatchMode=yes olindo@10.10.20.10 '
    sudo -n docker inspect mcp-kubernetes bge-m3-embed bifrost --format "{{.Name}} | {{.Config.Image}} | {{.Image}}"
    curl -fsS http://127.0.0.1:4000/health && echo ""
  '
  ./scripts/truenas/check_truenas_docker_updates.sh --all
  ```
- [ ] **0.3 Risoluzione nuovi digest OCI e verifica tag esatti**:
  - `ghcr.io/containers/kubernetes-mcp-server` → digest `v0.2.0` (`2026-12-07`) + verifica presenza binario `/app/kubernetes-mcp-server` e flag `--config`.
  - `ghcr.io/ggml-org/llama.cpp:server` → digest `v1.2.0` (`2026-12-16`) + verifica presenza `curl` e flag `--embedding --pooling cls`.
  - `maximhq/bifrost` → confermare tag stabile più recente (almeno `v2.9.2`).
  - `ghcr.io/analogj/scrutiny:v0.11.0-omnibus` → verificare esistenza tag `-omnibus` su GHCR.
- [ ] **0.4 Dry-run `file` su Alpine `3.25.1` (anti-cancellazione symlink `.m3u8`)**:
  ```bash
  ssh -o BatchMode=yes olindo@10.10.20.50 '
    SAMPLE=$(find /mnt/oliraid/arrdata/media -type f -name "*.m3u" | head -n 3)
    sudo -n docker run --rm -v /mnt/oliraid/arrdata/media:/media:ro alpine:3.25.1 sh -c "
      apk add --no-cache -q file &&
      find /media -type f -name \"*.m3u\" | head -n 5 | while read -r f; do
        echo \"\$f -> \$(file -b --mime-encoding \"\$f\")\"
      done
    "
  '
  ```
  *(Verificare che i file `.m3u` con symlink `.m3u8` esistente restituiscano ancora `utf-8`, altrimenti aggiornare la logica prima di toccare `minimserver-autosymlink`!)*
- [ ] **0.5 Ispezione statica preventiva `nousresearch/hermes-agent:v1.0.8`** (per Onda 4B):
  ```bash
  docker run --rm --entrypoint sh nousresearch/hermes-agent:v1.0.8 -c '
    ls -la /etc/cont-init.d /command/s6-svscanctl /opt/hermes/hermes_cli/ /opt/hermes/hermes_cli/web_dist/index.html 2>&1 || true
    grep -n "_GATE_PUBLIC_PREFIXES\|fonts-terminal" /opt/hermes/hermes_cli/dashboard_auth/middleware.py 2>&1 || true
    grep -n "mount_spa" /opt/hermes/hermes_cli/web_server.py 2>&1 || true
    python3 -c "import httpx, websockets, fastapi; from hermes_cli.dashboard_auth.cookies import read_session_cookies; print(\"IMPORTS_OK\")" 2>&1 || true
  '
  ```
- [ ] **0.6 Verifica diff preventivo Git ↔ Host** sui 4 compose:
  ```bash
  ssh -o BatchMode=yes olindo@10.10.20.50 "cat /mnt/stripe/truenas-docker/docker-compose.yaml" | diff -u - docker/truenas/docker-compose.yaml || true
  ssh -o BatchMode=yes olindo@10.10.20.50 "cat /mnt/stripe/truenas-docker/traefik/docker-compose.yaml" | diff -u - docker/truenas/traefik/docker-compose.yaml || true
  ssh -o BatchMode=yes olindo@10.10.20.10 "cat /opt/mcp-fleet/docker-compose.yaml" | diff -u - docker/mcp/docker-compose.yaml || true
  diff -u ~/.homelab-failover/docker-compose.yaml docker/orbstack/docker-compose.yaml || true
  ```

---

### Onda 1 — Basso Rischio Reale: Utility, Log Viewer & Dashboard (Zero Impatto Ingress/MCP)
*(Solo componenti stateless o read-only, con `truenas-socket-proxy` usato unicamente da Dozzle.)*

| Software | Stack | Attuale | Target |
| :--- | :--- | :--- | :--- |
| **Alpine** (`minimserver-autosymlink`) | truenas | `3.18` | `3.25.1` |
| **Docker Socket Proxy** (`truenas-socket-proxy`) | truenas *(solo TrueNAS!)* | `v0.4.1` | `v0.6.0` |
| **Dozzle** (+ `mcp-dozzle-agent` in coppia gRPC) | truenas, mcp, orbstack | `v11.2.0` | `v11.6.4` |
| **Homepage** | truenas, orbstack | `v2.4.0` | `v2.11.0` |

**Sequenza operativa Onda 1**:
1. Backup pre-onda TrueNAS (§3.1), `mcp-host` (§3.2) e Mac Studio (§3.3).
2. Aggiornamento tag nei compose Git + commit atomico `chore(docker): wave-1 upgrade utility, dozzle, homepage`.
3. `rsync` dei compose aggiornati (`docker/truenas/docker-compose.yaml` → TrueNAS, `docker/mcp/docker-compose.yaml` → `mcp-host`, `docker/orbstack/docker-compose.yaml` → `~/.homelab-failover/docker-compose.yaml`).
4. Pre-pull immagini (`docker compose pull <servizi>`) → deploy selettivo:
   - TrueNAS: `docker compose up -d --no-deps minimserver-autosymlink socket-proxy dozzle homepage`
   - `mcp-host`: `docker compose up -d --no-deps dozzle-agent`
   - *(OrbStack resta spento se il lab è in `FULL`/`ECO`; verrà testato in blocco prima di Onda 3 o in finestra `OFF`.)*

**Test-Driven Verification Onda 1**:
```bash
# TrueNAS
ssh -o BatchMode=yes olindo@10.10.20.50 '
  for c in truenas-socket-proxy dozzle homepage; do
    echo "$c: $(sudo -n docker inspect -f "{{.State.Status}} / {{.State.Health.Status}}" $c)"
  done
  echo "minimserver-autosymlink: $(sudo -n docker inspect -f "{{.State.Status}}" minimserver-autosymlink)"
  sudo -n docker logs --tail 20 minimserver-autosymlink
  sudo -n docker logs --tail 20 dozzle | grep -iE "error|agent|10.10.20.10" || true
  curl -fsSI http://127.0.0.1:3000 | head -n 1
  curl -fsSI http://127.0.0.1:8888 | head -n 1
'
# mcp-host (dozzle-agent)
ssh -o BatchMode=yes olindo@10.10.20.10 '
  sudo -n docker inspect -f "{{.State.Status}} / {{.State.Health.Status}}" mcp-dozzle-agent
  sudo -n docker logs --tail 15 mcp-dozzle-agent
'
```
*(Verificare inoltre via MCP `homepage-truenas` che `list_config_files` risponda correttamente dopo l'upgrade a `v2.11.0`.)*

---

### Onda 2 — Medio Rischio: Media Stack, Scrutiny & AI Sidecar (con Pinning)
Include la pulizia concordata di Jellyfin (**Opzione B**: rimozione `01-permissions.sh` e mount `/custom-cont-init.d:ro` su `webhook-normalizer`).

| Software | Stack | Attuale | Target |
| :--- | :--- | :--- | :--- |
| **Scrutiny** *(spostato qui: SQLite + InfluxDB + privileged)* | truenas | `v0.9.5-omnibus` | `v0.11.0-omnibus` |
| **FlareSolverr** | truenas | `v3.4.6` | `v3.5.2` |
| **Prowlarr** | truenas | `latest` | `3.2.1.5871-ls174` *(pin)* |
| **qBittorrent** *(libtorrent 2.0 → 2.1)* | truenas | `5.2.3_v2.0.13-ls468` | `5.3.1_v2.1.3-ls495` |
| **Jellyfin** *(+ pulizia `01-permissions.sh`)* | truenas | `12.0ubu2604-ls48` | `12.4ubu2604-ls64` |
| **kubernetes-mcp-server** | mcp | `@sha256:6992c8fd...` | Nuovo digest `v0.2.0` |
| **llama.cpp** (`bge-m3-embed`) | mcp | `server@sha256:5fc51507...` | Nuovo digest `v1.2.0` |
| **Bifrost** | mcp | `latest` | Tag stabile esplicito (`v2.9.2` o ultima stabile) |

**Sequenza operativa Onda 2**:
1. Backup pre-onda TrueNAS (§3.1) e `mcp-host` (§3.2).
2. **Stop preventivo** su TrueNAS prima del cutover media/DB: `docker compose stop scrutiny prowlarr flaresolverr qbittorrent jellyfin webhook-normalizer`.
3. **Pulizia Jellyfin (Opzione B)**:
   - Verifica `0` file non-`1000:1000` in `/mnt/stripe/truenas-docker/jellyfin/{data,metadata,root}`.
   - Rimozione `/mnt/stripe/truenas-docker/jellyfin/custom-cont-init.d/01-permissions.sh` *(previa conferma gate)* e rimozione riga `- /mnt/stripe/truenas-docker/jellyfin/custom-cont-init.d:/custom-cont-init.d:ro` da `webhook-normalizer` in `docker/truenas/docker-compose.yaml`.
4. Aggiornamento tag/digest in Git + commit atomico `chore(docker): wave-2 upgrade media stack, scrutiny, ai sidecar` + `rsync` compose.
5. Pre-pull e avvio ordinato:
   - TrueNAS: `scrutiny` → `flaresolverr` (attesa `healthy`) → `prowlarr` → `qbittorrent` → `jellyfin` (attesa `healthy` + verifica migration) → `webhook-normalizer`.
   - `mcp-host`: `bge-m3-embed` (attesa `healthy`) → `bifrost` → `kubernetes-mcp`.

**Test-Driven Verification Onda 2**:
```bash
# TrueNAS: health, InfluxDB Scrutiny, Jellyfin VA-API & system.xml, Prowlarr, qBittorrent
ssh -o BatchMode=yes olindo@10.10.20.50 '
  for c in scrutiny flaresolverr prowlarr qbittorrent jellyfin webhook-normalizer; do
    echo "$c: $(sudo -n docker inspect -f "{{.State.Status}} / {{.State.Health.Status}}" $c)"
  done
  curl -fsS http://127.0.0.1:31054/api/health && echo " [scrutiny web OK]"
  curl -fsS http://127.0.0.1:31055/health && echo " [scrutiny influxdb OK]"
  curl -fsS http://127.0.0.1:8191/ | head -c 120 && echo ""
  curl -fsS http://127.0.0.1:9696/ping && echo ""
  curl -fsS http://127.0.0.1:8080/api/v2/app/version && echo ""
  curl -fsS http://127.0.0.1:8096/health && echo ""
  sudo -n docker exec jellyfin ls -la /dev/dri/renderD128
  grep -E "EnableKeyFrameOnlyExtraction|ProcessThreads" /mnt/stripe/truenas-docker/jellyfin/system.xml
'

# mcp-host: bge-m3 embeddings reali (dim 1024), Bifrost, kubernetes-mcp
ssh -o BatchMode=yes olindo@10.10.20.10 '
  for c in bge-m3-embed bifrost mcp-kubernetes; do
    echo "$c: $(sudo -n docker inspect -f "{{.State.Status}} / {{.State.Health.Status}}" $c)"
  done
  curl -fsS http://127.0.0.1:4000/health && echo ""
  curl -fsS http://127.0.0.1:4000/v1/embeddings \
    -H "Content-Type: application/json" \
    -d '\''{"model":"embed","input":"homelab health check"}'\'' | python3 -c "import sys,json; d=json.load(sys.stdin); print(\"embed_dim=\", len(d[\"data\"][0][\"embedding\"]))"
'

# Verifica compatibilità script mode-aware Bifrost (CRITICO per lab_mode_*.sh!)
python3 scripts/infrastructure/sync_bifrost_mcp_mode.py --mode full --dry-run
```
*(Verificare inoltre via `arrstack-mcp`: `prowlarr_health`, `qbt_transfer_info`; e via `kubernetes` MCP + Bifrost `/mcp`: `namespaces_list`.)*

---

### Onda 3 — Alto Rischio: Edge, Reverse Proxy, Socket Proxy Tier-0 & Autenticazione
> [!CAUTION]
> **Gate esplicito prima di Onda 3**: impatta il reverse proxy HTTPS, l'autenticazione OAuth2 (`auth.pindaroli.org`) e il gateway MCP (`:8100`). Eseguire **tutti** i comandi via SSH diretto (`10.10.20.10` e `10.10.20.50`), mai via tool MCP.

| Software | Stack | Attuale | Target | Miglioramenti contestuali inclusi |
| :--- | :--- | :--- | :--- | :--- |
| **Docker Socket Proxy** | mcp, orbstack | `v0.4.1` | `v0.6.0` | Aggiungere `healthcheck` su `mcp-socket-proxy` + `condition: service_healthy` su `mcp-traefik` e `mcp-dozzle-agent` |
| **OAuth2 Proxy** | truenas | `v7.6.0` | `v7.15.6` | Audit changelog `v7.7`→`v7.15` su flag CLI; rimozione duplicazione `environment` vs `command` |
| **Traefik** | orbstack → mcp → truenas/traefik | `v3.7.16` / `v3.6.7` | `v3.8.3` | Audit changelog `v3.6`→`v3.8` (`DOCKER_API_VERSION`, `dynamic.yaml`, ACME Cloudflare); portare `mcp-traefik` da `--log.level=DEBUG` a `INFO` dopo stabilizzazione |

**Ordine di rollout obbligatorio Onda 3**:
1. **Canary su OrbStack** (Mac Studio, usando copia di `acme.json` esistente per evitare richieste ACME inutili; **senza** avviare `hermes-main` per non interferire con TrueNAS): avviare solo `socket-proxy` + `traefik` + `homepage` + `dozzle` su OrbStack, verificare routing HTTPS e Docker provider (`DOCKER_API_VERSION=1.45`), poi `docker compose down`.
2. **`mcp-host` (`10.10.20.10`)**:
   - Backup §3.2 → `rsync` `docker/mcp/docker-compose.yaml` → pre-pull `socket-proxy:v0.6.0` e `traefik:v3.8.3` → `docker compose up -d --no-deps socket-proxy` (attesa `healthy`) → `docker compose up -d --no-deps traefik`.
   - Verificare tutti i router su `:8100` e `:443` (`mcp.pindaroli.org`, `bifrost-internal.pindaroli.org`, `executor-internal.pindaroli.org`).
3. **TrueNAS (`10.10.20.50`) — `oauth2-proxy` e `truenas-traefik`**:
   - Backup §3.1 → `rsync` di `docker/truenas/docker-compose.yaml` e `docker/truenas/traefik/docker-compose.yaml` (**NON** toccare `/mnt/stripe/truenas-docker/traefik/dynamic.yaml`!).
   - Aggiornare prima `oauth2-proxy` (`v7.15.6`), verificare `/ping` e `/oauth2/auth`, poi aggiornare `truenas-traefik` (`v3.8.3`).

**Test-Driven Verification Onda 3 (Anti-Falso-Positivo in `FULL` Mode!)**:
```bash
# 1) mcp-host: socket-proxy + traefik + router MCP
ssh -o BatchMode=yes olindo@10.10.20.10 '
  sudo -n docker inspect -f "{{.Name}}: {{.State.Status}} / {{.State.Health.Status}}" mcp-socket-proxy mcp-traefik
  sudo -n docker logs --tail 30 mcp-traefik | grep -iE "error|err|warn" || echo "NO_ERRORS"
  for ep in truenas opnsense talos github meross tuya ragflow; do
    code=$(curl -s -o /dev/null -w "%{http_code}" http://127.0.0.1:8100/${ep}/healthz)
    echo "MCP /${ep}/healthz -> HTTP ${code}"
  done
  curl -sk --resolve bifrost-internal.pindaroli.org:443:127.0.0.1 https://bifrost-internal.pindaroli.org/health && echo ""
'

# 2) TrueNAS: oauth2-proxy + truenas-traefik con --resolve esplicito su 10.10.20.50!
ssh -o BatchMode=yes olindo@10.10.20.50 '
  sudo -n docker inspect -f "{{.Name}}: {{.State.Status}}" oauth2-proxy
  sudo -n docker inspect -f "{{.Name}}: {{.State.Status}} / {{.State.Health.Status}}" truenas-traefik
  curl -fsS http://127.0.0.1:4180/ping && echo " [oauth2-proxy ping OK]"
  sudo -n docker logs --tail 25 oauth2-proxy
  sudo -n docker logs --tail 25 truenas-traefik
'
# Verifica end-to-end da Mac colpendo DIRETTAMENTE 10.10.20.50 (bypassa VIP K8s 10.10.20.56!)
curl -sI --resolve auth.pindaroli.org:443:10.10.20.50 https://auth.pindaroli.org/oauth2/ping | head -n 3
curl -sI --resolve home.pindaroli.org:443:10.10.20.50 https://home.pindaroli.org/ | grep -iE "^HTTP/|location:"
curl -sI --resolve home-internal.pindaroli.org:443:10.10.20.50 https://home-internal.pindaroli.org/ | head -n 3
curl -sI --resolve jellyfin.pindaroli.org:443:10.10.20.50 https://jellyfin.pindaroli.org/health | head -n 3
```
*(Atteso: `auth.pindaroli.org/oauth2/ping` → `200`, `home.pindaroli.org` senza cookie → `401`/`302` OAuth2, `home-internal.pindaroli.org` → `200`, `jellyfin.pindaroli.org/health` → `200`; infine test login browser reale Google OAuth2 in finestra `ECO` o via override temporaneo.)*

---

### Onda 4 — Major Jump Dedicati (Due Interventi Separati)

#### 4A. PostgreSQL (`bitmagnet-postgres`) — `16-alpine` → `17-alpine`
*(Eseguita sul dataset dedicato `stripe/bitmagnet-postgres` con `recordsize=16K` creato dal piano prerequisito ZFS.)*

1. Verificare dalle release notes/issue di `bitmagnet` la compatibilità di `v0.10.1` con PostgreSQL 17.
2. **Baseline pre-migrazione & stop `bitmagnet`**:
   ```bash
   ssh -o BatchMode=yes olindo@10.10.20.50 '
     cd /mnt/stripe/truenas-docker
     sudo -n docker compose stop bitmagnet
     sudo -n docker exec bitmagnet-postgres psql -U postgres -d bitmagnet -c "
       SHOW lc_collate;
       SELECT extname, extversion FROM pg_extension ORDER BY 1;
       SELECT count(*) AS torrents FROM torrents;
       SELECT count(*) AS torrent_contents FROM torrent_contents;
       SELECT count(*) AS files FROM torrent_files;
       SELECT pg_size_pretty(pg_database_size('\''bitmagnet'\''));
     "
   '
   ```
3. **Dump binario compresso (`pg_dump -Fc`) + snapshot ZFS dedicato**:
   ```bash
   TS=$(date +%Y%m%d-%H%M%S)
   ssh -o BatchMode=yes olindo@10.10.20.50 "
     set -euo pipefail
     sudo -n docker exec bitmagnet-postgres pg_dump -U postgres -d bitmagnet -Fc -f /tmp/bitmagnet_v16_${TS}.dump
     sudo -n docker cp bitmagnet-postgres:/tmp/bitmagnet_v16_${TS}.dump /mnt/stripe/truenas-docker/bitmagnet/bitmagnet_v16_${TS}.dump
     sudo -n docker exec bitmagnet-postgres rm -f /tmp/bitmagnet_v16_${TS}.dump
     ls -lh /mnt/stripe/truenas-docker/bitmagnet/bitmagnet_v16_${TS}.dump
     sudo -n docker compose -f /mnt/stripe/truenas-docker/docker-compose.yaml stop bitmagnet-postgres
     sudo -n zfs snapshot stripe/bitmagnet-postgres@pre-pg17-${TS}
   "
   ```
4. **Spostamento data directory v16 + avvio pulito `postgres:17-alpine`** *(conferma gate richiesta)*:
   - Spostare i file di PG 16 in una sottocartella di backup (es. `/mnt/stripe/truenas-docker/bitmagnet/postgres.v16.bak` oppure via `zfs clone` dello snapshot `@pre-pg17`), lasciando `/mnt/stripe/bitmagnet-postgres` vuoto con permessi `700` e owner `70:70` (UID/GID `postgres` su Alpine).
   - Aggiornare `image: postgres:17-alpine` in `docker/truenas/docker-compose.yaml` + commit + `rsync`.
   - Avviare **solo** `bitmagnet-postgres` (`docker compose up -d --no-deps bitmagnet-postgres`) e attendere `healthy`.
5. **Restore deterministico (`pg_restore --exit-on-error`) + `ANALYZE`**:
   ```bash
   ssh -o BatchMode=yes olindo@10.10.20.50 '
     set -euo pipefail
     DUMP=$(ls -t /mnt/stripe/truenas-docker/bitmagnet/bitmagnet_v16_*.dump | head -n 1)
     sudo -n docker cp "$DUMP" bitmagnet-postgres:/tmp/restore.dump
     sudo -n docker exec bitmagnet-postgres pg_restore -U postgres -d bitmagnet --no-owner --exit-on-error -j 4 /tmp/restore.dump
     sudo -n docker exec bitmagnet-postgres rm -f /tmp/restore.dump
     sudo -n docker exec bitmagnet-postgres psql -U postgres -d bitmagnet -c "ANALYZE;"
   '
   ```
6. **Avvio `bitmagnet` e Test-Driven Verification Onda 4A**:
   ```bash
   ssh -o BatchMode=yes olindo@10.10.20.50 '
     cd /mnt/stripe/truenas-docker && sudo -n docker compose up -d --no-deps bitmagnet
     sleep 10
     sudo -n docker exec bitmagnet-postgres psql -U postgres -d bitmagnet -c "
       SELECT version();
       SHOW data_directory;
       SELECT extname, extversion FROM pg_extension ORDER BY 1;
       SELECT count(*) AS torrents FROM torrents;
       SELECT count(*) AS torrent_contents FROM torrent_contents;
       SELECT count(*) AS files FROM torrent_files;
     "
     curl -fsS -X POST http://127.0.0.1:3333/graphql -H "Content-Type: application/json" -d '\''{"query":"{ torrentContent { search(input: { limit: 1 }) { totalCount } } }"}'\'' && echo ""
     sudo -n docker logs --tail 25 bitmagnet
   '
   ```
   *(Confrontare i conteggi 1:1 con la baseline di step 2; conservare lo snapshot `@pre-pg17` e il `.dump` per almeno 7 giorni.)*

---

#### 4B. Hermes Agent (`hermes-main`) — `v0.22.5` → `v1.0.8`

> [!WARNING]
> **Alto rischio su 4 override custom + monkey-patching**: `99-hermes-terminal.sh` e `terminal_proxy.py --install-hook` modificano a runtime `/opt/hermes/hermes_cli/web_dist/index.html`, `dashboard_auth/middleware.py` e `web_server.py` (con `except Exception: pass` che maschera errori silenziosi!). Verificare sempre i log di boot e il funzionamento reale del Web Terminal (`ttyd`).

**Procedura diretta KISS su TrueNAS (protetta da `zfs snapshot stripe/hermesAgent@pre-hermes-v1`) → Sync bilaterale OrbStack**:
*(Il downtime controllato è autorizzato e, grazie al dataset ZFS dedicato creato in [[stripe-zfs-dataset-rationalization]], il rollback su TrueNAS richiede pochi secondi; si evita così la complessità di un canary su Mac `ARM64`/`virtiofs` e il rischio di failback involontario di `orbstack_failover.yml`.)*

1. Analizzare i risultati dell'ispezione statica di Onda 0.5 e le release notes `NousResearch/hermes-agent` (`v0.22.5` → `v1.0.8`):
   - Se `middleware.py`, `web_server.py`, `web_dist/index.html` o `s6-overlay` sono cambiati, aggiornare prima i sorgenti canonici in `docker/hermes/` (`s6/` e `web/`) e cogliere l'occasione per verificare l'autenticazione di `/terminal/ws` in `terminal_proxy.py`.
2. **Stop `hermes-main` su TrueNAS + Snapshot ZFS dedicato + Backup Mac Studio (§3.3)**:
   ```bash
   TS=$(date +%Y%m%d-%H%M%S)
   ssh -o BatchMode=yes olindo@10.10.20.50 "
     set -euo pipefail
     sudo -n docker stop -t 25 hermes-main
     sudo -n zfs snapshot -r stripe/hermesAgent@pre-hermes-v1-${TS}
     sudo -n zfs snapshot stripe/truenas-docker@pre-hermes-v1-${TS}
   "
   ```
3. **Deploy `v1.0.8` direttamente su TrueNAS**:
   - Sincronizzare i 4 file custom `docker/hermes/{s6,web}/*` verso `/mnt/stripe/truenas-docker/hermes/` (se aggiornati) + `docker/truenas/docker-compose.yaml` (`image: nousresearch/hermes-agent:v1.0.8`).
   - Pre-pull e avvio: `docker compose pull hermes-agent && docker compose up -d --no-deps hermes-agent`.
4. **Test-Driven Verification Onda 4B su TrueNAS (tutti obbligatori)**:
   ```bash
   ssh -o BatchMode=yes olindo@10.10.20.50 '
     # 1) Verifica log boot: ZERO warning di hook falliti!
     sudo -n docker logs hermes-main 2>&1 | grep -E "cont-init|terminal_proxy|middleware|web_server|WARN|ERROR" | tail -n 30
     # 2) Verifica ENTRAMBI gli endpoint health (/api/health per compose + /health per orbstack_failover.yml!)
     sudo -n docker inspect -f "{{.State.Status}} / {{.State.Health.Status}}" hermes-main
     curl -fsS http://127.0.0.1:9119/api/health && echo " [/api/health OK]"
     curl -fsS http://127.0.0.1:9119/health && echo " [/health OK]"
     # 3) Verifica SQLite journal_mode=DELETE + integrity_check su tutti i DB in /opt/data
     sudo -n docker exec hermes-main sh -c '\''for db in $(find /opt/data -path /opt/data/common -prune -o -maxdepth 3 -name "*.db" -print); do echo "$db: $(sqlite3 "$db" "PRAGMA journal_mode; PRAGMA integrity_check;")"; done'\''
     # 4) Verifica asset Web Terminal e connessione a Bifrost
     curl -fsS http://127.0.0.1:9119/terminal-inject.js | head -n 3
   '
   ```
   - Verificare da browser Web UI, auth basic, apertura Web Terminal (`ttyd` + WebSocket) e una chiamata LLM verso Bifrost (`http://10.10.20.10:4000/v1`).
   - *(Se `/health` non esiste più in `v1.0.8`, aggiornare contestualmente [orbstack_failover.yml](file:///Users/olindo/prj/k8s-lab/ansible/playbooks/infrastructure/orbstack_failover.yml#L226) a `/api/health`!)*
   - **Rollback rapido in caso di esito negativo**: `docker stop hermes-main` → conferma gate → `sudo -n zfs rollback -r stripe/hermesAgent@pre-hermes-v1-${TS}` → `git revert` + `rsync` → `docker compose up -d --no-deps hermes-agent`.
5. **Allineamento bilaterale OrbStack + Test reale `OFF` / `ECO` / `FULL`**:
   - Solo dopo verifica 100% verde su TrueNAS: aggiornare `docker/orbstack/docker-compose.yaml` (`v1.0.8`), sincronizzare `docker/hermes/{s6,web}/*` verso `~/.homelab-failover/hermes/` e commit atomico.
   - Eseguire un test completo di transizione `lab_mode_off.sh` → verifica `orbstack-failover` (`Homepage v2.11.0`, `Dozzle v11.6.4`, `Traefik v3.8.3`, `Hermes v1.0.8`) → `lab_mode_eco.sh` → `lab_mode_full.sh`.

---

### Onda 5 — Allineamento Kubernetes (In Coda, dopo Validazione `ECO` & `OFF`)
Da eseguire **solo dopo** che Onde 1–4 sono stabili e verificate sia in `ECO` che in `OFF` (risolve il disallineamento temporaneo K8s approvato):

| Componente K8s | Manifest / Chart | Attuale | Target | Metodo Deploy (`GEMINI.md`) |
| :--- | :--- | :--- | :--- | :--- |
| **Homepage (`external` & `lab_mode_full`)** | `homepage/k8s/{external,internal}-deploy.yaml` | `v2.4.0` | `v2.11.0` | `kubectl apply -k homepage/` (Kustomize) |
| **Traefik K8s** | `traefik/traefik-values.yaml` | `v3.6.14` | `v3.8.3` | `helm upgrade traefik traefik/traefik -n traefik -f traefik/traefik-values.yaml` |
| **OAuth2 Proxy K8s** | Release Helm `oauth2-proxy` | *(verificare in Onda 5)* | `v7.15.6` | `helm upgrade` dichiarativo (previa verifica values/chart) |

**Test-Driven Verification Onda 5**:
```bash
# 1) Backup Velero pre-change
velero backup create backup-pre-k8s-align-$(date +%F) --wait

# 2) Post-rollout Homepage & Traefik K8s
kubectl rollout status deployment/homepage deployment/homepage-local -n default
kubectl rollout status daemonset/traefik -n traefik
curl -sI https://home.pindaroli.org/ | grep -iE "^HTTP/|location:"
curl -fsSI https://home-internal.pindaroli.org/ | head -n 3
```
*(Verificare anche `homepage-k8s` MCP `list_config_files` e login esterno Google OAuth2 su `home.pindaroli.org`.)*

---

## 5. Criterio di Chiusura
Il piano sarà considerato concluso e archiviato (`status: archived`, `certified_for_ai: false`) quando:
- Tutti i servizi di Onda 1–4 sono operativi in stato `healthy` (o `Up` + probe funzionale verde per servizi senza Docker healthcheck: `bitmagnet`, `oauth2-proxy`, `minimserver-autosymlink`).
- Non restano tag `latest` non intenzionali nei 4 `docker-compose.yaml`.
- I 3 stack Docker Traefik (e K8s dopo Onda 5) eseguono `traefik:v3.8.3`; le 4 modalità di Homepage eseguono `v2.11.0`.
- Test end-to-end `ECO` e `OFF` (`orbstack-failover` + `sync_bifrost_mcp_mode.py`) superati al 100%.
- Documentazione aggiornata in `wiki/entities/` (`Homepage`, `Jellyfin`, `Bifrost`, `MCP_Platform`, `TrueNAS`, `Traefik`, `OAuth2_Proxy`) e validazione/rigenerazione eseguita:
  ```bash
  python3 scripts/network/validate_network.py && python3 scripts/wiki/build_wiki_context.py
  ```
- Solo dopo 7 giorni di stabilità: pulizia facoltativa (previa conferma) di `docker image prune`, dump PG 16 e vecchi snapshot `@pre-upgrade-*`.
