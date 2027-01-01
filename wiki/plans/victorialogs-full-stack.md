---
title: "Piano: VictoriaLogs Full-Stack Observability (K8s + Hub & Spoke Vector H24 + MCP)"
type: plan
status: archived
certified_for_ai: false
superseded_by: "[[k8s-elastic-h24-part1-pve-fw]]"
created_at: "2026-12-29"
last_updated: "2027-01-01"
tags:
  - "#plan"
  - "#monitoring"
  - "#victorialogs"
  - "#vector"
  - "#grafana"
  - "#mcp"
  - "#pve-fw"
  - "#opnsense"
---

# Piano: VictoriaLogs Full-Stack Observability (K8s + Hub & Spoke Vector H24 + MCP)

## 1. Contesto, Obiettivi e Decisioni Concordate (`/grill-me` + Red-Team Review)

> [!TIP]
> **Stato Esecuzione (2026-12-29)**: **Fase 1 Architetturale completata end-to-end (Fasi Operative `0` → `6` PASS)** — `vlogs-0` (`1/1 Running`, PVC `25Gi` su `10.10.50.50:/mnt/stripe/k8s-victorialogs`), `vector-agent` (`3/3 Running`, checkpoint `/var/lib/vector`), Grafana plugin/datasource/4 dashboard, `vector.service` Hub su `CT 103` (`1 GB` disk buffer, Blackout Test PASS), spoke `truenas-vector` (RAM buffer) + Remote Syslog nativo, `mcp-vector` (`socket-proxy:2375`, `disk` buffer `256 MiB` minimo supportato da Vector `0.64.0`), OPNsense syslog RFC5424 (`filterlog` VRL 3-tier), `rsyslog` UDP su `pve-fw`/`pve1`/`pve2`, `mcp-victorialogs-k8s` (`v1.12.0`, Bifrost `full`, escluso da `telegram-ro` e `LXC 102`), e card `VictoriaLogs` su Homepage `FULL`. La §5 (*Fase 2 post-32 GB*) resta opt-in con `enable_local_victorialogs: false`.

L'osservabilità del homelab copre oggi le metriche H24 via VictoriaMetrics (`vmsingle-vm` su K8s + `vmsingle`/`vmagent`/`vmauth` H24 su `CT 103` in `[[PVE_FW]]`), ma non dispone di un sistema centralizzato di raccolta e ricerca log.

### Specifiche Vincolanti Concordate
1. **Architettura Two-Phase (Dual-Write Ready)**:
   - **Fase 1 (immediata, con `pve-fw` a 16 GB RAM e vincolo `CT 102` `stopped`)**:
     - **Backend principale VictoriaLogs (`victoria-logs-single`) su Kubernetes (`Talos`, namespace `monitoring`)**, gestito **Helm-First** (`vm/victoria-logs-single`, `fullnameOverride: "vlogs"`, Service `http://vlogs.monitoring.svc.cluster.local:9428`).
     - **Log shipper unico: Vector (`timberio/vector`)** con topologia **Hub & Spoke via `CT 103`** (`10.10.20.12` VLAN 20 / `10.10.10.32` VLAN 10):
       - **`TrueNAS` (`10.10.20.50`, 48 GB ECC)**: Vector Docker (in `docker/truenas/traefik/docker-compose.yaml`) raccoglie **solo** i log dei container Docker con **`buffer.type: memory`** (`max_events: 50000`, ~32–64 MB RAM, **zero scritture su `stripe/truenas-docker`** per evitare snapshot bloat su Task `#5` e replica oraria su `oliraid/backup-stripe`) e li inoltra via TCP `:6000` (protocollo `vector` v2) a `CT 103`. I log host/kernel/ZFS (`zed`, `middlewared`, `systemd`) usano il **Remote Syslog nativo di TrueNAS** (`system.general` → `10.10.20.12:5514` UDP RFC5424).
       - **`VM 101 mcp-host` (`10.10.20.10`, 5 GB)**: Vector Docker unprivileged (`user: "1000:1000"`, `read_only: true`, `VECTOR_THREADS=1`, `mem_limit: 96m`) legge i log container tramite **`DOCKER_HOST=tcp://socket-proxy:2375`** sulla rete interna `mcp-socket-proxy` (**zero mount diretto** di `/var/run/docker.sock`, con `LOGS=1` su `socket-proxy`), buffer disco locale `128 MB` e inoltro TCP `:6000` a `CT 103`. Contestualmente `mcp-traefik` viene portato da `--log.level=DEBUG` a `INFO` per evitare auto-amplificazione dei log.
       - **`OPNsense` (`10.10.20.1`)** e gli host **`Proxmox VE` (`pve-fw`, `pve1`, `pve2` via VLAN 10 `net1` `10.10.10.32`)** inviano syslog **UDP `:5514`** (RFC5424 / `rsyslog` non bloccante, zero rischio hang su `/dev/log` dell'hypervisor al boot o riavvio di `CT 103`) verso `CT 103`.
       - **`CT 103`** esegue il parsing/filtering VRL, mantiene il **disk buffer centrale (`1 GB` su NVMe `local-zfs-nvme`, `when_full: drop_newest`)** durante `ECO`/`OFF` e, appena K8s torna in `FULL`, esegue il **flush controllato** (`rate_limit_num: 50/s`, `batch.max_bytes: 1048576`) verso `https://vlogs-internal.pindaroli.org/insert/jsonline` (Traefik VIP `10.10.20.56`, `ClientIP(10.10.20.12/32)`) preservando i timestamp originali tramite header `VL-Time-Field: timestamp`, `VL-Msg-Field: message`, `VL-Stream-Fields: source,host,service`.
     - **Kubernetes Talos**: `Vector` DaemonSet (Helm `vector/vector`, `role: Agent`) legge `/var/log/pods:ro` e `/var/log/containers:ro` sui 3 nodi Talos (disabilitando i mount default `/var/lib/docker` assenti su Talos `containerd`), persiste i checkpoint offset in `hostPath: /var/lib/vector` (`DirectoryOrCreate`) per evitare duplicazioni ai restart, normalizza i campi (`source="k8s"`, `namespace`, `pod`, `container`, `node`) e scrive con header `VL-*` + gzip su `http://vlogs.monitoring.svc.cluster.local:9428/insert/jsonline`.
   - **Fase 2 (post-upgrade `pve-fw` a 32 GB RAM — opt-in / disattivata di default)**:
     - Attivazione di un secondo `victoria-logs-single` **locale su `CT 103`** (`127.0.0.1:9428`, retention `14d`, hard cap `-retention.maxDiskSpaceUsageBytes=4GiB`, dietro `vmauth` con Bearer Token RO su `/select/logsql/.*`) + attivazione del **secondo sink** nel Vector di `CT 103` (dual-write in un solo punto, zero modifiche agli spoke).
     - Attivazione di una seconda istanza MCP RO `victorialogs-h24` su `VM 101 mcp-host` interrogabile H24 in `FULL`/`ECO`/`OFF`.
2. **Perimetro Sorgenti & Policy Filtro Firewall OPNsense ("Zero-Blind-Spot" + Anti-Flood)**:
   - **Kubernetes Talos**: tutti i pod/container di tutti i namespace (`arr`, `traefik`, `monitoring`, `cnpg-system`, `ragflow-system`, `tdarr`, `velero`, `oauth2-proxy`, `prefect`, ecc.).
   - **Docker H24**: tutti i container su **TrueNAS** (`10.10.20.50`) e **`VM 101 mcp-host`** (`10.10.20.10`).
   - **OPNsense (`10.10.20.1`)**: syslog remoto UDP RFC5424 (`filterlog` con parsing VRL strutturato, Unbound DNS, WireGuard, system) con **filtro VRL a 3 livelli su `CT 103`** prima del buffer:
     1. **100% Keep**: tutto il traffico interno/inter-VLAN/VPN (`opt1`, `opt2`, `opt3`, `opt4`, `lan`, `wg0`), tutti gli eventi `out`, DNS Unbound, WireGuard e sistema.
     2. **Drop immediato rumore L2/link-local non azionabile**: broadcast/multicast (`224.0.0.0/4`, `255.255.255.255`, `ff00::/8`, `fe80::/10`, IGMP, NetBIOS `:137/:138`, DHCPv6 ISP `:546/:547`).
     3. **Keep con `throttle` anti-flood**: sui `block` inbound WAN (`vtnet1`), cap di `60 eventi/minuto` per singolo `src_ip` esterno (visibilità completa su scan e blocchi GeoIP sulle porte esposte `443`, `51820`, `30661`, ma immunità totale da saturazione buffer in `ECO`/`OFF`).
   - **Host Proxmox VE (`pve-fw`, `pve1`, `pve2`) & TrueNAS host**: journald / syslog sistema e ZFS.
3. **Storage ZFS, Piano Storage 10G (`10.10.50.0/24`) & Retention**:
   - **TrueNAS NVMe (`pool stripe`)**: nuovo dataset ZFS top-level **`stripe/k8s-victorialogs`** (`recordsize=128K`, `atime=off`, `compression=lz4`, `refquota=25G`), **escluso by-design** dagli Snapshot Task per-dataset (`#3`, `#5`, `#6`, `#7`, `#8`) e da Replication Task `#3` su `oliraid/backup-stripe`. Permessi `777`, owner `olindo:k8s`, export NFS `/mnt/stripe/k8s-victorialogs` con `maproot_user="root"`, `maproot_group="wheel"` autorizzato sulla **rete storage dedicata K8s `10.10.50.0/24` (`vmbr50` MTU 9000, server `10.10.50.50`)** + `10.10.20.141/142/143`, `10.10.20.100`, `10.10.10.0/24`.
   - **VictoriaLogs K8s**: PVC `25Gi` (via `StorageClass` `csi-nfs-victorialogs` su `10.10.50.50` dichiarata in Helm `extraObjects`), `retentionPeriod: 30d` + hard cap `-retention.maxDiskSpaceUsageBytes=20GiB` (lasciando `5 GiB` di margine per background merge/compaction senza `ENOSPC`).
4. **Fruizione, Routing L7 Read-Only, Bifrost & Homepage**:
   - **Grafana (`Talos`, `monitoring`)**: plugin ufficiale `victoriametrics-logs-datasource` in `monitoring/vm-stack-values.yaml`, datasource provisionato via ConfigMap (`grafana_datasource: "1"`) verso `http://vlogs.monitoring.svc.cluster.local:9428`, dashboard dedicate (`K8s Logs`, `Docker H24 Logs`, `OPNsense Firewall & DNS`, `Proxmox & TrueNAS Host`).
   - **Web UI nativa (`vmui`) & API Read-Only (`vlogs-internal.pindaroli.org`)**: esposta LAN/VPN-only via Traefik K8s (`10.10.20.56`, `externalTrafficPolicy: Local`, no OAuth2, no Cloudflare) con separazione L7 per path:
     - `POST /insert/*`: consentito **solo** a `ClientIP(10.10.20.12/32)` (`CT 103`).
     - `GET|POST|HEAD` su `/select/logsql/*`, `/select/vmui*` e `/health`: consentito a `ClientIP(10.10.20.0/24, 10.10.90.0/24)` (necessario `POST` form-urlencoded sia per le XHR di `vmui` da browser LAN/WireGuard sia per le query di `mcp-victorialogs`).
     - `/internal/*`, `/admin/*`, `/flags`, `/metrics`: non esposti (`404`).
   - **Homepage (`homepage/lab_mode_full`)**: aggiunta card `VictoriaLogs` (`https://vlogs-internal.pindaroli.org/select/vmui/`) in Fase 6 secondo lo standard `[[Homepage]]`.
   - **Server MCP ufficiale `mcp-victorialogs` (Read-Only)**: container hardened su **`VM 101 mcp-host`** (`docker/mcp/docker-compose.yaml`, dietro `mcp-traefik :8100/vl-k8s/mcp`), registrato sia in `~/.gemini/config/mcp_config.json` sia nel catalogo client di **Bifrost (`:4000`, gruppo `full`)** per il profilo `default` LAN di Hermes Agent — **tassativamente escluso** dal profilo autonomo ristretto `telegram-ro` (`GEMINI.md` §3) e dall'header `x-bf-mcp-include-clients` di `LXC 102` (`docker/mcp/dynamic.yaml`).

---

## 2. Architettura Target

```text
                        ┌─────────────────────────────────────────┐
                        │        FASCIA H24 (FULL/ECO/OFF)        │
                        └─────────────────────────────────────────┘
[TrueNAS 10.10.20.50: Docker -> Vector (RAM buf ~64M)] ────────────┐ (TCP :6000)
[TrueNAS 10.10.20.50: Host/ZFS Remote Syslog nativo] ──────────────┤ (UDP :5514)
[mcp-host 10.10.20.10: socket-proxy -> Vector (disk buf 128M)] ────┼──► [CT 103 monitoring (pve-fw)]
[OPNsense 10.10.20.1: syslog RFC5424 -> UDP :5514] ────────────────┤     ├─ Vector Aggregator (VRL + Anti-Flood + Disk Buffer 1 GB, drop_newest)
[PVE VLAN 10: pve-fw/pve1/pve2 rsyslog -> net1 10.10.10.32:5514] ──┘     │    ├─► Sink #1 (Fase 1): HTTPS POST https://vlogs-internal.pindaroli.org/insert/jsonline (headers VL-*)
                                                                         │    └─► Sink #2 (Fase 2, post-32GB): http://127.0.0.1:9428/insert/jsonline
                                                                         └─ [Fase 2] victoria-logs-single locale (14d, 4GiB cap) + vmauth RO (:8427 /select/logsql/*)
                                                                                                    │
                                                                                                    ▼ (HTTPS LAN-only, VIP 10.10.20.56)
                        ┌─────────────────────────────────────────┐
                        │      CLUSTER K8S TALOS (FULL ONLY)      │
                        └─────────────────────────────────────────┘
[Talos CP 01/02/03: Vector DaemonSet (/var/log/pods + /var/lib/vector)]
        │ (HTTP + gzip + headers VL-*)
        ▼
[VictoriaLogs Single "vlogs" (monitoring, PVC 25Gi NFS 10.10.50.50:/mnt/stripe/k8s-victorialogs, cap 20GiB)]
        ▲                                                   ▲
        │ (cluster DNS vlogs:9428)                          │ (GET/POST /select/*, ClientIP 10.10.20.0/24, 10.10.90.0/24)
[Grafana + vmui + Homepage FULL]                   [mcp-victorialogs su VM 101 -> Antigravity + Bifrost gruppo "full"]
```

### Bilancio Risorse, Tuning RAM & Vincoli Operativi
| Host | Stato Live Rilevato | Componente Aggiunto / Tuning | Impatto Netto RAM | Storage Fisico Usato |
| :--- | :--- | :--- | :--- | :--- |
| **TrueNAS** (`10.10.20.50`, **48 GB ECC**) | `25.6 GiB` `MemAvailable` | Vector Docker (`mem_limit: 192m`, RAM buffer) + Remote Syslog nativo + dataset `stripe/k8s-victorialogs` | +40–80 MB | `stripe` NVMe (`refquota=25G`, cap VL `20GiB`; **0 scritture** su `stripe/truenas-docker`) |
| **`VM 101 mcp-host`** (`10.10.20.10`, **5 GB**) | `4.58 / 5.00 GiB` usati (`91.7%`) | Riduzione `mem_limit` `vm-k8s-mcp` e `vm-h24-mcp` (`384m` → `128m`) + Vector (`VECTOR_THREADS=1`, `mem_limit: 96m`) + `mcp-victorialogs` (`mem_limit: 128m`) | +50–90 MB reali (cap cgroup ridotto di -288 MB) | `pve-fw` `local-zfs-nvme` (`128 MB` buffer Vector) |
| **`CT 103` (`pve-fw`, 16 GB attuali)** | Host `pve-fw` `80.7%`; `CT 103` usa `169 / 1024 MB` | Fase 1: Vector aggregatore (`VECTOR_THREADS=1`, `MemoryMax=256M`). **Vincolo**: `CT 102` (`4 GB`) deve restare `stopped` fino all'upgrade a 32 GB.<br>Fase 2 (post-32 GB): + `victoria-logs` (`MemoryMax=384M`, CT a 2 GB) | Fase 1: +60–100 MB<br>Fase 2: +200–300 MB | `pve-fw` `local-zfs-nvme` (`454 GB` liberi; `1 GB` buffer Fase 1, +`4 GiB` Fase 2) |
| **Talos K8s (`monitoring`)** | `cp-01` `22.4 GiB`, `cp-02` `27.3 GiB`, `cp-03` `2.01 GiB` liberi | `victoria-logs-single` (`limit: 1Gi`, su worker `cp-01`/`cp-02`) + `vector` DaemonSet (3 nodi, `req: 64Mi`, `limit: 200Mi`/nodo a tutela di `cp-03`) | ~350–550 MB cluster | TrueNAS `10.10.50.50:/mnt/stripe/k8s-victorialogs` (`vmbr50` MTU 9000) |

---

## 3. Mappa dei File e delle Risorse Coinvolte

- **TrueNAS (MCP `truenas-master-mcp` / SSH `olindo@10.10.20.50` / `storage.json`)**:
  - Dataset ZFS top-level: `stripe/k8s-victorialogs` (`recordsize=128K`, `atime=off`, `compression=lz4`, `refquota=25G`, fuori da tutti gli Snapshot/Replication Task).
  - Export NFS: `/mnt/stripe/k8s-victorialogs` (`maproot_user="root"`, `maproot_group="wheel"`, reti `10.10.50.0/24`, `10.10.20.141`, `10.10.20.142`, `10.10.20.143`, `10.10.20.100`, `10.10.10.0/24`).
  - Remote Syslog nativo TrueNAS (`system.general`): target `10.10.20.12:5514` (UDP, RFC5424).
  - Stack Docker GitOps: aggiornamento `docker/truenas/traefik/docker-compose.yaml` + file `docker/truenas/traefik/vector.yaml` (deployato in `/mnt/stripe/truenas-docker/traefik/`).
- **OPNsense (MCP `opnsense` / `rete.json`)**:
  - Host override Unbound: `vlogs-internal.pindaroli.org` → `10.10.20.56` (Traefik VIP).
  - Syslog remoto OPNsense (`syslog_manage` `settingsAddDestination` + `serviceReconfigure`): `10.10.20.12:5514` (UDP, RFC5424).
- **Kubernetes (`monitoring`, Helm-First — zero Loose YAML)**:
  - Nuovo `monitoring/victoria-logs-values.yaml` (chart `vm/victoria-logs-single`, `fullnameOverride: "vlogs"`, PVC `25Gi` su `StorageClass` `csi-nfs-victorialogs` con `server: 10.10.50.50`, `retentionPeriod: 30d`, `-retention.maxDiskSpaceUsageBytes=20GiB`, `extraObjects` con `StorageClass` e `IngressRoute` `vlogs-internal.pindaroli.org`).
  - Nuovo `monitoring/vector-k8s-values.yaml` (chart `vector/vector`, `role: Agent`, tolerations `control-plane` + `CriticalAddonsOnly`, mount `/var/log/pods:ro` + `/var/log/containers:ro` + `hostPath: /var/lib/vector`, disabilitazione `/var/lib/docker`, VRL + header `VL-*` verso `http://vlogs.monitoring.svc.cluster.local:9428/insert/jsonline`).
  - Aggiornamento `monitoring/vm-stack-values.yaml`:
    - `grafana.plugins: ["victoriametrics-logs-datasource"]`
    - `extraObjects`: `ConfigMap` datasource VictoriaLogs (`grafana_datasource: "1"`, URL `http://vlogs.monitoring.svc.cluster.local:9428`) + `ConfigMap` dashboard iniziali (`K8s Logs`, `Docker H24 Logs`, `OPNsense Firewall & DNS`, `Host Syslog`).
- **Proxmox (`pve-fw`, `pve1`, `pve2`) & Ansible (Unico Playbook SSoT)**:
  - Estensione di **`ansible/playbooks/infrastructure/pve_fw_monitoring_ct103.yml`** (nessun secondo playbook concorrente su `103.fw` o `vmauth.yml`), con tag `logs` e variabili `enable_vector_hub: true`, `enable_local_victorialogs: false`:
    - Installazione binario `vector` pinnato su `CT 103` (`/etc/vector/vector.yaml`, disk buffer `/var/lib/vector` `1 GB` `when_full: drop_newest`, `VECTOR_THREADS=1`, `MemoryMax=256M`).
    - Aggiornamento idempotente `/etc/pve/firewall/103.fw`:
      - `IN`: `10.10.20.50/32` e `10.10.20.10/32` → `6000/tcp` (Vector v2); `10.10.20.1/32`, `10.10.20.50/32` e `10.10.10.{11,21,31}/32` → `5514/udp` (syslog).
      - `OUT`: già presente `10.10.20.56:443/tcp` (con supporto al toggle esistente `block_k8s_remote_write` per il Blackout Test).
  - Nuovo/esteso task Ansible per `/etc/rsyslog.d/99-victorialogs.conf` su `pve-fw`, `pve1`, `pve2` (inoltro UDP `@10.10.10.32:5514` su VLAN 10 L2 diretto).
- **`VM 101 mcp-host` (`docker/mcp/` & Bifrost)**:
  - `docker/mcp/docker-compose.yaml` + `docker/mcp/vector.yaml`:
    - `socket-proxy`: esplicitare `LOGS=1`; `traefik`: `--log.level=INFO`; `vm-k8s-mcp` e `vm-h24-mcp`: `mem_limit: 128m`.
    - Servizio `vector` (`user: "1000:1000"`, `read_only: true`, `DOCKER_HOST=tcp://socket-proxy:2375`, rete `mcp-socket-proxy` + `mcp-network`, buffer `128 MB`, `mem_limit: 96m`).
    - Servizio `victorialogs-k8s` (`ghcr.io/victoriametrics/mcp-victorialogs` pinnato per tag+digest, `user: "1000:1000"`, `read_only: true`, `cap_drop: [ALL]`, `no-new-privileges:true`, `tmpfs: [/tmp]`, `mem_limit: 128m`, `MCP_SERVER_MODE=http`, `MCP_LISTEN_ADDR=0.0.0.0:8080`, `MCP_DISABLE_LOCALHOST_PROTECTION=true`, `VL_INSTANCE_ENTRYPOINT=https://vlogs-internal.pindaroli.org`, router Traefik `:8100/vl-k8s`).
  - Registrazione client MCP in `~/.gemini/config/mcp_config.json` (`victorialogs-k8s` → `http://mcp.pindaroli.org:8100/vl-k8s/mcp`) e in **Bifrost (`:4000`, gruppo `full`)** — mantenendo **invariati ed esclusi** `telegram-ro` e `docker/mcp/dynamic.yaml` (`LXC 102`).
- **Homepage, Wiki & SSoT**:
  - `homepage/lab_mode_full/` (card `VictoriaLogs` via skill `homepage-manager`), `storage.json`, `rete.json`, `wiki/entities/Monitoring.md`, `wiki/entities/PVE_FW.md`, `wiki/entities/MCP_Platform.md`, `wiki/entities/TrueNAS.md`.

---

## 4. Fasi Operative & Gate di Test Bloccanti

### Fase 0 — Pre-check Risorse Live, Storage ZFS (`10.10.50.0/24`) e DNS
1. Verificare live risorse su `pve-fw` (`CT 102` confermato `stopped`, `CT 103` RAM/disco), `VM 101 mcp-host` (`free -m` interno) e `TrueNAS` (`stripe`).
2. Creare su TrueNAS il dataset top-level `stripe/k8s-victorialogs` (`recordsize=128K`, `atime=off`, `compression=lz4`, `refquota=25G`), impostare permessi `777` e owner `olindo:k8s`, verificare che non sia incluso in alcuno Snapshot/Replication Task, e creare l'export NFS con `maproot_user="root"`, `maproot_group="wheel"` e reti `10.10.50.0/24`, `10.10.20.141..143`, `10.10.20.100`, `10.10.10.0/24`.
3. Creare il record DNS Unbound su OPNsense: `vlogs-internal.pindaroli.org` → `10.10.20.56` (e aggiungere l'alias a `traefik-lb` in `rete.json` a fine lavoro).
- **Gate 0 (PASS/FAIL)**:
  - `CT 102` è `stopped`; `CT 103` ha ≥ 500 MB RAM disponibile nel cgroup e ≥ 10 GB disco libero; dentro `VM 101` `MemAvailable` ≥ 400 MiB e `SwapUsed` < 256 MiB.
  - Export `/mnt/stripe/k8s-victorialogs` visibile e autorizzato su `10.10.50.50` (`showmount -e` / query API TrueNAS) e `0` task snapshot/replica associati al dataset.
  - `dig +short vlogs-internal.pindaroli.org @192.168.2.254` restituisce `10.10.20.56`.

### Fase 1 — Deploy VictoriaLogs Single su Kubernetes (`monitoring`, Helm-First)
1. Creare `monitoring/victoria-logs-values.yaml` (`fullnameOverride: "vlogs"`, `StorageClass` `csi-nfs-victorialogs` su `10.10.50.50:/mnt/stripe/k8s-victorialogs` in `extraObjects`, PVC `25Gi`, `retentionPeriod: 30d`, `-retention.maxDiskSpaceUsageBytes=20GiB`, `IngressRoute` `vlogs-internal.pindaroli.org` con regole L7 separate per `POST /insert/*` da `10.10.20.12/32` e `GET|POST|HEAD` su `/select/logsql/*`, `/select/vmui*`, `/health` da `10.10.20.0/24, 10.10.90.0/24`).
2. Deploy via Helm: `helm upgrade --install victoria-logs vm/victoria-logs-single -n monitoring -f monitoring/victoria-logs-values.yaml`.
- **Gate 1 (PASS/FAIL)**:
  - Pod `vlogs-*` `Running` `1/1`, PVC `Bound` su `10.10.50.50:/mnt/stripe/k8s-victorialogs`.
  - `curl -sk https://vlogs-internal.pindaroli.org/health` → `200 OK`; `curl -sk https://vlogs-internal.pindaroli.org/select/vmui/` → `200 OK`.
  - `curl -sk -X POST https://vlogs-internal.pindaroli.org/select/logsql/query -d 'query=*&limit=1'` da Mac Studio → `200 OK` (valida le XHR `POST` per `vmui` e `mcp-victorialogs`).
  - Test negativi di sicurezza da Mac Studio: `POST /insert/jsonline` → `403`/`404`; `GET /flags` e `GET /internal/force_merge` → `404`.

### Fase 2 — Raccolta Log Kubernetes (`Vector` DaemonSet su Talos)
1. Aggiungere repo Helm `vector` (`https://helm.vector.dev`) e creare `monitoring/vector-k8s-values.yaml` (DaemonSet `role: Agent`, tolerations `control-plane` + `CriticalAddonsOnly`, `requests.memory: 64Mi` / `limits.memory: 200Mi`, mount `/var/log/pods:ro`, `/var/log/containers:ro` e `hostPath: /var/lib/vector` per i checkpoint, disabilitazione mount `/var/lib/docker`, VRL normalizzazione campi `source="k8s"`, `namespace`, `pod`, `container`, `node`, sink HTTP gzip con header `VL-Time-Field: timestamp`, `VL-Msg-Field: message`, `VL-Stream-Fields: source,namespace,pod,container,node` verso `http://vlogs.monitoring.svc.cluster.local:9428/insert/jsonline`).
2. Deploy via Helm: `helm upgrade --install vector-agent vector/vector -n monitoring -f monitoring/vector-k8s-values.yaml`.
- **Gate 2 (PASS/FAIL)**:
  - 3/3 pod `vector-agent` `Running` su `talos-cp-01/02/03` con RAM < 200 MiB ciascuno (`talos-cp-03` stabile senza pressione memoria).
  - Query `POST https://vlogs-internal.pindaroli.org/select/logsql/query -d 'query=source:k8s AND namespace:monitoring&limit=5'` restituisce log recenti (< 60s) con `_time` accurato, `_msg` popolato e stream fields strutturati.
  - Restart di un pod `vector-agent` non genera duplicazione massiva dei log pregressi (verifica persistenza checkpoint `/var/lib/vector`).

### Fase 3 — Integrazione Grafana (Plugin + Datasource + Dashboard)
1. Aggiornare `monitoring/vm-stack-values.yaml`: aggiungere `victoriametrics-logs-datasource` in `grafana.plugins`, ConfigMap datasource (`grafana_datasource: "1"`) verso `http://vlogs.monitoring.svc.cluster.local:9428`, e ConfigMap delle 4 dashboard iniziali.
2. Applicare con `helm upgrade --install victoria-monitoring vm/victoria-metrics-k8s-stack --namespace monitoring --version 0.72.5 -f monitoring/vm-stack-values.yaml`.
- **Gate 3 (PASS/FAIL)**:
  - Pod Grafana `Running` `3/3`, plugin `victoriametrics-logs-datasource` caricato senza errori nei log.
  - Datasource VictoriaLogs interrogabile da API/Explore Grafana con risultati live.

### Fase 4 — Hub Vector su `CT 103` (`pve-fw`) + Spoke H24 (TrueNAS, `mcp-host`, OPNsense, Proxmox)
1. Estendere `ansible/playbooks/infrastructure/pve_fw_monitoring_ct103.yml` (tag `logs`, `enable_vector_hub: true`, `enable_local_victorialogs: false`):
   - Installare `vector` pinnato su `CT 103` (`VECTOR_THREADS=1`, `MemoryMax=256M`), configurare sorgenti (`vector` TCP `:6000`, `syslog` UDP `:5514`), VRL OPNsense `filterlog` (**100% Keep** LAN/inter-VLAN/VPN/`out`/DNS/WG + **Drop** rumore L2 broadcast/multicast/link-local + **`throttle` 60/min per `src_ip`** sui `block` WAN `vtnet1`), disk buffer `1 GB` in `/var/lib/vector` (`when_full: drop_newest`), e sink HTTPS con header `VL-*` + `rate_limit_num: 50` verso `https://vlogs-internal.pindaroli.org/insert/jsonline`.
   - Aggiornare `/etc/pve/firewall/103.fw` per consentire `:6000/tcp` da `10.10.20.{10,50}/32` e `:5514/udp` da `10.10.20.{1,50}/32` e `10.10.10.{11,21,31}/32`.
2. Deploy Vector Docker su:
   - **TrueNAS** (`docker/truenas/traefik/docker-compose.yaml` + `vector.yaml`, buffer `memory`, sink `10.10.20.12:6000`) + attivazione **Remote Syslog nativo TrueNAS** verso `10.10.20.12:5514` UDP.
   - **`VM 101 mcp-host`** (`docker/mcp/docker-compose.yaml` + `vector.yaml`: `LOGS=1` su `socket-proxy`, `--log.level=INFO` su `mcp-traefik`, `mem_limit: 128m` su `vm-*-mcp`, `vector` via `tcp://socket-proxy:2375` con `mem_limit: 96m` e disk buffer `128 MB` verso `10.10.20.12:6000`).
3. Configurare syslog remoto UDP su **OPNsense** (`10.10.20.12:5514` RFC5424) e `/etc/rsyslog.d/99-victorialogs.conf` UDP (`@10.10.10.32:5514`) su **`pve-fw`, `pve1`, `pve2`**.
- **Gate 4 (PASS/FAIL — incluso Blackout / Buffering Test Conntrack-Aware)**:
  - Log presenti in VictoriaLogs K8s per tutte le sorgenti (`source:k8s`, `source:docker-h24` per `host:truenas` e `host:mcp-host`, `source:truenas-host`, `source:opnsense`, `source:proxmox` per `pve-fw`/`pve1`/`pve2`).
  - **Blackout Test (`ECO`/`OFF` simulation)**:
    1. Applicare `pve_fw_monitoring_ct103.yml -e block_k8s_remote_write=true --tags firewall` e riavviare `vector.service` su `CT 103` (per chiudere eventuali socket TCP `ESTABLISHED` in conntrack verso `10.10.20.56:443`).
    2. Iniettare 4 marker univoci con timestamp (`marker-<uuid>`) da OPNsense, TrueNAS, `mcp-host` e `pve-fw`; verificare che `du -sb /var/lib/vector` cresca su `CT 103` e che la query LogsQL per `marker-<uuid>` restituisca **`0` risultati** durante i 2 minuti di blocco.
    3. Ripristinare `block_k8s_remote_write=false --tags firewall` e verificare entro 60s che **tutti e 4 i marker** compaiano in VictoriaLogs **con il timestamp `_time` originale dell'iniezione** (non l'ora del flush).
  - Verifica memoria: `CT 103` < 500 MB usati (0 OOM), `VM 101 mcp-host` `MemAvailable` ≥ 350 MiB e swap stabile, `0` snapshot bloat su `stripe/truenas-docker`.

### Fase 5 — Server MCP `mcp-victorialogs` (Read-Only su `VM 101` + Bifrost `full`)
1. Aggiungere `victorialogs-k8s` (`ghcr.io/victoriametrics/mcp-victorialogs` pinnato per tag+digest, `user: "1000:1000"`, `read_only: true`, `cap_drop: [ALL]`, `no-new-privileges:true`, `tmpfs: [/tmp]`, `mem_limit: 128m`, `MCP_SERVER_MODE=http`, `MCP_LISTEN_ADDR=0.0.0.0:8080`, `MCP_DISABLE_LOCALHOST_PROTECTION=true`, `VL_INSTANCE_ENTRYPOINT=https://vlogs-internal.pindaroli.org`) in `docker/mcp/docker-compose.yaml` dietro `mcp-traefik :8100/vl-k8s/mcp`.
2. Registrare `victorialogs-k8s` in `~/.gemini/config/mcp_config.json` e nel catalogo client di **Bifrost (`:4000`, gruppo `full`)**, verificando che `telegram-ro` e `LXC 102` (`docker/mcp/dynamic.yaml`) restino invariati ed esclusi.
- **Gate 5 (PASS/FAIL)**:
  - Container `victorialogs-k8s` `Up (healthy)` su `VM 101 mcp-host`.
  - Smoke test MCP RO (sia diretto `:8100/vl-k8s/mcp` sia via Bifrost `:4000` in gruppo `full`) restituisce log reali tramite query LogsQL; verifica che `LXC 102` `:8101` e `telegram-ro` **non** espongano i tool di `victorialogs-k8s`, e che da `10.10.20.10` `POST /insert/jsonline` sia rifiutato (`403`/`404`).

### Fase 6 — Homepage (`lab_mode_full`), Consolidamento SSoT & Wiki
1. Aggiungere la card `VictoriaLogs` (`https://vlogs-internal.pindaroli.org/select/vmui/`) in `homepage/lab_mode_full` seguendo la skill `homepage-manager` (verifica icona + rollout).
2. Aggiornare `storage.json`, `rete.json` (incluso alias `vlogs-internal` su `traefik-lb` e RAM 48 GB verificata), `wiki/entities/Monitoring.md`, `wiki/entities/PVE_FW.md`, `wiki/entities/MCP_Platform.md`, `wiki/entities/TrueNAS.md` e `in_use_by` dei pattern pertinenti.
3. Eseguire `python3 scripts/network/validate_network.py && python3 scripts/wiki/build_wiki_context.py`.
- **Gate 6 (PASS/FAIL)**: card visibile e funzionante su Homepage `FULL`; script di validazione rete e build wiki con exit code `0` e zero link rotti.

---

## 5. Fase 2 (Post-Upgrade `pve-fw` a 32 GB RAM — SUPERATA il 2026-12-30)

> [!NOTE]
> **Sezione Superata da `[[k8s-elastic-h24-part1-pve-fw]]` (`2026-12-30`)**
> Con la migrazione dell'unico `VictoriaLogs 30d` (hard cap `20GiB`, PVC `25Gi` su `local-sata-bulk`) e del `vector-hub` (`monitoring-h24`) direttamente su `VM 104` (`talos-fw`) H24 in `OFF`/`ECO`/`FULL`, la topologia dual-write locale su `CT 103` e la seconda istanza MCP `victorialogs-h24` non sono più necessarie e `CT 103` è in `standby` (`onboot=0`). `victorialogs-k8s` (`victorialogs_k8s` in Bifrost gruppo `h24`) è ora interrogabile H24 in tutte le modalità.

*Contenuto storico originale conservato per audit:*

*Da eseguire **solo dopo** l'upgrade fisico della RAM di `pve-fw` da 16 GB a 32 GB.*

1. Portare `CT 103` da 1 GB a 2 GB RAM (`pct set 103 -memory 2048`).
2. Eseguire `pve_fw_monitoring_ct103.yml -e enable_local_victorialogs=true --tags stack,logs`:
   - Avvia `victoria-logs-single` locale su `127.0.0.1:9428` (`retentionPeriod=14d`, `-retention.maxDiskSpaceUsageBytes=4GiB`, `MemoryMax=384M`).
   - Aggiunge `src_paths: ["/select/logsql/.*"]` verso `http://127.0.0.1:9428` su `vmauth` (`10.10.20.12:8427`) protetto da Bearer Token RO.
   - Abilita il **secondo sink** nel Vector di `CT 103` (`http://127.0.0.1:9428/insert/jsonline` con gli stessi header `VL-*`).
3. Abilitare la seconda istanza MCP RO `victorialogs-h24` su `VM 101 mcp-host` (puntata a `http://10.10.20.12:8427` con `VL_INSTANCE_BEARER_TOKEN`) e registrarla in `mcp_config.json` e Bifrost (gruppo `h24`, sempre esclusa da `telegram-ro` e `LXC 102`).
- **Gate Fase 2 (PASS/FAIL)**: con K8s offline (`ECO`/`OFF`), `victorialogs-h24` interroga H24 in sola lettura i log live di OPNsense, Docker H24, TrueNAS e Proxmox su `CT 103`; al rientro di K8s in `FULL`, il buffer del Sink #1 riallinea automaticamente VictoriaLogs K8s.

---

## 6. Piano di Rollback (Idempotente & GitOps)

Ogni fase è reversibile in modo deterministico senza impatti sui servizi esistenti:
- **K8s (Fasi 1–3)**:
  - `helm uninstall vector-agent -n monitoring`
  - `helm uninstall victoria-logs -n monitoring` (rimuove anche `IngressRoute` e `StorageClass` in `extraObjects`)
  - Ripristino Git di `monitoring/vm-stack-values.yaml` seguito da `helm upgrade --install victoria-monitoring vm/victoria-metrics-k8s-stack -n monitoring --version 0.72.5 -f monitoring/vm-stack-values.yaml` (evita `helm rollback` ciechi su revisioni intermedie).
- **Host H24 (Fase 4)**:
  - Riesecuzione idempotente `ansible-playbook -i pve-fw, -u root ansible/playbooks/infrastructure/pve_fw_monitoring_ct103.yml -e enable_vector_hub=false --tags firewall,logs` (ferma/disabilita `vector.service` su `CT 103` e rigenera `/etc/pve/firewall/103.fw` allo stato precedente esatto).
  - Rimozione servizio `vector` da `docker/truenas/traefik/docker-compose.yaml` e `docker/mcp/docker-compose.yaml` + `docker compose up -d --remove-orphans`.
  - Disattivazione Remote Syslog su TrueNAS (`system.general`), rimozione destinazione syslog su OPNsense (`syslog_manage` `settingsDelDestination` + `serviceReconfigure`) e rimozione `/etc/rsyslog.d/99-victorialogs.conf` + `systemctl restart rsyslog` su `pve-fw`, `pve1`, `pve2`.
- **MCP & Homepage (Fasi 5–6)**: rimozione `victorialogs-k8s` da `docker/mcp/docker-compose.yaml`, `mcp_config.json` e Bifrost `full`; revert card in `homepage/lab_mode_full`.
- **Storage (Fase 0)**: l'eventuale rimozione dell'export NFS e del dataset `stripe/k8s-victorialogs` richiede conferma esplicita dell'utente (`accidental-data-loss-prevention`) e non impatta alcun altro dataset di `stripe`.
