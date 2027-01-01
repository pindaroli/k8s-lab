---
title: "Piano: arrstack-mcp v0.3.0 — Filtri nativi e metadati qBittorrent"
type: plan
status: archived
certified_for_ai: false
created_at: "2026-12-27"
updated_at: "2027-01-01"
tags:
  - "#plan"
  - "#mcp"
  - "#servarr"
  - "#qbittorrent"
  - "#hermes"
  - "#bifrost"
provenance:
  - "../arrstack-mcp/arrstack_mcp/server.py"
  - "../arrstack-mcp/arrstack_mcp/__init__.py"
  - "../arrstack-mcp/tests/test_qbittorrent.py"
  - "../arrstack-mcp/.github/workflows/tests.yml"
  - "../arrstack-mcp/.github/workflows/docker-publish.yml"
  - "docker/mcp/docker-compose.yaml"
  - "wiki/entities/MCP_Platform.md"
  - "wiki/entities/Bifrost.md"
---

# Piano: `arrstack-mcp` v0.3.0 — Filtri nativi e metadati qBittorrent

## 1. Contesto, Obiettivo e Decisioni Architetturali

Durante l'analisi dell'errore su Hermes → Bifrost → Strata → `arrstack-mcp` → qBittorrent (`2026-12-26`), `qbt_list_torrents(filter="category:pirn")` ha restituito tutti i **1008 torrent** (135.2 KB → `persisted-output` e log limit Starlark) perché `qbt_list_torrents` non accetta `category`, non valida `filter` e non espone `category`/`added_on`/`completion_on`. Questo ha innescato il tentativo N+1 su `qbt_torrent_details`, errori Starlark e `max_turns: 90`.

**Baseline live verificata (Red-Team `2026-12-27`, read-only)**:
- **qBittorrent `v5.3.1` (`WebAPI 2.16.2`)**: **1071 torrent** totali (`pirn: 469`, `lidarr: 368`, `radarr: 128`, `video-filebot: 59`, `lidarr-classical: 44`, `books: 2`, `""`: 1); **30 incompleti** (`downloading: 8`, `metaDL: 4`, `queuedDL: 9`, `forcedDL: 6`, `stalledDL: 2`, `forcedMetaDL: 1`), tutti con `completion_on = -1` e `completion_date = -1`.
- **Trappole WebAPI v2 confermate live**:
  - `filter="paused"` è **silenziosamente ignorato** su 5.x (restituisce tutti i 1071 torrent; il filtro corretto è `"stopped"`, che restituisce 1). Anche `filter="category:pirn"` e valori sconosciuti vengono ignorati silenziosamente (1071).
  - `category=""` (stringa vuota inoltrata) restituisce **solo i torrent senza categoria** (1), non tutti (1071). Il filtro `category` è **case-sensitive** (`"pirn"` = 469, `"PIRN"` = 0).
  - `sort` non valido restituisce **HTTP 400** (`'sort' parameter is invalid`).
  - `/torrents/properties` **non include mai `category`** su v5.3.1 (`"category" in props == False` sia su completi sia su incompleti).
- **Dimensioni output vs soglie**:
  - `limit=50` arricchito: **~10.3 KB** (tipici) / **~13.6 KB** (50 nomi più lunghi, max 210 char) → ampiamente sotto `executeToolCode` (20 KB verificati OK) e sotto Hermes `DEFAULT_MAX_BYTES = 50_000`.
  - `limit=0` su tutti i 1071 torrent: **~223.9 KB** (+49.2% rispetto ai ~150.1 KB attuali) e su `pirn` (469) ≈ **~98 KB** → innesca ancora `<persisted-output>` su Hermes.
- **Bifrost `v2.9.2` Code Mode**: `servers/arrstack.pyi` riscrive i default a `= None`, dichiara `-> dict` (il tool ritorna `str`) e tronca la docstring dopo ~40 char della riga 2. Inoltre esegue discovery/refresh ogni **10 minuti** (`Per-user headers verification succeeded for 'arrstack'`).
- **Hermes `v1.0.8` `MEMORY.md`**: caricato come **snapshot frozen** a inizio sessione (`/opt/hermes/tools/memory_tool.py:2-4`); modifiche su disco non richiedono restart ma si applicano solo alle **nuove** sessioni. Drift pre-esistenti rilevati alle righe 3 (`Sonarr`/`Jellyfin`/`Seerr` non abilitati in `ENABLED_SERVICES=radarr,lidarr,prowlarr,qbittorrent,bitmagnet`) e 5 (`~1000 torrent tutti al 100%`, oggi falso con 30 incompleti).

**Già completato fuori da questo piano** (non ripetere):
- `hermes-main`: `auxiliary.title_generation` spostato su `deepseek-flash` via Bifrost (`680 ms` HTTP 200) e sessione `unknown_execution` scartata.
- `bifrost`: `tmpfs /app/logs` alzato da `64m` a `256m` e wiki (`Bifrost.md`, `MCP_Platform.md`) riallineata a `0.2.0` (63 tool).
- `hermes-main`: regole Starlark vs Python aggiunte in `/opt/data/SOUL.md` e nota `litellm` sostituita con Bifrost in `/opt/data/memories/MEMORY.md` (Code Mode mantenuto attivo su `arrstack`, `github`, `truenas` = 121 tool).

**Decisioni concordate per questo piano (aggiornate post-Red-Team)**:
| Ambito | Decisione |
| :--- | :--- |
| `qbt_list_torrents` — parametri | `filter`, `category`, `tag`, `sort`, `reverse`, `limit` (default `limit=50`, `limit=0` per tutti, `limit < 0` o non intero rifiutato con errore esplicito). Slicing `data[:limit]` client-side per conoscere sempre `total` e mostrare la riga di troncamento. |
| `filter` (validazione) | Allowlist esplicita dei filtri qBittorrent v5.x (`all`, `downloading`, `seeding`, `completed`, `stopped`, `active`, `inactive`, `resumed`, `stalled`, `stalled_uploading`, `stalled_downloading`, `errored`). Qualsiasi valore invalido (es. `category:pirn`, typo, o **`paused`** deprecato su 5.x) restituisce errore esplicito con i valori ammessi (indicando di usare `stopped` al posto di `paused` e `category=` per filtrare per categoria). |
| `category` / `tag` | `.strip()` su entrambi; se vuoti (`""` o solo spazi) **non vengono inoltrati** a `/torrents/info` (`category=""` = tutte le categorie). Documentare in docstring che `category` è case-sensitive. |
| `sort` | Validazione preventiva con allowlist/alias noti (`completion_date` → `completion_on`, `addition_date` → `added_on`) per evitare HTTP 400 e mismatch coi nomi di `qbt_torrent_details`; eventuali altri valori invalidi rifiutati con errore chiaro che elenca i campi principali (`added_on`, `completion_on`, `name`, `size`, `progress`, `ratio`, `state`, `category`, `dlspeed`, `upspeed`, `num_seeds`, `num_leechs`). |
| Formato timestamp (`_fmt_ts`) | **RFC3339 / ISO-8601 UTC completo `%Y-%m-%dT%H:%M:%SZ`** (scelta 1: coerente con `_now_iso()` in `server.py:314`, Seerr `createdAt` e Bitmagnet `publishedAt`). `N/A` se `None`, `bool`, non numerico o `<= 0`. In `qbt_list_torrents`, omettere `completed:` quando `completion_on <= 0`. |
| `qbt_torrent_details` | `.strip()` su `torrent_hash`; arricchire con `Category: ...` via `/torrents/info?hashes=<hash>` (di fatto sempre eseguita su v5.3.1 perché `/torrents/properties` non espone `category`, con guard `isinstance(info, list) and info and isinstance(info[0], dict)` e fallback `N/A`), `Added on` e `Completed on` in `%Y-%m-%dT%H:%M:%SZ`. |
| Docstring Code Mode | Prima riga compatta ad alta densità (visibile nello stub troncato `servers/arrstack.pyi`) con sintesi parametri chiave, default `limit=50` (`0`=all), tipo ritorno `str` e timezone UTC (`Z`). |
| Rilascio `arrstack-mcp` | Bump `arrstack_mcp/__init__.py` (`0.2.0` → `0.3.0`), rilascio Git/GHCR in **2 step** (`push main` → attendi `tests.yml` verde → `tag v0.3.0 && push origin v0.3.0` → attendi `docker-publish.yml` verde), poi rollout su `mcp-host` con `docker compose pull` e **`docker restart bifrost`**. |

---

## 2. Mappa dei File da Modificare

- `../arrstack-mcp/arrstack_mcp/__init__.py` — bump `__version__ = "0.3.0"` (`pyproject.toml` usa versione dinamica da qui).
- `../arrstack-mcp/arrstack_mcp/server.py` — helper `_fmt_ts(ts)` (RFC3339 UTC `%Y-%m-%dT%H:%M:%SZ`), costanti allowlist `filter`/`sort`, estensione `qbt_list_torrents` e `qbt_torrent_details`.
- `../arrstack-mcp/tests/test_qbittorrent.py` — nuovi unit test (oggi **zero** test coprono `qbt_list_torrents` e `qbt_torrent_details`).
- `../arrstack-mcp/tests/test_ard.py`, `../arrstack-mcp/tests/test_instructions.py` — verificati (controllano solo i **nomi** dei tool, non firme/docstring; non richiedono modifiche).
- `docker/mcp/docker-compose.yaml` (riga `335`) — bump `ghcr.io/pindaroli/arrstack-mcp:0.2.0` → `:0.3.0`.
- `10.10.20.10:/opt/mcp-fleet/docker-compose.yaml` — copia sincronizzata del compose.
- `wiki/entities/MCP_Platform.md` (riga `127`) — aggiornare tag immagine `arrstack-mcp` a `0.3.0` *(nota drift pre-esistenti fuori scope: colonna endpoint riga 127 riporta `10.10.20.50` invece di `10.10.20.10`; riga 182 cita `git_ref` mentre `federation.json:34` ha `"version_check": "info"`)*.
- `hermes-main:/opt/data/memories/MEMORY.md` — backup `.bak-<ts>` + aggiornamento paragrafo `arrstack:` **e** riallineamento righe 3 (`ENABLED_SERVICES` reale) e 5 (rimuovere claim falso *"tutti al 100%"*).

---

## 3. Fasi Operative e Gate di Verifica Bloccanti

### Fase 1 — Implementazione e test locali in `arrstack-mcp`
1. Aggiornare `__version__` in `../arrstack-mcp/arrstack_mcp/__init__.py` da `"0.2.0"` a `"0.3.0"`.
2. In `../arrstack-mcp/arrstack_mcp/server.py`:
   - Aggiungere helper `_fmt_ts(ts) -> str`:
     - Rifiutare `None`, `bool` (`isinstance(ts, bool)`), tipi non numerici e valori `<= 0` → restituire `"N/A"`.
     - Convertire in `datetime.fromtimestamp(ts, tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")` (gestendo `OverflowError`/`OSError`/`ValueError` → `"N/A"`).
   - Definire allowlist/alias per `qbt_list_torrents`:
     - `_QBT_VALID_FILTERS = ("all", "downloading", "seeding", "completed", "stopped", "active", "inactive", "resumed", "stalled", "stalled_uploading", "stalled_downloading", "errored")`
     - `_QBT_SORT_ALIASES = {"completion_date": "completion_on", "addition_date": "added_on"}`
     - `_QBT_VALID_SORTS` (insieme campi supportati da qBittorrent WebAPI v2, es. `added_on`, `completion_on`, `name`, `size`, `progress`, `ratio`, `state`, `category`, `dlspeed`, `upspeed`, `num_seeds`, `num_leechs`, `eta`, `priority`, `save_path`, `tags`, `downloaded`, `uploaded`, `last_activity`).
   - Estendere `qbt_list_torrents`:
     ```python
     def qbt_list_torrents(
         filter: str = "all",
         category: str = "",
         tag: str = "",
         sort: str = "",
         reverse: bool = False,
         limit: int = 50,
     ) -> str:
     ```
     - **Docstring compatta per Bifrost `.pyi`**: prima riga esplicita con parametri, `limit=50 (0=all)`, `filter="stopped"` (non `paused`), `sort` principali, ritorno `str`, timestamp UTC (`Z`).
     - Validare `limit`: rifiutare `bool`, non-`int` e `limit < 0` con messaggio di errore `❌` esplicito.
     - Validare `filter = filter.strip().lower()`: se non in `_QBT_VALID_FILTERS`, restituire `❌` con l'elenco dei valori ammessi (suggerimento specifico per `"paused"` → `"stopped"` e per prefisso `"category:"` → parametro `category=`).
     - Normalizzare `sort = sort.strip().lower()` applicando `_QBT_SORT_ALIASES`; se valorizzato e non in `_QBT_VALID_SORTS`, restituire `❌` con i valori principali.
     - Normalizzare `cat = category.strip()`, `tg = tag.strip()`. Inoltrare a `/torrents/info` **solo** i query param valorizzati: `filter`, `category` (se `cat`), `tag` (se `tg`), `sort` (se `sort`), `reverse="true"` (se `reverse` e `sort` valorizzato o `reverse=True`). *(Usare sempre `httpx` `params=` per encoding sicuro di spazi/unicode/`/`.)*
     - Se `_qbt(...)` restituisce stringa errore → ritornarla. Se non è `list` → gestire con errore chiaro.
     - Calcolare `total = len(data)` e applicare `data[:limit]` quando `limit > 0` (nota: con `limit=0` avvisare o restituire tutto, come concordato).
     - Includere in ogni riga: `[{category}]` (se valorizzata o `uncategorized`), `added: <RFC3339-Z>` e, **solo se `completion_on > 0`**, `completed: <RFC3339-Z>`.
     - Se `limit > 0 and total > limit`, aggiungere in coda: `… showing {limit} of {total} torrents (pass limit=0 for all; use category/filter/sort to avoid oversized output).`
   - Estendere `qbt_torrent_details`:
     - Eseguire `h = torrent_hash.strip()`; se vuoto restituire `❌ No torrent hash given.`
     - Dopo `props = _qbt("/torrents/properties", params={"hash": h})` (se `str` ritorna subito, coprendo anche 404/auth):
       - Leggere `category = props.get("category")` e, se assente (sempre vero su v5.3.1), interrogare `_qbt("/torrents/info", params={"hashes": h})`.
       - Estrarre `category` solo se `isinstance(info, list) and info and isinstance(info[0], dict)`; fallback `"N/A"`.
     - Esporre `Category: {category}` e formattare `Added on: {_fmt_ts(props.get('addition_date'))}` e `Completed on: {_fmt_ts(props.get('completion_date'))}` (RFC3339 UTC `Z`).
3. Aggiungere unit test in `../arrstack-mcp/tests/test_qbittorrent.py`:
   - Forwarding di `category`, `tag`, `sort`, `reverse` (e assenza di `category`/`tag` dai `params` quando passati come `""` o `"   "`).
   - Validazione `filter`: rifiuto di `"category:pirn"`, `"paused"` (con hint su `"stopped"`), typo generici; accettazione di `"stopped"`.
   - Validazione `sort`: alias `completion_date`→`completion_on` e `addition_date`→`added_on`; rifiuto valore sconosciuto prima della chiamata HTTP.
   - Validazione `limit`: default `50`, `limit=2` con riga di troncamento, `limit=0` senza troncamento, rifiuto `limit=-1` e `limit=True`.
   - Encoding sicuro di `category` con spazi/unicode/`/` (passati via `params=`).
   - `_fmt_ts`: timestamp valido, `0`, `-1`, `None`, stringa non numerica, `bool` (`True`/`False`), overflow.
   - `qbt_list_torrents`: formattazione `category`, `added_on`, omissione `completed:` se `completion_on <= 0`.
   - `qbt_torrent_details`: `torrent_hash` con spazi, torrent incompleto (`completion_date == -1` → `N/A`), `/torrents/properties` senza `category` vs con `category`, seconda chiamata `/torrents/info` che restituisce `[]` o stringa errore/timeout (degrada a `Category: N/A` senza crash).

> **Gate bloccante 1**: `python3 -m unittest discover -s tests -v` in `../arrstack-mcp` (allineato a `.github/workflows/tests.yml`, **non** `pytest` che non è installato) esce con **code 0** e 0 failure.

### Fase 2 — Release Git/GHCR `v0.3.0` (a 2 step per evitare immagini rotte)
1. Commit atomico su `main` in `/Users/olindo/prj/lab/arrstack-mcp` *(stato verificato: `origin/main` è `0` commit dietro / `3` avanti rispetto a `upstream/main`)*.
2. **Step 1**: `git push origin main` e attendere completamento **verde** del workflow `.github/workflows/tests.yml` (matrix Python `3.10–3.13`).
   - *Motivazione*: `docker-publish.yml` non ha `needs:` su `tests.yml`; taggare prima dell'esito CI può pubblicare `:0.3.0` e sovrascrivere `:0.3`, `:0`, `:latest` con un'immagine rotta.
3. **Step 2**: solo a `tests.yml` verde, eseguire `git tag v0.3.0 && git push origin v0.3.0` e attendere completamento workflow `.github/workflows/docker-publish.yml` (nota: pubblica `:0.3.0`, `:0.3`, `:0`, `:latest`; `:edge` è aggiornato dal push su `main`).

> **Gate bloccante 2**:
> - `tests.yml` verde su `main` (Python `3.10–3.13`).
> - `docker-publish.yml` verde su tag `v0.3.0`.
> - `docker pull ghcr.io/pindaroli/arrstack-mcp:0.3.0` riuscito su `mcp-host` (pull pubblico anonimo verificato).

### Fase 3 — Deploy su `mcp-host`, refresh Bifrost, wiki e `MEMORY.md`
1. Aggiornare `arrstack-mcp` in `docker/mcp/docker-compose.yaml` (riga `335`) da `:0.2.0` a `:0.3.0`.
2. Sincronizzare su `10.10.20.10:/opt/mcp-fleet/docker-compose.yaml` e ricreare `arrstack-mcp`:
   `cd /opt/mcp-fleet && docker compose config --quiet && docker compose pull arrstack-mcp && docker compose up -d --no-deps arrstack-mcp`.
3. **Azzerare subito la cache schema MCP di Bifrost** (~1–2s downtime, evita finestra stantia fino a 10 min):
   `docker restart bifrost`.
4. Aggiornare `wiki/entities/MCP_Platform.md` (riga `127`) → `ghcr.io/pindaroli/arrstack-mcp:0.3.0` ed eseguire `python3 scripts/network/validate_network.py && python3 scripts/wiki/build_wiki_context.py`.
5. Fare backup (`cp /opt/data/memories/MEMORY.md /opt/data/memories/MEMORY.md.bak-$(date +%F-%H%M)`) e aggiornare `hermes-main:/opt/data/memories/MEMORY.md`:
   - **Riga 3**: allineare i servizi di `arrstack` a quelli realmente abilitati (`Radarr/Lidarr/Prowlarr/qBittorrent/Bitmagnet`, rimuovendo `Sonarr`/`Jellyfin`/`Seerr`).
   - **Riga 5 (`arrstack:`)**: sostituire *"qBittorrent ha ~1000 torrent tutti al 100%"* con descrizione corretta (qBittorrent ha >1000 torrent di cui decine incompleti; gli stati attivi vanno letti con `filter="downloading"`/`"stopped"`, mai `filter="paused"` che su 5.x è deprecato) e aggiungere la nota:
     > `qbt_list_torrents` accetta `filter`, `category` (`""`=tutte, case-sensitive), `tag`, `sort` (`added_on`, `completion_on`, ecc.), `reverse`, `limit` (default `50`, `0`=tutti, attenzione >50KB su output grandi) ed espone `category` e timestamp RFC3339 UTC (`...Z`): usarli direttamente al posto di cicli su `qbt_torrent_details`.
   - *(Nessun restart necessario per `hermes-main`; la modifica si applica dalle **nuove** sessioni perché `MEMORY.md` è frozen a inizio sessione.)*

> **Gate bloccante 3**:
> - `docker ps --filter name=mcp-arrstack` mostra `healthy` con immagine `:0.3.0`; `docker ps --filter name=bifrost` mostra `healthy`.
> - `readToolFile('servers/arrstack.pyi')` via Bifrost espone la nuova firma di `qbt_list_torrents` (`filter`, `category`, `tag`, `sort`, `reverse`, `limit`).
> - Chiamata reale via Bifrost a `arrstack.qbt_list_torrents(category="pirn", filter="completed", sort="completion_on", reverse=True, limit=10)` restituisce **solo** torrent `pirn` con timestamp `%Y-%m-%dT%H:%M:%SZ`, senza errori.
> - Verifiche edge via Bifrost:
>   - `category="nonexistent_cat_xyz"` → `"No torrents."` (0 risultati).
>   - `filter="category:pirn"` → errore esplicito (non 1071 torrent).
>   - `filter="paused"` → errore esplicito che suggerisce `"stopped"`.
>   - `filter="stopped"` → lista coerente (non l'intera coda).
>   - `qbt_torrent_details` su 1 torrent incompleto → `Category:` valorizzato e `Completed on: N/A` senza crash.
> - `validate_network.py && build_wiki_context.py` escono con **code 0**.
> - *(Per verificare `MEMORY.md` su Hermes, usare una **nuova** sessione, non una sessione aperta pre-modifica.)*

---

## 4. Piano di Rollback

- **`arrstack-mcp`**: riportare `docker/mcp/docker-compose.yaml` a `ghcr.io/pindaroli/arrstack-mcp:0.2.0`, sincronizzare su `10.10.20.10:/opt/mcp-fleet/docker-compose.yaml` ed eseguire `docker compose pull arrstack-mcp && docker compose up -d --no-deps arrstack-mcp` (tag `:0.2.0` resta immutabile su GHCR; presenti localmente anche vecchie immagini pre-fork `1.3.0`/`1.4.0` da non usare).
- **Bifrost cache**: eseguire **`docker restart bifrost`** per azzerare subito lo stub `servers/arrstack.pyi` di `0.3.0` (senza attendere i 10 min di refresh) e verificare via `readToolFile('servers/arrstack.pyi')` il ritorno alla firma `0.2.0` + `healthy`.
- **Release Git/GHCR difettosa**: poiché `v0.3.0` sposta anche `:0.3`, `:0` e `:latest`, in caso di bug bloccante rilasciare una patch correttiva `v0.3.1` (preferito) oppure — solo con conferma esplicita — rimuovere `v0.3.0` su Git/GHCR.
- **Wiki**: `git checkout -- wiki/entities/MCP_Platform.md` + rieseguire `build_wiki_context.py`.
- **`MEMORY.md`**: ripristinare il backup `.bak-<ts>` (nota: eventuali sessioni Hermes già aperte mantengono lo snapshot frozen finché non vengono chiuse/ricreate).
