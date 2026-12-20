---
title: "Piano: Skill Globale cline-sync (Allineamento Idempotente Antigravity -> Cline)"
type: plan
status: archived
certified_for_ai: false
superseded_by: "[[cline-sync-bifrost-mcp-integration]]"
created_at: 2026-12-20
tags:
  - "#plan"
  - "#antigravity"
  - "#cline"
  - "#skills"
  - "#mcp"
  - "#vscode"
---

# Piano: Skill Globale `cline-sync` (Allineamento Idempotente Antigravity → Cline)

Piano consolidato a valle del `/grill-me` per creare una **skill globale** (`~/.gemini/config/skills/cline-sync/`) che allinei in modo deterministico e idempotente le configurazioni di **Cline (VS Code)** a partire dalla Single Source of Truth di **Antigravity** (sia a livello di singolo/multi progetto sia a livello globale).

La skill deve poter essere invocata indifferentemente **da Antigravity** oppure **direttamente da Cline su VS Code**.

---

## 1. Decisioni Architetturali Approvate

1. **Perimetro completo (tutti e 6 i componenti)**:
   - Regole di progetto
   - Skill di progetto
   - Workflow di progetto
   - Regole globali utente
   - Skill globali (includendo `cline-sync` stessa)
   - Workflow globali
   - Server MCP globali
2. **Meccanismo di sincronizzazione file**: **Symlink ovunque**
   - **Relativi** dentro i repository di progetto (portabili su cloni/worktree e tracciabili in Git).
   - **Assoluti** per le configurazioni globali (`~/.cline/`, `~/Documents/Cline/`).
3. **Gestione Git nei repository di progetto**: lasciare i symlink di progetto (`.clinerules/`, `.cline/skills/`) **tracciabili in Git** (nessuna aggiunta a `.gitignore` né a `.git/info/exclude`).
4. **Strategia MCP (`~/.gemini/config/mcp_config.json` → `~/.cline/data/settings/cline_mcp_settings.json`)**:
   - **Merge con tracking orfani** tramite file di stato `~/.cline/data/settings/.antigravity-sync-state.json`.
   - I **nuovi server** importati da Antigravity vengono inseriti con `"disabled": true` di default (per evitare che Cline inietti centinaia di tool nel system prompt saturando il context window).
   - Per i server già presenti in Cline vengono **sempre preservati** i campi gestiti dall'utente in Cline (`disabled`, `autoApprove`, `timeout`).
   - I server rimossi da `mcp_config.json` (presenti nello state file) vengono rimossi da `cline_mcp_settings.json`; i server installati manualmente solo in Cline (assenti dallo state file) vengono **preservati**.
5. **Modello di esecuzione & UX**:
   - **Script Python deterministico** (`scripts/sync_cline.py`) bundlato dentro la skill, senza dipendenze esterne (solo stdlib Python 3).
   - **Protocollo obbligatorio**: la skill esegue **sempre prima `--dry-run`**, mostra il riepilogo delle modifiche proposte e chiede **conferma esplicita** all'utente prima di eseguire `--apply`. Se `--dry-run` riporta `0` modifiche, termina subito segnalando che tutto è già allineato.
   - `SKILL.md` scritto in linguaggio **agnostico rispetto ai tool dell'agente** (nessun riferimento a tool proprietari di Antigravity) affinché funzioni in modo identico sia da Antigravity sia da Cline.

---

## 2. Mappa Dettagliata di Allineamento

### 2.1 Livello Progetto (`--project <repo_root>`, ripetibile)

| Componente | Sorgente Antigravity | Destinazione Cline | Target Symlink (Relativo) |
| :--- | :--- | :--- | :--- |
| **Regola root** | `<repo>/GEMINI.md` | `<repo>/.clinerules/00-gemini.md` | `../GEMINI.md` |
| **Regola `.agents`** | `<repo>/.agents/AGENTS.md` | `<repo>/.clinerules/10-agents.md` | `../.agents/AGENTS.md` |
| **Regole extra** | `<repo>/.agents/rules/*.md` | `<repo>/.clinerules/<nome>.md` | `../.agents/rules/<nome>.md` |
| **Skill progetto** | `<repo>/.agents/skills/<skill>/` | `<repo>/.cline/skills/<skill>` | `../../.agents/skills/<skill>` |
| **Workflow progetto** | `<repo>/.agents/workflows/*.md` | `<repo>/.clinerules/workflows/<nome>.md` | `../../.agents/workflows/<nome>.md` |

> [!NOTE]
> - `<repo>/AGENTS.md` (in root) non viene duplicato in `.clinerules/` perché Cline lo legge nativamente dalla root del workspace (e in `k8s-lab` è un puntatore a `GEMINI.md`).
> - `<repo>/.agents/AGENTS.md` viene invece incluso perché in alcuni repository (es. `pindaroli-arr-helm`) contiene regole operative autonome (SOPS, SemVer, namespace `-n arr`) non duplicate in `GEMINI.md`.
> - Le directory di destinazione (`.clinerules/`, `.cline/skills/`, `.clinerules/workflows/`) vengono create **solo se esiste almeno una sorgente** da sincronizzare in quel repository.

### 2.2 Livello Globale (eseguito sempre, salvo flag `--project-only`)

| Componente | Sorgente Antigravity | Destinazione Cline | Tipo |
| :--- | :--- | :--- | :--- |
| **Regole globali** | `~/.gemini/GEMINI.md` | `~/Documents/Cline/Rules/00-global-gemini.md` | Symlink assoluto |
| **Skill globali** | `~/.gemini/config/skills/<skill>/` (inclusa `cline-sync`) | `~/.cline/skills/<skill>` | Symlink assoluti |
| **Workflow globali** | `~/.gemini/antigravity/global_workflows/*.md` | `~/Documents/Cline/Workflows/<nome>.md` | Symlink assoluti |
| **Server MCP** | `~/.gemini/config/mcp_config.json` | `~/.cline/data/settings/cline_mcp_settings.json` | Merge JSON + traduzione schema |

---

## 3. Specifiche Tecniche dello Script `sync_cline.py`

### 3.1 CLI Interface
```bash
python3 ~/.gemini/config/skills/cline-sync/scripts/sync_cline.py \
  [--dry-run | --apply] \
  [--project /path/to/repo1 --project /path/to/repo2 ...] \
  [--global-only] \
  [--project-only]
```
- Default mode: `--dry-run` (sicuro per default; non modifica nulla senza `--apply`).
- Exit code: `0` su successo, `2` se presenti `CONFLICT` bloccanti (o segnalati chiaramente nel riepilogo senza sovrascrivere).

### 3.2 Regole di Traduzione Schema MCP
Input: `~/.gemini/config/mcp_config.json` → chiavi `mcpServers.<name>`:
1. **Server remoti** (presenza di `serverUrl` oppure `url`):
   - `"url"`: valore di `serverUrl` o `url`
   - `"type"`: `"streamableHttp"` (se `transport == "sse"`, usa `"sse"`; altrimenti `"streamableHttp"` — obbligatorio per il validatore Zod di Cline)
   - `"headers"`: copiato se presente
   - Rimozione di campi non supportati dallo schema Zod di Cline: `serverUrl`, `transport`, `disabledTools` (es. su `truenas-master-mcp`).
2. **Server locali (`stdio`)** (presenza di `command`):
   - `"command"`, `"args"` (se presente), `"env"` (se presente).
   - Rimozione di eventuali campi non supportati da Cline.
3. **Stato `disabled` / `autoApprove` / `timeout`**:
   - **Server nuovo** (non presente in `cline_mcp_settings.json`): imposta `"disabled": true` di default.
   - **Server già esistente in Cline**: preserva `disabled`, `autoApprove` e `timeout` attualmente presenti in `cline_mcp_settings.json` (se `disabled: true` in `mcp_config.json`, mantiene comunque `disabled: true`).
4. **Orphan Tracking (`~/.cline/data/settings/.antigravity-sync-state.json`)**:
   - Contiene `{"managed_mcp_servers": [...], "updated_at": "..."}`.
   - Un server presente in `managed_mcp_servers` ma rimosso da `mcp_config.json` viene eliminato da `cline_mcp_settings.json`.
   - Un server presente in `cline_mcp_settings.json` ma assente sia da `mcp_config.json` sia da `managed_mcp_servers` è un server **Cline-only** (es. installato dal Marketplace Cline) e **non viene mai toccato**.
5. **Scrittura atomica + backup**:
   - Prima di scrivere `cline_mcp_settings.json`, crea un backup `cline_mcp_settings.json.bak` (solo in `--apply` e solo se ci sono modifiche reali) e scrive tramite file temporaneo + `os.replace`.

### 3.3 Idempotenza, Pulizia Orfani e Protezione Conflitti (Symlink)
Per ogni symlink gestito:
- **Già corretto** (symlink esistente con stesso target): `UNCHANGED` (nessuna scrittura).
- **Target obsoleto** (symlink esistente che punta altrove dentro le sorgenti Antigravity): `UPDATE`.
- **Assente**: `CREATE`.
- **Conflitto** (esiste un file o directory **reale**, non symlink, alla destinazione): `CONFLICT` → **non sovrascrive mai**, riporta avviso esplicito.
- **Orfani**: in ogni directory di destinazione gestita (`.clinerules/`, `.cline/skills/`, `.clinerules/workflows/`, `~/Documents/Cline/Rules/`, `~/.cline/skills/`, `~/Documents/Cline/Workflows/`), se esiste un symlink il cui target risolto o dichiarato ricade nelle sorgenti Antigravity (`.agents/`, `GEMINI.md`, `~/.gemini/`) ma la sorgente non esiste più, lo marca come `DELETE_ORPHAN` e lo rimuove in `--apply`. Non tocca mai file reali né symlink creati dall'utente verso altri percorsi.

---

## 4. File da Creare (Implementazione)

1. **`~/.gemini/config/skills/cline-sync/scripts/sync_cline.py`**
   - Implementazione completa con test unitari/verifica idempotenza.
2. **`~/.gemini/config/skills/cline-sync/SKILL.md`**
   - Frontmatter YAML (`name: cline-sync`, `description` chiara con trigger in italiano/inglese: *"allinea cline"*, *"sincronizza cline"*, *"sync cline"*, *"cline config"*).
   - Procedura chiara e agnostica:
     1. Rileva i workspace/repository attivi (o usa i percorsi indicati dall'utente).
     2. Esegui `sync_cline.py --dry-run --project ...`.
     3. Se 0 modifiche → comunica che Cline è già allineato e fermati.
     4. Se ci sono modifiche → mostra la tabella/diff e chiedi conferma esplicita.
     5. Dopo conferma → esegui `sync_cline.py --apply --project ...` e verifica con un secondo `--dry-run` che le modifiche residue siano `0`.
     6. Ricorda all'utente che i nuovi MCP sono aggiunti con `disabled: true` (attivabili dal pannello MCP di Cline) e che i server forniti da plugin Antigravity (`cloudflare`, `context7`, `google-home-developer`) non sono in `mcp_config.json`.

---

## 5. Piano di Verifica Test-Driven

Dopo la creazione della skill nella prossima sessione:
1. **Dry-run iniziale**: eseguire `sync_cline.py --dry-run --project /Users/olindo/prj/k8s-lab --project /Users/olindo/prj/pindaroli-arr-helm` e verificare l'elenco completo di `CREATE` (regole, skill, workflow, 24 MCP con `disabled: true`, `disabledTools` rimosso su `truenas-master-mcp`, `type: "streamableHttp"` sui 12 remoti).
2. **Apply controllato** (previa conferma utente).
3. **Verifica idempotenza**: rieseguire `--dry-run` subito dopo `--apply` → deve produrre esattamente **0 modifiche** (`UNCHANGED`).
4. **Validazione JSON**: verificare che `~/.cline/data/settings/cline_mcp_settings.json` sia JSON valido e che tutti i symlink creati si risolvano correttamente (`readlink` / `os.path.exists`).
5. **Verifica Git**: `git status` in `k8s-lab` e `pindaroli-arr-helm` per confermare che compaiano solo i symlink relativi puliti (`.clinerules/`, `.cline/skills/`).
