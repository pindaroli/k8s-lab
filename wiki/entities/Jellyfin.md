---
title: "Jellyfin Media Server"
last_updated: "2026-12-23"
confidence: "High"
tags:
  - "#jellyfin"
  - "#media"
  - "#gpu"
  - "#truenas"
  - "#docker"
provenance:
  - "docker/truenas/docker-compose.yaml"
  - "wiki/plans/servarr-truenas-permanent-migration.md"
  - "wiki/patterns/movie-metadata-and-artwork-architecture.md"
---

# Jellyfin Media Server

Jellyfin è la piattaforma di media streaming centrale dell'homelab. Gira in **Docker Compose su TrueNAS SCALE** (`10.10.20.50`, pool ZFS locale), dopo la migrazione permanente dello stack Servarr e la dismissione dell'host legacy `pve3` (LXC `2200` `jellyfin-srv`).

---

## 1. Collocazione & Configurazione Container

- **Host**: TrueNAS SCALE (`10.10.20.50`), definito in [`docker/truenas/docker-compose.yaml`](file:///Users/olindo/prj/k8s-lab/docker/truenas/docker-compose.yaml).
- **Immagine**: `lscr.io/linuxserver/jellyfin:12.4ubu2604-ls65` *(aggiornata il `2026-12-22`, [[docker-stacks-progressive-upgrade]]; rimosso `01-permissions.sh` legacy e il mount superfluo su `webhook-normalizer`)*.
- **Container**: `jellyfin` (rete Docker `media-net`, `PUID=1000`, `PGID=1000`, `TZ=Europe/Rome`, `security_opt: no-new-privileges:true`, `restart: unless-stopped`).
- **Porta Web & API**: `8096:8096/TCP`.
- **Healthcheck**: `curl -fsS http://127.0.0.1:8096/health` (`interval: 30s`, `timeout: 10s`, `retries: 3`, `start_period: 40s`).
- **Accelerazione Hardware**: passthrough `/dev/dri/renderD128:/dev/dri/renderD128`.

---

## 2. Architettura Storage Locale ZFS & Policy Metadati

Tutti i volumi applicativi risiedono localmente su TrueNAS (nessun hop NFS né `lxc.idmap`):

| Percorso Container | Mount Host TrueNAS | Pool ZFS | Descrizione |
| :--- | :--- | :--- | :--- |
| `/config` | `/mnt/stripe/truenas-docker/jellyfin` | `stripe` (NVMe) | Configurazione principale container LinuxServer |
| `/var/lib/jellyfin/data` | `/mnt/stripe/truenas-docker/jellyfin/data/data` | `stripe` (NVMe) | Database SQLite (`jellyfin.db`) e task |
| `/var/lib/jellyfin/metadata` | `/mnt/stripe/truenas-docker/jellyfin/metadata` | `stripe` (NVMe) | Immagini, artwork e metadati estratti |
| `/var/lib/jellyfin/root` | `/mnt/stripe/truenas-docker/jellyfin/root` | `stripe` (NVMe) | Root librerie / stato interno Jellyfin |
| `/custom-cont-init.d` | `/mnt/stripe/truenas-docker/jellyfin/custom-cont-init.d` (`ro`) | `stripe` (NVMe) | Script init custom all'avvio container |
| `/media`, `/mnt/media` | `/mnt/oliraid/arrdata/media` | `oliraid` (HDD) | Librerie multimediali (`movies`, `music`, ecc.) |

### Standard Operativo Metadati & Artwork (Pattern: [[movie-metadata-and-artwork-architecture]])
- **Metadata Savers (NFO)**: **DISABILITATO**. È vietata la presenza di file `.nfo` sul filesystem; Jellyfin memorizza i metadati unicamente nel database SQLite (`jellyfin.db`) interrogando TMDb online via ID cartella/file (previene i conflitti documentati in [[2026-09-13-jellyfin-duplicate-posters-and-nfo-metadata-conflict]]).
- **Artwork Locali**: Jellyfin legge prioritariamente le immagini locali (`folder.jpg`, `backdrop.jpg`, `logo.png`) depositate da Radarr o FileBot.
- **Save trickplay images next to media**: **DISABILITATO**. I file `.bif` non vanno salvati accanto ai media.

---

## 3. Accesso, Routing & Integrazione

- **Accesso Esterno (eccezione approvata in `GEMINI.md`)**: `https://jellyfin.pindaroli.org` in **Direct DNS** (senza Cloudflare Proxy / OAuth2), con autenticazione nativa Jellyfin, middleware `jellyfin-ratelimit` Traefik e filtro GeoIP/WAN su OPNsense.
- **Accesso Interno (LAN)**: `https://jellyfin-internal.pindaroli.org` / `http://10.10.20.50:8096`.
- **Integrazione Servarr**: Jellyfin condivide la rete Docker `media-net` con lo stack Servarr su TrueNAS (`qbittorrent`, `radarr`, ecc.) e monta lo stesso dataset `/mnt/oliraid/arrdata/media`.
- **Backup**: snapshot ZFS nativi su TrueNAS per `/mnt/stripe/truenas-docker/jellyfin` prima di ogni aggiornamento di immagine.

---

## 4. Riferimenti Storici
- Piano archiviato LXC `2200` (`pve3`, dismesso): [[jellyfin-srv-storage-migration]]
- Piano migrazione Servarr su TrueNAS Docker: [[servarr-truenas-permanent-migration]]
- Pattern metadati: [[movie-metadata-and-artwork-architecture]]
