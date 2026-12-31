---
title: "qBittorrent H24 su VM 101 (qb-fw) e Drain Automatico Fail-Safe verso TrueNAS"
type: plan
status: archived
certified_for_ai: false
completed: true
completed_at: 2026-12-31
created_at: 2026-12-31
last_updated: 2026-12-31
tags:
  - "#plan"
  - "#servarr"
  - "#qbittorrent"
  - "#storage"
  - "#pve-fw"
  - "#docker"
  - "#opnsense"
---

# Piano Operativo: `qb-fw` H24 su `VM 101` (`mcp-host`) e Drain Automatico Fail-Safe verso `[[TrueNAS]]`

## 1. Contesto, Obiettivo e Decisioni Architetturali Concordate

### 1.1 Problema & Obiettivo
In modalità `OFF`, il rack (`pve1`, `pve2`, `TrueNAS`, `talos-truenas`) è spento e rimane attivo solo il core H24 su `pve-fw` (`OPNsense`, `VM 101 mcp-host`, `talos-fw`). L'obiettivo è consentire download BitTorrent in modalità `OFF` tramite un'istanza leggera **`qb-fw`** e riallineare automaticamente i torrent completati sul qBittorrent principale **`servarr-qbittorrent`** (`talos-truenas`, `10.10.20.60:30661`) al passaggio in `ECO` o `FULL`, in modo che:
- al termine del travaso, su `qb-fw` **non resti alcuna traccia** (né torrent in WebUI né file su disco);
- su `TrueNAS` / `servarr-qbittorrent` il torrent sia **indistinguibile** da un download nato nativamente lì (stesso hash, categoria, tag, tracker/passkey, percorso `/media/downloads/<categoria>/...`, seeding attivo e ingestion/normalizzazione innescata per le sole categorie previste).

### 1.2 Decisioni Architetturali Concordate (Consolidate post Red-Team Review)
- **Host di esecuzione & Protezione Memoria**: **`VM 101` (`mcp-host`, `10.10.20.10`)** su `pve-fw` (4 vCPU, 6 GiB RAM con `~2,8 GiB` disponibili live, Docker già presente e monitorato H24 da `cadvisor`, `mcp-vector` e `dozzle-agent`).
  - *Alternative scartate*: pod Kubernetes su `talos-fw` (complessità non ripagata: `scsi4` + machineconfig + PV statico + chiave SSH in SOPS dentro un `CronJob` + MetalLB, oltre a mescolare I/O torrent sullo stesso nodo di `etcd` e `postgres-main` Primary).
  - *Controllo RAM e Page Cache*: container `qb-fw` limitato a **`mem_limit: 1024m`** con `MemoryWorkingSetLimit=384` in `qBittorrent.conf` (evitando l'`8192` del principale) e `DisableOSCache` (read/write); unit `systemd` `qb-fw-drain.service` confinata con **`MemoryMax=512M`**, `Nice=10`, `IOSchedulingClass=idle` e `TimeoutStartSec=3600` per impedire che la page cache di `rsync` spinga in swap `hermes-main`, `bifrost` e `mcp-fleet`.
- **Split Storage: Metadata su NVMe (`sync=standard`) + Payload `500 GiB` su SATA (`sync=disabled`)**:
  - **`/opt/qb-fw/config` su disco root NVMe (`/dev/sda1`, `local-zfs-nvme`)**: `21 GiB` liberi live, `sync=standard`, journaling `ext4` ordinato e incluso automaticamente nei backup `vzdump` di `VM 101`. Elimina il rischio di corruzione/troncamento a `0 byte` di `qBittorrent.conf` e `BT_backup/*.fastresume/*.torrent` in caso di crash o power-loss.
  - **`/srv/qb-fw/{incomplete,downloads}` su zvol `500 GiB` SATA (`zfs-sata`)**:
    - Su `pve-fw`, `zfs-sata` (Crucial MX500 2 TB) ha `1,61 TiB` liberi live (`29,2 GiB` allocati).
    - Creazione zvol thin-provisioned **`500 GiB`** con parametri equivalenti a `stripe/qb_temp` su TrueNAS (`volblocksize=16K`, `compression=lz4`, `sync=disabled`; `atime=off` per dataset):
      `zfs create -s -V 500G -b 16K -o compression=lz4 -o sync=disabled zfs-sata/vm-101-disk-1`.
    - Collegamento a `VM 101` come **`scsi2: local-zfs-sata:vm-101-disk-1,backup=0,discard=on,ssd=1`** (`backup=0` per escludere il payload dai `vzdump` di `VM 101`; cap rigido anti-saturazione di `zfs-sata`).
    - Filesystem guest `ext4` (`-m 0 -L qb-fw`), montato su `/srv/qb-fw` in `/etc/fstab` con **`defaults,noatime,commit=30,nofail 0 2`** (**`nofail` obbligatorio** per non bloccare mai il boot H24 di `VM 101`; niente `data=writeback`; niente `discard` online per evitare picchi `UNMAP` sincroni su `zfs-sata` condiviso con `VictoriaLogs`, lasciando il rilascio blocchi al `fstrim.timer` già attivo su `VM 101`).
- **Simmetria Totale dei Mountpoint e delle Categorie (KISS Zero-Translation)**:
  - Mount nel container `qb-fw`:
    - `/opt/qb-fw/config:/config`
    - `/srv/qb-fw/incomplete:/data/incomplete`
    - **`/srv/qb-fw/downloads:/media/downloads`**
  - In questo modo `Session\DefaultSavePath=/media/downloads`, `Session\TempPath=/data/incomplete`, tutte le **10 categorie reali** di `servarr-qbittorrent` (`autobrr-classical`, `books`, `lidarr`, `lidarr-classical`, `pirn`, `radarr`, `readarr`, `software`, `training`, `video-filebot` con `savePath: /media/downloads/<categoria>`) e i `content_path` restituiti dalle API sono **identici carattere per carattere** tra `qb-fw`, `servarr-qbittorrent` e `webhook-normalizer`.
- **Modello Unidirezionale & Always-On (zero hook nei `lab_mode_*.sh`)**:
  - `qb-fw` rimane **sempre acceso H24** in `OFF`, `ECO` e `FULL`.
  - La migrazione è **solo unidirezionale (`qb-fw` → `TrueNAS`)** e riguarda **solo torrent al 100%**.
  - Eventuali torrent ancora incompleti su `qb-fw` al passaggio in `ECO`/`FULL` **continuano a scaricare su `qb-fw`** e vengono travasati automaticamente non appena raggiungono il 100%.
  - Radarr, Lidarr, Prowlarr, Autobrr e `arrstack-mcp` continuano a parlare esclusivamente con `servarr-qbittorrent` su `talos-truenas`.
- **Sicurezza WebUI, Rete, DNS Split-Horizon & Endpoint**:
  - **WebUI hardened**: bind porte host ristretto a `10.10.20.10:8085:8085` e `127.0.0.1:8085:8085`; **`WebUI\AuthSubnetWhitelistEnabled=false`** (login qBittorrent obbligatorio anche in LAN/interno e **nessun accesso non autenticato** dai container Docker su bridge `172.16.0.0/12` di `VM 101`); `CSRFProtection=false`, `HostHeaderValidation=false`.
  - **Porta P2P dedicata `30662` TCP/UDP**: esposta su `10.10.20.10:30662` con **`Network\PortForwardingEnabled=false`** e **`WebUI\UseUPnP=false`** in `qBittorrent.conf`; regola DNAT statica WAN `30662` TCP/UDP → `10.10.20.10:30662` su OPNsense gestita dichiarativamente via Ansible (`ansible/playbooks/opnsense/opnsense_portforward.yml`, riallineando anche il target `10.10.20.60` della `30661`).
  - **Esposizione HTTPS via Traefik H24 (`10.10.20.56`, Helm-first)**: dichiarata in `extraObjects` di `traefik/traefik-values.yaml` (`Service` + `discovery.k8s.io/v1 EndpointSlice` verso `10.10.20.10:8085` + `IngressRoute` con `tls.secretName: pindaroli-wildcard-tls`):
    - **`qbt-fw.pindaroli.org`**: match `Host(...) && (HeaderRegexp('CF-Ray', '.*') || ClientIP('10.0.0.0/8') || ClientIP('192.168.0.0/16'))` protetto da middleware `oauth2-auth` (poi login nativo qBittorrent).
    - **`qbt-fw-internal.pindaroli.org`** (e short host `qbt-fw`): accesso LAN diretto verso login nativo qBittorrent.
  - **DNS Interno (Unbound) & Esterno (Cloudflare) via Ansible SSoT**:
    - Aggiunta del **solo** alias `"qbt-fw"` a `traefik-lb.aliases` in `rete.json` (`validate_rete_dns.py` genera automaticamente `qbt-fw-internal` → `10.10.20.56`, evitando record duplicati) + sync via `ansible/playbooks/opnsense/opnsense_sync_dns.yml`.
    - Aggiunta di `qbt-fw` a `public_proxied_services` in `ansible/playbooks/cloudflare/cloudflare_sync.yml` (CNAME Orange Cloud, indispensabile perché su Cloudflare non esiste wildcard `*.pindaroli.org`).
  - **Endpoint Interno `webhook-normalizer`**: aggiunta `IngressRoute` LAN-only **`normalizer-internal.pindaroli.org`** (con middleware `ipAllowList` `10.10.20.0/24, 10.10.10.0/24`, zero esposizione Cloudflare, alias `"normalizer-internal"` su `traefik-lb` in `rete.json`) in `helm-charts/webhook-normalizer/templates/all.yaml` (bump SemVer `0.1.0` → `0.2.0`).
  - **Homepage (tutte e 4 le modalità)**: tile `qBittorrent FW` aggiunta in `homepage/external/services.yaml` (`https://qbt-fw.pindaroli.org`) e `homepage/lab_mode_{off,eco,full}/services.yaml` (`https://qbt-fw-internal.pindaroli.org`).
- **Permessi TrueNAS (`olindo:k8s`) & Segreti SOPS**:
  - Aggiunta persistente dell'utente `olindo` (`uid=1000`, gruppo primario `olindo` `gid=3000`) al gruppo ausiliario **`k8s` (`id=111`, `gid=1000`)** nel DB di TrueNAS tramite `midclt call group.update 111 '{"users": [<id_olindo>]}'` (aggirando il bug `i32` di `truenas-master-mcp` su TrueNAS 27.0.1).
  - Trasferimento dati con `rsync -rltD --no-perms --chown=:k8s --partial --exclude='*.!qB'` per preservare ownership `olindo:k8s` (`1000:1000`) rispettando `acltype=nfsv4` (`auto-inherit`) su `oliraid/arrdata` senza errori `EPERM`/`chmod`.
  - Credenziali API (`qb-fw`, `servarr-qbittorrent`), token Telegram e chiave SSH `id_ed25519_qbfw_truenas` storicizzati cifrati in **`secrets-sops/qb-fw-drain.enc.yaml`** e proiettati in `/opt/qb-fw/drain.env` (`chmod 600`); chiave pubblica autorizzata su TrueNAS con restrizioni `from="10.10.20.10",no-agent-forwarding,no-port-forwarding,no-pty,no-X11-forwarding`.
- **Protocollo di Drain Asincrono Fail-Safe**:
  - Eseguito da `systemd` timer ogni **5 minuti** su `VM 101` con lock `flock` anti-sovrapposizione.
  - **Pre-check Fast-Exit Locale (`< 20ms`)**: autentica e interroga *prima* `http://127.0.0.1:8085/api/v2/torrents/info?filter=completed` in locale (`QBT_SID_8085`). Se non ci sono torrent completati (esclusi quelli con tag `drain-failed`), esce immediatamente (`exit 0`) senza generare alcun traffico verso `10.10.20.50` o Traefik in modalità `OFF`. Solo se c'è almeno un candidato verifica raggiungibilità SSH di `10.10.20.50` e HTTPS di `https://qbittorrent-internal.pindaroli.org/api/v2/app/version`.
  - Per ogni torrent candidato al 100%:
    1. **Controllo idempotenza completo**: legge `hash`, `category`, `tags`, `content_path`, `root_path`, `save_path` da `qb-fw`. Se `hash` esiste già su `servarr-qbittorrent`:
       - se `amount_left == 0` ed è già attivo (`uploading`/`stalledUP`/`queuedUP`/`forcedUP`) → passa direttamente alla pulizia su `qb-fw`;
       - se `state == "stoppedUP"` e `amount_left == 0` (ciclo precedente interrotto prima di `start`) → esegue `start`, eventuale trigger normalizer e pulizia su `qb-fw`;
       - se `state` è `checking*` → attende il completamento del check;
       - se `state == "stoppedDL"` (`amount_left > 0`) → rimuove il solo riferimento torrent (`deleteFiles=false`) e ripete il trasferimento.
    2. **Stop su `qb-fw`** (anti-double-announce): ferma il torrent (`/api/v2/torrents/stop`) e attende stato `stoppedUP`.
    3. **Export metadata & layout**: scarica `.torrent` esatto via `/api/v2/torrents/export?hash=<hash>`, legge priorità file via `/api/v2/torrents/files?hash=<hash>` e determina `contentLayout` (`Subfolder` se `root_path` presente, altrimenti `NoSubfolder`) per preservare struttura single-file vs multi-file.
    4. **Trasferimento dati 10G (top-level relativo)**: calcola `rel_top = Path(content_path).relative_to(save_path).parts[0]` su `/srv/qb-fw/downloads/...` (includendo sottocartelle single-file `Subfolder` ed eventuali file nascosti `.<hash>.parts` di confine per pack con file a `priority=0`, escludendo `*.!qB`) ed esegue `rsync -rltD --no-perms --chown=:k8s --partial --exclude='*.!qB'` verso `olindo@10.10.20.50:/mnt/oliraid/arrdata/media/downloads/<categoria>/` (o `.../media/downloads/` se `category == ""`).
    5. **Import bloccato + `filePrio` + Recheck su TrueNAS**: chiama `/api/v2/torrents/add` su `servarr-qbittorrent` con **`stopped=true`** (impossibile riscaricare), `skip_checking=false`, `contentLayout` rilevato, `tags`, e `category` + `autoTMM=true` (oppure `autoTMM=false` + `savepath=/media/downloads` se `category == ""`); attende disponibilità di `/api/v2/torrents/files`, applica `filePrio` (`priority=0`) sugli eventuali file deselezionati e attende la fine di `checking*`.
    6. **Gate bloccante (`state == "stoppedUP" and amount_left == 0`) & Gestione Errori**:
       - **PASS (`state == "stoppedUP" and amount_left == 0`)**: chiama `/api/v2/torrents/start` (`seeding` attivo su TrueNAS); **esclusivamente** per `category in {"video-filebot", "lidarr-classical", "autobrr-classical"}` (**escluso `lidarr`**) invoca `https://normalizer-internal.pindaroli.org/hooks/normalize` con `path=/media/downloads/<categoria>/<rel_top>` (solo se verificato in Gate 4 che `[AutoRun]` di qBittorrent non scatti su torrent importati già completi); esegue `/api/v2/torrents/delete` su `qb-fw` con **`deleteFiles=true`**; invia notifica Telegram di successo.
       - **ERRORE TRANSITORIO / RACK IN SPEGNIMENTO (`Timeout`, `ConnectionError`, HTTP `502/503/504`, `rsync` exit `10/12/30/255`)**: **non** applica `drain-failed`; riavvia il seeding (`/api/v2/torrents/start`) su `qb-fw` e ritenta automaticamente al successivo ciclo con TrueNAS attivo.
       - **FAIL DETERMINISTICO DI INTEGRITÀ (API online, check concluso con `amount_left > 0` / `stoppedDL`)**: **non avvia mai il download**; rimuove *solo* il riferimento torrent (`deleteFiles=false`) da `servarr-qbittorrent`; applica tag `drain-failed` su `qb-fw` lasciando torrent e dati intatti; invia alert Telegram.

## 2. Mappa dei File da Creare o Modificare

### File Nuovi
- `docker/qb-fw/docker-compose.yaml` — Stack Docker `qb-fw` (`lscr.io/linuxserver/qbittorrent:5.3.1_v2.1.3-ls495`, `mem_limit: 1024m`, bind WebUI `10.10.20.10:8085:8085` + `127.0.0.1:8085:8085`, P2P `30662` TCP/UDP, mount `/opt/qb-fw/config:/config`, `/srv/qb-fw/incomplete:/data/incomplete`, `/srv/qb-fw/downloads:/media/downloads`).
- `scripts/servarr/qb_fw_drain.py` — Worker Python idempotente fail-safe (`flock`, fast-exit locale, API qBittorrent v5.3.1 con cookie `QBT_SID_*`, `rsync` top-level relativo, distinzione errori transitori vs integrità, trigger `normalizer-internal`, Telegram).
- `docker/qb-fw/systemd/qb-fw-drain.service` & `docker/qb-fw/systemd/qb-fw-drain.timer` — Unit `systemd` (`OnUnitActiveSec=5min`, `MemoryMax=512M`, `Nice=10`, `IOSchedulingClass=idle`, `TimeoutStartSec=3600`).
- `secrets-sops/qb-fw-drain.enc.yaml` — Segreto cifrato SOPS+Age per credenziali `qb-fw`, `servarr-qbittorrent`, Telegram e chiave SSH `id_ed25519_qbfw_truenas`.

### File / Sistemi Esistenti da Modificare
- **Proxmox `pve-fw` (`192.168.100.2`)**: zvol `zfs-sata/vm-101-disk-1` (`500G`, `16K`, `lz4`, `sync=disabled`) + attach `scsi2` su `VM 101`.
- **`VM 101` (`mcp-host`, `10.10.20.10`)**: `/etc/fstab` (`/srv/qb-fw` con `nofail`), `/opt/qb-fw/{config,drain.py,drain.env}`, `/srv/qb-fw/{incomplete,downloads}`, unit `systemd` `/etc/systemd/system/qb-fw-drain.{service,timer}`, chiave SSH `~/.ssh/id_ed25519_qbfw_truenas`.
- **`TrueNAS` (`10.10.20.50`)**: aggiunta utente `olindo` al gruppo `k8s` (`id=111`, `gid=1000`) via `midclt call group.update 111` e autorizzazione chiave SSH ristretta (`from="10.10.20.10",no-agent-forwarding,no-port-forwarding,no-pty,no-X11-forwarding`).
- **`traefik/traefik-values.yaml`**: aggiunta in `extraObjects` di `Service` + `EndpointSlice` (`10.10.20.10:8085`) + `IngressRoute` per `qbt-fw.pindaroli.org` (con `oauth2-auth`) e `qbt-fw-internal.pindaroli.org`.
- **`helm-charts/webhook-normalizer/Chart.yaml` & `templates/all.yaml` (+ `values.yaml`)**: bump versione `0.1.0` → `0.2.0` e aggiunta `IngressRoute` LAN-only `normalizer-internal.pindaroli.org` + riallineamento URL in `scripts/servarr/trigger_normalization.sh`.
- **`rete.json`**, **`ansible/playbooks/opnsense/opnsense_portforward.yml`**, **`ansible/playbooks/cloudflare/cloudflare_sync.yml`**: alias `"qbt-fw"` e `"normalizer-internal"` su `traefik-lb`, DNAT `30662 → 10.10.20.10` (e riallineamento `30661 → 10.10.20.60`), CNAME Cloudflare `qbt-fw`.
- **`homepage/external/services.yaml`**, **`homepage/lab_mode_{off,eco,full}/services.yaml`**: aggiunta tile `qBittorrent FW`.
- **`storage.json`** & **`wiki/entities/Servarr.md`**: consolidamento SSoT storage e documentazione architetturale.

## 3. Fasi Operative con Gate di Test Bloccanti

> [!IMPORTANT]
> Non avanzare alla fase successiva se il Gate precedente fallisce.

### Fase 1 — Zvol `500 GiB` su `pve-fw`, Split `/opt/qb-fw/config` (NVMe) + `/srv/qb-fw` (SATA) su `VM 101`
1. Creazione zvol su `pve-fw`:
   `zfs create -s -V 500G -b 16K -o compression=lz4 -o sync=disabled zfs-sata/vm-101-disk-1`
2. Collegamento hotplug a `VM 101`:
   `qm set 101 --scsi2 local-zfs-sata:vm-101-disk-1,backup=0,discard=on,ssd=1`
3. Su `VM 101`:
   - verifica device (`/dev/sdc` / `by-id`), `mkfs.ext4 -m 0 -L qb-fw /dev/sdc`;
   - aggiunta in `/etc/fstab`: `UUID=<uuid> /srv/qb-fw ext4 defaults,noatime,commit=30,nofail 0 2`;
   - `findmnt --verify`, `mount -a`, creazione `/srv/qb-fw/{incomplete,downloads}` e `/opt/qb-fw/config` con `chown -R 1000:1000 /srv/qb-fw /opt/qb-fw`.
- **Gate 1 (Bloccante)**:
  - `zfs get volblocksize,compression,sync zfs-sata/vm-101-disk-1` restituisce `16K`, `lz4`, `disabled`.
  - `qm config 101 | grep scsi2` mostra `backup=0,discard=on,ssd=1,size=500G`.
  - `findmnt --verify` restituisce `0 errori/warning`, `mount | grep /srv/qb-fw` conferma `noatime,commit=30` (e presenza di `nofail` in `/etc/fstab`), `df -h /srv/qb-fw` mostra `~492G` liberi, e `df /opt/qb-fw/config` conferma residenza su `/dev/sda1` (NVMe).

### Fase 2 — Container Docker `qb-fw` Hardened & Allineamento 10 Categorie
1. Scrittura `docker/qb-fw/docker-compose.yaml` e deploy in `/opt/qb-fw/` su `VM 101` (`lscr.io/linuxserver/qbittorrent:5.3.1_v2.1.3-ls495`, `mem_limit: 1024m`, `PUID=1000`, `PGID=1000`, `TZ=Europe/Rome`, `WEBUI_PORT=8085`, bind `10.10.20.10:8085:8085` + `127.0.0.1:8085:8085`, P2P `30662:30662/tcp` e `30662:30662/udp`, mount simmetrici `/config`, `/data/incomplete`, `/media/downloads`).
2. Impostazione password amministrativa (salvata in `secrets-sops/qb-fw-drain.enc.yaml`) e configurazione `qBittorrent.conf`:
   - `MemoryWorkingSetLimit=384`, `Session\DiskIOType=Posix`, `Session\DiskIOReadMode=DisableOSCache`, `Session\DiskIOWriteMode=DisableOSCache`, `Session\MaxActiveCheckingTorrents=1`, `Session\BTProtocol=Both`, `Session\Port=30662`;
   - `Session\DefaultSavePath=/media/downloads`, `Session\TempPath=/data/incomplete`, `Session\TempPathEnabled=true`, `Session\DisableAutoTMMByDefault=false`, `Session\TorrentContentLayout=Subfolder`, `Session\AddExtensionToIncompleteFiles=true`;
   - `Network\PortForwardingEnabled=false`, `WebUI\UseUPnP=false`, **`WebUI\AuthSubnetWhitelistEnabled=false`**, `WebUI\CSRFProtection=false`, `WebUI\HostHeaderValidation=false`.
3. Sincronizzazione via API delle **10 categorie reali** di `servarr-qbittorrent` (`autobrr-classical`, `books`, `lidarr`, `lidarr-classical`, `pirn`, `radarr`, `readarr`, `software`, `training`, `video-filebot` → `/media/downloads/<categoria>`).
- **Gate 2 (Bloccante)**:
  - `docker ps` mostra `qb-fw` `Up` con limite `1GiB` in `docker stats --no-stream`.
  - Richiesta **non autenticata** a `http://127.0.0.1:8085/api/v2/app/preferences` (e da un container Docker sulla rete `mcp-network` verso `http://10.10.20.10:8085/api/v2/app/preferences`) restituisce **`403 Forbidden`**; richiesta autenticata (`QBT_SID_8085`) restituisce `200 OK` e versione `v5.3.1`.
  - Diff JSON di `/api/v2/torrents/categories` tra `qb-fw` e `servarr-qbittorrent`: **0 differenze** (tutte e 10 le chiavi e tutti i `savePath` `/media/downloads/<cat>` identici).

### Fase 3 — Rete Dichiarativa (OPNsense DNAT `30662`, Unbound, Cloudflare), Traefik H24, `normalizer-internal` & Homepage
1. **SSoT Rete & DNS**:
   - Aggiunta di `"qbt-fw"` e `"normalizer-internal"` in `traefik-lb.aliases` dentro `rete.json` (senza aggiungere `"qbt-fw-internal"` esplicito, generato automaticamente da `validate_rete_dns.py`).
   - Aggiunta di `qbt-fw` a `public_proxied_services` in `ansible/playbooks/cloudflare/cloudflare_sync.yml`.
   - Aggiornamento `ansible/playbooks/opnsense/opnsense_portforward.yml` per gestire entrambe le regole DNAT WAN (`30661 → 10.10.20.60` e `30662 → 10.10.20.10`).
   - Esecuzione di `validate_network.py`, `opnsense_sync_dns.yml`, `cloudflare_sync.yml` e `opnsense_portforward.yml`.
2. **Traefik H24 (Helm)**: aggiornamento `traefik/traefik-values.yaml` (`extraObjects`: `Service` + `EndpointSlice` + `IngressRoute` per `qbt-fw.pindaroli.org` con `oauth2-auth` e `qbt-fw-internal.pindaroli.org`) e `helm upgrade traefik ... -n traefik`.
3. **Webhook Normalizer (Helm)**: bump `helm-charts/webhook-normalizer/Chart.yaml` a `0.2.0`, aggiunta `IngressRoute` LAN-only `normalizer-internal.pindaroli.org` e `helm upgrade webhook-normalizer ... -n arr`; aggiornamento `scripts/servarr/trigger_normalization.sh`.
4. **Homepage (4 modalità)**: aggiunta tile `qBittorrent FW` in `homepage/external/services.yaml` e `homepage/lab_mode_{off,eco,full}/services.yaml` con rollout ConfigMap/Kustomize.
- **Gate 3 (Bloccante)**:
  - `dig @192.168.2.254 qbt-fw.pindaroli.org +short` e `qbt-fw-internal.pindaroli.org +short` e `normalizer-internal.pindaroli.org +short` → `10.10.20.56`.
  - `dig @1.1.1.1 qbt-fw.pindaroli.org +short` → IP Cloudflare Edge (non vuoto) e `dig @1.1.1.1 normalizer-internal.pindaroli.org +short` → vuoto (`NXDOMAIN`).
  - `curl -k -I https://qbt-fw-internal.pindaroli.org` → `200 OK` (pagina login qBittorrent); `curl -k -I https://qbt-fw.pindaroli.org` → `302` / `401` OAuth2 Proxy.
  - Da `VM 101`: `curl -fsS -X POST https://normalizer-internal.pindaroli.org/hooks/normalize -d "path=/tmp/noop&category=pirn"` → `HTTP 200` (`Category 'pirn' ignored`).
  - Verifica regola DNAT `30662` TCP/UDP attiva su OPNsense (senza regressioni su `30661`).

### Fase 4 — Gruppo `k8s` TrueNAS, Chiave SSH, Segreti SOPS, `qb_fw_drain.py` & Matrice Test E2E
1. **TrueNAS (`10.10.20.50`)**:
   - Aggiunta utente `olindo` al gruppo `k8s` (`id=111`, `gid=1000`) via `midclt call group.update 111` e verifica `id olindo` (`groups=...,1000(k8s)`).
   - Generazione chiave ed25519 dedicata (`~/.ssh/id_ed25519_qbfw_truenas`), cifratura di tutte le credenziali in `secrets-sops/qb-fw-drain.enc.yaml`, proiezione in `/opt/qb-fw/drain.env` (`chmod 600`) e autorizzazione su `olindo@10.10.20.50` con `from="10.10.20.10",no-agent-forwarding,no-port-forwarding,no-pty,no-X11-forwarding`.
2. **Deploy Worker & Systemd**: installazione `scripts/servarr/qb_fw_drain.py` → `/opt/qb-fw/drain.py` e attivazione `qb-fw-drain.{service,timer}`.
3. **Dry-run a coda vuota**: verifica `exit 0` in `< 100ms` senza connessioni verso `10.10.20.50`.
- **Gate 4 (Matrice Test E2E Reale & Negativa Bloccante)**:
  - **Test Positivo A (Single-file con `Subfolder` + categoria `video-filebot` o file test)**: verifica che la sottocartella venga preservata su `/mnt/oliraid/arrdata/media/downloads/<cat>/`, ownership `olindo:k8s` (`1000:1000`), `state == "stoppedUP"` e `amount_left == 0` al recheck, avvio seeding su `servarr-qbittorrent`, **nessuna doppia invocazione** concorrente di `webhook-normalizer` (verifica log pod `webhook-normalizer`), rimozione completa da `qb-fw` e notifica Telegram.
  - **Test Positivo B (Multi-file con 1 file deselezionato `priority=0`)**: verifica replica `filePrio` su `servarr-qbittorrent`, `amount_left == 0` sui soli file selezionati, seeding attivo senza riscaricare il file escluso, pulizia su `qb-fw`.
  - **Test Positivo C (Torrent manuale senza categoria `category == ""`)**: verifica trasferimento in `/mnt/oliraid/arrdata/media/downloads/` e import con `autoTMM=false` + `savepath=/media/downloads`.
  - **Test Negativo D (Errore Transitorio / TrueNAS irraggiungibile simulato)**: con endpoint TrueNAS override temporaneo non raggiungibile, verifica che **non** venga applicato `drain-failed` e che il torrent su `qb-fw` resti/torni in seeding attivo.
  - **Test Negativo E (Mismatch integrità simulato `amount_left > 0`)**: verifica che il torrent **non** venga mai avviato su `servarr-qbittorrent`, che venga rimosso solo il riferimento (`deleteFiles=false`), che su `qb-fw` venga applicato il tag `drain-failed` con dati intatti e che arrivi l'alert Telegram.

### Fase 5 — Consolidamento SSoT Finale & Validazione Globale
1. Aggiornare `storage.json` (`zfs-sata/vm-101-disk-1` `500G` in `pve_fw_local.pools.zfs-sata`), completare i dettagli di servizio su `mcp-host` in `rete.json` e aggiornare `wiki/entities/Servarr.md` (documentando `qb-fw` e riallineando le sezioni Docker/K8s).
2. Eseguire `python3 scripts/network/validate_network.py && python3 scripts/wiki/build_wiki_context.py` e `python3 scripts/monitoring/sync_alertmanager_silences.py --mode full --dry-run`.
- **Gate 5 (Bloccante)**:
  - `validate_network.py`, `validate_rete_dns.py`, `build_wiki_context.py` e `sync_alertmanager_silences.py --dry-run` escono tutti con codice `0` e zero warning anomali.

## 4. Piano di Rollback Dettagliato
In caso di errore bloccante o decisione di dismissione:
1. Disabilitare e fermare timer e servizio su `VM 101`: `sudo systemctl disable --now qb-fw-drain.timer qb-fw-drain.service`.
2. Verificare che non ci siano torrent non drenati in `/srv/qb-fw/downloads` (eventualmente trasferirli manualmente su TrueNAS).
3. Fermare lo stack Docker su `VM 101`: `cd /opt/qb-fw && docker compose down` e rimuovere `/opt/qb-fw/drain.env` e la chiave SSH dedicata da `olindo@10.10.20.50:~/.ssh/authorized_keys`.
4. Ripristinare `traefik/traefik-values.yaml`, `helm-charts/webhook-normalizer`, `homepage/{external,lab_mode_off,lab_mode_eco,lab_mode_full}/services.yaml`, `rete.json`, `cloudflare_sync.yml` e `opnsense_portforward.yml` (rimuovendo regola `30662`, CNAME `qbt-fw` da Cloudflare e host override Unbound via `opnsense_sync_dns.yml`).
5. Smontare `/srv/qb-fw`, rimuovere la riga da `/etc/fstab` (`findmnt --verify`), staccare `scsi2` da `VM 101` (`qm set 101 --delete scsi2`).
6. *(Solo previa conferma esplicita utente)* Distruggere lo zvol su `pve-fw`: `zfs destroy zfs-sata/vm-101-disk-1`.
- **Impatto collaterale**: nullo su `talos-fw`, `talos-truenas`, `servarr-qbittorrent` e `TrueNAS`.

## 5. Follow-Up Post-Esecuzione (Fuori Scope di Questo Piano)
- **Bonifica automazione residua `lidarr` in `webhook-normalizer`** *(censita in `todo.md`)*: a valle del completamento e stabilizzazione di questo piano, rimuovere la regola morta/inutilizzata `lidarr: /app/normalize.sh -> /media/music` da `/app/categories.yaml` e dal fallback di `webhook_server.py` nell'immagine/chart `webhook-normalizer` (`custom-normalizer`), lasciando la categoria `lidarr` gestita esclusivamente dal *Completed Download Handling* nativo di Lidarr.
