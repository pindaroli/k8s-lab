---
title: "Piano Parte 1: Architettura Kubernetes Elastica H24 — Control Plane, Ingress, Observability e Bonifica SQLite su pve-fw"
type: plan
status: archived
certified_for_ai: false
created_at: 2026-12-29
last_updated: 2026-12-30
tags:
  - "#plan"
  - "#core"
  - "#talos"
  - "#proxmox"
  - "#opnsense"
  - "#storage"
  - "#network"
---

# Piano Operativo Parte 1 (Giorno 1): Architettura Kubernetes Elastica H24 su `pve-fw`, `pve1` e `pve2`

> [!IMPORTANT]
> **Perimetro Rigoroso Parte 1 (Solo Fasi `0` → `3` — Giorno 1)**
> Questo piano copre **esclusivamente** la trasformazione in-place di `[[PVE_FW]]`, `pve1` e `pve2` per rendere `[[Talos_Cluster]]`, `postgres-main` (CloudNativePG), `[[Traefik]]`, `[[OAuth2_Proxy]]`, `[[Homepage]]`, `[[Monitoring]]` (`VictoriaMetrics 14d` + **unico `VictoriaLogs 30d` su SATA** + `Vector Hub`) e `[[MCP_Platform]]` (`Bifrost` + `ragflow-mcp` su PostgreSQL/`pgvector`) **nativamente operativi H24 in `OFF`, `ECO` e `FULL`**, eliminando `CT 103` e il failover Docker OrbStack su Mac Studio.
>
> **Esplicitamente Rimandati al Piano Parte 2 (`[[k8s-elastic-h24-part2-truenas-eco]]`)**:
> - Creazione Linux Bridge `br20` su `[[TrueNAS]]` (`enp1s0f1np1` + `vlan10` per `VM PBS`).
> - Bootstrap del Worker `talos-truenas` (`tier=eco`), 4ª replica `postgres-main` e cluster dedicato `postgres-bitmagnet`.
> - Migrazione in Helm delle app Docker `ECO` di TrueNAS (`Prowlarr`, `FlareSolverr`, `Bitmagnet`, `qBittorrent`, `Webhook-Normalizer`, `MinimServer`).
> - **Fase 5 (Cleanup Definitivo)**: rimozione irreversibile di `VM 2301` (`talos-cp-03`), `CT 103`, file `.db.bak`, dataset NFS `stripe/k8s-victorialogs` e shrink Zvol NVMe `VM 101` a `30 GiB` (eseguita solo dopo **3–5 giorni** di rodaggio reale `OFF`/`ECO`/`FULL`).

---

## 1. Contesto, Decisioni Architetturali Consolidate e Vincoli Ingegneristici

### 1.1 Sintesi delle Decisioni Approvate (`/grill-me` & Studio di Fattibilità)
1. **Topologia Target Parte 1 (`1-CP H24` + `2 Worker FULL`)**:
   - **`VM 104` (`talos-fw`) su `[[PVE_FW]]` (32 GB RAM, Intel Core i3-12100 `4C/8T`)**: unico Control Plane + Worker H24 (`16 GiB` RAM, 4 vCPU `host`, `cpuunits=1024`, taint `tier=h24:NoSchedule`), dual-homed su `vmbr1`:
     - `net0` (`eth0`, VLAN `20`): IP statico `10.10.20.140/24`, gateway `10.10.20.1`, Talos API VIP `10.10.20.55`.
     - `net1` (`eth1`, VLAN `10`): IP statico `10.10.10.140/24` (**senza gateway** — rotta connessa L2 `10.10.10.0/24` indispensabile per evitare routing asimmetrico verso `pve-fw` `10.10.10.31:8006`, il cui default gateway è su `vmbr0` VLAN 99 `192.168.100.1`, e per ricevere syslog UDP `:5514` da `pve-fw`/`pve1`/`pve2`).
   - **Isolamento QoS Anti-Jitter per `[[OPNsense]]`**: `VM 100` mantiene `cpuunits=4096` (4× `talos-fw` `1024`, 8× `VM 101` `500`); il taint `tier=h24:NoSchedule` su `talos-fw` impedisce a qualsiasi workload `FULL` di competere con il forwarding 10 Gbps di OPNsense.
   - **Storage Tiering su `pve-fw` (Zero Mount NFS su `talos-fw`)**:
     - Pool **`zfs-nvme`** (`local-zfs-nvme`, Intel 512 GB, `volblocksize=16k`, `compression=lz4`, `sparse=1`):
       - `scsi0` (`35 GiB`): Talos OS + `STATE` + **`etcd`** (`latenza < 1 ms`).
       - `scsi1` (`60 GiB`): `/dev/sdb` → `/var/mnt/postgres` (`StorageClass` `local-postgres`, `PGDATA` di `postgres-main` Primary).
       - `scsi2` (`15 GiB`): `/dev/sdc` → `/var/mnt/postgres-wal` (`StorageClass` `local-postgres-wal` / bind path dedicato WAL, > 300 giorni di autonomia WAL offline in `OFF` a ~20–50 MB/giorno).
     - Pool **`zfs-sata`** (`local-zfs-sata`, Crucial MX500 2 TB, `volblocksize=64k`, `compression=lz4`, `sparse=1`):
       - `scsi3` (`120 GiB`): `/dev/sdd` → `/var/mnt/sata-bulk` (`StorageClass` `local-sata-bulk` per `VictoriaMetrics H24 14d`, **unico `VictoriaLogs 30d` con hard cap `20GiB`** e `Vector Hub`).
     - **Immunità totale da hang NFS**: `talos-fw` non monta **alcuno** share NFS, eliminando alla radice i blocchi kernel `rpc_wait_bit_killable` allo spegnimento di TrueNAS in `OFF`.
   - **Riconversione In-Place `VM 1300` (`pve1`) e `VM 2300` (`pve2`) in Worker Puri (`tier=full`)**:
     - `VM 1300` → `talos-pve1` (`10.10.20.141` / `10.10.50.141` MTU 9000, `28 GiB` RAM, label `tier=full`).
     - `VM 2300` → `talos-pve2` (`10.10.20.142` / `10.10.50.142` MTU 9000, `56 GiB` RAM, label `tier=full`).
     - `VM 2301` (`talos-cp-03`, `4 GiB` RAM su `pve2`): fermata conservativamente in Fase 1A (`onboot=0`) come paracadute di quorum e rimossa solo in Fase 5 (Parte 2).
     - **Protezione Hardware di `/dev/sdb` (`/var/mnt/postgres`) durante la conversione `controlplane` → `worker`**: poiché Talos OS richiede il wipe delle partizioni di sistema (`STATE`/`EPHEMERAL` su `/dev/sda`) per cambiare `machine.type`, prima del reset di `/dev/sda` il disco dati `scsi1` (`/dev/sdb`) viene **sganciato a livello hypervisor Proxmox** (`qm set <vmid> --delete scsi1`, che preserva il volume come `unused` senza cancellarlo) e riagganciato subito dopo il boot Worker tramite il volume ID esatto salvato. Poiché `PV.spec.nodeAffinity` è immutabile in Kubernetes e `postgres-main-3` su `talos-fw` è già Primary sano, le due repliche su `talos-pve1`/`talos-pve2` vengono rigenerate in modo pulito e nativo con `kubectl cnpg destroy postgres-main 1` e `2` (`pg_basebackup` su 10G, inclusi i relativi PVC `-wal`), evitando chirurgia manuale su `PV`/`claimRef`.
   - **Continuità Zero-Breakage degli Endpoint `CT 103` (`10.10.20.12` e `10.10.10.32`)**:
     - Al momento dello stop di `CT 103`, MetalLB su `talos-fw` assume in Layer 2 (ARP) gli stessi due IP dedicati **`10.10.20.12/32`** (su `eth0` VLAN 20 per `:8427/tcp` `vmauth`, `:6000/tcp` Vector v2 da TrueNAS/`mcp-host` e `:5514/udp` syslog da OPNsense/TrueNAS) e **`10.10.10.32/32`** (su `eth1` VLAN 10 per `:5514/udp` `rsyslog` da `pve-fw`, `pve1`, `pve2`).
     - Conseguenza: **zero riconfigurazioni** necessarie su OPNsense, TrueNAS, `mcp-vector`, `vm-h24-mcp`, `homelab-executor` (`collect_h24_metrics.py`), `pve1`/`pve2` (anche se spenti) e rollback `< 30s` (`pct start 103`).
   - **Superamento della Fase 2 Dual-Write di `[[victorialogs-full-stack]]`**:
     - Con un'unica istanza `VictoriaLogs` (`30d`, cap `20GiB`, PVC `25Gi` su `local-sata-bulk`) residente H24 su `talos-fw`, la §5 (*Fase 2 post-32 GB dual-write locale su CT 103*) di `[[victorialogs-full-stack]]` è ufficialmente superata e assorbita: `victorialogs-k8s` (`victorialogs_k8s` in Bifrost) diventa un servizio **H24** attivo in `OFF`, `ECO` e `FULL`.

### 1.2 Pattern Architetturali Attivi Applicati (`wiki/patterns/`)
In conformità a `GEMINI.md` §6 e `[[SCHEMA]]` §1:
- **`[[mcp-secret-projection-pattern]]`**: tutte le nuove credenziali (`bifrost` PG, `ragflow_reader` PG, `pve-exporter` H24, `oauth2-proxy`) sono cifrate in `secrets-sops/*.enc.yaml` e proiettate a runtime senza segreti in chiaro nei `values.yaml` o in Git.
- **`[[hierarchical-automation-alerting-pattern]]`**: preservata integralmente la struttura `procedure_scope.sh` / `trap ERR` / singola notifica root in `lab_mode_{off,eco,full}.sh`.
- **`[[mcp-registry-package-pattern]]`** / pipeline GHCR in-house: `docker/mcp/in-house/ragflow-mcp` (`v1.2.0`) mantiene container immutabile `supergateway` con dipendenza `psycopg[binary]` pinned.

### 1.3 Prevenzione Blind-Spot Critici Identificati dalle SSoT
1. **Allineamento Versione Live Talos/K8s**: `rete.json` e `controlplane-cp-03.yaml` riportano `Talos 1.13.5` / `kubelet v1.36.2`, mentre `controlplane-cp-01.yaml` su disco riporta ancora stringhe `v1.12.0` / `v1.34.1`. Prima di generare `controlplane-fw.yaml` e `worker-pve{1,2}.yaml`, il Gate 1A.0 estrae la `MachineConfig` **live** dai nodi attivi per impedire downgrade accidentali.
2. **CoreDNS in `OFF`/`ECO` (Attenzione: `inlineManifests` solo al bootstrap)**: l'`inlineManifests` `coredns-custom-ha` attuale non tollera `tier=h24:NoSchedule` e usa `requiredDuringSchedulingIgnoredDuringExecution`. Poiché in Talos `cluster.inlineManifests` viene applicato **solo al bootstrap iniziale** e non al join di nuovi CP, oltre ad aggiornare `controlplane-fw.yaml` occorre aggiornare esplicitamente il `Deployment/coredns` live in `kube-system` prima della Fase 1B (toleration `tier=h24:NoSchedule` + `preferredDuringSchedulingIgnoredDuringExecution`) verificando che almeno 1 pod giri su `talos-fw`.
3. **Helper Pod di `local-path-provisioner` e Taint `tier=h24:NoSchedule`**: `helperPod.yaml` in `local-path-config` deve includere `tolerations: [{operator: "Exists"}]`, altrimenti la creazione delle directory PVC su `talos-fw` resterebbe bloccata in `Pending`.
4. **Immutabilità `storage.size` CNPG & Separazione WAL Persistente al Reboot**: poiché `postgres/cluster.yaml` ha già `storage.size: 100Gi` e `walStorage.size: 10Gi`, `spec.storage.size` resta `100Gi` per non invalidare i PVC esistenti. Per isolare fisicamente `PGWAL` sullo Zvol NVMe da `15 GiB` (`/dev/sdc` → `/var/mnt/postgres-wal`) **in modo 100% persistente ai reboot** (senza alcun `mount --bind` effimero in `helperPod`), prima di scalare `instances: 2 → 3` si pre-crea un **`PersistentVolume` statico** (`pv-postgres-main-3-wal`, `storageClassName: local-postgres`, `capacity: 10Gi`, `local.path: /var/mnt/postgres-wal`, `nodeAffinity: talos-fw`, `claimRef: cnpg-system/postgres-main-3-wal`).
5. **Transizione `ECO` tra Parte 1 e Parte 2 (Accesso HTTPS Completo su `.56`)**: finché Parte 2 non migra i container Docker `ECO` di TrueNAS, K8s `Traefik` (`.56` su `talos-fw`) deve servire in `ECO` non solo `jellyfin` (`10.10.20.50:8096`, allineando il nome `jellyfin-external-svc` vs `jellyfin-external-k8s-service`) e `minimserver` (`10.10.20.50:9790`), ma anche **`prowlarr` (`10.10.20.50:9696`) e `qbittorrent` (`10.10.20.50:8080`)** tramite `Service`/`Endpoints` verso `10.10.20.50` in Fase 2.1, così che il VIP `10.10.20.56` sia unico e permanente in **`FULL`, `ECO` e `OFF`** senza `503` (`dozzle.pindaroli.org` resta su `10.10.20.50` in `FULL`/`ECO`).
6. **Endpoint `kubeControllerManager` / `kubeScheduler`, `tdarr-api-adv` e `kubelet.nodeIP` dual-homed**: in `monitoring/vm-stack-values.yaml` gli endpoint statici `.141/.142/.143` passano a `[10.10.20.140]`; in MetalLB `tdarr-api-adv` i `nodeSelectors` passano a `talos-pve1/pve2`; in `controlplane-fw.yaml` si imposta esplicitamente `machine.kubelet.nodeIP.validSubnets: ["10.10.20.0/24"]` affinché `talos-fw` (dual-homed VLAN 20 + VLAN 10) esponga sempre `10.10.20.140` come `InternalIP`.
7. **Adozione Helm di Manifest Loose YAML Preesistenti**: `local-path-storage`, `postgres-main`, `metallb-config`, `oauth2-proxy` e `homepage` sono oggi applicati come manifest loose YAML. Prima del primo `helm upgrade --install` di ciascun Project Chart, occorre escludere `kind: Namespace` dai template Helm ed eseguire il pre-step di **Helm Adoption** (`app.kubernetes.io/managed-by=Helm`, `meta.helm.sh/release-name`, `meta.helm.sh/release-namespace`) per evitare errori bloccanti di ownership metadata.

---

## 2. Mappa Completa dei File da Creare o Modificare

| Categoria | File nel Repository (`k8s-lab`) | Azione | Scopo |
| :--- | :--- | :---: | :--- |
| **Talos IaC** | `talos-config/controlplane-fw.yaml` | **Crea** | MachineConfig `talos-fw` (`10.10.20.140` VLAN 20 + VIP `.55`, `10.10.10.140` VLAN 10, dischi `/dev/sdb` PGDATA, `/dev/sdc` PGWAL, `/dev/sdd` SATA bulk, taint `tier=h24:NoSchedule`, CoreDNS H24-tolerant). |
| **Talos IaC** | `talos-config/worker-pve1.yaml`, `talos-config/worker-pve2.yaml` | **Crea** | MachineConfig Worker puri (`tier=full`) per `VM 1300` (`talos-pve1`, `.141`/`.50.141`) e `VM 2300` (`talos-pve2`, `.142`/`.50.142`) con `/dev/sdb` `/var/mnt/postgres` (`wipe: false`). |
| **Helm Project Chart** | `helm-charts/local-storage/{Chart.yaml,values.yaml,templates/*}` + `postgres/local-storage-values.yaml` | **Crea** | Sostituisce il loose YAML `postgres/local-path-storage.yaml` (Helm-First): `local-path-provisioner` pinnato su `talos-fw`, `helperPod` con toleration universale, `StorageClass` `local-postgres` e `local-sata-bulk`. |
| **Helm Project Chart** | `helm-charts/postgres-cluster/{Chart.yaml,values.yaml,templates/*}` + `postgres/postgres-cluster-values.yaml` + `postgres/operator-values.yaml` | **Crea / Modifica** | Sostituisce i loose YAML `postgres/cluster.yaml` e `postgres/postgres-external.yaml` (Helm-First): CNPG Operator pinnato su `talos-fw`, `postgres-main` (`18.1-standard-trixie` con `pgvector` nativo, `instances: 3` in Parte 1, `minSyncReplicas: 0`, `max_slot_wal_keep_size: "4GB"`, Barman S3 `http://10.10.20.50:3900`, PV statico WAL `talos-fw`, DB `bifrost`/`bifrost_logs`/`ragflow_ro`, ruoli `bifrost`, `ragflow_exporter`, `ragflow_reader`). |
| **Helm MetalLB** | `metallb/values.yaml`, `helm-charts/metallb-config/{Chart.yaml,values.yaml,templates/*}`, `metallb/metallb-config-values.yaml` | **Crea / Modifica** | Toleration `tier=h24:NoSchedule` su `metallb`; separazione pool L2: `h24-vip-pool` (`.56`, `.57` → `talos-fw`), `monitoring-h24-v20-pool` (`.12` → `talos-fw` `eth0`), `monitoring-h24-v10-pool` (`10.10.10.32` → `talos-fw` `eth1`), `workload-vip-pool` (`.58-.60`), `tdarr-api-pool` (`.61` → `talos-pve1/2`). |
| **Helm Core H24** | `traefik/traefik-values.yaml`, `cert-manager/cert-manager-values.yaml`, `helm-charts/oauth2-proxy/*`, `helm-charts/homepage/*` | **Crea / Modifica** | Pinning H24 su `talos-fw` di Traefik (`Deployment` 1 replica, `externalTrafficPolicy: Local`), Cert-Manager (+ webhook), OAuth2-Proxy e Homepage (`external` + `local`) in conformità Helm-First. |
| **Helm Observability** | `monitoring/victoria-logs-values.yaml`, `monitoring/vector-k8s-values.yaml`, `monitoring/vm-stack-values.yaml`, `helm-charts/monitoring-h24/*`, `monitoring/monitoring-h24-values.yaml` | **Crea / Modifica** | `VictoriaLogs 30d` unico migrato su `local-sata-bulk` (`20GiB` cap, zero NFS) su `talos-fw`; `victoria-metrics-operator` su `talos-fw`; nuovo chart `monitoring-h24` (`vmsingle-h24` 14d, `vmagent-h24`, `pve-exporter-h24` con `hostAliases` VLAN 10, `vmauth-h24` `:8427`, `vector-hub` `:6000`/`:5514` su VIP `.12` con `allow-shared-ip` e `10.10.10.32`); endpoint CP `.140`, `vmagent`/`vmsingle-vm`/`grafana`/`vmalert`/`alertmanager` pinnati `tier=full` (spenti in `ECO`/`OFF`) e bonifica SOPS del `bot_token` Telegram in chiaro. |
| **Ansible & Mode Scripts** | `ansible/playbooks/infrastructure/{ensure_compute_on,ensure_compute_off}.yml`, `scripts/infrastructure/{lab_mode_off,lab_mode_eco,lab_mode_full,sync_bifrost_mcp_mode}.sh/.py`, `scripts/network/switch_failover_dns.py` | **Modifica** | `talos-fw` mai spento; `ensure_compute_{on,off}.yml` gestiscono solo i worker `talos-pve1`/`talos-pve2`; rimozione chiamate `orbstack_failover.yml`; DNS/VIP `.56` fisso in `FULL`/`ECO`/`OFF`; promozione `kubernetes`, `talos`, `victorialogs_k8s`, `ragflow` al gruppo Bifrost `h24`. |
| **MCP & RAGFlow PG** | `docker/mcp/{docker-compose.yaml,dynamic.yaml,bifrost/config.json}`, `docker/ragflow-snapshot-exporter/*`, `docker/mcp/in-house/ragflow-mcp/*`, `helm-charts/ragflow/*` | **Modifica** | Allowlist `:9180` estesa a `10.10.20.140/32`; `Bifrost` `config_store` + `logs_store` su Postgres (`10.10.20.57`); `ragflow-snapshot-exporter` (`v1.2.0`) scrittura atomica `pgvector`+`tsvector` su DB `ragflow_ro`; `ragflow-mcp` (`v1.2.0`) backend `postgres` con fallback env `local`. |
| **Secrets SOPS & SSoT** | `secrets-sops/{bifrost-secrets,ragflow-ro-db-secrets,talos-mcp-credentials,hermes-kubeconfig}.enc.yaml`, `rete.json`, `storage.json`, `wiki/entities/*` | **Crea / Modifica** | Credenziali DB SOPS per `bifrost` e `ragflow_ro`, allineamento `talosconfig` endpoint `.140`, aggiornamento SSoT a fine esecuzione. |

---

## 3. Fasi Operative Dettagliate & Gate di Test Bloccanti (`wiki/SCHEMA.md` §12)

> [!CAUTION]
> **Regola Bloccante di Avanzamento**: nessun passo o fase successiva può essere avviato se il relativo **Gate di Verifica** non restituisce `PASS` al 100%. Nessun componente preesistente (`VM 2301`, `CT 103`, `.db.bak`, share NFS `stripe/k8s-victorialogs`, stack OrbStack) viene distrutto in Parte 1.

---

### FASE 0 — Verifica Post-Montaggio 32 GB RAM su `pve-fw`, Tuning ZFS ARC e Drill Restore Isolato `VM 101`

**Prerequisito**: il cluster si trova in modalità **`FULL`** (`pve-fw`, `TrueNAS`, `pve1`, `pve2` accesi e sani) dopo il montaggio fisico dei **32 GB DDR4** su `pve-fw`.

#### Passo 0.1 — Audit Risorse Hardware, Pool ZFS e Backup Recente di `VM 101`
1. Verifica riconoscimento 32 GB RAM, stato pool ZFS (`zfs-nvme`, `zfs-sata`), SMART e quorum Corosync su `pve-fw`:
   ```bash
   ssh -o BatchMode=yes root@192.168.100.2 '
     free -b && free -h &&
     dmidecode -t memory | grep -E "Size:|Speed:|Locator:" &&
     zpool status -x && zpool list zfs-nvme zfs-sata &&
     pvecm status | grep -E "Quorate|Nodes|Total votes"
   '
   ```
2. Esecuzione di un backup `vzdump` fresco di `VM 101` (`mcp-host`) sullo storage locale SATA (`local-sata-dump`, indipendente da TrueNAS):
   ```bash
   ssh -o BatchMode=yes root@192.168.100.2 '
     vzdump 101 --storage local-sata-dump --mode snapshot --compress zstd --notes-template "pre-elastic-k8s-part1"
   '
   ```

#### Passo 0.2 — Tuning Persistente `zfs_arc_max=2G` su `pve-fw`
Con 32 GB di RAM e due pool ZFS locali attivi (`zfs-nvme` + `zfs-sata`), innalzare `zfs_arc_max` da `1 GiB` a **`2 GiB` (`2147483648` byte)** in modo live e persistente (senza reboot):
```bash
ssh -o BatchMode=yes root@192.168.100.2 '
  echo "options zfs zfs_arc_max=2147483648" > /etc/modprobe.d/zfs.conf &&
  echo 2147483648 > /sys/module/zfs/parameters/zfs_arc_max &&
  update-initramfs -u -k all &&
  cat /sys/module/zfs/parameters/zfs_arc_max
'
```

#### Passo 0.3 — Drill di Restore Isolato di `VM 101` (`VM 9101`, `link_down=1`, `onboot=0`)
Validare l'integrità reale del backup di `VM 101` ripristinandolo in una VM temporanea **`9101`** con scheda di rete **fisicamente scollegata (`link_down=1`)** per impedire qualsiasi conflitto IP `10.10.20.10` con `VM 101` in produzione:
```bash
ssh -o BatchMode=yes root@192.168.100.2 '
  LATEST_VMA=$(ls -1t /zfs-sata/vzdump/dump/vzdump-qemu-101-*.vma.zst | head -n1) &&
  qmrestore "$LATEST_VMA" 9101 --storage local-zfs-sata --unique 1 &&
  qm set 9101 --onboot 0 --name mcp-host-drill --net0 "virtio,bridge=vmbr1,tag=20,link_down=1" &&
  qm config 9101 | grep -E "^(name|onboot|net0):" &&
  qm start 9101 &&
  for i in $(seq 1 24); do qm agent 9101 ping >/dev/null 2>&1 && break; sleep 3; done &&
  qm agent 9101 ping &&
  qm guest exec 9101 -- bash -c "ip link show; docker ps --format \"{{.Names}}:{{.Status}}\" | head -n 10" &&
  qm stop 9101 && qm destroy 9101 --purge 1
'
```

#### 🛑 Gate Bloccante Fase 0 (PASS / FAIL)
- **`MemTotal`**: `≥ 33000000000` byte (~`31.2+ GiB` visibili da `free -b`).
- **ZFS & ARC**: `zpool status -x` → `all pools are healthy`; `/sys/module/zfs/parameters/zfs_arc_max` == `2147483648`; spazio libero `zfs-nvme` `≥ 350 GiB`, `zfs-sata` `≥ 1.3 TiB`.
- **Drill Restore `VM 9101`**: `qm config 9101` mostra `link_down=1` e `onboot: 0` **prima** di `qm start 9101`; `qemu-guest-agent` risponde dentro `VM 9101` con demone Docker integro, zero perdita di pacchetti su `10.10.20.10` (`VM 101` live), e `VM 9101` rimossa pulitamente a fine drill.
- **Rollback Fase 0 (`< 30s`)**: `echo 1073741824 > /sys/module/zfs/parameters/zfs_arc_max` e ripristino `/etc/modprobe.d/zfs.conf`; `qm destroy 9101 --purge 1` se ancora presente.

---

### FASE 1A — Canary 3-CP HA Reversibile (`talos-fw` + `postgres-main` Primary su `pve-fw`)

**Strategia Zero-Regret**: `VM 2301` (`talos-cp-03`) viene solo fermata e sostituita nel quorum `3-CP` da `VM 104` (`talos-fw`), mantenendo l'intero cluster in **3-CP HA** mentre validiamo sotto stress `etcd`, `postgres-main` Primary e la latenza di `OPNsense` su `i3-12100`.

#### Passo 1A.0 — Ispezione Versioni Live Talos/K8s, Snapshot `etcd` e Backup Velero
1. Estrarre le esatte immagini/versioni **live** (`installer`, `kubelet`, `apiserver`, `controllerManager`, `scheduler`, `proxy`, `etcd`, `coredns`) e creare uno snapshot `etcd`:
   ```bash
   export TALOSCONFIG=talos-config/talosconfig
   talosctl -n 10.10.20.141 get mc v1alpha1 -o yaml > /tmp/live-cp01-mc.yaml
   grep -E "image:|version:" /tmp/live-cp01-mc.yaml
   talosctl -n 10.10.20.141 etcd snapshot talos-config/backups/etcd-pre-part1-$(date +%Y%m%d-%H%M).db
   talosctl -n 10.10.20.141 etcd status
   ```
2. Verificare allineamento versioni: generare `talos-config/controlplane-fw.yaml` clonando esattamente la PKI, il `cluster.secret`, i `certSANs` (`10.10.20.55`, `10.10.20.140`) e le versioni immagini live rilevate dal cluster (portando tutti i nodi alla medesima release Talos/K8s live), con:
   - `machine.network.hostname: talos-fw`
   - `machine.kubelet.nodeIP.validSubnets: ["10.10.20.0/24"]` *(garantisce `InternalIP == 10.10.20.140` su nodo dual-homed)*
   - `eth0`: `10.10.20.140/24`, gw `10.10.20.1`, `vip.ip: 10.10.20.55`
   - `eth1`: `10.10.10.140/24` (nessun gateway, L2 VLAN 10)
   - `machine.disks`:
     - `/dev/sdb` → `/var/mnt/postgres`
     - `/dev/sdc` → `/var/mnt/postgres-wal`
     - `/dev/sdd` → `/var/mnt/sata-bulk`
   - `machine.nodeLabels`: `tier: h24`, `node.kubernetes.io/exclude-from-external-load-balancers: ""`
   - `machine.nodeTaints`: `tier: h24:NoSchedule`
   - `cluster.inlineManifests[coredns-custom-ha]`: aggiunta toleration `tier=h24:NoSchedule` e passaggio anti-affinity a `preferredDuringSchedulingIgnoredDuringExecution`.

#### Passo 1A.1 — Tuning `volblocksize` Pool ZFS e Creazione `VM 104` (`talos-fw`) su `pve-fw`
1. Impostare `blocksize` per storage Proxmox prima dell'allocazione degli Zvol (`16k` su `local-zfs-nvme`, `64k` su `local-zfs-sata`) e creare `VM 104` con pesi CPU rigorosi (`cpuunits=1024` vs `VM 100 OPNsense` `4096`):
   ```bash
   ssh -o BatchMode=yes root@192.168.100.2 '
     qm config 100 | grep -E "cpuunits|cores|memory" &&
     pvesm set local-zfs-nvme --blocksize 16k &&
     pvesm set local-zfs-sata --blocksize 64k &&
     qm create 104 \
       --name talos-fw \
       --ostype l26 \
       --machine q35 \
       --bios ovmf \
       --efidisk0 local-zfs-nvme:1,efitype=4m,pre-enrolled-keys=0 \
       --cpu host \
       --sockets 1 \
       --cores 4 \
       --cpuunits 1024 \
       --memory 16384 \
       --balloon 0 \
       --scsihw virtio-scsi-single \
       --scsi0 local-zfs-nvme:35,discard=on,iothread=1,ssd=1 \
       --scsi1 local-zfs-nvme:60,discard=on,iothread=1,ssd=1 \
       --scsi2 local-zfs-nvme:15,discard=on,iothread=1,ssd=1 \
       --scsi3 local-zfs-sata:120,discard=on,iothread=1,ssd=1 \
       --net0 virtio,bridge=vmbr1,tag=20,queues=4 \
       --net1 virtio,bridge=vmbr1,tag=10,queues=2 \
       --onboot 1 \
       --startup "order=3,up=15" \
       --agent enabled=1
   '
   ```
2. Verifica immediata delle proprietà ZFS reali sugli Zvol creati:
   ```bash
   ssh -o BatchMode=yes root@192.168.100.2 '
     zfs get volblocksize,compression,volsize zfs-nvme/vm-104-disk-1 zfs-nvme/vm-104-disk-2 zfs-nvme/vm-104-disk-3 zfs-sata/vm-104-disk-0
   '
   ```
   *(Criterio: `16K` + `lz4` su tutti gli Zvol `zfs-nvme`, `64K` + `lz4` sullo Zvol `zfs-sata`, `PROXMOX HA` disabilitato in conformità a `[[Talos_Cluster]]` §5).*

#### Passo 1A.2 — Stop Conservativo `VM 2301` (`talos-cp-03`) e Join di `talos-fw` nel Quorum `3-CP`
1. Rimozione pulita di `talos-cp-03` da `etcd` e spegnimento conservativo di `VM 2301` (disco lasciato intatto su `pve2` con `onboot=0`):
   ```bash
   kubectl drain talos-cp-03 --ignore-daemonsets --delete-emptydir-data
   talosctl -n 10.10.20.143 etcd leave
   talosctl -n 10.10.20.141 etcd members   # Deve mostrare 2 membri sani: cp-01 e cp-02
   talosctl -n 10.10.20.143 shutdown --wait=true
   ssh -o BatchMode=yes root@10.10.10.21 'qm set 2301 --onboot 0 && qm status 2301'
   kubectl delete node talos-cp-03
   ```
2. Boot di `VM 104` da ISO Talos Factory (stessa versione live rilevata al Passo 1A.0) e applicazione di `talos-config/controlplane-fw.yaml`:
   ```bash
   # Aggancio ISO Talos in cache locale su pve-fw -> boot maintenance -> apply-config --insecure
   talosctl apply-config --insecure -n <IP_DHCP_TEMP_O_CONSOLE> -f talos-config/controlplane-fw.yaml
   ```
3. Rimozione CD-ROM ISO da `VM 104`, verifica join `etcd` (`3/3` membri: `cp-01`, `cp-02`, `talos-fw`), verifica `InternalIP == 10.10.20.140` e stato `Ready` del nodo `talos-fw` con taint `tier=h24:NoSchedule`:
   ```bash
   ssh -o BatchMode=yes root@192.168.100.2 'qm set 104 --ide2 none,media=cdrom'
   talosctl -n 10.10.20.140 health --wait-timeout 5m
   talosctl -n 10.10.20.141 etcd members
   kubectl get node talos-fw -o custom-columns=NAME:.metadata.name,IP:.status.addresses[0].address,STATUS:.status.conditions[-1].type,TAINTS:.spec.taints
   ```
4. **Aggiornamento Live `Deployment/coredns` (obbligatorio perché `inlineManifests` vale solo al bootstrap)**: aggiungere la toleration `tier=h24:NoSchedule` e cambiare `podAntiAffinity` in `preferredDuringSchedulingIgnoredDuringExecution` sul `Deployment/coredns` in `kube-system`, verificando che almeno 1 replica `coredns` sia `Running` su `talos-fw`:
   ```bash
   kubectl get pod -n kube-system -l k8s-app=kube-dns -o wide   # Almeno 1 pod Running su talos-fw
   ```

#### Passo 1A.3 — Adozione Helm `local-storage` e `cnpg` + PV Statico WAL + Promozione `postgres-main` su `talos-fw`
1. **Pre-step Helm Adoption (senza distruggere oggetti esistenti)**: escludere `kind: Namespace` dai Project Chart e marcare gli oggetti preesistenti (ServiceAccount, ClusterRole/Binding, Deployment, ConfigMap, StorageClass in `local-path-storage`; Cluster `postgres-main` e Service `postgres-main-external` in `cnpg-system`) con `app.kubernetes.io/managed-by=Helm` e le annotation `meta.helm.sh/release-name` / `meta.helm.sh/release-namespace`, validando con `helm upgrade --install --dry-run`.
2. Adottare `local-path-storage` tramite Project Chart `helm-charts/local-storage` (`v0.1.0`), pinnando `local-path-provisioner` su `talos-fw`, abilitando `tolerations: [{operator: Exists}]` in `helperPod.yaml` e creando `StorageClass` `local-sata-bulk` (`/var/mnt/sata-bulk` su `talos-fw`) accanto a `local-postgres` (`/var/mnt/postgres`):
   ```bash
   helm upgrade --install local-storage ./helm-charts/local-storage \
     -n local-path-storage -f postgres/local-storage-values.yaml
   ```
3. Aggiornare `cnpg` operator (`postgres/operator-values.yaml`) pinnandolo su `talos-fw`, **pre-creare** tramite `helm-charts/postgres-cluster` (`v0.1.0`) il **`PersistentVolume` statico** `pv-postgres-main-3-wal` (`storageClassName: local-postgres`, `capacity: 10Gi`, `accessModes: [ReadWriteOnce]`, `reclaimPolicy: Retain`, `local.path: /var/mnt/postgres-wal`, `nodeAffinity: kubernetes.io/hostname=talos-fw`, `claimRef: {namespace: cnpg-system, name: postgres-main-3-wal}` — 100% persistente ai reboot senza bind-mount effimeri), e scalare `Cluster/postgres-main` a `instances: 3` (con toleration `tier=h24:NoSchedule` affinché `postgres-main-3` atterri su `talos-fw` grazie a `enablePodAntiAffinity: true`):
   ```bash
   helm upgrade --install cnpg cnpg/cloudnative-pg -n cnpg-system -f postgres/operator-values.yaml
   helm upgrade --install postgres-main ./helm-charts/postgres-cluster \
     -n cnpg-system -f postgres/postgres-cluster-values.yaml
   ```
3. Attendere completamento `pg_basebackup` e streaming di `postgres-main-3` su `talos-fw`, quindi promuovere `postgres-main-3` a **Primary**:
   ```bash
   kubectl wait --for=condition=Ready pod/postgres-main-3 -n cnpg-system --timeout=600s
   kubectl cnpg status postgres-main -n cnpg-system
   kubectl cnpg promote postgres-main postgres-main-3 -n cnpg-system
   ```

#### 🛑 Gate Bloccante Fase 1A — Stress Test DB + Protezione Jitter `OPNsense` (`< 1 ms`)
Eseguire in contemporanea un benchmark `pgbench` in scrittura (`60 secondi`, 4 client) su `postgres-main` Primary (`talos-fw`) mentre si misura da Mac Studio il ping ad alta frequenza (`100 pacchetti`, intervallo `0.2s`) verso il gateway L3 di `OPNsense` (`10.10.20.1`):
```bash
# Terminale / Background: misura latenza e jitter OPNsense durante stress I/O + CPU su talos-fw
ping -i 0.2 -c 150 10.10.20.1 > /tmp/opnsense_jitter_gate1a.txt &
PING_PID=$!

kubectl exec -n cnpg-system -c postgres postgres-main-3 -- bash -c '
  psql -U postgres -c "CREATE DATABASE pgbench_gate;" &&
  pgbench -U postgres -i -s 10 pgbench_gate &&
  pgbench -U postgres -c 4 -j 2 -T 25 pgbench_gate &&
  psql -U postgres -c "DROP DATABASE pgbench_gate;"
'
wait $PING_PID
tail -n 5 /tmp/opnsense_jitter_gate1a.txt
```
- **Criteri Oggettivi PASS**:
  - `0.0% packet loss` verso `10.10.20.1`, RTT medio **`< 1.0 ms`** e `stddev` **`< 1.0 ms`**.
  - `talosctl -n 10.10.20.140 etcd status` sano con DB latency `< 10 ms`; `kubectl cnpg status postgres-main -n cnpg-system` → `Cluster in healthy state`, `postgres-main-3` (`talos-fw`) = `Primary`, `2` repliche streaming con `0 B` replication lag.
  - Verifica mount separati su `talos-fw`: `PGDATA` su `/dev/sdb` (`60G`) e `PGWAL` su `/dev/sdc` (`15G`).
- **Rollback Fase 1A (`< 60s`)**:
  ```bash
  kubectl cnpg promote postgres-main postgres-main-1 -n cnpg-system
  # Riduci instances: 2 via helm upgrade, rimuovi talos-fw da etcd e riaccendi VM 2301 (cp-03):
  talosctl -n 10.10.20.140 etcd leave
  ssh -o BatchMode=yes root@192.168.100.2 'qm stop 104 && qm set 104 --onboot 0'
  ssh -o BatchMode=yes root@10.10.10.21 'qm set 2301 --onboot 1 && qm start 2301'
  ```

---

### FASE 1B — Conversione a `1-CP H24` + `2 Worker tier=full`, Tuning WAL/S3 e Gate Spegnimento Rack Compute

#### Passo 1B.1 — Allineamento Barman S3 (`10.10.20.50:3900`), `max_slot_wal_keep_size: "4GB"` e `talosconfig`
1. Aggiornare `postgres/postgres-cluster-values.yaml` e applicare via `helm upgrade`:
   - `postgresql.parameters.max_slot_wal_keep_size: "4GB"` e `min_sync_replicas` / `minSyncReplicas: 0` (impedisce il blocco delle scritture o la saturazione dello Zvol WAL quando i worker sono spenti).
   - `backup.barmanObjectStore.endpointURL: "http://10.10.20.50:3900"` (raggiungibile a 10 Gbps diretti su `pve-fw nic3 ↔ TrueNAS enp1s0f1np1` anche con `pve2` spento in `ECO`!).
   ```bash
   helm upgrade --install postgres-main ./helm-charts/postgres-cluster \
     -n cnpg-system -f postgres/postgres-cluster-values.yaml
   kubectl cnpg backup postgres-main -n cnpg-system --method barmanObjectStore
   ```
   *(Verifica: `kubectl exec -n cnpg-system postgres-main-3 -- psql -U postgres -tAc "SHOW max_slot_wal_keep_size;"` == `4GB` e `barman-cloud-check-wal-archive` `OK` su `10.10.20.50:3900`).*
2. Aggiornare gli `endpoints` di `talosconfig` a **`10.10.20.140`** (`talos-fw`) in:
   - `talos-config/talosconfig` (Mac Studio)
   - `secrets-sops/talos-mcp-credentials.enc.yaml` e `/opt/mcp-fleet/talos/talosconfig` su `VM 101` (`docker restart mcp-talos hermes-main`).
3. Configurare il backup automatico orario di `etcd` (`talosctl etcd snapshot`) su `zfs-sata` (`/zfs-sata/vzdump/etcd-snapshots`, retention 72 snapshot) per garantire RPO `≤ 1h` e RTO `< 10 min` sul single-CP.
4. **Anticipo MetalLB H24 su `talos-fw` (prerequisito per VIP `.57` nel Gate 1B)**: aggiornare `metallb/values.yaml` aggiungendo toleration `tier=h24:NoSchedule` a `speaker` e `controller` (pinnando `controller` su `talos-fw`) e adottare via Helm `helm-charts/metallb-config` (`v0.1.0`, previo Helm Adoption delle risorse in `metallb-system`) il pool `h24-vip-pool` (`10.10.20.56/32`, `10.10.20.57/32` → `L2Advertisement` su `eth0`, `nodeSelectors: [talos-fw]`), verificando che lo speaker su `talos-fw` sia `Ready` e annunci `.57` prima di spegnere `pve1`/`pve2`.

#### Passo 1B.2 — Riduzione Quorum `etcd` a `1/1` (`talos-fw`) e Snapshot Pre-Conversione Proxmox
1. Verificare che almeno 1 pod `coredns` e 1 pod `metallb-speaker` girino su `talos-fw`, creare snapshot hypervisor pre-modifica di `VM 2300` e `VM 1300` (`qm snapshot 2300 pre-worker --vmstate 0` su `pve2`, `qm snapshot 1300 pre-worker --vmstate 0` su `pve1`, previa verifica supporto thin LVM), quindi rimuovere ordinatamente `talos-cp-02` e poi `talos-cp-01` da `etcd` (uno alla volta, verificando la salute del quorum ad ogni passo!):
   ```bash
   # 1. Rimozione cp-02 da etcd (quorum passa da 3 -> 2)
   kubectl drain talos-cp-02 --ignore-daemonsets --delete-emptydir-data --timeout=120s
   talosctl -n 10.10.20.142 -e 10.10.20.140 etcd leave
   talosctl -n 10.10.20.140 -e 10.10.20.140 etcd members   # Verifica 2 membri: cp-01 + talos-fw
   kubectl get nodes                                        # API .55:6443 deve rispondere!

   # 2. Rimozione cp-01 da etcd (quorum passa da 2 -> 1/1 su talos-fw!)
   kubectl drain talos-cp-01 --ignore-daemonsets --delete-emptydir-data --timeout=120s
   talosctl -n 10.10.20.141 -e 10.10.20.140 etcd leave
   talosctl -n 10.10.20.140 -e 10.10.20.140 etcd members   # Verifica 1 unico membro leader: talos-fw
   kubectl get --raw='/readyz'                              # Deve restituire "ok" via VIP 10.10.20.55:6443
   ```

#### Passo 1B.3 — Riconversione In-Place di `VM 2300` (`talos-pve2`) e `VM 1300` (`talos-pve1`) in Worker `tier=full`
Per **ciascuna** delle due VM (`2300` su `pve2`, poi `1300` su `pve1`), applicare la procedura a **protezione fisica del disco PostgreSQL `/dev/sdb`**:
1. Spegnere la VM Talos, annotare la stringa esatta del volume `scsi1` (`PGDATA`) e **sganciarlo temporaneamente in `unused0`** (`qm set <vmid> --delete scsi1`, zero perdita dati), creando inoltre backup della config VM:
   ```bash
   # Esempio per VM 2300 su pve2 (ripetuto identico per VM 1300 su pve1):
   talosctl -n 10.10.20.142 -e 10.10.20.140 shutdown --wait=true
   ssh -o BatchMode=yes root@10.10.10.21 '
     cp /etc/pve/qemu-server/2300.conf /root/2300.conf.pre-worker.bak &&
     SCSI1_VOL=$(qm config 2300 | awk "/^scsi1:/ {print \$2}" | cut -d, -f1) &&
     echo "$SCSI1_VOL" > /root/2300.scsi1.txt &&
     qm set 2300 --delete scsi1 &&
     qm set 2300 --memory 57344
   '
   ```
   *(Nota RAM: con `VM 2301` spenta su `pve2`, `VM 2300` sale a `56 GiB` = `57344 MiB`; `VM 1300` resta a `28 GiB` = `28672 MiB`).*
2. Avviare la VM da ISO Talos (o eseguire wipe del solo `scsi0`), applicare `talos-config/worker-pve2.yaml` (`hostname: talos-pve2`, `type: worker`, `nodeLabels: {tier: full}`, `eth0: 10.10.20.142/24`, `eth1: 10.10.50.142/24 mtu 9000`, `disks: [/dev/sdb -> /var/mnt/postgres]`), spegnere brevemente, **riagganciare `scsi1`** usando il volume ID esatto salvato in `/root/2300.scsi1.txt` (evitando l'assunzione fragile `unused0`) e riavviare:
   ```bash
   ssh -o BatchMode=yes root@10.10.10.21 '
     SCSI1_VOL=$(cat /root/2300.scsi1.txt) &&
     qm set 2300 --scsi1 "${SCSI1_VOL},discard=on,iothread=1,ssd=1" --ide2 none,media=cdrom &&
     qm start 2300
   '
   ```
3. Rimuovere i vecchi oggetti `Node` (`talos-cp-02`, `talos-cp-01`), rigenerare in modo nativo e dichiarativo le 2 repliche CNPG su `talos-pve1` e `talos-pve2` tramite `kubectl cnpg destroy` (CNPG ricrea automaticamente PV/PVC `PGDATA` + `-wal` su `local-postgres` e sincronizza via `pg_basebackup` 10G dal Primary `postgres-main-3` su `talos-fw`, senza toccare il campo immutabile `PV.spec.nodeAffinity`), e aggiornare `metallb-config` (`tdarr-api-adv` → `talos-pve1`, `talos-pve2`):
   ```bash
   kubectl delete node talos-cp-02 talos-cp-01
   kubectl uncordon talos-pve1 talos-pve2
   kubectl cnpg destroy postgres-main 1 -n cnpg-system
   kubectl cnpg destroy postgres-main 2 -n cnpg-system
   kubectl wait --for=condition=Ready pod -n cnpg-system -l cnpg.io/cluster=postgres-main --timeout=300s
   kubectl cnpg status postgres-main -n cnpg-system
   ```

#### Passo 1B.4 — Adeguamento `ensure_compute_on.yml` e `ensure_compute_off.yml`
Aggiornare i due playbook Ansible affinché **`talos-fw` (`pve-fw`) non venga mai cordonato né spento**:
- **`ansible/playbooks/infrastructure/ensure_compute_on.yml`**:
  - `talos_vms_map`: solo `VM 1300` (`talos-pve1` su `10.10.10.11`) e `VM 2300` (`talos-pve2` su `10.10.10.21`) — rimossa `VM 2301`.
  - `talos_nodes`: solo `10.10.20.141` e `10.10.20.142`.
  - Sync Barrier & `kubectl uncordon`: attende `talos-pve1:Ready=True` e `talos-pve2:Ready=True` (verificando che `talos-fw:Ready=True` sia già attivo) ed esegue `kubectl uncordon talos-pve1 talos-pve2`.
  - Gate 5.2 (`postgres-main` healthy): estendere il timeout da `15×5s` a **`36×5s` (`180s`)** per assorbire il catch-up WAL delle repliche dopo lunghi periodi in `OFF`.
- **`ansible/playbooks/infrastructure/ensure_compute_off.yml`**:
  - **Probe di Idempotenza aggiornato**: non sondare più `10.10.20.55:6443` (ora sempre ONLINE su `talos-fw`!), bensì le porte API Talos dei soli worker (`10.10.20.141:50000` e `10.10.20.142:50000` → `workers_any_online`), così che `ECO → OFF` sia 100% idempotente senza notifiche spurie.
  - **Pre-check Primary CNPG (anti-data-loss)**: verificare che il pod `cnpg.io/instanceRole=primary` di `postgres-main` giri su `talos-fw`; in caso contrario eseguire `kubectl cnpg promote postgres-main <pod-su-talos-fw> -n cnpg-system` e attendere il completamento dello switchover **prima** del cordon/shutdown dei worker.
  - `kubectl cordon talos-pve1 talos-pve2` (escludendo tassativamente `talos-fw`!).
  - Esegue `CHECKPOINT;` sul Primary `postgres-main` (su `talos-fw`) + `talosctl shutdown --nodes 10.10.20.141,10.10.20.142 --endpoints 10.10.20.140 --force --wait=false`.
  - Gate 1.1–1.3: attende chiusura `:50000` su `.141` e `.142`, e **verifica al contrario che `10.10.20.55:6443` (K8s API VIP) e `10.10.20.56:443` (Traefik VIP, da Fase 2) restino `started` (ONLINE)**!
  - Spegne via ACPI `pve2` e `pve1` (`pve-fw` escluso).

#### 🛑 Gate Bloccante Fase 1B — Test Reale di Spegnimento Fisico `pve1` + `pve2`
Eseguire `ensure_compute_off.yml` spegnendo fisicamente `pve1` e `pve2`, testare scritture live K8s + Postgres sul solo `pve-fw`, e riaccendere con `ensure_compute_on.yml`:
```bash
ansible-playbook -i ansible/inventory.ini ansible/playbooks/infrastructure/ensure_compute_off.yml

# Con pve1 e pve2 FISICAMENTE SPENTI:
kubectl get nodes
talosctl -n 10.10.20.140 -e 10.10.20.140 etcd status
kubectl exec -n cnpg-system -c postgres postgres-main-3 -- \
  psql -U postgres -c "CREATE TABLE IF NOT EXISTS h24_smoke(ts timestamptz); INSERT INTO h24_smoke VALUES (now()); SELECT count(*) FROM h24_smoke;"

# Riaccensione compute e verifica catch-up streaming repliche:
ansible-playbook -i ansible/inventory.ini ansible/playbooks/infrastructure/ensure_compute_on.yml
kubectl cnpg status postgres-main -n cnpg-system
```
- **Criteri Oggettivi PASS**:
  - Con `10.10.10.11` (`pve1`) e `10.10.10.21` (`pve2`) spenti (`SSH :22` chiusa), `https://10.10.20.55:6443/readyz` risponde `ok`, `CoreDNS` su `talos-fw` risolve `kubernetes.default.svc.cluster.local`, e `INSERT` SQL su `10.10.20.57:5432` / `postgres-main-3` completa in `< 10 ms`.
  - Alla riaccensione con `ensure_compute_on.yml`, `talos-pve1` e `talos-pve2` tornano `Ready` e `postgres-main-1`/`postgres-main-2` riagganciano lo streaming da `postgres-main-3` con `0 B` lag (leggendo la riga inserita in `h24_smoke`).
- **Rollback Fase 1B (`~2–3 min` riavvio compute / `10–15 min` revert completo a 3-CP)**:
  - Per il solo test di spegnimento compute: `ensure_compute_on.yml` riporta online `pve1` e `pve2` in ~2–3 minuti.
  - Per un revert completo alla topologia 3-CP post-conversione: ripristinare gli snapshot Proxmox `pre-worker` su `VM 1300`/`2300`, riavviare `VM 2301` (`talos-cp-03`) e ripristinare lo snapshot `etcd-pre-part1-*.db` (RTO reale **10–15 minuti**; i dati `scsi1` PGDATA sono sempre preservati).

---

### FASE 2 — Pinning Ingress H24, Unico `VictoriaLogs 30d` su SATA, Cutover `CT 103` e Fine OrbStack

*(Eseguita con il cluster in `FULL` prima del Gate finale `lab_mode_off` reale).*

#### Passo 2.1 — Completamento MetalLB Multi-Pool H24 & Pinning Core Ingress (`Traefik`, `Cert-Manager`, `OAuth2-Proxy`, `Homepage`)
1. **MetalLB (`helm-charts/metallb-config` `v0.1.0`)**:
   - Estendere la configurazione MetalLB (già tollerante a `tier=h24:NoSchedule` con `h24-vip-pool` `.56`/`.57` dalla Fase 1B) aggiungendo:
     - `monitoring-h24-v20-pool` (`10.10.20.12/32`, `autoAssign: false`) → `L2Advertisement` su `eth0`, `nodeSelectors: [talos-fw]`.
     - `monitoring-h24-v10-pool` (`10.10.10.32/32`, `autoAssign: false`) → `L2Advertisement` su `eth1`, `nodeSelectors: [talos-fw]`.
     - `workload-vip-pool` (`10.10.20.58-10.10.20.60`) + `tdarr-api-pool` (`10.10.20.61/32` → `talos-pve1`, `talos-pve2`).
2. **Traefik (`traefik/traefik-values.yaml`) + Continuità `ECO` Transitoria (`prowlarr`, `qbittorrent`, `jellyfin`, `minimserver`)**:
   - Convertire `deployment.kind` da `DaemonSet` a `Deployment` (`replicas: 1`) pinnato su `talos-fw` (`nodeSelector: {kubernetes.io/hostname: talos-fw}`, tolerations `tier=h24:NoSchedule` + `control-plane:NoSchedule`), mantenendo `externalTrafficPolicy: Local` (poiché sia lo speaker L2 di `.56` sia il pod Traefik risiedono su `talos-fw`, l'IP sorgente reale LAN/WireGuard è preservato al 100% senza salti inter-nodo).
   - Verificare e allineare nel namespace `arr` gli `Endpoints` esterni verso `10.10.20.50` per **tutti** i servizi `ECO` (inclusi `jellyfin` allineando il nome `jellyfin-external-svc`/`jellyfin-external-k8s-service`, `minimserver` `:9790`, **`prowlarr` `:9696`** e **`qbittorrent` `:8080`**), così che `https://{jellyfin,minimserver,prowlarr,qbittorrent}.pindaroli.org` rispondano sempre su VIP `.56` anche in modalità `ECO` durante la finestra tra Parte 1 e Parte 2.
3. **Cert-Manager, OAuth2-Proxy e Homepage (Helm-First su `talos-fw` con Pre-step Helm Adoption)**:
   - Pinnare `cert-manager`, `cainjector` e `webhook` su `talos-fw` (`cert-manager/cert-manager-values.yaml`).
   - Adottare (previo tagging Helm ownership, escludendo `kind: Namespace`) `oauth2-proxy` (`helm-charts/oauth2-proxy` `v0.1.0`, segreto SOPS `secrets-sops/oauth2-proxy.enc.yaml`) e `homepage` (`helm-charts/homepage` `v0.1.0`, deployment `homepage` + `homepage-local`) con `nodeSelector: {kubernetes.io/hostname: talos-fw}` e toleration `tier=h24:NoSchedule`.

#### Passo 2.2 — Migrazione Unico `VictoriaLogs 30d` su Zvol SATA (`local-sata-bulk`) e Allineamento `vm-stack`
1. **Migrazione `VictoriaLogs` da NFS a Zvol SATA (`monitoring/victoria-logs-values.yaml`)**:
   - Scalare temporaneamente `vlogs` a `0` repliche per chiudere i file part in modo consistente, sincronizzare lo storico esistente da `/mnt/stripe/k8s-victorialogs` (lasciando la sorgente NFS intatta per rollback) sul nuovo PVC `local-sata-bulk` (`25Gi`, `/var/mnt/sata-bulk` su `talos-fw`), e aggiornare `victoria-logs-values.yaml`:
     - `storageClassName: local-sata-bulk`, `size: 25Gi`, `retentionPeriod: "30d"`, `retentionDiskSpaceUsage: "20GiB"`.
     - `nodeSelector: {kubernetes.io/hostname: talos-fw}`, tolerations `tier=h24:NoSchedule` + `control-plane:NoSchedule`.
     - Rimozione della `StorageClass` `csi-nfs-victorialogs` da `extraObjects` (**zero dipendenze NFS su `talos-fw`**); mantenere temporaneamente la regola `POST /insert/` su `vlogs-internal` fino alla Fase 5 per preservare il rollback `< 30s` su `CT 103`.
   ```bash
   helm upgrade --install victoria-logs vm/victoria-logs-single \
     -n monitoring -f monitoring/victoria-logs-values.yaml
   ```
2. **Aggiornamento `vector-agent` (`monitoring/vector-k8s-values.yaml`) e `victoria-monitoring` (`monitoring/vm-stack-values.yaml`)**:
   - Aggiungere toleration `tier=h24:NoSchedule` a `vector-agent` e `prometheus-node-exporter`.
   - Pinnare `victoria-metrics-operator` e `kube-state-metrics` su `talos-fw` (H24), mentre **`vmagent` (`vm-stack`), `vmsingle-vm` (30d NFS), `grafana` (NFS), `vmalert` e `alertmanager`** vengono tutti vincolati a `nodeAffinity: tier=full` (evitando tentativi di mount NFS o buffer inutili su `talos-fw`; essendo `vmalert`/`alertmanager` spenti in `ECO`/`OFF`, non servono regole di inibizione ad-hoc oltre al `for: 5m` standard).
   - Aggiornare `kubeControllerManager.endpoints` e `kubeScheduler.endpoints` in `monitoring/vm-stack-values.yaml` da `[.141, .142, .143]` a **`[10.10.20.140]`**, e cogliere l'occasione per spostare in SOPS il `bot_token` Telegram oggi in chiaro in `monitoring/vm-stack-values.yaml:210`.

#### Passo 2.3 — Deploy `monitoring-h24` su `talos-fw` e Cutover Atomico di `CT 103` (`10.10.20.12` / `10.10.10.32`)
1. **Pre-autorizzazione IP Nodo `talos-fw` (`10.10.20.140/32`) su `:9180`**:
   - Aggiungere `"10.10.20.140/32"` accanto a `"10.10.20.12/32"` in `docker/mcp/dynamic.yaml` (`cadvisor-allowlist`) e `docker/truenas/traefik/dynamic.yaml` (hot-reload immediato di Traefik su `VM 101` e `TrueNAS`, zero restart container).
2. **Pre-deploy Pod `monitoring-h24` su `talos-fw` (senza ancora attivare i Service LoadBalancer `.12` e `.32`)**:
   - Proiettare il secret K8s `monitoring-h24-secrets` in `monitoring` da `secrets-sops/pve-fw-monitoring-ro.enc.yaml` + `/etc/pve/pve-root-ca.pem`.
   - Installare `helm-charts/monitoring-h24` (`v0.1.0`, `monitoring/monitoring-h24-values.yaml`, `enableLoadBalancers: false`), avviando su `talos-fw` (`local-sata-bulk`):
     - `vmsingle-h24` (`14d` retention, PVC `15Gi` su `local-sata-bulk`, `-memory.allowedBytes=320MB`) + sidecar `vmauth-h24` (`:8427`, Bearer Token RO identico a `CT 103`, proxy verso `127.0.0.1:8428`).
     - `pve-exporter-h24` (`127.0.0.1:9221`, scraping `pve-fw`, `pve1`, `pve2` via `eth1` VLAN 10 `10.10.10.140` L2-direct) con **`spec.hostAliases`** obbligatorio (`10.10.10.31 pve-fw.pindaroli.org`, `10.10.10.11 pve1.pindaroli.org`, `10.10.10.21 pve2.pindaroli.org`) per la validazione TLS SAN contro `pve-root-ca.pem`.
     - `vmagent-h24` (scrape `10.10.20.50:9180` `/metrics` + `/node-metrics`, `10.10.20.10:9180` `/metrics`, `pve-exporter-h24`; dual-write in-cluster verso `http://vmsingle-h24:8428/api/v1/write` e `http://vmsingle-vm.monitoring.svc.cluster.local:8428/api/v1/write` con buffer disco `2 GiB` su `local-sata-bulk` quando `vmsingle-vm` `FULL` è spento).
     - `vector-hub` (`:6000/tcp` Vector v2 + `:5514/udp` Syslog, identica pipeline VRL `filterlog` a 3 livelli, scrittura diretta in-cluster verso `http://vlogs.monitoring.svc.cluster.local:9428/insert/jsonline`).
   - **Definizione Service LoadBalancer MetalLB**:
     - VLAN 20 (`10.10.20.12`): `vmauth-h24-lb` (`:8427/tcp`) e `vector-hub-v20-lb` (`:6000/tcp`, `:5514/udp`) condividono `loadBalancerIP: 10.10.20.12` con annotation **`metallb.universe.tf/allow-shared-ip: "monitoring-h24-v20"`** e **`externalTrafficPolicy: Local`** (preserva gli IP sorgente `10.10.20.1`/`.10`/`.50` per VRL `filterlog`).
     - VLAN 10 (`10.10.10.32`): Service dedicato `vector-hub-v10-lb` (`loadBalancerIP: 10.10.10.32`, `:5514/udp`, `externalTrafficPolicy: Local`, `metallb.universe.tf/address-pool: monitoring-h24-v10-pool`).
   - Verificare che tutti i pod di `monitoring-h24` siano `Running` e `Ready` e che `vmagent-h24` stia già raccogliendo `up == 1` da `mcp-host`, `truenas` e `pve-exporter`.
3. **Cutover Atomico `< 5s` degli Endpoint `10.10.20.12` e `10.10.10.32`**:
   ```bash
   # 1. Stop conservativo di CT 103 (rootfs e config preservati al 100%, onboot=0)
   ssh -o BatchMode=yes root@192.168.100.2 'pct stop 103 && pct set 103 --onboot 0 && pct status 103'

   # 2. Attivazione immediata dei Service LoadBalancer .12 (eth0 VLAN 20) e 10.10.10.32 (eth1 VLAN 10)
   helm upgrade --install monitoring-h24 ./helm-charts/monitoring-h24 \
     -n monitoring -f monitoring/monitoring-h24-values.yaml --set enableLoadBalancers=true

   # 3. Micro-check assegnazione IP MetalLB senza eventi FailedAllocation
   kubectl get svc -n monitoring | grep -E "10\.10\.20\.12|10\.10\.10\.32"
   ```

#### Passo 2.4 — Promozione Bifrost `h24` e Dismissione Operativa `orbstack_failover`
1. **Promozione MCP a `h24`**:
   - Aggiornare `scripts/infrastructure/sync_bifrost_mcp_mode.py` spostando `kubernetes`, `talos` e aggiungendo `victorialogs_k8s` nel gruppo `"h24"` (attivo in `OFF`, `ECO` e `FULL`); aggiornare `MCP_INSTRUCTIONS_OVERRIDE` di `victorialogs-k8s` in `docker/mcp/docker-compose.yaml` e `description` in `docker/mcp/bifrost/config.json` (*"Available H24 in FULL, ECO, and OFF lab modes"*).
2. **Eliminazione Failover OrbStack & DNS Unificato `.56`**:
   - Arrestare un'ultima volta eventuali container residui OrbStack su Mac Studio (`~/.homelab-failover`) e rimuovere `.failover_active`.
   - Aggiornare `scripts/network/switch_failover_dns.py` affinché `active_traefik_vip`, `home-internal`, `jellyfin` e `jellyfin-internal` puntino **sempre a `10.10.20.56`** in `full`, `eco` e `off` (`dozzle` → `10.10.20.50`), ed eseguire `python3 scripts/network/switch_failover_dns.py --target full`.
   - Aggiornare `scripts/infrastructure/{lab_mode_off,lab_mode_eco,lab_mode_full}.sh` rimuovendo tutte le invocazioni di `orbstack_failover.yml` (preservando `procedure_scope.sh`, notifiche Telegram/Email e `sync_bifrost_mcp_mode.py`).

#### 🛑 Gate Bloccante Fase 2 — Esecuzione Reale `lab_mode_off.sh` (Rack Spento, Solo `pve-fw` Acceso)
Eseguire la transizione completa a **`OFF`** (`pve1`, `pve2` e `TrueNAS` fisicamente spenti; OrbStack su Mac Studio fermo):
```bash
./scripts/infrastructure/lab_mode_off.sh
```
Con **l'intero rack spento** (solo `pve-fw` attivo), eseguire la batteria di verifiche H24:
```bash
# 1. Zero mount NFS su talos-fw (immunità hang TrueNAS spento)
talosctl -n 10.10.20.140 -e 10.10.20.140 read /proc/mounts | grep -i nfs && exit 1 || echo "OK: 0 NFS mounts"

# 2. K8s Control Plane, Traefik HTTPS .56, Homepage e OAuth2
kubectl get nodes
curl -skI https://home-internal.pindaroli.org | head -n 5
curl -skI https://auth.pindaroli.org/ping | head -n 5

# 3. VictoriaMetrics H24 (:8427 su VIP 10.10.20.12) via vm-h24-mcp / collect_h24_metrics
curl -fsS http://10.10.20.10:8100/vm-h24/health/readiness

# 4. Ingestione live Syslog/Vector in OFF e query LogSQL su VictoriaLogs 30d SATA
TAG="off-gate2-$(uuidgen | cut -d- -f1)"
ssh -o BatchMode=yes root@192.168.100.2 "logger -t elastic-gate2 $TAG"
sleep 6
curl -sk -X POST https://vlogs-internal.pindaroli.org/select/logsql/query \
  --data-urlencode "query=$TAG" --data-urlencode "limit=5"
```
- **Criteri Oggettivi PASS**:
  - `0` mount NFS su `talos-fw`; `pve1`, `pve2` e `TrueNAS` spenti; `orbctl` / container failover spenti su Mac Studio.
  - `home-internal.pindaroli.org` (`200 OK`), `auth.pindaroli.org/ping` (`200 OK`), `vlogs-internal.pindaroli.org/health` (`200 OK`).
  - Il log marker `$TAG` inviato da `pve-fw` via `rsyslog` UDP `10.10.10.32:5514` compare entro `6s` in `VictoriaLogs 30d` (su Zvol SATA) ed è interrogabile via `victorialogs-k8s` MCP e Bifrost in modalità `OFF`!
  - `free -m` su `pve-fw` mostra `MemAvailable ≥ 12000 MiB` e `SwapUsed == 0`.
- **Rollback Fase 2 (`< 60s`)**:
  ```bash
  helm upgrade monitoring-h24 ./helm-charts/monitoring-h24 -n monitoring -f monitoring/monitoring-h24-values.yaml --set enableLoadBalancers=false
  ssh -o BatchMode=yes root@192.168.100.2 'pct set 103 --onboot 1 && pct start 103'
  # Ripristino git scripts/infrastructure/lab_mode_*.sh + switch_failover_dns.py
  ```

---

### FASE 3 — Bonifica SQLite su `VM 101` (`Bifrost` + `ragflow-mcp` su `postgres-main` `pgvector`)

#### Passo 3.1 — Switch Immagine CNPG `18.1-standard-trixie` (`pgvector`), Database `bifrost` / `bifrost_logs` e `ragflow_ro`
1. Poiché `ghcr.io/cloudnative-pg/postgresql:18.1-system-trixie` **non include `pgvector`**, aggiornare `spec.imageName` in `postgres/postgres-cluster-values.yaml` a **`ghcr.io/cloudnative-pg/postgresql:18.1-standard-trixie`** via `helm upgrade` (rolling update automatico CNPG con `pgvector` preinstallato) e creare i database e ruoli segregati (`least-privilege`) tramite Helm + SOPS (`secrets-sops/bifrost-secrets.enc.yaml` e `secrets-sops/ragflow-ro-db-secrets.enc.yaml`):
   - Database **`bifrost`** (`config_store`) e **`bifrost_logs`** (`logs_store`, isolato per vacuum/retention senza collisioni di migrazione) → owner `bifrost` (usato da `bifrost` su `VM 101` via `10.10.20.57:5432`).
   - Database **`ragflow_ro`** (`CREATE EXTENSION IF NOT EXISTS vector; CREATE EXTENSION IF NOT EXISTS unaccent;`):
     - Ruolo `ragflow_exporter`: permessi DDL/DML sullo schema `public` di `ragflow_ro` (usato **solo** dal Job K8s `ragflow-snapshot-exporter` via `postgres-main-rw.cnpg-system.svc.cluster.local:5432`).
     - Ruolo `ragflow_reader`: **sola lettura (`GRANT SELECT ON ALL TABLES` + `ALTER DEFAULT PRIVILEGES ... GRANT SELECT`)**, usato H24 da `mcp-ragflow` su `VM 101` via `10.10.20.57:5432`.
   - Micro-check estensioni su `ragflow_ro`:
     ```bash
     kubectl exec -n cnpg-system -c postgres postgres-main-3 -- \
       psql -U postgres -d ragflow_ro -c "SELECT extname, extversion FROM pg_extension WHERE extname IN ('vector','unaccent');"
     ```

#### Passo 3.2 — Migrazione `Bifrost` (`config_store` + `logs_store`) da SQLite a PostgreSQL
1. Aggiornare `docker/mcp/bifrost/config.json` con `port` come **stringa** (`"5432"`, richiesto dallo schema Go di Bifrost), due DB separati (`bifrost` e `bifrost_logs`) e TLS nativo CNPG (`"ssl_mode": "require"`):
   ```json
   "config_store": {
     "enabled": true,
     "type": "postgres",
     "config": {
       "host": "10.10.20.57",
       "port": "5432",
       "user": "bifrost",
       "password": "env.BIFROST_PG_PASSWORD",
       "db_name": "bifrost",
       "ssl_mode": "require"
     }
   },
   "logs_store": {
     "enabled": true,
     "type": "postgres",
     "config": {
       "host": "10.10.20.57",
       "port": "5432",
       "user": "bifrost",
       "password": "env.BIFROST_PG_PASSWORD",
       "db_name": "bifrost_logs",
       "ssl_mode": "require"
     }
   }
   ```
   *(Poiché `"source_of_truth": "config.json"` è attivo, Bifrost popola automaticamente `config_store` su PostgreSQL da `config.json` all'avvio).*
2. Rimuovere il `tmpfs: /app/logs` non più necessario da `bifrost` in `docker/mcp/docker-compose.yaml`, aggiungere `BIFROST_PG_PASSWORD: ${BIFROST_PG_PASSWORD}` in `environment:` (proiettato in `/opt/mcp-fleet/.env` da SOPS), rinominare `/opt/mcp-fleet/bifrost/config.db` → `config.db.bak`, riavviare `bifrost` e riallineare la modalità corrente con `sync_bifrost_mcp_mode.py`.

#### Passo 3.3 — Evoluzione `ragflow-snapshot-exporter` (`v1.2.0`) e `ragflow-mcp` (`v1.2.0`) su `pgvector` + `tsvector`
1. Riaccendere il cluster in **`FULL`** (`./scripts/infrastructure/lab_mode_full.sh`) per disporre di `ragflow-infinity` (`ragflow-system`) e popolare `ragflow_ro`.
2. **Evoluzione `docker/ragflow-snapshot-exporter` (`v1.2.0`) & `helm-charts/ragflow` (`v0.1.3` SemVer bump)**:
   - Aggiungere il backend `--target-mode=postgres` (`TARGET_MODE=postgres`, `TARGET_PG_DSN` da secret SOPS) mantenendo `sqlite` per retrocompatibilità:
     - Schema in `ragflow_ro`: tabelle `snapshot_meta`, `datasets`, `documents`, `chunks` (con colonna `embedding vector(1024)` e colonna generata/popolata `fts_doc tsvector` su `document_name`, `important_keywords`, `content`, più indici `HNSW (embedding vector_cosine_ops)` e `GIN (fts_doc)`).
     - **Refresh Transazionale Atomico Zero-Downtime**: `BEGIN` → `TRUNCATE` → bulk `COPY` (`pgx.CopyFrom`) di `datasets`, `documents`, `chunks` e `snapshot_meta` → `verifyParity` in-transaction (`datasets`, `documents`, `chunks`, `embedding IS NOT NULL`) → `COMMIT` (MVCC garantisce `0 ms` di vuoto ai lettori; qualsiasi mismatch esegue `ROLLBACK` preservando lo snapshot precedente; zero SSH `ForceCommand` verso `VM 101`).
   - Eseguire il Job one-shot `ragflow-snapshot-exporter` in `ragflow-system` e verificare `Parity gate PASSED` (5 dataset, 680 documenti, 6.060 chunk con `vector(1024)`).
3. **Evoluzione `docker/mcp/in-house/ragflow-mcp` (`v1.2.0`)**:
   - Aggiungere `RAGFLOW_BACKEND_MODE=postgres` (con `psycopg[binary]` in pool RO leggero `max_size=4`, timeout connessione `3s`):
     - Ricerca vettoriale: cosine similarity `1 - (embedding <=> %s::vector)` su `pgvector` (quando `bge-m3` `:8081` su Mac Studio è raggiungibile entro `2.5s`).
     - Ricerca lessicale / fallback notturno a Mac spento: `ts_rank_cd(fts_doc, websearch_to_tsquery('simple', unaccent(%s)))` + RRF hybrid fusion identica alla modalità `local`.
   - Mantenere intatti `RAGFLOW_BACKEND_MODE=local` (SQLite) e `live` come switch istantaneo di rollback via variabile d'ambiente.
4. **Cutover su `VM 101` (`mcp-host`)**:
   - Aggiornare `ragflow-mcp` in `docker/mcp/docker-compose.yaml` a `ghcr.io/pindaroli/ragflow-mcp:1.2.0` con `RAGFLOW_BACKEND_MODE=postgres` e `RAGFLOW_PG_DSN` (ruolo `ragflow_reader` su `10.10.20.57:5432/ragflow_ro`), aggiungere `"ragflow"` al gruppo `"h24"` in `scripts/infrastructure/sync_bifrost_mcp_mode.py`, e rinominare `/opt/mcp-fleet/ragflow-ro/ragflow.db` → `ragflow.db.bak`.

#### 🛑 Gate Bloccante Fase 3 — Query RAGFlow MCP + Audit SQL Bifrost in Modalità `OFF` Reale
Portare il lab in **`OFF`** (`./scripts/infrastructure/lab_mode_off.sh`, rack spento) ed eseguire:
1. **Verifica Zero Scritture SQLite su `VM 101`**:
   ```bash
   ssh -o BatchMode=yes olindo@10.10.20.10 '
     ls -lh /opt/mcp-fleet/bifrost/ &&
     ls -lh /opt/mcp-fleet/ragflow-ro/ &&
     test ! -e /opt/mcp-fleet/bifrost/config.db &&
     test ! -e /opt/mcp-fleet/ragflow-ro/ragflow.db &&
     echo "OK: nessun file .db attivo su VM 101 (solo .db.bak)"
   '
   ```
2. **Verifica `ragflow-mcp` (Semantic + Lexical Fallback) & `Bifrost` Audit Logs su `postgres-main` (`.57`) a Rack Spento**:
   - Invocare `ragflow_list_datasets` e `ragflow_retrieval_by_name` (`dataset_name="opnsense"`, query `"wireguard"`, più test con `RAGFLOW_EMBED_URL` irraggiungibile per validare il fallback `tsvector` puro a Mac spento): deve restituire chunk validi in `< 50 ms`.
   - Inviare una richiesta LLM/MCP attraverso `Bifrost` (`http://10.10.20.10:4000`) e verificare su `postgres-main-3` (`talos-fw`) che i dati di configurazione e il log della richiesta siano presenti nei due DB PostgreSQL `bifrost` e `bifrost_logs`:
     ```bash
     kubectl exec -n cnpg-system -c postgres postgres-main-3 -- \
       bash -c 'psql -U postgres -d bifrost -c "\dt" && psql -U postgres -d bifrost_logs -c "\dt"'
     ```
- **Rollback Fase 3 (`< 30s`)**:
  ```bash
  # Rollback istantaneo ragflow-mcp e/o Bifrost su VM 101:
  ssh -o BatchMode=yes olindo@10.10.20.10 '
    mv /opt/mcp-fleet/ragflow-ro/ragflow.db.bak /opt/mcp-fleet/ragflow-ro/ragflow.db
    mv /opt/mcp-fleet/bifrost/config.db.bak /opt/mcp-fleet/bifrost/config.db
  '
  # Ripristino RAGFLOW_BACKEND_MODE=local e config.json sqlite + docker compose up -d bifrost ragflow-mcp
  ```

---

## 4. Riepilogo Consolidato Piano di Rollback (`< 60s` per ogni Fase)

| Fase | Paracadute Preservato (Non Cancellato in Parte 1) | Comando / Azione di Rollback | RTO Effettivo |
| :---: | :--- | :--- | :---: |
| **Fase 0** | `zfs_arc_max=1G` originale | `echo 1073741824 > /sys/module/zfs/parameters/zfs_arc_max` + `qm destroy 9101 --purge 1` | **`< 15s`** |
| **Fase 1A** | `VM 2301` (`talos-cp-03`) intatta su `pve2` + `cp-01`/`cp-02` attivi | `kubectl cnpg promote postgres-main postgres-main-1` → `talosctl -n .140 etcd leave` → `qm stop 104` → `qm start 2301` | **`< 60s`** |
| **Fase 1B** | `scsi1` (`/var/mnt/postgres`) mai formattato + snapshot Proxmox `pre-worker` + `VM 2301` + snapshot `etcd` | Riavvio compute (`ensure_compute_on.yml`, `~2–3 min`); revert completo a 3-CP via snapshot `pre-worker` + `VM 2301` + restore `etcd` | **`~2–3 min`** / **`10–15 min`** *(revert 3-CP)* |
| **Fase 2** | `CT 103` intatto su `local-zfs-nvme` + share NFS `stripe/k8s-victorialogs` + OrbStack compose | `helm upgrade monitoring-h24 --set enableLoadBalancers=false` → `pct start 103` (`CT 103` riprende `.12` e `.32` via ARP) | **`< 30s`** |
| **Fase 3** | `config.db.bak` e `ragflow.db.bak` su `VM 101` + switch `RAGFLOW_BACKEND_MODE=local` | Ripristino `.db.bak` + `RAGFLOW_BACKEND_MODE=local` + `docker compose up -d bifrost ragflow-mcp` | **`< 30s`** |

---

## 5. Consolidamento Finale SSoT Post-Esecuzione (Fine Giorno 1)

Solo al superamento del **Gate Bloccante Fase 3**:
1. Aggiornare `rete.json` (`pve-fw` 32 GB RAM, nuovo nodo `talos-fw` `VM 104` `10.10.20.140`/`10.10.10.140`, `talos-pve1`/`talos-pve2` Worker `tier=full`, `talos-cp-03` e `monitoring-h24` `CT 103` in `status: standby`), `storage.json` e le entità `[[PVE_FW]]`, `[[Talos_Cluster]]`, `[[Monitoring]]`, `[[MCP_Platform]]`, `[[Power_Sequence]]`.
2. Aggiornare `in_use_by` in `[[mcp-secret-projection-pattern]]` e annotare in `[[victorialogs-full-stack]]` il superamento della §5 (assorbita dall'unico `VictoriaLogs 30d` H24 su Zvol SATA).
3. Eseguire la validazione canonica obbligatoria prima del commit:
   ```bash
   python3 scripts/network/validate_network.py && python3 scripts/wiki/build_wiki_context.py
   ```

---

## 💾 Stato di Ripristino (AI Save-State)
- **Fase Attiva**: **ARCHIVIATO — Parte 1 (`0` → `1A` → `1B` → `2` → `3` → `§5`) COMPLETATA E CHIUSA (`2026-12-30`)**. Tutti i Gate (`0`, `1A`, `1B`, `2`, `3`) `PASS`. Lab in modalità **`ECO`** (Core H24 su `pve-fw`/`talos-fw`, TrueNAS online, worker K8s e `pve1`/`pve2` spenti).
- **Fatti Live Rilevati e Consolidati**:
  - Interfacce NIC Q35/Talos `v1.13.5` su tutte e 3 le VM: **`ens18`** (VLAN 20) e **`ens19`** (VLAN 10 su `talos-fw`; VLAN 50 MTU 9000 su `talos-pve1`/`talos-pve2`).
  - `postgres-main` (`ghcr.io/cloudnative-pg/postgresql:18.1-standard-trixie`, `pgvector 0.8.1`, `unaccent 1.1`): Primary **`postgres-main-10`** (`talos-fw`, PV statico WAL `pv-postgres-main-10-wal` su `/var/mnt/postgres-wal`, Barman S3 `http://10.10.20.50:3900`), standbys **`postgres-main-11`** (`talos-pve1`) e **`postgres-main-12`** (`talos-pve2`).
  - `ragflow-infinity`: PV storico riagganciato via Helm `local-storage` `0.1.1` (`pv-ragflow-infinity` su `talos-pve2`, dati intatti).
  - `ragflow-snapshot-exporter:1.2.0` (`--target-mode=postgres`, fix binario `pgx/v5 CopyFrom` in commit `700daaa`): **`Parity gate PASSED (postgres): datasets=5 documents=722 chunks=6340 vec=6340 elapsed=14.275s`**, `ragflow_reader` verificato RO (`SELECT=t, INSERT/DELETE/TRUNCATE=f`).
  - `ragflow-mcp:1.2.0` su `VM 101`: `list_datasets` `11.8ms`, `hybrid` `302.7ms`, `tsvector_fallback` `6.5ms` (`< 50ms`) in `OFF` reale; Bifrost `75` tabelle (`bifrost`) + `18` tabelle (`bifrost_logs`, `mcp_tool_logs=1` live).
  - **Immagini GHCR `1.2.0` Pubblicate & Verificate**: `ghcr.io/pindaroli/ragflow-snapshot-exporter:1.2.0` / `:sha-700daaa` (`sha256:0df627d3b3bf95de6d4cd0b2ffb061630a4ed05fea21ce047687016c47813493`) e `ghcr.io/pindaroli/ragflow-mcp:1.2.0` / `:sha-7ded30b` (`sha256:0dfd641c9f719fd55d0e4bfb7b89520367b82f98a457af1aa0634263120d497d`) pubblicate via push manuale causa ritardo scheduler GitHub Actions del `2026-12-30`.
  - **Homepage Mode-Aware (`homepage-local`)**: profili `lab_mode_off` e `lab_mode_eco` allineati all'architettura H24 + overlay Kustomize `homepage/overlays/{full,eco,off}` + `scripts/infrastructure/sync_homepage_mode.sh` integrato in `lab_mode_{off,eco,full}.sh`.
  - **Discrepanza RAM annotata (da monitorare in Parte 2)**: `pve-fw` `MemAvailable ≈ 6145–6459 MiB` (`SwapUsed = 0 MiB`) contro target iniziale `≥ 12000 MiB` (`VM 104` allocata `16 GiB`, RSS ~10.4 GiB con ~6–12 GiB liberi nel guest).
- **Paracadute Rollback Preservati (Intatti fino a Fase 5 di Parte 2)**: `VM 2301` (`onboot=0`), snapshot Proxmox `pre-worker` su `VM 1300`/`2300`, `CT 103` (`onboot=0`), PV NFS `pvc-866bcdd9-58ca-4702-910e-36ece63efefe` (`stripe/k8s-victorialogs`), `config.db.bak` e `ragflow.db.bak`/`.prev` su `VM 101`, `/opt/mcp-fleet/.env.bak-pre-pg`, `talos-config/backups/*`.
- **Prossimo Passo Operativo**: Avvio pianificazione/esecuzione Parte 2 (`[[k8s-elastic-h24-part2-truenas-eco]]`).
