---
title: "Piano II: Gestione On-Demand User-Friendly dello Stack RAGFlow su K8s (FULL)"
type: plan
status: draft
certified_for_ai: false
created_at: 2026-12-26
last_updated: 2026-12-26
tags:
  - "#ragflow"
  - "#kubernetes"
  - "#helm"
  - "#optimization"
  - "#plan"
  - "#draft"
---

# Piano II: Gestione On-Demand User-Friendly dello Stack RAGFlow su K8s (`FULL`)

> **Percorso Canonico Wiki**: `wiki/plans/ragflow-k8s-ondemand-ingestion.md`
> **Prerequisito Obbligatorio**: Completamento e validazione del Piano I ([[ragflow-readonly-standalone-mcp-host]]).
> **Stato**: `draft` — **Richiede sessione `/grill-me` dedicata prima della stesura operativa.**

---

## 1. Obiettivo

Una volta completato il Piano I ([[ragflow-readonly-standalone-mcp-host]]), tutte le query MCP in `FULL`/`ECO`/`OFF` saranno servite dallo snapshot SQLite H24 su `VM 101` (`Always-local`). Lo stack RAGFlow su Kubernetes (`ragflow-system`: `ragflow` 3–6 GiB RAM, `ragflow-infinity-0` 2–4 GiB RAM, `ragflow-redis` 512 MiB–1 GiB RAM) servirà **esclusivamente durante le sessioni di ingestion** di nuovi documenti.

L'obiettivo di questo Piano II è risparmiare RAM e CPU sul cluster Kubernetes in modalità `FULL` quando non è in corso alcuna ingestion, rendendo al contempo l'avvio e lo spegnimento di RAGFlow **semplici e user-friendly**.

---

## 2. Nota di Design Obbligatoria — Discussione `/grill-me` Pendente

> [!IMPORTANT]
> **Da discutere in dettaglio con l'utente prima di finalizzare questo piano**:
> **Come avviare e fermare RAGFlow completo on-demand in una maniera realmente user-friendly** (senza dover ricordare comandi `helm`/`kubectl` lunghi o gestire manualmente 3 workload separati).

### Temi da Chiarire nel `/grill-me` del Piano II
1. **Granularità dello spegnimento a riposo in `FULL`**:
   - **Opzione A (Full-stack on-demand — massimo risparmio ~5,5 GiB RAM)**: tenere a `replicas: 0` tutti e tre i workload in `ragflow-system` (`ragflow`, `ragflow-infinity-0`, `ragflow-redis`) quando non si fa ingestion, accendendoli insieme solo per la sessione di caricamento documenti + `ragflow-sync.sh`.
   - **Opzione B (Split leggero — WebUI sempre pronta, solo worker a 0)**: tenere acceso il pod `ragflow` in modalità leggera (`--disable-taskexecutor --disable-datasync`, `admin.enabled: false`) + `infinity` + `redis`, scalando a `0`/`1` solo un Deployment `ragflow-worker` dedicato.
2. **Interfaccia utente ("user-friendly") per avviare/fermare RAGFlow**:
   - Comando rapido integrato in `./go` (es. `./go ragflow up` / `./go ragflow down` / `./go ragflow status`) che attende il `Ready` dei pod e apre/stampa direttamente l'URL `https://ragflow-internal.pindaroli.org`;
   - Integrazione con **Hermes Agent** / tool dedicato o webhook/bottone da **Homepage** / **n8n** / **Telegram**;
   - Eventuale **auto-shutdown per inattività** (es. spegnimento automatico dopo N ore di idle o al termine di `ragflow-sync.sh --shutdown-after-sync`).
3. **Coerenza con `GEMINI.md` (Helm-First vs `SCHEMA.md` §9 Soft Stop)**:
   - Valutare se gestire on/off via `helm upgrade --set ...` oppure tramite *Soft Stop* documentato in `wiki/SCHEMA.md` §9 (`kubectl scale`), garantendo che nessun `helm upgrade` futuro riaccenda involontariamente i pod o crei drift.
4. **Tempi di cold-start e safety net**:
   - Misurare il tempo reale di avvio da freddo di `ragflow-infinity-0` (liveness probe `initialDelaySeconds: 60`) + `ragflow` v0.27.1 e gestire eventuali timeout/attese nello script user-friendly.
   - Verificare che prima dello spegnimento non ci siano task di parsing ancora in corso in Redis/Postgres (check di quiescenza automatico per evitare corruzioni).

---

## Relazioni
- Prerequisito: [[ragflow-readonly-standalone-mcp-host]]
- Entità: [[Talos_Cluster]], [[MCP_Platform]], [[Homepage]]
- Pattern: [[go-launcher-script-pattern]]

---

## 💾 Stato di Ripristino (AI Save-State)
- **Fase Attiva**: Bozza (`draft`) in attesa del completamento del Piano I ([[ragflow-readonly-standalone-mcp-host]]).
- **Ultima Azione Completata**: Creazione scheda Piano II con annotazione esplicita della discussione `/grill-me` sull'avvio user-friendly di RAGFlow completo on-demand.
- **Prossimo Passo Operativo**: Al termine del Piano I, avviare `/grill-me` sui 4 punti della Sezione 2 e trasformare questa bozza in piano operativo con Gate di Test bloccanti e Rollback.
- **Blocchi/Decisioni Pendenti**: Discussione `/grill-me` dedicata su UX di avvio/spegnimento on-demand user-friendly di RAGFlow completo.
