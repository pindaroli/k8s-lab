# Contesto Tecnico per Consulto — `lab-federation-plan`

Documento di supporto per la revisione critica di [`wiki/plans/lab-federation-plan.md`](wiki/plans/lab-federation-plan.md).

---

## 1. Scheda del Piano

- **Titolo**: Piano di Organizzazione e Federazione — `/Users/olindo/prj/lab/`
- **Percorso**: `wiki/plans/lab-federation-plan.md`
- **Stato**: `active` (`certified_for_ai: true`, creato `2026-12-23`, non ancora eseguito)
- **Tecnologie / Ambito**: macOS filesystem (`/Users/olindo/prj/`), Git multi-repo (9 repo `glab`, incl. 4 fork upstream), Antigravity MCP config (`~/.gemini/config/mcp_config.json`), globale `GEMINI.md`, skill globali e workspace, Python (`sync_federation.py`, `build_wiki_context.py`, `sync_todo.py`), `pre-commit`, VS Code multi-root workspace.
- **Indice sezioni del piano**:
  1. Decisioni Architetturali Confermate
  2. Classificazione Completa di `/Users/olindo/prj/` (`glab` / `galtri` / `gprova`)
  3. Mappa dei File da Creare o Modificare
  4. Fasi Operative (Fasi 1–6)
  5. Piano di Rollback

---

## 2. Nodi, IP e Rete Pertinenti (da `rete.json`)

> **Nota fondamentale**: questo piano è di **organizzazione locale della workstation macOS** e della **federazione documentale/KB**; **non** modifica rete, VLAN, routing, DNS, firewall o carichi di lavoro remoti. I riferimenti ai nodi servono solo a verificare la mappatura `runtime` in `federation.yaml` e l'eventuale coerenza con ambienti headless remoti.

| Entità (`rete.json`) | IP / Hostname | Ruolo rispetto al piano |
| :--- | :--- | :--- |
| **`mac-studio`** | `10.10.20.100` (VLAN 20) | Workstation primaria dove risiede `/Users/olindo/prj/` e dove girano i server MCP locali `stdio` (`llmwiki`, `homepage-k8s`, `homepage-truenas`, `chrome-bookmarks`, `office_mac`) |
| **`mcp-host` (VM 101 su `pve-fw`)** | `10.10.20.10` (VLAN 20, `mcp.pindaroli.org:8100`) | Ospita la flotta containerizzata Docker Compose (`docker/mcp/docker-compose.yaml`) che esegue le immagini GHCR derivate da `arrstack-mcp`, `RagFlow-mcp-server`, `meross-mcp`, `truenas-master-mcp` e dagli in-house in `k8s-lab/docker/mcp/` |
| **`truenas`** | `10.10.20.50` (VLAN 20) / `10.10.50.50` (VLAN 50) | Endpoint LiteLLM / servizi citati in `mcp_config.json` (`http://10.10.20.50:4000/v1`) e target di `homepage-truenas` (`http://10.10.20.50:3000/api/mcp`) |
| **Talos K8s (`prefect`)** | `prefect-internal.pindaroli.org` | Servizio censito in `rete.json` (`id: prefect`) e `homepage/lab_mode_full/services.yaml`, a cui punta `prefect-tasks/wiki/prefect-kubernetes.md` |
| **KEF LSX II LT** | `10.10.20.210` (VLAN 20) | Target hardware di `kef-reverse-engineering` (client Python/docs) e di `kef-mcp` su `mcp-host` |
| **LXC headless `pve-fw`** | (vedi piano `antigravity-headless-pve-fw-lxc.md`) | Clona `k8s-lab` e `pindaroli-arr-helm` in `/home/olindo/prj/` (path Linux distinto dal Mac — verificare impatto/portabilità) |

---

## 3. Storage ZFS & Share NFS Pertinenti (da `storage.json`)

- **Nessun pool ZFS, dataset o export NFS** (`oliraid`, `stripe`, `local-zfs-1tb`) è modificato da questo piano.
- Tutti gli spostamenti avvengono sul filesystem APFS locale del Mac Studio (`/Users/olindo/prj/` → `/Users/olindo/prj/lab/`).
- Lo spazio potenzialmente liberabile in Fase 6 (`gprova`) è locale al Mac Studio (~2.5–3.5 GB).

---

## 4. Vincoli Architetturali & Golden Rules Applicabili (da `GEMINI.md` e contesto)

1. **Test-Driven Verification**: ogni modifica (spostamento, config, script, wiki) deve essere validata con verifiche reali (`grep`, smoke test MCP, `validate_network.py`, `build_wiki_context.py`, `sync_federation.py --check`, `sync_cline.py --dry-run`).
2. **Gate su Azioni Distruttive**: la Fase 6 (`gprova`) non deve eliminare alcun file/directory senza listing/dry-run e conferma esplicita dell'utente.
3. **Validazione & Rigenerazione Wiki/Rete**: dopo modifiche a `rete.json` o `wiki/`, eseguire `python3 scripts/network/validate_network.py && python3 scripts/wiki/build_wiki_context.py`.
4. **MCP Server Management**: la config client è centralizzata in `~/.gemini/config/mcp_config.json` (verificare anche eventuale symlink `~/.gemini/antigravity/mcp_config.json`).
5. **Portabilità Cross-Macchina (pattern `freud-common`)**: in `federation.yaml`, `wiki/_meta/federated_index.md` e `wiki/entities/progetto-*.md` sono ammessi **solo percorsi relativi POSIX** (`../<repo>`, `../../../<repo>`), mai `/Users/olindo/...`.
6. **Zero Duplicazione SSoT**: `k8s-lab` resta l'unica SSoT per rete, storage, segreti SOPS, incidenti, piani e tag di produzione; i repo figli federati non devono duplicare questi dati.

---

## 5. Aree di Attenzione & Quesiti Critici per il Consulto

1. **Spostamento *a caldo* dei repo referenziati da `mcp_config.json` e dalla sessione Antigravity**:
   - L'utente ha scelto **nessun symlink di transizione**. Qual è la sequenza più sicura per spostare `k8s-lab` (che ospita il launcher `llmwiki`, `homepage-*`, `chrome-bookmarks`, `office_mac`) senza lasciare la sessione agente corrente con tool rotti o processi con CWD orfano?
2. **Risoluzione CWD e fallback di `scripts/llmwiki/launcher.py`**:
   - Il launcher calcola `script_repo_root` via `os.path.realpath(__file__)` e risolve `wiki/` / `raw/` in base al `cwd`. È sicuro dopo lo spostamento anche per i progetti `freud/*` e per `prefect-tasks` (che ha una `wiki/` propria)?
3. **Portabilità verso Linux headless (`antigravity-headless-pve-fw-lxc.md`) e altri PC**:
   - Sul container/LXC headless i repo sono stati clonati in `/home/olindo/prj/` (senza `lab/`). Conviene allineare anche quell'ambiente o documentare esplicitamente il requisito della cartella padre `lab/`?
4. **Interazione con `sync_todo.py`, `build_wiki_context.py` e `.pre-commit-config.yaml`**:
   - `sync_federation.py` dovrebbe essere **read-only / warning** oppure **scrivere file** (`wiki/entities/progetto-*.md`, `wiki/_meta/federated_index.md`) quando invocato da `build_wiki_context.py`?
   - Come evitare falsi positivi/rumore nel drift-check versioni quando un repo è su `truenas-master-mcp` (versione Cargo `1.0.0-alpha.x` vs wrapper `truenas-mcp:1.0.0-r1` nel `docker-compose.yaml`) o su `arrstack-mcp` (branch `homelab`)?
5. **Integrità dei link `file://` in `wiki/` e nei file `AGENTS.md` / `.clinerules`**:
   - Un replace batch di `file:///Users/olindo/prj/k8s-lab/` → `file:///Users/olindo/prj/lab/k8s-lab/` dentro `wiki/**/*.md` (escludendo `_OLD_ARCHIVE`) rischia di rompere URL, blocchi di codice o riferimenti storici in piani archiviati (`status: archived`)?
6. **File `.gemini/config/projects/*.json` e `~/.gemini/config/skills/cline-sync/`**:
   - Ci sono altri tool/cache (VS Code, Cline, Python `.venv` editable install, `git worktree`, LaunchAgents, cron, symlink in `~/.gemini/antigravity/`) che potrebbero rompersi spostando una directory con `.venv/` (`arrstack-mcp`, `RagFlow-mcp-server`, `meross-mcp`, `prefect-tasks`)?
   - **Attenzione specifica `.venv`**: gli shebang dentro `.venv/bin/*` contengono il percorso assoluto del vecchio path `/Users/olindo/prj/<repo>/.venv/bin/python`! Vale la pena segnalare il rebuild/check dei `.venv` post-spostamento!
7. **Bonifica `gprova` (Fase 6)**:
   - Lo schema di audit salvage (Sub-tier A vs Sub-tier B) e l'uso del Cestino macOS vs `rm -rf` sono adeguati? Manca qualche verifica (es. `git stash list`, branch non pushati, commit `ahead`) su tutti i repo `gprova`?
8. **Perimetro e granularità di `federation.yaml`**:
   - È davvero opportuno includere `kef-reverse-engineering` (senza remote Git) e `prefect-tasks` (con file dirty `pippo.log`, `wiki/prefect-kubernetes.md` untracked) nel primo giro di federazione senza prima fare hygiene/commit?
