---
title: "Servarr Stack & qBittorrent"
last_updated: "2027-01-01"
confidence: "High"
tags:
  - "#app"
  - "#media"
  - "#torrent"
provenance:
  - "servarr/opnsense-port-forward-config.md"
---

> [!NOTE]
> **Aggiornamento `2026-12-31` (`[[prowlarr-flaresolverr-h24-talos-fw]]` & `[[k8s-elastic-h24-part2-truenas-eco]]`)**:
> - **Tier `H24` (`talos-fw`, `tier=h24:NoSchedule`, zero NFS)**: **`servarr-prowlarr`** (`ghcr.io/hotio/prowlarr:release-3.2.1.5871`, DB PostgreSQL CNPG **`prowlarr`** + **`prowlarr_log`** su `postgres-main-10`, PVC locale `1Gi` `servarr-prowlarr-h24` su `local-sata-bulk`, `persistence.mountMedia: false`; vecchio PVC/PV NFS `servarr-prowlarr`/`pv-servarr-prowlarr-eco` dismesso in Fase 5 il `2027-01-01`) e **`servarr-flaresolverr`** (`ghcr.io/flaresolverr/flaresolverr:v3.5.2`, stateless, `/dev/shm` `emptyDir` `256Mi`).
> - **Tier `ECO` (`talos-truenas`, `tier=eco:NoSchedule`)**: **`qbittorrent`** (`qbt-p2p-pool` `10.10.20.60:30661`), **`minimserver`** (`hostNetwork` SSDP/DLNA), **`bitmagnet`** (`hostNetwork` `3334/udp`, DB dedicato `postgres-bitmagnet` CNPG `PG 17.12` su `stripe/k8s-bitmagnet-pg`) e **`webhook-normalizer`** (`custom-normalizer:1.7.1`, licenze e `JELLYFIN_TOKEN` in SOPS) con PV statici NFS su `10.10.20.50` (`helm-charts/eco-storage`). I container Docker corrispondenti su TrueNAS e `stripe/bitmagnet-postgres` sono stati dismessi.
> - **`arrstack-mcp`**: gira H24 su `VM 101` (`10.10.20.10`) e punta a `https://{prowlarr,qbittorrent,bitmagnet}-internal.pindaroli.org`.

# Servarr Stack

La stack Servarr (Radarr, Sonarr, Lidarr, Prowlarr) è ospitata nel namespace `arr` e utilizza PostgreSQL per i database.

## 1. Sicurezza e Accesso
Tutti i servizi esposti esternamente (es. `radarr.pindaroli.org`) sono protetti da [[OAuth2_Proxy]]. Il traffico interno è diretto o passa via Traefik `-internal`.

## 2. qBittorrent (UPnP & Port Forwarding)
qBittorrent è isolato via MetalLB su un IP dedicato (`10.10.20.60`).
Non utilizza più i sidecar Xray/VPN, il traffico è diretto.

### Configurazione UPnP su OPNsense
Per garantire la raggiungibilità dei peer, qBittorrent utilizza UPnP.
1. **LoadBalancer**: Il servizio `qbittorrent-bittorrent-lb` espone la porta `30661`.
2. **OPNsense**: UPnP & NAT-PMP abilitato sulla WAN.
3. **Access Control**: OPNsense ha una regola UPnP restrittiva per permettere solo all'IP del LoadBalancer di aprire porte:
   `allow 30661-30661 10.10.20.60/32 30661-30661`
4. **Local Traffic Policy**: Il servizio Kubernetes DEVE avere `externalTrafficPolicy: Local` per preservare l'IP sorgente necessario a UPnP.

### Categorie e Percorsi di Salvataggio
Le categorie di download sono gestite in modo dichiarativo e create automaticamente al post-deploy tramite un Job Helm. Esse risiedono nella share NFS `media` sotto la cartella `/media/downloads/`:
* **`radarr`** (Film) -> `/media/downloads/radarr` (fisico: `/mnt/oliraid/arrdata/media/downloads/radarr`)
* **`lidarr`** (Musica Pop/Rock) -> `/media/downloads/lidarr` (fisico: `/mnt/oliraid/arrdata/media/downloads/lidarr`)
* **`readarr`** (Libri/Audiolibri) -> `/media/downloads/readarr` (fisico: `/mnt/oliraid/arrdata/media/downloads/readarr`)
* **`classical`** (Musica Classica) -> `/media/downloads/classical` (fisico: `/mnt/oliraid/arrdata/media/downloads/classical`)

Tutte le categorie utilizzano l'Auto Torrent Management (TMM) per gestire lo spostamento automatico dei file una volta pronti.

## 3. Lidarr & Music Ingestion
La gestione musicale è affidata a una singola istanza Lidarr.
- **Scopo**: Gestione automatica musica (Pop, Rock, Elettronica, ecc.).
- **Ingestione**: Automatico tramite Completed Download Handling abilitato.
- **Volume Ingestione (RW)**: `/Volumes/arrdata/media/music/pop_rock`.
- **Categoria qBittorrent**: `lidarr` (mappato a `/media/downloads/lidarr`).

*(Nota: L'architettura multi-istanza con `lidarr-classic` e `jellyfin-classic` è stata dismessa per semplificare la gestione).*

## 4. MCP Server & Automazione (`arrstack-mcp`)
Lo stack Servarr è governato tramite il server MCP `arrstack-mcp`, ospitato H24 su `VM 101` (`mcp-host`, `10.10.20.10:8100/arrstack/mcp` dietro Traefik Umbrella Gateway) e configurato centralmente in `~/.gemini/config/mcp_config.json`.
- **Servizi Abilitati**: Radarr, Lidarr, Prowlarr (`https://prowlarr-internal.pindaroli.org`), qBittorrent (`https://qbittorrent-internal.pindaroli.org`), Bitmagnet (`https://bitmagnet-internal.pindaroli.org`) — gestione librerie multimediali, indexer, client download e ricerca full-text/multi-filtro sul crawler DHT decentralizzato GraphQL (`bitmagnet_simple_search`, `bitmagnet_complex_search`).
- **Prompt MCP 2.0 (Template Operativi)**:
  - `audit_downloads`: Ispezione stato download, rilevamento torrent in stallo o con errori, calcolo spazio disco libero e riassunto code.
  - `search_and_grab`: Workflow guidato di ricerca multimediale (film/musica) tramite Prowlarr/Radarr/Lidarr e accodamento automatico su qBittorrent.
  - `media_health_check`: Diagnosi globale di connettività, risposte API e stato di salute per tutti i componenti della stack (Radarr, Lidarr, Prowlarr, qBittorrent).
- **qBittorrent Security & Declarative Config Bundle (`qbt-config-bundle`)**: A seguito del breaking change introdotto da qBittorrent v5.2.x (rinomina cookie da `SID` a `QBT_SID_<PORT>`), sia `servarr-qbittorrent` (K8s `-n arr`, `strategy: Recreate`) sia `qb-fw` (`VM 101`, Docker Compose) utilizzano l'immagine init immutabile **`ghcr.io/pindaroli/qbt-config-bundle:<semver>`** (`docker/qbt-config-bundle/`, `python:3.12-alpine`, build CI `.github/workflows/docker-qbt-config-bundle.yml` con unit test e gate bloccante anti-segreti/anti-PII). L'init `qbt_init.py` (100% stdlib, parser Qt INI `MigrationVersion=12` line-preserving) mantiene allineati i 79 plugin `.py` puliti (+ `rutor.json`, `rutor.ico`, `prowlarr.py`), `categories.json` (10 categorie con `share_limits_mode: Default`), `web_clientdata.json`, limiti 1:1 (`15360/300 KiB/s`, `8 DL / 23 active / 15 UL`), DiskIO (`Posix`, `DisableOSCache`, `MaxActiveCheckingTorrents=1`), `MailNotification\*` derivato da env SOPS (zero password/PII nell'immagine, `SMTPEncryptionType` derivato da `SMTP_PORT`), `[WebUI]` unprefixed con purge delle chiavi `WebUI\*` stale da `[Preferences]`, set-subtraction dei tag `e2e-*` e `prowlarr.json` profile-aware (`http://servarr-prowlarr.arr.svc.cluster.local:9696` su `qb`, `https://prowlarr-internal.pindaroli.org` su `qb-fw`). Rollout guidato via `scripts/servarr/rollout_qbt_bundle.sh` (`./go`, default read-only `--status`, `--mode canary`, `--sync-env`).
- **Issue Nota Preesistente (`qbittorrent-exporter`)**: il sidecar `ghcr.io/martabal/qbittorrent-exporter:v1.12.1` di `servarr-qbittorrent` restituisce `HTTP 503` (`up=0` in VictoriaMetrics) perché non riconosce il login `HTTP 204` di qBittorrent `5.3.1`. Da risolvere come follow-up dedicato (migrazione a `v2.0.4` con `QBITTORRENT_API_KEY`).
- **Incidente Correlato**: [[2026-09-02-qbittorrent-5.2-auth-cookie-breaking-change]].

## 4bis. qBittorrent H24 su `VM 101` (`qb-fw`) e Drain Fail-Safe verso TrueNAS
Per consentire download BitTorrent anche in modalità `OFF` (rack spento), è attiva un'istanza H24 **`qb-fw`** (`lscr.io/linuxserver/qbittorrent:5.3.1_v2.1.3-ls495`, `mem_limit: 1024m`, `MemoryWorkingSetLimit=384`) su **`VM 101` (`mcp-host`, `10.10.20.10`)**:
- **Split Storage**: `/opt/qb-fw/config` su disco root NVMe (`/dev/sda1`, `sync=standard`, incluso in `vzdump`); `/srv/qb-fw/{incomplete,downloads}` su zvol thin `zfs-sata/vm-101-disk-1` (`500G`, `volblocksize=16K`, `compression=lz4`, `sync=disabled`, `scsi2` `backup=0,discard=on,ssd=1`, `ext4` montato con `defaults,noatime,commit=30,nofail 0 2`).
- **Mount simmetrici & 10 categorie**: `/config`, `/data/incomplete`, `/media/downloads` allineati 1:1 con `servarr-qbittorrent` (tutte le 10 categorie reali sincronizzate via API).
- **Rete & Hardening**: WebUI su `10.10.20.10:8085` e `127.0.0.1:8085` con `WebUI\AuthSubnetWhitelistEnabled=false`, `Network\PortForwardingEnabled=false`, `WebUI\UseUPnP=false`; P2P `30662` TCP/UDP (DNAT OPNsense `opnsense_portforward.yml`); Traefik H24 (`qbt-fw.pindaroli.org` con `oauth2-auth` + Cloudflare Orange Cloud, `qbt-fw-internal.pindaroli.org` LAN-only); Homepage aggiornata in tutte e 4 le modalità.
- **Drain asincrono (`qb-fw-drain.timer` ogni 5 min)**: esegue `scripts/servarr/qb_fw_drain.py` (`/opt/qb-fw/drain.py`, `MemoryMax=512M`, `Nice=10`, `IOSchedulingClass=idle`, `TimeoutStartSec=3600`, segreti in `secrets-sops/qb-fw-drain.enc.yaml` → `/opt/qb-fw/drain.env`). Fast-exit locale su `127.0.0.1:8085` se coda completata vuota; `rsync -rltD --no-perms --chown=:k8s --partial --exclude='*.!qB'` (utente `olindo` nel gruppo TrueNAS `k8s` `id=111`/`gid=1000`, chiave SSH ristretta `from="10.10.20.10"`); import su `servarr-qbittorrent` con `stopped=true`, `useDownloadPath=false`, `contentLayout` esplicito, replica `filePrio` e `recheck()` esplicito; gate `state == "stoppedUP" and amount_left == 0`. Gli errori transitori non applicano `drain-failed` e riprendono il seeding su `qb-fw`; gli errori deterministici di integrità rimuovono solo il riferimento su TrueNAS (`deleteFiles=false`), taggano `drain-failed` su `qb-fw` e inviano alert Telegram.
- **Deduplica `[AutoRun]` & `normalizer-internal`**: `webhook-normalizer` espone `https://normalizer-internal.pindaroli.org` (chart `0.2.0`, `ipAllowList` LAN-only, usato da `scripts/servarr/trigger_normalization.sh`). In Gate 4 è stato verificato che `[AutoRun]` di `servarr-qbittorrent` (`10.244.5.46`) scatta già automaticamente sui torrent importati al 100%, quindi `TRIGGER_NORMALIZER` resta disabilitato di default (`false`) in `qb_fw_drain.py` per evitare esecuzioni duplicate.
- **Note API qBittorrent `5.3.1`**: `/api/v2/auth/login` restituisce `HTTP 204` + cookie `QBT_SID_<port>`; `/api/v2/torrents/add` restituisce JSON (`success_count`, `failure_count`); con `stopped=true` esegue solo `checkingResumeData` finché non viene invocato `recheck()`.
- **Piano Archiviato**: [[qb-fw-off-staging-drain]], [[qbt-declarative-config-bundle]].


## 5. Radarr, Video Ingestion & Normalizer (Pattern Metadati e Multi-Versione)
L'ingestion dei film, la sanificazione delle versioni multiple e la gestione dei file multimediali su `/media/movies/` segue rigorosamente il pattern [[movie-metadata-and-artwork-architecture]] e il workflow [[media-normalization-pipeline]]:
- **Radarr**: opera con il profilo metadati `Kodi (XBMC) / Emby` configurato con `movieMetadata: false` (nessun NFO generato) e `movieImages: true` (locandine `poster.jpg` e `fanart.jpg` salvate localmente).
- **FileBot Normalizer (`webhook-normalizer`)**: pod Kubernetes su `talos-truenas` (`-n arr`, `tier=eco`, immagine immutabile `ghcr.io/pindaroli/custom-normalizer:1.7.1`), auto-contenuto e governato dal workflow [[media-normalization-pipeline]]. Esegue FileBot AMC, auto-sanitizzazione multi-versione via `sanitize_movie_folder.py`, purge totale dei file `.nfo` e refresh automatico su Jellyfin.
- **Incidenti Correlati**: [[2026-09-13-jellyfin-duplicate-posters-and-nfo-metadata-conflict]].

## 6. Prowlarr & FlareSolverr H24 su `talos-fw` (Zero NFS)
Dal `2026-12-31` (`[[prowlarr-flaresolverr-h24-talos-fw]]`), `servarr-prowlarr` e `servarr-flaresolverr` girano in **Kubernetes (`-n arr`) su `talos-fw` (`tier=h24:NoSchedule`)** per restare pienamente operativi anche in modalità `OFF` (rack e TrueNAS spenti):
- **Prowlarr (`servarr-prowlarr`)**: immagine pinnata `ghcr.io/hotio/prowlarr:release-3.2.1.5871`, `initContainer: wait-for-db`, database PostgreSQL CNPG su `postgres-main-10` con due DB separati **`prowlarr`** (`MAINDB`, 15 indexer migrati da SQLite) e **`prowlarr_log`** (`LOGDB`, owner `prowlarr`), password via `valueFrom.secretKeyRef` (`servarr-db-secrets`), `persistence.mountMedia: false` (zero mount NFS), config statica (`config.xml`, `asp/`, `Definitions/`) su PVC locale `1Gi` **`servarr-prowlarr-h24`** (`local-sata-bulk`).
- **FlareSolverr (`servarr-flaresolverr`)**: immagine `ghcr.io/flaresolverr/flaresolverr:v3.5.2`, stateless, volume `emptyDir` (`medium: Memory`, `sizeLimit: 256Mi`) su `/dev/shm` per stabilità Chromium; raggiunto internamente via `http://servarr-flaresolverr.arr.svc.cluster.local:8191` (`indexerproxy` tag `1`: `FileMood` ID 4, `RuTracker.org` ID 13, `Il Corsaro Blu` ID 14).
- **Helm Chart**: `pindaroli-common` `1.1.0` introduce `persistence.mountMedia` (default `true`) e `persistence.claimName`; `servarr` `1.12.0`.
- **Cleanup & Backup DR (`2027-01-01`)**: vecchio PVC/PV NFS `servarr-prowlarr` / `pv-servarr-prowlarr-eco` eliminato in Fase 5 dopo ciclo fisico reale `FULL → ECO → OFF → FULL`. Backup DR off-node cifrato `age` salvato il `2026-12-31` in `backups/prowlarr-h24-dr-2026-12-31/config-and-asp.tar.gz.age` (gitignored, SHA-256 `414cf9b854a40013a461817635b0d88cb02ab60671af3d58511a496bd16f3ad1`, `config.xml` + `asp/key-*.xml` verificati).

## 7. Bitmagnet DHT Crawler & Torznab Indexer (`talos-truenas`, `tier=eco`)
Per superare la dipendenza dai tracker pubblici soggetti a blocchi DNS, sequestri di dominio, rate limiting e protezioni Cloudflare, lo stack multimediale integra un crawler DHT autonomo e indicizzatore Torznab locale:
- **Bitmagnet su Kubernetes (`-n arr`, `talos-truenas`)**: pod `bitmagnet` (`hostNetwork`, `3334/udp` DHT, `tier=eco:NoSchedule`) affiancato dal cluster CNPG dedicato **`postgres-bitmagnet`** (`17.12-standard-trixie`, zvol `stripe/k8s-bitmagnet-pg` `80G`).
- **Porte ed Endpoint**:
  - `3333`: WebUI e Torznab API (`http://bitmagnet:3333/torznab`, `https://bitmagnet-internal.pindaroli.org`, `https://bitmagnet.pindaroli.org` con OAuth2).
  - `3334`: Porta TCP/UDP per il crawling e l'interrogazione della rete BitTorrent DHT globale.
- **GraphQL API & SDL Schema**: Lo Schema Definition Language (SDL) completo di BitMagnet è persistito in `servarr/bitmagnet/schema.graphql`, unitamente ai sorgenti modulari `servarr/bitmagnet/schema/` e alle operazioni client in `servarr/bitmagnet/operations/`.
- **Integrazione Prowlarr**: indicizzatore Torznab custom (ID `15`, `http://bitmagnet:3333/torznab`). In modalità `OFF` entra in backoff automatico (warning atteso in `prowlarr_health` solo in `OFF`).
- **Arricchimento Metadati**: integrazione API TMDb con chiave cifrata via SOPS (`secrets-sops/tmdb-credentials.enc.yaml`).
- **Piano di Riferimento**: [[bitmagnet-truenas-docker-integration]], [[k8s-elastic-h24-part2-truenas-eco]].

## Relazioni
- Namespace: `arr`
- Dipendenze Database: `postgres-main` ([[Talos_Cluster]]).
- Storage: [[TrueNAS]] (`oliraid/arrdata/media/music`).
- Media Server: [[Jellyfin]] (LXC 2200 su PVE3 via `jellyfin-external-svc`).
- Pattern Metadati: [[movie-metadata-and-artwork-architecture]].
- Transcodifica: Inviata a [[Tdarr]].
- Strategia Classica: `classical-music-strategy` (dismesso).
- Orchestrazione Classica (Prefect): `prefect-beets-adaptation` (dismesso).
- Bonifica Modern: `beets-music-rescue-pipeline` (dismesso).
- Piani Correlati: [[bitmagnet-truenas-docker-integration]], [[flaresolverr-truenas-migration-and-declarative-sync]], [[arrstack-mcp-truenas-docker-migration]], [[servarr-truenas-permanent-migration]].
- Incidenti: [[2026-09-02-qbittorrent-5.2-auth-cookie-breaking-change]], [[2026-09-13-jellyfin-duplicate-posters-and-nfo-metadata-conflict]].


