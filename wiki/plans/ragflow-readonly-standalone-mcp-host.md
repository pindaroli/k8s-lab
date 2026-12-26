---
title: "Piano I: Backend RAG Read-Only Standalone H24 su VM 101 (mcp-host) con Snapshot SQLite da RAGFlow"
type: plan
status: archived
certified_for_ai: false
created_at: 2026-12-26
last_updated: 2026-12-26
archived_at: 2026-12-26
tags:
  - "#ragflow"
  - "#mcp-host"
  - "#pve-fw"
  - "#sqlite-vec"
  - "#fts5"
  - "#golang"
  - "#bge-m3"
  - "#plan"
---

# Piano I: Backend RAG Read-Only Standalone H24 su `VM 101` (`mcp-host`)

> **Percorso Canonico Wiki**: `wiki/plans/ragflow-readonly-standalone-mcp-host.md`
> **Piano Successivo (Separato)**: [[ragflow-k8s-ondemand-ingestion]] (avvio on-demand user-friendly di RAGFlow su K8s)
> **Pattern di Riferimento**: [[mcp-registry-package-pattern]], [[mcp-secret-projection-pattern]], [[go-launcher-script-pattern]], [[SCHEMA]] (§6 IaC, §11 Save-State, §12 Test-Driven Verification, §13 Wiki Context Refresh)
> **Stato**: Pianificazione completata via `/grill-me` (`2026-12-26`). **Nessuna modifica operativa ancora applicata.**

---

## 1. Obiettivo e Contesto Verificato

Rendere la Knowledge Base RAG (`ragflow-mcp`, usata da Hermes Agent, Antigravity e client MCP via Bifrost) **disponibile H24 in modalità `FULL`, `ECO` e `OFF`** su `pve-fw` (`VM 101 mcp-host`, `10.10.20.10`), mantenendo RAGFlow su Kubernetes (`ragflow-system`, modalità `FULL`) come unica fabbrica di ingestion (DeepDOC/OCR/tabelle, `VisionFigureParser`, chunking ed embedding `bge-m3`).

### Evidenze Verificate dal Repository (`2026-12-26`)
- **Corpus post re-parse (`2026-12-25`)**: 5 dataset (`opnsense`, `truenas`, `k8s-lab`, `kef-api`, `acinque`), **680 documenti**, **6.060 chunk** (`acinque`: 70, `k8s-lab`: 2.158, `kef-api`: 6, `opnsense`: 2.529, `truenas`: 1.297).
  - Dimensione stimata vettori `float32[1024]`: `6.060 × 1024 × 4 B ≈ 24.8 MB`.
  - Dimensione stimata DB SQLite completo (metadati + testo + `FTS5` + `sqlite-vec`): **~50–65 MB**.
- **Stack RAGFlow K8s (`helm-charts/ragflow` v0.1.2)**:
  - `ragflow`: `infiniflow/ragflow:v0.27.1` (DB metadati `rag_flow` su `postgres-main-rw.cnpg-system.svc.cluster.local:5432`).
  - `ragflow-infinity-0`: `infiniflow/infinity:v0.7.3-x64-v3`, espone **HTTP REST API su `:23820`**, Thrift su `:23817` e wire-protocol Postgres su `:5432` (Service `ClusterIP` `ragflow-infinity.ragflow-system.svc.cluster.local`).
  - Embedding: `bge-m3` Q8_0 (1024-dim, CLS pooling) su Mac Studio Metal `http://olindo-macstudio.pindaroli.org:8081/v1` (acceso di giorno, spento di notte).
- **`VM 101` (`mcp-host`, `10.10.20.10`)**:
  - 4 vCPU, **5 GiB RAM + 2 GiB swap** condivisi con 14 server MCP, `mcp-traefik`, `bifrost` (`1024m`) e `hermes-main` (`2048m`).
  - `ragflow-mcp`: container `mcp-ragflow` (`ghcr.io/pindaroli/ragflow-mcp:1.0.0`), Python 3.12 + `supergateway`, CI/CD GHCR in `.github/workflows/docker-ragflow-mcp.yml`.
  - I tool `ragflow_list_sessions` e `ragflow_reset_session` operano già su un dizionario in-memory locale (`active_sessions`), quindi sono naturalmente compatibili anche offline.

---

## 2. Decisioni Architetturali Approvate (`/grill-me` `2026-12-26`)

| ID | Area | Decisione Approvata | Motivazione / Vincolo |
| :--- | :--- | :--- | :--- |
| **D1** | Motore locale embedded | **SQLite singolo file (`sqlite-vec` + `FTS5`)** integrato in `ragflow-mcp` | Zero container extra su `VM 101`, ~50 MB RAM target (limite ≤ 150 MB), scan esatto cosine su 6k chunk in <10 ms. |
| **D2** | Strategia di routing in `ragflow-mcp` | **`Always-local`** di default (`RAGFLOW_BACKEND_MODE=local`), con switch env `live` per benchmark e rollback | Latenza costante <20 ms in `FULL`/`ECO`/`OFF`, zero circuit-breaker/timeout su K8s spento, scoring uniforme in ogni modalità. |
| **D3** | Exporter Go & accesso dati K8s | **Job Go one-shot in K8s** (`CronJob` con `suspend: true` in `helm-charts/ragflow`, immagine su GHCR) | Rispetta `GEMINI.md` §3 (*Port-Forward Policy: Debug-Only*, *K8s DNS intra-cluster*, *Helm-First*): accesso diretto a `postgres-main-rw:5432` e `ragflow-infinity:23820`, zero porte DB esposte sulla LAN. |
| **D4** | Trigger & sostituzione su `VM 101` | **Comando manuale unico dal Mac** (pre-check bloccante modalità `FULL` → lancia Job K8s → segue log → smoke-test). Push SSH con chiave SOPS dedicata + `ForceCommand` su `VM 101` (verifica SHA-256 + `mv` atomico in `/opt/mcp-fleet/ragflow-ro/ragflow.db`). Directory montata `:ro` in `ragflow-mcp` con auto-reopen su cambio `inode` | Massimo KISS per homelab (nessun CronJob a vuoto), zero permessi Docker sul Job K8s, nessuna discontinuità né bug inode del bind-mount di file singolo. |
| **D5** | Ottimizzazione pod `ragflow` su K8s | **Piano separato** → [[ragflow-k8s-ondemand-ingestion]] | Isola il blast radius di questo piano; nel Piano II si discuterà via `/grill-me` come avviare/fermare RAGFlow completo on-demand in modo user-friendly. |

---

## 3. Architettura Tecnica

```mermaid
flowchart LR
  subgraph MAC["Mac Studio (10.10.20.100)"]
    CLI["scripts/ragflow/ragflow-sync.sh\n(pre-check FULL)"]
    BGE["llama.cpp bge-m3 :8081\n(giorno ON / notte OFF)"]
  end

  subgraph K8S["K8s ragflow-system (solo FULL)"]
    PG["postgres-main-rw:5432\n(DB rag_flow)"]
    INF["ragflow-infinity:23820\n(HTTP REST v0.7.3)"]
    JOB["Job Go one-shot\nragflow-snapshot-exporter"]
    PG -->|metadati kb/doc| JOB
    INF -->|chunk + q_1024_vec| JOB
  end

  subgraph VM101["VM 101 mcp-host (10.10.20.10, H24)"]
    FC["SSH ForceCommand\nSHA-256 + PRAGMA + mv atomico"]
    DB["/opt/mcp-fleet/ragflow-ro/ragflow.db\n(SQLite: FTS5 + sqlite-vec)"]
    MCP["mcp-ragflow (v1.1.0)\nmount /data:ro + auto-reopen inode"]
    CLI -.->|1. kubectl create job| JOB
    JOB -->|2. SSH push + SHA-256| FC
    FC --> DB
    DB -->|read-only| MCP
    MCP -->|query embed 2.5s timeout\nfallback BM25 di notte| BGE
  end
```

### 3.1 Schema SQLite (`ragflow.db`)
Il file generato dall'exporter Go è auto-contenuto e aperto in sola lettura (`file:/data/ragflow.db?mode=ro`):
- `snapshot_meta(key TEXT PRIMARY KEY, value TEXT)`: `schema_version`, `generated_at`, `source_ragflow_version`, `source_infinity_version`, `embed_model`, `embed_dim` (`1024`), `dataset_count`, `document_count`, `chunk_count`, `sha256_manifest`.
- `datasets(id TEXT PRIMARY KEY, name TEXT NOT NULL, description TEXT, embd_id TEXT, chunk_num INTEGER, doc_num INTEGER, create_time INTEGER, update_time INTEGER)`.
- `documents(id TEXT PRIMARY KEY, dataset_id TEXT NOT NULL, name TEXT NOT NULL, size INTEGER, chunk_num INTEGER, run TEXT, create_time INTEGER, update_time INTEGER)`.
- `chunks(rowid INTEGER PRIMARY KEY, id TEXT UNIQUE NOT NULL, dataset_id TEXT NOT NULL, document_id TEXT NOT NULL, document_name TEXT NOT NULL, content TEXT NOT NULL, important_keywords TEXT, page_num TEXT, positions TEXT, available INTEGER NOT NULL DEFAULT 1)`.
- `chunks_fts` (`VIRTUAL TABLE USING fts5(content, important_keywords, document_name, content='chunks', content_rowid='rowid', tokenize='unicode61 remove_diacritics 2')`): indice full-text BM25 sincronizzato al build.
- `chunks_vec` (`VIRTUAL TABLE USING vec0(chunk_rowid INTEGER PRIMARY KEY, embedding float[1024] distance_metric=cosine)`): indice vettoriale `sqlite-vec` popolato con i vettori `float32[1024]` estratti da Infinity senza ricalcolo.
- Indici ausiliari: `idx_documents_dataset_id`, `idx_chunks_dataset_doc`, `idx_datasets_name_lower`.

### 3.2 Exporter Go (`docker/ragflow-snapshot-exporter/`)
- **Linguaggio & Dipendenze**: Go 1.23+, `github.com/jackc/pgx/v5` (Postgres), `net/http` stdlib (Infinity HTTP REST `:23820`), `sqlite-vec` + SQLite (`ncruces/go-sqlite3` + `asg017/sqlite-vec-go-bindings/ncruces` pure-Go WASM oppure CGO `mattn/go-sqlite3` — da confermare in Fase 1 in base alle performance su 6k insert), `golang.org/x/crypto/ssh` (o `openssh-client` nel container) per il push autenticato.
- **Algoritmo idempotente**:
  1. Legge da `postgres-main-rw` (`rag_flow`): tutti i `knowledgebase` attivi (`status = '1'`) e i `document` (`status = '1'`, `run = '3'`/`DONE`).
  2. Scopre le tabelle tenant su Infinity (`GET /databases/default_db/tables`) e scarica tutti i chunk in batch (`limit`/`offset` o partizionamento per `kb_id`/`doc_id`) estraendo `id`, `kb_id`, `doc_id`, `docnm_kwd`, `content_with_weight`, `important_kwd`, `page_num_int`, `position_int`, `available_int`, `q_1024_vec`.
  3. Scrive `ragflow.db` in `/tmp/` con `PRAGMA journal_mode=DELETE`, `PRAGMA page_size=4096`, `VACUUM`, `PRAGMA optimize`, `PRAGMA integrity_check`.
  4. **Gate interno bloccante prima del trasferimento**: verifica che `sqlite.dataset_count == pg.dataset_count`, `sqlite.document_count == pg.document_count`, `sqlite.chunk_count == expected_infinity_chunks` (con tolleranza 0) e che ogni vettore abbia lunghezza `1024` senza `NaN`/`Inf`. In caso di discrepanza, **esce con codice != 0 e NON trasferisce nulla su `VM 101`**.
  5. Calcola SHA-256 e invia via SSH (`BatchMode=yes`, chiave dedicata montata da Secret SOPS) allo script `ForceCommand` su `VM 101` (`/opt/mcp-fleet/ragflow-ro/receive-snapshot.sh`).

### 3.3 `ragflow-mcp` v1.1.0 (`docker/mcp/in-house/ragflow-mcp/`)
- **Nuova dipendenza**: `sqlite-vec` in `pyproject.toml` (`uv.lock` aggiornato, wheel `linux/amd64` standard).
- **Variabili d'ambiente**:
  - `RAGFLOW_BACKEND_MODE=local` (`local` | `live`; default `local` su `VM 101`).
  - `RAGFLOW_SQLITE_PATH=/data/ragflow.db`.
  - `RAGFLOW_EMBED_URL=http://olindo-macstudio.pindaroli.org:8081/v1`.
  - `RAGFLOW_EMBED_MODEL=bge-m3`.
  - `RAGFLOW_EMBED_TIMEOUT=2.5` (secondi, connect + total).
- **Auto-reopen su cambio inode**: prima di ogni query legge `os.stat(db_path).st_ino` e `st_mtime_ns`; se diversi dall'handle aperto, chiude e riapre `sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)` caricando `sqlite_vec.load(conn)`. Zero lock, zero necessità di `docker restart`.
- **Algoritmo di Retrieval**:
  1. Filtra per `dataset_ids` (e opzionalmente `document_name` con la stessa logica fuzzy di `find_document_by_name`).
  2. Esegue ricerca `FTS5` BM25 (sanitizzando la query per sintassi FTS5) sui candidati → top-N candidati con rank BM25.
  3. Tenta embedding della query su `RAGFLOW_EMBED_URL/embeddings` con timeout `2.5s`:
     - **Successo (giorno, Mac acceso — `search_mode: "hybrid"`)**: esegue cosine similarity su `chunks_vec`, calcola score ibrido normalizzato (combinazione pesata cosine + BM25 / RRF `k=60`, tarato nel benchmark di Fase 3 rispetto a RAGFlow live), applica `similarity_threshold` e paginazione `page`/`page_size`.
     - **Errore/Timeout/ConnectionRefused (notte, Mac spento — `search_mode: "bm25_fallback"`)**: usa direttamente i risultati `FTS5` BM25 con score normalizzato in `(0, 1]` (per compatibilità con `similarity_threshold`), **senza sollevare errori**, popolando `metadata.search_mode = "bm25_fallback"` e `metadata.embed_fallback_reason`.
- **Compatibilità Tool MCP**: tutti gli 8 tool esistenti mantengono firma e struttura JSON di risposta compatibili (`code: 0`, `data.chunks`, `data.total`, più blocco `metadata` arricchito con `backend`, `search_mode`, `snapshot_generated_at`). `ragflow_list_sessions` e `ragflow_reset_session` restano invariati (in-memory).

---

## 4. Mappa dei File da Creare o Modificare

| Area | File / Risorsa | Operazione | Fase |
| :--- | :--- | :--- | :--- |
| Exporter Go | `docker/ragflow-snapshot-exporter/{go.mod,go.sum,main.go,Dockerfile,VERSION}` | Nuovo tool Go + immagine multi-stage | 1 |
| CI/CD GHCR | `.github/workflows/docker-ragflow-snapshot-exporter.yml` | Build & push `ghcr.io/pindaroli/ragflow-snapshot-exporter:<version>` (`linux/amd64`) | 1 |
| Segreti SOPS | `secrets-sops/ragflow-snapshot-ssh.enc.yaml` | Nuova chiave SSH dedicata Ed25519 (privata in Secret K8s per il Job) | 2 |
| `VM 101` | `/opt/mcp-fleet/ragflow-ro/` + `/opt/mcp-fleet/ragflow-ro/receive-snapshot.sh` + `~/.ssh/authorized_keys` (chiave ristretta `command=...`) | Ricezione sicura SHA-256 + `PRAGMA integrity_check` + `mv` atomico | 2 |
| Helm K8s | `helm-charts/ragflow/{Chart.yaml,values.yaml,templates/snapshot-cronjob.yaml}` + `ragflow/values-hybrid.yaml` | Bump SemVer `0.1.2` → `0.2.0`; aggiunta `CronJob` (`suspend: true`) | 2 |
| Launcher Mac | `scripts/ragflow/ragflow-sync.sh` | Comando unico manuale: pre-check `FULL` → `kubectl create job` → follow logs → smoke-test `VM 101` | 2 |
| `ragflow-mcp` | `docker/mcp/in-house/ragflow-mcp/{pyproject.toml,uv.lock,VERSION,src/ragflow_claude_mcp/client/local_sqlite.py,src/ragflow_claude_mcp/server.py,tests/test_local_sqlite.py}` | Bump `1.0.0` → `1.1.0`; backend SQLite `sqlite-vec` + `FTS5`, fallback notturno, auto-reopen inode | 3 |
| Compose `VM 101` | `docker/mcp/docker-compose.yaml` (`ragflow-mcp`) | Immagine `1.1.0`, mount `/opt/mcp-fleet/ragflow-ro:/data:ro`, env `RAGFLOW_BACKEND_MODE=local`, `RAGFLOW_EMBED_URL`, `mem_limit: 256m` | 3 |
| SSoT & Wiki | `wiki/entities/{MCP_Platform,PVE_FW}.md` (+ eventuale `RAGFlow.md`), `wiki/wiki_context.md`, `todo.md` | Consolidamento architettura e rigenerazione contesto | 5 |

---

## 5. Fasi Operative con Gate di Test Bloccanti

> [!IMPORTANT]
> Non si avanza alla fase successiva se un qualsiasi controllo del Gate corrente fallisce. Tutte le fasi 0–3 richiedono modalità **`FULL`**; la Fase 4 simula esplicitamente modalità **`OFF`** e **notte** (Mac `:8081` irraggiungibile).

### Fase 0 — Precondizioni & Discovery Live Schema (Sola Lettura)
1. Verificare modalità `FULL` (`scripts/infrastructure/lab_mode_status.sh`) e `git status` pulito.
2. Verificare da `talos`/`kubectl` in sola lettura lo schema reale di:
   - Postgres `rag_flow`: colonne esatte di `knowledgebase` e `document` + conteggi baseline (`5` dataset, `680` doc, somma `chunk_num`).
   - Infinity v0.7.3 (`ragflow-infinity-0:23820`): lista tabelle (`GET /databases/default_db/tables`), schema colonne (conferma esatta nome colonna vettori `q_1024_vec` e formato JSON restituito da `GET /databases/default_db/tables/<table>/docs`), meccanismo di paginazione/scan completo su tutti i 6.060 chunk.
3. Registrare 5 query di riferimento (1 per dataset: `opnsense`, `truenas`, `k8s-lab`, `kef-api`, `acinque`) eseguendo `ragflow_retrieval_by_name` contro RAGFlow K8s **live** e salvando i top-5 chunk/score come baseline per il benchmark di Fase 3.
4. **Gate di Test 0 (Bloccante)**:
   - Schema Postgres e payload JSON Infinity verificati live (nessuna ipotesi non verificata su nomi colonne o paginazione).
   - Baseline conteggi annotata (`kb_count`, `doc_count`, `chunk_count`).
   - Baseline 5 query live salvata in `scratch/` (o report temporaneo di verifica).

### Fase 1 — Sviluppo & Build CI/CD dell'Exporter Go (`ragflow-snapshot-exporter`)
1. Implementare `docker/ragflow-snapshot-exporter/` (Go) con:
   - Lettura Postgres (`pgx`) + lettura paginata Infinity HTTP `:23820`.
   - Generazione SQLite (`datasets`, `documents`, `chunks`, `chunks_fts`, `chunks_vec`, `snapshot_meta`).
   - Self-check di parità conteggi e integrità (`PRAGMA integrity_check`, validazione vettori 1024-dim finiti).
   - Flag `--dry-run` (genera e valida il DB in locale senza push SSH) e push SSH verso `VM 101`.
2. Creare `.github/workflows/docker-ragflow-snapshot-exporter.yml` e pubblicare `ghcr.io/pindaroli/ragflow-snapshot-exporter:0.1.0` (`linux/amd64`).
3. **Gate di Test 1 (Bloccante)**:
   - `go test ./...` → 100% PASS (inclusi unit test su parser payload Infinity, creazione `FTS5` + `sqlite-vec`, check parità conteggi).
   - Workflow GitHub Actions verde e immagine `ghcr.io/pindaroli/ragflow-snapshot-exporter:0.1.0` pullabile da GHCR.

### Fase 2 — Infrastruttura Push Sicuro su `VM 101`, Helm `CronJob` & Launcher Mac
1. Generare coppia di chiavi Ed25519 dedicata (`ragflow-snapshot-sync`) cifrando la privata in `secrets-sops/ragflow-snapshot-ssh.enc.yaml` e applicando il Secret `ragflow-snapshot-ssh` in `ragflow-system`.
2. Su `VM 101` (`10.10.20.10`):
   - Creare `/opt/mcp-fleet/ragflow-ro/` (`olindo:olindo`, permessi `755`) e lo script `receive-snapshot.sh` (`750`) che riceve lo stream/file in `.incoming/ragflow.db.new`, verifica SHA-256 + `sqlite3 ... "PRAGMA integrity_check;"` + `SELECT value FROM snapshot_meta WHERE key='chunk_count'`, quindi esegue `mv` atomico su `/opt/mcp-fleet/ragflow-ro/ragflow.db` (e mantiene 1 copia `.prev` di backup).
   - Aggiungere la chiave pubblica in `~olindo/.ssh/authorized_keys` con restrizioni strette (`restrict,command="/opt/mcp-fleet/ragflow-ro/receive-snapshot.sh"`).
3. Aggiornare `helm-charts/ragflow/` (SemVer `0.1.2` → `0.2.0`):
   - Aggiungere `templates/snapshot-cronjob.yaml` (`suspend: true`, `concurrencyPolicy: Forbid`, `ttlSecondsAfterFinished: 86400`, monta `ragflow-env-config` e `ragflow-snapshot-ssh`).
   - `helm lint helm-charts/ragflow` e `helm upgrade ragflow helm-charts/ragflow -n ragflow-system ...`.
4. Creare `scripts/ragflow/ragflow-sync.sh` sul Mac:
   - Pre-check modalità `FULL` (verifica raggiungibilità API K8s e pod `ragflow-infinity-0` `Ready`; se fallisce, stampa `ERRORE: il lab non è in modalità FULL. Attiva FULL prima di sincronizzare lo snapshot.` ed esce con codice `2`).
   - Lancia `kubectl create job -n ragflow-system --from=cronjob/ragflow-snapshot-exporter ragflow-sync-$(date +%Y%m%d-%H%M%S)`, attende completamento (`kubectl wait --for=condition=complete`), stampa i log e verifica lo snapshot su `VM 101`.
5. **Gate di Test 2 (Bloccante)**:
   - **Test negativo pre-check**: lanciare `ragflow-sync.sh --simulate-non-full` (o con `KUBECONFIG` non valido) → si blocca immediatamente con exit code != 0 e messaggio chiaro senza creare nulla.
   - **Test end-to-end reale in `FULL`**: eseguire `scripts/ragflow/ragflow-sync.sh` → Job `Complete`, log confermano **parità 100%** (`dataset_count`, `document_count`, `chunk_count` uguali alla baseline Fase 0).
   - **Verifica su `VM 101`**: `/opt/mcp-fleet/ragflow-ro/ragflow.db` presente (~50–65 MB), `sqlite3 /opt/mcp-fleet/ragflow-ro/ragflow.db "PRAGMA integrity_check;"` = `ok`, conteggi in `datasets`, `documents`, `chunks`, `chunks_vec` identici alla sorgente K8s.
   - **Verifica sicurezza SSH**: tentativo di eseguire un comando arbitrario (`ssh -i ... olindo@10.10.20.10 id`) con la chiave del Job viene bloccato dal `ForceCommand`.

### Fase 3 — Backend SQLite in `ragflow-mcp` (v1.1.0), Deploy su `VM 101` & Benchmark Qualità
1. Implementare `LocalSQLiteRAGFlowClient` in `docker/mcp/in-house/ragflow-mcp/src/ragflow_claude_mcp/client/local_sqlite.py` e integrarlo in `server.py` (`RAGFLOW_BACKEND_MODE=local|live`), con:
   - Auto-reopen su cambio `st_ino`/`st_mtime_ns`.
   - Ricerca ibrida (`bge-m3` via `http://olindo-macstudio.pindaroli.org:8081/v1` timeout `2.5s` + `sqlite-vec` cosine + `FTS5` BM25).
   - Fallback automatico notturno `bm25_fallback` con metadati trasparenti.
   - Unit test completi in `tests/test_local_sqlite.py` (inclusi: hybrid, timeout/refused fallback, swap atomico/reopen inode, tutti gli 8 tool MCP).
2. Aggiornare `VERSION` (`1.0.0` → `1.1.0`), push su `main` per build GHCR (`ghcr.io/pindaroli/ragflow-mcp:1.1.0`).
3. Aggiornare `docker/mcp/docker-compose.yaml` (`ragflow-mcp`: tag `1.1.0`, volume `/opt/mcp-fleet/ragflow-ro:/data:ro`, env `RAGFLOW_BACKEND_MODE=local`, `RAGFLOW_SQLITE_PATH=/data/ragflow.db`, `RAGFLOW_EMBED_URL=http://olindo-macstudio.pindaroli.org:8081/v1`, `RAGFLOW_EMBED_TIMEOUT=2.5`, `mem_limit: 256m`) e deployare con `scripts/mcp/deploy_mcp_host.sh`.
4. **Gate di Test 3 (Bloccante — Parità & Benchmark Qualità)**:
   - `pytest` in `docker/mcp/in-house/ragflow-mcp/` → 100% PASS.
   - `mcp-ragflow` `Up (healthy)` su `VM 101`; `ragflow_list_datasets`, `ragflow_list_documents_by_name`, `ragflow_get_chunks`, `ragflow_list_sessions`, `ragflow_reset_session` tutti funzionanti via Bifrost/MCP.
   - **Benchmark comparativo su ≥ 5 query note** (`opnsense`, `truenas`, `k8s-lab`, `kef-api`, `acinque`): confrontare top-5 risultati tra:
     1. RAGFlow K8s `live` (baseline Fase 0);
     2. SQLite `hybrid` (`bge-m3` + BM25);
     3. SQLite `bm25_fallback` (notturno).
     - **Criterio di PASS**: in modalità `hybrid`, ≥ 80% delle query restituisce nel top-5 il documento/sezione atteso dalla baseline live; in `bm25_fallback`, risultati pertinenti senza errori con `metadata.search_mode == "bm25_fallback"`.
   - **Test live swap senza restart**: rilanciare `scripts/ragflow/ragflow-sync.sh` mentre `mcp-ragflow` è attivo → verifica che `metadata.snapshot_generated_at` si aggiorni automaticamente alla query successiva senza riavviare `mcp-ragflow` (`RestartCount == 0`).

### Fase 4 — Simulazione Reale `OFF` e Notte + Budget Risorse `VM 101`
1. **Simulazione modalità `OFF` (RAGFlow K8s irraggiungibile)**:
   - Bloccare temporaneamente dal network namespace di `mcp-ragflow` qualsiasi traffico verso la rete K8s/Traefik (o verificare con `RAGFLOW_BASE_URL=http://127.0.0.1:1` / drop verso `10.10.10.0/24` e `ragflow-internal`) mantenendo raggiungibile solo il Mac `:8081`.
   - Eseguire le 5 query via MCP/Bifrost → tutte rispondono con `metadata.search_mode == "hybrid"`.
2. **Simulazione notte (Mac Studio `:8081` irraggiungibile — drop SYN realistico senza RST)**:
   - `sudo nsenter -t $(docker inspect -f '{{.State.Pid}}' mcp-ragflow) -n iptables -I OUTPUT -d 10.10.20.100 -p tcp --dport 8081 -j DROP`
   - Eseguire le 5 query via MCP/Bifrost → verificare fallback automatico a `bm25_fallback`, latenza totale ≤ 3 s (timeout embed + <20 ms FTS5), zero errori MCP per Hermes/Antigravity.
   - Rimuovere la regola `iptables -D ...` e verificare il rientro immediato in modalità `hybrid` alla query successiva.
3. **Misura risorse `VM 101`**:
   - Eseguire `docker stats --no-stream mcp-ragflow` sotto carico di 20 query consecutive + a riposo.
4. **Gate di Test 4 (Bloccante)**:
   - Modalità `OFF` simulata: 5/5 query PASS in `hybrid`, latenza p95 < 250 ms.
   - Modalità `OFF + Notte` simulata: 5/5 query PASS in `bm25_fallback`, nessun errore, latenza controllata dal timeout `RAGFLOW_EMBED_TIMEOUT`, recovery automatico a `hybrid` al ripristino di `:8081`.
   - Consumo RAM `mcp-ragflow`: **≤ 150 MiB** (target ~50–90 MiB), CPU a riposo ~0%.
   - Test end-to-end da **Hermes Agent** (o client MCP via Bifrost) in simulazione `OFF`.

### Fase 5 — Consolidamento SSoT & Chiusura Piano
1. Aggiornare `wiki/entities/MCP_Platform.md`, `wiki/entities/PVE_FW.md` (e creare/aggiornare `wiki/entities/RAGFlow.md` se necessario) documentando il flusso `ragflow-sync.sh` e lo snapshot H24 su `VM 101`.
2. Eseguire validazione e rigenerazione obbligatorie:
   ```bash
   python3 scripts/network/validate_network.py && python3 scripts/wiki/build_wiki_context.py
   ```
3. Archiviare questo piano (`status: archived`, `certified_for_ai: false`, `archived_at: <data>`) e procedere eventualmente al Piano II ([[ragflow-k8s-ondemand-ingestion]]).
4. **Gate di Test 5 (Bloccante)**:
   - `validate_network.py` e `build_wiki_context.py` exit `0`.
   - `git status` pulito e commit pushato su `main`.

---

## 6. Piano di Rollback

| Fase | Procedura di Rollback | Impatto / Tempo |
| :--- | :--- | :--- |
| **Fase 1** | Nessun impatto su produzione (solo codice/immagine GHCR). `git revert <sha-fase-1>`. | 0 downtime |
| **Fase 2** | `helm rollback ragflow <rev-precedente> -n ragflow-system`; rimuovere la riga `ForceCommand` da `~olindo/.ssh/authorized_keys` su `VM 101` e `/opt/mcp-fleet/ragflow-ro/`. `ragflow-mcp` non è ancora stato toccato. | 0 downtime |
| **Fase 3 (emergenza 10 s)** | Impostare `RAGFLOW_BACKEND_MODE=live` in `docker/mcp/docker-compose.yaml` (o ripristinare tag `ghcr.io/pindaroli/ragflow-mcp:1.0.0`) e lanciare `scripts/mcp/deploy_mcp_host.sh`. `mcp-ragflow` torna immediatamente a interrogare RAGFlow K8s live. | ~10 s |
| **Snapshot corrotto** | Su `VM 101`: `mv /opt/mcp-fleet/ragflow-ro/ragflow.db.prev /opt/mcp-fleet/ragflow-ro/ragflow.db` (auto-reopen immediato su cambio inode). | <1 s |
| **Fase 4** | Le regole `iptables` di simulazione sono effimere nel network namespace del container: rimozione via `iptables -D` (o `docker restart mcp-ragflow`). | <5 s |

---

## 7. Rischi Accettati & Fuori Scope

- **Freshness manuale**: nuovi documenti caricati in RAGFlow su K8s diventano visibili via MCP solo dopo aver eseguito `scripts/ragflow/ragflow-sync.sh` in modalità `FULL` (accettato per design KISS — D4).
- **Scoring notturno (`bm25_fallback`)**: con Mac Studio spento la ricerca è puramente lessicale (BM25 `FTS5`), quindi query puramente semantiche o cross-lingua (es. domanda in italiano su manuale inglese senza termini condivisi) hanno recall inferiore rispetto a `hybrid` diurno. La risposta lo segnala esplicitamente nei metadati (`search_mode: "bm25_fallback"`).
- **Fuori scope**: spegnimento/alleggerimento on-demand di RAGFlow su K8s in `FULL` → demandato al Piano II ([[ragflow-k8s-ondemand-ingestion]]).

## Relazioni
- Piano successivo: [[ragflow-k8s-ondemand-ingestion]]
- Piani correlati: [[hermes-agent-pve-fw-lxc-migration]]
- Entità: [[PVE_FW]], [[MCP_Platform]], [[Bifrost]], [[Strata]], [[Talos_Cluster]], [[TrueNAS]]
- Pattern: [[mcp-registry-package-pattern]], [[mcp-secret-projection-pattern]], [[go-launcher-script-pattern]]

---

## 💾 Stato di Ripristino (AI Save-State)
- **Fase Attiva**: Completato e archiviato (`2026-12-26`). Tutti i Gate 0–5 **PASS**.
- **Risultati Finali Verificati**:
  - **Exporter Go** `ghcr.io/pindaroli/ragflow-snapshot-exporter:0.1.2` + `helm-charts/ragflow` `0.2.2` (`CronJob/ragflow-snapshot-exporter` con `suspend: true`, `fsGroup: 1000`, Secret SOPS `ragflow-snapshot-ssh`): **5 datasets, 680 docs, 6.060 chunk, 6.060 vettori `float32[1024]`** (44 MB, parità 100%, 6 tombstone e 6 duplicati Infinity filtrati), sync end-to-end + push SSH `ForceCommand` SHA-256 in **~5.7–6.0 s**.
  - **`ragflow-mcp:1.1.0`** su `VM 101` (`RAGFLOW_BACKEND_MODE=local`, `/opt/mcp-fleet/ragflow-ro:/data:ro`, `mem_limit: 256m`): **8/8 tool MCP** verificati; benchmark **5/5 (100%)** sia `hybrid` (tutti top-1 identici al live, `p50=42.6ms`, `p95=160.4ms` su 20 query) sia `bm25_fallback` (`2.4–12.3ms` solo FTS5); swap atomico live senza restart (`restarts=0`, `snapshot_generated_at` aggiornato istantaneamente).
  - **Simulazione `OFF` / `OFF + Notte` / Recovery**: `OFF` `5/5 hybrid` (`p95=239.7ms`); `OFF + Notte` (drop `10.10.20.100:8081`) `5/5 bm25_fallback` (`p95=1551.9ms`, 0 errori); recovery automatico a `hybrid` (`p95=134.1ms`). RAM effettiva **`71 MiB / 256 MiB`**, CPU a riposo **`0.03%`**.
  - **Verifica E2E**: chiamata live `ragflow-local` (`ragflow_retrieval_by_name`) confermata con `metadata.backend: local_sqlite`, `search_mode: hybrid`, `snapshot_generated_at: 2026-12-26T05:52:44Z`.
- **Prossimo Passo Operativo**: Piano II [[ragflow-k8s-ondemand-ingestion]] (sessione `/grill-me` dedicata per ottimizzazione/avvio on-demand di RAGFlow su K8s).
- **Blocchi/Decisioni Pendenti**: Nessuno.
