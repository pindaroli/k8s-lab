---
title: "Piano 1: Governance Harness Unificato (Pattern, Wiki, Skill, SSoT)"
type: plan
status: archived
certified_for_ai: false
created_at: 2026-12-28
last_updated: 2026-12-28
archived_at: 2026-12-28
tags:
  - "#plan"
  - "#harness"
  - "#governance"
  - "#pattern"
  - "#homelab-executor"
  - "#go-launcher"
  - "#mcp"
  - "#security"
provenance:
  - "GEMINI.md"
  - "scripts/go.py"
  - "scripts/README.md"
  - "scripts/mcp_tools.yaml"
  - "schemas/mcp-tools.schema.json"
  - "docker/homelab-executor/server/main.py"
  - "docker/homelab-executor/Dockerfile"
  - "docker/homelab-executor/entrypoint.sh"
  - "wiki/patterns/go-launcher-script-pattern.md"
  - "wiki/patterns/script-to-mcp-tool-schema-pattern.md"
  - "wiki/patterns/hermes-external-monitor-pattern.md"
  - "wiki/patterns/mcp-secret-projection-pattern.md"
  - ".agents/skills/hermes-monitor-onboarding/SKILL.md"
---

# Piano 1: Governance Harness Unificato (Pattern, Wiki, Skill, SSoT)

> [!IMPORTANT]
> **Sequenza Vincolante**: questo piano aggiorna **esclusivamente la governance dell'harness** (pattern wiki, skill, `GEMINI.md`, `scripts/README.md`). **Non** modifica codice applicativo, `scripts/mcp_tools.yaml`, `homelab-executor` né wrapper operativi: tutta la migrazione runtime è demandata al **Piano 2** ([[homelab-executor-profiles-and-truenas-migration]]), da eseguire solo dopo il completamento di questo piano.
>
> **Persistenza nel tempo**: poiché i file in `wiki/plans/` vengono archiviati a fine esecuzione (`GEMINI.md` §6), questo piano consolida permanentemente **Attori UML** e **Requisiti / Invarianti Architetturali** nel nuovo pattern attivo `wiki/patterns/script-harness-integration-pattern.md`, così da restare base di partenza consultabile e modificabile anche per progetti futuri.

---

## 1. Contesto e Attori dell'Architettura (stile UML)

L'audit del repository ha evidenziato uno scollamento tra documentazione e runtime:
- [[go-launcher-script-pattern]] dichiara ancora script `.sh` o `.py`, mentre `scripts/go.py` filtra esclusivamente `.sh` eseguibili (`+x`).
- [[script-to-mcp-tool-schema-pattern]] non documenta `http_surface`, l'isolamento `executor-ro`, `cli_mapping` / `ansible_mapping` né il confine rispetto a `./go`.
- `scripts/mcp_tools.yaml` contiene 25 tool (di cui 4 con path inesistenti da hardware dismesso e 20 scartati a runtime) e manca di validazione automatica.
- `homelab-executor` espone ancora un'interfaccia ibrida con `sshd :2222` (utente `executor` UID `1000` con chiavi SSH master e chiave Age SOPS) e `COPY secrets-sops/` nell'immagine GHCR.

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
- **`<<External System>> Server MCP Dedicati della Flotta (opnsense, truenas-master-mcp, kubernetes, talos, arrstack-mcp, tuya, meross, …)`**: container MCP terze parti separati da `homelab-executor`. Non leggono `scripts/mcp_tools.yaml`; restano strumenti interattivi/admin per Mac/Antigravity/LAN, fuori dalla governance RO/Write per-tool e mai collegati a profili autonomi ristretti.

#### Target & Build
- **`<<System>> Sistemi Target del Lab (TrueNAS, OPNsense, pve-fw, pve1, pve2, Talos K8s, …)`**: infrastruttura su cui vengono lette telemetrie (via identità RO dedicate secondo Invariante I5) o applicate azioni operative.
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

---

## 2. Requisiti Congelati (v1.1)

Questi requisiti rappresentano il contratto approvato dall'utente e costituiscono la base verificabile sia per questo piano sia per [[homelab-executor-profiles-and-truenas-migration]]:

1. **R1 — Pianificazione prima dell'azione**: nessuna modifica a codice o governance senza approvazione del piano.
2. **R2 — Due piani sequenziali**:
   - **Piano 1 (questo piano)**: aggiornamento dell'harness (wiki, pattern, skill, `GEMINI.md`, `scripts/README.md`).
   - **Piano 2**: migrazione della piattaforma (`homelab-executor`, CI, `go.py`) e degli sviluppi Hermes/TrueNAS (`scripts/truenas/`).
3. **R3 — Merge pattern wiki + SSoT + persistenza**:
   - fondere [[go-launcher-script-pattern]] e [[script-to-mcp-tool-schema-pattern]] in un unico pattern canonico (`wiki/patterns/script-harness-integration-pattern.md`), deprecando i precedenti con `superseded_by`;
   - aggiungere un puntatore sintetico in `GEMINI.md` e aggiornare `scripts/README.md` e le skill impattate;
   - memorizzare permanentemente **Attori UML** e **Requisiti/Invarianti** nel pattern attivo per futuri progetti.
4. **R4 — Catalogo YAML unificato (`scripts/mcp_tools.yaml`)**:
   - incluso nella governance dell'harness (con bonifica dei path rotti e degli enum obsoleti nel Piano 2);
   - supporta sia tool esposti nei profili container sia tool locali Mac (senza esposizione HTTP) per consentire il test locale su Mac;
   - mantiene lo YAML unificato come trigger della pipeline CI per la generazione di una nuova immagine `homelab-executor`.
5. **R5 — Validazione automatica e filtro ambiente (approccio KISS, senza runner locale extra)**:
   - validazione automatica di `scripts/mcp_tools.yaml` (JSON Schema, esistenza `path`, invarianti di profilo/sicurezza, unit test su `build_tool_command`) in pre-commit e CI;
   - filtro ambiente pulito in `scripts/go.py`.
6. **R6 — Eliminazione interfacce insicure di `homelab-executor`**:
   - dismissione completa di `sshd :2222`, utente `executor` (UID `1000`), chiavi SSH master / `keys.txt` nel container e `COPY secrets-sops/` dal `Dockerfile`;
   - estensione universale del modello di sicurezza TrueNAS (identità dedicate least-privilege proiettate a runtime per profilo).
7. **R7 — Architettura aperta a profili > `ro` (`1 profilo = 1 container`)**:
   - stessa immagine GHCR configurabile via `EXECUTOR_PROFILE` (oggi gira solo `ro`);
   - eventuali profili futuri con poteri maggiori di `ro` girano in container dedicati con Bearer token e volume segreti separati, senza mai allargare i poteri di `ro`.
8. **R8 — Distinzione RO vs Write confinata esclusivamente a `homelab-executor` (KISS & separazione dei ruoli)**:
   - la classificazione per singolo tool (`ro` vs `write`) tramite profili si applica **solo** a `homelab-executor` (`scripts/mcp_tools.yaml`);
   - i Server MCP Dedicati della flotta restano fuori da questa governance e non vengono collegati a profili autonomi ristretti (es. `telegram-ro`).
9. **R9 — Wrapper `./go` su Mac per `scripts/truenas/` con descrizione in menu**:
   - mappare con wrapper `.sh` eseguibili sotto `./go` le procedure di `scripts/truenas/` lanciabili da Mac (`collect_truenas_diag.py`, `provision_diag_ro.py`), escludendo gli script target-only (`truenas-diag-root-probe`, `check-sync-flood.py`);
   - ogni wrapper deve esporre nella UI/menu di `./go` una descrizione chiara del comando (commento in riga 2, secondo la convenzione di `scripts/go.py`).

---

## 3. Contenuto del Nuovo Pattern Canonico (`script-harness-integration-pattern`)

Il nuovo file `wiki/patterns/script-harness-integration-pattern.md` (`id: script-harness-integration`, `type: pattern`, `status: active`, `certified_for_ai: true`) definirà:

1. **Attori UML, Confini e Matrice Decisionale Vincolante (Anti-Ambiguità LLM)**:
   - Sezione 1 sopra, completata da una matrice operativa vincolante a 3 righe:
     | Contesto / Intento | Canale Obbligatorio | Divieto Esplicito |
     | :--- | :--- | :--- |
     | Automazione autonoma, cron o profilo agentico ristretto (es. Hermes `telegram-ro`) | **Solo** `homelab-executor` con profilo dedicato (`EXECUTOR_PROFILE=ro`), identità target least-privilege (I5) e allowlist Bifrost (`allow_by_default: false`) | **MAI** collegare Server MCP Dedicati (`opnsense`, `truenas-master-mcp`, `kubernetes`, `talos`, `arrstack-mcp`, …) |
     | Operazione interattiva / admin guidata dall'operatore su Mac (Antigravity) | Server MCP Dedicati della flotta oppure `./go` (wrapper `.sh` locali Mac) | Non allargare i privilegi di `homelab-executor` profilo `ro` |
     | Nuovo script operativo in `k8s-lab/scripts/` | Wrapper `.sh` eseguibile con descrizione in riga 2 (se lanciabile da Mac via `./go`) + eventuale voce in `scripts/mcp_tools.yaml` (default `profiles: ["mac_local"]`) | Aggiungere `"ro"` in `profiles` **solo** se stateless, `read_only: true` e conforme a I2/I5 |
2. **Requisiti e Invarianti Fondanti** (R1–R9 in forma normativa riutilizzabile).
3. **Standard Launcher Locale (`scripts/go.py`)**:
   - scoperta esclusivamente di `.sh` eseguibili (`chmod +x`);
   - descrizione obbligatoria in riga 2 (`# <descrizione chiara per UI ./go>`); `get_script_description()` salta esplicitamente eventuali direttive `# @...` per prevenire collisioni;
   - CWD independence (`SCRIPT_DIR`/`ROOT_DIR`/`cd "$ROOT_DIR"`);
   - convenzione wrapper per script `.py` / playbook Ansible (`exec python3 "$SCRIPT_DIR/..." "$@"`), con default sicuro **read-only** se lo script richiede flag obbligatori;
   - classificazione runtime (condiviso, Mac-only, target-only escluso da `./go`, sensore `ro` con wrapper HTTPS-first + opzione `--local` di debug);
   - direttiva opzionale `# @requires: darwin|linux` in `scripts/go.py` (dove `darwin` indica sia dipendenze OS macOS sia script operativi riservati alla workstation Mac Studio dell'operatore) + flag non-interattivo `--list` (exit `0`, utile per test/gate; l'indice `./go <N>` resta posizionale).
4. **Standard Catalogo Unificato (`scripts/mcp_tools.yaml`) & Modello Multi-Profilo**:
   - schema `profiles: [...]` (es. `["ro", "mac_local"]`, `["mac_local"]`, futuri `["ops", "mac_local"]`);
   - invarianti bloccanti:
     - `"ro" in profiles` $\implies$ `read_only: true` (fail-closed);
     - nessun tool di self-update (`update_homelab_executor`) in profili container;
     - ogni `path` deve esistere su disco;
     - ogni parametro in `parameters.properties` (salvo `dry_run` default) deve essere mappato in `cli_mapping`/`ansible_mapping`;
     - tool Python in `mcp_tools.yaml` puntano al `.py` diretto (mai al wrapper `.sh` HTTP, per evitare loop).
   - modello runtime **`1 profilo = 1 container`** con stessa immagine GHCR, `EXECUTOR_PROFILE=<profilo>`, contratto profile-agnostic di `/run/profile-secrets/` (`bearer_token`, chiavi SSH profilo, `known_hosts` filtrato, `ssh_config` opzionale), proiezione segreti dedicata ([[mcp-secret-projection-pattern]]), serializzazione via lock sui sensori critici (`truenas_sync_flood_diag`) e zero `sshd` / zero `secrets-sops/` baked;
   - **convenzione di naming**: il profilo `ro` mantiene servizio/container `homelab-executor` e path `/executor` (compatibilità 100% con Bifrost, `telegram-ro`, `dynamic.yaml`, `collect_hermes_obs.py`); eventuali profili futuri usano nomi/router/volumi distinti (es. `homelab-executor-ops`, `/executor-ops`, `/opt/mcp-fleet/secrets/executor-ops`);
   - trigger CI GHCR con job `validate` bloccante su `push` e `pull_request` prima del build/push su `main`.
5. **Checklist per Aggiungere un Nuovo Script / Tool / Profilo**.

---

## 4. Mappa dei File da Creare, Modificare o Rimuovere (Piano 1)

| File | Azione | Scopo |
| :--- | :--- | :--- |
| `wiki/patterns/script-harness-integration-pattern.md` | **Creazione** | Nuovo pattern canonico unificato (Attori UML, Matrice Decisionale, Requisiti/Invarianti, regole `./go`, `mcp_tools.yaml` multi-profilo, `1 profilo = 1 container`, separazione ruoli). |
| `wiki/patterns/go-launcher-script-pattern.md` | **Modifica (Deprecazione)** | Frontmatter conforme a `SCHEMA.md` (`id: go-launcher-script-pattern`, `status: deprecated`, `certified_for_ai: false`, `superseded_by: [[script-harness-integration-pattern]]`) + banner di rinvio. |
| `wiki/patterns/script-to-mcp-tool-schema-pattern.md` | **Modifica (Deprecazione)** | Frontmatter `status: deprecated`, `certified_for_ai: false`, `superseded_by: [[script-harness-integration-pattern]]` + banner di rinvio. |
| `wiki/patterns/hermes-external-monitor-pattern.md` | **Modifica (Parziale, zero drift)** | Aggiornare in I2 il wikilink `[[script-to-mcp-tool-schema-pattern]]` → `[[script-harness-integration-pattern]]` e la nota di separazione Server MCP Dedicati. **La sostituzione letterale di `http_surface: true` → `profiles: ["ro", "mac_local"]` è rinviata al Piano 2** (Fase M4) per evitare incoerenze finché in produzione gira `1.3`. |
| `wiki/patterns/mcp-secret-projection-pattern.md` | **Modifica** | Aggiungere **Archetipo 3: Docker Compose Profile Secret Projection su `mcp-host`** (bind mount `:ro` da `/opt/mcp-fleet/secrets/executor-<profilo>` + staging `tmpfs` per utente non-root, allineato a `entrypoint.sh` + `gosu`). |
| `.agents/skills/hermes-monitor-onboarding/SKILL.md` | **Modifica (Parziale, zero drift)** | Aggiungere nota separazione Server MCP Dedicati e indicazione wrapper `./go` (descrizione riga 2). **La sostituzione di `http_surface: true` → `profiles: ["ro", "mac_local"]` è rinviata al Piano 2** (Fase M4) per coerenza con `schemas/mcp-tools.schema.json` fino al rollout `2.0.0`. |
| `.agents/skills/hermes-monitor-onboarding/references/identity-hierarchy.md` | **Modifica** | Allineare proiezione segreti al modello `1 profilo = 1 container` (`executor-ro`, `/opt/mcp-fleet/secrets/executor-ro/`). |
| `wiki/workflows/Power_Sequence.md` | **Modifica** | Aggiornare wikilink `[[go-launcher-script-pattern]]` → `[[script-harness-integration-pattern]]`. |
| `GEMINI.md` | **Modifica** | Aggiungere 1 sola riga sintetica in §3 che rimanda a `[[script-harness-integration-pattern]]` ed enuncia il divieto di collegare Server MCP Dedicati a profili autonomi ristretti (zero duplicazioni). |
| `scripts/README.md` | **Modifica** | Aggiornare panoramica convenzioni wrapper `.sh` / `./go` / `mcp_tools.yaml` e cartelle (`truenas`, `hermes`, `docker`). |
| `scripts/ananalisi-comandi.md` | **Rimozione** | File obsoleto con typo nel nome e contenuti superati (`pve3-gpu-mode.sh`, `10.10.20.254`), integralmente sostituito da `[[script-harness-integration-pattern]]`. |
| `wiki/wiki_context.md`, `todo.md` & indici `llmwiki` | **Rigenerazione** | Output canonico di `validate_network.py && build_wiki_context.py` + `kb_rebuild_index` per riallineare `wiki/_meta/*.json`. |

> [!NOTE]
> Le entità di stato live (`wiki/entities/MCP_Platform.md`, `wiki/entities/PVE_FW.md`, `wiki/workflows/hermes-truenas-diagnostic-architecture.md`, `rete.json`) e il cambio `http_surface: true` → `profiles` nei file runtime-facing (`hermes-external-monitor-pattern.md` I2, `hermes-monitor-onboarding/SKILL.md`) **NON** vengono anticipati nel Piano 1 per evitare falsi positivi/drift rispetto al runtime `1.3` ancora in produzione; saranno allineati nel **Piano 2** a migrazione verificata.

---

## 5. Fasi Operative e Gate di Test Bloccanti (§12)

### Fase H1 — Creazione Pattern Unificato e Deprecazione dei Vecchi Pattern
1. Creare `wiki/patterns/script-harness-integration-pattern.md` con frontmatter conforme a `wiki/SCHEMA.md` §1 (`id: script-harness-integration`, `type: pattern`, `status: active`, `certified_for_ai: true`), includendo Attori UML, Matrice Decisionale, Requisiti/Invarianti e tutte le regole operative.
2. Aggiornare `wiki/patterns/go-launcher-script-pattern.md` (aggiungendo `id: go-launcher-script-pattern`) e `wiki/patterns/script-to-mcp-tool-schema-pattern.md` impostando `status: deprecated`, `certified_for_ai: false`, `superseded_by: [[script-harness-integration-pattern]]`.

**Gate H1 (Bloccante)**:
```bash
python3 - <<'EOF'
from pathlib import Path
new_p = Path("wiki/patterns/script-harness-integration-pattern.md").read_text()
assert "id: script-harness-integration" in new_p
assert "status: active" in new_p and "certified_for_ai: true" in new_p
for old, old_id in (
    ("wiki/patterns/go-launcher-script-pattern.md", "go-launcher-script-pattern"),
    ("wiki/patterns/script-to-mcp-tool-schema-pattern.md", "script-to-mcp-tool-schema-pattern"),
):
    t = Path(old).read_text()
    assert f"id: {old_id}" in t
    assert "status: deprecated" in t and "certified_for_ai: false" in t
    assert "superseded_by: [[script-harness-integration-pattern]]" in t
print("GATE H1 OK")
EOF
```
*Criterio Pass*: exit code `0` e stampa `GATE H1 OK`.

### Fase H2 — Allineamento Pattern Collegati, Skill, Workflow e Pulizia Legacy
1. Aggiornare `wiki/patterns/hermes-external-monitor-pattern.md` (wikilink `[[script-harness-integration-pattern]]` + nota separazione Server MCP Dedicati, incrementando `revision` e `last_updated`; lasciare `http_surface: true` intatto fino al Piano 2).
2. Aggiornare `wiki/patterns/mcp-secret-projection-pattern.md` aggiungendo **Archetipo 3 (Docker Compose Profile Secret Projection su `mcp-host`)**.
3. Aggiornare `.agents/skills/hermes-monitor-onboarding/SKILL.md` (nota separazione Server MCP Dedicati + convenzione wrapper `./go`, lasciando `http_surface: true` intatto fino al Piano 2) e `.agents/skills/hermes-monitor-onboarding/references/identity-hierarchy.md`.
4. Aggiornare il wikilink in `wiki/workflows/Power_Sequence.md`.
5. Rimuovere il file obsoleto `scripts/ananalisi-comandi.md`.

**Gate H2 (Bloccante)**:
```bash
! grep -rn \
  --exclude="go-launcher-script-pattern.md" \
  --exclude="script-to-mcp-tool-schema-pattern.md" \
  "\[\[go-launcher-script-pattern\]\]\|\[\[script-to-mcp-tool-schema-pattern\]\]" \
  wiki/patterns/ wiki/entities/ wiki/workflows/Power_Sequence.md .agents/ && \
test ! -e scripts/ananalisi-comandi.md && \
echo "GATE H2 OK"
```
*Criterio Pass*: **zero** occorrenze residue dei vecchi pattern nei file attivi target (escluso `wiki/workflows/hermes-truenas-diagnostic-architecture.md` che sarà allineato in Piano 2), `scripts/ananalisi-comandi.md` rimosso, stampa `GATE H2 OK`.

### Fase H3 — Aggiornamento `GEMINI.md` e `scripts/README.md`
1. Inserire in `GEMINI.md` (§3 Golden Rules Infrastrutturali) una sola riga concisa di rimando a `[[script-harness-integration-pattern]]` (incluso il divieto di collegare Server MCP Dedicati a profili autonomi ristretti).
2. Aggiornare `scripts/README.md` con la convenzione wrapper `.sh` + `./go` + riferimento a `scripts/mcp_tools.yaml` e al pattern canonico.

**Gate H3 (Bloccante)**:
```bash
grep -n "script-harness-integration" GEMINI.md && \
grep -n "script-harness-integration" scripts/README.md && \
git diff --stat GEMINI.md
```
*Criterio Pass*: entrambi i file referenziano il pattern canonico e `GEMINI.md` contiene una sola aggiunta sintetica senza duplicazioni normative.

### Fase H4 — Validazione Wiki, Rigenerazione Contesto e Audit Diff
1. Eseguire la suite canonica di validazione e rigenerazione:
   ```bash
   python3 scripts/network/validate_network.py && python3 scripts/wiki/build_wiki_context.py
   ```
2. Verificare che `wiki/wiki_context.md` includa il nuovo pattern attivo ed **escluda** entrambi i pattern deprecati.
3. Riallineare gli indici `wiki/_meta/*.json` di `llmwiki` (`kb_rebuild_index` via MCP `llmwiki`, se disponibile).

**Gate H4 (Bloccante)**:
```bash
python3 scripts/network/validate_network.py && \
python3 scripts/wiki/build_wiki_context.py && \
grep -q "^## script-harness-integration-pattern" wiki/wiki_context.md && \
! grep -q "^## go-launcher-script-pattern" wiki/wiki_context.md && \
! grep -q "^## script-to-mcp-tool-schema-pattern" wiki/wiki_context.md && \
git status --short
```
*Criterio Pass*: exit code `0`, `wiki_context.md` contiene il nuovo pattern ed esclude i due deprecati, nessuna modifica fuori dai file elencati in Sezione 4.

---

## 6. Piano di Rollback

Poiché il Piano 1 modifica esclusivamente file Markdown di documentazione, pattern e skill tracciati su Git:
1. Se il rollback avviene prima del commit:
   ```bash
   git checkout -- GEMINI.md scripts/README.md scripts/ananalisi-comandi.md wiki/ .agents/skills/hermes-monitor-onboarding/ todo.md
   rm -f wiki/patterns/script-harness-integration-pattern.md
   ```
2. Se il rollback avviene dopo il commit:
   ```bash
   git revert <commit-sha-piano-1>
   python3 scripts/network/validate_network.py && python3 scripts/wiki/build_wiki_context.py
   ```
*Impatto runtime del rollback*: **nullo** (nessun servizio o container toccato).

---

## 7. Esito Revisione Red-Team (`consulto-piano`, 2026-12-28)

I 3 punti di attenzione aperti sono stati verificati sul codice reale e consolidati nel piano:
1. **Deprecazione e `build_wiki_context.py`**: verificato in `scripts/wiki/build_wiki_context.py` (`is_plan_done()` + `collect_files()`): `status: deprecated` + `certified_for_ai: false` esclude correttamente entrambi i pattern da `wiki/wiki_context.md`. Aggiunti `id: go-launcher-script-pattern`, verifica negativa in Gate H4 e riallineamento `kb_rebuild_index` per `llmwiki`.
2. **Incoerenza temporanea Piano 1 → Piano 2**: eliminata alla radice rinviando la sostituzione letterale `http_surface: true` → `profiles: ["ro", "mac_local"]` in `hermes-external-monitor-pattern.md` e `hermes-monitor-onboarding/SKILL.md` alla Fase M4 del Piano 2 (quando `2.0.0` sarà live).
3. **Separazione `homelab-executor` vs Server MCP Dedicati**: formalizzata come matrice decisionale vincolante a 3 righe nel nuovo pattern e richiamata nella riga sintetica di `GEMINI.md` §3. Rimosso anche il file obsoleto `scripts/ananalisi-comandi.md` e aggiunto l'Archetipo 3 Docker Compose in `mcp-secret-projection-pattern.md`.

---

## 8. Piano Successivo
- Dipendenza in uscita: [[homelab-executor-profiles-and-truenas-migration]] (**Piano 2** — Migrazione Piattaforma, CI, `go.py` e wrapper `scripts/truenas/`).
