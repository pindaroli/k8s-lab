# Contesto Specifico per Consulto: `docker-stacks-progressive-upgrade`

## 1. Scheda del Piano
- **Titolo**: Piano Operativo: Aggiornamento Progressivo degli Stack Docker (TrueNAS, MCP Fleet, OrbStack)
- **Percorso Piano**: `wiki/plans/docker-stacks-progressive-upgrade.md`
- **Stato**: `active` (`certified_for_ai: true`)
- **Stack / Tecnologie**: Docker Compose, Traefik (`v3.6.7` / `v3.7.16` → `v3.8.3`), OAuth2 Proxy, Jellyfin, qBittorrent, Prowlarr, FlareSolverr, Homepage, Scrutiny, Dozzle, Socket Proxy, Alpine, PostgreSQL (`bitmagnet-postgres`), Bitmagnet, Hermes Agent (`v0.22.5` → `v1.0.8`), `kubernetes-mcp-server`, `llama.cpp` (`bge-m3-embed`), Bifrost.
- **File Compose Coinvolti**:
  - `docker/truenas/docker-compose.yaml`
  - `docker/truenas/traefik/docker-compose.yaml`
  - `docker/mcp/docker-compose.yaml`
  - `docker/orbstack/docker-compose.yaml`

---

## 2. Nodi, IP e Rete Pertinenti (da `rete.json`)
| Nodo / Host | IP / Rete | Ruolo |
| :--- | :--- | :--- |
| **`truenas`** | `10.10.20.50/24` (VLAN 20, `enp1s0f1np1`), `10.10.50.50/24` (`enp1s0f0np0`, storage/S3) | Ospita stack Docker media/edge (`docker/truenas/` e `docker/truenas/traefik/`). WebGUI HTTPS `:8443` / HTTP `:8088`. Split attivo-attivo 20 Gbps. |
| **`mcp-host`** (VM 101 su `pve-fw`) | `10.10.20.10/24` | Ospita `mcp-fleet` (`docker/mcp/`): Traefik Umbrella Gateway `:8100`, MCP server, Dozzle Agent `:7007`, `bge-m3-embed`, Bifrost `:4000`. |
| **`olindo-macstudio`** | `10.10.20.100/24` (failover) | Ospita `orbstack-failover` (`docker/orbstack/`) in `lab_mode_off` (Traefik, Hermes failover, Dozzle, Homepage Mac). |
| **`pve-fw`** | Cluster Proxmox (quorum 3/5) | Ospita VM 100 OPNsense 26.7, VM 101 `mcp-host`, CT 102 `antigravity`. |

---

## 3. Storage ZFS & Mountpoint Pertinenti (da `storage.json`)
- **`/mnt/stripe/hermesAgent/HermesMain`** (`stripe/hermesAgent/HermesMain`): censito in `storage.json`; montato in `/opt/data` su `hermes-main` (`1000:1000`, `olindo:k8s`), sincronizzato via rsync 1:1 con `/Users/olindo/hermesAgent/HermesMain` su Mac Studio in `lab_mode_off`. **Nota critica**: i database SQLite di Hermes devono restare in `journal_mode=DELETE` per evitare corruzione su `virtiofs`.
- **`/mnt/stripe/qb_temp`**: censito in `storage.json`; area download incompleti qBittorrent.
- **`/mnt/stripe/truenas-docker/*`**: usato dai compose TrueNAS (`jellyfin`, `qbittorrent`, `prowlarr`, `homepage`, `dozzle`, `bitmagnet/postgres`, `scrutiny`, `oauth2-proxy`, `traefik`), **da verificare la struttura effettiva dei dataset ZFS in Onda 0** (non elencato come voce autonoma in `storage.json`).
- **Media condivisi**: `/mnt/oliraid/arrdata/media` (Jellyfin, qBittorrent, MinimServer, `webhook-normalizer`).

---

## 4. Vincoli Architetturali & Golden Rules (da `GEMINI.md`)
1. **External vs Internal Access**: tutti i servizi esposti via Cloudflare devono mantenere **OAuth2 abilitato** (unica eccezione: `jellyfin.pindaroli.org` in Direct DNS con rate-limit Traefik e GeoIP OPNsense). I servizi `-internal.pindaroli.org` restano LAN-only.
2. **Verifica Test-Driven obbligatoria**: ogni onda/modifica deve essere seguita da verifica reale (healthcheck, curl, log audit, test funzionali) prima di passare alla successiva.
3. **Gate su azioni distruttive / alto rischio**: prima di `zfs rollback`, rimozione/spostamento directory dati Postgres, reboot o modifiche edge/auth ad alto rischio serve conferma esplicita.
4. **Passwordless SSH**: tutti i comandi remoti usano solo `ssh -o BatchMode=yes`.
5. **Esclusione immagini interne**: le 13 immagini `ghcr.io/pindaroli/*` non vanno toccate in questo piano.

---

## 5. Aree di Attenzione & Quesiti Critici per il Consulto
1. **Hermes Agent `v0.22.5` → `v1.0.8` (Onda 4B)**: il container sovrascrive 4 file interni via bind-mount (`terminal_proxy.py`, `terminal-inject.js`, `99-hermes-terminal.sh`, `ttyd-run.sh`). Verificare se il piano copre adeguatamente il rischio di drift/crash all'avvio, lo schema SQLite e la simmetria di rollback tra TrueNAS e OrbStack (`lab_mode_off`).
2. **PostgreSQL `16-alpine` → `17-alpine` / `18-alpine` (Onda 4A)**: verificare ordine delle operazioni (`stop bitmagnet` → `pg_dumpall` → snapshot ZFS → move data dir → init v17/18 → restore → start `bitmagnet`), gestione permessi ZFS, e anomalia tag `bitmagnet:v0.10.1` vs GitHub `v0.10.0`.
3. **Traefik `v3.6.7` / `v3.7.16` → `v3.8.3` (Onda 3)**: valutare eventuali breaking changes nei label Docker, `DOCKER_API_VERSION=1.45` (su OrbStack), `dynamic.yaml`, `serversTransport.forwardingTimeouts`, middleware e ACME Cloudflare DNS-01.
4. **OAuth2 Proxy `v7.6.0` → `v7.15.6` (Onda 3)**: salto di 9 minor; verificare flag CLI deprecati/rimossi (es. `--cookie-samesite`, `--whitelist-domain`, `--pass-user-headers`, `--set-xauthrequest`).
5. **Socket Proxy `v0.4.1` → `v0.6.0` (Onda 1)**: verificare che le variabili d'ambiente `CONTAINERS=1`, `NETWORKS=1`, `EVENTS=1`, `INFO=1`, `POST=0` non cambino semantica/default rompendo Traefik o Dozzle.
6. **Dataset ZFS & Rollback**: verificare che il comando di snapshot ZFS (`stripe/truenas-docker`, `stripe/hermesAgent`) non assuma nomi errati e se serva `--recursive` (`-r`) o snapshot separati per eventuali dataset annidati (es. `stripe/hermesAgent/HermesMain` e `bitmagnet/postgres`).
7. **Dipendenze tra Onde**: verificare se aggiornare `socket-proxy` in Onda 1 prima di `traefik` in Onda 3 introduce rischi di incompatibilità temporanea o se conviene verificare la compatibilità incrociata prima.
