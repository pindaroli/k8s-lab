---
title: "Piano: Monitoring H24 su pve-fw (CT 103) — Dual-Write VictoriaMetrics, cAdvisor, PVE Exporter e API RO per Hermes"
type: plan
status: archived
certified_for_ai: false
resolved: true
resolved_at: "2026-12-28"
created_at: "2026-12-28"
last_updated: "2026-12-28"
tags:
  - "#plan"
  - "#monitoring"
  - "#victoriametrics"
  - "#vmagent"
  - "#cadvisor"
  - "#proxmox"
  - "#pve-fw"
  - "#hermes"
  - "#docker"
---

# Piano: Monitoring H24 su `pve-fw` (`CT 103`) — Dual-Write VictoriaMetrics

> [!NOTE]
> Revisionato via Red-Team (`2026-12-28`): risolto conflitto porta `8088` TrueNAS (spostato `cAdvisor` dietro Traefik `:9180` con `ipAllowList` + `Path(/metrics)`), eliminato routing asimmetrico PVE via 2ª NIC `net1` VLAN 10 (`10.10.10.32/24`, Opzione A), corretto VIP Traefik (`10.10.20.56`), allineato a `GEMINI.md` (Helm `extraObjects`, zero loose YAML) e al pattern attivo `[[hermes-external-monitor-pattern]]` (`homelab-executor` RO + Bearer Token + `vmauth`).

## 1. Contesto, Obiettivo e Specifiche Concordate

Attualmente l'osservabilità basata su VictoriaMetrics (`vmagent-vm`, `vmsingle-vm`, `Grafana`, `vmalert-vm`) gira esclusivamente sul cluster Kubernetes [[Talos_Cluster]] (`namespace: monitoring`, [monitoring/vm-stack-values.yaml](../../monitoring/vm-stack-values.yaml)). Quando il cluster è spento (`ECO` / `OFF`), non è possibile né raccogliere metriche degli stack Docker/Proxmox né interrogarle localmente da `hermes-main` (`VM 101 mcp-host`).

Inoltre `prometheus-pve-exporter` e `cAdvisor` non risultano attualmente configurati né nel repository né live sul cluster K8s.

### Obiettivi & Specifiche Utente (vincolanti)
1. **Raccolta H24 (`FULL` / `ECO` / `OFF`)** di:
   - **Docker**: `cAdvisor` in sola lettura su **[[TrueNAS]]** (`10.10.20.50`) e **`VM 101 mcp-host`** (`10.10.20.10`), esposto **solo** dietro `truenas-traefik` / `mcp-traefik` su porta dedicata **`:9180`** (con `ipAllowList: 10.10.20.12/32` e `Path(\`/metrics\`)`, nessuna pubblicazione diretta su `0.0.0.0`, evitando conflitto con TrueNAS WebGUI HTTP `:8088`).
   - **Proxmox VE**: **`prometheus-pve-exporter`** con token API read-only `PVEAuditor` e verifica TLS tramite CA Proxmox (`/etc/pve/pve-root-ca.pem`), raggiungendo `pve-fw` (`10.10.10.31`), `pve1` (`10.10.10.11`) e `pve2` (`10.10.10.21`) in L2 diretto su VLAN 10 (`net1` dedicata su `CT 103`, senza attraversare OPNsense né VLAN 99 OOB).
2. **Accessibilità locale in `ECO` / `OFF`**:
   - **`vmsingle` locale** su `CT 103` (`127.0.0.1:8428`) interrogabile H24 (la coda su disco di `vmagent` è binaria e non interrogabile), con `retentionPeriod=14d` (estendibile a `30d` dopo upgrade 32 GB di `pve-fw`) e limiti RAM/anti-DoS espliciti.
3. **Consolidamento automatico su K8s allo start (`FULL`) senza perdere dati locali**:
   - **`vmagent` locale** (`scrape_interval: 30s`) con **dual-write (`remoteWrite` fan-out)** su due URL indipendenti:
     - Destination #1 (sempre online): `http://127.0.0.1:8428/api/v1/write` (`vmsingle` locale).
     - Destination #2 (buffer su disco in `ECO`/`OFF`, flush controllato in `FULL` con `-remoteWrite.queues=2 -remoteWrite.maxBytesPerSec=2MB`): `https://vmsingle-internal.pindaroli.org/api/v1/write` (`vmsingle-vm` su K8s).
   - `relabel_configs` esplicite (`host="truenas"|"mcp-host"`, `source="docker-h24"`) per prevenire collisioni con le metriche `container_*` di `kubelet` su K8s, più `-dedup.minScrapeInterval=30s` su `vmsingle-vm`.
4. **Accesso read-only per Hermes allineato a `[[hermes-external-monitor-pattern]]` (v1)**:
   - Esporre `vmsingle` locale su `10.10.20.12:8427` tramite **`vmauth`** (stesso pacchetto `vmutils`, ~15 MB RAM) con **Bearer Token** dedicato e allow-list path (`/api/v1/query`, `/api/v1/query_range`, `/api/v1/labels`, `/api/v1/series`).
   - Sensore stateless in **`homelab-executor` (`EXECUTOR_PROFILE=ro`)** (`scripts/mcp_tools.yaml`, `read_only: true`, `profiles: ["ro", "mac_local"]`) con Bearer Token cifrato in `secrets-sops/` e proiettato `:ro` in `/run/profile-secrets/`.
   - Integrazione nel profilo `telegram-ro` tramite distribuzione GitOps `scripts/hermes/deploy-telegram-ro.sh` (eseguita come utente `hermes` `uid=1000`, zero PromQL libera dall'LLM).
5. **Esecuzione immediata su `pve-fw` a 16 GB RAM**:
   - Provisioning idempotente (via playbook Ansible) di **`CT 103`** (`monitoring`, Debian 13 Trixie, `net0` VLAN 20 **`10.10.20.12/24`** gw `10.10.20.1` + `net1` VLAN 10 **`10.10.10.32/24`** no gw, **1 GB RAM**, `512 MB` swap) mantenendo **`CT 102` (`antigravity`, 4 GB) spento (`stopped`, `onboot=0`)** e applicando `/etc/pve/firewall/103.fw` strict.
   - Dopo il futuro upgrade fisico di `pve-fw` a **32 GB**, portare `CT 103` a 2 GB (`pct set 103 -memory 2048`), estendere `retentionPeriod=30d` e riaccendere `CT 102`.
6. **Esposizione `remoteWrite` K8s conforme alle Golden Rules (`GEMINI.md` §3)**:
   - `IngressRoute` Traefik LAN-only **`vmsingle-internal.pindaroli.org`** gestita via **`extraObjects:` in [monitoring/vm-stack-values.yaml](../../monitoring/vm-stack-values.yaml)** (Helm-first, zero loose YAML), ristretta a `Host(\`vmsingle-internal.pindaroli.org\`) && Path(\`/api/v1/write\`) && Method(\`POST\`) && ClientIP(\`10.10.20.12/32\`)` verso `vmsingle-vm:8428` con TLS `pindaroli-wildcard-tls` (no OAuth2, no `NodePort`, no `port-forward`).
   - Record DNS statico OPNsense Unbound: `vmsingle-internal.pindaroli.org` → **`10.10.20.56`** (Traefik VIP).

---

## 2. Architettura Target

```text
[TrueNAS 10.10.20.50:9180 (truenas-traefik -> cAdvisor, Path /metrics, IP 10.10.20.12)] ──┐
[mcp-host 10.10.20.10:9180 (mcp-traefik -> cAdvisor, Path /metrics, IP 10.10.20.12)] ─────┼──► [CT 103 monitoring (1 GB RAM, 103.fw strict)]
[PVE VLAN 10: 10.10.10.{31,11,21}:8006 via net1 10.10.10.32 (L2 diretto, CA PVE)] ───────┘      ├─ prometheus-pve-exporter (127.0.0.1:9221, PVEAuditor)
                                                                                                 ├─ vmagent (127.0.0.1:8429, 30s, dual-write + tmpDataPath)
                                                                                                 │    ├─► remoteWrite #1: http://127.0.0.1:8428/api/v1/write
                                                                                                 │    └─► remoteWrite #2: https://vmsingle-internal.pindaroli.org/api/v1/write (VIP 10.10.20.56)
                                                                                                 ├─ vmsingle (127.0.0.1:8428, 14d, allowedBytes=320MB, anti-DoS)
                                                                                                 └─ vmauth (10.10.20.12:8427, Bearer Token + path RO allow-list)
                                                                                                           ▲
                                                                                                           │ (Bearer RO da /run/profile-secrets/)
                                                                                                 [homelab-executor (EXECUTOR_PROFILE=ro) su VM 101]
                                                                                                           ▲
                                                                                                 [Hermes telegram-ro (deploy-telegram-ro.sh, uid 1000)]
```

### Bilancio RAM Stimato (verificato live `2026-12-28`)
| Host / Container | Allocazione & Stato Reale | Impatto stimato |
| :--- | :--- | :--- |
| TrueNAS (`10.10.20.50`, **32 GB ECC**, ARC **14 GiB**, ~10 GiB `MemAvailable`) | `cadvisor` (`mem_limit: 256m`, `--disable_metrics=...`) | ~60–120 MB (trascurabile) |
| `VM 101 mcp-host` (`10.10.20.10`, 5 GB + 2 GB swap, 20 container attivi) | `cadvisor` (`mem_limit: 256m`, `--disable_metrics=...`) | ~60–120 MB (gate stretto su `MemAvailable` e swap) |
| `pve-fw` (16 GB RAM, `zfs_arc_max=1 GiB`, `CT 102` spento) | `CT 103` (`1024 MB` max, `512 MB` swap) | `vmsingle` ≤ 320 MB (`MemoryMax=480M`) + `vmagent` ≤ 128 MB (`MemoryMax=192M`) + `pve-exporter` ~50 MB + `vmauth` ~15 MB + OS ~80 MB |

---

## 3. Mappa dei File / Risorse Coinvolte

- **Proxmox (`pve-fw`) & Ansible**:
  - Playbook Ansible idempotente: `ansible/playbooks/infrastructure/pve_fw_monitoring_ct103.yml` (provisioning `CT 103`, binari pinnati `vmsingle`/`vmagent`/`vmauth`, `prometheus-pve-exporter`, unità `systemd` con `MemoryMax`, CA Proxmox `/etc/pve/pve-root-ca.pem`, `/etc/pve/firewall/103.fw`).
  - Nuovo LXC `CT 103` (`monitoring`, storage `local-zfs-nvme`, rootfs `20 GB`, 1 vCPU, 1024 MB RAM, 512 MB swap, `onboot=1`, `startup order=3`):
    - `net0`: `vmbr1` `tag=20`, `10.10.20.12/24`, gw `10.10.20.1`, `firewall=1`.
    - `net1`: `vmbr1` `tag=10`, `10.10.10.32/24`, **no gateway**, `firewall=1`.
  - Firewall `/etc/pve/firewall/103.fw`: `policy_in: DROP`, `policy_out: DROP`, `ipfilter: 1`, `macfilter: 1`, `ndp: 0`, `radv: 0`:
    - `IN`: `10.10.20.10/32 → 8427/tcp` (`vmauth`), `mgmt-clients → 22/tcp, icmp`.
    - `OUT`: `192.168.2.254:53/udp,tcp` (DNS), `10.10.20.50:9180/tcp` (TrueNAS cAdvisor), `10.10.20.10:9180/tcp` (mcp-host cAdvisor), `10.10.20.56:443/tcp` (Traefik VIP `vmsingle-internal`), `10.10.10.{11,21,31}:8006/tcp` (API Proxmox via `net1`).
  - Segreti SOPS in `secrets-sops/`:
    - Token API Proxmox read-only (`monitoring@pve!exporter`, ruolo `PVEAuditor`).
    - Bearer Token RO dedicato per `vmauth` (`CT 103:8427` ↔ `executor-ro` su `VM 101`).
  - Record DNS statico OPNsense Unbound: `vmsingle-internal.pindaroli.org` → **`10.10.20.56`** (Traefik VIP).
- **Docker Compose**:
  - TrueNAS: `/mnt/stripe/truenas-docker/docker-compose.yaml` + `truenas-traefik` (servizio `cadvisor` solo su rete interna Docker, esposto su entrypoint `:9180` con `ipAllowList: ["10.10.20.12/32"]` e `Path(\`/metrics\`)`).
  - `VM 101 mcp-host`: `/opt/mcp-fleet/docker-compose.yaml` + `mcp-traefik` (stessa configurazione su entrypoint `:9180`, `ipAllowList: ["10.10.20.12/32"]`, `Path(\`/metrics\`)`).
- **Kubernetes (`monitoring`, Helm-First)**:
  - [monitoring/vm-stack-values.yaml](../../monitoring/vm-stack-values.yaml):
    - Aggiunta `extraObjects:` con `IngressRoute` `vmsingle-internal` (`Host(\`vmsingle-internal.pindaroli.org\`) && Path(\`/api/v1/write\`) && Method(\`POST\`) && ClientIP(\`10.10.20.12/32\`)` → `vmsingle-vm:8428`, TLS `pindaroli-wildcard-tls`).
    - Aggiunta `vmsingle.spec.extraArgs.dedup.minScrapeInterval: "30s"`.
    - Applicazione esclusivamente via `helm upgrade --install victoria-monitoring vm/victoria-metrics-k8s-stack --namespace monitoring --version 0.72.5 -f monitoring/vm-stack-values.yaml`.
- **Hermes & Executor (`VM 101 mcp-host`, pattern `[[hermes-external-monitor-pattern]]`)**:
  - Sensore stateless in `scripts/monitoring/collect_h24_metrics.py` registrato in `scripts/mcp_tools.yaml` (`read_only: true`, `profiles: ["ro", "mac_local"]`) eseguito da `homelab-executor` (`EXECUTOR_PROFILE=ro`) con Bearer Token proiettato in `/run/profile-secrets/`.
  - Skill/modulo in `scripts/hermes/telegram-ro/` deployato con `scripts/hermes/deploy-telegram-ro.sh --apply` (come `uid=1000`).
- **Wiki & SSoT**:
  - `rete.json` (aggiunta `CT 103` `10.10.20.12` + `10.10.10.32`, alias `vmsingle-internal` su `traefik-lb`).
  - [wiki/entities/PVE_FW.md](../entities/PVE_FW.md), [wiki/entities/Monitoring.md](../entities/Monitoring.md) e `in_use_by` in [wiki/patterns/hermes-external-monitor-pattern.md](../patterns/hermes-external-monitor-pattern.md).

---

## 4. Fasi Operative & Gate di Test Bloccanti

### Fase 0 — Pre-check RAM Live, Porte e SSoT
- Verificare memoria libera reale su `pve-fw` (considerando ZFS ARC via `/proc/spl/kstat/zfs/arcstats`), `VM 101 mcp-host` (incluso swap usato) e TrueNAS, nonché l'assenza di conflitti per `CT 103`, IP `10.10.20.12`, IP `10.10.10.32` e porta `9180` sui due host Docker.
- Verificare che `CT 102` sia `stopped` e `onboot=0`.
- **Gate 0 (PASS/FAIL)**:
  - `ssh pve-fw "free -m; awk '/^size /{printf \"ARC_MiB: %.0f\n\", \$3/1048576}' /proc/spl/kstat/zfs/arcstats; pct status 102; pct config 102 | grep onboot; pct list"` → `CT 102` `stopped` + `onboot: 0`, `CT 103` assente, margine reale host (`MemAvailable` + quota ARC recuperabile) ≥ `1800 MiB` (protezione OPNsense).
  - `ssh 10.10.20.10 "free -m; ss -tlnp | grep :9180 || echo PORT_9180_FREE"` → `MemAvailable` ≥ `600 MiB`, swap usato < `512 MiB`, porta `9180` libera.
  - `ssh truenas "free -m; ss -tlnp | grep :9180 || echo PORT_9180_FREE"` → `MemAvailable` ≥ `2000 MiB`, porta `9180` libera.
  - **Stop se** `pve-fw` ha margine < `1800 MiB` (in tal caso rimandare `CT 103` all'upgrade a 32 GB) o se una porta/IP è occupata.

### Fase 1 — Deploy `cAdvisor` filtrato dietro Traefik (`:9180`) su TrueNAS e `VM 101 mcp-host`
- Aggiungere il servizio `cadvisor` (immagine `gcr.io/cadvisor/cadvisor:<tag-pinnato>`, **nessun `ports:` host**, mount `:ro` di `/`, `/var/run`, `/sys`, `/var/lib/docker/`, `mem_limit: 256m`) con flag anti-cardinalità/anti-I/O ZFS:
  - `--docker_only=true --housekeeping_interval=30s --store_container_labels=false --disable_metrics=advtcp,cpu_topology,cpuset,hugetlb,memory_numa,process,referenced_memory,resctrl,sched,tcp,udp,disk,diskIO`
- Esporre su `truenas-traefik` e `mcp-traefik` un router dedicato su entrypoint `:9180` con `Path(\`/metrics\`)` e middleware `ipAllowList: ["10.10.20.12/32"]`.
- **Gate 1 (PASS/FAIL)**:
  - Da un IP non autorizzato (es. Mac Studio `10.10.20.100`): `curl -s -o /dev/null -w '%{http_code}' http://10.10.20.50:9180/metrics` → `403`; `http://10.10.20.50:9180/containers/` → `403`/`404` (stesso check su `10.10.20.10:9180`).
  - Verifica interna container (`docker exec` o da `10.10.20.12` post-Fase 2): `/metrics` restituisce `container_memory_working_set_bytes`.
  - Dopo 2 minuti di housekeeping su entrambi gli host: `docker inspect --format '{{.State.OOMKilled}}' cadvisor` → `false`, e `docker stats --no-stream cadvisor` → RAM < `200 MiB`.

### Fase 2 — Creazione `CT 103` (`monitoring`), `103.fw` e Token `PVEAuditor` (via Ansible)
- Eseguire il playbook `ansible/playbooks/infrastructure/pve_fw_monitoring_ct103.yml` per creare `CT 103` (`local-zfs-nvme`, 20 GB, 1 vCPU, 1024 MB RAM, 512 MB swap, `net0` VLAN 20 `10.10.20.12/24` gw `10.10.20.1` + `net1` VLAN 10 `10.10.10.32/24` no gw, entrambi `firewall=1`), applicare `/etc/pve/firewall/103.fw` e copiare `/etc/pve/pve-root-ca.pem` in `CT 103`.
- Creare utente/token read-only Proxmox (`monitoring@pve!exporter`, ruolo `PVEAuditor`) e cifrarlo in `secrets-sops/`.
- **Gate 2 (PASS/FAIL)**:
  - `pct status 103` → `running`, ping `10.10.20.12` OK.
  - **Da dentro `CT 103`** (`pct exec 103 -- ...`):
    - `curl -sf --cacert /etc/pve-exporter/pve-root-ca.pem -H "Authorization: PVEAPIToken=..." https://10.10.10.31:8006/api2/json/cluster/resources` → HTTP `200` (conferma assenza routing asimmetrico e TLS valido, senza `-k`).
    - Chiamata `POST` di modifica sullo stesso endpoint → HTTP `403`.
    - `curl -sf http://10.10.20.50:9180/metrics | grep -q '^container_memory_working_set_bytes'` e idem su `10.10.20.10:9180/metrics`.

### Fase 3 — Installazione `vmsingle`, `vmagent`, `prometheus-pve-exporter` e `vmauth` su `CT 103`
- Installare i binari ufficiali pinnati tramite Ansible con unità `systemd` dedicate:
  - **`vmsingle`**: listen `127.0.0.1:8428`, `-retentionPeriod=14d`, `-storageDataPath=/var/lib/victoria-metrics`, `-memory.allowedBytes=320MB`, `MemoryMax=480M`, anti-DoS (`-search.maxQueryDuration=10s -search.maxSamplesPerQuery=5000000 -search.maxUniqueTimeseries=10000 -search.maxConcurrentRequests=4`).
  - **`prometheus-pve-exporter`**: listen `127.0.0.1:9221`, `verify_ssl: /etc/pve-exporter/pve-root-ca.pem`, scrape `module=cluster` su `10.10.10.31` + `module=node` su `10.10.10.{31,11,21}` (tollerante a `pve1`/`pve2` spenti in `ECO`/`OFF`).
  - **`vmagent`**: listen `127.0.0.1:8429`, `scrape_interval: 30s`, `-memory.allowedBytes=128MB`, `MemoryMax=192M`, `-promscrape.config=/etc/vmagent/scrape.yml` (con `relabel_configs` esplicite `host="truenas"|"mcp-host"` e `source="docker-h24"`), `-remoteWrite.tmpDataPath=/var/lib/vmagent-buffer`, `-remoteWrite.maxDiskUsagePerURL=2GB`, `-remoteWrite.queues=2`, `-remoteWrite.maxBytesPerSec=2MB`, due `-remoteWrite.url`:
    1. `http://127.0.0.1:8428/api/v1/write`
    2. `https://vmsingle-internal.pindaroli.org/api/v1/write` (TLS verificato, no `tlsInsecureSkipVerify`).
  - **`vmauth`**: listen `10.10.20.12:8427`, `MemoryMax=64M`, autenticazione **Bearer Token** (da `secrets-sops/`) + allow-list stretta su `src_paths`: `/api/v1/query`, `/api/v1/query_range`, `/api/v1/labels`, `/api/v1/series` verso `http://127.0.0.1:8428`.
- **Gate 3 (PASS/FAIL)**:
  - Su `CT 103`: `curl -sf 'http://127.0.0.1:8428/api/v1/query?query=count%20by%20(host)(container_memory_working_set_bytes%7Bsource%3D%22docker-h24%22%7D)'` → valori > 0 per `truenas` e `mcp-host`.
  - Su `CT 103`: `curl -sf 'http://127.0.0.1:8428/api/v1/query?query=count(pve_up)'` → valore > 0.
  - **Test positivi e negativi su `:8427` e `:8428`**:
    - Da `10.10.20.10` con Bearer Token valido: `GET http://10.10.20.12:8427/api/v1/query?query=up` → HTTP `200`; `POST http://10.10.20.12:8427/api/v1/write` → HTTP `403`/`404`.
    - Da `10.10.20.10` **senza Bearer Token**: → HTTP `401`.
    - Da Mac Studio (`10.10.20.100`): `http://10.10.20.12:8427/api/v1/query?query=up` → timeout/refused (`103.fw`).
    - Da `10.10.20.10`: `http://10.10.20.12:8428/api/v1/query?query=up` → connection refused (`vmsingle` solo loopback).
  - `pct exec 103 -- free -m` → RAM usata < `750 MiB`; `systemctl show -p NRestarts vmsingle vmagent vmauth pve-exporter` → `0` restart.

### Fase 4 — Esposizione `remoteWrite` K8s (Helm) & Test Reale di Disconnessione/Consolidamento
- Aggiornare [monitoring/vm-stack-values.yaml](../../monitoring/vm-stack-values.yaml) con `extraObjects` (`IngressRoute` `vmsingle-internal`: `Host(\`vmsingle-internal.pindaroli.org\`) && Path(\`/api/v1/write\`) && Method(\`POST\`) && ClientIP(\`10.10.20.12/32\`)`) e `dedup.minScrapeInterval: "30s"`, poi eseguire `helm upgrade` nel namespace `monitoring`.
- Creare host override su OPNsense Unbound: `vmsingle-internal.pindaroli.org` → **`10.10.20.56`**.
- Verificare **bufferizzazione e consolidamento automatico** senza toccare Traefik né OPNsense globale.
- **Gate 4 (PASS/FAIL)**:
  - Da `CT 103` (**senza `-k`**, verifica TLS reale):
    - `curl -s -o /dev/null -w '%{http_code}' -X POST https://vmsingle-internal.pindaroli.org/api/v1/write` → `204` o `200`.
    - `curl -s -o /dev/null -w '%{http_code}' https://vmsingle-internal.pindaroli.org/api/v1/query?query=up` → `404` (solo `POST /api/v1/write` ammesso).
  - Da un altro IP LAN (es. Mac Studio `10.10.20.100`): `POST https://vmsingle-internal.pindaroli.org/api/v1/write` → `404`.
  - **Simulazione `ECO`/`OFF` sicura**: inserire regola temporanea `OUT DROP` verso `10.10.20.56:443` in `/etc/pve/firewall/103.fw` per 5 minuti → verificare che:
    1. `/var/lib/vmagent-buffer` cresca su disco,
    2. `vmsingle` locale su `CT 103` continui ad aggiornare le serie senza buchi.
  - **Ripristino**: rimuovere la regola `DROP` in `103.fw` → verificare che entro 2 minuti il buffer si svuoti e una `query_range` su `vmsingle-vm` K8s nell'intervallo dei 5 minuti restituisca tutti i data point **senza gap**, senza duplicati e con label `host` corretta.

### Fase 5 — Integrazione Hermes (`[[hermes-external-monitor-pattern]]`) & Consolidamento SSoT
- Implementare il sensore stateless `scripts/monitoring/collect_h24_metrics.py` (envelope Schema v2, query pre-validate su `http://10.10.20.12:8427` con Bearer Token da `/run/profile-secrets/`, redazione segreti), registrarlo in `scripts/mcp_tools.yaml` (`read_only: true`, `profiles: ["ro", "mac_local"]`) e proiettare il segreto verso `executor-ro` (`scripts/mcp/project_executor_secrets.sh`).
- Aggiungere skill/regole nel profilo `telegram-ro` (`scripts/hermes/telegram-ro/`) e deployare tramite `scripts/hermes/deploy-telegram-ro.sh --apply` (come utente `hermes` `uid=1000`).
- Aggiornare `rete.json`, [wiki/entities/PVE_FW.md](../entities/PVE_FW.md), [wiki/entities/Monitoring.md](../entities/Monitoring.md) e `in_use_by` in [wiki/patterns/hermes-external-monitor-pattern.md](../patterns/hermes-external-monitor-pattern.md); eseguire `python3 scripts/network/validate_network.py && python3 scripts/wiki/build_wiki_context.py`.
- **Gate 5 (PASS/FAIL)**:
  - `scripts/hermes/deploy-telegram-ro.sh --check` → `0` drift SHA-256, `0` orfani, `0` file con `uid != 1000`.
  - Invocazione end-to-end da `homelab-executor` (`EXECUTOR_PROFILE=ro`) e Hermes (simulando `ECO`, senza dipendenza da K8s): risposta valida con metriche reali Docker e Proxmox e **0 leak** del Bearer Token nei log/output.
  - `python3 scripts/network/validate_network.py && python3 scripts/wiki/build_wiki_context.py` → exit code `0`.

---

## 5. Piano di Rollback

1. **Docker (`cAdvisor` + Traefik `:9180`)**: rimuovere il blocco `cadvisor` e il router `:9180` dai `docker-compose.yaml` / `dynamic.yaml` di TrueNAS e `mcp-host` ed eseguire `docker compose up -d --remove-orphans` (zero impatto sugli altri container).
2. **`CT 103` & Firewall**: su `pve-fw`, `pct stop 103 && pct destroy 103` e rimozione esplicita di `/etc/pve/firewall/103.fw` (non tocca VM `100`, VM `101`, né `CT 102`).
3. **Token Proxmox & SOPS**: revocare il token `monitoring@pve!exporter` (`pveum user token remove monitoring@pve exporter`) e rimuovere i file SOPS dedicati (`secrets-sops/`).
4. **K8s `IngressRoute` & DNS**: rimuovere l'`IngressRoute` `vmsingle-internal` da `extraObjects` in [monitoring/vm-stack-values.yaml](../../monitoring/vm-stack-values.yaml) ed eseguire `helm upgrade` nel namespace `monitoring`, quindi rimuovere l'host override su OPNsense Unbound (zero impatto su `vmsingle-vm`, `vmagent-vm` e `Grafana`; eventuali serie già ingerite scadono naturalmente dopo 30d).
5. **Hermes & Executor**: rimuovere il tool da `scripts/mcp_tools.yaml`, il modulo da `scripts/hermes/telegram-ro/` e riallineare con `scripts/hermes/deploy-telegram-ro.sh --apply`.
6. **SSoT**: `git checkout` / revert delle modifiche in `rete.json` e `wiki/`, seguito da `validate_network.py && build_wiki_context.py`.
