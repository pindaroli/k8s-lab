---
title: "Piano di Organizzazione e Federazione — /Users/olindo/prj/lab/"
type: plan
status: archived
certified_for_ai: false
resolved: true
resolved_at: 2026-12-25
created_at: 2026-12-23
last_updated: 2026-12-25
tags:
  - "#plan"
  - "#wiki"
  - "#federation"
  - "#knowledge-base"
  - "#mcp"
  - "#governance"
---

# Piano di Organizzazione e Federazione — `/Users/olindo/prj/lab/`

Piano architetturale e operativo definito tramite `/grill-me` e consolidato a valle di doppia revisione SRE (Gemini Neon High + Claude Opus 5.5) sul modello di federazione `freud-common`, adattato all'ecosistema homelab con `k8s-lab` come **Hub unico (Single Source of Truth)**.

---

## 1. Decisioni Architetturali Confermate

| Decisione | Scelta |
| :--- | :--- |
| **Modello Hub** | `lab/k8s-lab` funge da Hub unico della federazione (`federation.json`, `scripts/wiki/sync_federation.py`, `wiki/_meta/federated_index.md`) |
| **Perimetro `glab`** | **8 progetti** spostati in `/Users/olindo/prj/lab/` (`k8s-lab` + 7 repo figli; `RagFlow-mcp-server` spostato in `gprova` Sub-tier B perché sostituito da `k8s-lab/docker/mcp/in-house/ragflow-mcp/`) |
| **Granularità v1 (KISS)** | **Solo `wiki/_meta/federated_index.md`** (1 solo file generato, zero impatto su `wiki_context.md`, scoperto via `GEMINI.md` §1); promozione a `wiki/entities/progetto-*.md` opt-in. Link 100% relativi POSIX, puntatori minimi nei repo nostri, fork upstream lasciati puliti |
| **Runtime & Semantica `sync_federation.py`** | **100% Python stdlib-only** (`federation.json`, `tomllib`, zero `PyYAML`). **Errore strutturale** (manifest invalido, hub mancante, `dynamic` su `exact`) → exit `2` (fail-loud in `build_wiki_context.py`). **Drift** (solo `stderr`, mai scritto nel Markdown) → exit `0` di default, exit `1` solo con `--strict`. Marker `<!-- BEGIN/END project:<id> -->` per preservare sezioni di sibling assenti |
| **Allineamento LXC Headless** | LXC `antigravity` (`10.10.20.11`) allineato a `/home/olindo/prj/lab/` (`k8s-lab`, `pindaroli-arr-helm`) + `scripts/antigravity/sync-lxc-config.sh` aggiornato (un solo `trap`, rewrite portabile Python `/Users/olindo/` → `/home/olindo/`, guard sul numero file prima di `rsync --delete`). Sull'LXC `--check` senza `--strict` verifica solo coerenza Hub |
| **Link `file://` in `wiki/`** | Sui **soli file wiki attivi** (regola unica `is_plan_done()` + esclusione `incidents/` e `archived`), conversione dei soli target `](file:///Users/olindo/prj/<glab>/...)` fuori dai code fence in **link relativi POSIX** (`os.path.relpath` preservando eventuali ancore `#Lx-Ly`) verso tutti gli 8 repo `glab` |
| **Strategia di esecuzione** | **2 Milestone distinte**: **Milestone A** (Fasi 1–3: tag Git, backup `chmod 700`, `mv` senza symlink, update path incl. Antigravity `projects/` & `sidecars/`, `launchd`, OrbStack, Cline, `wiki/_meta/*.json`, `.venv`, commit+push, LXC) eseguita da **terminale esterno ad Antigravity chiuso** → **Milestone B** (Fasi 4–5: federazione, workspace multi-root, verifica E2E) |
| **Pre-hygiene & `local_only`** | Pre-hygiene su `prefect-tasks` prima della federazione (rimozione `pippo.log`, commit `wiki/prefect-kubernetes.md`); `kef-reverse-engineering` marcato `local_only: true`. `launcher.py` resta dinamico (nessun `WIKI_PATH` fisso in `mcp_config.json`, per non rompere `freud/*`) |
| **Pulizia `gprova`** | **Ultima fase (Fase 6)** su tutti i **19 elementi** (`8 + 7 + 19 = 34` voci in `/Users/olindo/prj/`), con audit salvage (`git bundle --all` + `tar` untracked sui Sub-tier B), `launchctl bootout` di `local.mlx-openai-server.plist`, pulizia `opencode.jsonc:138`, gate distruttivo esplicito e `/usr/bin/trash` |
| **Punto aperto rimandato** | **Punto 6 (`tdarr/` e `import_music/`)**: rinviato a decisione dedicata dopo la migrazione core (vedi §6) |

---

## 2. Classificazione Completa di `/Users/olindo/prj/` (34 elementi totali)

### Gruppo `glab` → `/Users/olindo/prj/lab/` (8 progetti)

```text
/Users/olindo/prj/lab/
├── lab.code-workspace         # Workspace multi-root VS Code / Antigravity (k8s-lab primo)
├── k8s-lab/                   # ★ HUB (SSoT: rete.json, storage.json, wiki/, docker/mcp/, Ansible)
├── pindaroli-arr-helm/        # Chart Helm Servarr + custom-docker-images (nostro)
├── arrstack-mcp/              # MCP stack Servarr/Bitmagnet — branch homelab (fork upstream)
├── meross-mcp/                # Dual Gateway Meross IoT su mcp-host (nostro)
├── truenas-master-mcp/        # Base image MCP TrueNAS su mcp-host (fork upstream)
├── llmwiki-mcp/               # Fork v0.9.1-k8slab per KB/AI (fork upstream)
├── prefect-tasks/             # Flussi Prefect K8s — ha già wiki/ (nostro)
└── kef-reverse-engineering/   # Libreria + docs API/DSP KEF LSX II (nostro, local_only)
```

*(I server MCP già integrati nel monorepo `k8s-lab` — `ragflow-mcp`, `tuya-mcp`, `kef-mcp`, `google-contacts-mcp`, `opnsense-mcp`, `talos-mcp`, `github-mcp-server`, `homepage-k8s`, `homepage-truenas`, `chrome-bookmarks`, `office_mac`, `gemini-deepsearch-mcp` — entrano automaticamente in `lab/k8s-lab/`.)*

### Gruppo `galtri` → restano in `/Users/olindo/prj/` (7 elementi)
- `freud/` (già federato con `freud-common` + `terze`, `quarta`, `1B`, `3B`, `3C`, `4E`)
- `oli-II-Hands-searcher-mcp-server/` (scraper locale Mac Subito/Wallapop/Vinted; fuori dal lab, `mcp_config.json` invariato)
- `vinted-chrome-plugin/` (estensione Chrome personale)
- `google-automations/` (Apps Script hub personale)
- `opnsense/` (backup storico `config.xml`, ultimo commit 2025-12-08)
- `perluca/` (app ServiceNow locale senza remote Git)
- `automation/` (dati personali/legali `causa/`, firmware Insta360, script Gmail — **non toccare**)

### Gruppo `gprova` → invariato fino alla Fase 6 (19 elementi, ~3.5+ GB)
- **Sub-tier A — Puliti / superati (9 elementi, ~1.2 GB)**: `cpuspus`, `apache-guacamole-helm-chart`, `kasm-helm`, `truecharts`, `plugins`, `vinted-mcp-cli`, `subito-it-searcher`, `gemini-deepsearch-mcp` *(prima di cestinarlo, aggiornare/rimuovere `~/.config/opencode/opencode.jsonc:138`)*, symlink `vinted-ai-extension`.
- **Sub-tier B — Con file locali/commit/servizi da verificare prima (10 elementi, ~2.3+ GB)**:
  - `RagFlow-mcp-server` (superato da `k8s-lab/docker/mcp/in-house/ragflow-mcp/`; audit salvage per `config.json`, `search_ragflow.sh`, `deeper_search_ragflow.sh`, `deeper_search_reranked_ragflow.sh`)
  - `prove` (`bergamini_verifica_63253_c02_1.pdf`)
  - `csi-driver-nfs` (2 untracked: `CLAUDE.md`, `csi-nfs-dynamic-storageclass.yaml`)
  - `dashboard` (3 untracked: `CLAUDE.md`, `auth-dashboard.md`, `traefik-ingressroute.yaml`)
  - `workspaces-images` (branch `develop` ahead 1: commit `c5a10d4 "done"` — salvato via `git bundle --all`)
  - `Radarr` (esperimento Electron dirty)
  - `ollama-metrics` (binario untracked)
  - `mlx-backend` (1.5 GB `.venv` senza commit — **ATTENZIONE**: `~/Library/LaunchAgents/local.mlx-openai-server.plist` è caricato in `launchd` e punta qui; scaricare con `launchctl bootout` prima della rimozione)
  - `Untitled.txt`, `Untitled 2.txt`.

---

## 3. Mappa Completa dei File da Creare o Modificare

### File nuovi (Milestone B)
- `/Users/olindo/prj/lab/lab.code-workspace`
- `/Users/olindo/prj/lab/k8s-lab/federation.json`
- `/Users/olindo/prj/lab/k8s-lab/scripts/wiki/sync_federation.py`
- `/Users/olindo/prj/lab/k8s-lab/wiki/_meta/federated_index.md` (auto-generato, deterministico)

### File esterni da aggiornare (backup preventivo obbligatorio in Fase 1, `chmod 700`)
- `~/.gemini/config/mcp_config.json` — 5 server locali: `llmwiki` *(senza `WIKI_PATH` fisso)*, `homepage-k8s`, `homepage-truenas`, `chrome-bookmarks`, `office_mac`
- `~/.gemini/config/config.json` (righe 105–122) — permessi `read_file`/`write_file` con path assoluti
- `~/.gemini/config/projects/*.json` — `folderUri` e permessi dei progetti `k8s-lab` / `pindaroli-arr-helm` (escluso `tdarr/node` finché Punto 6 è aperto)
- `~/.gemini/config/sidecars/truenas-sync-flood-monitor/sidecar.json` (righe 9 e 17) — prompt + `access_grants` verso `/Users/olindo/prj/lab/k8s-lab/wiki/incidents/...` (monitor orario attivo!)
- `~/.gemini/GEMINI.md` — regola globale `user_global` (`rete.json`, `storage.json`, `wiki/`)
- `~/.gemini/config/skills/chrome-bookmarks-manager/SKILL.md` — path backup `k8s-lab/backups/chrome-bookmarks/`
- `~/.gemini/config/skills/cline-sync/SKILL.md` e `scripts/sync_cline.py` (`DEFAULT_BIFROST_CONFIG`, riga 365)
- `~/.gemini/config/skills/manutentore-lab/SKILL.md` — path `k8s-lab/wiki/`
- `~/Library/LaunchAgents/org.pindaroli.orbstack-failover.plist` — `ProgramArguments` verso `/Users/olindo/prj/lab/k8s-lab/scripts/infrastructure/orbstack_failover_autostart.sh` (+ `bootout` → wait → `bootstrap`)
- `~/.homelab-failover/docker-compose.yaml` (riga 249) — default `${ROOT_DIR:-/Users/olindo/prj/lab/k8s-lab}/homepage/lab_mode_off:/app/config`
- `~/.zshrc` (righe **113**, **127–128**) — `alias go="$HOME/prj/lab/k8s-lab/go"`, `RETE_JSON_PATH`, `STORAGE_JSON_PATH`
- `~/.cline/data/settings/cline_mcp_settings.json` — aggiornato automaticamente eseguendo `sync_cline.py --apply`
- `~/.config/opencode/opencode.jsonc` (righe 116–138) — riferimenti legacy `k8s-lab` *(e riga 138 `gemini-deepsearch-mcp` prima della Fase 6)*

### File interni in `k8s-lab/` e nei repo figli
- `k8s-lab/go` — convertire da symlink assoluto `/Users/olindo/prj/k8s-lab/scripts/go.py` a symlink relativo `scripts/go.py`
- `k8s-lab/docker/orbstack/docker-compose.yaml` (riga 249) — default `ROOT_DIR` aggiornato a `/Users/olindo/prj/lab/k8s-lab`
- `k8s-lab/scripts/network/analyze_ips.py` (riga 103) — rimuovere path hardcoded usando `Path(__file__).resolve().parents[2] / "rete.json"`
- `k8s-lab/scripts/antigravity/sync-lxc-config.sh` — un solo `trap` su temp dir, riscrittura portabile Python `/Users/olindo/` → `/home/olindo/` su soli file di testo, guard sul conteggio file prima di `rsync --delete`
- `k8s-lab/wiki/_meta/compiled_sources.json` e `k8s-lab/wiki/_meta/index.json` — aggiornamento path `/Users/olindo/prj/k8s-lab/raw/...` → `/Users/olindo/prj/lab/k8s-lab/raw/...` per evitare ricompilazioni inutili di `llmwiki`
- `k8s-lab/GEMINI.md` — percorsi locali aggiornati + §1 puntatore a `federation.json` e `wiki/_meta/federated_index.md`
- `k8s-lab/.agents/skills/homepage-manager/SKILL.md` e `k8s-lab/.agents/skills/k8s-mcp-server-onboarding/SKILL.md`
- `k8s-lab/wiki/**/*.md` (**solo file attivi** secondo `is_plan_done()` + esclusione `incidents/` e `archived`) — conversione dei soli target `](file:///Users/olindo/prj/<glab>/...)` fuori dai code fence in link relativi POSIX (`os.path.relpath`, preservando eventuali `#Lx-Ly`) verso tutti gli 8 repo `glab`
- `k8s-lab/scripts/wiki/build_wiki_context.py` — invocazione fail-loud di `sync_federation.py` (exit ≠ 0 solo per errori strutturali, drift solo su `stderr`)
- `k8s-lab/.pre-commit-config.yaml` — hook `sync-federation --check` con trigger su `federation.json`, `docker/mcp/docker-compose.yaml`, `docker/mcp/in-house/.*/UPSTREAM_REF`, `scripts/wiki/sync_federation.py`, `wiki/_meta/federated_index.md`
- `k8s-lab/wiki/entities/MCP_Platform.md` — riferimento sintetico a `federation.json`
- `prefect-tasks/wiki/home.md` — puntatore sintetico verso `../k8s-lab/wiki/` (dopo pre-hygiene in Fase 1)
- `pindaroli-arr-helm/GEMINI.md`, `meross-mcp/AGENTS.md` (o `GEMINI.md`), `kef-reverse-engineering/AGENTS.md` — blocco puntatore (5–6 righe) verso `../k8s-lab/`
- **Nessuna modifica** a: `arrstack-mcp`, `truenas-master-mcp`, `llmwiki-mcp` (fork upstream puliti)

---

## 4. Fasi Operative

### Milestone A — Spostamento & Stabilizzazione (Fasi 1–3)

> [!IMPORTANT]
> **Regola Zero-Symlink & Anti-Race-Condition**: le Fasi 2 e 3 **DEVONO** essere eseguite da un terminale `zsh` esterno con `cd ~`, **dopo aver chiuso Antigravity e VS Code**, per evitare CWD orfani, lock stale e crash a caldo dei 5 server MCP `stdio` e del sidecar `truenas-sync-flood-monitor`.

#### Fase 1 — Pre-flight, Tag Git, Pre-hygiene `prefect-tasks` e Backup Protetto
1. **Snapshot di backup protetto (`chmod 700`)** in `~/.gemini/backups/pre-lab-migration-<YYYY-MM-DD>/` *(contiene API key/token in chiaro)*:
   - `~/.gemini/config/mcp_config.json`, `~/.gemini/config/config.json`, `~/.gemini/config/projects/`, `~/.gemini/config/sidecars/truenas-sync-flood-monitor/`
   - `~/.gemini/GEMINI.md`, `~/.gemini/config/skills/{chrome-bookmarks-manager,cline-sync,manutentore-lab}/`
   - `~/.zshrc`, `~/Library/LaunchAgents/org.pindaroli.orbstack-failover.plist`, `~/.homelab-failover/docker-compose.yaml`, `~/.cline/data/settings/cline_mcp_settings.json`, `~/.config/opencode/opencode.jsonc`
2. **Pre-hygiene `prefect-tasks`**: rimuovere `pippo.log` (e verificare `go.py` / `.agent/`), revisionare e committare `wiki/prefect-kubernetes.md` e `wiki/home.md`.
3. **Inventario & Tag Git di Rollback**: per ognuno degli 8 repo `glab`, salvare `git status --porcelain`, `git rev-parse HEAD`, `git branch -vv`, `git stash list` nella directory di backup e creare il tag locale `git tag -f pre-lab-migration` *(nota: `truenas-master-mcp` contiene `stash@{0}: WIP: json-rpc rewrite`, preservato dal `mv`; `llmwiki-mcp` ha `uv.lock` untracked)*.
4. **Chiudere Antigravity e VS Code** e verificare assenza di processi MCP `stdio` o sidecar attivi su `/Users/olindo/prj/k8s-lab/`.

#### Fase 2 — Riorganizzazione Directory in `/Users/olindo/prj/lab/` (zero symlink)
Da terminale `zsh` esterno in `$HOME`:
1. `mkdir -p /Users/olindo/prj/lab`
2. Spostare gli 8 repository `glab` con `mv`:
   - `k8s-lab`, `pindaroli-arr-helm`, `arrstack-mcp`, `meross-mcp`, `truenas-master-mcp`, `llmwiki-mcp`, `prefect-tasks`, `kef-reverse-engineering` → `/Users/olindo/prj/lab/`
3. Verificare che `/Users/olindo/prj/lab/` contenga esattamente gli 8 repo con `.git` integro e zero symlink residui in `/Users/olindo/prj/`.

#### Fase 3 — Aggiornamento Ordinato di Percorsi, `launchd`, Cline, `.venv` e LXC
Eseguire in questo **ordine esatto**:
1. **File esterni Mac & stato Antigravity**:
   - Aggiornare `~/.gemini/config/mcp_config.json`, `~/.gemini/config/config.json`, `~/.gemini/config/projects/*.json` (`folderUri` e permessi per `k8s-lab`/`pindaroli-arr-helm`), `~/.gemini/config/sidecars/truenas-sync-flood-monitor/sidecar.json` (righe 9 e 17), `~/.gemini/GEMINI.md`, le 3 skill globali (incluso `sync_cline.py:365`), `~/.zshrc` (righe 113, 127–128), `~/.config/opencode/opencode.jsonc`, `~/.homelab-failover/docker-compose.yaml:249`.
2. **Sync Cline reale (`--apply`)** *(subito dopo l'aggiornamento di `sync_cline.py:365` e `mcp_config.json`)*:
   ```bash
   python3 ~/.gemini/config/skills/cline-sync/scripts/sync_cline.py --apply \
     --project /Users/olindo/prj/lab/k8s-lab \
     --project /Users/olindo/prj/lab/pindaroli-arr-helm
   ```
3. **LaunchAgent OrbStack Failover (con attesa anti-race)**:
   - Aggiornare `~/Library/LaunchAgents/org.pindaroli.orbstack-failover.plist` e ricaricarlo attendendo la fine reale di `bootout`:
   ```bash
   launchctl bootout "gui/$(id -u)" ~/Library/LaunchAgents/org.pindaroli.orbstack-failover.plist || true
   while launchctl print "gui/$(id -u)/org.pindaroli.orbstack-failover" >/dev/null 2>&1; do sleep 0.2; done
   launchctl bootstrap "gui/$(id -u)" ~/Library/LaunchAgents/org.pindaroli.orbstack-failover.plist
   ```
4. **File interni `k8s-lab`**:
   - Symlink relativo: `ln -sfn scripts/go.py /Users/olindo/prj/lab/k8s-lab/go`.
   - Aggiornare `docker/orbstack/docker-compose.yaml:249`, `scripts/network/analyze_ips.py:103` (path dinamico), `GEMINI.md`, le 2 skill workspace, `wiki/_meta/compiled_sources.json` e `wiki/_meta/index.json` (path `/raw/`).
   - Aggiornare `scripts/antigravity/sync-lxc-config.sh` (un solo `trap` per la directory temporanea unica, rewrite via `python3` sui soli file di testo, verifica conteggio file `src == tmp` prima di `rsync --delete`).
   - **Convertitore link `file://` → relativi POSIX su `wiki/`**:
     - Regola unica per file attivo: riusa `is_plan_done()` + esclusione di `wiki/incidents/`, `status: archived` e `_OLD_ARCHIVE`.
     - Converte **solo** i target Markdown `](file:///Users/olindo/prj/<repo-glab>/...)` **fuori dai code fence** (così `lab-federation-plan.md` non riscrive la propria prosa), coprendo tutti gli **8 repo `glab`** (inclusi i 17 link verso `pindaroli-arr-helm` e 1 verso `truenas-master-mcp`).
     - Rimuove temporaneamente eventuali ancore `#Lx-Ly` per calcolare `os.path.relpath(target, file.parent)` e verificare `target.exists()`, poi **ri-appende** `#Lx-Ly` al link relativo finale.
5. **Ambienti virtuali Python (pulizia pulita)**:
   - Eseguire `rm -rf` dei `.venv` con shebang rotti in `arrstack-mcp`, `meross-mcp`, `llmwiki-mcp`, `prefect-tasks` e dello stale `k8s-lab/docker/mcp/in-house/ragflow-mcp/.venv` *(nessun `uv sync` automatico su `llmwiki-mcp` così non tocca `uv.lock`; ricostruire on-demand solo dove serve sviluppo locale)*.
6. **Gate di Verifica Test-Driven Post-Fase 3 (obbligatorio prima del commit e di LXC)**:
   - **Grep residui esteso** (copre `/Users/olindo`, `$HOME` e `~`):
     ```bash
     grep -rnEI '(/Users/olindo|\$HOME|~)/prj/(k8s-lab|pindaroli-arr-helm|arrstack-mcp|meross-mcp|truenas-master-mcp|llmwiki-mcp|prefect-tasks|kef-reverse-engineering)' \
       ~/.gemini/GEMINI.md ~/.gemini/config/mcp_config.json ~/.gemini/config/config.json \
       ~/.gemini/config/projects/ ~/.gemini/config/sidecars/ ~/.gemini/config/skills/ \
       ~/.zshrc ~/Library/LaunchAgents/ ~/.homelab-failover/ \
       ~/.cline/data/settings/cline_mcp_settings.json ~/.config/opencode/opencode.jsonc \
       /Users/olindo/prj/lab/k8s-lab/{GEMINI.md,scripts,.agents,docker/orbstack,wiki/_meta}
     ```
     → **0 match** (salvo eventuali progetti `tdarr/node` in `projects/` rimandati al Punto 6 e `opencode.jsonc:138` per `gemini-deepsearch-mcp`).
   - **Verifica link `wiki/` attiva**: 0 match di `\]\(file:///Users/olindo/prj/(glab)` nei file attivi + verifica Python che ogni link convertito risolva su un file esistente.
   - **Symlink `go`**: `test -x /Users/olindo/prj/lab/k8s-lab/go && [ "$(readlink /Users/olindo/prj/lab/k8s-lab/go)" = "scripts/go.py" ]`.
   - **LaunchAgent & OrbStack**: `launchctl print "gui/$(id -u)/org.pindaroli.orbstack-failover" | grep -q "/Users/olindo/prj/lab/k8s-lab/"` e `docker compose -f ~/.homelab-failover/docker-compose.yaml config | grep -q "/Users/olindo/prj/lab/k8s-lab/homepage/lab_mode_off"`.
   - **Cline idempotente**: `sync_cline.py --dry-run --project /Users/olindo/prj/lab/k8s-lab --project /Users/olindo/prj/lab/pindaroli-arr-helm` → `Total pending changes: 0`.
   - **Shebang `.venv`**: `grep -rnI "^#!/Users/olindo/prj/" /Users/olindo/prj/lab/*/.venv/bin/ 2>/dev/null` → 0 match.
   - **Smoke test entrypoint MCP**: `python3 -m py_compile` / `node --check` sui 4 script MCP locali (`llmwiki/launcher.py`, `homepage-mcp/bridge.py`, `chrome-bookmarks-mcp/server/index.js`, `office365_mcp_server.py`).
   - **Rete & Wiki**: `python3 /Users/olindo/prj/lab/k8s-lab/scripts/network/validate_network.py && python3 /Users/olindo/prj/lab/k8s-lab/scripts/wiki/build_wiki_context.py` → exit `0`.
7. **Commit e `git push` Milestone A** su `k8s-lab`.
8. **Allineamento LXC Headless (`10.10.20.11`)**:
   - Via SSH: `mkdir -p /home/olindo/prj/lab && mv /home/olindo/prj/k8s-lab /home/olindo/prj/pindaroli-arr-helm /home/olindo/prj/lab/ && git -C /home/olindo/prj/lab/k8s-lab pull`.
   - Eseguire dal Mac `/Users/olindo/prj/lab/k8s-lab/scripts/antigravity/sync-lxc-config.sh`.
   - Verifica LXC: `ssh -o BatchMode=yes olindo@10.10.20.11 'test -d ~/prj/lab/k8s-lab/.git && grep -q "/home/olindo/prj/lab/k8s-lab" ~/.gemini/GEMINI.md && ! grep -q "/Users/olindo/" ~/.gemini/GEMINI.md'` → exit `0`.
9. Creare `/Users/olindo/prj/lab/lab.code-workspace` (8 repo, `k8s-lab` per primo) e **riaprire Antigravity** sul nuovo workspace.

---

### Milestone B — Federazione Leggera KISS & Verifica E2E (Fasi 4–5)

#### Fase 4 — Implementazione della Federazione (`federation.json` + `sync_federation.py`)

##### 4.1 Manifest `lab/k8s-lab/federation.json`
100% stdlib-friendly (JSON nativo, coerente con `rete.json` e `storage.json`), link relativi POSIX:

```json
{
  "schema_version": 1,
  "hub": {
    "id": "k8s-lab",
    "name": "Kubernetes Homelab — Hub SSoT",
    "wiki": "wiki/home.md",
    "meta_index": "wiki/_meta/federated_index.md",
    "compose_manifest": "docker/mcp/docker-compose.yaml"
  },
  "projects": [
    {
      "id": "pindaroli-arr-helm",
      "name": "Servarr Helm Charts & Custom Images",
      "path": "../pindaroli-arr-helm",
      "type": "helm-chart",
      "upstream_fork": false,
      "local_only": false,
      "runtime": "k8s namespace arr (release servarr)",
      "repo": "https://github.com/pindaroli/pindaroli-arr-helm.git",
      "version_source": "charts/servarr/Chart.yaml",
      "version_check": "info"
    },
    {
      "id": "arrstack-mcp",
      "name": "Arrstack MCP Server (homelab branch)",
      "path": "../arrstack-mcp",
      "type": "mcp-server",
      "upstream_fork": true,
      "local_only": false,
      "runtime": "mcp-host:8100/arrstack/mcp",
      "compose_service": "arrstack-mcp",
      "repo": "https://github.com/pindaroli/arrstack-mcp.git",
      "version_source": "docker/mcp/in-house/arrstack-mcp/UPSTREAM_REF",
      "version_check": "git_ref"
    },
    {
      "id": "meross-mcp",
      "name": "Meross Dual Gateway MCP",
      "path": "../meross-mcp",
      "type": "mcp-server",
      "upstream_fork": false,
      "local_only": false,
      "runtime": "mcp-host:8100/meross/mcp",
      "compose_service": "meross-mcp",
      "repo": "https://github.com/pindaroli/meross-mcp.git",
      "version_source": "pyproject.toml",
      "version_check": "exact"
    },
    {
      "id": "truenas-master-mcp",
      "name": "TrueNAS Master MCP (Rust base image)",
      "path": "../truenas-master-mcp",
      "type": "mcp-server",
      "upstream_fork": true,
      "local_only": false,
      "runtime": "mcp-host:8100/truenas/mcp",
      "compose_service": "truenas-mcp",
      "repo": "https://github.com/pindaroli/truenas-master-mcp.git",
      "version_source": "Cargo.toml",
      "version_check": "info"
    },
    {
      "id": "llmwiki-mcp",
      "name": "LLM Wiki MCP (v0.9.1-k8slab)",
      "path": "../llmwiki-mcp",
      "type": "mcp-server",
      "upstream_fork": true,
      "local_only": false,
      "runtime": "local uv (Antigravity mcp_config.json)",
      "repo": "https://github.com/pindaroli/llmwiki-mcp.git",
      "version_source": "pyproject.toml",
      "version_check": "info"
    },
    {
      "id": "prefect-tasks",
      "name": "Prefect Tasks & Workflows",
      "path": "../prefect-tasks",
      "type": "automation",
      "upstream_fork": false,
      "local_only": false,
      "runtime": "k8s namespace prefect (prefect-internal.pindaroli.org)",
      "wiki_home": "wiki/home.md",
      "repo": "https://github.com/pindaroli/prefect-tasks.git",
      "version_source": "pyproject.toml",
      "version_check": "info"
    },
    {
      "id": "kef-reverse-engineering",
      "name": "KEF W2 Reverse Engineering & Control Suite",
      "path": "../kef-reverse-engineering",
      "type": "hardware-re",
      "upstream_fork": false,
      "local_only": true,
      "runtime": "local CLI / libreria (target 10.10.20.210)",
      "repo": null,
      "version_source": null,
      "version_check": "info"
    }
  ]
}
```

##### 4.2 Script `lab/k8s-lab/scripts/wiki/sync_federation.py`
- **100% Python stdlib-only** (`json`, `tomllib`, `pathlib`, `re`, `subprocess`, `argparse` — zero `PyYAML`).
- **Output unico deterministico v1**: `wiki/_meta/federated_index.md` con marker stabili `<!-- BEGIN project:<id> -->` ... `<!-- END project:<id> -->` per ogni progetto; **nessun dato volatile** (timestamp, stato di drift o SHA working-copy) viene scritto dentro il Markdown.
- **Preservazione sezioni & fonte di verità**: se un sibling è assente sul disco, la sua sezione esistente viene preservata; se invece un progetto viene **rimosso da `federation.json`**, la sua sezione viene eliminata (vince il manifest).
- **Parsing robusto stdlib**:
  - `Chart.yaml`: regex ancorata `^version:` a colonna 0 (evita `appVersion` e `dependencies[].version`).
  - `pyproject.toml` / `Cargo.toml`: `tomllib`; se `pyproject.toml` usa `dynamic = ["version"]` con `version_check: "exact"`, alza **errore strutturale** (exit `2`).
  - `docker/mcp/docker-compose.yaml`: estrae `image:` solo dentro il blocco `^  <compose_service>:` fino al servizio successivo, gestendo `${VAR:-tag}` e `@sha256`.
  - `UPSTREAM_REF`: `.strip()` e confronto sullo SHA completo.
- **Separazione chiara Errore vs Drift**:
  - **Exit `2` (errore strutturale / bloccante)**: `federation.json` malformato, file Hub mancanti, `version_check: exact` non risolvibile, oppure `federated_index.md` non allineato all'Hub in `--check`.
  - **Exit `0` + warning su `stderr` (drift non bloccante)**: `meross-mcp` versione ≠ tag compose, `arrstack-mcp` `HEAD` ≠ `UPSTREAM_REF`, oppure sibling locale a revisione diversa dall'indice; ritorna **exit `1` solo con `--strict`** (usato sul Mac per controlli intenzionali, mai bloccante in `build_wiki_context.py` o sull'LXC).
- **100% link relativi POSIX** (`../../../<repo>/...` da `wiki/_meta/`). Modalità progressiva: `wiki/` per sezioni se presente (`prefect-tasks`), altrimenti `README.md`, `docs/*.md`, `GEMINI.md` / `AGENTS.md` / `CLAUDE.md`.

##### 4.3 Integrazione in `build_wiki_context.py`, `GEMINI.md` e `.pre-commit-config.yaml`
- Richiamare `sync_federation.py` (senza `--strict`) in `scripts/wiki/build_wiki_context.py`: propaga **exit `2`** su errori strutturali, stampa solo warning su drift.
- Aggiornare `lab/k8s-lab/GEMINI.md` §1 (*Fonti Canoniche di Verità*) con puntatore esplicito a `federation.json` e `wiki/_meta/federated_index.md` *(nota: `wiki/_meta/` è saltato da `kb_search`, quindi la scoperta dell'indice avviene via `GEMINI.md`)*.
- Aggiungere in `.pre-commit-config.yaml` l'hook locale `sync-federation` (`python3 scripts/wiki/sync_federation.py --check`, trigger su `^(federation\.json|scripts/wiki/sync_federation\.py|wiki/_meta/federated_index\.md|docker/mcp/docker-compose\.yaml|docker/mcp/in-house/.*/UPSTREAM_REF)$`).

##### 4.4 Puntatori nei repo figli (differenziati)
- `prefect-tasks`: puntatore in `wiki/home.md` verso `../k8s-lab/wiki/`.
- `pindaroli-arr-helm`, `meross-mcp`, `kef-reverse-engineering`: blocco puntatore (5–6 righe) verso `../k8s-lab/`.
- `arrstack-mcp`, `truenas-master-mcp`, `llmwiki-mcp`: **zero modifiche** (fork upstream puliti).

#### Fase 5 — Verifica End-to-End (Test-Driven)
1. Verificare `/Users/olindo/prj/lab/lab.code-workspace` con tutti gli 8 repo (`k8s-lab` per primo).
2. Eseguire in `/Users/olindo/prj/lab/k8s-lab/`:
   - `python3 scripts/wiki/sync_federation.py`
   - `python3 scripts/wiki/sync_federation.py --check --strict` → exit `0` sul Mac Studio
   - **Test idempotenza single-pass**: eseguire due volte `python3 scripts/network/validate_network.py && python3 scripts/wiki/build_wiki_context.py` e verificare `git diff` vuoto tra prima e seconda run (esclusa la riga `**Data**:`).
3. **Test portabilità & link integrity**:
   - `grep -rn "/Users/olindo" federation.json wiki/_meta/federated_index.md` → 0 match.
   - Script Python che verifica che ogni link Markdown relativo in `wiki/_meta/federated_index.md` risolva su un file esistente.
4. **Commit + `git push` Milestone B** su `k8s-lab`, poi verifica sull'LXC `10.10.20.11`:
   - `git -C ~/prj/lab/k8s-lab pull && python3 ~/prj/lab/k8s-lab/scripts/wiki/sync_federation.py --check` → exit `0` (verifica coerenza Hub senza falsi blocchi su sibling mancanti o a revisione diversa).
5. Aggiornare `k8s-lab/wiki/entities/MCP_Platform.md` con riferimento sintetico a `federation.json`.
6. **Test E2E MCP live & Sidecar in Antigravity** (aperto su `/Users/olindo/prj/lab/lab.code-workspace`):
   - 1 chiamata read-only su ciascuno dei 5 MCP locali (`llmwiki:kb_stats`, `homepage-k8s:list_config_files`, `homepage-truenas:list_config_files`, `chrome-bookmarks:bookmarks_status`, `office_mac:check_office_status`).
   - Verificare che il sidecar `truenas-sync-flood-monitor` sia attivo e punti al nuovo path `/Users/olindo/prj/lab/k8s-lab/wiki/incidents/...`.
   - *(Nota collaterale da verificare)*: `llmwiki` in `mcp_config.json` punta ancora a `LLM_BASE_URL=http://10.10.20.50:4000/v1` (vecchio LiteLLM) anziché Bifrost H24 (`http://10.10.20.10:4000/v1`).

---

### Fase 6 — Bonifica `gprova` (in coda, con gate distruttivo esplicito)

> [!CAUTION]
> Nessuna eliminazione automatica senza dry-run completo e conferma esplicita dell'elenco esatto dei **19 elementi** (`GEMINI.md` §2).

1. **Pre-audit completo su tutti i 19 elementi `gprova`** (9 Sub-tier A + 10 Sub-tier B):
   - Controllo `git stash list`, branch `ahead`, e `git tag` locali non pushati su tutti i repo.
   - **Salvage completo Sub-tier B**: per ogni repo del Sub-tier B generare `git bundle create <repo>.bundle --all` + archivio `tar` dei file untracked rilevanti (inclusi `RagFlow-mcp-server/{config.json,*ragflow*.sh}`, `prove/bergamini_verifica_63253_c02_1.pdf`, `csi-driver-nfs/*`, `dashboard/*`, `workspaces-images` commit `c5a10d4`).
2. **Disattivazione dipendenze residue**:
   - Prima di cestinare `mlx-backend`: `launchctl bootout "gui/$(id -u)" ~/Library/LaunchAgents/local.mlx-openai-server.plist` e rimozione/archiviazione del plist.
   - Prima di cestinare `gemini-deepsearch-mcp`: rimuovere/aggiornare il riferimento in `~/.config/opencode/opencode.jsonc:138`.
3. **Conferma esplicita dell'elenco esatto** da cestinare.
4. **Rimozione reversibile tramite `/usr/bin/trash`** (svuotamento automatico 30gg non attivo su questo Mac) e verifica spazio liberato (~2.5–3.5 GB).

---

## 5. Piano di Rollback

L'intera migrazione è **100% reversibile** finché non viene svuotato il Cestino della Fase 6, ed è separata in due livelli puliti:

1. **Rollback Milestone B (Fasi 4–5, solo Git)**:
   - `git revert` dei commit di Milestone B su `k8s-lab` (e `git push` + `git pull` sull'LXC) + revert dei 4 file puntatore nei repo figli + rimozione di `/Users/olindo/prj/lab/lab.code-workspace`. Nessun impatto su filesystem o MCP.
2. **Rollback Milestone A (Fasi 2–3, da terminale esterno ad Antigravity chiuso)**:
   - Spostare gli 8 repo da `/Users/olindo/prj/lab/<repo>` indietro a `/Users/olindo/prj/<repo>` e rimuovere `/Users/olindo/prj/lab/`.
   - Ripristinare tutti i file esterni dallo snapshot `~/.gemini/backups/pre-lab-migration-<YYYY-MM-DD>/`: `mcp_config.json`, `config.json`, `projects/`, `sidecars/truenas-sync-flood-monitor/`, `~/.gemini/GEMINI.md`, 3 skill globali, `~/.zshrc`, `org.pindaroli.orbstack-failover.plist`, `~/.homelab-failover/docker-compose.yaml`, `~/.cline/data/settings/cline_mcp_settings.json`, `~/.config/opencode/opencode.jsonc`.
   - Ricaricare il LaunchAgent OrbStack (`bootout` → attesa `launchctl print` → `bootstrap`).
   - Eseguire `sync_cline.py --apply --project /Users/olindo/prj/k8s-lab --project /Users/olindo/prj/pindaroli-arr-helm`.
   - Ripristinare il commit su `k8s-lab`: `git revert pre-lab-migration..HEAD` (se già pushato) o `git reset --hard pre-lab-migration` (se non ancora pushato) + `git push`.
   - Sull'LXC `10.10.20.11`: `mv /home/olindo/prj/lab/{k8s-lab,pindaroli-arr-helm} /home/olindo/prj/`, `git pull` su `k8s-lab`, e rieseguire `sync-lxc-config.sh`.
3. **Impatto infrastruttura runtime**: **zero** — nessuno spostamento tocca container in esecuzione su `mcp-host`, nodi Talos, TrueNAS, OPNsense o immagini GHCR.

---

## 6. Punti Aperti Rimandati (Post-Migrazione Core)

- **Punto 6 — `tdarr/` e `import_music/` dentro `k8s-lab`**:
  - Da decidere separatamente se mantenere operativi sul Mac Studio (aggiornando `rete.json:711`, `tdarr/node/start_node.sh`, `tdarr/configs/Tdarr_Node_Config.json`, `tdarr/tadarr-script.applescript`, l'eventuale progetto Antigravity `tdarr/node`, le configurazioni Beets/script in `import_music/` e ricostruendo `import_music/import_classical/venv`) oppure archiviare `import_music/`.
  - Non blocca né la Milestone A né la Milestone B finché non vengono avviati Tdarr Node locale o gli script di import musicale.
