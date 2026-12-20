---
title: "Piano: Integrazione Bifrost MCP Gateway (Code Mode + Profili Header) in cline-sync"
type: plan
status: archived
certified_for_ai: false
completed_at: 2026-12-20
created_at: 2026-12-20
tags:
  - "#plan"
  - "#bifrost"
  - "#cline"
  - "#mcp"
  - "#skills"
  - "#antigravity"
---

# Piano: Integrazione Bifrost MCP Gateway (Code Mode + Profili Header) in `cline-sync`

Piano consolidato a valle del `/grill-me` per sfruttare al massimo le feature MCP di **Bifrost v2.9.2** (`Code Mode` + filtro per-header `x-bf-mcp-include-clients` + mode-awareness `FULL`/`ECO`/`OFF`) in **Cline (VS Code)**, mantenendo tutto **data-driven e allineato idempotentemente** tramite la skill globale `cline-sync` (`~/.gemini/config/skills/cline-sync/`).

---

## 1. Decisioni Architetturali Approvate

1. **Separazione dei piani (Zero-SPOF)**:
   - **Antigravity** resta **diretto su `mcp-traefik :8100`** (piano di gestione e recovery indipendente da Bifrost; nessuna modifica a `~/.gemini/config/mcp_config.json` né alle skill esistenti).
   - **Cline** (e Hermes) usano **Bifrost** (`https://bifrost-internal.pindaroli.org/mcp`, HTTPS TLS verificato, zero IP hardcoded) per tutti i server MCP remoti gestiti da Bifrost.
2. **Code Mode selettivo su Bifrost (`is_code_mode_client: true`)**:
   - Abilitato in `docker/mcp/bifrost/config.json` **solo sui 3 server più verbosi** (che da soli rappresentano **262 tool su 379**, il 69% del peso):
     - `truenas` (128 tool → ~4 meta-tool)
     - `github` (73 tool → ~4 meta-tool)
     - `arrstack` (61 tool → ~4 meta-tool)
   - I restanti **9 server leggeri** (`opnsense` 24, `talos` 23, `kef` 21, `kubernetes` 19, `google_contacts` 9, `ragflow` 8, `meross` 6, `tuya` 6, `gemini_deepsearch` 1 = 117 tool) restano in modalità MCP standard (1-hop diretto, minima latenza).
   - Beneficio automatico anche su **Hermes** (riduzione da `379` → `~121` tool in `FULL`).
3. **Profili tematici dichiarativi via header (`x-bf-mcp-include-clients`)**:
   - File dichiarativo versionato in Git accanto alla SSoT di Bifrost: **`docker/mcp/bifrost/cline-profiles.json`**.
   - **4 profili** generati in Cline (`~/.cline/data/settings/cline_mcp_settings.json`):
     - **`bifrost-infra`**: `opnsense, kubernetes, talos, truenas, ragflow` (~78 tool in `FULL`, ~28 in `ECO`, ~24 in `OFF`)
     - **`bifrost-dev`**: `github, ragflow, gemini_deepsearch` (~13 tool)
     - **`bifrost-home`**: `arrstack, kef, meross, tuya, google_contacts` (~46 tool)
     - **`bifrost-all`**: nessun filtro header, espone tutti i client Bifrost attivi nella modalità corrente (~121 tool in `FULL`)
4. **Deduplicamento 100% Data-Driven in `cline-sync` (Zero Liste Cablate)**:
   - `sync_cline.py` legge **`docker/mcp/bifrost/config.json`** (SSoT Git di Bifrost) e **`docker/mcp/bifrost/cline-profiles.json`** (nessuna dipendenza di rete, nessuna credenziale SOPS richiesta, 100% offline e deterministico).
   - Estrae i path URL da tutti i `connection_string` di `bifrost/config.json` (es. `http://mcp-traefik:8100/opnsense/mcp` → `/opnsense/mcp`).
   - Confronta i path URL dei server in `~/.gemini/config/mcp_config.json`: ogni server remoto il cui path è già coperto da Bifrost viene **automaticamente escluso** dalla copia diretta in Cline (e gli 11 server diretti `:8100` precedentemente importati vengono puliti automaticamente come `DELETE_ORPHAN`).
   - I server **non coperti da Bifrost** (`uml-mcp` + i 12 `stdio` locali sul Mac) restano sincronizzati normalmente da `mcp_config.json`.
   - **Guardrail su nuovi client**: se un client presente in `bifrost/config.json` non è elencato in nessun profilo filtrato di `cline-profiles.json`, `sync_cline.py --dry-run` stampa un **`WARNING`** esplicito (il client resta comunque raggiungibile tramite `bifrost-all`).
   - **Orphan tracking & preservazione stato**: tutti i profili `bifrost-*` sono tracciati in `~/.cline/data/settings/.antigravity-sync-state.json`; i nuovi profili nascono con `"disabled": true` e per quelli esistenti vengono sempre preservati `disabled`, `autoApprove` e `timeout`.

---

## 2. Schema di `docker/mcp/bifrost/cline-profiles.json`

```json
{
  "bifrost_url": "https://bifrost-internal.pindaroli.org/mcp",
  "profiles": {
    "bifrost-infra": {
      "description": "Homelab infrastructure, K8s/Talos, TrueNAS and RAGFlow KB",
      "include_clients": ["opnsense", "kubernetes", "talos", "truenas", "ragflow"]
    },
    "bifrost-dev": {
      "description": "GitHub, RAGFlow KB and Gemini DeepSearch",
      "include_clients": ["github", "ragflow", "gemini_deepsearch"]
    },
    "bifrost-home": {
      "description": "Media stack (Servarr), KEF audio, Meross/Tuya smart plugs and Contacts",
      "include_clients": ["arrstack", "kef", "meross", "tuya", "google_contacts"]
    },
    "bifrost-all": {
      "description": "All active Bifrost MCP clients (mode-aware FULL/ECO/OFF)",
      "include_clients": null
    }
  }
}
```

---

## 3. Fasi di Implementazione

### Fase 1 — Code Mode su Bifrost + `cline-profiles.json`
1. Aggiornare `docker/mcp/bifrost/config.json` aggiungendo `"is_code_mode_client": true` ai client `truenas`, `github` e `arrstack`.
2. Creare `docker/mcp/bifrost/cline-profiles.json` con i 4 profili approvati.
3. Allineare `/opt/mcp-fleet/bifrost/config.json` su `mcp-host` (`10.10.20.10`) e riavviare `bifrost`.
4. Verificare live su `https://bifrost-internal.pindaroli.org/mcp`:
   - `tools/list` senza header → confermare riduzione da `379` a `~121` tool (con i 4 meta-tool di Code Mode).
   - `tools/list` con ciascun header `x-bf-mcp-include-clients` dei 3 profili filtrati (`bifrost-infra`, `bifrost-dev`, `bifrost-home`).
   - Verifica che `sync_bifrost_mcp_mode.py` continui a funzionare senza regressioni.

### Fase 2 — Aggiornamento Skill Globale `cline-sync`
1. Estendere `~/.gemini/config/skills/cline-sync/scripts/sync_cline.py`:
   - Nuovi flag opzionali: `--bifrost-config PATH` (default `/Users/olindo/prj/k8s-lab/docker/mcp/bifrost/config.json`), `--bifrost-profiles PATH` (default `<dir di bifrost-config>/cline-profiles.json`), `--no-bifrost` (escape hatch per sincronizzazione diretta legacy).
   - Parsing di `bifrost/config.json` → set di path URL normalizzati coperti da Bifrost + set di `client_id` validi.
   - Auto-deduplicamento dei server in `mcp_config.json` il cui path URL coincide con un client Bifrost (riportati come `DELEGATED_TO_BIFROST` nel report, rimossi da Cline se prima erano gestiti come diretti).
   - Generazione dei profili `bifrost-*` da `cline-profiles.json` come server `streamableHttp` con eventuale `"headers": {"x-bf-mcp-include-clients": "..."}`.
   - Validazione incrociata:
     - `WARNING` se un `client_id` in `bifrost/config.json` non appartiene a nessun profilo filtrato.
     - `WARNING` se un profilo in `cline-profiles.json` cita un `client_id` inesistente in `bifrost/config.json`.
2. Aggiornare `~/.gemini/config/skills/cline-sync/SKILL.md` documentando il routing Bifrost data-driven, i flag CLI e il file `cline-profiles.json`.

### Fase 3 — Verifica Test-Driven & Consolidamento
1. **Dry-run**: eseguire `sync_cline.py --dry-run --project /Users/olindo/prj/k8s-lab --project /Users/olindo/prj/pindaroli-arr-helm` e verificare:
   - `11` vecchi server diretti `:8100` marcati `DELETE_ORPHAN` (deduplicati automaticamente via path URL).
   - `4` profili `bifrost-*` marcati `CREATE` con `disabled: true` e header `x-bf-mcp-include-clients` corretti.
   - `13` server non-Bifrost (`uml-mcp` + 12 `stdio` locali) `UNCHANGED`.
   - `0` warning di disallineamento tra `config.json` e `cline-profiles.json`.
2. **Apply controllato** (previa conferma utente) + **secondo `--dry-run`** → `Total pending changes: 0`.
3. **Test reale in Cline (VS Code)**: abilitare `bifrost-infra` e/o `bifrost-dev`, verificare il conteggio tool ridotto e l'esecuzione di almeno un tool standard e un tool in Code Mode.
4. **Consolidamento Wiki**: aggiornare `wiki/entities/Bifrost.md`, archiviare `wiki/plans/cline-sync-global-skill.md` e questo piano a completamento, ed eseguire `python3 scripts/network/validate_network.py && python3 scripts/wiki/build_wiki_context.py`.
