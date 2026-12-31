---
title: "Piano II: Gestione On-Demand User-Friendly, Auto-Sync e Auto-Shutdown dello Stack RAGFlow su K8s (FULL)"
type: plan
status: archived
certified_for_ai: false
created_at: 2026-12-26
last_updated: 2026-12-31
archived_at: 2026-12-31
tags:
  - "#ragflow"
  - "#kubernetes"
  - "#helm"
  - "#pgvector"
  - "#optimization"
  - "#plan"
---

# Piano II: Gestione On-Demand User-Friendly, Auto-Sync e Auto-Shutdown dello Stack RAGFlow su K8s (`FULL`)

> **Percorso Canonico Wiki**: `wiki/plans/ragflow-k8s-ondemand-ingestion.md`
> **Prerequisiti Completati**:
> - Piano I ([[ragflow-readonly-standalone-mcp-host]], archiviato `2026-12-26`)
> - Piano Parte 1 K8s Elastico H24 ([[k8s-elastic-h24-part1-pve-fw]], archiviato `2026-12-30` — migrazione `ragflow-mcp:1.2.0` e `ragflow-snapshot-exporter:1.2.0` su `postgres-main` `pgvector` H24 su `pve-fw`).
> **Pattern Applicati**: [[script-harness-integration-pattern]], [[SCHEMA]] (§6 IaC, §12 Test-Driven Verification).
> **Stato Revisione**: Consolidato a seguito di Red-Team Review architetturale (`2026-12-31`, tutte le criticità P0/P1/P2 risolte nel design).

---

## 1. Obiettivo, Contesto Verificato e Decisioni Architetturali (`/grill-me` + Red-Team `2026-12-31`)

### 1.1 Stato Attuale Verificato (Live & Repo)
- **Retrieval H24 (`OFF`, `ECO`, `FULL`)**: tutte le query MCP (`ragflow-mcp:1.2.0` su `VM 101`) leggono direttamente dal database `ragflow_ro` (`pgvector 0.8.1` + `tsvector` + `unaccent`) su `postgres-main` (`10.10.20.57:5432`, Primary `postgres-main-10` su `talos-fw`).
- **Ingestion (`FULL` only)**: lo stack `ragflow-system` su K8s (`helm-charts/ragflow` `v0.2.4`, release `ragflow` rev `13`) gira con 3 workload pesanti sui worker `tier=full`:
  - `Deployment/ragflow` (`infiniflow/ragflow:v0.27.1`): `3–6 GiB` RAM, `1.5–6` CPU. **Nessun `readinessProbe`/`livenessProbe`**.
  - `StatefulSet/ragflow-infinity` (`infiniflow/infinity:v0.7.3-x64-v3`): `2–4 GiB` RAM, `1–2` CPU. Solo `livenessProbe` (`initialDelaySeconds: 60`), **nessun `readinessProbe`**, `terminationGracePeriodSeconds: 30` (default). PV locale `pv-ragflow-infinity` (`local-postgres`) con `nodeAffinity` vincolata esclusivamente a **`talos-pve2`**.
  - `StatefulSet/ragflow-redis` (`valkey/valkey:8`): `512 MiB–1 GiB` RAM, `200–500m` CPU. **Nessun `readinessProbe`**. `volumeClaimTemplates.storageClassName: local-postgres` (campo immutabile; PVC live `redis-data-ragflow-redis-0` già bound su NFS `csi-nfs-stripe-arr-conf`). Espone un `PodDisruptionBudget/ragflow-redis-pdb` con `minAvailable: 1` (intero), che a `replicas: 0` genera `KubePdbNotEnoughHealthyPods` permanente in `FULL`.
- **Database `rag_flow` verificato live (`postgres-main-10`)**:
  - `update_time` è `bigint` in **millisecondi Unix** (es. `1798645471726` = `2026-12-30T15:44:31Z`).
  - `document`: `722` righe (`status='1'`, `run='3'`); `task`: `774` righe (`progress=1`, `active_tasks=0`); `knowledgebase`: `5` dataset attivi (`6.340` chunk in `ragflow_ro`).
- **Drift Values/SOPS verificato**: `ragflow/values-hybrid.yaml` contiene placeholder `<SOPS_ENCRYPTED>`, `redis.storage.className: csi-nfs-stripe-arr-conf` (incompatibile con lo StatefulSet immutabile, causa fallimento rev `5`) e omette `snapshotExporter`, mentre `secrets-sops/ragflow-values.enc.yaml` duplica tutte le sezioni non segrete e `snapshotExporter` in rev `13` era sopravvissuto via `--reuse-values`/`--set`.
- **Problema da risolvere**: in modalità `FULL` lo stack `ragflow-system` consuma **~5,5–11 GiB di RAM** a vuoto anche quando non si sta ingerendo alcun documento, e la sincronizzazione verso `ragflow_ro` richiede oggi un lancio manuale.

### 1.2 Decisioni Architetturali Approvate

| ID | Area | Decisione Approvata | Motivazione / Vincolo |
| :--- | :--- | :--- | :--- |
| **D1** | Stato a riposo in `FULL` | **Full-stack a `replicas: 0`** (`ragflow`, `ragflow-infinity`, `ragflow-redis`) | Massimo risparmio RAM (~5,5–11 GiB) e CPU in `FULL`; zero impatto sulle query MCP (servite H24 da `ragflow_ro` su `pve-fw`). |
| **D2** | Interfaccia Utente & KISS | **Script CLI sul Mac (`scripts/ragflow/ragflow-ctl.sh`) esposto solo in `./go`** (`up` / `down` / `status` / `sync`), senza voce in `scripts/mcp_tools.yaml`; `ragflow-sync.sh` ridotto a thin wrapper | Zero nuovi servizi su K8s, zero duplicazione logica sync, zero rebuild inutili di `homelab-executor` (coerente con [[script-harness-integration-pattern]]). |
| **D3** | Sync Automatico & Lifecycle-Coupled Suspend | **CronJob `*/15` con `suspend: true` di default**, riattivato (`suspend: false`) da `ragflow-ctl.sh up` a boot completato e risospeso (`suspend: true`) da `ragflow-ctl.sh down`, dall'auto-shutdown (`k8s_scale.go`) e da `lab_mode_eco.sh`/`lab_mode_off.sh` | Elimina **96 pod inutili/giorno** in `FULL` a riposo e **96 Job falliti/giorno + alert `KubeJobFailed` (24h)** in `ECO`/`OFF`; mantiene dirty-check `<1s` quando acceso e sync finale garantito prima dello spegnimento. |
| **D4** | Auto-Shutdown Anti-Dimenticanza | **Spegnimento automatico dopo `2h` di inattività reale** (solo a parsing fermo, previo sync finale + re-check anti-TOCTOU + attesa terminazione pod `ragflow`) | Disaccoppia `last_activity` (tutte le tabelle attive di `rag_flow` + `max(creationTimestamp, startTime)` del pod) dal fingerprint dirty-check; non spegne mai uno stack in avvio o durante upload/troubleshooting/chat. |
| **D5** | Coerenza Helm-First vs Runtime | **Default `replicas: 0` (con guard Sprig `hasKey`) e `suspend: true` in `helm-charts/ragflow`** + scaling/suspend runtime via K8s API / `kubectl` | Mantiene pulita la `helm history`, impedisce riaccensioni involontarie durante futuri `helm upgrade` e usa lo stesso meccanismo da CLI e in-cluster. |
| **D6** | Pulizia Values / SOPS (Opzione A + A1) | **`ragflow/values-hybrid.yaml` come unica SSoT in chiaro** (zero `<SOPS_ENCRYPTED>`, `redis.storage.className: local-postgres` commentato per immutabilità StatefulSet) + **`secrets-sops/ragflow-values.enc.yaml` ridotto a solo overlay delle 8 chiavi segrete** | Chiude definitivamente il drift storico a 3 sorgenti; diff Git 100% leggibili; deploy deterministico con `-f ragflow/values-hybrid.yaml -f <(sops -d secrets-sops/ragflow-values.enc.yaml)` senza `--reuse-values` né tocchi manuali allo StatefulSet. |
| **D7** | Alerting & Graceful Lifecycle | **Disabilitazione `ragflow-redis-pdb`** (`redis.pdb.enabled: false`), **`readinessProbe` reali** su `redis`/`infinity`/`ragflow`, **`terminationGracePeriodSeconds: 120`** su `infinity` (`60` su `ragflow`) | Elimina il falso positivo permanente `KubePdbNotEnoughHealthyPods` in `FULL`, impedisce falsi `Ready` (Nginx statico `200` / Infinity in replay WAL) e protegge la WAL locale di Infinity da `SIGKILL` a 30s. |
| **D8** | Integrazione Power Modes (`ECO`/`OFF`) | **Hook automatico in `lab_mode_eco.sh` e `lab_mode_off.sh`** (prima di `ensure_compute_off.yml`): se RAGFlow è acceso invoca `ragflow-ctl.sh down` (sync + shutdown ordinato; blocca se c'è un parsing attivo) e sospende/pulisce sempre il CronJob | Evita perdita di sync, corruzione WAL su `talos-pve2` durante `talosctl shutdown --force` e riavvii involontari di RAGFlow al successivo `lab_mode_full.sh`. |

---

## 2. Architettura Tecnica

```mermaid
flowchart TB
  subgraph MAC["Mac Studio (CLI ./go)"]
    CTL["scripts/ragflow/ragflow-ctl.sh\nup | down | status | sync"]
    SYNCW["scripts/ragflow/ragflow-sync.sh\n(thin wrapper -> ragflow-ctl.sh sync)"]
    LMODE["lab_mode_eco.sh / lab_mode_off.sh\n(hook pre-shutdown -> down + suspend CJ)"]
    SYNCW --> CTL
    LMODE -->|se replicas > 0| CTL
  end

  subgraph K8S_FULL["K8s ragflow-system (tier=full)"]
    RED["StatefulSet/ragflow-redis\n(replicas: 0, no PDB, readinessProbe)"]
    INF["StatefulSet/ragflow-infinity\n(replicas: 0, talos-pve2, grace 120s, readinessProbe)"]
    RAG["Deployment/ragflow\n(replicas: 0, grace 60s, readinessProbe :9380)"]
    CJ["CronJob/ragflow-snapshot-exporter\n(*/15 * * * *, default suspend: true, tier=full)\nv1.3.0: lock + dirty-check + quiescence + idle-shutdown"]
    SA["ServiceAccount + Role (ragflow-system)\npods get/list; scale 3 workload; patch CJ"]
    CJ -.-> SA
    SA -.->|1. scale=0 + wait pod gone| RAG
    SA -.->|2. scale=0| INF
    SA -.->|2. scale=0| RED
    SA -.->|3. suspend: true| CJ
  end

  subgraph K8S_H24["K8s cnpg-system (talos-fw, H24)"]
    PG_SRC[("postgres-main\nDB: rag_flow\n(metadati + quiescenza + activity)")]
    PG_RO[("postgres-main\nDB: ragflow_ro\n(pgvector + tsvector H24 + advisory_lock)")]
  end

  CTL -->|up: scale 1 ordinato + wait Ready + CJ suspend=false| RED
  CTL -->|down: CJ suspend=true + quiescence + sync + scale 0 ordinato| CJ
  RAG <--> PG_SRC
  RAG <--> INF
  RAG <--> RED
  CJ -->|1. advisory lock + dirty-check + quiescence| PG_SRC
  CJ -->|2. fetch chunks/vec se dirty| INF
  CJ -->|3. atomic COPY + Parity Gate| PG_RO
```

### 2.1 Evoluzione `ragflow-snapshot-exporter` (`v1.2.0` → `v1.3.0`)
Modifiche in `docker/ragflow-snapshot-exporter/` (Go stdlib `net/http` + token ServiceAccount in-cluster, zero `client-go`):

1. **Serializzazione Mutua (`pg_try_advisory_lock`) & Nota Lock `TRUNCATE`**:
   - Poiché `CronJob.spec.concurrencyPolicy: Forbid` **non** blocca l'esecuzione concorrente tra un Job schedulato e un Job manuale (`kubectl create job --from=cronjob/...`), l'exporter acquisisce all'avvio un lock session-level fisso `SELECT pg_try_advisory_lock(<const_int64>)` su `ragflow_ro`.
   - Se già occupato: in modalità CronJob esce con codice `0` (`"another exporter run in progress; skipping"`); in modalità manuale (`--wait-lock` o `--fail-if-locked`) attende brevemente o fallisce in modo esplicito.
   - Correggere il commento in `target_postgres.go:99`: in PostgreSQL `TRUNCATE TABLE` acquisisce un lock `ACCESS EXCLUSIVE` per tutta la transazione (~14–22s, bloccando le `SELECT` concorrenti di `ragflow-mcp`); il fast-path dirty-check garantisce che questo lock avvenga solo in presenza di modifiche reali.

2. **Check Stato Stack & Guardia Anti-Boot-Race (`--skip-if-down`)**:
   - Interroga K8s API su `Deployment/ragflow` (`spec.replicas`, `status.readyReplicas`) e pod `app.kubernetes.io/component=ragflow`:
     - Se `spec.replicas == 0` e `--skip-if-down=true` → esce subito con codice `0` (`"RAGFlow stack is scaled to 0; nothing to do."`).
     - **Fail-safe cold-start**: se `spec.replicas > 0` ma `status.readyReplicas == 0` oppure nessun pod `ragflow` ha timestamp valido (`max(pod.metadata.creationTimestamp, pod.status.startTime)`), esce con codice `0` (`"RAGFlow stack is starting up; skipping sync and auto-shutdown"`) — impedendo sia errori `connection refused` verso Infinity in boot sia auto-shutdown prematuri quando `status.startTime` è ancora nil.

3. **Unica Sessione PG (`REPEATABLE READ READ ONLY`), Quiescenza Sicura & Fix Dataset Vuoti**:
   - `fetchSourceState` (unificato con `fetchPostgresMetadata` su una sola connessione `rag_flow`) estrae in modo coerente:
     - **`active_parsing`** (senza falsi busy permanenti da righe orfane in `task`):
       - `SELECT count(*) FROM document WHERE status = '1' AND run IN ('1', '5')` (`RUNNING` / `SCHEDULE`);
       - `SELECT count(*) FROM task t JOIN document d ON d.id = t.doc_id WHERE d.status = '1' AND d.run IN ('1', '5') AND t.progress >= 0 AND t.progress < 1` (più check dedicato per eventuali task KB-level `t.task_type <> ''` con `t.progress >= 0 AND t.progress < 1` e `t.update_time` recente, validato in Fase 0).
       - Se `active_parsing > 0`: **salta sia sync sia shutdown** (`exit 0` in CronJob, `exit 3` con `--fail-if-busy` usato da `ragflow-ctl.sh down` / `sync`).
     - **Fix dataset vuoti (`main.go:76`)**: in RAGFlow la tabella Infinity `ragflow_<tenant>_<kb_id>` è creata pigramente al primo chunk indicizzato. Se `!ok` in `tableSet` **e** `ds.ChunkNum == 0`, loggare `"skipping empty dataset <name> (no Infinity table yet)"` e proseguire con `0` chunk; fallire solo se `ds.ChunkNum > 0` e la tabella manca.

4. **Disaccoppiamento Dirty-Check vs `last_activity`**:
   - **Fast-Path Dirty-Check (`--only-if-dirty`)**: calcola un digest SHA-256 deterministico **del solo scope esportato in `ragflow_ro`**:
     - tutte le righe ordinate di `knowledgebase WHERE status = '1'` (`id|name|description|embd_id|chunk_num|doc_num|update_time`);
     - tutte le righe ordinate di `document WHERE status = '1' AND run = '3'` appartenenti a KB attivi (`id|kb_id|name|size|chunk_num|update_time`).
     - Confronta il digest con `source_fingerprint` in `ragflow_ro.snapshot_meta`: se identico → **no-op immediato (<100 ms)** senza toccare Infinity né acquisire `ACCESS EXCLUSIVE` su `ragflow_ro`.
     - *(Limite noto documentato: modifiche dirette a singoli chunk in Infinity che non aggiornino `document.update_time` / `chunk_num` richiedono `ragflow-ctl.sh sync`, che forza `ONLY_IF_DIRTY=false`).*
   - **`last_activity` (per `--auto-shutdown-idle=2h`)**: calcolato separatamente come `max` (convertendo i `bigint` millisecondi con `time.UnixMilli` in UTC) tra:
     - `max(ragflow_pod.creationTimestamp, ragflow_pod.startTime)`;
     - `max(update_time)` di `knowledgebase`, `document` (**tutti** i `run`, inclusi upload `run='0'` e parse falliti `run='4'`), `task`, `file` e `conversation`.
     - Evita di spegnere RAGFlow mentre l'utente carica documenti, analizza errori o usa la chat UI.

5. **Auto-Shutdown Ordinato + Re-Check Anti-TOCTOU + Auto-Suspend CronJob**:
   - Attivo solo con `--auto-shutdown-idle > 0` (abilitato nel CronJob, disabilitato `0` nei Job one-shot manuali).
   - Se `now - last_activity >= 2h` **E** `active_parsing == 0`:
     1. Se `dirty == true`, esegue il sync completo verso `ragflow_ro`; se il sync fallisce, **NON spegne lo stack** (fail-safe).
     2. **Re-check anti-TOCTOU (<10 ms)**: rilegge `active_parsing` e `last_activity` da `rag_flow` immediatamente prima dello shutdown; se nel frattempo è partita un'attività o un parsing, annulla lo spegnimento (`exit 0`).
     3. **Shutdown ordinato reale**:
        - `PATCH /apis/apps/v1/namespaces/ragflow-system/deployments/ragflow/scale` (`{"spec":{"replicas":0}}`);
        - **Polling** su `GET /api/v1/namespaces/ragflow-system/pods?labelSelector=app.kubernetes.io/component=ragflow` finché `len(items) == 0` (timeout `90s`; se scade, logga errore e abortisce per sicurezza);
        - `PATCH .../statefulsets/ragflow-infinity/scale` e `.../statefulsets/ragflow-redis/scale` (`{"spec":{"replicas":0}}`).
     4. **Auto-suspend CronJob**: `PATCH /apis/batch/v1/namespaces/ragflow-system/cronjobs/ragflow-snapshot-exporter` (`{"spec":{"suspend":true}}`).

6. **CI Hardening**: aggiungere uno step bloccante `go test -v ./...` in `.github/workflows/docker-ragflow-snapshot-exporter.yml` prima del build/push Docker su GHCR.

---

### 2.2 Aggiornamento Helm Chart (`0.2.4` → `0.3.0`), Pulizia SOPS Overlay (A + A1), Probe & RBAC

- **Parametrizzazione `replicas` sicura in Helm/Sprig**:
  - In `templates/ragflow.yaml`, `templates/infinity.yaml`, `templates/redis.yaml` **NON usare `| default 1`** (in Sprig `0` è falsy e verrebbe sovrascritto da `1`!). Usare:
    ```yaml
    replicas: {{ if hasKey .Values.ragflow "replicas" }}{{ .Values.ragflow.replicas }}{{ else }}1{{ end }}
    ```
    *(idem per `infinity` e `redis`, con default `1` in `helm-charts/ragflow/values.yaml` e `replicas: 0` esplicito in `ragflow/values-hybrid.yaml`)*.
- **Tiering `tier=full` (`GEMINI.md` §3 — Monitoring & Alerting Mode-Aware Rule)**:
  - Parametrizzare `nodeSelector` (`{{- with .Values.<comp>.nodeSelector }}`) su `Deployment/ragflow`, `StatefulSet/ragflow-infinity`, `StatefulSet/ragflow-redis` e `CronJob/ragflow-snapshot-exporter`, impostando `nodeSelector: { tier: full }` (senza toleration `tier=h24:NoSchedule`) in `ragflow/values-hybrid.yaml`.
- **Rimozione `PodDisruptionBudget/ragflow-redis-pdb` (Fix P0-1)**:
  - Avvolgere `PodDisruptionBudget` in `templates/redis.yaml:124-134` dentro `{{- if and .Values.redis.pdb .Values.redis.pdb.enabled }}`, impostando `redis.pdb.enabled: false` sia in `values.yaml` sia in `ragflow/values-hybrid.yaml`.
- **`readinessProbe` reali & `terminationGracePeriodSeconds` (Fix P1-1 & P2-4)**:
  - `templates/redis.yaml`: aggiungere `readinessProbe` (`tcpSocket: { port: redis }` o `exec: ["sh", "-c", "redis-cli -a \"$REDIS_PASSWORD\" ping | grep -q PONG"]`, `periodSeconds: 5`).
  - `templates/infinity.yaml`: aggiungere `terminationGracePeriodSeconds: 120` (protegge il flush WAL su `/var/infinity` da `SIGKILL`) e `readinessProbe` su `httpGet: { path: /admin/node/current, port: 23820 }` (`initialDelaySeconds: 5`, `periodSeconds: 5`, `timeoutSeconds: 5`, `failureThreshold: 36`).
  - `templates/ragflow.yaml`: aggiungere `terminationGracePeriodSeconds: 60` e `readinessProbe` su porta `9380` (`httpGet` sull'endpoint backend verificato in Fase 0, oppure `tcpSocket: { port: http-api }`, `initialDelaySeconds: 10`, `periodSeconds: 5`, `failureThreshold: 48`).
- **Pulizia Values / SOPS Overlay (Opzione A + A1, Fix P0-2)**:
  - **`ragflow/values-hybrid.yaml`** (unica SSoT in chiaro di tutta la config non segreta):
    - Rimuovere tutte le chiavi placeholder `<SOPS_ENCRYPTED>`.
    - Allineare tutti i valori non segreti alla release live rev `13` (`ragflow.service_conf.minio.region: "us-east-1"`, `limits.cpu: "6000m"`, ecc.).
    - Impostare `replicas: 0`, `nodeSelector: { tier: full }`, `redis.pdb.enabled: false` e la sezione `snapshotExporter` completa (`1.3.0`, `targetMode: "postgres"`, `targetPgSecretName: "ragflow-ro-db-secrets"`, `schedule: "*/15 * * * *"`, `suspend: true`, `autoShutdownIdle: "2h"`).
    - **Scelta A1 su `redis.storage.className`**: mantenere `className: "local-postgres"` con commento esplicito (`# Campo immutabile volumeClaimTemplates dello StatefulSet live; il PVC esistente redis-data-ragflow-redis-0 è già bound su csi-nfs-stripe-arr-conf`).
  - **`secrets-sops/ragflow-values.enc.yaml`**: ridurre al solo overlay delle **8 chiavi segrete** (`env.{MYSQL_PASSWORD,POSTGRES_PASSWORD,REDIS_PASSWORD}`, `ragflow.service_conf.postgres.password`, `ragflow.service_conf.minio.{user,password}`, `ragflow.service_conf.s3.{access_key,secret_key}`), eliminando ogni chiave non segreta duplicata.
  - **Comando canonico unico di deploy** (zero `--reuse-values`, zero `--set`):
    ```bash
    helm upgrade ragflow helm-charts/ragflow -n ragflow-system \
      -f ragflow/values-hybrid.yaml \
      -f <(sops -d secrets-sops/ragflow-values.enc.yaml)
    ```
  - *(Nota hygiene non bloccante: `snapshot-cronjob.yaml` continua a montare `ragflow-env-config` come in v0.2.4; l'introduzione di un utente PostgreSQL read-only dedicato su `rag_flow` per l'exporter è un miglioramento opzionale rimandabile fuori scope).*
- **RBAC Least-Privilege (`templates/snapshot-rbac.yaml`)**:
  - `ServiceAccount`: `ragflow-snapshot-exporter` (`ragflow-system`).
  - `Role` (namespace-scoped `ragflow-system`, **non** `ClusterRole`):
    - `""` / `pods`: `["get", "list"]`
    - `"apps"` / `deployments`, `deployments/scale`: `["get", "patch", "update"]`, `resourceNames: ["ragflow"]`
    - `"apps"` / `statefulsets`, `statefulsets/scale`: `["get", "patch", "update"]`, `resourceNames: ["ragflow-infinity", "ragflow-redis"]`
    - `"batch"` / `cronjobs`: `["get", "patch"]`, `resourceNames: ["ragflow-snapshot-exporter"]`
  - `RoleBinding` verso `ServiceAccount/ragflow-snapshot-exporter`.
- **CronJob (`templates/snapshot-cronjob.yaml`)**:
  - `schedule: "*/15 * * * *"`, `suspend: {{ .Values.snapshotExporter.suspend }}` (default `true` in `values-hybrid.yaml`), `concurrencyPolicy: Forbid`, `startingDeadlineSeconds: 300`, `activeDeadlineSeconds: 600`, `ttlSecondsAfterFinished: 3600`, `successfulJobsHistoryLimit: 1`, `failedJobsHistoryLimit: 1`, `serviceAccountName: ragflow-snapshot-exporter`.
  - Env: `SKIP_IF_DOWN=true`, `ONLY_IF_DIRTY=true`, `AUTO_SHUTDOWN_IDLE=2h`, `FAIL_IF_BUSY=false`.

---

### 2.3 Launcher User-Friendly sul Mac (`scripts/ragflow/ragflow-ctl.sh`) & Thin Wrapper `ragflow-sync.sh`
Conforme a [[script-harness-integration-pattern]] (descrizione sintetica ≤60 caratteri in riga 2, CWD independence, `chmod +x`, esposto **solo** in `./go`, nessuna voce in `scripts/mcp_tools.yaml`):

- **Creazione Job one-shot con override env (Fix P1-2)**:
  Poiché `kubectl create job --from=cronjob/...` non accetta override di variabili d'ambiente, il helper interno `run_exporter_job` usa la pipeline effimera client-side (conforme a Helm-First: crea solo un Job runtime derivato dal CronJob Helm):
  ```bash
  kubectl create job -n "${NAMESPACE}" --from="cronjob/${CRONJOB_NAME}" "${JOB_NAME}" --dry-run=client -o yaml \
    | kubectl set env --local -f - -o yaml \
        SKIP_IF_DOWN=false \
        ONLY_IF_DIRTY="${only_if_dirty}" \
        AUTO_SHUTDOWN_IDLE="${auto_shutdown_idle}" \
        FAIL_IF_BUSY="${fail_if_busy}" \
    | kubectl create -f -
  ```
- **`ragflow-ctl.sh up [--open]`**:
  1. **Pre-check modalità `FULL` rigoroso (Fix P2-6)**: verifica che **`talos-pve2`** sia `Ready=True` **e** `spec.unschedulable != true` (vincolo PV locale `pv-ragflow-infinity`) e che almeno un nodo `tier=full` sia schedulabile; in caso contrario errore chiaro ed exit `2`.
  2. Scala `StatefulSet/ragflow-redis` e `StatefulSet/ragflow-infinity` a `1`; attende `kubectl rollout status` / `Ready=True` reale (protetto dai nuovi `readinessProbe`, timeout `180s`).
  3. Scala `Deployment/ragflow` a `1`; attende `Ready=True` reale (`readinessProbe` su `:9380`, timeout `240s`) + verifica HTTP (non `502`/`503`) su endpoint API proxato a `:9380` via `https://ragflow-internal.pindaroli.org/<api-health-path>` (non `/` statico di Nginx!).
  4. **Solo a stack completamente Ready**, attiva il CronJob periodico: `kubectl patch cronjob ragflow-snapshot-exporter -n ragflow-system -p '{"spec":{"suspend":false}}'`.
  5. Stampa URL `https://ragflow-internal.pindaroli.org` (con `--open` apre su macOS se `uname -s == Darwin`) + nota *"Auto-sync ogni 15m e auto-shutdown attivo dopo 2h di inattività"*.
- **`ragflow-ctl.sh down [--force] [--no-sync]`**:
  1. **Anti-race immediato**: sospende `CronJob/ragflow-snapshot-exporter` (`suspend: true`) e attende l'eventuale completamento di un Job `app.kubernetes.io/component=snapshot-exporter` già `Active` (timeout `180s`).
  2. Se tutti e 3 i workload sono già a `0` → idempotente, stampa `"RAGFlow è già spento"` ed exit `0`.
  3. **Check quiescenza parsing** su `rag_flow` (`document` + `task JOIN document` via `kubectl exec` su Primary CNPG):
     - Se `active_parsing > 0` e non è passato `--force`: ripristina `suspend: false` sul CronJob, elenca i documenti in elaborazione e blocca lo spegnimento (exit `3`).
     - Se esistono documenti `run='0'` (`UNSTART`) o `run='4'` (`FAIL`), stampa un **avviso UX non bloccante** (es. *"⚠️ 1 documento caricato ma non ancora parsato (`run=0`)"*).
  4. Salvo `--no-sync`, esegue `run_exporter_job` con `ONLY_IF_DIRTY=true`, `AUTO_SHUTDOWN_IDLE=0`, `FAIL_IF_BUSY=true` e attende `Complete` (`Parity gate PASSED` o no-op pulito). Se il sync fallisce e non è passato `--force`, ripristina `suspend: false` e **interrompe lo spegnimento**.
  5. **Shutdown ordinato reale**:
     - `kubectl scale deployment/ragflow -n ragflow-system --replicas=0`;
     - attende eliminazione completa del pod (`kubectl wait --for=delete pod -n ragflow-system -l app.kubernetes.io/component=ragflow --timeout=90s`);
     - `kubectl scale statefulset/ragflow-infinity statefulset/ragflow-redis -n ragflow-system --replicas=0` e attende terminazione pod.
- **`ragflow-ctl.sh status`**:
  - Mostra tabella sintetica: repliche (`ragflow`, `infinity`, `redis`), stato `CronJob.suspend`, età pod `ragflow`, parsing attivi e doc `UNSTART`/`FAIL` in `rag_flow`, ultimo `snapshot_generated_at` in `ragflow_ro`, stato `dirty`/`in-sync` e stima tempo residuo prima dell'auto-shutdown.
- **`ragflow-ctl.sh sync`**:
  - Verifica stack `Ready` (`ragflow-infinity-0`), lancia `run_exporter_job` con `ONLY_IF_DIRTY=false`, `AUTO_SHUTDOWN_IDLE=0`, `FAIL_IF_BUSY=true` e stampa lo smoke-test di `ragflow_ro`.
- **Comportamento senza argomenti**:
  - Se stdin è un terminale interattivo (`[[ -t 0 ]]`), mostra il micro-menu `[1] Status  [2] Avvia (up)  [3] Sync & Spegni (down)  [4] Solo Sync`.
  - Se stdin **non** è un TTY (es. esecuzione non interattiva/pipe), esegue il default sicuro non distruttivo **`status`**.
- **`scripts/ragflow/ragflow-sync.sh` (thin wrapper)**:
  - Aggiornato con commento descrittivo in riga 2 (risolve `"Nessuna descrizione."` in `./go --list`) e CWD independence, delegando con `exec "$SCRIPT_DIR/ragflow-ctl.sh" sync "$@"`.

### 2.4 Integrazione Power Mode (`scripts/infrastructure/lab_mode_eco.sh` e `lab_mode_off.sh`)
Nella sezione pre-shutdown di entrambi gli script (accanto a `sync_alertmanager_silences.py` e `CronJob/descheduler`, **prima** di `ensure_compute_off.yml`):
1. Controllare se la somma delle repliche di `deploy/ragflow`, `sts/ragflow-infinity`, `sts/ragflow-redis` in `ragflow-system` è `> 0`.
2. Se `> 0`, eseguire `"${SCRIPT_DIR}/../ragflow/ragflow-ctl.sh" down` (esegue sync finale garantito + shutdown ordinato; se c'è un parsing attivo interrompe pulitamente la transizione a `ECO`/`OFF` per evitare perdita dati o corruzione WAL su `talos-pve2`).
3. Garantire comunque `kubectl patch cronjob ragflow-snapshot-exporter -n ragflow-system -p '{"spec":{"suspend":true}}'` e rimuovere eventuali Job `ragflow-snapshot-exporter` non completati (identico al blocco `descheduler`), assicurando `0` Job `Pending`/`Failed` in `ECO`/`OFF` e `0` `KubeJobFailed` al ritorno in `FULL`.

---

## 3. Mappa dei File da Creare o Modificare

| Area | File nel Repository (`k8s-lab`) | Azione | Fase |
| :--- | :--- | :---: | :---: |
| Exporter Go | `docker/ragflow-snapshot-exporter/{VERSION,main.go,postgres.go,target_postgres.go,k8s_scale.go,main_test.go}` | **Modifica / Crea** (`1.2.0` → `1.3.0`: advisory lock, quiescenza `JOIN`, fix dataset vuoti, dirty-check vs `last_activity`, anti-boot-race, anti-TOCTOU, shutdown ordinato con wait pod + auto-suspend CJ) | 1 |
| CI GHCR | `.github/workflows/docker-ragflow-snapshot-exporter.yml` | **Modifica** (aggiunta step bloccante `go test -v ./...` prima di `docker/build-push-action`) | 1 |
| Helm Chart | `helm-charts/ragflow/{Chart.yaml,values.yaml,templates/ragflow.yaml,templates/infinity.yaml,templates/redis.yaml,templates/snapshot-cronjob.yaml,templates/snapshot-rbac.yaml}` | **Modifica / Crea** (`0.2.4` → `0.3.0`: `replicas` con guard `hasKey`, `nodeSelector: tier=full`, `redis.pdb.enabled`, `readinessProbe` + `terminationGracePeriodSeconds`, RBAC minimo + `patch cronjobs`, CronJob `suspend: true` + `ttl: 3600` + `activeDeadline: 600`) | 2 |
| Values & SOPS | `ragflow/values-hybrid.yaml`, `secrets-sops/ragflow-values.enc.yaml` | **Modifica** (Opzione A + A1: `values-hybrid.yaml` SSoT in chiaro senza `<SOPS_ENCRYPTED>` + `local-postgres` documentato; `ragflow-values.enc.yaml` snellito alle sole 8 chiavi segrete) | 2 |
| CLI Mac & Power Modes | `scripts/ragflow/{ragflow-ctl.sh,ragflow-sync.sh}`, `scripts/infrastructure/{lab_mode_eco.sh,lab_mode_off.sh}` | **Crea / Modifica** (controller `./go` + thin wrapper `ragflow-sync.sh` + hook pre-shutdown in `lab_mode_eco`/`off`) | 3 |
| SSoT & Wiki | `wiki/entities/{Talos_Cluster,MCP_Platform}.md`, `wiki/patterns/script-harness-integration-pattern.md`, `wiki/plans/ragflow-k8s-ondemand-ingestion.md`, `wiki/wiki_context.md`, `todo.md` | **Modifica** (consolidamento architettura on-demand, aggiornamento `in_use_by`, chiusura piano) | 5 |

---

## 4. Fasi Operative con Gate di Test Bloccanti (`wiki/SCHEMA.md` §12)

> [!IMPORTANT]
> Non si avanza alla fase successiva se un qualsiasi controllo del Gate corrente fallisce. Le Fasi `0–4` richiedono modalità **`FULL`**; il Gate 4 include anche la verifica reale del ciclo `FULL → ECO → FULL`.

### Fase 0 — Precondizioni & Discovery Live Endpoint API e Dry-Run SOPS (Sola Lettura)
*(Nota: `update_time` in `rag_flow` è già confermato live come `bigint` in millisecondi Unix, e `VMRule/vm-kubernetes-apps` è già stata verificata live identificando `KubePdbNotEnoughHealthyPods` e `KubeJobFailed`.)*
1. Verificare modalità `FULL` tramite `kubectl get nodes` (`talos-fw`, `talos-pve1`, `talos-pve2` tutti `Ready` e worker `SchedulingEnabled` — **non** affidarsi a `lab_mode_status.sh` finché non sarà allineato a K8s H24) e `git status` pulito.
2. Con `Deployment/ragflow` attivo in `FULL`, verificare l'endpoint HTTP reale di health sul backend `:9380` (per `readinessProbe` e `ragflow-ctl.sh up`), es.:
   ```bash
   kubectl exec -n ragflow-system deploy/ragflow -- curl -sS -o /dev/null -w "%{http_code}\n" http://127.0.0.1:9380/v1/system/healthz
   curl -sk -o /dev/null -w "%{http_code}\n" https://ragflow-internal.pindaroli.org/v1/system/healthz
   ```
   *(Se `/v1/system/healthz` non esistesse in `v0.27.1`, verificare `/v1/system/version` o `/api/v1/...` o usare `tcpSocket: 9380` per la probe e un path API che restituisca JSON non-`502` per `ragflow-ctl.sh up`).*
3. Verificare live su `postgres-main` (`rag_flow`) che la query di quiescenza con `JOIN` e il check su `task_type` non generino errori SQL e misurare eventuali tempi di risposta.
4. **Gate di Test 0 (Bloccante)**:
   - `talos-pve1` e `talos-pve2` `Ready` e schedulabili.
   - Endpoint reale di health del backend `ragflow:9380` confermato (distinto dallo statico `/` di Nginx).
   - Query SQL di quiescenza (`document` + `task JOIN document`), fingerprint dirty-check e `last_activity` validate live su `rag_flow` (`0` errori).

### Fase 1 — Evoluzione `ragflow-snapshot-exporter` (`v1.3.0`), Unit Test & CI GHCR
1. Implementare in `docker/ragflow-snapshot-exporter/`:
   - `postgres.go`: unificare `fetchSourceState` + `fetchPostgresMetadata` in una singola sessione `REPEATABLE READ READ ONLY` con estrazione separata di `activeParsingCount` (`document` `run IN ('1','5')` + `task JOIN document`), `sourceFingerprint` SHA-256 sullo scope esportato, e `lastActivityUTC` (`max` ms su `knowledgebase`, `document` tutti `run`, `task`, `file`, `conversation`).
   - `target_postgres.go`: acquisizione `pg_try_advisory_lock`, `fetchTargetFingerprint`, persistenza `source_fingerprint` in `snapshot_meta`, correzione commento `ACCESS EXCLUSIVE` di `TRUNCATE`.
   - `main.go`: fix dataset vuoti (`!ok && ds.ChunkNum == 0` → skip pulito), flag/env `--skip-if-down`, `--only-if-dirty`, `--fail-if-busy`, `--auto-shutdown-idle`, flusso completo con re-check anti-TOCTOU prima dello shutdown.
   - `k8s_scale.go`: client in-cluster stdlib (`net/http` + SA token/CA) con lettura `Deployment/ragflow` (`spec.replicas`, `status.readyReplicas`), `max(pod.creationTimestamp, pod.startTime)`, fail-safe startup (`readyReplicas == 0` → skip), shutdown ordinato (`scale ragflow=0` → polling pods `== 0` timeout `90s` → `scale infinity=0`, `redis=0`), auto-suspend `CronJob/ragflow-snapshot-exporter` (`suspend: true`).
   - `main_test.go`: copertura completa di tutti i casi limite (dirty-check hit/miss, quiescenza busy skip vs fail-exit-3, dataset vuoto `chunk_num==0` senza tabella Infinity, pod `Pending` con `startTime` nil → **no shutdown**, calcolo `max(pod_start, last_activity)` con doc vecchi di 3 giorni → **no shutdown**, re-check anti-TOCTOU positivo → **abort shutdown**, sync fallito → **no shutdown**, ordine chiamate mock K8s `scale ragflow` → `poll pods` → `scale infinity/redis` → `patch cronjob suspend`, `pg_try_advisory_lock` occupato).
2. Aggiungere `go test -v ./...` in `.github/workflows/docker-ragflow-snapshot-exporter.yml` prima del build Docker.
3. Bump `VERSION` (`1.2.0` → `1.3.0`), push e verifica build/publish `ghcr.io/pindaroli/ragflow-snapshot-exporter:1.3.0` (`linux/amd64`).
4. **Gate di Test 1 (Bloccante)**:
   - `go test -v ./...` → 100% PASS in locale e nel job GitHub Actions.
   - Immagine `ghcr.io/pindaroli/ragflow-snapshot-exporter:1.3.0` disponibile su GHCR.

### Fase 2 — Aggiornamento Helm Chart (`0.3.0`), Pulizia SOPS Overlay (A + A1), Probe, RBAC & Verifica Silences
1. Aggiornare `helm-charts/ragflow/` (SemVer `0.2.4` → `0.3.0`):
   - `replicas` parametrizzato con guard `hasKey` (zero trappola Sprig `| default`) su `ragflow`, `infinity`, `redis`.
   - `nodeSelector` parametrizzato su `ragflow`, `infinity`, `redis` e `snapshot-cronjob`.
   - `redis.pdb.enabled` gate in `templates/redis.yaml` (default `false`).
   - `readinessProbe` su `redis`, `infinity` e `ragflow`; `terminationGracePeriodSeconds: 120` su `infinity` e `60` su `ragflow`.
   - Creare `templates/snapshot-rbac.yaml` (`ServiceAccount`, `Role` namespace-scoped sui 3 workload + `patch cronjobs` su `ragflow-snapshot-exporter`, `RoleBinding`).
   - Aggiornare `templates/snapshot-cronjob.yaml` (`schedule: "*/15 * * * *"`, `suspend: {{ .Values.snapshotExporter.suspend }}`, `startingDeadlineSeconds: 300`, `activeDeadlineSeconds: 600`, `ttlSecondsAfterFinished: 3600`, `successfulJobsHistoryLimit: 1`, `failedJobsHistoryLimit: 1`, `serviceAccountName`, tag `1.3.0`, env `SKIP_IF_DOWN=true`, `ONLY_IF_DIRTY=true`, `AUTO_SHUTDOWN_IDLE=2h`, `FAIL_IF_BUSY=false`).
2. Applicare la **pulizia SOPS Overlay (Opzione A + A1)**:
   - Aggiornare `ragflow/values-hybrid.yaml` come unica SSoT in chiaro (zero `<SOPS_ENCRYPTED>`, `replicas: 0`, `nodeSelector: { tier: full }`, `redis.pdb.enabled: false`, `redis.storage.className: "local-postgres"` commentato per immutabilità StatefulSet, `ragflow.service_conf.minio.region: "us-east-1"`, `snapshotExporter` `1.3.0` con `suspend: true`).
   - Snellire `secrets-sops/ragflow-values.enc.yaml` alle sole 8 chiavi segrete cifrate con SOPS (verificando con `scripts/security/check-sops-encrypted.sh`).
3. Validare localmente in dry-run prima dell'apply:
   ```bash
   helm lint helm-charts/ragflow
   helm template ragflow helm-charts/ragflow -f ragflow/values-hybrid.yaml -n ragflow-system \
     | grep -E "kind:|replicas:|tier:|PodDisruptionBudget|readinessProbe|terminationGracePeriodSeconds|suspend:"
   helm upgrade ragflow helm-charts/ragflow -n ragflow-system \
     -f ragflow/values-hybrid.yaml -f <(sops -d secrets-sops/ragflow-values.enc.yaml) --dry-run
   python3 scripts/monitoring/sync_alertmanager_silences.py --mode full --dry-run
   python3 scripts/monitoring/sync_alertmanager_silences.py --mode eco --dry-run
   python3 scripts/monitoring/sync_alertmanager_silences.py --mode off --dry-run
   ```
4. Applicare `helm upgrade ragflow helm-charts/ragflow -n ragflow-system -f ragflow/values-hybrid.yaml -f <(sops -d secrets-sops/ragflow-values.enc.yaml)`.
5. **Gate di Test 2 (Bloccante)**:
   - `helm lint`, `--dry-run` e `helm upgrade` exit `0` (nessun errore StatefulSet immutabile `ragflow-redis`).
   - `kubectl get deploy,sts -n ragflow-system` mostra `0/0` su tutti e 3 i workload; `kubectl get cronjob ragflow-snapshot-exporter -n ragflow-system` mostra `SUSPEND=True`.
   - `kubectl get pdb -n ragflow-system` → **nessuna risorsa trovata** (`ragflow-redis-pdb` rimosso; verificare in VictoriaMetrics che `kube_poddisruptionbudget_status_desired_healthy{namespace="ragflow-system"}` sia vuoto).
   - **Test sicurezza RBAC (con `--resource-name`)**:
     - `kubectl auth can-i --as=system:serviceaccount:ragflow-system:ragflow-snapshot-exporter patch deployments/scale --resource-name=ragflow -n ragflow-system` → `yes`;
     - `... patch deployments/scale --resource-name=other -n ragflow-system` → `no`;
     - `... patch cronjobs.batch --resource-name=ragflow-snapshot-exporter -n ragflow-system` → `yes`;
     - `... patch deployments/scale -n cnpg-system` → `no`; `delete pods -n ragflow-system` → `no`.
   - **Test Job one-shot a stack spento (`SKIP_IF_DOWN=true`)**: esce in `<5s` con `Succeeded` e log `"scaled to 0; nothing to do"`.
   - `sync_alertmanager_silences.py --dry-run` senza `WARNING` non gestiti in `full`/`eco`/`off`.

### Fase 3 — Implementazione CLI (`scripts/ragflow/ragflow-ctl.sh`), Thin Wrapper & Hook `lab_mode_eco`/`off`
1. Creare `scripts/ragflow/ragflow-ctl.sh` (`chmod +x`) conforme a [[script-harness-integration-pattern]] (`up [--open]`, `down [--force] [--no-sync]`, `status`, `sync`, menu interattivo TTY / default `status` non-TTY, pre-check `talos-pve2` schedulabile, pipeline `kubectl set env --local` per Job one-shot, warning doc `UNSTART`/`FAIL`, gestione `CronJob.suspend`).
2. Aggiornare `scripts/ragflow/ragflow-sync.sh` come thin wrapper con descrizione riga 2 e CWD independence verso `ragflow-ctl.sh sync`.
3. Integrare l'hook RAGFlow in `scripts/infrastructure/lab_mode_eco.sh` e `scripts/infrastructure/lab_mode_off.sh` (prima di `ensure_compute_off.yml`: se repliche `> 0` esegue `ragflow-ctl.sh down`; garantisce `suspend: true` sul CronJob e pulizia Job non completati).
4. **Gate di Test 3 (Bloccante)**:
   - `bash -n scripts/ragflow/ragflow-ctl.sh scripts/ragflow/ragflow-sync.sh scripts/infrastructure/lab_mode_eco.sh scripts/infrastructure/lab_mode_off.sh` (+ `shellcheck` se installato).
   - `./go --list | grep -i ragflow` mostra sia `ragflow-ctl.sh` sia `ragflow-sync.sh` con descrizioni pulite (nessun `"Nessuna descrizione."`).
   - `scripts/ragflow/ragflow-ctl.sh </dev/null` (non-TTY) esegue `status` con exit `0` senza bloccarsi.

### Fase 4 — Test End-to-End Reali (Cold-Start, Dirty-Check, Quiescenza, Auto-Shutdown, Ciclo `ECO`/`FULL` & MCP H24)
1. **Test Cold-Start (`up`)**: eseguire `scripts/ragflow/ragflow-ctl.sh up`, misurare il tempo reale fino a `readinessProbe` `Ready` e HTTP OK sull'endpoint API `:9380` (non `/` statico), e verificare `CronJob.spec.suspend == false`.
2. **Test Sync Forzato & Dirty-Check**:
   - Eseguire `scripts/ragflow/ragflow-sync.sh`: verificare nei log del Job che `ONLY_IF_DIRTY=false` e `AUTO_SHUTDOWN_IDLE=0` siano effettivamente applicati, `Parity gate PASSED` e scrittura `source_fingerprint` in `ragflow_ro.snapshot_meta`.
   - Lanciare subito un Job one-shot con `ONLY_IF_DIRTY=true`, `AUTO_SHUTDOWN_IDLE=0`: verificare **no-op in `<1s`** senza interrogare Infinity.
3. **Test Quiescenza su Parsing Attivo**:
   - Avviare un piccolo parsing di test in RAGFlow (o verificare in finestra di re-parse reale su un doc di prova) e lanciare `ragflow-ctl.sh down` → verificare blocco con exit `3` e elenco del documento attivo; attendere fine parse, poi verificare sync automatico/manuale pulito (rimuovendo eventuale doc di prova a fine test).
4. **Test Auto-Shutdown Reale (`AUTO_SHUTDOWN_IDLE=2m`)**:
   - Con lo stack acceso da ≥ 3 minuti e nessun parsing attivo, lanciare un Job one-shot con `AUTO_SHUTDOWN_IDLE=2m` (via `kubectl set env --local`) → verificare dai log: re-check anti-TOCTOU, `scale deploy/ragflow=0` + attesa pod eliminato, `scale infinity/redis=0`, e **`CronJob/ragflow-snapshot-exporter` tornato automaticamente a `suspend: true`**.
5. **Test Ciclo Completo `up` → `down` → `down` + RAM + MCP H24 + Transizione `FULL → ECO → FULL`**:
   - Verificare `up`, poi `down`, poi secondo `down` (idempotente, exit `0`).
   - Misurare RAM consumata prima (`kubectl top pods -n ragflow-system` + `kubectl top nodes`) e liberata dopo (`≥ 4 GiB`).
   - Con RAGFlow spento (`0/0`), eseguire chiamata MCP `ragflow_retrieval_by_name` (`dataset_name="opnsense"`, query `"wireguard"`) → risposta valida da `ragflow_ro` (`pgvector`) in `<300 ms`.
   - Verificare su `vmalert`/`Alertmanager` (dopo ≥ 15 min a stack spento in `FULL`) **`0` alert `KubePdbNotEnoughHealthyPods` e `0` alert `KubeJobFailed`**.
   - Verificare la transizione controllata **`FULL` → `ECO` → `FULL`** (o dry-run/test dell'hook in `lab_mode_eco.sh`): `0` Job `Pending`/`Failed` in `ECO`, `0` `KubeJobFailed` al rientro in `FULL`, e RAGFlow rimasto a `replicas: 0` + `suspend: true`.
6. **Gate di Test 4 (Bloccante)**:
   - Tutti e 5 gli scenari sopra superati con evidenze misurate (tempi cold-start, RAM liberata, log dirty-check, log auto-shutdown + auto-suspend, MCP OK, `0` alert spuri in `FULL` e dopo ciclo `ECO → FULL`).

### Fase 5 — Consolidamento SSoT & Chiusura Piano
1. Aggiornare `wiki/entities/Talos_Cluster.md` e `wiki/entities/MCP_Platform.md` documentando il workflow on-demand (`ragflow-ctl.sh`, CronJob lifecycle-coupled 15m, auto-shutdown 2h, SOPS overlay pulito).
2. Aggiornare `in_use_by` in `wiki/patterns/script-harness-integration-pattern.md` aggiungendo `scripts/ragflow/ragflow-ctl.sh` e `scripts/ragflow/ragflow-sync.sh` (obbligatorio per `GEMINI.md` §6).
3. Archiviare questo piano (`status: archived`, `certified_for_ai: false`, `archived_at: <data>`).
4. Eseguire validazione e rigenerazione obbligatorie:
   ```bash
   python3 scripts/network/validate_network.py && python3 scripts/wiki/build_wiki_context.py
   ```
5. **Gate di Test 5 (Bloccante)**:
   - `validate_network.py` e `build_wiki_context.py` exit `0`.
   - `git status` pulito e commit pushato su `main`.

---

## 5. Piano di Rollback

| Fase | Procedura di Rollback | RTO |
| :--- | :--- | :---: |
| **Fase 1** | Solo immagine GHCR `1.3.0`; il cluster continua a usare `1.2.0`. `git revert <sha-fase-1>`. | 0 downtime |
| **Fase 2** | `helm rollback ragflow <rev-precedente> -n ragflow-system` → ripristina `replicas: 1`, `suspend: true` e tag `1.2.0`, rimuovendo `ServiceAccount`/`Role`/`RoleBinding`. Ripulire eventuali Job residui per azzerare `KubeJobFailed`: `kubectl delete jobs -n ragflow-system -l app.kubernetes.io/component=snapshot-exporter --ignore-not-found`. Ripristinare `ragflow/values-hybrid.yaml` e `secrets-sops/ragflow-values.enc.yaml` da Git. | ~90s (cold-start) |
| **Fase 3** | Rimozione `scripts/ragflow/ragflow-ctl.sh` e `git checkout scripts/ragflow/ragflow-sync.sh scripts/infrastructure/lab_mode_eco.sh scripts/infrastructure/lab_mode_off.sh`; nessuna modifica sul cluster. | < 10s |
| **Emergenza Runtime** | 1) Bloccare prima il CronJob: `kubectl patch cronjob ragflow-snapshot-exporter -n ragflow-system -p '{"spec":{"suspend":true}}'`. 2) Accensione ordinata senza script: `kubectl scale -n ragflow-system sts/ragflow-redis sts/ragflow-infinity --replicas=1 && kubectl rollout status -n ragflow-system sts/ragflow-infinity --timeout=180s && kubectl scale -n ragflow-system deploy/ragflow --replicas=1`. *(Nota: l'avvio manuale lascia il CronJob sospeso finché non si usa `ragflow-ctl.sh up` o `patch suspend:false`.)* | ~60–90s |

---

## Relazioni
- Prerequisiti: [[ragflow-readonly-standalone-mcp-host]], [[k8s-elastic-h24-part1-pve-fw]]
- Entità: [[Talos_Cluster]], [[MCP_Platform]], [[PVE_FW]]
- Pattern: [[script-harness-integration-pattern]]
