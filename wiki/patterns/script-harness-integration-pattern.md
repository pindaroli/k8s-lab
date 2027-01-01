---
id: script-harness-integration
title: "Pattern: Script & Harness Integration (Launcher ./go, Catalogo YAML Unificato e Profili homelab-executor)"
type: pattern
status: active
certified_for_ai: true
created_at: 2026-12-28
last_updated: 2027-01-01
in_use_by:
  - project: "k8s-lab"
    paths:
      - "scripts/go.py"
      - "scripts/utils/menu.py"
      - "scripts/unit-test/test_go_menu_engine.py"
      - "scripts/mcp_tools.yaml"
      - "schemas/mcp-tools.schema.json"
      - "docker/homelab-executor/"
      - "docker/homelab-executor/server/catalog.py"
      - "scripts/mcp/validate_mcp_tools.py"
      - "scripts/mcp/project_executor_secrets.sh"
      - "scripts/unit-test/test_mcp_tools_harness.py"
      - ".pre-commit-config.yaml"
      - ".github/workflows/docker-homelab-executor.yml"
      - "scripts/infrastructure/update_homelab_executor.sh"
      - "scripts/infrastructure/lab_mode_full.sh"
      - "scripts/infrastructure/lab_mode_eco.sh"
      - "scripts/infrastructure/lab_mode_off.sh"
      - "scripts/servarr/audit_movie_duplicates.sh"
      - "scripts/servarr/rollout_qbt_bundle.sh"
      - "scripts/antigravity/clean_conversations.sh"
      - "scripts/servarr/cleanup_torrents.sh"
      - "scripts/truenas/collect_truenas_diag.py"
      - "scripts/truenas/collect_truenas_diag.sh"
      - "scripts/truenas/diag-ro/provision_diag_ro.sh"
      - "scripts/ragflow/ragflow-ctl.sh"
tags:
  - "#pattern"
  - "#harness"
  - "#automation"
  - "#scripting"
  - "#mcp"
  - "#homelab-executor"
  - "#go-launcher"
  - "#security"
provenance:
  - "wiki/plans/harness-script-integration-governance.md"
  - "wiki/patterns/go-launcher-script-pattern.md"
  - "wiki/patterns/script-to-mcp-tool-schema-pattern.md"
  - "wiki/patterns/hermes-external-monitor-pattern.md"
  - "wiki/patterns/mcp-secret-projection-pattern.md"
---

# Pattern: Script & Harness Integration

Pattern canonico unificato che fonde e sostituisce i pattern deprecati `go-launcher-script-pattern` e `script-to-mcp-tool-schema-pattern`. Definisce **attori UML, confini architetturali, matrice decisionale anti-ambiguità, requisiti/invarianti fondanti, standard per il launcher locale `./go` (`scripts/go.py`) e standard per il catalogo dichiarativo `scripts/mcp_tools.yaml` nel modello multi-profilo `1 profilo = 1 container` di `homelab-executor`**.

---

## 1. Attori UML, Confini Architetturali e Matrice Decisionale

### 1.1 Mappa Attori UML & Ruoli

#### Attori Umani
- **`<<Actor>> Operatore (Olindo su Mac Studio)`**: sviluppa e testa gli script in locale su Mac, utilizza il menu interattivo `./go` e pubblica le modifiche su Git.

#### Attori Client / Agenti AI
- **`<<System Actor>> Agente AI Locale (Antigravity su Mac)`**: opera su richiesta dell'operatore tramite shell locale Mac e server MCP configurati in `~/.gemini/config/mcp_config.json`.
- **`<<System Actor>> Hermes Agent (profilo telegram-ro + futuri profili su mcp-host)`**: esegue cron di monitoraggio e chat Telegram; non possiede credenziali dei sistemi target e invoca tool esclusivamente tramite Bifrost.

#### Layer di Gateway / Accesso (su `mcp-host`, VM 101)
- **`<<Boundary>> Traefik MCP (mcp-traefik :8100)`**: reverse proxy HTTP interno che instrada i path (`/executor`, `/opnsense`, `/truenas`, `/ragflow`, …) verso i rispettivi container.
- **`<<Control / Gateway>> Bifrost (AI & MCP Gateway :4000)`**: punto di accesso MCP per gli agenti su `mcp-host`; per ogni client MCP configurato applica autenticazione e whitelist per-tool (`tools_to_execute`, `allow_by_default: false` sui profili ristretti).

#### Layer di Esecuzione (Separazione dei Ruoli)
- **`<<Boundary / CLI>> Launcher Locale (scripts/go.py su Mac)`**: menu interattivo CLI per l'operatore umano; scopre ed esegue i wrapper `.sh` eseguibili in `scripts/` mostrando la descrizione in riga 2.
- **`<<System>> Homelab Executor (container custom da k8s-lab)`**: server MCP/REST gestito da questo repository. Legge `scripts/mcp_tools.yaml` ed esegue gli script del repo `k8s-lab`. Supporta un modello aperto a profili di privilegio (**`1 profilo = 1 container`**, es. `ro` oggi, futuri `ops` / `power` domani), ognuno con Bearer token dedicato e credenziali least-privilege separate.
- **`<<External System>> Server MCP Dedicati della Flotta (opnsense, truenas-master-mcp, kubernetes, talos, arrstack-mcp, tuya, meross, …)`**: container MCP terze parti separati da `homelab-executor`. Non leggono `scripts/mcp_tools.yaml`; restano strumenti interattivi/admin per Mac/Antigravity/LAN, fuori dalla governance RO/Write per-tool e **mai** collegati a profili autonomi ristretti.

#### Target & Build
- **`<<System>> Sistemi Target del Lab (TrueNAS, OPNsense, pve-fw, pve1, pve2, Talos K8s, …)`**: infrastruttura su cui vengono lette telemetrie (via identità RO dedicate secondo Invariante I5 di [[hermes-external-monitor-pattern]]) o applicate azioni operative.
- **`<<System>> Pipeline CI/CD (GitHub Actions + GHCR)`**: valida il catalogo `scripts/mcp_tools.yaml`, esegue gli unit test e pubblica l'immagine immutabile `ghcr.io/pindaroli/homelab-executor` su push a `main`.

```mermaid
flowchart LR
    OP["<<Actor>> Operatore (Mac)"] --> GO["<<Boundary>> ./go (scripts/go.py)"]
    OP --> GIT["Git / main"]
    AI["<<System Actor>> Antigravity (Mac)"] --> DED["<<External System>> Server MCP Dedicati (admin/LAN)"]
    AI --> GO

    HERMES["<<System Actor>> Hermes (telegram-ro / futuri profili)"] --> BIF["<<Gateway>> Bifrost :4000"]
    BIF -->|"client executor_ro (Bearer RO)"| TR["<<Boundary>> Traefik :8100"]
    BIF -.->|"futuro client executor_ops (Bearer OPS)"| TR

    TR --> EXRO["<<System>> homelab-executor (EXECUTOR_PROFILE=ro)"]
    TR -.->|"futuro container dedicato"| EXOPS["<<System>> homelab-executor (EXECUTOR_PROFILE=ops)"]

    GIT --> CI["<<System>> GitHub Actions + GHCR"]
    CI -->|"valida YAML + build immagine unica"| EXRO
    CI -.->|"stessa immagine"| EXOPS

    GO -->|"wrapper .sh (HTTP RO o locale Mac)"| EXRO
    GO -->|"script locali Mac / admin / SOPS"| TGT["<<System>> Sistemi Target (TrueNAS, OPNsense, PVE, K8s)"]
    EXRO -->|"identità RO dedicata (I5)"| TGT
    EXOPS -.->|"identità ristretta dedicata (I5)"| TGT
    DED --> TGT
```

### 1.2 Matrice Decisionale Vincolante (Anti-Ambiguità LLM)

| Contesto / Intento | Canale Obbligatorio | Divieto Esplicito |
| :--- | :--- | :--- |
| Automazione autonoma, cron o profilo agentico ristretto (es. Hermes `telegram-ro`) | **Solo** `homelab-executor` con profilo dedicato (`EXECUTOR_PROFILE=ro`), identità target least-privilege (I5) e allowlist Bifrost (`allow_by_default: false`) | **MAI** collegare Server MCP Dedicati (`opnsense`, `truenas-master-mcp`, `kubernetes`, `talos`, `arrstack-mcp`, …) |
| Operazione interattiva / admin guidata dall'operatore su Mac (Antigravity) | Server MCP Dedicati della flotta oppure `./go` (wrapper `.sh` locali Mac) | Non allargare i privilegi di `homelab-executor` profilo `ro` |
| Nuovo script operativo in `k8s-lab/scripts/` | Wrapper `.sh` eseguibile con descrizione in riga 2 (se lanciabile da Mac via `./go`) + eventuale voce in `scripts/mcp_tools.yaml` (default `profiles: ["mac_local"]`) | Aggiungere `"ro"` in `profiles` **solo** se stateless, `read_only: true` e conforme a I2/I5 |

---

## 2. Requisiti e Invarianti Fondanti (R1–R9)

1. **R1 — Pianificazione prima dell'azione**: nessuna modifica a codice o governance senza approvazione esplicita del piano.
2. **R2 — Separazione Governance vs Runtime**: le regole dell'harness risiedono in questo pattern canonico, nelle skill e in `GEMINI.md`; il runtime (`homelab-executor`, CI, `go.py`, wrapper operativi) deve convergere verso questo contratto senza anticipare drift documentali.
3. **R3 — Single Source of Truth**: un solo pattern attivo (`script-harness-integration`) governa `./go` e `mcp_tools.yaml`; `GEMINI.md` mantiene solo un puntatore sintetico (zero duplicazioni).
4. **R4 — Catalogo YAML unificato (`scripts/mcp_tools.yaml`)**:
   - descrive in un'unica sorgente sia i tool esposti nei profili container sia i tool locali Mac (`mac_local`, nessuna esposizione HTTP) per consentire il test locale su Mac;
   - funge da trigger della pipeline CI per pubblicare una nuova immagine `homelab-executor`.
5. **R5 — Validazione automatica e filtro ambiente (KISS)**:
   - validazione automatica bloccante di `scripts/mcp_tools.yaml` (JSON Schema, esistenza `path`, invarianti di profilo/sicurezza, unit test su `build_tool_command`) in pre-commit e CI;
   - filtro ambiente pulito in `scripts/go.py` (nessun runner locale extra da mantenere).
6. **R6 — Superficie minima di `homelab-executor`**:
   - vietati demoni `sshd :2222`, utenti privilegiati/chiavi SSH master/`keys.txt` nel container e `COPY secrets-sops/` nell'immagine GHCR;
   - ogni profilo riceve esclusivamente identità dedicate least-privilege proiettate a runtime ([[mcp-secret-projection-pattern]]).
7. **R7 — Architettura aperta a profili > `ro` (`1 profilo = 1 container`)**:
   - stessa immagine GHCR configurabile via `EXECUTOR_PROFILE` (oggi gira solo `ro`);
   - eventuali profili futuri con poteri maggiori di `ro` girano in container dedicati con Bearer token e volume segreti separati, senza mai allargare i poteri del profilo `ro`.
8. **R8 — Distinzione RO vs Write confinata a `homelab-executor`**:
   - la classificazione per singolo tool (`ro` vs `write`) tramite profili si applica **solo** a `homelab-executor` (`scripts/mcp_tools.yaml`);
   - i Server MCP Dedicati della flotta restano fuori da questa governance e non vengono collegati a profili autonomi ristretti (es. `telegram-ro`).
9. **R9 — Wrapper `./go` su Mac per procedure operative (incluso `scripts/truenas/`)**:
   - le procedure lanciabili da Mac sono esposte via wrapper `.sh` eseguibili con descrizione chiara in riga 2;
   - gli script *target-only* (es. `truenas-diag-root-probe`, `check-sync-flood.py`) restano esclusi dal menu `./go`.

---

## 3. Standard Launcher Locale (`scripts/go.py`)

`scripts/go.py` è il menu interattivo CLI per l'operatore umano su Mac Studio: scansiona ricorsivamente `scripts/` (escludendo `unit-test`, `utils`, directory nascoste e se stesso), elenca i file **eseguibili** e li lancia preservando `PYTHONPATH=scripts/` e rimuovendo eventuali variabili proxy (`HTTP_PROXY`, `HTTPS_PROXY`, `ALL_PROXY`).

### 3.1 Regole Obbligatorie per gli Script in `./go`
1. **Estensione e permessi**: `./go` scopre **esclusivamente file `.sh` eseguibili (`chmod +x`)**. Gli script `.py` e i playbook Ansible vanno invocati tramite un wrapper `.sh`.
2. **Descrizione obbligatoria in riga 2**:
   ```bash
   #!/usr/bin/env bash
   # Descrizione sintetica e chiara mostrata nel menu ./go.
   ```
   - La riga 2 deve essere un commento descrittivo (`# ...`), max ~60 caratteri (troncati oltre 60 da `get_script_description()`).
   - `get_script_description()` deve saltare esplicitamente eventuali direttive `# @...` (es. `# @requires: darwin`) per non mostrarle come descrizione nel menu.
3. **CWD Independence**: poiché `go.py` mantiene la working directory da cui è stato lanciato, ogni script deve risolvere autonomamente la root del repository:
   ```bash
   SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
   ROOT_DIR="$(cd "$SCRIPT_DIR/../.." && pwd)"  # Adatta i '../' in base alla profondità
   cd "$ROOT_DIR" || exit 1
   ```
   Per script Python invocati direttamente o dal wrapper:
   ```python
   import os

   SCRIPT_DIR = os.path.dirname(os.path.realpath(__file__))
   ROOT_DIR = os.path.abspath(os.path.join(SCRIPT_DIR, "..", ".."))
   os.chdir(ROOT_DIR)
   ```
4. **Convenzione Wrapper per `.py` / Playbook Ansible**:
   - Delegare con `exec python3 "$SCRIPT_DIR/<script>.py" "$@"` oppure `ansible-playbook -i ansible/inventory.ini ansible/<playbook>.yml "$@"`.
   - **Default sicuro read-only**: se lo script sottostante richiede flag operativi obbligatori (`--check` / `--apply` / `--remove`), il wrapper senza argomenti deve assumere il default non distruttivo (es. `--check`).
5. **Classificazione Runtime degli Script**:
   - **Condivisi**: eseguibili sia su Mac sia su Linux senza dipendenze OS.
   - **Mac-only** (`# @requires: darwin`): dipendenze OS macOS (AppleScript/JXA, OrbStack, DB locali IDE) oppure script operativi riservati alla workstation Mac Studio dell'operatore.
   - **Target-only**: script destinati ad essere eseguiti esclusivamente sugli host remoti (es. wrapper `sudo` root o sonde di boot) — **esclusi** da `./go`.
   - **Sensori `ro`**: esposti su `homelab-executor` (`EXECUTOR_PROFILE=ro`); eventuale wrapper `./go` adotta modalità HTTPS-first verso `/executor` con opzione `--local` per debug su Mac.
6. **Direttiva di filtro OS e modalità non-interattiva (contratto target `go.py`)**:
   - Direttiva opzionale `# @requires: darwin|linux` in testa allo script per filtrare automaticamente gli entrypoint in base alla piattaforma.
   - Flag `--list` (non interattivo, exit `0`) per verifica deterministica del catalogo in test/gate; l'avvio posizionale `./go <N>` resta invariato.

### 3.2 Esempio Wrapper Conforme

```bash
#!/usr/bin/env bash
# Audit stato diagnostica RO TrueNAS (default --check).
# @requires: darwin
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ROOT_DIR="$(cd "$SCRIPT_DIR/../.." && pwd)"
cd "$ROOT_DIR" || exit 1

if [[ $# -eq 0 ]]; then
    exec python3 "$SCRIPT_DIR/diag-ro/provision_diag_ro.py" --check
fi
exec python3 "$SCRIPT_DIR/diag-ro/provision_diag_ro.py" "$@"
```

### 3.3 Standard Menu & Submenu Interattivi (`go_menus:` + `scripts/utils/menu.py`)

Ogni nuovo comando o modifica a un comando esistente in `./go` con scelte o flag multipli **DEVE** seguire uno dei due canali unificati:
1. **Menu statico / parametrizzato**: dichiarare l'alberatura nella sezione top-level **`go_menus:`** di `scripts/mcp_tools.yaml` (validata da `schemas/mcp-tools.schema.json` e `scripts/mcp/validate_mcp_tools.py`; ignorata dal loader container `catalog.py`).
   - Supporta `submenu` ricorsivi, `args`, `prompts` (`text`, `int`, `choice`, `confirm`) e `confirm_before_run` (sempre con `default=False` per azioni mutanti o distruttive).
2. **Menu dinamico *data-driven***: importare le primitive condivise da **`scripts/utils/menu.py`** (`choose`, `choose_multi`, `ask`, `confirm`, `BackToMenu`), basate su `gum` (Homebrew) con fallback automatico `termios`/`tty`.
   - Ogni script migrato deve risolvere autonomamente `scripts/` in `sys.path` e includere `/opt/homebrew/bin` nel `PATH` così da funzionare anche fuori da `./go`.

> **Divieto esplicito**: è vietato introdurre nuovi menu ad hoc con `read -p` o `input()` grezzi per comandi esposti in `./go`.

---

## 4. Standard Catalogo Unificato (`scripts/mcp_tools.yaml`) & Modello Multi-Profilo

`scripts/mcp_tools.yaml` è la Single Source of Truth dei tool di `homelab-executor`. Ogni modifica al file o al relativo schema `schemas/mcp-tools.schema.json` è validata prima del build dell'immagine.

### 4.1 Struttura Principale e Campi del Singolo Tool

| Campo | Tipo | Obbligo / Default | Descrizione |
| :--- | :--- | :--- | :--- |
| `name` | string | Obbligatorio | Identificativo univoco snake_case (max 64 caratteri). |
| `description` | string | Obbligatorio | Descrizione chiara per LLM. **Evitare pseudo-tag XML** (es. `<system>`) per non innescare filtri `prompt_scan`. |
| `type` | enum | Obbligatorio | Runtime: `python`, `bash`, `ansible`. |
| `path` | string | Obbligatorio | Percorso relativo rispetto alla root di `k8s-lab`. Deve esistere su disco. |
| `profiles` | array[string] | Obbligatorio | Profili autorizzati a esporre il tool (es. `["ro", "mac_local"]`, `["mac_local"]`, futuri `["ops", "mac_local"]`). |
| `read_only` | boolean | Obbligatorio | `true` se il tool non altera stato su alcun sistema. |
| `async_capable` | boolean | Default `false` | Se `true`, idoneo all'esecuzione asincrona/background. |
| `executionType` | enum | `"direct"` \| `"task"` | Modello di esecuzione MCP 2.0 (`direct` inline sincrono, `task` asincrono). |
| `taskOptions` | object | Opzionale | `{supported, defaultMode, asyncTriggerThresholdSeconds, maxTtlSeconds}`. |
| `timeout_seconds` | integer | Default `60` | Timeout massimo per prevenire deadlock del container. |
| `parameters` | object | Obbligatorio | JSON Schema degli argomenti accettati (`type: object`, `properties`, `required`). |
| `cli_mapping` / `ansible_mapping` | object | Secondo `type` | Mappatura esplicita di flag CLI (`args`) o `extra_vars` / `limit` Ansible. |

### 4.2 Invarianti Bloccanti del Catalogo (Pre-Commit & CI)
1. **Fail-closed su profilo `ro`**: `"ro" in profiles` $\implies$ `read_only: true`. Un tool mutante non può mai essere registrato nel profilo `ro`.
2. **Divieto di self-update nei container**: nessun tool di auto-aggiornamento (es. `update_homelab_executor`) può comparire in profili container.
3. **Esistenza reale dei `path`**: ogni `path` dichiarato in `mcp_tools.yaml` deve puntare a un file esistente nel repository (no tool orfani da hardware dismesso).
4. **Copertura completa dei parametri**: ogni parametro in `parameters.properties` (salvo `dry_run` con default) deve essere mappato in `cli_mapping` o `ansible_mapping`.
5. **Anti-loop HTTP**: i tool di tipo `python` devono puntare direttamente allo script `.py`, **mai** a un wrapper `.sh` pensato per invocare via HTTP l'executor stesso.
6. **Passwordless & CWD Independence**: nessun parametro accetta o trasmette password; il runner imposta sempre `cwd` alla root del repository e usa SSH `BatchMode=yes`.

### 4.3 Modello Runtime `1 profilo = 1 container`
- **Stessa immagine immutabile GHCR**: `ghcr.io/pindaroli/homelab-executor` parametrizzata tramite `EXECUTOR_PROFILE=<profilo>`.
- **Isolamento credenziali**: contratto profile-agnostic di `/run/profile-secrets/` montato in sola lettura (`:ro`) da directory host dedicata per profilo, con staging in `tmpfs` per utente non-root (vedere **Archetipo 3** in [[mcp-secret-projection-pattern]]):
  - `bearer_token` (token univoco per profilo)
  - chiavi SSH dedicate del profilo (least-privilege secondo I5)
  - `known_hosts` filtrato ai soli host raggiungibili dal profilo
  - `ssh_config` opzionale del profilo
- **Zero superfici legacy**: nessun demone `sshd :2222`, nessun utente `executor` con chiavi master, nessun `secrets-sops/` copiato nell'immagine Docker.
- **Serializzazione sensori critici**: i sensori ad alto impatto/concorrenza (es. `truenas_sync_flood_diag`) devono essere serializzati tramite lock dedicato.
- **Convenzione di Naming**:
  - Il profilo **`ro`** mantiene nome servizio/container `homelab-executor` e path Traefik `/executor` (compatibilità 100% con Bifrost, `telegram-ro`, `dynamic.yaml`, `collect_hermes_obs.py`).
  - Eventuali profili futuri usano nomi, router e volumi distinti (es. `homelab-executor-ops`, path `/executor-ops`, directory segreti `/opt/mcp-fleet/secrets/executor-ops`).
- **Pipeline CI/CD**: GitHub Actions esegue un job `validate` bloccante (JSON Schema, invarianti di sicurezza, unit test `build_tool_command`) su `push` e `pull_request` prima del job di build/push su `main`.

---

## 5. Checklist per Aggiungere un Nuovo Script, Tool o Profilo

### Nuovo script operativo / wrapper `./go`
- [ ] Creare lo script in `scripts/<area>/`.
- [ ] Se lanciabile da Mac via `./go`: creare wrapper `.sh` eseguibile (`chmod +x`), descrizione sintetica in riga 2, eventuale `# @requires: darwin|linux`, CWD independence e default sicuro read-only.
- [ ] Se ha scelte o flag multipli: dichiarare la voce in `go_menus:` dentro `scripts/mcp_tools.yaml` (se statico/parametrizzato) oppure usare `scripts/utils/menu.py` (se dinamico *data-driven*). Niente menu ad hoc con `read -p`/`input()`.
- [ ] Se *target-only*: non aggiungere wrapper in `./go`.
- [ ] Verificare che `./go --list` lo elenchi correttamente e che `scripts/mcp/validate_mcp_tools.py` passi.

### Nuova voce in `scripts/mcp_tools.yaml`
- [ ] Determinare la destinazione: default `profiles: ["mac_local"]`.
- [ ] Aggiungere `"ro"` solo se stateless, `read_only: true`, conforme a I2/I5 e senza pseudo-tag XML nella `description`.
- [ ] Per tool `python`, puntare al `.py` diretto (mai al wrapper HTTP `.sh`).
- [ ] Verificare `path` esistente, mapping completo dei parametri e `timeout_seconds` esplicito.
- [ ] Eseguire la validazione automatica / CI prima del merge su `main`.

### Nuovo profilo `homelab-executor` (oltre `ro`)
- [ ] Definire identità target dedicata least-privilege (mai riusare credenziali di `ro` o admin condivise).
- [ ] Creare directory segreti dedicata `/opt/mcp-fleet/secrets/executor-<profilo>` con Bearer token univoco e `known_hosts` filtrato (Archetipo 3 di [[mcp-secret-projection-pattern]]).
- [ ] Dichiarare un container dedicato (`homelab-executor-<profilo>`) con `EXECUTOR_PROFILE=<profilo>` e router Traefik separato (`/executor-<profilo>`).
- [ ] Configurare un client Bifrost separato con allowlist esplicita (`allow_by_default: false`).

---

## 6. Relazioni & Pattern Collegati
- [[hermes-external-monitor-pattern]] — invarianti I1–I6 per monitoraggio esterno (sensori stateless `ro`, identità I5).
- [[mcp-secret-projection-pattern]] — proiezione segreti `readOnlyRootFilesystem` (Archetipi 1–2 K8s e Archetipo 3 Docker Compose per profilo).
- `go-launcher-script-pattern` *(deprecated, sostituito da questo pattern)*.
- `script-to-mcp-tool-schema-pattern` *(deprecated, sostituito da questo pattern)*.
- Piano di governance: [[harness-script-integration-governance]].
- Piano di migrazione runtime: [[homelab-executor-profiles-and-truenas-migration]].
