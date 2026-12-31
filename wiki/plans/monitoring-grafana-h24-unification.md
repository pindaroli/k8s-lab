---
title: "Piano Operativo: Unificazione Monitoring, Grafana e Alerting Dinamico H24 su talos-fw"
type: plan
status: archived
certified_for_ai: false
created_at: 2026-12-31
last_updated: 2026-12-31
completed_at: 2026-12-31
tags:
  - "#plan"
  - "#observability"
  - "#monitoring"
  - "#grafana"
  - "#victoriametrics"
  - "#alertmanager"
  - "#h24"
  - "#talos"
---

# Piano Operativo: Unificazione Monitoring, Grafana e Alerting Dinamico H24 su `talos-fw`

> [!NOTE]
> Revisione Red-Team completata e integrata il `2026-12-31` (risolti P0/P1/P2/P3, fix `bot_token_file` Telegram + route `null` per `Watchdog`/`InfoInhibitor`, ricreazione `StatefulSet/vmalertmanager-vm`, label `source="docker-h24"` su `VMStaticScrape`, matcher separati Alertmanager + CNPG/DaemonSet/CronJob, pre-silence anti-race in `lab_mode_*`, `coredns` Opzione B, `descheduler` suspend, dismissione `blackbox-exporter`, SOPS sovereignty su `monitoring-h24-secrets` e rimozione `POST /api/v1/write` obsoleto).

## 1. Contesto, Obiettivo e Decisioni Architetturali Approvate

A seguito del completamento dell'architettura Kubernetes elastica H24 (`[[k8s-elastic-h24-part1-pve-fw]]` + `[[k8s-elastic-h24-part2-truenas-eco]]`), nel cluster coesistono ancora due stack VictoriaMetrics separati:
- **`monitoring-h24`** (su `talos-fw`, `local-sata-bulk`, H24): `vmsingle-h24` (`14d`), `vmagent-h24` (5 scrape statici Proxmox/TrueNAS/mcp-host), `vmauth-h24` (`10.10.20.12:8427`), `pve-exporter-h24`, `vector-hub`.
- **`victoria-monitoring`** (`vm/victoria-metrics-k8s-stack` `0.72.5`, oggi `tier=full` su `pve1`/`pve2`, PVC su NFS `csi-nfs-stripe-arr-conf`): `vmsingle-vm` (`30d`, `20Gi`), `vmagent-vm` (CRD-driven), `vmalert-vm`, `vmalertmanager-vm` (Telegram) e `grafana` (`5Gi`).

In `OFF` ed `ECO`, `grafana`, `vmsingle-vm`, `vmagent-vm`, `vmalert-vm` e `vmalertmanager-vm` vanno in `Pending`, lasciando indisponibili tutte le dashboard Grafana e l'alerting K8s sul core H24 e sul worker `ECO`.

### 1.1 Decisioni Consolidate (`/grill-me` + Red-Team Review `2026-12-31`)
1. **Promozione integrale di `victoria-monitoring` nel core H24 (`talos-fw`)**:
   - `vmsingle-vm`, `vmagent-vm`, `vmalert-vm`, `vmalertmanager-vm` e `grafana` vengono pinnati su `talos-fw` (`nodeSelector: { kubernetes.io/hostname: talos-fw }`, tolerations `tier=h24:NoSchedule` e `node-role.kubernetes.io/control-plane:Exists`).
   - Risorse verificate live su `talos-fw` (`3950m` CPU / `15659356Ki` RAM allocabili, `119.9 GiB` SATA `/dev/sdd1`):
     - Allocazione attuale: `1110m` CPU request (`28%`), `5450m` CPU limit (`137%`), `2348Mi` RAM request (`15%`), `5318Mi` RAM limit (`34%`).
     - Rimozione `vmsingle-h24` + `vmagent-h24` recupera `75m / 192Mi` request (`800m / 672Mi` limit).
     - Nuovo totale post-unificazione *(escludendo i 2 sidecar Grafana con `{}`)*: `1345m` CPU request (`34.1%`), `6950m` CPU limit (`175.9%`), `2863Mi` RAM request (`18.7%`), `7206Mi` RAM limit (`47.1%`), delta netto `+235m / +515Mi` request (inclusi i 3 `config-reloader`).
   - **Fix `Alertmanager` Telegram & noise (`P0-1`)**:
     - Correzione di `alertmanager.config.receivers[0].telegram_configs[0].bot_token_file` in `monitoring/vm-stack-values.yaml` da `/etc/alertmanager/secrets/alertmanager-telegram-secret/token` a **`/etc/vm/secrets/alertmanager-telegram-secret/token`** (mount path effettivo di `vm-operator` sul `StatefulSet/vmalertmanager-vm`).
     - Aggiunta receiver `null` e route dedicate per `severity: none` / `alertname=~"Watchdog|InfoInhibitor"` + `inhibit_rules` per evitare spam periodico ogni `12h` su Telegram.
   - **Hardening `Grafana` & `VMSingle` & `VMAlert`**:
     - `grafana.deploymentStrategy: { type: Recreate }` per evitare corruzione SQLite `grafana.db` su PVC `RWO` durante `RollingUpdate` (`P2-3`).
     - `vmsingle.spec.extraArgs["retention.maxDiskSpaceUsageBytes"]: "15GiB"` (allineato al cap `20GiB` di `vlogs-0`, in sostituzione del solo `storage.minFreeDiskSpaceBytes: "10MB"` senza cap reale).
     - `vmalert.spec.extraArgs["external.url"]: "https://grafana-internal.pindaroli.org"` (al posto del placeholder `http://grafana.domain.com`).
2. **Zero Mount NFS su `talos-fw` — Migrazione PVC su `local-sata-bulk`**:
   - **`victoria-monitoring-grafana`** (`5Gi` `local-sata-bulk`): migrazione dati esistenti da NFS `/mnt/stripe/k8s-arr/victoria-monitoring-grafana` (`153 MiB`: `grafana.db`, utenti, dashboard UI, plugin `/var/lib/grafana/plugins/victoriametrics-logs-datasource`). Copia con `--numeric-owner` e verifica esplicita `chown -R 472:472` (`runAsUser/runAsGroup/fsGroup: 472`, `initChownData.enabled: false`).
   - **`vmsingle-vm`** (`20Gi` `local-sata-bulk`): migrazione storico `30d` da NFS `/mnt/stripe/k8s-arr/vmsingle-vm` (`996 MiB`).
   - **`vmalertmanager-vm`** (nuovo PVC `1Gi` `local-sata-bulk`): persistenza dei silence Alertmanager ai reboot di `talos-fw` (al posto di `emptyDir`). Richiede eliminazione controllata del `StatefulSet/vmalertmanager-vm` (`updateStrategy: OnDelete`, `spec.volumeClaimTemplates` immutabile) per ricrearlo col PVC (`P0-2`).
   - *Nota capacità logica `local-sata-bulk`*: somma richieste PVC `25 (monitoring-h24) + 25 (vlogs) + 20 (vmsingle) + 5 (grafana) + 1 (alertmanager) = 76 GiB` su Zvol `119.9 GiB` (`local-path-provisioner` non applica hard quota).
   - *Paracadute rollback*: le directory NFS originali su TrueNAS `/mnt/stripe/k8s-arr/{victoria-monitoring-grafana,vmsingle-vm}` **non** vengono cancellate in questo piano.
3. **Unificazione di `monitoring-h24` dentro `vmsingle-vm` / `vmagent-vm`**:
   - Rimozione dei container duplicati **`vmsingle-h24`** e **`vmagent-h24`** dal pod `monitoring-h24` (che scende da 5 a **3 container**: `vmauth-h24`, `pve-exporter-h24`, `vector-hub`).
   - **Nessun import dello storico `14d` di `vmsingle-h24`**: le serie infrastrutturali Proxmox/TrueNAS/mcp-host ripartono da zero dentro `vmsingle-vm` (`30d`). *(Nota: al cutover di Fase 1, `vmagent-h24` svuoterà eventuale backlog bufferizzato verso `vmsingle-vm`, `limits: 1Gi`.)*
   - `pve-exporter-h24` passa a `--web.listen-address=0.0.0.0:9221` ed è esposto via nuovo Service ClusterIP interno `pve-exporter-h24:9221` (mantenendo i suoi `hostAliases` VLAN 10 verso `pve-fw`/`pve1`/`pve2`).
   - **Preservazione label `VMStaticScrape` (`P0-3`)**: poiché `vmagent-vm` ha `externalLabels: { cluster: pindaroli_homelab }` e `promscrape.dropOriginalLabels: "true"` (a differenza di `monitoring-h24` che usava `global.external_labels: { source: docker-h24, collector: talos-fw-h24 }`), tutti i 5 `VMStaticScrape` (`cadvisor-truenas`, `node-exporter-truenas`, `cadvisor-mcp-host`, `pve-cluster`, `pve-nodes`) devono dichiarare esplicitamente `honorLabels: false`, `labels` e `relabelConfigs` per emettere **`source: docker-h24`** e **`host`** identici (`truenas`, `mcp-host`), così che dashboard `TrueNAS Host & ZFS`, `Docker H24`, `truenas-host-alerts`, `victoriametrics-h24` MCP e `collect_h24_metrics.py` continuino a funzionare senza modifiche.
   - **`vmauth-h24` solo gateway RO & SOPS Sovereignty (`P1-2`, decisioni 3 e 4)**:
     - `vmauth-h24` (`10.10.20.12:8427`) resta esclusivamente gateway autenticato Read-Only verso `http://vmsingle-vm.monitoring.svc.cluster.local:8428` (per `mcp-host` / `collect_h24_metrics.py`).
     - Creazione sorgente SOPS dichiarativa (`secrets-sops/monitoring-h24-secrets.enc.yaml` o script generatore idempotente che renderizza `auth.yml`, `pve.yml`, `pve-root-ca.pem` da `secrets-sops/pve-fw-monitoring-ro.enc.yaml` + template `auth.yml`) — stop agli edit manuali diretti sul Secret K8s `monitoring-h24-secrets`.
     - Rimozione della rule `POST /api/v1/write` morta per `ClientIP(10.10.20.12/32)` in `IngressRoute/vmsingle-internal` (`monitoring/vm-stack-values.yaml`) e aggiornamento commento legacy `CT 103` → `talos-fw`.
   - Grafana mantiene le 3 datasource H24: `VictoriaMetrics` (`vmsingle-vm:8428`), `VictoriaLogs` (`vlogs:9428`) e `Alertmanager` (`vmalertmanager-vm:9093`).
4. **Pulizia Workload Critici per `ECO`/`OFF` (`CoreDNS`, `Descheduler`, `Blackbox`)**:
   - **`kube-system/coredns` (Decisione 1 = Opzione B)**: rimozione di `podAntiAffinity.requiredDuringSchedulingIgnoredDuringExecution` (mantenendo `preferredDuringSchedulingIgnoredDuringExecution`), aggiunta toleration `tier=eco:NoSchedule`, `replicas: 2` sempre attivo. Così in `OFF` girano 2 repliche su `talos-fw`, in `ECO` si distribuiscono su `talos-fw` + `talos-truenas`, in `FULL` sui worker — zero falsi positivi e **mai** silenziato il DNS del cluster. *(Nota: verificare la persistenza agli upgrade Talos come da `wiki/entities/Talos_Cluster.md` §4.)*
   - **`kube-system/descheduler` (Decisione 2)**: CronJob pensato solo per bilanciare worker `tier=full` (in `ECO`/`OFF` resta `Pending` bloccando un Job verso `KubeJobNotCompleted`). Gli hook `lab_mode_off.sh` e `lab_mode_eco.sh` impostano `suspend: true` (e rimuovono eventuali Job `Pending` residui); `lab_mode_full.sh` ripristina `suspend: false`.
   - **`monitoring/blackbox-exporter` (Decisione 2)**: **dismesso/rimosso come obsoleto** (eliminazione Deployment, Service, ConfigMap, `VMProbe` live e rimozione `monitoring/scrapes/blackbox-exporter.yaml`; nessuna dashboard o `VMRule` lo referenzia).
5. **Alerting Dinamico Mode-Aware (`OFF` / `ECO` / `FULL`) & Governance Wiki**:
   - Nuovo script idempotente `scripts/monitoring/sync_alertmanager_silences.py --mode off|eco|full [--dry-run]`, agganciato in ordine **anti-race** (`P2-1`):
     - **`lab_mode_off.sh` e `lab_mode_eco.sh`**: invocano **`--mode <mode>` PRIMA** di `ensure_compute_off.yml` / `ensure_storage_off.yml` (Pre-Silence per anticipare `TrueNASNodeExporterDown` `for: 3m`), più `descheduler` `suspend: true`.
     - **`lab_mode_full.sh`**: invoca **`--mode full` DOPO** `ensure_compute_on.yml`, più `descheduler` `suspend: false`.
   - **Contratto exit code**: **`exit 0` su `WARNING`**, exit non-zero solo su errori fatali API (sicuro con `set -Eeuo pipefail` + `trap 'on_error $LINENO' ERR` nei `lab_mode_*.sh`, protetto con gestione non-bloccante esplicita se desiderato).
   - **API Alertmanager via Kubernetes Pod Proxy (`P2-2`)**: usa `/api/v1/namespaces/monitoring/pods/http:vmalertmanager-vm-0:9093/proxy/api/v2/...` (più deterministico dell'headless Service `vmalertmanager-vm` con `CLUSTER-IP: None`):
     - `GET .../silences` via `kubectl get --raw`
     - `POST .../silences` via `kubectl create --raw ... -f`
     - `DELETE .../silence/<id>` *(singolare `silence`!)* via `kubectl delete --raw`
   - **Classificazione dinamica estesa & silence separati per schema label (`P1-1`)**:
     - Ispeziona **`Deployment`**, **`StatefulSet`**, **`DaemonSet`**, **`postgresql.cnpg.io/v1 Cluster`** (per `postgres-main-11`/`-12` e `postgres-bitmagnet-1`) e **`CronJob`/`Job`** (`servarr-recyclarr`, `descheduler`).
     - Genera **silence distinti per classe di label** (in Alertmanager tutti i matcher in un singolo silence sono in **AND**!): `node`, `job`, `pod` (regex ancorata!), `deployment`, `statefulset`, `daemonset`, `job_name`, `host`.
     - **Esenzione guardia `WARNING`**: i DaemonSet multi-tier (`metallb-speaker`, `vector-agent`, `victoria-monitoring-prometheus-node-exporter`) che hanno legittimamente sia `tier=h24` sia `tier=eco` non generano `WARNING` di contraddizione.
   - **Regola di Governance Wiki**: formalizzata in `wiki/entities/Monitoring.md` e richiamata in `GEMINI.md`: ogni piano che introduce nuovi workload K8s o nuove `VMRule` deve dichiararne esplicitamente il tier (`h24`/`eco`/`full`) e verificare `sync_alertmanager_silences.py --dry-run` (zero `WARNING` inattesi).
6. **Homepage & Bifrost**:
   - Aggiunta card `Grafana` in `homepage/lab_mode_eco/services.yaml` e `homepage/lab_mode_off/services.yaml` (gruppo `Core H24 (talos-fw)`).
   - **Aggiunta** (non "promozione": oggi non è presente!) di `victoriametrics_k8s` (e opzionalmente `victoriametrics_h24`) al gruppo `h24` in `MCP_MODE_MATRIX` di `scripts/infrastructure/sync_bifrost_mcp_mode.py`, previa verifica di `name`/`client_id` reali su Bifrost `:4000`.

---

## 2. Mappa dei File da Creare, Modificare o Rimuovere

| Area | File nel Repository (`k8s-lab`) | Azione | Scopo |
| :--- | :--- | :---: | :--- |
| **Helm Stack K8s** | `monitoring/vm-stack-values.yaml` | **Modifica** | Pinning H24 su `talos-fw` (`vmsingle`, `vmagent`, `vmalert`, `alertmanager`, `grafana`); `local-sata-bulk` per `vmsingle` (`20Gi`, cap `15GiB`), `grafana` (`5Gi`, `strategy: Recreate`), `alertmanager` (`1Gi`); fix `bot_token_file` → `/etc/vm/secrets/...` + receiver `null` (`Watchdog`/`InfoInhibitor`) + `inhibit_rules`; fix `vmalert` `external.url`; 5 `VMStaticScrape` con `source: docker-h24` e `host` espliciti; rimozione `POST /api/v1/write` dead rule su `IngressRoute/vmsingle-internal`. |
| **Helm `monitoring-h24`** | `helm-charts/monitoring-h24/{Chart.yaml,values.yaml,templates/all.yaml}`, `monitoring/monitoring-h24-values.yaml` | **Modifica** | SemVer bump (`minor`, `0.1.0 → 0.2.0`); rimozione container `vmsingle-h24` e `vmagent-h24` e `scrape.yml`; bind `pve-exporter-h24` su `0.0.0.0:9221` + Service ClusterIP `pve-exporter-h24:9221`. *(Resize PVC `monitoring-h24-data` da `25Gi` differibile.)* |
| **Secrets SOPS** | `secrets-sops/monitoring-h24-secrets.enc.yaml` *(o generatore idempotente da `pve-fw-monitoring-ro.enc.yaml`)* | **Crea** | Gestione SOPS dichiarativa di `auth.yml` (`url_prefix: http://vmsingle-vm.monitoring.svc.cluster.local:8428`), `pve.yml` e `pve-root-ca.pem` al posto di edit manuali sul Secret K8s. |
| **Dismissione Obsoleti** | `monitoring/scrapes/blackbox-exporter.yaml` | **Rimuovi** | Rimozione completa `blackbox-exporter` (file + Deployment/Service/ConfigMap/`VMProbe` live). |
| **CoreDNS H24/ECO** | Configurazione `kube-system/coredns` *(e verifica `talos-config/` per upgrade Talos)* | **Modifica** | Rimozione `requiredDuringSchedulingIgnoredDuringExecution` (mantenendo `preferred`) + aggiunta toleration `tier=eco:NoSchedule`, `replicas: 2`. |
| **Alerting Automation** | `scripts/monitoring/sync_alertmanager_silences.py` | **Crea** | Script Python idempotente (`--mode off\|eco\|full`, `--dry-run`) via Pod Proxy Alertmanager v2, classificazione `Deployment`/`StatefulSet`/`DaemonSet`/`CNPG Cluster`/`CronJob`, silence separati per schema label, regex `pod` ancorate, `exit 0` su `WARNING`. |
| **Lab Mode Hooks** | `scripts/infrastructure/{lab_mode_off,lab_mode_eco,lab_mode_full}.sh` | **Modifica** | Pre-silence + `descheduler` `suspend: true` (e cleanup Job Pending) **prima** degli spegnimenti in `off`/`eco`; rimozione silence + `descheduler` `suspend: false` **dopo** `ensure_compute_on.yml` in `full`. |
| **Bifrost MCP Mode** | `scripts/infrastructure/sync_bifrost_mcp_mode.py` | **Modifica** | Aggiunta `victoriametrics_k8s` (e verifica `victoriametrics_h24`) al gruppo `h24` in `MCP_MODE_MATRIX`. |
| **Homepage** | `homepage/lab_mode_eco/services.yaml`, `homepage/lab_mode_off/services.yaml` | **Modifica** | Aggiunta card `Grafana` (`grafana.png`, HTTP 200) nel gruppo `Core H24 (talos-fw)`. |
| **SSoT & Governance** | `wiki/entities/Monitoring.md`, `GEMINI.md` | **Modifica** | Documentazione stack unificato H24, rimozione riferimento legacy `CT 103` su `victoriametrics-h24`, aggiunta **Regola Governance Alerting Mode-Aware**. |

---

## 3. Fasi Operative Dettagliate & Gate di Test Bloccanti (`wiki/SCHEMA.md` §12)

> [!CAUTION]
> **Regola Bloccante**: non avanzare alla fase successiva se il Gate corrente non è `PASS` al 100%. Nessun dato NFS preesistente viene cancellato in questo piano.

### FASE 0 — Pre-Flight & Audit Stato Live
1. Verificare spazio disco reale su `/var/mnt/sata-bulk` di `talos-fw` tramite pod `busybox` effimero (`df -h` — `vlogs-0` è distroless e non ha `df`), e verificare `MemAvailable` su `pve-fw`.
2. Confermare `bot_token_file` attuale in `Secret/vmalertmanager-vm` (`/etc/alertmanager/secrets/...` vs mount reale `/etc/vm/secrets/...`) e verificare chiavi di `monitoring-h24-secrets` (`auth.yml`, `pve.yml`, `pve-root-ca.pem`) + `secrets-sops/pve-fw-monitoring-ro.enc.yaml`.
3. Verificare `name`/`client_id` reali dei server `victoriametrics*` su Bifrost (`http://10.10.20.10:4000/api/mcp/clients`).
4. Confermare `reclaimPolicy: Retain` sui PV `pvc-0dfd3c3d-ed87-4796-a0c1-f2778c7dba42` (`grafana`) e `pvc-579945a0-42db-4bde-b197-9fcaa1c11f51` (`vmsingle-vm`) e che non vi siano processi in scrittura su `/mnt/stripe/k8s-arr/{victoria-monitoring-grafana,vmsingle-vm}` (entrambi `Pending` in `ECO`; se in `FULL`, scalare prima a `0`).
5. **Gate 0 (PASS/FAIL)**:
   - `df -h` su `/var/mnt/sata-bulk` (`talos-fw`) ≥ `80 GiB` liberi; pod effimero rimosso.
   - `reclaimPolicy: Retain` confermato su entrambi i PV NFS.
   - Verificata mappatura `name`/`client_id` Bifrost e assenza di scrittori attivi sulle due directory NFS.

---

### FASE 1 — Migrazione PVC `local-sata-bulk`, Promozione `victoria-monitoring` in H24 & Fix Alertmanager
> [!IMPORTANT]
> **Due immutabilità Kubernetes da gestire esplicitamente**:
> 1. `PersistentVolumeClaim.spec.storageClassName` è immutabile: occorre eliminare i vecchi PVC NFS `victoria-monitoring-grafana` e `vmsingle-vm` (PV preservati su TrueNAS per `Retain`).
> 2. `StatefulSet.spec.volumeClaimTemplates` è immutabile: `vmalertmanager-vm` (oggi su `emptyDir` con `updateStrategy: OnDelete`) va eliminato prima/durante l'upgrade così che `vm-operator` lo ricrei con il PVC `1Gi` `local-sata-bulk`.

1. Aggiornare `monitoring/vm-stack-values.yaml`:
   - Pinning su `talos-fw` (`nodeSelector: { kubernetes.io/hostname: talos-fw }` + tolerations `tier=h24:NoSchedule` e `node-role.kubernetes.io/control-plane:Exists`) per: `vmsingle`, `vmagent`, `vmalert`, `alertmanager`, `grafana`.
   - `vmsingle.spec.storage.storageClassName: local-sata-bulk` (`20Gi`) + `extraArgs["retention.maxDiskSpaceUsageBytes"]: "15GiB"`.
   - `grafana.persistence.storageClassName: local-sata-bulk` (`5Gi`) + `deploymentStrategy: { type: Recreate }`.
   - `alertmanager.spec.storage.volumeClaimTemplate.spec`: `accessModes: [ReadWriteOnce]`, `storageClassName: local-sata-bulk`, `resources.requests.storage: 1Gi`.
   - Fix `alertmanager.config`: `bot_token_file: /etc/vm/secrets/alertmanager-telegram-secret/token`, receiver `null`, route figlia per `matchers: ['severity="none"']` / `Watchdog|InfoInhibitor` → `null`, e `inhibit_rules` standard per `InfoInhibitor`.
   - Fix `vmalert.spec.extraArgs["external.url"]: "https://grafana-internal.pindaroli.org"`.
   - Aggiunta dei 5 `VMStaticScrape` (`cadvisor-truenas`, `node-exporter-truenas`, `cadvisor-mcp-host`, `pve-cluster`, `pve-nodes` con target `pve-exporter-h24.monitoring.svc.cluster.local:9221`), ciascuno con **`honorLabels: false`**, `labels` e `relabelConfigs` espliciti per garantire **`source: docker-h24`** e **`host`** (`truenas`, `mcp-host`).
   - Rimozione rule `POST /api/v1/write` per `10.10.20.12/32` da `IngressRoute/vmsingle-internal` e aggiornamento commento `CT 103` → `talos-fw`.
2. Eliminare i vecchi PVC NFS `victoria-monitoring-grafana`, `vmsingle-vm` e `kubectl delete statefulset vmalertmanager-vm -n monitoring`.
3. Validare con `helm template` / `--dry-run` e lanciare `helm upgrade --install victoria-monitoring vm/victoria-metrics-k8s-stack --namespace monitoring --version 0.72.5 -f monitoring/vm-stack-values.yaml`.
4. **Copia dati senza alcun mount NFS su `talos-fw` (preservando UID/GID `472:472`)**:
   - Scalare temporaneamente a `0` `deployment/victoria-monitoring-grafana` e `deployment/vmsingle-vm` (o via spec `VM`).
   - Avviare pod effimero `busybox` su `talos-fw` (toleration `tier=h24` + `control-plane`) con mount del PVC `local-sata-bulk`; streaming `tar --numeric-owner` via SSH da TrueNAS `10.10.20.50` → `kubectl exec -i ... -- tar --numeric-owner -xf -`.
   - Eseguire e verificare `chown -R 472:472` sul volume Grafana + presenza di `/var/lib/grafana/plugins/victoriametrics-logs-datasource` (e permessi scrivibili su `vmsingle-vm`).
   - Rimuovere il pod effimero e riportare `replicas: 1` su `grafana` e `vmsingle-vm` (controllare picco RAM durante drain del backlog `vmagent-h24`).
5. **Gate 1 (PASS/FAIL)**:
   - Tutti e 5 i pod (`vmsingle-vm`, `vmagent-vm`, `vmalert-vm`, `vmalertmanager-vm-0`, `victoria-monitoring-grafana`) `Running` e `Ready` su **`talos-fw`**.
   - `VMAlertmanager/vm`, `VMSingle/vm`, `VMAgent/vm`, `VMAlert/vm` tutti in stato `operational` (non bloccati in `expanding`).
   - `deployment/victoria-monitoring-grafana` ha `strategy.type: Recreate`; zero PVC `csi-nfs-*` montati su `talos-fw`; `vmsingle-vm`, `victoria-monitoring-grafana`, `vmalertmanager-vm` tutti `Bound` su `local-sata-bulk`.
   - `https://grafana-internal.pindaroli.org/api/health` → `HTTP 200`, storico `30d` e dashboard custom/provisioned + plugin VictoriaLogs funzionanti; `https://grafana.pindaroli.org` → `HTTP 302` verso `oauth2-auth`.
   - **Alerting Telegram funzionante & pulito**: un alert sintetico di test (`severity=warning`) arriva su Telegram **e** `Watchdog` / `InfoInhibitor` risultano instradati a `null` (**zero spam** su Telegram).
   - `df -h` su `/var/mnt/sata-bulk` coerente.
- **Rollback Fase 1 (`RTO < 10 min`)**:
  1. `helm rollback victoria-monitoring -n monitoring` (se il `StatefulSet/vmalertmanager-vm` era stato ricreato con PVC, eliminarlo per ripristinare la spec `emptyDir`).
  2. Sui PV NFS `Released` (`pvc-0dfd3c3d-...`, `pvc-579945a0-...`), rimuovere `spec.claimRef`:
     `kubectl patch pv <pv> --type json -p='[{"op":"remove","path":"/spec/claimRef"}]'`
  3. Ricreare i PVC `victoria-monitoring-grafana` e `vmsingle-vm` con `storageClassName: csi-nfs-stripe-arr-conf` e **`volumeName: <pv>`** esplicito per il re-binding sui dati NFS intatti.

---

### FASE 2 — Unificazione `monitoring-h24`, SOPS Sovereignty & Pulizia Obsoleti (`blackbox-exporter`, `coredns`)
1. Creare la sorgente SOPS dichiarativa (`secrets-sops/monitoring-h24-secrets.enc.yaml` o script generatore idempotente da `secrets-sops/pve-fw-monitoring-ro.enc.yaml` + `/etc/pve/pve-root-ca.pem`) con `auth.yml` puntato a `url_prefix: http://vmsingle-vm.monitoring.svc.cluster.local:8428` e applicarla al Secret `monitoring/monitoring-h24-secrets`.
2. Aggiornare `helm-charts/monitoring-h24/` (bump `Chart.yaml` `0.1.0 → 0.2.0`):
   - Rimuovere i container `vmsingle-h24` e `vmagent-h24` dal Deployment `monitoring-h24` e rimuovere `scrape.yml` dalla ConfigMap `monitoring-h24-config`.
   - Su `pve-exporter-h24`, impostare `--web.listen-address=0.0.0.0:9221` ed esporre porta `9221` tramite nuovo Service `ClusterIP` `pve-exporter-h24:9221` (`selector: { app: monitoring-h24 }`).
   - Lasciare invariati `vector-hub`, `vmauth-h24-lb` (`10.10.20.12:8427`), `vector-hub-v20-lb` e `vector-hub-v10-lb`.
3. Applicare `helm upgrade --install monitoring-h24 helm-charts/monitoring-h24 -n monitoring -f monitoring/monitoring-h24-values.yaml`.
4. **Dismissione `monitoring/blackbox-exporter`**: eliminare `VMProbe/external-targets`, `Deployment/blackbox-exporter`, `Service/blackbox-exporter`, `ConfigMap/blackbox-exporter-config` e rimuovere `monitoring/scrapes/blackbox-exporter.yaml` dal repo.
5. **Patch `kube-system/coredns` (Opzione B)**: rimuovere `podAntiAffinity.requiredDuringSchedulingIgnoredDuringExecution` (mantenendo `preferred`), aggiungere toleration `tier=eco:NoSchedule` (`replicas: 2` invariato) e documentare la verifica post-upgrade Talos.
6. **Gate 2 (PASS/FAIL)**:
   - Pod `monitoring-h24` `3/3 Running` su `talos-fw` (`vmauth-h24`, `pve-exporter-h24`, `vector-hub`).
   - `vmagent-vm` mostra `UP` su `pve-cluster`, `pve-nodes` (`pve-fw`), `cadvisor-mcp-host` e (in `ECO`/`FULL`) `cadvisor-truenas` + `node-exporter-truenas`.
   - Query PromQL su `vmsingle-vm` verifica **`source="docker-h24"`** (non solo `exported_source`) e `host` su `container_memory_working_set_bytes` + `pve_up{id="node/pve-fw"} == 1`.
   - `http://10.10.20.12:8427/api/v1/query?query=up` (con Bearer Token RO) → `HTTP 200` servito da `vmsingle-vm`; esecuzione reale di `scripts/monitoring/collect_h24_metrics.py` → exit `0` con dati validi.
   - `IngressRoute/vmsingle-internal` non accetta più `POST /api/v1/write` (`404`/`405`).
   - `blackbox-exporter` completamente rimosso; `coredns` **`2/2 Running`** in `ECO` (1 pod su `talos-fw`, 1 su `talos-truenas`).
   - `vector-hub` continua a inoltrare log a `vlogs-0` (`0` errori); MCP `victoriametrics-h24` e `victoriametrics-k8s` entrambi operativi.
- **Rollback Fase 2 (`RTO < 3 min`)**: riapplicare la sorgente SOPS precedente (`auth.yml` → `http://127.0.0.1:8428`) e `helm rollback monitoring-h24 -n monitoring` *(nota: breve buco storico su `vmsingle-h24` pari alla durata del test)*. Eventuale ripristino `coredns` da manifest salvato prima della patch.

---

### FASE 3 — Alerting Dinamico Mode-Aware (`sync_alertmanager_silences.py`) & Hook `lab_mode_*`
1. Creare `scripts/monitoring/sync_alertmanager_silences.py`:
   - Argomenti: `--mode {off,eco,full}`, `--dry-run`.
   - Trasporto API via **Kubernetes Pod Proxy** (`/api/v1/namespaces/monitoring/pods/http:vmalertmanager-vm-0:9093/proxy/api/v2/...`): `kubectl get --raw` (`GET .../silences`), `kubectl create --raw ... -f` (`POST .../silences`), `kubectl delete --raw` (`DELETE .../silence/<id>`, **singolare**).
   - **Classificazione dinamica estesa**: `Deployment`, `StatefulSet`, `DaemonSet`, `postgresql.cnpg.io/v1 Cluster` (`postgres-main-11`/`-12`, `postgres-bitmagnet-1`), `CronJob`/`Job` (`servarr-recyclarr`, `descheduler`).
   - **Guardia `WARNING` (`exit 0`, non-bloccante)**: segnala workload con selettori/toleration ambigui o pod `Pending` fuori dalla fascia attesa per la modalità corrente. I `DaemonSet` multi-tier (`metallb-speaker`, `vector-agent`, `victoria-monitoring-prometheus-node-exporter`) con entrambe le toleration `h24`+`eco` sono **esenti** da `WARNING`.
   - **Silence distinti per schema label (`createdBy: "lab-mode-automation"`, durata `365d` rinnovata a ogni switch)**:
     - **`full`**: elimina tutti i silence `createdBy == "lab-mode-automation"`.
     - **`eco`**:
       - *Schema `node`*: `talos-pve1|talos-pve2` (`KubeNodeUnreachable|KubeNodeNotReady|KubeletDown`).
       - *Schema `job`*: `TargetDown` su `kubelet|node-exporter|pve-nodes` *(label esatte validate live via `ALERTS` prima del freeze)*.
       - *Schema `deployment` / `statefulset` / `daemonset` / `job_name`*: `KubeDeploymentReplicasMismatch`, `KubeStatefulSetReplicasMismatch`, `KubeDaemonSetRolloutStuck|KubeDaemonSetNotScheduled|KubeDaemonSetMisScheduled` (inclusi `csi-nfs-node`, `kube-flannel`, `kube-proxy`), `KubeJobNotCompleted|KubeJobFailed` (`servarr-recyclarr`, `descheduler`).
       - *Schema `pod` (regex ancorata!)*: `KubePodNotReady|KubePodCrashLooping|KubeContainerWaiting|CustomPodCrashLooping` su workload `full` (incl. `^postgres-main-(11|12)$`, `^(<deploy>)-[a-z0-9]+-[a-z0-9]+$`, `^(<sts>)-\d+$`).
     - **`off`**: come `eco` + nodo `talos-truenas` + `host="truenas"` (`truenas-host-alerts`) + `TargetDown` su `cadvisor-truenas|node-exporter-truenas` + workload `eco` (incl. `^postgres-bitmagnet-\d+$`).
2. Agganciare negli hook `scripts/infrastructure/`:
   - **`lab_mode_off.sh` e `lab_mode_eco.sh`**: **PRIMA** di `ensure_compute_off.yml` / `ensure_storage_off.yml`:
     1. `python3 "${SCRIPT_DIR}/../monitoring/sync_alertmanager_silences.py" --mode <mode>`
     2. `kubectl patch cronjob descheduler -n kube-system -p '{"spec":{"suspend":true}}'` (+ delete eventuali Job `descheduler-*` `Pending`/non completati).
   - **`lab_mode_full.sh`**: **DOPO** `ensure_compute_on.yml`:
     1. `kubectl patch cronjob descheduler -n kube-system -p '{"spec":{"suspend":false}}'`
     2. `python3 "${SCRIPT_DIR}/../monitoring/sync_alertmanager_silences.py" --mode full`
   - *Nota errore*: `exit 0` su `WARNING` garantisce nessuna interruzione spuria del `trap 'on_error $LINENO' ERR`.
3. **Gate 3 (PASS/FAIL)**:
   - Dry-run in `ECO`, `OFF` e `FULL`: `0` errori, **nessun `WARNING` falso** sui DaemonSet multi-tier, un workload sintetico non classificato scatena `WARNING` mantenendo `exit 0`.
   - Verifica live `--mode eco`: `GET .../silences` mostra silence distinti per schema label (zero silence cumulativi con matcher eterogenei in AND).
   - **Soak test ≥ `20 min` in `ECO`** (oltre `for: 15m`!): **`0` falsi positivi Telegram** su `talos-pve1`/`-pve2`, `coredns`, `csi-nfs-node`, `kube-flannel`, `kube-proxy`, `descheduler`, `postgres-main-11` e `TargetDown` (`pve-nodes`, `kubelet`).
   - Test alert reale su target attivo (`talos-fw`, `severity=warning`): notifica ricevuta su Telegram.
   - Test persistenza restart: `kubectl delete pod vmalertmanager-vm-0 -n monitoring` → silence `lab-mode-automation` ancora presenti sul PVC `1Gi` `local-sata-bulk`.
- **Rollback Fase 3 (`RTO < 1 min`)**: rimozione hook da `lab_mode_*.sh`, ripristino `descheduler` `suspend: false` (se in `FULL`), cancellazione silence `lab-mode-automation` via API `DELETE .../silence/<id>`.

---

### FASE 4 — Homepage `ECO`/`OFF`, Bifrost & Consolidamento Governance Wiki/SSoT
1. Verificare icona `grafana.png` (`HTTP 200` su `homarr-labs/dashboard-icons`) secondo la skill `homepage-manager`.
2. Aggiungere card `Grafana` nel gruppo `Core H24 (talos-fw)` in `homepage/lab_mode_eco/services.yaml` e `homepage/lab_mode_off/services.yaml` e lanciare `scripts/infrastructure/sync_homepage_mode.sh --mode eco`.
3. Aggiornare `scripts/infrastructure/sync_bifrost_mcp_mode.py`: **aggiungere** `victoriametrics_k8s` (e `victoriametrics_h24` se gestito) al gruppo `h24` in `MCP_MODE_MATRIX` usando i `name`/`client_id` verificati in Fase 0.
4. Aggiornare `wiki/entities/Monitoring.md` (architettura unificata H24, rimozione riferimento legacy `CT 103`, dismissione `blackbox-exporter`, `descheduler` mode-aware, sezione **Governance Alerting Mode-Aware**) e aggiungere il richiamo sintetico in `GEMINI.md` (§3 Golden Rules):
   > **Monitoring & Alerting Mode-Aware Rule**: ogni piano che aggiunge nuovi workload K8s (`Deployment`/`StatefulSet`/`DaemonSet`/`CNPG Cluster`/`CronJob`) o `VMRule` deve dichiararne esplicitamente il tier (`h24`, `eco`, `full`) tramite `nodeSelector`/tolerations coerenti e verificare nei Gate `python3 scripts/monitoring/sync_alertmanager_silences.py --mode <mode> --dry-run` (gestendo eventuali `WARNING`).
5. **Gate 4 (PASS/FAIL)**:
   - `homepage-local` `1/1 Running` su `talos-fw` con card `Grafana` verde in `ECO`.
   - `python3 scripts/network/validate_network.py && python3 scripts/wiki/build_wiki_context.py` exit code `0`.
   - Ciclo reale verificato (`ECO → OFF → ECO`, incl. verifica `coredns` `2/2 Running` su `talos-fw` in `OFF` e `descheduler` `suspend: true` + `0` falsi positivi Telegram per `≥ 20 min` e `0` errori `dmesg`/NFS su `talos-fw`).

---

## 4. Piano di Rollback Globale

| Livello | Procedura | RTO | Perdita Dati |
| :--- | :--- | :---: | :---: |
| **Stack `victoria-monitoring`** | `helm rollback victoria-monitoring -n monitoring`, ricreazione `StatefulSet/vmalertmanager-vm` su `emptyDir` se necessario, `kubectl patch pv <pv> --type json -p='[{"op":"remove","path":"/spec/claimRef"}]'` sui PV NFS `Released` + creazione PVC con `volumeName: <pv>`. | `< 10 min` | Zero (dati NFS originali mai toccati) |
| **Stack `monitoring-h24`** | Riapplicazione sorgente SOPS precedente (`auth.yml` → `127.0.0.1:8428`) + `helm rollback monitoring-h24 -n monitoring`. | `< 3 min` | Buco temporale solo durante il rollback su `vmsingle-h24` |
| **CoreDNS** | Ripristino manifest salvato pre-Fase 2 (`required` anti-affinity / tolerations). | `< 2 min` | Zero |
| **Alertmanager Silences & Descheduler** | Rimozione hook da `lab_mode_*.sh` + delete silence `lab-mode-automation` (`DELETE .../silence/<id>`) + `descheduler` `suspend: false`. | `< 1 min` | Zero |
