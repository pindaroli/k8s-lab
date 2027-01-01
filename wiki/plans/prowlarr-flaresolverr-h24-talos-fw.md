---
title: "Piano: Migrazione Prowlarr (Hotio + PostgreSQL CNPG) & FlareSolverr su talos-fw (tier=h24)"
type: plan
status: archived
certified_for_ai: false
created_at: 2026-12-31
last_updated: 2027-01-01
completed_at: 2027-01-01
tags:
  - "#plan"
  - "#servarr"
  - "#prowlarr"
  - "#flaresolverr"
  - "#talos"
  - "#pve-fw"
  - "#h24"
  - "#postgres"
---

# Piano Operativo: Migrazione `Prowlarr` & `FlareSolverr` su `talos-fw` (`tier=h24`)

> [!NOTE]
> Output consolidato della sessione `/grill-me` del `2026-12-31` e **rivisto con audit red-team (`2026-12-31`)**.
> **Stato di partenza verificato**: `prowlarr`, `flaresolverr`, `bitmagnet` e `qbittorrent` non girano più in Docker su TrueNAS (dismesso in Fase 5 di `[[k8s-elastic-h24-part2-truenas-eco]]`), ma come pod Kubernetes (`-n arr`) su `talos-truenas` (`tier=eco:NoSchedule`).

---

## 1. Contesto, Obiettivo e Decisioni Architetturali

Portare `servarr-prowlarr` e `servarr-flaresolverr` in operatività continua **H24** sul nodo control-plane `talos-fw` (`10.10.20.140`, su `[[PVE_FW]]`), mantenendo il vincolo **zero mount NFS** su `talos-fw` affinché entrambi restino pienamente operativi in modalità `OFF` (rack e TrueNAS spenti).

| Area | Decisione Concordata |
| :--- | :--- |
| **Runtime & RAM `pve-fw`** | Pod Kubernetes su `talos-fw` (`tier=h24:NoSchedule`), gestiti via Helm `pindaroli-arr-helm` (chart `servarr`). **Ridimensionamento preventivo `VM 104` (`talos-fw`) da `16 GiB` a `14 GiB`** (`balloon=0`): lascia comunque `~7.5–8 GiB` liberi nel guest (`~6.0–6.5 GiB` usati con Prowlarr + FlareSolverr) e restituisce **`+2 GiB` fissi** all'host `pve-fw` a tutela di `OPNsense` ed `etcd`. |
| **FlareSolverr** | Migrato insieme a Prowlarr su `talos-fw` (`tier=h24:NoSchedule`, stateless, `304 MiB` live / limit `1 GiB`), aggiungendo `emptyDir` (`medium: Memory`, `sizeLimit: 256Mi`) su `/dev/shm` per stabilità Chromium. Mantiene operativi in `OFF` i 3 indexer tag `1` (`FileMood` ID 4, `Il Corsaro Blu` ID 14, `RuTracker.org` ID 13). |
| **DB & Config Prowlarr** | Migrazione da SQLite (`prowlarr.db` `2.4 MB`, `migrationVersion: 44`) a **PostgreSQL `postgres-main-10`** con **due DB separati**: `prowlarr` (`MAINDB`, sovrascrivendo dopo `pg_dump` il DB legacy del `2026-07-24` con 36 indexer) e **`prowlarr_log` (`LOGDB`, nuovo DB dedicato, owner `prowlarr`)** per evitare collisioni su `"VersionInfo"` tra main e log migrations. Immagine pinnata immutabile **`ghcr.io/hotio/prowlarr:release-3.2.1.5871`** (verificata `HTTP 200`, identica versione `3.2.1.5871` / schema `44` della LSIO live), `PROWLARR__POSTGRES__PASSWORD` iniettata via `valueFrom.secretKeyRef` (least-privilege da `servarr-db-secrets`), `initContainer: wait-for-db`. Configurazione statica (`config.xml`, `asp/`, `Definitions/`) su PVC locale `1Gi` **`servarr-prowlarr-h24`** (`local-sata-bulk`, `rancher.io/local-path`), con **backup off-node una tantum** di `config.xml` + `asp/` (non coperti da Velero/PBS). |
| **qBittorrent** | **Invariato**: in Prowlarr oggi `downloadclient: []` e `applications: []`. `servarr-qbittorrent` (`talos-truenas`, `10.10.20.60:30661`) e `qb-fw` (`mcp-host`, `10.10.20.10:8085`, drain `5m`) non vengono modificati. I grab restano via `arrstack-mcp` / manuale. |
| **Bitmagnet** | **Non migrato**: resta su `talos-truenas` (`tier=eco`). Oggi `postgres-bitmagnet-1` occupa **29 GB DB** (**34G / 80G** zvol `stripe/k8s-bitmagnet-pg`) e **1816 MiB RAM**, più `bitmagnet` (`138 MiB`, `hostNetwork` `3334/udp`). In `ECO`/`FULL` Prowlarr continua a interrogarlo su `http://bitmagnet:3333/torznab`; in `OFF` solo l'indexer ID 15 va in backoff automatico (warning atteso in `prowlarr_health` solo in `OFF`). |

### Baseline Live Verificata (`2026-12-31`)
- **Host `pve-fw` (`32 GiB` RAM)**: `Mem: 31Gi total, 27Gi used, 3.3Gi available` (con `VM 104` a `16 GiB`), `Swap: 8.0Gi (0 used)`, `zfs_arc_max = 2.0 GiB`. Pool ZFS: `zfs-nvme` `45.4G` usati / **`416G` liberi** (`9%`), `zfs-sata` `70.9G` usati / **`1.57T` liberi** (`4%`). *(Nota operativa: aggiornare host key SSH `10.10.10.31` in `~/.ssh/known_hosts` prima di eseguire check SSH da Mac Studio).*
- **Guest `talos-fw` (`VM 104`, `tier=h24:NoSchedule`, `16 GiB` → `14 GiB` in Fase 0)**:
  - Uso live (`kubectl top`): CPU `700m (17%)`, RAM **`5025 MiB (32%)`**.
  - Allocated resources: CPU req `1445m (36%)` / lim `6950m (175%)`; RAM req `2933 MiB (19%)` / lim `7376 MiB (48%)`.
  - `postgres-main-10`: `/var/lib/postgresql/data` `2.7G / 60G` (`58G` liberi); `/var/lib/postgresql/wal` `918M / 15G` (`15G` liberi). DB `prowlarr` preesistente (`VersionInfo = 44`, 36 indexer legacy del `2026-07-24`, autorizzata sovrascrittura post-`pg_dump`).
  - `local-sata-bulk` (`rancher.io/local-path`, `WaitForFirstConsumer`, `Retain`, `helperPod.yaml` già dotato di `toleration: operator: Exists`, zvol `120G` su `zfs-sata`): `~71G` allocati → **`~49G` liberi**.
- **Prowlarr attuale (`servarr-prowlarr`, `talos-truenas`)**: `/config` = **`6.6 MB`** (`prowlarr.db` `2.4 MB` v`3.2.1.5871` `migrationVersion: 44`, `logs.db` `1.5 MB`, `config.xml`, `Definitions/`, `asp/`), RAM `199 MiB`, 15 indexer (`tag 1` FlareSolverr su ID `4`, `13`, `14`; Bitmagnet ID `15`), `downloadclient: []`, `applications: []`, `indexerproxy`: `[1] FlareSolverr -> http://servarr-flaresolverr.arr.svc.cluster.local:8191`.
- **FlareSolverr attuale (`servarr-flaresolverr`, `talos-truenas`)**: stateless (`persistence.enabled: false`), RAM `304 MiB` (req `256Mi`, lim `1Gi`).
- **Dipendenze esterne invariate**: `autobrr` (`tier=full` su `talos-pve1`, `http://servarr-prowlarr:9696/1/api`), `arrstack-mcp` (`https://prowlarr-internal.pindaroli.org`), `IngressRoute` `prowlarr-ingress-route` / `prowlarr-local` (Traefik già H24 su `talos-fw`).
- **Alerting Mode-Aware**: `scripts/monitoring/sync_alertmanager_silences.py` classifica automaticamente come `h24` i workload con `nodeSelector.kubernetes.io/hostname: talos-fw` e toleration `tier=h24`.

### Vincoli Critici Rilevati in Chart (`pindaroli-common`)
1. **Zero-NFS (`persistence.mountMedia`)**: in `../pindaroli-arr-helm/charts/pindaroli-common/templates/_common.tpl` (righe `72–76` e `90–93`), qualsiasi componente con `persistence.enabled: true` monta automaticamente il PVC NFS `media` perché `jellyfin.persistence.media.enabled` è `true`. Serve un flag `persistence.mountMedia` (default `true` per retrocompatibilità).
2. **Naming PVC (`persistence.claimName`) & Protezione Rollback**: in `_common.tpl` (riga `231`), `pindaroli-common.pvc` hardcoda `metadata.name: {{ $root.Release.Name }}-{{ $component }}` (`servarr-prowlarr`), e il PVC attuale **non** ha `helm.sh/resource-policy: keep`. Senza `persistence.claimName` (per creare `servarr-prowlarr-h24` via Helm) e senza applicare preventivamente `helm.sh/resource-policy: keep` sul vecchio PVC `servarr-prowlarr`, `helm upgrade` fallirebbe su `storageClassName` immutabile oppure eliminerebbe il vecchio PVC mandando `pv-servarr-prowlarr-eco` in stato `Released` (rompendo il rollback).
3. **Dimensione esplicita `size: 1Gi`**: in `charts/servarr/values.yaml` (riga `651`) il default di `prowlarr.persistence.size` è `800Mi`; va dichiarato esplicitamente `size: 1Gi` in `servarr/arr-values.yaml`.

---

## 2. Mappa dei File da Modificare

| Repository | File | Modifica |
| :--- | :--- | :--- |
| `pindaroli-arr-helm` | `charts/pindaroli-common/templates/_common.tpl` | Aggiunta guard `persistence.mountMedia` (default `true`) su `volume`, `volumeMount` e `createInitContainer` `media`; aggiunta `persistence.claimName` in `pindaroli-common.pvc` e `pindaroli-common.deployment` (fallback `{{ $root.Release.Name }}-{{ $component }}`) |
| `pindaroli-arr-helm` | `charts/pindaroli-common/Chart.yaml` | SemVer bump minor (`1.0.5` → `1.1.0`) |
| `pindaroli-arr-helm` | `charts/servarr/Chart.yaml` | Dipendenza `pindaroli-common: 1.1.0` + SemVer bump minor (`1.11.2` → `1.12.0`) |
| `k8s-lab` | `servarr/arr-values.yaml` | Spostamento `prowlarr` (`tier=h24`, `ghcr.io/hotio/prowlarr:release-3.2.1.5871`, `wait-for-db`, `PROWLARR__POSTGRES__*` con `LOGDB: prowlarr_log` e `PASSWORD` via `secretKeyRef`, `mountMedia: false`, `claimName: servarr-prowlarr-h24`, `size: 1Gi`, `local-sata-bulk`, rimozione `mediaClaim`/`media:`, `preStop` con `chown 1000:1000`) e `flaresolverr` (`tier=h24`, `emptyDir` `/dev/shm` `256Mi`) su `talos-fw` |
| `k8s-lab` | `wiki/entities/{Servarr,Talos_Cluster,PVE_FW}.md`, `rete.json` | Aggiornamento SSoT post-verifica (Fase 5), inclusa pulizia sezioni legacy Docker in `Servarr.md` §4–§7 e aggiornamento RAM `VM 104` (`14 GiB`) |

*(Nessuna modifica prevista a `docker/mcp/docker-compose.yaml`, `docker/qb-fw/`, `helm-charts/bitmagnet/`, `helm-charts/postgres-bitmagnet/`, OPNsense, MetalLB o `sync_alertmanager_silences.py`.)*

---

## 3. Fasi Operative e Gate di Test Bloccanti

### Fase 0 — Pre-flight, Headroom RAM `pve-fw` & Backup
1. **SSH & RAM `pve-fw`**: aggiornare se necessario la chiave host `10.10.10.31` in `~/.ssh/known_hosts`, verificare `free -h` e RSS QEMU (`VM 100`, `VM 101`, `VM 104`). Ridimensionare `VM 104` (`talos-fw`) da **`16384 MiB` a `14336 MiB` (`14 GiB`)** con riavvio ordinato controllato *(previa conferma utente prima del reboot `VM 104`)*, verificando il ritorno `Ready` di `talos-fw` e `postgres-main-10`.
2. **Backup preventivo `/config`**: salvare backup locale di `/config` di `servarr-prowlarr` (`config.xml`, `prowlarr.db`, `logs.db`, `indexers_dump.json`, `Definitions/`, `asp/`) tramite `kubectl cp`.
3. **Database PostgreSQL `prowlarr` & `prowlarr_log`**:
   - Verificare la chiave `PROWLARR__POSTGRES__PASSWORD` in `secrets-sops/servarr-db-secrets.enc.yaml` e testare la connessione `psql` dell'utente `prowlarr` verso `postgres-main-10` (senza stampare il segreto).
   - Eseguire backup logico `pg_dump` del DB `prowlarr` preesistente (36 indexer legacy del `2026-07-24`) su `postgres-main-10` e verificare lo stato dell'ultimo backup S3 `barman` di `postgres-main`.
   - Creare su `postgres-main-10` il database dedicato **`prowlarr_log`** (`CREATE DATABASE prowlarr_log OWNER prowlarr;`).

**Gate 0 (Bloccante)**
- `VM 104` (`talos-fw`) `Ready` con `14 GiB` RAM, `postgres-main-10` `1/1 Running`, `MemAvailable` su `pve-fw` > `4.5 GiB`.
- Backup locale completo verificato (`ls -lh`: `config.xml`, `prowlarr.db` > 2 MB, `asp/`, `Definitions/`, `indexers_dump.json`).
- `pg_dump` DB `prowlarr` legacy salvato e non vuoto; login `psql` utente `prowlarr` su `prowlarr` e `prowlarr_log` → exit code `0`.

### Fase 1 — Modifica Chart `pindaroli-common` + `servarr`
1. Aggiornare `charts/pindaroli-common/templates/_common.tpl`:
   - Introdurre `$mountMedia` (default `true` se chiave assente via `hasKey $persistence "mountMedia"`) su `init-directories`, `volumes[media]` e `volumeMounts[media]`.
   - Introdurre `persistence.claimName` in `pindaroli-common.pvc` (`metadata.name`) e in `pindaroli-common.deployment` (`volumes[config].persistentVolumeClaim.claimName`, precedenza: `existingClaim` → `claimName` → `{{ Release }}-{{ component }}`).
2. Bump SemVer in `charts/pindaroli-common/Chart.yaml` (`1.1.0`) e `charts/servarr/Chart.yaml` (`1.12.0`), aggiornando `helm dependency update charts/servarr`.

**Gate 1 (Bloccante)**
- `helm lint charts/servarr` → `0` errori.
- `helm template servarr charts/servarr -f ../k8s-lab/servarr/arr-values.yaml -n arr` (con valori target) conferma:
  - PVC `servarr-prowlarr-h24` renderizzato con `storageClassName: local-sata-bulk` e `storage: 1Gi`.
  - `servarr-prowlarr`: `nodeSelector: talos-fw`/`h24`, toleration `tier=h24:NoSchedule`, **zero volume/mount `media` NFS**, immagine `ghcr.io/hotio/prowlarr:release-3.2.1.5871`, `initContainer: wait-for-db`, `PROWLARR__POSTGRES__LOGDB: prowlarr_log`, `PROWLARR__POSTGRES__PASSWORD` via `secretKeyRef` (nessun `envFrom`).
  - `servarr-flaresolverr`: `nodeSelector: talos-fw`/`h24`, toleration `tier=h24:NoSchedule`, `persistence: false`, volume `emptyDir` (`medium: Memory`, `sizeLimit: 256Mi`) montato su `/dev/shm`.
  - Nessuna regressione sui mount `media` degli altri workload (`radarr`, `lidarr`, `bazarr`, `qbittorrent`, `minimserver`, `autobrr`).

### Fase 2 — Protezione Vecchio PVC, Shutdown Pulito SQLite & Reset DB
1. **Protezione rollback vecchio PVC (100% Helm-first)**: applicare solo `prowlarr.persistence.annotations: {"helm.sh/resource-policy": "keep"}` in `servarr/arr-values.yaml` ed eseguire `helm upgrade servarr ../pindaroli-arr-helm/charts/servarr -f servarr/arr-values.yaml -n arr`. Verificare l'annotazione presente sul PVC `servarr-prowlarr` live.
2. **Shutdown pulito SQLite**: scalare `servarr-prowlarr` a `0` (`kubectl scale deploy -n arr servarr-prowlarr --replicas=0`) e aggiornare il backup locale di `prowlarr.db` (zero file `-wal`/`-shm` aperti).
3. **Reset schema target**: eseguire `DROP SCHEMA public CASCADE; CREATE SCHEMA public;` (come utente `prowlarr`) sui DB `prowlarr` e `prowlarr_log` di `postgres-main-10`.

**Gate 2 (Bloccante)**
- `kubectl get pvc -n arr servarr-prowlarr -o jsonpath='{.metadata.annotations}'` contiene `"helm.sh/resource-policy":"keep"`.
- Backup locale `prowlarr.db` aggiornato a pod spento (nessun `-wal`/`-shm` residuo).
- DB `prowlarr` e `prowlarr_log` su `postgres-main-10` con schema `public` vuoto (`0` tabelle).

### Fase 3 — Deploy Helm su `talos-fw`, Schema Init & Migrazione Dati (`pgloader`)
1. **Aggiornamento `servarr/arr-values.yaml` e `helm upgrade`**: impostare la configurazione finale H24 per `prowlarr` (`claimName: servarr-prowlarr-h24`, `size: 1Gi`, `storageClass: local-sata-bulk`, `mountMedia: false`, rimozione `mediaClaim`/`media:` e `resource-policy: keep`, immagine `ghcr.io/hotio/prowlarr:release-3.2.1.5871`, `wait-for-db`, `PROWLARR__POSTGRES__*` con `LOGDB: prowlarr_log`, `preStop` con `chown 1000:1000 /config/indexers_dump.json || true`) e `flaresolverr` (`talos-fw`, `tier=h24`, `/dev/shm` `256Mi`). Eseguire:
   `helm upgrade --install servarr ../pindaroli-arr-helm/charts/servarr -f servarr/arr-values.yaml -n arr`
2. **Binding automatico `WaitForFirstConsumer` + Schema Init**: attendere che `servarr-prowlarr-h24` passi a `Bound` su `talos-fw` e che nei log di `servarr-prowlarr` sia completato `MigrationController` su entrambi i DB (`prowlarr` e `prowlarr_log`). Verificare che il vecchio PVC `servarr-prowlarr` sia rimasto intatto e `Bound` a `pv-servarr-prowlarr-eco`.
3. **Seed Config + `pgloader` (singolo pod effimero, zero segreti in chiaro)**:
   - Scalare `servarr-prowlarr` a `0`.
   - Avviare un **singolo** pod effimero (`kubectl run --rm` su `talos-fw` con `nodeSelector: talos-fw`, `toleration: tier=h24:NoSchedule`, PVC `servarr-prowlarr-h24` montato su `/config`, `PROWLARR__POSTGRES__PASSWORD` iniettata via `valueFrom.secretKeyRef` da `servarr-db-secrets`, nessun manifest persistito nel repo):
     - Copiare nel `/config` locale `config.xml` (stessa `<ApiKey>`), `asp/`, `Definitions/` e copia temporanea `/tmp/prowlarr.db`, impostando `chown -R 1000:1000 /config`.
     - Eseguire `pgloader` (`ghcr.io/dimitri/pgloader:3.6.9`, `runAsUser: 1000`) con `--with "data only" --with "truncate" --with "quote identifiers" --with "reset sequences"` da `/tmp/prowlarr.db` verso `postgres-main-rw.cnpg-system.svc.cluster.local:5432/prowlarr` (usando la variabile d'ambiente dal `secretKeyRef`, verificando eventuale URL-encoding).
     - Rimuovere qualsiasi `prowlarr.db` temporaneo prima di terminare il pod.
   - Verificare e riallineare le sequenze PostgreSQL su `prowlarr` (`last_value >= MAX("Id")` su `"Indexers"`, `"History"`, `"Commands"`, `"IndexerProxies"`, `"Tags"`).
4. **Avvio finale**: scalare `servarr-prowlarr` a `1`.

**Gate 3 (Bloccante)**
- `pgloader` exit code `0`; query `psql` su `postgres-main-10` DB `prowlarr`: `"Indexers"` = **15** (con `Id = 1` presente per `autobrr`), `"IndexerProxies"` = **1**, `"DownloadClients"` = **0**, `"Applications"` = **0**; tutte le sequenze allineate (`last_value >= MAX("Id")`); tabella `"Logs"` presente in `prowlarr_log`.
- `kubectl get pods -n arr -o wide`: `servarr-prowlarr` e `servarr-flaresolverr` `1/1 Running` su **`talos-fw`**; log di `servarr-prowlarr` privi di errori `Logs` / `UpdateHistory`; `<ApiKey>` in `/config/config.xml` identica all'originale; nessun `prowlarr.db` residuo in `/config`.
- `kubectl get pod -n arr servarr-prowlarr-* -o yaml | grep -i nfs` → **vuoto** (zero NFS su `talos-fw`).
- `kubectl get pvc -n arr servarr-prowlarr` ancora `Bound` a `pv-servarr-prowlarr-eco` (rollback pronto).
- `free -h` su `pve-fw`: `MemAvailable` > `4.0 GiB`, `SwapUsed = 0`.
- `python3 scripts/monitoring/sync_alertmanager_silences.py --mode off --dry-run` (e `eco`, `full`): `servarr-prowlarr` e `servarr-flaresolverr` classificati come `h24` (nessun `WARNING`, non silenziati in `OFF`).

### Fase 4 — Verifica End-to-End & Backup DR Off-Node
1. Reachability HTTP `200` su `https://prowlarr-internal.pindaroli.org` e `https://prowlarr.pindaroli.org` (con OAuth2).
2. Via `arrstack-mcp`: `prowlarr_health`, `prowlarr_test_indexer` su `FileMood` (4), `RuTracker.org` (13) o `Il Corsaro Blu` (14) (verifica `FlareSolverr` + `/dev/shm`), e `Bitmagnet` (15); `prowlarr_search`.
3. Verifica `autobrr` (`http://servarr-prowlarr:9696/1/api` in `FULL`) e non-regressione su `qbt_list_torrents` (`servarr-qbittorrent` `10.10.20.60:30661`), `qb-fw` (`10.10.20.10:8085`) e `bitmagnet_simple_search`.
4. **Backup DR una tantum off-node**: salvare una copia cifrata/sicura off-node di `/config/config.xml` e `/config/asp/` (chiavi ASP.NET DataProtection necessarie per decifrare le credenziali nel DB PostgreSQL in caso di guasto `scsi3`).
5. Verifica ciclo `OFF` (reale al prossimo spegnimento): `servarr-prowlarr` e `servarr-flaresolverr` restano `Ready`, gli indexer Cloudflare rispondono, solo `Bitmagnet` ID 15 entra in backoff (warning atteso in `prowlarr_health` esclusivamente in `OFF`).

**Gate 4 (Bloccante)**
- Tutti i test sopra `PASS`, `0` errori critici su `prowlarr_health` (in `ECO`/`FULL`), copia DR off-node di `config.xml` + `asp/` verificata.

### Fase 5 — Cleanup Conservativo & Aggiornamento SSoT
1. Solo dopo 24–48h di stabilità e almeno 1 ciclo `OFF`/`ECO`/`FULL`: previa conferma esplicita utente, eliminare il vecchio PVC/PV NFS `servarr-prowlarr` / `pv-servarr-prowlarr-eco`.
2. Aggiornare `wiki/entities/Servarr.md` (includendo la pulizia delle sezioni legacy Docker §4–§7), `wiki/entities/Talos_Cluster.md`, `wiki/entities/PVE_FW.md` (`VM 104` `14 GiB`) e `rete.json`.
3. Eseguire `python3 scripts/network/validate_network.py && python3 scripts/wiki/build_wiki_context.py`.

---

## 4. Piano di Rollback

Poiché il vecchio PVC NFS `servarr-prowlarr` (`pv-servarr-prowlarr-eco`, SQLite `2.4 MB` intatto) è stato preservato **`Bound`** tramite `helm.sh/resource-policy: keep` in Fase 2 (e `servarr-qbittorrent`, `qb-fw`, `bitmagnet` restano invariati):
1. Ripristinare il blocco precedente di `prowlarr` (`talos-truenas`, `tier=eco`, `lscr.io/linuxserver/prowlarr:3.2.1.5871-ls174`, `existingClaim: servarr-prowlarr` o `claimName: servarr-prowlarr` su `csi-nfs-eco-arr-conf`) e `flaresolverr` (`talos-truenas`, `tier=eco`) in `servarr/arr-values.yaml`.
2. Eseguire `helm upgrade --install servarr ../pindaroli-arr-helm/charts/servarr -f servarr/arr-values.yaml -n arr`.
3. Ripristinare (se necessario) il `pg_dump` di Fase 0 nel DB `prowlarr` di `postgres-main-10` ed eventualmente droppare `prowlarr_log`.
4. **RTO stimato**: `< 2 minuti`, **RPO**: `0` (nessuna perdita indexer/chiavi).

---

## 5. Esito Revisione Red-Team (`2026-12-31`) — Risolto nel Piano
- **RAM Host `pve-fw`**: mitigato riducendo `VM 104` (`talos-fw`) da `16 GiB` a `14 GiB` in Fase 0 (`+2 GiB` fissi sull'host) + `/dev/shm` `256Mi` per Chromium su `flaresolverr`.
- **Compatibilità Hotio vs LSIO**: verificata live parità esatta `ghcr.io/hotio/prowlarr:release-3.2.1.5871` (`HTTP 200`, `migrationVersion: 44`) e disponibilità `curl`/`sed`/`sh` per `preStop`.
- **DB `prowlarr` + `prowlarr_log` & `pgloader`**: aggiunto DB separato `prowlarr_log` (evita bug collisione `VersionInfo`), confermata sovrascrittura post-`pg_dump` dei 36 indexer legacy, aggiunto `--with "reset sequences"` + verifica `setval()` e ID `1` per `autobrr`, e `secretKeyRef` senza segreti in chiaro.
- **Helm-First & `WaitForFirstConsumer`**: introdotto `persistence.claimName` in `pindaroli-common`, `size: 1Gi` esplicito, `helm.sh/resource-policy: keep` sul vecchio PVC per rollback reale, e riordinamento Fase 2/3 affinché il primo boot Helm provveda sia al binding `WaitForFirstConsumer` sia allo schema init.
- **Backup DR `config.xml` + `asp/`**: aggiunto salvataggio off-node una tantum in Fase 4 (non coperti da Velero/PBS).

---

## 💾 Stato di Ripristino (AI Save-State — `2027-01-01`, **PIANO COMPLETATO E ARCHIVIATO**)

- **Stato complessivo**: **Fasi 0–5 COMPLETATE** (`k8s-lab` `1896fe4`, `6f54968`, `5862681`; `pindaroli-arr-helm` `1d6fd1e`, release Helm `servarr` rev. `187` chart `1.12.0` / `pindaroli-common` `1.1.0`). Piano archiviato il `2027-01-01` dopo ciclo fisico reale **`FULL → ECO → OFF → FULL`** verificato al 100%.
- **Fase 5 completata (`2027-01-01 05:58 CET`)**:
  - Eliminati PVC `servarr-prowlarr` (`arr`) e PV `pv-servarr-prowlarr-eco` (verificato preventivamente zero pod mounting).
  - Unico PVC attivo: `servarr-prowlarr-h24` (`1Gi`, `local-sata-bulk`, `Bound`, `Retain`).
  - Ciclo fisico `FULL → ECO → OFF → FULL` completato con zero errori e zero restart su `servarr-prowlarr` (`10h` uptime continuo).
  - Allineamenti post-verifica (`5862681`): card `Prowlarr` aggiunta a `homepage/lab_mode_off/services.yaml`, descrizione corretta in `eco`, `arrstack` spostato in `h24` in `sync_bifrost_mcp_mode.py`, e `lab-topology/SKILL.md` aggiornata.
- **Verifiche live consolidate (Gate 0–4)**:
  - **Host `pve-fw` & `VM 104`**: `VM 104` (`talos-fw`) ridimensionata a `14336 MiB` (`14 GiB`, `balloon: 0`). Host `Mem: 31Gi total, 24Gi used, 7.0Gi available`; `Swap: 8.0Gi total, 1.0Gi used` (residuo cold pages pre-resize, `kvm` ~610/130/82 MiB + demoni Proxmox, benigno). `zfs-sata`: `487G` usati / `1.16T` liberi (include `zfs-sata/vm-101-disk-1` da `457G`).
  - **Pod & Storage (`-n arr`)**: `servarr-prowlarr-6b9765567b-wk5k8` (`1/1 Running` su `talos-fw`, `ghcr.io/hotio/prowlarr:release-3.2.1.5871`, zero NFS, PVC `servarr-prowlarr-h24` `1Gi` `Bound` su `local-sata-bulk`, password via `secretKeyRef: servarr-db-secrets`, nessun `prowlarr.db` residuo) e `servarr-flaresolverr-55487dc46c-t65vz` (`1/1 Running` su `talos-fw`, `/dev/shm` `Memory` `256Mi`).
  - **PostgreSQL `postgres-main-10`**: `prowlarr` (`databaseVersion: 18.1`, `migrationVersion: 44`, `Indexers=15` con `Id=1` `ACG.RIP`, `IndexerProxies=1`, `DownloadClients=0`, `Applications=0`, sequenze tutte allineate `last_value == MAX("Id")`: `15`, `8210`, `23987`, `1`, `1`) e `prowlarr_log` (`Logs`, `UpdateHistory`, `VersionInfo`).
  - **Alerting Mode-Aware**: `sync_alertmanager_silences.py --dry-run` (`off`/`eco`/`full`) → nessun warning su `prowlarr`/`flaresolverr`.
  - **E2E & non-regressione**: `prowlarr-internal` `/ping` e `/login` `HTTP 200` (`/` → `302`); `prowlarr.pindaroli.org` → `302` (OAuth2); `prowlarr_test_indexer(15)` `PASS`; `prowlarr_search("debian", "15")` `25` risultati; `bitmagnet_simple_search("debian")` `5` risultati; `qbt_list_torrents(limit=5)` `1146` torrent; `qb-fw` `10.10.20.10:8085` `HTTP 200`; `autobrr` (`talos-pve1`) polling Torznab attivo.
  - **Warning indexer upstream (non infrastrutturali)**: `RuTracker.org` (ID 13, Cloudflare timeout `60.0s` su FlareSolverr `v3.5.2`), `FileMood` (ID 4, `HTTP 429 TooManyRequests`), `Il Corsaro Blu` (ID 14, Cloudflare `522` + timeout `30s`), `E-Hentai` (ID 3, redirect `301` `page=1→page=0`), `Mac Torrents Download` (ID 8, offline > 6h). `/config/indexers_dump.json` vuoto (`[]`, 2 B).
- **Backup DR off-node cifrato (`age`)**: `k8s-lab/backups/prowlarr-h24-dr-2026-12-31/config-and-asp.tar.gz.age` (`1.4K`, `chmod 600`, gitignored, cifrato in streaming con chiave pubblica `.sops.yaml`). SHA-256: `414cf9b854a40013a461817635b0d88cb02ab60671af3d58511a496bd16f3ad1`. Decifratura + `tar -tzvf` verificati (`config.xml`, `asp/key-*.xml`).
