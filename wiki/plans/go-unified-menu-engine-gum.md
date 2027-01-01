---
title: "Motore Unificato Menu & Submenu ./go (gum + go_menus in mcp_tools.yaml)"
type: plan
status: archived
certified_for_ai: false
created_at: 2027-01-01
completed_at: 2027-01-01
tags:
  - "#scripting"
  - "#go-launcher"
  - "#mcp"
  - "#ux"
  - "#governance"
---

# Piano: Motore Unificato Menu & Submenu `./go` (`gum` + `go_menus:` in `mcp_tools.yaml`)

> [!NOTE]
> Piano progettato tramite `/grill-me` (`2027-01-01`) e strutturato per esecuzione deterministica step-by-step anche da un esecutore leggero. Prerequisito **`gum` `2.0.2`** già installato via Homebrew (`/opt/homebrew/bin/gum`).

---

## 1. Obiettivo e Decisioni Architetturali Approvate

Unificare la gestione dei menu e sottomenu del launcher `./go` (`scripts/go.py`) eliminando menu ad hoc duplicati, introducendo navigazione uniforme (`↑`/`↓` + `Enter` + `<Esc>` per risalire di livello) e rendendo configurabile l'alberatura dei submenu in **`scripts/mcp_tools.yaml`**.

### Decisioni Vincolanti (esito `/grill-me`)
1. **SSoT configurazione (`go_menus:`)**: sezione top-level `go_menus:` dentro `scripts/mcp_tools.yaml`, validata da `schemas/mcp-tools.schema.json` e `scripts/mcp/validate_mcp_tools.py`. Lato container `homelab-executor`, `docker/homelab-executor/server/catalog.py` ignora `go_menus:` senza impatti sui profili `ro`/`ops`.
2. **Motore UI (`gum` via Homebrew + fallback stdlib)**:
   - Modulo condiviso **`scripts/utils/menu.py`** (solo stdlib Python + subprocess verso `gum` se presente in `PATH`, con fallback automatico a `termios`/`tty` se `gum` non è disponibile).
   - **Caricamento YAML zero-venv**: prova `import yaml`; se `PyYAML` non è installato nel `python3` di sistema, esegue `yq -o=json '.go_menus // {}' scripts/mcp_tools.yaml` (`/opt/homebrew/bin/yq` già presente).
   - Due livelli in `scripts/utils/menu.py`:
     - **Motore dichiarativo ricorsivo (`run_declarative_menu`)** per `go_menus:`.
     - **Primitive riutilizzabili (`choose`, `choose_multi`, `ask`, `confirm`, `BackToMenu`)** per gli script dinamici *data-driven*.
3. **UX Navigazione `./go` (`scripts/go.py`)**:
   - Lista principale navigabile con **`↑`/`↓` + `Enter` + `<Esc>`** (`gum filter` / `gum choose`, con badge `[▸]` sugli script che hanno un submenu in `go_menus:` e prefisso cartella allineato per riga).
   - **`<Esc>`**: risale sempre di **1 livello** (sottomenu → menu superiore → menu principale `./go` → uscita).
   - **Fine esecuzione comando**: mostra pausa leggibile (`Esecuzione terminata. [Invio] torna al menu ./go | [Esc] esci`) e riporta al menu principale di `./go`.
   - **Compatibilità CLI & Automazioni**:
     - `./go --list` resta invariato (stampa testuale non-interattiva, exit `0`).
     - `./go <N> <args...>` o esecuzione senza TTY (`not sys.stdin.isatty()`): **bypass totale** dei menu e pass-through diretto allo script.
     - `./go <N>` (solo numero, interattivo): entra direttamente nel submenu di `<N>` (se presente) o lo esegue, tornando poi al menu `./go`.
4. **Perimetro di Migrazione**: tutti gli script interattivi e CLI multi-modalità (**esclusi** i ~30 comandi 1-click senza submenu).
5. **Persistenza nella Wiki**: aggiornamento del pattern canonico attivo [[script-harness-integration-pattern]] + richiamo sintetico in `GEMINI.md` + rigenerazione `wiki/wiki_context.md`.

---

## 2. Contratto Schema `go_menus:` (`scripts/mcp_tools.yaml`)

Chiave di `go_menus`: percorso relativo dello script `.sh` dalla root del repository (es. `"scripts/ragflow/ragflow-ctl.sh"`).

```yaml
go_menus:
  "scripts/ragflow/ragflow-ctl.sh":
    title: "RAGFlow On-Demand Controller"
    items:
      - label: "Status"
        args: ["status"]
      - label: "Avvia (up)"
        args: ["up"]
      - label: "Sync & Spegni (down)"
        args: ["down"]
      - label: "Solo Sync (sync)"
        args: ["sync"]
      - label: "Opzioni avanzate..."
        submenu:
          title: "RAGFlow — Opzioni Avanzate"
          items:
            - label: "Avvia e apri browser (up --open)"
              args: ["up", "--open"]
            - label: "Spegni forzato (down --force)"
              args: ["down", "--force"]
              confirm_before_run: "Confermi lo spegnimento forzato di RAGFlow?"
```

### Campi supportati per ogni nodo `item`
- `label` (`string`, obbligatorio): etichetta mostrata nel selettore.
- `description` (`string`, opzionale): nota breve mostrata accanto alla label.
- **Esattamente uno tra**:
  - `submenu`: oggetto `{ title: string, items: [...] }` (ricorsivo).
  - `args`: lista di stringhe (`list[str]`, anche vuota `[]`) passate allo script; supporta placeholder `{{ var }}` popolati da `prompts`.
- `prompts` (`list[object]`, opzionale, valido solo con `args`):
  - `name` (`string`): nome variabile per `{{ name }}` o flag condizionale.
  - `type`: `"text"` | `"int"` | `"choice"` | `"confirm"`.
  - `prompt` (`string`): testo mostrato all'utente.
  - `default` (opzionale): valore di default.
  - `choices` (`list[str]`, obbligatorio per `type: choice`).
  - `flag` (`string`, opzionale): se valorizzato, aggiunge `[flag, value]` (per `text`/`int`/`choice`) oppure `[flag]` se `true` (per `confirm`). Se omesso, sostituisce `{{ name }}` in `args`.
  - `optional` (`boolean`, default `false`): se `true` e input vuoto, omette il flag.
- `confirm_before_run` (`string`, opzionale): se presente, chiede `confirm(...)` prima di eseguire; `<Esc>` torna al menu corrente.

---

## 3. Perimetro Completo degli Script

### Gruppo 1 — Menu statici esistenti → `go_menus:` (6 script)
1. `scripts/ragflow/ragflow-ctl.sh` (`status`, `up`, `up --open`, `down`, `down --force`, `sync`)
2. `scripts/benchmarks/strata-tune.sh` (submenu nodo `mac-studio` / `lxc-strata` → azione `plan` / `auto` / `apply` / `rollback` / `report` + `--doc`; `confirm_before_run` su `apply`/`rollback`)
3. `scripts/benchmarks/strata-bench-run.sh` (submenu nodo `mac-studio` / `lxc-strata` → prompt `suite`, `concurrency`, `repeat`, `condition` + `--doc`)
4. `scripts/strata-mac/strata-mac-monitor.sh` (scelta target monitor Mac Studio / CT 300; verificare flag CLI in `strata-mac-monitor.sh` e aggiungere supporto argomento posizionale/flag se manca)
5. `scripts/infrastructure/lab_mode_status.sh` (`Status standard` → `[]`, `Status verbose` → `["--verbose"]`, `Output raw` → `["--raw"]`)
6. `scripts/strata-mac/strata-mac-pause-for-gui.sh` (`Sospendi e apri Strata.app` → `[]`, `Solo sospendi (--no-gui)` → `["--no-gui"]`)

### Gruppo 3 — Script CLI multi-flag → nuovi submenu in `go_menus:` (13 script)
*(Nota: verificare i flag esatti di ogni script con `--help` o lettura codice prima di scrivere la voce YAML)*
1. `scripts/network/wake_node.sh` (`pve1`, `pve2`, `truenas`, `all`, con prompt `confirm` per `--dry-run`)
2. `scripts/truenas/diag-ro/provision_diag_ro.sh` (`--check`, `--apply` con conferma, `--remove` con conferma)
3. `scripts/truenas/collect_truenas_diag.sh` (default HTTP RO `[]`, locale Mac `["--local"]`, stateless `["--stateless"]`)
4. `scripts/infrastructure/sync_homepage_mode.sh` (`--mode full`, `--mode eco`, `--mode off`, `--mode external`)
5. `scripts/hermes/deploy-telegram-ro.sh` (`--check`, `--apply`, `--apply --force-config` con conferma)
6. `scripts/mcp/project_executor_secrets.sh` (`--profile ro --check`, `--profile ro --apply` con conferma)
7. `scripts/infrastructure/update_homelab_executor.sh` (`Rollout standard` `[]`, `Rollout forzato (--force)` con conferma)
8. `scripts/infrastructure/check_proxmox_smart.sh` (`Report standard` `[]`, `Verbose` `["--verbose"]`, `Check` `["--check"]`)
9. `scripts/docker/check_docker_updates.sh` (`Controllo standard` `[]`, `Tutti (--all)` `["--all"]`, `JSON` `["--json"]`)
10. `scripts/ragflow/ingestion_stats.sh` (`Report CLI` `[]`, `Report HTML` `["--html"]`, `Filtro dataset` con prompt `--dataset`)
11. `scripts/servarr/fix_movie_posters.sh` (`Dry-run` `["--dry-run"]`, `Applica (--apply)` con conferma, `Filtra titolo` con prompt `--filter`)
12. `scripts/servarr/trigger_normalization.sh` (verifica flag `--tail` / argomento film prima di mappare)
13. `scripts/benchmarks/run_promptfoo_ocr.sh` (verifica flag `--dry-run`, `--all-models`, `--backend`, `--doc` prima di mappare)

### Gruppo 2 — Script dinamici *data-driven* → `scripts/utils/menu.py` (7 script)
Non vanno in `go_menus:` (caricano liste live a runtime), ma vanno migrati alle primitive di `scripts/utils/menu.py` (`ask`, `choose`, `choose_multi`, `confirm`, `BackToMenu`) per garantire `<Esc>` e UX uniforme:
1. `scripts/servarr/qb_handoff.sh` (rimuovere le ~60 righe duplicate di `termios`/`tty` e importare `utils.menu`)
2. `scripts/servarr/cleanup_torrents.py`
3. `scripts/servarr/merge_movie_versions.py`
4. `scripts/servarr/sanitize_movie_folder.py`
5. `scripts/antigravity/clean_conversations.py`
6. `scripts/benchmarks/strata-bench-compare.sh`
7. `scripts/strata-mac/strata-mac-switch-profile.sh`

*(Esclusi dal piano: i ~30 comandi 1-click diretti come `check_lab.sh`, `check_k8s.sh`, `validate_network.sh`, `test_dns.sh`, `test_dhcp.sh`, `lab_mode_full/eco/off.sh`, `tdarr_worker_*`, `build_wiki_context.sh`, `sync-lxc-config.sh`, `hermes-backup.sh`.)*

---

## 4. Fasi Operative e Gate Bloccanti

### Fase 1 — Libreria Condivisa `scripts/utils/menu.py`
- **File da creare**: `scripts/utils/menu.py`
- **Requisiti implementativi**:
  - Solo stdlib Python (`os`, `sys`, `json`, `shutil`, `subprocess`, `select`, `termios`, `tty`) + chiamate a `gum` se `shutil.which("gum")` è presente (includendo `/opt/homebrew/bin` nel `PATH`).
  - Eccezione `BackToMenu(Exception)` sollevata quando `gum` esce con `130` (o su `Esc` nel fallback `termios`).
  - Funzioni pubbliche:
    - `load_go_menus(catalog_path: Path) -> dict`: usa `yaml.safe_load` se disponibile, altrimenti `yq -o=json '.go_menus // {}' <catalog_path>`.
    - `choose(title: str, options: list[str], *, searchable: bool = False) -> int`: usa `gum filter` (se `searchable=True`, es. lista `./go`) o `gum choose` (submenu), restituisce l'indice 0-based; `Esc` solleva `BackToMenu`. Fallback stdlib numerico con `<Esc>` se `gum` non è presente.
    - `choose_multi(title: str, options: list[str]) -> list[int]`: usa `gum choose --no-limit`.
    - `ask(prompt: str, default: str = "") -> str`: usa `gum input` (con `--value`/`--placeholder`) o fallback `termios` con `<Esc>`.
    - `confirm(prompt: str, default: bool = False) -> bool`: usa `gum confirm` (`--default=true/false`); `Esc` (`130`) solleva `BackToMenu`.
    - `wait_return_or_exit(prompt: str) -> bool`: legge un singolo tasto (`Enter` → `True` torna al menu, `Esc`/`q` → `False` esce).
    - `run_declarative_menu(menu_def: dict) -> list[str]`: navigazione ricorsiva stack-based su `submenu`/`args`/`prompts`/`confirm_before_run`; `Esc` al livello 0 solleva `BackToMenu`.
- **Gate Bloccante 1**:
  ```bash
  python3 -m py_compile scripts/utils/menu.py
  uv run --with pytest pytest scripts/unit-test/test_go_menu_engine.py
  ```
  - Criterio PASS: 0 errori sintassi e 100% test unitari verdi (mock `gum`, navigazione submenu, `BackToMenu` multi-livello, `prompts` text/int/choice/confirm, `confirm_before_run`, fallback senza `gum`).

### Fase 2 — Schema JSON & Validatore `scripts/mcp_tools.yaml`
- **File da modificare**:
  - `schemas/mcp-tools.schema.json`: aggiungere proprietà opzionale `go_menus` a root (oggetto `additionalProperties` con `$defs` ricorsivo per `menuNode` e `menuItem`).
  - `scripts/mcp/validate_mcp_tools.py`: validare che ogni chiave in `go_menus` punti a un file `.sh` esistente ed eseguibile dentro `repo_root`, e che nessun nodo definisca contemporaneamente sia `submenu` sia `args`.
  - `scripts/unit-test/test_mcp_tools_harness.py`: aggiungere test che verifichi che `catalog.load_tools_catalog(..., "ro")` ignora `go_menus` e che `validate_catalog` blocca `go_menus` con path inesistenti o nodi malformati.
- **Gate Bloccante 2**:
  ```bash
  uv run --with pyyaml --with jsonschema python3 scripts/mcp/validate_mcp_tools.py
  uv run --with pyyaml --with jsonschema --with pytest pytest scripts/unit-test/test_mcp_tools_harness.py
  ```
  - Criterio PASS: `VALIDATION OK` e 100% test harness verdi.

### Fase 3 — Aggiornamento `scripts/go.py` (Navigazione `↑`/`↓` + `go_menus:` + Ritorno a `./go`)
- **File da modificare**: `scripts/go.py`
- **Requisiti implementativi**:
  - Caricare `go_menus = load_go_menus(REPO_ROOT / "scripts" / "mcp_tools.yaml")`.
  - Mantenere `--list` identico e non-interattivo (aggiungere opzionalmente `[▸]` dove presente in `go_menus`).
  - In modalità CLI con argomenti (`./go <N> <args...>`) o non-TTY: pass-through diretto, nessuna UI `gum`, exit con returncode dello script.
  - In modalità interattiva (`./go` o `./go <N>` senza extra args):
    - Loop principale con `choose(..., searchable=True)` sui 53 script (formato `[NN] [▸] dir/file.sh — desc`).
    - Se lo script ha una voce in `go_menus`, invocare `run_declarative_menu(go_menus[rel_path])` per ottenere `extra_args`; se solleva `BackToMenu`, tornare al loop principale di `./go`.
    - Eseguire lo script con `subprocess.call`, poi chiamare `wait_return_or_exit(...)`: `Enter` torna al menu principale di `./go`, `Esc` esce cleanly (`0`).
- **Gate Bloccante 3**:
  ```bash
  python3 -m py_compile scripts/go.py
  ./go --list >/dev/null
  ./go 30 status >/dev/null
  ```
  - Criterio PASS: `--list` exit `0`, pass-through CLI non-interattivo funzionante senza blocchi TTY.

### Fase 4 — Popolamento `go_menus:` in `scripts/mcp_tools.yaml` (Gruppi 1 + 3)
- **File da modificare**:
  - `scripts/mcp_tools.yaml`: aggiungere sezione `go_menus:` per tutti i 6 script del Gruppo 1 e i 13 script del Gruppo 3 (dopo aver verificato i flag esatti di ciascuno).
  - Script del Gruppo 1: assicurarsi che accettino tutti i parametri passati da `go_menus:` via CLI (es. aggiungere flag/argomento a `strata-mac-monitor.sh` se oggi accetta solo `read -p`); mantenere eventuali `show_menu()` interni solo come fallback se lanciati direttamente fuori da `./go` senza argomenti.
- **Gate Bloccante 4**:
  ```bash
  bash -n scripts/ragflow/ragflow-ctl.sh scripts/benchmarks/strata-tune.sh scripts/benchmarks/strata-bench-run.sh scripts/strata-mac/strata-mac-monitor.sh scripts/infrastructure/lab_mode_status.sh scripts/strata-mac/strata-mac-pause-for-gui.sh
  uv run --with pyyaml --with jsonschema python3 scripts/mcp/validate_mcp_tools.py
  python3 -c "from pathlib import Path; import sys; sys.path.insert(0,'scripts'); from utils.menu import load_go_menus; m=load_go_menus(Path('scripts/mcp_tools.yaml')); print('Loaded go_menus:', len(m)); assert len(m) >= 19"
  ```
  - Criterio PASS: `bash -n` OK, `VALIDATION OK`, `len(go_menus) >= 19`.

### Fase 5 — Migrazione Script Dinamici su `scripts/utils/menu.py` (Gruppo 2)
- **File da modificare**:
  1. `scripts/servarr/qb_handoff.sh` (rimuove implementazione locale `termios`/`tty`, importa `utils.menu`)
  2. `scripts/servarr/cleanup_torrents.py`
  3. `scripts/servarr/merge_movie_versions.py`
  4. `scripts/servarr/sanitize_movie_folder.py`
  5. `scripts/antigravity/clean_conversations.py`
  6. `scripts/benchmarks/strata-bench-compare.sh`
  7. `scripts/strata-mac/strata-mac-switch-profile.sh`
- **Vincolo**: preservare al 100% i flag CLI esistenti e il comportamento non-interattivo (`--dry-run`, `--list`, `--help`, ecc.) di ciascuno dei 7 script.
- **Gate Bloccante 5**:
  ```bash
  bash -n scripts/servarr/qb_handoff.sh scripts/benchmarks/strata-bench-compare.sh scripts/strata-mac/strata-mac-switch-profile.sh
  python3 -m py_compile scripts/servarr/cleanup_torrents.py scripts/servarr/merge_movie_versions.py scripts/servarr/sanitize_movie_folder.py scripts/antigravity/clean_conversations.py
  ./scripts/servarr/qb_handoff.sh -h >/dev/null
  ./scripts/servarr/cleanup_torrents.sh --help >/dev/null
  ./scripts/antigravity/clean_conversations.sh --help >/dev/null
  ```
  - Criterio PASS: sintassi bash/Python 100% valida e `--help` exit `0` su tutti gli script migrati.

### Fase 6 — Persistenza nella Wiki & Governance (Punto 3)
- **File da modificare**:
  - `wiki/patterns/script-harness-integration-pattern.md`:
    - Aggiornare `last_updated` e `in_use_by` (aggiungere `scripts/utils/menu.py` e `scripts/unit-test/test_go_menu_engine.py`).
    - Aggiungere sezione **§3.3 Standard Menu & Submenu Interattivi (`go_menus:` + `scripts/utils/menu.py`)**:
      - Regola vincolante: ogni nuovo comando o modifica a comando esistente in `./go` con scelte/flag multipli **DEVE** dichiarare il proprio albero in `go_menus:` dentro `scripts/mcp_tools.yaml` (se statico/parametrizzato) oppure usare `scripts/utils/menu.py` (`gum` + `<Esc>` back) se dinamico *data-driven*. Vietato introdurre nuovi menu ad hoc con `read -p` o `input()` grezzi.
    - Aggiornare la **Checklist §5** ("Nuovo script operativo / wrapper `./go`") includendo il controllo `go_menus:` / `utils/menu.py` e `validate_mcp_tools.py`.
  - `GEMINI.md`: aggiungere una riga sintetica nella regola `Script & Harness Governance` che richiama lo standard `go_menus:` / `scripts/utils/menu.py` per i comandi `./go`.
  - Archiviare questo piano (`status: archived`, `certified_for_ai: false`) a completamento verificato.
- **Gate Bloccante 6 (Finale)**:
  ```bash
  uv run --with pyyaml --with jsonschema python3 scripts/mcp/validate_mcp_tools.py
  uv run --with pyyaml --with jsonschema --with pytest pytest scripts/unit-test/test_mcp_tools_harness.py scripts/unit-test/test_go_menu_engine.py
  python3 scripts/network/validate_network.py && python3 scripts/wiki/build_wiki_context.py
  ```
  - Criterio PASS: tutte le validazioni e test 100% verdi, `wiki/wiki_context.md` e `todo.md` rigenerati senza errori.

---

## 5. Guardrail Operativi (Edge Cases per l'Esecutore)

1. **Default sicuro su `confirm_before_run`**: qualsiasi azione distruttiva o mutante (`--remove`, `--force`, `--force-config`, `apply`, `rollback`) **DEVE** usare `confirm(..., default=False)` (cioè `Enter` = **Annulla**, mai Conferma) per prevenire esecuzioni accidentali da doppio `Enter`.
2. **Indipendenza da `./go` per gli script del Gruppo 2**: gli script che importano `utils.menu` (`qb_handoff.sh`, `cleanup_torrents.py`, `merge_movie_versions.py`, `sanitize_movie_folder.py`, `clean_conversations.py`, `strata-bench-compare.sh`, `strata-mac-switch-profile.sh`) devono risolvere autonomamente `scripts/` in `sys.path` e includere `/opt/homebrew/bin` nel `PATH`, così funzionano identici anche se lanciati direttamente senza `./go`.
3. **Import safe in CI/Linux senza `gum`/`yq`**: `scripts/utils/menu.py` non deve mai fallire all'import se `gum` o `yq` mancano (es. runner GitHub Actions Linux dove girano gli unit test con `PyYAML` e mock).
4. **Rebuild CI `homelab-executor`**: ogni modifica a `scripts/mcp_tools.yaml` (inclusa `go_menus:`) innesca `.github/workflows/docker-homelab-executor.yml` su push a `main`. È atteso e innocuo perché `catalog.py` ignora `go_menus:`; verificare comunque che il job `validate` passi al 100%.

---

## 6. Piano di Rollback

- Tutte le modifiche sono confinate al repository Git locale `k8s-lab` (zero modifiche su cluster K8s, TrueNAS o OPNsense).
- **Rollback istantaneo**: `git checkout -- scripts/go.py scripts/mcp_tools.yaml schemas/mcp-tools.schema.json scripts/mcp/validate_mcp_tools.py` + rimozione `scripts/utils/menu.py` (o `git revert <commit>` dopo il commit).
- `gum` può restare installato su Mac senza alcun effetto collaterale (oppure `brew uninstall gum`).
