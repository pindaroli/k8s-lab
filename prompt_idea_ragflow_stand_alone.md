# Prompt di Pianificazione — RAGFlow Read-Only Standalone su `pve-fw` (`VM 101 mcp-host`) per Modalità `OFF`/`ECO`

> Usa questo prompt in una nuova sessione (consigliato `/grill-me` seguito da `/plan`) **dopo** il completamento della migrazione Hermes su `VM 101` (`wiki/plans/hermes-agent-pve-fw-lxc-migration.md`), quando il profilo RAM reale di `mcp-host` a regime sarà già consolidato.

---

## Prompt

Prima di proporre soluzioni, leggi `GEMINI.md`, `rete.json`, `storage.json`, `docker/mcp/docker-compose.yaml`, `docker/mcp/in-house/ragflow-mcp/` e `wiki/plans/hermes-agent-pve-fw-lxc-migration.md`.

Voglio progettare e pianificare (**solo pianificazione e intervista `/grill-me`, nessuna modifica operativa adesso**) un **backend RAG read-only ultra-leggero H24 su `pve-fw` (`VM 101 mcp-host`, `10.10.20.10`)** affinché `ragflow-mcp` (usato da Hermes Agent, Antigravity e client MCP via Bifrost) continui a servire le query sulla knowledge base **anche in modalità `ECO` e `OFF`**, quando il cluster Kubernetes (`pve1`/`pve2`), TrueNAS, `postgres-main` e `ragflow-infinity-0` sono spenti.

### Architettura di riferimento desiderata (Soluzione 1: Indice embedded read-only esportato da RAGFlow)
1. **RAGFlow su K8s (`ragflow-system`, modalità `FULL`) resta l'unica fabbrica di ingestion**:
   - Upload documenti, parsing DeepDOC/OCR/tabelle, eventuale `VisionFigureParser`, chunking ed embedding `bge-m3` (1024-dim su Mac Studio Metal `http://olindo-macstudio.pindaroli.org:8081/v1`) continuano a girare esclusivamente su K8s in modalità `FULL`.
   - Corpus di riferimento attuale: 5 dataset (`opnsense`, `truenas`, `k8s-lab`, `kef-api`, `acinque`), ~680 documenti, ~4.757 chunk (~19 MB di vettori `float32` 1024-dim + ~15–20 MB di testo/metadati → ~40–50 MB complessivi).
2. **Export/Sync deterministico in Go da RAGFlow `FULL` → snapshot read-only su `VM 101` (approccio KISS)**:
   - Un tool/script idempotente scritto in **Go** (eseguibile in `FULL`, manualmente dopo ogni ingestion e/o via job periodico) estrae dai database di RAGFlow (`postgres-main` + `ragflow-infinity-0`) dataset, documenti, chunk, metadati e **vettori `1024-dim` già calcolati** (senza ricalcolare gli embedding) in un indice embedded compatto (es. singolo file SQLite con `sqlite-vec` + `FTS5`).
   - Trasferimento su `VM 101` (`/opt/mcp-fleet/ragflow-ro/`) e verifica automatica di integrità/conteggio rispetto alla sorgente.
   - **Ottica KISS sulla continuità:** una breve **discontinuità di servizio** durante la replicazione/aggiornamento dello snapshot è **accettabile** se semplifica sensibilmente l'implementazione (nessun obbligo di zero-downtime complesso o swap atomico sofisticato se stop/replace/start o pausa breve è più pulito e affidabile).
3. **Lettura ultra-leggera su `VM 101` (`mcp-host`) per modalità `OFF`/`ECO`/`FULL`**:
   - Budget risorse rigoroso su `VM 101` (5 GiB RAM + 2 GiB swap condivisi con 14 server MCP, `mcp-traefik`, `bifrost` 1024m e `hermes-main` 2048m): il componente read-only deve consumare **≤ 150 MB di RAM** (target ~50 MB) e ~0 CPU a riposo.
   - **Ricerca ibrida (di giorno, Mac Studio acceso)**: embedding della sola query via `http://olindo-macstudio.pindaroli.org:8081/v1` (`bge-m3`) con timeout breve (es. 2–3 s) + ricerca vettoriale (`sqlite-vec`) combinata con full-text BM25 (`FTS5`, fusione RRF o pesata).
   - **Degradazione elegante notturna (Mac Studio spento/irraggiungibile)**: fallback automatico e immediato a ricerca **BM25 full-text (`FTS5`)**, segnalando chiaramente nei metadati della risposta la modalità usata (`hybrid` vs `bm25_fallback`), senza errori bloccanti per Hermes/MCP.
4. **Compatibilità trasparente con `ragflow-mcp`**:
   - Analizza `docker/mcp/in-house/ragflow-mcp` e proponi il design più pulito per mantenere compatibili i tool MCP esistenti (`ragflow_list_datasets`, `ragflow_list_documents`, `ragflow_list_documents_by_name`, `ragflow_get_chunks`, `ragflow_retrieval`, `ragflow_retrieval_by_name`) chiarendo il comportamento atteso dei tool di sessione (`ragflow_list_sessions`, `ragflow_reset_session`) quando K8s è spento.

### Decisioni da chiarire con me via `/grill-me` prima di scrivere il piano
1. **Motore locale embedded**: `SQLite (sqlite-vec + FTS5)` (zero container extra, file singolo montato `:ro` in `ragflow-mcp`) vs `Qdrant` / `LanceDB`.
2. **Strategia di routing in `ragflow-mcp`**:
   - *Always-local* (tutte le letture MCP passano sempre dallo snapshot su `VM 101`, <20 ms; RAGFlow K8s solo per ingestion e WebUI);
   - *Live-first con fallback automatico* (in `FULL` interroga RAGFlow K8s live, se irraggiungibile/timeout passa automaticamente allo snapshot locale).
3. **Estrazione vettori da Infinity (`ragflow-infinity-0`)**: verifica tecnica reale su come esportare i vettori 1024-dim da Infinity v0.27.1 (dal tool in Go), tenendo conto che una breve discontinuità durante l'export è accettabile in ottica KISS.
4. **Trigger e gestione sync (Go)**: manuale post-ingestion, cron/systemd in `FULL`, o hook automatico, e modalità di sostituzione del file su `VM 101` (sostituzione semplice con breve restart/discontinuità vs swap atomico).
5. **Ottimizzazione opzionale lato K8s (`FULL`)**: valutare se nel medesimo piano (o separato) portare il pod `ragflow` su K8s in modalità leggera (`--disable-taskexecutor --disable-datasync`, `admin.enabled: false`) con worker di ingestion separato scalato a `0` a riposo.

### Requisiti del piano finale (dopo le mie risposte al `/grill-me`)
- Salvare il piano in `wiki/plans/ragflow-readonly-standalone-mcp-host.md` conforme a `wiki/SCHEMA.md` e `GEMINI.md` (Golden Rules: GHCR CI/CD per eventuale nuova release di `ragflow-mcp`, Helm-First se si tocca K8s, nessun segreto in chiaro, nessun `kubectl patch`).
- Includere **Gate di Test bloccanti** per ogni fase, tra cui:
  - Verifica parità conteggi (dataset, documenti, chunk) tra RAGFlow K8s e snapshot SQLite.
  - Benchmark comparativo di qualità retrieval (almeno 5 query note su `opnsense`, `truenas`, `k8s-lab`): RAGFlow K8s live vs snapshot ibrido (`bge-m3` + BM25) vs fallback notturno (`BM25`-only).
  - Simulazione reale di modalità `OFF` (RAGFlow K8s irraggiungibile) e notte (Mac Studio `:8081` irraggiungibile) con misura di latenza e consumo RAM su `VM 101`.
- Includere un **piano di rollback** completo per ogni fase.
