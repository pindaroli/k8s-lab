---
title: "Piano Operativo: Razionalizzazione Dataset ZFS e Policy Backup/Replica su Pool stripe (TrueNAS)"
type: plan
status: archived
certified_for_ai: false
created_at: 2026-12-22
archived_at: 2026-12-22
resolved: true
tags:
  - "#plan"
  - "#storage"
  - "#zfs"
  - "#truenas"
  - "#backup"
  - "#hermes"
  - "#bitmagnet"
---

# Piano Operativo: Razionalizzazione Dataset ZFS su Pool `stripe` (TrueNAS)

## 1. Obiettivo e Motivazione (Evidenza Live al `2026-12-22`)

Questo piano è il **prerequisito diretto (Strada 1)** di [[docker-stacks-progressive-upgrade]]. Risolve 4 criticità strutturali emerse dall'audit live su TrueNAS (`10.10.20.50`, pool NVMe `stripe`, `405G` usati):

1. **Buco critico di backup su Hermes Agent**: `/mnt/stripe/hermesAgent` (`364 MB`, dati attivi `HermesMain` + `common`) non è un dataset ZFS ma una directory nel root dataset `stripe`. Di conseguenza ha **0 snapshot automatici** e **nessuna replica** su `oliraid/backup-stripe`. Il vecchio dataset `stripe/hermes-agent` (`61.4 MB`, UID `10000`) è un residuo obsoleto fermo al 25 ottobre.
2. **Write amplification 16× e 285 GB di snapshot sprecati su `stripe/truenas-docker`**: `bitmagnet/postgres` (`11 GB` di dati PostgreSQL con pagine da `8 KB`) risiede direttamente in `stripe/truenas-docker` (`recordsize=128K`) sotto il Snapshot Task `#5` **orario** (`1WEEK`) e Replication Task `#3`. Il DHT crawler genera ~`1.7 GB/ora` di blocchi sporchi da `128K`, accumulando **`285 GB` di `USEDSNAP`** su soli `11.6 GB` di dati reali (`USEDDS`).
3. **Spreco snapshot & policy duplicate**:
   - `stripe/qb_temp` (area scratch download incompleti) trattiene **`17.6 GB` di snapshot orfani** ed ha `recordsize=1M` (disallineato da [[TrueNAS]]).
   - `stripe/k8s-arr` ha **due Snapshot Task sovrapposti**: Task `#1` (`*/4h`, `1WEEK`) e Task `#3` (`ogni 1h`, `1WEEK`).
4. **Residui pre-migrazione su `stripe` e `stripe/truenas-docker`**: directory legacy già migrate su `mcp-host` (`bge-m3-models` `603 MB`, `mcp` `17 MB`, `bifrost` `5.5 MB`, `arrstack-mcp`, `docker-compose.yaml.bak*`), `stripe/hermes-agent` (`61.4 MB`), `stripe/ix-apps` (`200 KB`) e `/mnt/stripe/compose`.

---

## 2. Architettura Target (Principio KISS)

Isolare come dataset ZFS dedicati **solo** i carichi stateful / heavy-write con profilo ZFS coerente, lasciando i piccoli config/stateless (`< 80 MB` totali) dentro `stripe/truenas-docker`:

| Dataset ZFS Target | Mountpoint | `recordsize` | `compression` | `atime` | Snapshot Policy | Replica `oliraid/backup-stripe` |
| :--- | :--- | :---: | :---: | :---: | :--- | :---: |
| **`stripe/hermesAgent`** *(NUOVO)* | `/mnt/stripe/hermesAgent` | `16K` *(SQLite)* | `lz4` | `off` | Orario (`1WEEK`) | **Sì** (Task `#3`) |
| **`stripe/bitmagnet-postgres`** *(NUOVO)* | `/mnt/stripe/bitmagnet-postgres` | `16K` *(Postgres)* | `lz4` | `off` | **Giornaliero** (`03:00`, `1WEEK`) | **Opzionale / Giornaliera** *(fuori da Task `#5` orario!)* |
| **`stripe/truenas-docker`** *(esistente)* | `/mnt/stripe/truenas-docker` | `128K` | `lz4` | `off` | Orario ricorsivo (Task `#5`, `1WEEK`) | Sì (Task `#3`) |
| ↳ `homepage`, `jellyfin`, `prowlarr`, `qbittorrent` | `/mnt/stripe/truenas-docker/<app>` | `128K` | `lz4` | `off` | Ereditato da Task `#5` | Ereditato da Task `#3` |
| **`stripe/qb_temp`** *(esistente)* | `/mnt/stripe/qb_temp` | `128K` *(o `16K`)* | `lz4` | `off` | **Nessuno** (scratch) | **No** |
| **`stripe/k8s-arr`** *(esistente)* | `/mnt/stripe/k8s-arr` | `128K` | `lz4` | `off` | Solo Task `#3` orario *(Task `#1` rimosso)* | Sì (Task `#3`) |

> [!IMPORTANT]
> **Vincoli operativi concordati**:
> - È autorizzato lo **stop preventivo** dei servizi interessati durante ciascuna fase per garantire quiescenza totale (SQLite, PostgreSQL, qBittorrent).
> - **Gate obbligatorio (`GEMINI.md`)**: prima di qualsiasi `zfs destroy` (snapshot vecchi, dataset legacy `stripe/hermes-agent`, `stripe/ix-apps`) o `rm -rf` di directory `.pre-zfs-migration` / residui legacy, elencare sempre il perimetro esatto e attendere **conferma esplicita** dell'utente.
> - Tutti i comandi SSH remoti usano esclusivamente `ssh -o BatchMode=yes olindo@10.10.20.50`.

---

## 3. Fasi Operative & Verifica Test-Driven

### Fase 0 — Baseline & Snapshot di Sicurezza Preventivo
Fotografare lo stato iniziale di `stripe` e verificare l'assenza di `orbstack-failover` attivo su Mac Studio.

```bash
# 0.1 Verifica che orbstack-failover NON sia attivo su Mac Studio (nessun conflitto rsync Hermes)
test ! -f ~/.homelab-failover/.failover_active && echo "OK: failover non attivo"
docker ps --filter "name=hermes-main" -q 2>/dev/null | grep -q . && echo "WARN: hermes-main attivo su Mac!" || echo "OK: hermes-main fermo su Mac"

# 0.2 Baseline ZFS + spazio libero
ssh -o BatchMode=yes olindo@10.10.20.50 '
  sudo -n zfs list -r -o name,used,usedds,usedsnap,avail,recordsize,compression,mountpoint stripe &&
  sudo -n zpool status -x stripe
'

# 0.3 Backup preventivo locale su Mac di /mnt/stripe/hermesAgent/HermesMain (extra safety)
TS=$(date +%Y%m%d-%H%M%S)
mkdir -p ~/backups/zfs-rationalization
ssh -o BatchMode=yes olindo@10.10.20.50 "sudo -n zfs snapshot stripe@pre-zfs-rat-${TS} && sudo -n zfs snapshot -r stripe/truenas-docker@pre-zfs-rat-${TS}"
```

**Test di verifica Fase 0**:
```bash
ssh -o BatchMode=yes olindo@10.10.20.50 "sudo -n zfs list -t snapshot -r stripe | grep pre-zfs-rat-"
```
*(Atteso: snapshot presenti su `stripe`, `stripe/truenas-docker` e i 4 child dataset `homepage`, `jellyfin`, `prowlarr`, `qbittorrent`.)*

---

### Fase 1 — Promozione `/mnt/stripe/hermesAgent` a Dataset ZFS `stripe/hermesAgent`
Mantiene invariato il path `/mnt/stripe/hermesAgent` (zero modifiche richieste a `docker-compose.yaml` e `orbstack_failover.yml`).

```bash
# 1.1 Stop preventivo di hermes-main per quiescenza totale SQLite
ssh -o BatchMode=yes olindo@10.10.20.50 '
  sudo -n docker stop -t 25 hermes-main &&
  sudo -n docker ps --filter "name=hermes-main" --filter "status=running" -q
'
```

```bash
# 1.2 Spostamento atomico directory esistente, creazione dataset ZFS e copia dati
ssh -o BatchMode=yes olindo@10.10.20.50 '
  set -euo pipefail
  sudo -n mv /mnt/stripe/hermesAgent /mnt/stripe/hermesAgent.pre-zfs-migration
  sudo -n zfs create -o recordsize=16K -o compression=lz4 -o atime=off stripe/hermesAgent
  sudo -n chown olindo:k8s /mnt/stripe/hermesAgent
  sudo -n chmod 2775 /mnt/stripe/hermesAgent
  sudo -n rsync -aHAX /mnt/stripe/hermesAgent.pre-zfs-migration/ /mnt/stripe/hermesAgent/
'
```

```bash
# 1.3 Riavvio hermes-main e validazione integrità
ssh -o BatchMode=yes olindo@10.10.20.50 '
  sudo -n docker start hermes-main
'
```

**Test di verifica Fase 1 (Obbligatori)**:
```bash
ssh -o BatchMode=yes olindo@10.10.20.50 '
  # 1) Conferma dataset ZFS montato sul path corretto con recordsize 16K
  sudo -n zfs get -H -o name,property,value mounted,mountpoint,recordsize,compression stripe/hermesAgent
  # 2) Confronto conteggio file tra vecchio e nuovo path
  echo "OLD=$(sudo -n find /mnt/stripe/hermesAgent.pre-zfs-migration | wc -l) NEW=$(sudo -n find /mnt/stripe/hermesAgent | wc -l)"
  # 3) Verifica integrità e journal_mode=DELETE sui DB SQLite dentro il container
  sudo -n docker exec hermes-main sh -c '\''for db in $(find /opt/data -path /opt/data/common -prune -o -maxdepth 3 -name "*.db" -print); do echo "$db: $(sqlite3 "$db" "PRAGMA journal_mode; PRAGMA integrity_check;")"; done'\''
  # 4) Verifica healthcheck container ed endpoint HTTP
  sleep 10
  sudo -n docker inspect -f "{{.State.Health.Status}}" hermes-main
  curl -fsS http://127.0.0.1:9119/api/health && echo ""
'
```
*(Atteso: `mounted=yes`, `recordsize=16K`, `OLD == NEW`, tutti i DB `delete` + `ok`, health `healthy` e HTTP 200 su `/api/health`.)*

```bash
# 1.4 Configurazione Snapshot Task orario (1WEEK) + inclusione in Replication Task #3 su oliraid/backup-stripe
# (Eseguibile via truenas-master-mcp o midclt su TrueNAS — verificare prima i parametri di Task #3 con replication.get_instance)
ssh -o BatchMode=yes olindo@10.10.20.50 '
  sudo -n midclt call pool.snapshottask.create "{\"dataset\":\"stripe/hermesAgent\",\"recursive\":true,\"lifetime_value\":1,\"lifetime_unit\":\"WEEK\",\"naming_schema\":\"auto-%Y-%m-%d_%H-%M\",\"schedule\":{\"minute\":\"0\",\"hour\":\"*\",\"dom\":\"*\",\"month\":\"*\",\"dow\":\"*\",\"begin\":\"00:00\",\"end\":\"23:59\"},\"enabled\":true}"
'
```
*(Poi aggiornare Replication Task `#3` aggiungendo `"stripe/hermesAgent"` a `source_datasets` via `midclt call replication.update 3 ...` o `truenas-master-mcp`, e lanciare una replica manuale di test per verificare la creazione di `oliraid/backup-stripe/hermesAgent`.)*

**Test di verifica Task Backup Fase 1**:
```bash
ssh -o BatchMode=yes olindo@10.10.20.50 '
  sudo -n midclt call pool.snapshottask.query "[[\"dataset\", \"=\", \"stripe/hermesAgent\"]]"
  sudo -n midclt call replication.get_instance 3 | python3 -c "import sys,json; r=json.load(sys.stdin); print(r[\"source_datasets\"], r[\"state\"])"
'
```

---

### Fase 2 — Isolamento `bitmagnet-postgres` nel Dataset Dedicato `stripe/bitmagnet-postgres` (`recordsize=16K`)
Rimuove la write amplification da `stripe/truenas-docker` **e** prepara il terreno per Onda 4A (`postgres:16-alpine` → `17-alpine`).

```bash
# 2.1 Stop preventivo di bitmagnet e bitmagnet-postgres
ssh -o BatchMode=yes olindo@10.10.20.50 '
  cd /mnt/stripe/truenas-docker &&
  sudo -n docker compose stop bitmagnet bitmagnet-postgres
'
```

```bash
# 2.2 Creazione dataset ZFS ottimizzato per PostgreSQL + copia dati PG 16
ssh -o BatchMode=yes olindo@10.10.20.50 '
  set -euo pipefail
  sudo -n zfs create -o recordsize=16K -o compression=lz4 -o atime=off -o logbias=throughput stripe/bitmagnet-postgres
  sudo -n chmod 700 /mnt/stripe/bitmagnet-postgres
  sudo -n rsync -aHAX /mnt/stripe/truenas-docker/bitmagnet/postgres/ /mnt/stripe/bitmagnet-postgres/
  sudo -n mv /mnt/stripe/truenas-docker/bitmagnet/postgres /mnt/stripe/truenas-docker/bitmagnet/postgres.pre-zfs-migration
'
```

```bash
# 2.3 Aggiornamento bind-mount in docker/truenas/docker-compose.yaml (Git) e sync su TrueNAS
# Modificare il volume di bitmagnet-postgres da:
#   - /mnt/stripe/truenas-docker/bitmagnet/postgres:/var/lib/postgresql/data
# a:
#   - /mnt/stripe/bitmagnet-postgres:/var/lib/postgresql/data
```
Dopo la modifica in [docker/truenas/docker-compose.yaml](file:///Users/olindo/prj/k8s-lab/docker/truenas/docker-compose.yaml):
```bash
# Verifica diff prima del sync (non sovrascrive mai file diversi dal compose)
ssh -o BatchMode=yes olindo@10.10.20.50 "cat /mnt/stripe/truenas-docker/docker-compose.yaml" | diff -u - docker/truenas/docker-compose.yaml || true
rsync -av -e "ssh -o BatchMode=yes" docker/truenas/docker-compose.yaml olindo@10.10.20.50:/mnt/stripe/truenas-docker/docker-compose.yaml

# Riavvio mirato di bitmagnet-postgres e bitmagnet
ssh -o BatchMode=yes olindo@10.10.20.50 '
  cd /mnt/stripe/truenas-docker &&
  sudo -n docker compose up -d --no-deps bitmagnet-postgres &&
  sleep 10 &&
  sudo -n docker compose up -d --no-deps bitmagnet
'
```

```bash
# 2.4 Snapshot Task giornaliero dedicato per stripe/bitmagnet-postgres (03:00, 1WEEK — NON orario!)
ssh -o BatchMode=yes olindo@10.10.20.50 '
  sudo -n midclt call pool.snapshottask.create "{\"dataset\":\"stripe/bitmagnet-postgres\",\"recursive\":false,\"lifetime_value\":1,\"lifetime_unit\":\"WEEK\",\"naming_schema\":\"auto-%Y-%m-%d_%H-%M\",\"schedule\":{\"minute\":\"0\",\"hour\":\"3\",\"dom\":\"*\",\"month\":\"*\",\"dow\":\"*\",\"begin\":\"00:00\",\"end\":\"23:59\"},\"enabled\":true}"
'
```

**Test di verifica Fase 2 (Obbligatori)**:
```bash
ssh -o BatchMode=yes olindo@10.10.20.50 '
  sudo -n zfs get -H -o name,property,value recordsize,compression,logbias,used stripe/bitmagnet-postgres
  sudo -n docker inspect -f "{{.State.Health.Status}} {{range .Mounts}}{{.Source}}->{{.Destination}} {{end}}" bitmagnet-postgres
  sudo -n docker exec bitmagnet-postgres psql -U postgres -d bitmagnet -c "SELECT count(*) AS torrents FROM torrents; SELECT pg_size_pretty(pg_database_size('\''bitmagnet'\''));"
  curl -fsS -X POST http://127.0.0.1:3333/graphql -H "Content-Type: application/json" -d '\''{"query":"{ __typename }"}'\'' && echo ""
'
```
*(Atteso: `recordsize=16K`, mount `/mnt/stripe/bitmagnet-postgres->/var/lib/postgresql/data`, `healthy`, conteggio `torrents` integro, GraphQL `{"data":{"__typename":"Query"}}`.)*

---

### Fase 3 — Ottimizzazione Policy & Bonifica Residui (CON GATE DI CONFERMA ESPLICITA)

> [!CAUTION]
> **GATE OBBLIGATORIO (`GEMINI.md`)**: Tutti i comandi di rimozione/distruzione di questa fase (`zfs destroy`, `rm -rf`) richiedono **dry-run/listing del perimetro esatto e conferma esplicita dell'utente** prima dell'esecuzione.

1. **Rimozione Snapshot Task duplicato su `stripe/k8s-arr`**:
   - Disabilitare o eliminare il Task `#1` (`*/4h`, ridondante rispetto al Task `#3` orario).
   - Verifica: `sudo -n midclt call pool.snapshottask.query '[["dataset","=","stripe/k8s-arr"]]'`.
2. **Pulizia `stripe/qb_temp`** (`17.6 GB` di snapshot orfani + allineamento `recordsize`):
   - Listing dry-run: `sudo -n zfs list -t snapshot -o name,used,creation stripe/qb_temp`.
   - Dopo conferma esplicita utente: rimozione snapshot su `stripe/qb_temp` e verifica recupero spazio (`zfs list stripe/qb_temp`).
   - Impostazione `recordsize=128K` (o `16K` per allineamento a [[TrueNAS]]) per i futuri file: `sudo -n zfs set recordsize=16K stripe/qb_temp` (non impatta i file esistenti, si applica ai nuovi download).
3. **Bonifica directory di migrazione e residui legacy** *(dopo dry-run `du -sh` + conferma esplicita)*:
   - Rimozione backup transitori (dopo verifica 100% di Fase 1 e Fase 2):
     - `/mnt/stripe/hermesAgent.pre-zfs-migration`
     - `/mnt/stripe/truenas-docker/bitmagnet/postgres.pre-zfs-migration`
   - Verifica e rimozione residui pre-migrazione `mcp-host` in `/mnt/stripe/truenas-docker/`:
     - `bge-m3-models/` (`603 MB`), `mcp/` (`17 MB`), `bifrost/` (`5.5 MB`), `arrstack-mcp/` (`120 KB`), `docker-compose.yaml.bak*`
   - Verifica contenuto (read-only) e decisione con l'utente su:
     - `stripe/hermes-agent` (`61.4 MB`, fermo al 25 Oct)
     - `stripe/ix-apps` (`200 KB`, app native dismesse)
     - `/mnt/stripe/compose` (directory Sep 11)
4. **Recupero dei `285 GB` su `stripe/truenas-docker`**:
   - **Opzione A (Zero-risk, consigliata)**: lasciar scadere naturalmente gli snapshot `auto-*` esistenti (retention `1WEEK` → recupero automatico completo entro 7 giorni, senza alcun `zfs destroy` manuale).
   - **Opzione B (Recupero immediato, solo su conferma esplicita)**: dopo aver verificato che il nuovo snapshot post-Fase 2 sia replicato su `oliraid/backup-stripe`, eliminare selettivamente i vecchi snapshot `auto-*` di `stripe/truenas-docker` (escludendo l'ultimo e quelli di replica comuni — **attenzione a non rompere lo snapshot incrementale di Replication Task `#3`**!).

---

### Fase 4 — Consolidamento SSoT & Chiusura Piano
1. Aggiornare [storage.json](file:///Users/olindo/prj/k8s-lab/storage.json) censendo:
   - `stripe/hermesAgent` (nuovo dataset ZFS `16K`, snapshot orario + replica)
   - `stripe/bitmagnet-postgres` (nuovo dataset ZFS `16K`, snapshot giornaliero)
   - `stripe/truenas-docker` e i 4 child dataset (`homepage`, `jellyfin`, `prowlarr`, `qbittorrent`).
2. Aggiornare [TrueNAS.md](file:///Users/olindo/prj/k8s-lab/wiki/entities/TrueNAS.md) con la topologia `stripe` aggiornata.
3. Eseguire validazione e rigenerazione contesto:
   ```bash
   python3 scripts/network/validate_network.py && python3 scripts/wiki/build_wiki_context.py
   ```
4. Commit Git atomico della razionalizzazione + archiviazione piano (`status: archived`, `certified_for_ai: false`, `archived_at: <data>`).

---

## 4. Piano di Rollback Rapido
- **Fase 1 fallita**: `docker stop hermes-main` → `zfs unmount stripe/hermesAgent && zfs destroy stripe/hermesAgent` (previa conferma) → `mv /mnt/stripe/hermesAgent.pre-zfs-migration /mnt/stripe/hermesAgent` → `docker start hermes-main`.
- **Fase 2 fallita**: `git revert <commit-fase2>` + `rsync` compose → `docker compose stop bitmagnet bitmagnet-postgres` → `mv /mnt/stripe/truenas-docker/bitmagnet/postgres.pre-zfs-migration /mnt/stripe/truenas-docker/bitmagnet/postgres` → `docker compose up -d bitmagnet-postgres bitmagnet`.

---

## 5. Criterio di Chiusura
- `stripe/hermesAgent` è un dataset ZFS attivo (`recordsize=16K`), con snapshot orario e replica verde su `oliraid/backup-stripe`.
- `stripe/bitmagnet-postgres` è un dataset ZFS attivo (`recordsize=16K`), montato su `bitmagnet-postgres`, con snapshot giornaliero (fuori dal task orario di `truenas-docker`).
- `hermes-main` e `bitmagnet` risultano operativi e verificati.
- `storage.json`, `wiki/entities/TrueNAS.md`, `wiki/wiki_context.md` e `todo.md` sono aggiornati e committati.
- Sbloccata l'esecuzione del piano successivo [[docker-stacks-progressive-upgrade]].
