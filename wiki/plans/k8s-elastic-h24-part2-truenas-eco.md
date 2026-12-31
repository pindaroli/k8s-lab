---
title: "Piano Parte 2: Architettura Kubernetes Elastica H24 su TrueNAS — Bridge br20, Worker talos-truenas (tier=eco) e Cleanup Finale"
type: plan
status: archived
certified_for_ai: false
created_at: 2026-12-30
last_updated: 2026-12-31
completed_at: 2026-12-31
tags:
  - "#plan"
  - "#truenas"
  - "#talos"
  - "#opnsense"
  - "#storage"
  - "#network"
  - "#servarr"
---

# Piano Operativo Parte 2: Kubernetes Elastico H24 su `[[TrueNAS]]` — Worker `talos-truenas` (`tier=eco`) & Fase 5 Cleanup

> [!NOTE]
> **COMPLETATO E ARCHIVIATO (`2026-12-31`)**: tutte le Fasi 0–5 e il Gate 5 (SSoT/Wiki) sono stati eseguiti e verificati live (4 cicli reali `OFF → ECO → FULL → ECO` superati con `0` errori; `ScheduledBackup` CNPG giornaliero `02:30 UTC` aggiunto; `etcd` snapshot `etcd-post-part2-20261231-0811.db` salvato; Fase 5 eseguita saltando le 72h di soak su accettazione esplicita del rischio da parte dell'utente; shrink `VM 101` confermato escluso).

> [!IMPORTANT]
> **Continuità con Parte 1 (`[[k8s-elastic-h24-part1-pve-fw]]`, commit `1db3c8d`)**
> Questo piano estende l'architettura elastica H24 portando su `[[TrueNAS]]` (`10.10.20.50`, `48 GB ECC`, **zero swap**) un worker KVM dedicato **`talos-truenas`** (`tier=eco:NoSchedule`), migrando in Helm le app Docker `ECO` (`Prowlarr`, `FlareSolverr`, `qBittorrent`, `Bitmagnet` + `postgres-bitmagnet` dedicato, `MinimServer`, `Webhook-Normalizer`), aggiornando `ensure_storage_{on,off}.yml`, OPNsense, MetalLB, `arrstack-mcp` e Homepage, e infine eseguendo la **Fase 5 (Cleanup Definitivo)** solo dopo **3–5 giorni** di rodaggio reale `OFF`/`ECO`/`FULL`.

---

## 1. Decisioni Architetturali Approvate (post Red-Team Review `2026-12-30`)

1. **Pre-Flight P0 (`plugin-barman-cloud`) — COMPLETATO LIVE (`2026-12-30`)**:
   - L'immagine `ghcr.io/cloudnative-pg/postgresql:18.1-standard-trixie` (`pgvector`) non contiene `barman-cloud-wal-archive`. Il plugin ufficiale **`cnpg/plugin-barman-cloud` `0.7.1` (`v0.14.0`)** *(compatibile con CNPG `1.28.0`; `0.9.0`/`v0.16.0` richiede CNPG `>= 1.30`!)* pinnato su `talos-fw` + `ObjectStore` (`truenas-s3-store`, `s3://postgres-wal/`, `http://10.10.20.50:3900`, `retentionPolicy: "30d"`) e `helm-charts/postgres-cluster` `0.2.0` (`Cluster.spec.plugins` + `serverName: postgres-main`) hanno ripristinato `ContinuousArchiving: True` drenando i WAL arretrati (`archived_count: 32 → 68`, `failed_count` fermo a `451`).
2. **NO 4ª replica `postgres-main` su `talos-truenas` (Decisione `1=A`)**:
   - `postgres-main` resta a **3 istanze** (`postgres-main-10` Primary su `talos-fw`, standbys `-11`/`-12` su `talos-pve1`/`talos-pve2`) + backup/WAL continui S3 su TrueNAS `10.10.20.50:3900`.
   - Elimina alla radice il rischio di promozione accidentale verso TrueNAS (`failoverDelay: 0`), risparmia `110 GiB` di Zvol su `stripe` e ~`2 GiB` di RAM su `talos-truenas`.
3. **Worker KVM `talos-truenas` su TrueNAS (`tier=eco:NoSchedule`, Decisione `4`)**:
   - `Talos v1.13.5` / `K8s v1.36.2`, `4 vCPU`, **`12 GiB` RAM (`12288 MiB`)**, Zvol OS `35 GiB` su `stripe` (escluso da Task `#5` e `Replication #3`).
   - Budget RAM host (`47468 MiB` `MemTotal`, **zero swap**): `ZFS ARC 14 GiB` + `VM pbs 4 GiB` + `talos-truenas 12 GiB` + Docker host residuo (`jellyfin`, `scrutiny`, `homepage`, `traefik`, `vector`, `dozzle`, `cadvisor`, `node-exporter`, `socket-proxy`, `oauth2-proxy`, ~`1.2–2.5 GiB`) + kernel/ZFS/SMB/NFS/`s3d` (~`3–5 GiB`) → margine libero stimato **`~9–10 GiB`**.
   - Rete: singola NIC VirtIO su Linux Bridge **`br20`** (**NO `macvtap`**, per consentire comunicazione diretta guest ↔ host `10.10.20.50` per NFS e `s3d:3900`), IP statico **`10.10.20.144/24`**, gateway `10.10.20.1`, `MTU 1500`, `machine.kubelet.nodeIP.validSubnets: ["10.10.20.0/24"]` (niente piano `10.10.50.x` MTU 9000 verso `pve2`).
   - Label **`tier: eco`** + Taint **`tier=eco:NoSchedule`**: impedisce ai workload `FULL` (`radarr`, `bazarr`, `prefect`, `headlamp`, `sn-mid-server`, `tdarr`, ecc.) di atterrare su `talos-truenas`.
4. **`postgres-bitmagnet` dedicato su PostgreSQL 17 CNPG (Decisione `3=A`)**:
   - DB live attuale: **`31 GB`** non compressi (`torrent_files` `23 GB`, `torrent_contents` `5.5 GB`, `torrents` `1.2 GB`), `PostgreSQL 17.12` (Alpine musl), estensioni `btree_gin 1.3`, `pg_trgm 1.6`, `plpgsql 1.0`.
   - Migrazione su **`PG 17` CNPG** (`instances: 1`, Zvol NVMe dedicato `stripe/k8s-bitmagnet-pg` da `80 GiB`, `volblocksize=16k`, `compression=lz4`, **escluso** da Snapshot Task `#5` orario e `Replication Task #3` per azzerare i **35.3 GiB/settimana** di snapshot bloat rilevati su `stripe/bitmagnet-postgres`!). Upgrade a PG 18 rimandato dopo rodaggio.
   - `shared_buffers: "1536MB"`–`"2GB"` dimensionato per coesistere nei `12 GiB` di `talos-truenas`.
5. **Migrazione K8s completa delle app `ECO` — incluso `webhook-normalizer` (Decisione `2`)**:
   - Migrate su `talos-truenas` (Helm-First, namespace `arr` con SemVer bump obbligatorio in `pindaroli-arr-helm` e Project Chart in `k8s-lab/helm-charts/`):
     - **`prowlarr`**, **`flaresolverr`** (eliminando il volume anonimo legacy in `/mnt/.ix-apps/docker/volumes/337d9884.../_data`), **`qbittorrent`** (`LoadBalancer` dedicato **`10.10.20.60/32`** `externalTrafficPolicy: Local` su `talos-truenas`).
     - **`bitmagnet`** (`hostNetwork: true` o verifica deterministica source-port `3334/udp` per il state limiter pf su OPNsense; `IngressRoute` con OAuth2 esterno + interno).
     - **`minimserver`** (`hostNetwork: true` per multicast SSDP/DLNA `239.255.255.250:1900/udp` su `br20`, check `multicast_snooping=0`).
     - **`webhook-normalizer`** (`custom-normalizer:1.7.1`): verifica live su `/app/` ha confermato che **non accede al SQLite di Jellyfin** (usa solo `POST /Items/{id}/Refresh` via API REST HTTP!). Rimossi i 3 bind-mount morti `/var/lib/jellyfin/{metadata,data/data,root}`; unico mount NFS `/mnt/oliraid/arrdata/media` per `rename` atomici; licenze `filebot-license.psm`/`songkong-license.properties` e `JELLYFIN_TOKEN` (oggi hardcoded in chiaro in `/app/`) gestiti via Secret SOPS.
   - **Rimangono in Docker su TrueNAS**: `jellyfin` (iGPU `/dev/dri/renderD128`), `scrutiny` (`/dev`), `node-exporter`, `cadvisor`, `truenas-vector`, `truenas-traefik` (`:9180`, `dozzle`, `truenas`), `dozzle`, `homepage`, `oauth2-proxy`.
6. **Item P2 tracciati (Decisione `6`)**:
   - `MinimServer`: `trialExpiry = 1786997351000` (`17 ago 2026`, oggi in modalità **`starter`**) + **`6` crash dump JVM (`hs_err_pid*.log`)** in `/opt/minimserver/data/` (ultimo: `2026-12-30 18:33`) da diagnosticare in Fase 4.
   - `VM pbs` (`id=1`): server VNC TrueNAS su `0.0.0.0:5900` con password in chiaro in `midclt call vm.query` → restringere a `127.0.0.1` o disabilitare in Fase 5.
7. **Shrink NVMe `VM 101` ESCLUSO da Fase 5**:
   - `df -h /` = `26G/50G` (55%), Zvol thin `zfs-nvme/vm-101-disk-0` = `17.3G` usati reali su pool con `418G` liberi. Nessun risparmio fisico e rischio elevato offline → **`VM 101` resta a `50 GiB`**.

---

## 2. Mappa dei File & Componenti Coinvolti

| Area | File / Risorsa | Azione | Scopo |
| :--- | :--- | :---: | :--- |
| **CNPG Barman (P0)** | `postgres/plugin-barman-cloud-values.yaml`, `helm-charts/postgres-cluster/*`, `postgres/postgres-cluster-values.yaml` | **Modifica** | Installazione `cnpg/plugin-barman-cloud:0.7.1` (`v0.14.0`, compat. CNPG `1.28.0`) su `talos-fw`, `ObjectStore` S3 `10.10.20.50:3900`, `Cluster.spec.plugins`. |
| **TrueNAS Rete** | `br20`, `vlan10`, `VM pbs`, `s3d`, `POSTINIT` (`multicast_snooping=0`) | **Live via OOB** | Bridge `br20` (`enp1s0f1np1`, `10.10.20.50/24`), `vlan10` con parent `br20`, verifica `s3d:3900` e `VM pbs` (`10.10.10.100`). |
| **Talos IaC** | `talos-config/worker-truenas.yaml` | **Crea** | MachineConfig Worker `talos-truenas` (`10.10.20.144/24`, MTU `1500`, `validSubnets: ["10.10.20.0/24"]`, `tier=eco:NoSchedule`). |
| **TrueNAS Storage** | Zvol `stripe/talos-truenas-os` (`35G`), `stripe/k8s-bitmagnet-pg` (`80G`, `16k`), export NFS | **Crea / Modifica** | Esclusi da Task `#5` / `Replication #3`; aggiunta `10.10.20.144` negli export NFS (`media`, `qb_temp`, `k8s-arr`, ecc.). |
| **Power Orchestration** | `ansible/playbooks/infrastructure/{ensure_storage_on,ensure_storage_off}.yml`, `scripts/infrastructure/lab_mode_eco.sh` | **Modifica** | Drain/quiesce `talos-truenas` + `CHECKPOINT` DB + stop `VM pbs` prima dello shutdown TrueNAS; rimozione gate `.50:8080`; check `br20`. |
| **MetalLB & OPNsense** | `metallb/metallb-config-values.yaml`, regole `pf` / `rdr` OPNsense | **Modifica** | `workload-vip-pool` → `.58-.59`; nuovo `qbt-p2p-pool` (`.60/32`, `autoAssign: false`, `talos-truenas`); `rdr` `30661 → .60`; regola `3334/udp` `from 10.10.20.144 port = 3334` (rimosso duplicato `vtnet0`). |
| **Helm Apps `ECO`** | `pindaroli-arr-helm/charts/servarr/*` (SemVer bump, `-n arr`), `helm-charts/bitmagnet/*`, `helm-charts/webhook-normalizer/*`, `helm-charts/postgres-bitmagnet/*`, `traefik/all-arr-ingress-routes.yaml` | **Crea / Modifica** | Migrazione `prowlarr`, `flaresolverr`, `qbittorrent` (`trigger-job.sh` → K8s DNS), `minimserver`, `bitmagnet` (`IngressRoute` OAuth2), `webhook-normalizer` (SOPS licenze + token Jellyfin). Rimozione `jellyfin-external-k8s-service` duplicato ed `Endpoints` `.50` migrati. |
| **MCP / Homepage / Docker** | `docker/mcp/docker-compose.yaml` (`arrstack-mcp`), `homepage/lab_mode_eco/services.yaml`, `docker/truenas/docker-compose.yaml`, `docker/truenas/traefik/dynamic.yaml` | **Modifica** | URL `arrstack-mcp` verso `https://{prowlarr,qbittorrent,bitmagnet}-internal.pindaroli.org`; card Homepage `Bitmagnet`; pulizia router stale `truenas-traefik`. |
| **Secrets SOPS** | `secrets-sops/{bitmagnet-db,webhook-normalizer}.enc.yaml` | **Crea** | Credenziali `postgres-bitmagnet`, `TMDB_API_KEY`, licenze FileBot/SongKong e `JELLYFIN_TOKEN`. |
| **SSoT & Wiki** | `rete.json`, `storage.json`, `wiki/entities/{TrueNAS,Talos_Cluster,Servarr,Monitoring}.md`, `wiki/workflows/Power_Sequence.md` | **Modifica** | Aggiornamento post-esecuzione + `validate_network.py` + `build_wiki_context.py`. |

---

## 3. Fasi Operative & Gate di Test Bloccanti (`wiki/SCHEMA.md` §12)

> [!CAUTION]
> **Regola Bloccante**: nessun avanzamento alla fase successiva se il Gate corrente non è `PASS`. Nessuna rimozione irreversibile fino alla **Fase 5** (minimo 3–5 giorni di rodaggio reale).

### FASE 0 — Pre-Flight P0: Ripristino Archiviazione WAL `plugin-barman-cloud` *(COMPLETATA `2026-12-30`)*
- Installazione Helm `cnpg/plugin-barman-cloud` `0.7.1` (`v0.14.0`) in `cnpg-system` (pinnato su `talos-fw`, `postgres/plugin-barman-cloud-values.yaml`).
- Bump `helm-charts/postgres-cluster` (`0.1.0 → 0.2.0`), rimozione `spec.backup.barmanObjectStore`, aggiunta `ObjectStore` (`truenas-s3-store`, `s3://postgres-wal/`, `http://10.10.20.50:3900`, `retentionPolicy: "30d"`) e `spec.plugins: [barman-cloud.cloudnative-pg.io]` (`serverName: postgres-main`).
- Trigger di un backup base `Backup` (`method: plugin`) su S3.
- **Gate 0 (PASS/FAIL)**:
  - `Cluster/postgres-main` → `ContinuousArchiving: True` (`archived_count: 32 → 68`, `failed_count` fermo a `451`).
  - Backup base `postgres-main-20261230205247` (`method: plugin`) in stato **`completed`** su `http://10.10.20.50:3900` (~10s, `ERROR: <none>`).
  - Baseline `pg_wal` post-`CHECKPOINT`: `592 MB` (`40` file, coerente con `wal_keep_size: "512MB"`).
  - Annotazione baseline RAM `pve-fw` (`MemAvailable` live ~`6097 MiB`, `VM 104` RSS ~`11025 MiB`, `SwapUsed == 0`).
- **Rollback 0 (`RTO < 5 min`)**: `helm rollback postgres-main` (non risolve `barman-cloud` senza plugin, ma ripristina il servizio DB).

---

### FASE 1 — Linux Bridge `br20` su TrueNAS (`enp1s0f1np1` + `vlan10` per `VM pbs`)
> [!WARNING]
> **Anti-Lockout Obbligatorio**: eseguire **sempre** via OOB `enp7s0` (`192.168.100.50`, VLAN 99 isolata) con `interface.commit` (`rollback: true`, `checkin_timeout: 120`).

1. Stop pulito `VM pbs` (`id=1`, `midclt call vm.stop 1`).
2. In un'unica transazione middleware TrueNAS:
   - Rimozione alias `10.10.20.50/24` da `enp1s0f1np1`.
   - Creazione bridge `br20` (`bridge_members: [enp1s0f1np1]`, `aliases: [10.10.20.50/24]`, `mtu: 1500`).
   - Aggiornamento `vlan10`: `vlan_parent_interface: br20` (tag `10`, no IP su host). *(Se `macvtap` su `vlan10@br20` non inoltra correttamente su TrueNAS `27.0.1`, creare bridge `br10` sopra `vlan10` e riattaccare `VM pbs` a `br10`).*
3. Commit con `checkin_timeout: 120`; verifica default route `via 10.10.20.1 dev br20`, bind socket `s3d` su `10.10.20.50:3900` (restart servizio `s3` se perso durante il commit), avvio `VM pbs` (`10.10.10.100:8007`).
4. Configurazione `POSTINIT` per `echo 0 > /sys/class/net/br20/bridge/multicast_snooping` (se necessario per SSDP DLNA di `MinimServer`).
5. Aggiornamento check in `scripts/infrastructure/lab_mode_eco.sh` (`br20` UP + carrier `enp1s0f1np1`).
- **Gate 1 (PASS/FAIL)**:
  - `interface.checkin` eseguito solo dopo: SSH/WebUI `10.10.20.50`, `curl -fsS http://10.10.20.50:3900` (o check TCP/HTTP `s3d`), `https://10.10.10.100:8007` raggiungibile da `pve-fw`, `iperf3` > 9 Gbps tra `pve-fw` e `TrueNAS`, SMB/NFS attivi, `ethtool enp7s0` `Wake-on: g`.
- **Rollback 1 (`RTO < 2 min`)**: auto-rollback TrueNAS allo scadere dei `120s`, o `interface.rollback` manuale da OOB `192.168.100.50`.

---

### FASE 2 — Bootstrap Worker KVM `talos-truenas` (`tier=eco:NoSchedule`) & Power Orchestration
1. Creazione Zvol `stripe/talos-truenas-os` (`35 GiB`, **escluso** da Snapshot Task `#5` e `Replication #3`) e VM KVM TrueNAS:
   - `4 vCPU` (`HOST-MODEL`), **`12288 MiB` RAM** (`12 GiB`), UEFI OVMF, `autostart: true` (nota: verificare ordine avvio rispetto a `ensure_storage_on.yml`).
   - NIC VirtIO: `nic_attach: br20` (**NO `macvtap`**).
2. Generazione `talos-config/worker-truenas.yaml` (allineata alla `MachineConfig` live `Talos v1.13.5` / `K8s v1.36.2`):
   - `hostname: talos-truenas`, `eth0` (`ens3`/`enp*` verificato live): `10.10.20.144/24`, gw `10.10.20.1`, `MTU 1500`.
   - `machine.kubelet.nodeIP.validSubnets: ["10.10.20.0/24"]`.
   - `nodeLabels`: `tier: eco`; `nodeTaints`: `tier: eco:NoSchedule`.
3. Aggiornamento allowlist export NFS TrueNAS (aggiungere `10.10.20.144` a `oliraid/arrdata/media`, `stripe/qb_temp`, `stripe/k8s-arr`, `oliraid/jellyfin-trickplay`, ecc.).
4. Aggiunta toleration `tier=eco:NoSchedule` ai DaemonSet di sistema (`kube-flannel`, `kube-proxy`, `csi-nfs-node`, `metallb-speaker`, `vector-agent`, `prometheus-node-exporter` — quasi tutti hanno già `operator: Exists`, verificare live!).
5. **Aggiornamento `ensure_storage_off.yml` & `ensure_storage_on.yml`** (spezza loop `TrueNAS ↔ talos-truenas ↔ NFS/s3d`):
   - `ensure_storage_off.yml`:
     1. Hard-check: `postgres-main` Primary ≠ `talos-truenas`.
     2. `kubectl cordon talos-truenas` + `kubectl drain talos-truenas --ignore-daemonsets --delete-emptydir-data --timeout=120s`.
     3. `CHECKPOINT;` sui pod DB attivi su `talos-truenas` (`postgres-bitmagnet` dalla Fase 3).
     4. `talosctl shutdown --nodes 10.10.20.144 --endpoints 10.10.20.140 --wait=true` + polling `VM STOPPED` via `midclt`.
     5. Stop `VM pbs` (`midclt call vm.stop 1`).
     6. Solo a VM ferme: `sync` + `sudo -n shutdown -h now` su TrueNAS.
   - `ensure_storage_on.yml`:
     - Rimuovere gate `10.10.20.50:8080` (`qBittorrent`).
     - Verificare `br20` + `s3d:3900` + `VM pbs` `RUNNING` + avvio/attesa `talos-truenas` `Ready` (`10.10.20.144:50000`) + `kubectl uncordon talos-truenas`.
- **Gate 2 (PASS/FAIL)**:
  - `talos-truenas` `Ready`, `InternalIP == 10.10.20.144`, `taints: tier=eco:NoSchedule`.
  - Pod canary su `talos-truenas` raggiunge `10.10.20.50:3900` (`s3d`) e monta NFS `oliraid/arrdata/media` + `stripe/qb_temp` con UID/GID `1000:1000`.
  - Test reale ciclo **`ECO → OFF → ECO`**: zero kill forzato KVM, zero hang NFS in `dmesg`, `TrueNAS MemAvailable ≥ 8 GiB`, `pve-fw MemAvailable ≥ 4.5 GiB`.
- **Rollback 2 (`RTO < 3 min`)**: `kubectl drain` + `delete node talos-truenas`, stop VM su TrueNAS, revert git `ensure_storage_{on,off}.yml`.

---

### FASE 3 — Database Dedicato `postgres-bitmagnet` (CNPG PG 17, 31 GB)
1. Creazione Zvol NVMe dedicato `stripe/k8s-bitmagnet-pg` (`80 GiB`, `volblocksize=16k`, `compression=lz4`, **escluso** da Snapshot Task `#5` orario e `Replication Task #3`). Mappatura come disco dati `talos-truenas` (`/var/mnt/bitmagnet-pg`, `StorageClass` `local-bitmagnet-pg` con `nodeAffinity: talos-truenas`).
2. Creazione Secret SOPS `secrets-sops/bitmagnet-db.enc.yaml` e Project Chart `helm-charts/postgres-bitmagnet` (`PG 17`, `instances: 1`, toleration `tier=eco:NoSchedule`, `nodeSelector: talos-truenas`, `shared_buffers: "1536MB"`, estensioni `btree_gin`, `pg_trgm`, backup S3 opzionale o dump settimanale).
3. **Migrazione logica offline** (zero corruption / musl→glibc safe):
   - Stop container Docker `bitmagnet` (lascia `bitmagnet-postgres` attivo in sola lettura).
   - `pg_dump -Fc -j 4 -d bitmagnet` → `pg_restore -j 4 --no-owner -d bitmagnet` dentro `postgres-bitmagnet` (con `ANALYZE;` finale).
   - *Nota*: `stripe/bitmagnet-postgres` resta intatto come paracadute rollback fino a Fase 5.
- **Gate 3 (PASS/FAIL)**:
  - Estensioni `btree_gin` e `pg_trgm` attive; `SELECT count(*)` identico tra vecchio PG17 Docker e nuovo CNPG su `torrents`, `torrent_files`, `torrent_contents`, `content`, `queue_jobs`.
  - Ciclo controllato `OFF → ECO` con `ensure_storage_{off,on}.yml`: zero crash recovery nei log PG al riavvio.
  - Zero crescita anomala snapshot su `stripe/k8s-bitmagnet-pg`.
- **Rollback 3 (`RTO < 1 min`)**: riavvio container Docker `bitmagnet` + `bitmagnet-postgres` (dati originali intatti).

---

### FASE 4 — Migrazione Helm delle App `ECO`, MetalLB, OPNsense, `arrstack-mcp` & Homepage
1. **MetalLB (`metallb/metallb-config-values.yaml`)**:
   - Ridurre `workload-vip-pool` a `10.10.20.58-10.10.20.59`.
   - Aggiungere **`qbt-p2p-pool` (`10.10.20.60/32`, `autoAssign: false`)** con `L2Advertisement` su `ens18` (nome NIC effettivo `talos-truenas`) e `nodeSelectors: [talos-truenas]`.
2. **Release `servarr` (`pindaroli-arr-helm`, SemVer bump obbligatorio, `-n arr`)**:
   - Abilitare `prowlarr`, `flaresolverr` (senza il volume legacy `/mnt/.ix-apps/...`, `emptyDir` o path pulito in `k8s-arr`), `qbittorrent` (`LoadBalancer 10.10.20.60`, `externalTrafficPolicy: Local`, `trigger-job.sh` → `http://webhook-normalizer.arr.svc.cluster.local:9000/hooks/normalize`), `minimserver` (`hostNetwork: true`, verificare/eliminare causa dei 6 `hs_err_pid*.log` e controllare `autosymlink` senza `apk add` runtime).
   - Tutti con `nodeSelector: {tier: eco}` + `tolerations: [tier=eco:NoSchedule]` e `resources.requests/limits` espliciti.
   - Rimuovere `Endpoints` manuali `.50` da `external-services.yaml` e il Service duplicato `jellyfin-external-k8s-service`.
3. **Project Chart `helm-charts/bitmagnet` (`-n arr`)**:
   - Connesso a `postgres-bitmagnet-rw.cnpg-system.svc.cluster.local:5432` (segreti SOPS `TMDB_API_KEY` + DB password).
   - `dht_crawler` con **`hostNetwork: true`** su `talos-truenas` (preserva IP sorgente `10.10.20.144` e porta `3334/udp` per il state limiter pf su OPNsense).
   - `IngressRoute` `bitmagnet.pindaroli.org` (**OAuth2** obbligatorio) + `bitmagnet-internal.pindaroli.org` (LAN).
4. **Project Chart `helm-charts/webhook-normalizer` (`-n arr`)**:
   - Immagine `ghcr.io/pindaroli/custom-normalizer:1.7.1`, **rimossi i 3 mount morti `/var/lib/jellyfin/*`**, unico mount NFS `/mnt/oliraid/arrdata/media` (per `rename` atomici tra downloads e movies/classical/music).
   - Secret SOPS per `filebot-license.psm`, `songkong-license.properties`, `SMTP_*` e **`JELLYFIN_TOKEN`** (sovrascrive default hardcoded in `/app/`), `JELLYFIN_URL=http://10.10.20.50:8096`.
5. **OPNsense (`192.168.100.1`)**:
   - Aggiornare `rdr` (e NAT loopback) `30661` TCP/UDP da `10.10.20.50` → **`10.10.20.60`**.
   - Aggiornare regola `Bitmagnet` state limiter (`max 300, source-track global, max-src-states 300`) su `vtnet0_vlan20` da `10.10.20.50` → **`10.10.20.144`**, rimuovendo la regola **duplicata su `vtnet0`**.
6. **`arrstack-mcp` (`VM 101`), Homepage & Pulizia Docker TrueNAS**:
   - Aggiornare `/opt/mcp-fleet/docker-compose.yaml` (`arrstack-mcp`): `PROWLARR_URL=https://prowlarr-internal.pindaroli.org`, `QBT_URL=https://qbittorrent-internal.pindaroli.org`, `BITMAGNET_GRAPHQL_URL=https://bitmagnet-internal.pindaroli.org/graphql` (e `sync_bifrost_mcp_mode.py`: `arrstack` resta in gruppo `truenas`).
   - Aggiornare `homepage/lab_mode_eco/services.yaml` (card `Bitmagnet`) e `sync_homepage_mode.sh --mode eco`.
   - Rimuovere router failover stale da `docker/truenas/traefik/dynamic.yaml` (`home-external`, `jellyfin-external`, `qbittorrent-external`, `prowlarr-external`, `auth-external`).
   - Arresto conservativo (`docker compose stop`) dei 6 container migrati + `bitmagnet-postgres` + `minimserver-autosymlink` su TrueNAS (volumi preservati fino a Fase 5).
- **Gate 4 (PASS/FAIL — eseguito in `ECO` reale, `pve1`/`pve2` spenti)**:
  - `arrstack-mcp`: `prowlarr_health`, `qbt_list_torrents`, `bitmagnet_simple_search` tutti `OK` (`< 500 ms`).
  - `qBittorrent`: MAC ARP di `10.10.20.60` == `talos-truenas`; porta `30661` TCP/UDP raggiungibile da esterno.
  - `Bitmagnet`: contatore stati/pacchetti regola pf `3334` su OPNsense > `0` con `states <= 300` dopo 10 min di crawl; `OAuth2` attivo su `bitmagnet.pindaroli.org`.
  - `MinimServer`: discovery DLNA/SSDP visibile da client VLAN 20 dopo 15 min idle + riproduzione FLAC.
  - `webhook-normalizer`: test `POST /hooks/normalize` HTTP `200` + refresh Jellyfin `10.10.20.50:8096` ok.
  - Transizioni reali complete: `lab_mode_off.sh` → `lab_mode_eco.sh` → `lab_mode_full.sh` → `lab_mode_eco.sh` con `0` errori e `TrueNAS MemAvailable ≥ 8 GiB`.
- **Rollback 4 (`RTO < 3 min`)**: `docker compose start` delle app su TrueNAS, revert `rdr` OPNsense `30661 → .50`, riattivazione `external-services.yaml` + URL `.50` su `arrstack-mcp`.

---

### FASE 5 — Cleanup Definitivo (SOLO dopo 3–5 giorni di rodaggio reale `OFF`/`ECO`/`FULL`)

#### Criteri Oggettivi Go / No-Go
- Almeno **72–120 ore** consecutive di esercizio senza alert critici (`VictoriaMetrics`, `VictoriaLogs`, Telegram).
- Almeno **2 cicli completi** `OFF → ECO → FULL → ECO` superati senza interventi manuali.
- `ContinuousArchiving: True` ininterrotto su `postgres-main` + backup base S3/PBS/`etcd` recenti e verificati.
- `0` eventi OOM su `TrueNAS`, `pve-fw` e `talos-truenas`.

#### Perimetro Cleanup (Dry-Run + Listing + Conferma Esplicita Obbligatoria)
1. **Paracadute Parte 1**:
   - `VM 2301` (`talos-cp-03`, `pve2`), snapshot Proxmox `pre-worker` su `VM 1300`/`2300`.
   - `CT 103` (`monitoring`, `pve-fw`).
   - Dataset/PV NFS legacy `stripe/k8s-victorialogs` (`pvc-866bcdd9-58ca-4702-910e-36ece63efefe`).
   - File `config.db.bak`, `ragflow.db.bak`/`.prev`, `.env.bak-pre-pg` su `VM 101`; vecchi backup in `talos-config/backups/*`.
   - Regola `POST /insert/` residua su `vlogs-internal` (se non più necessaria).
2. **Residui Parte 2 & `stripe`**:
   - Dataset `stripe/bitmagnet-postgres` (ex DB 16G compressi / 51.2G con snapshot bloat).
   - File `/mnt/stripe/truenas-docker/bitmagnet/bitmagnet_v16_20261222-221509.dump` (`3.0G`).
   - Dataset orfano legacy `stripe/.ix-virt/virtual-machines/k8s-runner-1.block` (`18.3G`, `VOLSIZE 1.95T`).
   - Export NFS morto `id=13` (`/mnt/stripe/hermes-agent`).
   - Revisione snapshot orari `stripe/truenas-docker/jellyfin` (`20 GiB` bloat su 163 snapshot) e hardening VNC `VM pbs` (`bind: 127.0.0.1` o disabilitato).
   - Container/blocchi commentati delle app migrate in `docker/truenas/docker-compose.yaml`.
3. **ESCLUSIONE ESPLICITA**:
   - **NON eseguire shrink del disco NVMe di `VM 101` (`50G → 30G`)**: thin Zvol (`17.3G` reali, `26G/50G` ext4 usati, `418G` liberi su `zfs-nvme`).

#### Gate 5 & Consolidamento Finale SSoT
- Aggiornamento `rete.json`, `storage.json`, `wiki/entities/{TrueNAS,Talos_Cluster,Servarr,Monitoring,PVE_FW}.md`, `wiki/workflows/Power_Sequence.md`.
- Validazione obbligatoria:
  ```bash
  python3 scripts/network/validate_network.py && python3 scripts/wiki/build_wiki_context.py
  ```
- Archiviazione piano: `status: archived`, `certified_for_ai: false`.
