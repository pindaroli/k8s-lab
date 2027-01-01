---
title: "Allineamento Dichiarativo Permanente qBittorrent (servarr-qbittorrent & qb-fw) via Immagine Init GHCR"
type: plan
status: archived
certified_for_ai: false
completed: true
created_at: 2027-01-01
last_updated: 2027-01-01
tags:
  - "#plan"
  - "#servarr"
  - "#qbittorrent"
  - "#gitops"
  - "#ghcr"
  - "#sops"
  - "#docker"
---

# Piano Operativo: Allineamento Dichiarativo Permanente `servarr-qbittorrent` & `qb-fw` (`qbt-config-bundle`)

## 1. Contesto, Obiettivo e Decisioni Architetturali Concordate

### 1.1 Problema & Scostamenti Rilevati Live (`2027-01-01`)
Dall'ispezione live di `servarr-qbittorrent` (`talos-truenas`, `-n arr`, tier `eco`) e `qb-fw` (`VM 101`, `10.10.20.10`, Docker Compose H24) emergono:
- **Immagini principali identiche**: entrambe eseguono `lscr.io/linuxserver/qbittorrent:5.3.1_v2.1.3-ls495`. (La vecchia `custom-qbittorrent` in `pindaroli-arr-helm` è obsoleta, fermata a `5.2.3_v2.0.13-ls468`).
- **Plugin di ricerca (`nova3/engines/`)**:
  - `servarr-qbittorrent`: **79 plugin `.py` attivi** (`397 KB` totali, **`95 KB`** in `.tar.gz`), più `rutor.json`, `rutor.ico`, `prowlarr.py`, `prowlarr.json`, ma anche residui sporchi (`darklibria.log`, `rutor.log`, `jackett.json.disabled`, `jackett.py.disabled`, `nyaa.py.broken`, `sumotorrent.py.broken`).
  - `qb-fw`: cartella **vuota** (solo `__init__.py`).
  - **`prowlarr.json` rotto su `servarr-qbittorrent`**: punta ancora a `"url": "http://prowlarr:9696"`, che restituisce **`NXDOMAIN`**. Il servizio reale K8s è `http://servarr-prowlarr.arr.svc.cluster.local:9696`; da `VM 101` (`qb-fw`) l'endpoint H24 `https://prowlarr-internal.pindaroli.org` risponde `HTTP 200`.
- **Configurazione (`qBittorrent.conf` & `web_clientdata.json`)**:
  - Le 10 categorie e `rss/feeds.json` (vuoto) sono già allineati.
  - Mancano su `qb-fw`: limiti banda/coda, `MergeTrackersEnabled`, `SubcategoriesEnabled`, `IgnoreSlowTorrentsForQueueing`, `ShareLimitAction`, `AddTorrentStopped`, `UseCategoryPathsInManualMode`, `DisableAutoTMMTriggers\*`, `Core\AutoDeleteAddedTorrentFile`, `Application\FileLogger\*`, `General\Locale`, `General\StatusbarExternalIPDisplayed`, `SearchEngines\disabledEngines`, `MailNotification\*`, `web_clientdata.json`.
  - Su `servarr-qbittorrent` sono presenti: **tag residui di test** (`e2e-a`, `e2e-b`, `e2e-c`, `e2e-e`, `e2e-test-a`; su `qb-fw` anche `e2e-d`), **chiavi duplicate `WebUI\*`** scritte sia sotto `[Preferences]` (dal vecchio `sed` di `qbt-config-security`) sia sotto `[WebUI]`, e **`MailNotification\password` in chiaro** dentro `qBittorrent.conf` (valore già censito cifrato in `secrets-sops/smtp-creds.enc.yaml` e già presente in K8s come `secret/smtp-creds`).

### 1.2 Decisioni Architetturali Concordate
- **Perimetro**: allineamento permanente dei plugin di ricerca, preferenze `qBittorrent.conf`, `web_clientdata.json`, 10 categorie e puntamento Prowlarr H24 tra `servarr-qbittorrent` e `qb-fw`. I download client della suite `*arr` restano **invariati** (puntano esclusivamente a `servarr-qbittorrent`).
- **Modello Git-first dichiarativo con init idempotente a boot**: nessun edit a caldo soggetto a sovrascrittura allo spegnimento di qBittorrent, nessuna distribuzione di chiavi private `age` su `VM 101` o sul cluster.
- **Immagine principale upstream invariata**: entrambe le istanze continuano a usare `lscr.io/linuxserver/qbittorrent:5.3.1_v2.1.3-ls495`.
- **Unico artefatto init immutabile GHCR**: `ghcr.io/pindaroli/qbt-config-bundle:<semver>` (basata su `python:3.12-alpine`, build via GitHub Actions sul modello degli altri 11 workflow GHCR in `k8s-lab/.github/workflows/`), parametrizzata da **`QBT_PROFILE=qb|qb-fw`**.
  - *Canary & Rollback*: è possibile promuovere una nuova versione SemVer prima solo su `qb-fw` (`docker-compose.yaml`) e poi su `servarr-qbittorrent` (`arr-values.yaml`), oppure effettuare rollback istantaneo riabbassando il tag.
- **Policy Plugin & Verifica Idempotente (Strategia A — Dichiarativo Stretto, Hash Always / Zero Write if Clean)**: i **79 plugin `.py` puliti** (+ `rutor.json`, `rutor.ico`, `prowlarr.py`; esclusi `.broken`, `.disabled`, `.log`, `__pycache__`) sono la SSoT unica in Git. A ogni boot `qbt_init.py` verifica sempre gli hash SHA-256 (~0,3–0,5 s su 397 KB) e le chiavi gestite di `qBittorrent.conf` / `categories.json` / `web_clientdata.json`, ma esegue **zero scritture e zero `chown`** sui file già allineati (auto-riparando anche eventuale drift manuale senza usura/I/O inutile su NFS o NVMe). Rimuove eventuali residui e **qualsiasi plugin extra non elencato nel bundle**, preservando `__init__.py`, `__pycache__` e il file generato `prowlarr.json`.
- **Trigger Espliciti (nessun ArgoCD/Flux/Watchtower)**:
  - **`git push` su `main`**: GitHub Actions esegue *solo* unit test + audit anti-segreti/anti-PII + build & push su GHCR (`ghcr.io/pindaroli/qbt-config-bundle:<VERSION>`), **senza toccare** `qb-fw` né `servarr-qbittorrent`.
  - **Rollout `qb-fw` (`VM 101`)**: scatta **solo** su esecuzione esplicita (via `rollout_qbt_bundle.sh` o manuale in `/opt/qb-fw/`) con sequenza sicura **`docker compose stop qb-fw && docker compose up -d --force-recreate qb-fw-init qb-fw`** (fermare `qb-fw` *prima* di eseguire `qb-fw-init` è obbligatorio per impedire che `qbittorrent-nox` sovrascriva `qBittorrent.conf` allo shutdown), più check automatico a ogni ricreazione futura dello stack Compose.
  - **Rollout `servarr-qbittorrent` (K8s `-n arr`)**: scatta **solo** su esecuzione esplicita di `helm upgrade servarr ... -n arr` (dopo bump tag in `arr-values.yaml`; `servarr-qbittorrent` usa già `strategy: Recreate`, garantendo lo stop del vecchio pod prima dell'`initContainer`), più check automatico a ogni riavvio/rischedulazione futura del pod (es. ciclo `OFF → ECO/FULL`).
- **Limiti banda/coda 1:1, Disk I/O & SMTP da SOPS su entrambe le istanze**:
  - `[BitTorrent]`: `Session\GlobalDLSpeedLimit=15360`, `Session\GlobalUPSpeedLimit=300`, `Session\MaxActiveDownloads=8`, `Session\MaxActiveTorrents=23`, `Session\MaxActiveUploads=15`, `Session\MaxUploadsPerTorrent=8`, `Session\BTProtocol=Both`, `Session\DiskIOType=Posix`, `Session\DiskIOReadMode=DisableOSCache`, `Session\DiskIOWriteMode=DisableOSCache`, `Session\MaxActiveCheckingTorrents=1`, `MergeTrackersEnabled=true`.
  - `[Preferences]` `MailNotification\*`: attivo su entrambe con `SMTP_HOST`, `SMTP_PORT`, `SMTP_USER`, `SMTP_PASS`, `SMTP_FROM` iniettati da SOPS (zero password e **zero email/PII** hardcoded in `common.json` nell'immagine GHCR pubblica: `MailNotification\email` e `MailNotification\sender` sono derivati da `SMTP_USER` / `SMTP_FROM`; `MailNotification\SMTPEncryptionType` è derivato coerentemente da `SMTP_PORT`: `465 → SMTPS`, `587 → STARTTLS`, `25 → None`, senza scrivere una chiave inesistente `MailNotification\smtp_port`).
  - **Schema Qt INI reale (`MigrationVersion=12`)**: `common.json` e `profiles/*.json` usano la mappa gerarchica `{ "[Section]": { "ExactKey": "value" } }` con i nomi chiave reali di qBittorrent `5.3.1` (es. chiavi **senza prefisso** `WebUI\` sotto `[WebUI]`, senza `Network\` sotto `[Network]`, senza `Application\` sotto `[Application]`, senza `Core\` sotto `[Core]`, senza `SearchEngines\` sotto `[SearchEngines]`).
- **Override espliciti per istanza**:
  - **`qb` (`servarr-qbittorrent`, tier `eco` su `talos-truenas`)**:
    - `[Application]`: `MemoryWorkingSetLimit=8192`
    - `[BitTorrent]`: `Session\Port=30661`, `Session\Tags` = set-subtraction dei soli tag `e2e-*` (preserva eventuali tag utente futuri)
    - `[WebUI]`: `AuthSubnetWhitelistEnabled=true`, `AuthSubnetWhitelist=10.0.0.0/8, 172.16.0.0/12, 192.168.0.0/16, 127.0.0.0/8`, `CSRFProtection=false`, `HostHeaderValidation=false`, `UseUPnP=false` (porta `8080` gestita da env `WEBUI_PORT=8080`; purge delle chiavi `WebUI\*` stale sotto `[Preferences]`)
    - `[AutoRun]`: `enabled=true`, `OnTorrentAdded\Enabled=true`, `program=/scripts/trigger-job.sh \"%F\" \"%L\"`
    - `prowlarr.json` → `http://servarr-prowlarr.arr.svc.cluster.local:9696` (K8s DNS intra-cluster)
  - **`qb-fw` (`VM 101`, `10.10.20.10`, tier `h24` Docker Compose)**:
    - `[Application]`: `MemoryWorkingSetLimit=384`
    - `[BitTorrent]`: `Session\Port=30662`, `Session\Tags` = set-subtraction dei soli tag `e2e-*` (preserva `drain-failed` ed eventuali tag utente futuri)
    - `[WebUI]`: `Port=8085`, `AuthSubnetWhitelistEnabled=false`, `CSRFProtection=false`, `HostHeaderValidation=false`, `UseUPnP=false`
    - `[Network]`: `PortForwardingEnabled=false`
    - `[AutoRun]`: `enabled=false`, `program=`
    - `prowlarr.json` → `https://prowlarr-internal.pindaroli.org` (H24 esterno al cluster; TLS CA già verificato `HTTP 200` dentro `qb-fw`)
- **Monitoring & Alerting Mode-Aware**: **nessun** nuovo workload K8s (`Deployment`/`StatefulSet`/`DaemonSet`/`CNPG`/`CronJob`) né `VMRule`. Viene sostituito il solo `initContainer` esistente del Deployment `servarr-qbittorrent` (`tier: eco`) e aggiunto un container one-shot `qb-fw-init` (`restart: "no"`) nello stack Docker Compose di `VM 101` (`h24`).

### 1.3 Vincoli / Rischi Pre-Flight Rilevati (Consolidati post Red-Team Review)
- **Visibilità GHCR & Supply Chain**: `servarr-qbittorrent` non ha `imagePullSecrets` e `VM 101` non ha `~/.docker/config.json` con login `ghcr.io` (come gli altri container `ghcr.io/pindaroli/*` su `VM 101`). Il package `ghcr.io/pindaroli/qbt-config-bundle` sarà **Public** su GitHub Packages con **gate CI bloccante anti-segreti/anti-PII** prima del push (zero `.env`, zero `prowlarr.json`, zero `Password_PBKDF2`, zero email/PII in `common.json`). I secret GitHub Actions `TELEGRAM_BOT_TOKEN` / `TELEGRAM_CHAT_ID` risultano attualmente assenti sul repo (0 secret configurati): lo step di notifica Telegram resta opzionale/non bloccante.
- **Race condition Docker Compose su `qb-fw`**: in Compose un semplice `docker compose up -d` dopo il bump del solo `qb-fw-init` eseguirebbe `qb-fw-init` mentre `qb-fw` è ancora in esecuzione, rischiando sovrascrittura allo shutdown di `qbittorrent-nox`. Mitigazione vincolante: fermare sempre `qb-fw` prima di lanciare `qb-fw-init` (`docker compose stop qb-fw && docker compose up -d --force-recreate qb-fw-init qb-fw`). Su K8s il rischio non sussiste perché `servarr-qbittorrent` usa `strategy: Recreate`.
- **Chiavi duplicate `[Preferences]` vs `[WebUI]` & Quirk Qt INI**: `qbt_init.py` usa un parser/writer **line-preserving non distruttivo** (no `configparser`) che preserva intatte righe non gestite come `%23Session\Interface=tun0`, `Cookies=@Invalid()`, `AutoDownloader\SmartEpisodeFilter` (`\\`, `\"`), `program=/scripts/trigger-job.sh \"%F\" \"%L\"`, `Password_PBKDF2`, `Session\SSL\Port` e `MigrationVersion=12`. Scrive le chiavi WebUI **senza prefisso** `WebUI\` sotto `[WebUI]` e rimuove le copie stale `WebUI\*` sotto `[Preferences]`.
- **Permessi, Atomicità NFS (`maproot_user=root`) & Protezione Segreti su Disco**: `qbt_init.py` crea sempre il file temporaneo nella **stessa directory** del target (`target.parent / f".{target.name}.tmp.{os.getpid()}"`, evitando `EXDEV` cross-device tra `/tmp` e NFS/bind-mount), applica `chmod 0600` su `qBittorrent.conf` e `prowlarr.json`, esegue `chown 1000:1000` solo se `uid/gid != 1000` (Strategia A zero-write) e oscura nei log ogni valore di chiave sensibile (`password`, `api_key`, `PBKDF2`).
- **Watchpoint RAM/Swap/IOPS su `VM 101` (`qb-fw`)**: mantenendo i limiti 1:1 (`8 DL / 23 active / 15 UL`) su `VM 101` (`mem_limit: 1024m`, `MemoryWorkingSetLimit=384`, `zfs-sata` condiviso con `VictoriaLogs`, ~`656 MiB` swap già in uso), monitorare RSS di `qb-fw` e I/O `zfs-sata` durante download intensivi in modalità `OFF` (eventuale override in `profiles/qb-fw.json` applicabile successivamente senza cambi architetturali).
- **Nota `servarr-qbittorrent` `MailNotification\password`**: in `qBittorrent.conf` esiste già una password SMTP in chiaro; il piano la allinea al valore in `secrets-sops/smtp-creds.enc.yaml` iniettato a runtime (verificando prima se i due valori coincidono tramite hash senza stampare il valore).

---

## 2. Mappa dei File da Creare o Modificare

### File Nuovi
- `docker/qbt-config-bundle/Dockerfile` — immagine init `python:3.12-alpine` (`PYTHONDONTWRITEBYTECODE=1`, copia script/config/engines, `ENTRYPOINT ["python3", "/bundle/qbt_init.py"]`).
- `docker/qbt-config-bundle/VERSION` — versione SemVer iniziale (`1.0.0`).
- `docker/qbt-config-bundle/qbt_init.py` — logica idempotente **100% stdlib Python** (zero dipendenze esterne in Alpine), parser/writer Qt INI line-preserving non distruttivo, temp file same-directory + `os.replace`, `chmod 0600` su `qBittorrent.conf`/`prowlarr.json`, redaction log.
- `docker/qbt-config-bundle/common.json` — preferenze comuni (schema gerarchico `[Section] -> ExactKey`), limiti 1:1, DiskIO (`DisableOSCache`, `Posix`, `MaxActiveCheckingTorrents=1`), 10 categorie, lista prefissi tag deprecati da sottrarre (`e2e-*`), parametri SMTP non sensibili (zero PII/email hardcoded).
- `docker/qbt-config-bundle/profiles/qb.json` — override `servarr-qbittorrent`.
- `docker/qbt-config-bundle/profiles/qb-fw.json` — override `qb-fw`.
- `docker/qbt-config-bundle/web_clientdata.json` — preferenze UI condivise.
- `docker/qbt-config-bundle/engines/` — snapshot pulito dei 79 plugin `.py` + `rutor.json` + `rutor.ico` + `prowlarr.py`.
- `docker/qbt-config-bundle/tests/test_qbt_init.py` — unit test eseguiti in CI (idempotenza doppia run + `mtime` invariato, preservazione `Password_PBKDF2`/`SSL\Port`/`MigrationVersion`/`%23Session\Interface`/`Cookies=@Invalid()`/`SmartEpisodeFilter`/`drain-failed`/tag utente, set-subtraction `e2e-*`, purge `WebUI\*` da `[Preferences]` + scrittura unprefixed in `[WebUI]`, derivazione `SMTPEncryptionType` da `SMTP_PORT`, escape `[AutoRun]`, sync stretto `engines/`, `chmod 0600`, assenza segreti nei log).
- `.github/workflows/docker-qbt-config-bundle.yml` — workflow CI: unit test → **audit bloccante anti-segreti/anti-PII** su `docker/qbt-config-bundle/` → build & push `ghcr.io/pindaroli/qbt-config-bundle:<VERSION>`, `latest`, `sha-*` (trigger su `docker/qbt-config-bundle/**` + `workflow_dispatch`) → **step finale opzionale/non bloccante di notifica Telegram** (`if: success()`, usa `secrets.TELEGRAM_BOT_TOKEN` e `secrets.TELEGRAM_CHAT_ID` se configurati, altrimenti skippa con notice).
- `scripts/servarr/rollout_qbt_bundle.sh` — wrapper harness Mac-only (`# @requires: darwin`, guardia anti-container `/.dockerenv`, CWD-independent, `[[script-harness-integration-pattern]]`) per update guidati dell'immagine `qbt-config-bundle`:
  - **Default senza argomenti = read-only (`--status`)** (confronta `VERSION`, GHCR, `qb-fw` e `servarr-qbittorrent`, evidenziando eventuale split-state/drift);
  - pre-check esistenza tag su GHCR via OCI v2 anonimo (`ghcr.io/token` + `HEAD manifests/<tag>`, senza dipendere dal daemon Docker locale);
  - aggiorna automaticamente il tag in `docker/qb-fw/docker-compose.yaml` e `servarr/arr-values.yaml` (verificando working tree pulito prima del bump e lasciando il `git diff` pronto da committare);
  - modalità **`--mode canary`** (`qb-fw` con `docker compose stop qb-fw && docker compose up -d --force-recreate qb-fw-init qb-fw` → Gate automatico → conferma → `servarr-qbittorrent` se il lab non è in `OFF`, altrimenti segnala stato split e comando di ripresa `--target qb`), rollout singoli (`--target qb-fw`, `--target qb`) e `--sync-env` (proiezione idempotente `/opt/qb-fw/init.env` `chmod 600` via `sops -d` in memoria → `ssh` stdin, senza file in chiaro sul Mac né duplicazione SOPS).

### File / Sistemi Esistenti da Modificare
- **`scripts/mcp_tools.yaml`**: registrazione di `scripts/servarr/rollout_qbt_bundle.sh` in `tools:` (profilo `mac_local`) e in `go_menus:` (voci mutanti `--mode canary`, `--target qb-fw`, `--target qb`, `--sync-env` tutte protette da `confirm_before_run`; voce read-only `--status` senza conferma).
- **`servarr/arr-values.yaml`**: sostituzione dell'`initContainer` `qbt-config-security` (`busybox:latest`) con `qbt-config-bundle` (`ghcr.io/pindaroli/qbt-config-bundle:1.0.0`, `QBT_PROFILE=qb`, env da `secret/servarr-api-keys` e `secret/smtp-creds`, mount `config:/config`); rimozione del blocco morto `qbittorrentConf` (non renderizzato dal chart, ora gestito da `common.json`) e delle env inutilizzate `WEBUI_BYPASS_AUTH_SUBNET_WHITELIST_ENABLED` / `WEBUI_AUTH_SUBNET_WHITELIST`.
  - *Nota chart Helm*: `pindaroli-arr-helm/charts/servarr/templates/qbittorrent/deployment.yaml` renderizza già `initContainers` verbatim via `toYaml`, quindi **non** è prevista modifica al chart `servarr` né bump SemVer del chart (da verificare via `helm template`).
- **`docker/qb-fw/docker-compose.yaml`**: aggiunta servizio one-shot `qb-fw-init` (`ghcr.io/pindaroli/qbt-config-bundle:1.0.0`, `QBT_PROFILE=qb-fw`, `restart: "no"`, volume `/opt/qb-fw/config:/config`, `env_file: /opt/qb-fw/init.env`) e `depends_on: { qb-fw-init: { condition: service_completed_successfully } }` su `qb-fw`.
- **`VM 101` (`10.10.20.10`)**: creazione `/opt/qb-fw/init.env` (`chmod 600`, **non committato in chiaro**) proiettato direttamente via `--sync-env` dai due file SOPS esistenti `secrets-sops/servarr-api-keys.enc.yaml` (`PROWLARR_API_KEY`) + `secrets-sops/smtp-creds.enc.yaml` (`SMTP_HOST`, `SMTP_PORT`, `SMTP_USER`, `SMTP_PASS`, `SMTP_FROM`) — evitando duplicazioni in `secrets-sops/qb-fw-drain.enc.yaml`.
- **`wiki/entities/Servarr.md`** e **`wiki/patterns/script-harness-integration-pattern.md`**: consolidamento architettura `qbt-config-bundle`, fix `prowlarr.json`, limiti 1:1, DiskIO `DisableOSCache`, SMTP da SOPS e aggiunta di `scripts/servarr/rollout_qbt_bundle.sh` in `in_use_by`.

### Fuori Scope (Follow-Up Opzionali)
- Eventuale archiviazione/rimozione di `servarr/hacking-search-for-qbittorrent/` e della vecchia `custom-qbittorrent` in `pindaroli-arr-helm` (solo dopo stabilizzazione e conferma esplicita utente).
- Eventuale check periodico `--check` di drift / alert GHCR.

---

## 3. Fasi Operative con Gate di Test Bloccanti

> [!IMPORTANT]
> Non avanzare alla fase successiva se il Gate precedente fallisce.

### Fase 1 — Export Pulito Plugin & Creazione Bundle + Unit Test
1. Esportare da `servarr-qbittorrent:/config/qBittorrent/nova3/engines/` i 79 `.py` (escluso `__init__.py`) + `rutor.json` + `rutor.ico` in `docker/qbt-config-bundle/engines/` (escludendo `__pycache__`, `*.broken`, `*.disabled`, `*.log`, `prowlarr.json`).
2. Scrivere `qbt_init.py` (stdlib Python, parser/writer Qt INI non distruttivo), `common.json`, `profiles/{qb,qb-fw}.json`, `web_clientdata.json`, `Dockerfile`, `VERSION=1.0.0`.
3. Audit statico anti-segreti su `docker/qbt-config-bundle/` (nessuna API key, password SMTP o hash presente nei file).
4. Scrivere ed eseguire localmente `docker/qbt-config-bundle/tests/test_qbt_init.py` usando fixture copiate/sanitizzate dai veri `qBittorrent.conf` di `qb` e `qb-fw`.
- **Gate 1 (Bloccante)**:
  - Conteggio esatto file in `docker/qbt-config-bundle/engines/` = 79 `.py` + `rutor.json` + `rutor.ico` (zero `.broken`, `.disabled`, `.log`, `prowlarr.json`).
  - Audit statico anti-segreti/anti-PII su `docker/qbt-config-bundle/`: zero file `prowlarr.json`/`*.env`/`*.enc.yaml`, zero `Password_PBKDF2`, zero indirizzi email personali in `common.json`/`profiles/*.json`, zero `api_key` con valori reali (escluso placeholder `YOUR_API_KEY_HERE` in `prowlarr.py`).
  - `python3 -m unittest discover -s docker/qbt-config-bundle/tests -v` → **100% PASS** (inclusi test su `%23Session\Interface`, `Cookies=@Invalid()`, `SmartEpisodeFilter`, purge `WebUI\*` da `[Preferences]` + chiavi unprefixed in `[WebUI]`, derivazione `SMTPEncryptionType` da `SMTP_PORT`, set-subtraction `e2e-*`, `chmod 0600` e idempotenza doppia run con `mtime` invariato).

### Fase 2 — Workflow CI GitHub Actions & Pubblicazione `ghcr.io/pindaroli/qbt-config-bundle:1.0.0`
1. Creare `.github/workflows/docker-qbt-config-bundle.yml` (esegue unit test + **step bloccante anti-segreti/anti-PII** + `docker/build-push-action` su `ghcr.io/pindaroli/qbt-config-bundle` + notifica Telegram post-build non bloccante con tag pubblicato e promemoria `./go` → `rollout_qbt_bundle`).
2. Valutare configurazione dei secret GitHub Actions `TELEGRAM_BOT_TOKEN` e `TELEGRAM_CHAT_ID` sul repository (attualmente assenti; lo step skippa con notice se non impostati).
3. Commit & push su `main` dei soli file `docker/qbt-config-bundle/` e `.github/workflows/docker-qbt-config-bundle.yml`.
4. Impostare visibilità **Public** sul package `ghcr.io/pindaroli/qbt-config-bundle` (coerente con gli altri package `ghcr.io/pindaroli/*`).
- **Gate 2 (Bloccante)**:
  - Workflow GitHub Actions verde al 100% (unit test + audit anti-segreti/anti-PII + build + push `1.0.0`).
  - Se i secret Telegram sono presenti, verifica ricezione notifica con tag `1.0.0`.
  - Pull senza errore sia su `VM 101` (`docker pull ghcr.io/pindaroli/qbt-config-bundle:1.0.0`) sia via OCI v2 anonimo (`HEAD manifests/1.0.0` HTTP 200).

### Fase 3 — Backup Config Live & Rollout Canary su `qb-fw` (`VM 101`)
1. Backup di sicurezza off-place di `/opt/qb-fw/config/qBittorrent/` su `VM 101` (`tar -czf /tmp/qb-fw-conf-pre-bundle.tar.gz ...`, da rimuovere a fine Gate 5).
2. Proiezione `/opt/qb-fw/init.env` (`chmod 600`) in memoria via `sops -d` (`secrets-sops/servarr-api-keys.enc.yaml` + `secrets-sops/smtp-creds.enc.yaml`) → `ssh` stdin su `VM 101` (zero segreti stampati a schermo o salvati in chiaro su Mac).
3. Aggiornamento `docker/qb-fw/docker-compose.yaml` (servizio `qb-fw-init` + `depends_on: service_completed_successfully`), sync su `/opt/qb-fw/` ed esecuzione della sequenza sicura **`docker compose stop qb-fw && docker compose up -d --force-recreate qb-fw-init qb-fw`**.
- **Gate 3 (Bloccante — Canary `qb-fw`)**:
  - `docker compose ps` mostra `qb-fw-init` `Exited (0)` e `qb-fw` `Up (healthy)`.
  - Log `docker logs qb-fw-init` privi di segreti/password/API key in chiaro e con riepilogo pulito; permessi `0600` su `qBittorrent.conf` e `prowlarr.json`.
  - Verifica non autenticata verso `http://127.0.0.1:8085/api/v2/app/preferences` → **`403 Forbidden`** (hardening `[WebUI] AuthSubnetWhitelistEnabled=false` preservato!).
  - Verifica autenticata (`QBT_SID_8085`): `v5.3.1`, `dl_limit=15360*1024`, `up_limit=300*1024`, `max_active_downloads=8`, `max_active_torrents=23`, `max_active_uploads=15`, `mail_notification_enabled=true`, `listen_port=30662`, `autorun_enabled=false`, 10 categorie intatte, tag `drain-failed` preservato, tag `e2e-*` rimossi, zero chiavi `WebUI\*` sotto `[Preferences]`.
  - Verifica `nova3/engines/`: 79 `.py` + `rutor.json` + `rutor.ico` + `prowlarr.json` (`https://prowlarr-internal.pindaroli.org`), **zero** `.broken`/`.disabled`/`.log`.
  - Test reale di ricerca tramite `prowlarr.py` dentro `qb-fw`: `PYTHONPATH=/config/qBittorrent/nova3 python3 /config/qBittorrent/nova3/engines/prowlarr.py` con output non vuoto e zero `connection error`.
  - Verifica idempotenza: `docker compose up -d --force-recreate qb-fw-init` → `changed=0` nei log e `mtime` di `qBittorrent.conf` invariato.

### Fase 4 — Backup Config Live & Rollout su `servarr-qbittorrent` (`talos-truenas`, `-n arr`)
1. Annotare `helm history servarr -n arr` (per rollback rapido) e creare backup di sicurezza di `/config/qBittorrent/` (`qBittorrent.conf`, `categories.json`, `web_clientdata.json`, elenco `nova3/engines/`).
2. Verifica preventiva che `smtp-pass` in `secret/smtp-creds` coincida con il SMTP configurato in `servarr-qbittorrent` (confronto hash/lunghezza senza stampare valore).
3. Aggiornamento `servarr/arr-values.yaml`: sostituzione `qbt-config-security` con `qbt-config-bundle:1.0.0` (`QBT_PROFILE=qb`, `PROWLARR_API_KEY` da `servarr-api-keys`, `SMTP_*` da `smtp-creds`) e rimozione del blocco morto `qbittorrentConf` + env inutilizzate `WEBUI_BYPASS_AUTH_SUBNET_WHITELIST_*`.
4. Dry-run `helm template servarr ../pindaroli-arr-helm/charts/servarr -f servarr/arr-values.yaml -n arr` + verifica assenza errori/chiavi mancanti, poi `helm upgrade servarr ../pindaroli-arr-helm/charts/servarr -f servarr/arr-values.yaml -n arr`.
- **Gate 4 (Bloccante — `servarr-qbittorrent`)**:
  - Pod `servarr-qbittorrent` `Running` e `Ready`, initContainer `qbt-config-bundle` `Completed` (exit `0`), zero segreti nei log init, permessi `0600` su `qBittorrent.conf` e `prowlarr.json`.
  - `nova3/engines/` pulito: 79 `.py` + `rutor.json` + `rutor.ico` + `prowlarr.json` (`http://servarr-prowlarr.arr.svc.cluster.local:9696`), **zero** `.broken`/`.disabled`/`.log`.
  - Test reale di ricerca tramite `prowlarr.py` dentro `servarr-qbittorrent`: `PYTHONPATH=/config/qBittorrent/nova3 python3 /config/qBittorrent/nova3/engines/prowlarr.py` (risultati reali da Prowlarr H24, non `NXDOMAIN`).
  - Test compatibilità **`arrstack-mcp`** (`qbt_transfer_info`, `qbt_list_categories`) e **`qb_fw_drain.py`** (fast-exit o check login `QBT_SID_8080`).
  - Verifica preferenze live: `[WebUI]` chiavi unprefixed (`AuthSubnetWhitelistEnabled=true`, `CSRFProtection=false`, `HostHeaderValidation=false`), zero `WebUI\*` sotto `[Preferences]`, `[AutoRun]` attivo (`/scripts/trigger-job.sh`), `Session\Port=30661`, `MemoryWorkingSetLimit=8192`, `Session\DiskIOReadMode=DisableOSCache`, `Session\DiskIOWriteMode=DisableOSCache`, limiti 1:1, 10 categorie, tag `e2e-*` rimossi, `qbittorrent-exporter` sidecar attivo (`:8090/metrics`).
  - Verifica **diff strutturale `qb` vs `qb-fw`**: **0 differenze** su plugin, `categories.json`, `web_clientdata.json`, e su tutte le chiavi di `common.json` (solo gli override dichiarati divergono).

### Fase 5 — Harness `./go`, Verifica Idempotenza, Monitoring Mode-Aware & Consolidamento Wiki
1. Creare `scripts/servarr/rollout_qbt_bundle.sh` (`chmod +x`, `# @requires: darwin`, default `--status`, bump automatico tag + pre-check GHCR OCI v2 + `--mode canary` + `--sync-env` + gestione split-state/modalità `OFF`) e registrarlo in `scripts/mcp_tools.yaml` (`tools:` + `go_menus:` con `confirm_before_run` su tutte le azioni mutanti).
2. Aggiornare `wiki/entities/Servarr.md` e `in_use_by` in `wiki/patterns/script-harness-integration-pattern.md`.
3. Eseguire `python3 scripts/mcp/validate_mcp_tools.py`, `./go --list`, `python3 scripts/monitoring/sync_alertmanager_silences.py --mode full --dry-run` e `python3 scripts/wiki/build_wiki_context.py`.
4. Rimuovere i tarball temporanei di backup dopo verifica stabile di entrambi gli ambienti.
5. Archiviare questo piano (`status: archived`, `certified_for_ai: false`, `completed: true`).
- **Gate 5 (Bloccante)**:
  - `python3 scripts/mcp/validate_mcp_tools.py` exit `0` e `./go --list` elenca `rollout_qbt_bundle.sh`; invocazione senza argomenti esegue `--status` (read-only) uscendo con `0` e mostrando tag allineati tra `VERSION`, GHCR, `qb-fw` e `servarr-qbittorrent`.
  - `sync_alertmanager_silences.py --mode full --dry-run` exit `0` senza warning anomali.
  - `build_wiki_context.py` exit `0`.
  - Diff JSON plugin/config tra `qb` e `qb-fw` = 0 scostamenti non dichiarati.

---

## 4. Piano di Rollback Dettagliato
- **Rollback `qb-fw` (`VM 101`)**:
  1. Fermare `qb-fw` **prima** del ripristino (`cd /opt/qb-fw && docker compose stop qb-fw`) per evitare sovrascritture allo shutdown.
  2. Ripristinare `docker/qb-fw/docker-compose.yaml` (rimuovere `qb-fw-init` e `depends_on`) e `/opt/qb-fw/config/qBittorrent/` dal backup pre-Fase 3 (`tar -xzf ...`).
  3. Riavviare con `docker compose down && docker compose up -d` e verificare WebUI `403` unauth / `200` auth.
- **Rollback `servarr-qbittorrent` (K8s `-n arr`)**:
  1. Ripristinare `servarr/arr-values.yaml` (con vecchio `qbt-config-security`) o eseguire `helm rollback servarr <rev_precedente> -n arr` (usando la revisione annotata da `helm history servarr -n arr` in Fase 4).
  2. Se necessario, scalare temporaneamente `replicas=0`, ripristinare `qBittorrent.conf`/`categories.json`/`nova3/engines/` dal backup pre-Fase 4 e riscalare `replicas=1`.
- **Impatto collaterale**: zero su `servarr-prowlarr`, `servarr-flaresolverr`, `servarr-radarr`, `servarr-lidarr`, `servarr-bazarr`, `servarr-autobrr`, `webhook-normalizer` e sui torrent attivi (`BT_backup/` e `/media/downloads/` non vengono **mai** toccati da `qbt_init.py`).

## 💾 Stato di Ripristino (AI Save-State)
- **Fase Attiva**: Completato e Archiviato (Fasi 1 → 5 e Gate 1 → 5 superati il `2027-01-01`)
- **Ultima Azione Completata**: Rollout `qbt-config-bundle:1.0.0` completato su `qb-fw` (`VM 101`) e `servarr-qbittorrent` (Helm `REVISION: 188`, `talos-truenas`), harness `scripts/servarr/rollout_qbt_bundle.sh` registrato in `scripts/mcp_tools.yaml`, wiki consolidata e tarball temporanei rimossi.
- **Prossimo Passo Operativo**: Follow-up opzionale separato: migrazione `qbittorrent-exporter` da `v1.12.1` (incompatibile con login `HTTP 204` di qBittorrent `5.3.1`, problema preesistente confermato in VictoriaMetrics) a `v2.0.4` con `QBITTORRENT_API_KEY`.
- **Blocchi/Decisioni Pendenti**: Nessuno
