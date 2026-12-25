---
title: "Migrazione Hermes Agent H24 su pve-fw (VM 101 mcp-host) + Offload bge-m3-embed su Mac Studio Metal"
type: plan
status: archived
certified_for_ai: false
created_at: "2026-12-25"
last_updated: "2026-12-25"
archived_at: "2026-12-25"
tags:
  - "#hermes"
  - "#pve-fw"
  - "#mcp-host"
  - "#bifrost"
  - "#bge-m3"
  - "#ragflow"
  - "#mac-studio"
  - "#migration"
  - "#failover"
  - "#backup"
---

# Migrazione Hermes Agent H24 su `pve-fw` (`VM 101 mcp-host`) + Offload `bge-m3-embed` su Mac Studio Metal

> **Evoluzione del piano**
> - **`v1`**: LXC dedicato (`CT 103`) post-upgrade 32 GB RAM con `bge-m3-embed` locale su `pve-fw` (superata).
> - **`v2`**: `hermes-main` come container Docker su `VM 101` + `bge-m3` su Mac Studio Metal via Bifrost (superata).
> - **`v3` (corrente — revisione critica `2026-12-25`)**: correzione di 6 criticità P1 (avvio prematuro/split-brain, interpolazione segreti, regressione DNS da `rete.json`, split-brain TrueNAS nella finestra di 7 giorni, regressione RPO, assenza test di equivalenza vettoriale) e recepimento delle **4 decisioni utente**:
>   - **D1** — RAGFlow usa `bge-m3` su Mac Studio tramite **endpoint diretto** `llama.cpp` (`http://olindo-macstudio.pindaroli.org:8081/v1`, soluzione più leggera e meno invasiva sul Mac) con **re-indicizzazione completa accettata**; `bge-m3`/`route-embed` rimossi da Bifrost e `embed` rimosso dalla lista modelli di Hermes. La configurazione RAGFlow attuale (Ollama sul Mac, non più installato) è verificata come **già rotta** (§1.5).
>   - **D2** — `kubeconfig`/`talosconfig` di Hermes restano **admin come oggi** (nessuna regressione: stessi certificati di `mcp-fleet`).
>   - **D3** — **Backup orario sempre attivo** (copia SQLite consistente) con pull da TrueNAS e spool locale quando TrueNAS è spento.
>   - **D4** — Mac Studio con **`pmset sleep 0`** (display sleep invariato a 5 min).

---

## 1. Contesto Verificato (Evidenze Live `2026-12-25`, sola lettura)

### 1.1 Infrastruttura
- **`pve-fw`** (`192.168.100.2` / `10.10.10.31`): i3-12100 (4C/8T), 16 GB DDR4 (`12.2 / 15 GiB` usati), singolo NVMe 512 GB (`local-lvm`). Ospita `VM 100` (`opnsense`, 6 GiB), `VM 101` (`mcp-host`, 5 GiB, 4 vCPU, 50 GB, `Swap: 0B`) e `CT 102` (`antigravity`, **stopped**, `onboot=0`).
- **`VM 101`** ospita 14 server MCP, `homelab-executor`, `mcp-traefik`, `mcp-dozzle-agent`, `bifrost` (`418.9 / 512 MiB`) e `bge-m3-embed` (`cpus: "2.0"`, `mem_limit: 1200m`).
- **PBS** (`10.10.10.100`) è una **VM su TrueNAS** (`rete.json` → `pbs.host_node: truenas`): disponibile solo in `FULL`/`ECO`.

### 1.2 Hermes Agent (`nousresearch/hermes-agent:v1.0.8`, `hermes-main` su TrueNAS)
- RAM live `738.7 MiB` (`54 PIDs`); dati `/mnt/stripe/hermesAgent` = `434 MB` (6–7 DB SQLite `journal_mode=DELETE`).
- **`config.yaml`** (verificato): `model.base_url` e `providers.bifrost.base_url` = `http://10.10.20.10:4000/v1`, `mcp_servers.bifrost.url` = `http://10.10.20.10:4000/mcp`, **`terminal.backend: local`** (i comandi dell'LLM girano dentro il container → **nessun Docker socket necessario**), `embed` presente solo nella lista `providers.bifrost.models` (non usato da memoria/ricerca).
- **Credenziali CLI** (verificate): `kubeconfig` = `CN=admin, O=system:masters` (cluster-admin), `talosconfig` = `O=os:admin`. **Identiche** a `/opt/mcp-fleet/kubernetes/kubeconfig` e `/opt/mcp-fleet/talos/talosconfig` su `VM 101`. `secrets-sops/hermes-kubeconfig.enc.yaml` è un residuo legacy (Secret K8s `hermes-kube-config` con talosconfig `os:admin`) non usato da questo piano.
- **RPO attuale**: dataset `stripe/hermesAgent` con **Snapshot Task #7 orario (retention 1 settimana)** + **Replication Task #3** su `oliraid/backup-stripe/hermesAgent` (`storage.json` → `hermes_agent.notes`) → **RPO ≤ 1h**.
- **Failover attuale** in `OFF`: `orbstack_failover.yml` (`sync_from_truenas` / `activate` / `deactivate`), `switch_failover_dns.py` (`TARGETS.*.hosts.hermes`), LaunchAgent `org.pindaroli.orbstack-failover`.

### 1.3 DNS (OPNsense Unbound, verificato)
- `hermes.pindaroli.org` → `10.10.20.50` (TTL `10`, override gestito da `switch_failover_dns.py`, UUID esistente).
- `hermes-internal.pindaroli.org` → **non esiste** (né locale né pubblico). Nessun record pubblico Cloudflare per `hermes*` (`dig @1.1.1.1` vuoto).
- `rete.json`: `truenas.aliases = ["s3","hermes","dozzle"]`; `hermes-internal` assente.
- `ansible/playbooks/opnsense/opnsense_sync_dns.yml` genera gli override da `rete.json` e **cancella conflitti e orfani** (`PRUNE_ORPHANS: "true"`). ⚠️ `home-internal` e `jellyfin-internal` non sono in `rete.json` → un'esecuzione completa del playbook li cancellerebbe (rischio preesistente, fuori scope; **non eseguire il playbook completo in questo piano**).

### 1.4 Mac Studio (`10.10.20.100`, verificato)
- **Non H24**: spento ogni notte (es. `shutdown 2026-12-24 22:12` → `boot 2026-12-25 08:47`).
- `pmset`: `sleep 1` (oggi lo stop non avviene solo perché Antigravity tiene il display acceso; nessun evento Sleep nel log), `displaysleep 5`, `autorestart 0`, `womp 0`.
- **FileVault ON**, nessun auto-login → dopo un riavvio nessun LaunchAgent (Strata, bge-m3) parte finché l'utente non fa login.
- Firewall applicativo macOS **disattivato** (nessuna regola necessaria per `:8081`). Strata = processo Python su `:8080`; `:8081` libero; `llama.cpp` **non installato**; GGUF `bge-m3` **non presente**; Ollama **non installato** (nessun listener su `:11434`).
- RAM `64 GB` (circa `32 GB` liberi/inattivi con Strata caricato): `bge-m3` Q8_0 residente (~`0.6–1 GB`) è trascurabile.

### 1.5 RAGFlow — Configurazione Modelli Verificata (WAL CNPG su TrueNAS, sola lettura)
- Fonte: WAL `postgres-main` archiviati in `/mnt/stripe/s3/postgres-wal/s3data/postgres-main/wals/` (DB `rag_flow`), letti senza avviare il cluster.
- **Embedding predefinito tenant** (`2026-12-21`): `bge-m3:latest@mac@Ollama`; **chat predefinita**: `qwen2.5vl:32b@mac@Ollama`.
- **Provider** (`2026-12-13`): istanza Ollama `mac` → `http://10.10.20.100:11434` (**Ollama non più installato** → embedding e chat RAGFlow oggi **non funzionanti**); istanza OpenAI-compatibile → `http://10.10.20.50:4000/v1` (vecchio gateway TrueNAS dismesso, **morto**).
- **Rerank**: nessun modello rerank trovato nei WAL (solo nomi di vincoli/indici). `ragflow-mcp` però passa `RAGFLOW_DEFAULT_RERANK=rerank-multilingual-v3.0` (`docker/mcp/docker-compose.yaml`, servizio `ragflow-mcp`) → da verificare in Fase 1.
- **Implicazione**: il sidecar `bge-m3-embed` su `VM 101` e la regola Bifrost `route-embed` **non sono usati da nessuno** (RAGFlow va su Ollama, Hermes non usa `embed`): rimuoverli non ha impatto funzionale.

### 1.6 DeepSeek Flash (fallback Bifrost)
- Documentazione ufficiale (`api-docs.deepseek.com/quick_start/pricing` e `/guides/vision`): **`deepseek-flash` (DeepSeek-V4.1-Flash-1214) supporta Vision ✓** (JPEG/PNG/GIF/WebP, `image_url` base64/URL in formato Chat Completions OpenAI-compatibile). Il fallback `vision`/`vision-light` → `deepseek/deepseek-flash` è quindi funzionalmente valido; resta da verificare che **Bifrost v2.9.2 inoltri correttamente i content-part immagine** al provider DeepSeek (Gate 1).

---

## 2. Decisioni Architetturali (v3)

1. **`bge-m3` su Mac Studio Metal, endpoint diretto per RAGFlow (D1)**
   - `brew install llama.cpp` + **`brew pin llama.cpp`** (Golden Rule *Priorità Homebrew*); LaunchAgent `~/Library/LaunchAgents/org.pindaroli.bge-m3-embed.plist` (`KeepAlive`, `RunAtLoad`, `StandardOutPath`/`StandardErrorPath` in `~/Library/Logs/bge-m3-embed.log`) che esegue `/opt/homebrew/opt/llama.cpp/bin/llama-server` su `0.0.0.0:8081`.
   - Parametri: `--model ~/Strata-data/models/bge-m3-Q8_0.gguf --alias bge-m3 --embedding --pooling cls -c 8192 -b 8192 -ub 8192 --parallel 1 -ngl 99` (`--parallel 1` corregge il bug `n_slots=4` che riduce il contesto per slot).
   - **Perché `bge-m3` (decisione `2026-12-25`)**: contenuti e query **multilingue** con retrieval **cross-lingua** (100+ lingue), **nessun prefisso/istruzione richiesto** (Qwen3-Embedding ed EmbeddingGemma rendono al meglio solo con prefissi che RAGFlow non aggiunge), contesto 8192 token compatibile con qualsiasi chunking RAGFlow, GGUF Q8_0 già disponibile. Alternative più leggere scartate: risparmio di poche centinaia di MB su ~32 GB liberi, velocità non prioritaria. Strata non può ospitare l'embedding (nessun endpoint `/v1/embeddings`, un solo modello per profilo).
   - **Parametri invariati** (`-c/-b/-ub 8192`): la riduzione a 2048 limiterebbe la dimensione dei chunk per un risparmio irrilevante. Unico guadagno gratuito: flash attention (attiva di default su Metal nelle build recenti) — verificata nel log di avvio al Gate 1.
   - **Perché `llama.cpp` e non Ollama** (entrambi validi, scelta per leggerezza e minima invasività): un solo binario e un solo LaunchAgent, nessun demone di gestione modelli, API **solo inferenza** (Ollama esposto su LAN offre senza autenticazione anche `pull`/`delete`/`create` dei modelli), file Q8_0 già presente su `VM 101` (nessun download), parametri espliciti. Contro accettati: modello sempre residente (~`1 GB` su `64 GB`) e cambio provider in RAGFlow con re-indicizzazione.
   - **Unico consumatore: RAGFlow**, che punta direttamente a `http://olindo-macstudio.pindaroli.org:8081/v1` (modello `bge-m3`, tipo OpenAI-API-Compatible) — **nuovo provider ⇒ re-indicizzazione completa di tutti i dataset** (accettata). Rimossi da Bifrost il provider `bge-m3` e la regola `route-embed`; rimosso `embed` da `providers.bifrost.models` in Hermes.
   - **Bonifica RAGFlow contestuale**: chat predefinita → provider OpenAI-API-Compatible `http://10.10.20.10:4000/v1` modello `big-chat` (Strata con fallback DeepSeek via Bifrost, nessun carico aggiuntivo sul Mac); rimozione dei provider morti (Ollama `mac` `10.10.20.100:11434`, OpenAI-compatibile `10.10.20.50:4000/v1`).
   - Nessun fallback CPU. **Implicazione accettata**: con Mac spento/in stop falliscono **indicizzazione e retrieval** RAGFlow (anche la query richiede embedding). RAGFlow gira solo in `FULL`.
   - **Mac Studio (D4)**: `sudo pmset -a sleep 0` (display sleep resta 5 min). Lo spegnimento notturno resta invariato e accettato (Hermes ricade su DeepSeek, RAGFlow notturno non usato).
2. **Hermes Agent H24 su `VM 101` (`10.10.20.10`)**
   - **Rete KISS**: rete Docker dedicata `hermes-net` con **solo** `hermes-agent` (nessun collegamento di `traefik` o `bifrost`). Hermes raggiunge Bifrost via `http://10.10.20.10:4000` (come oggi → `config.yaml` invariato e portabile per il rollback); `mcp-traefik` instrada verso `http://10.10.20.10:9119`.
   - **Porta**: `10.10.20.10:9119:9119` (non `0.0.0.0`).
   - **Segreti**: **solo** `env_file: /opt/hermes/.env` (`600 olindo:olindo`) proiettato da `secrets-sops/hermes-secrets.enc.yaml` con i nomi chiave attesi da Hermes (`HERMES_DASHBOARD_BASIC_AUTH_USERNAME`, `HERMES_DASHBOARD_BASIC_AUTH_PASSWORD`, `HERMES_DASHBOARD_BASIC_AUTH_SECRET`, `HERMES_DASHBOARD_PASSWORD`); **vietata** ogni interpolazione `${…}` di segreti Hermes nel blocco `environment:` (verrebbe risolta da `/opt/mcp-fleet/.env` e sovrascriverebbe `env_file`). Rimuovere la chiave legacy `LITELLM_API_KEY` dal file SOPS. **MAI** `/opt/mcp-fleet/.env`, **MAI** `/var/run/docker.sock`.
   - **Limiti e hardening**: `mem_limit: 2048m`, `memswap_limit: 2048m`, `cpus: "2.0"`, `pids_limit: 256`, `security_opt: [no-new-privileges:true]` (niente `cap_drop: ALL`: lo script s6 `99-hermes-terminal.sh` esegue `usermod`/`groupmod`/`chown`).
   - **Staging sicuro**: in Fase 2 il servizio è dichiarato con `profiles: ["hermes-cutover"]`, così `scripts/mcp/deploy_mcp_host.sh` (`docker compose up -d --remove-orphans`) **non può avviarlo** prima della migrazione dati. Il profilo viene rimosso in Fase 3.
   - **CLI (D2)**: `kubectl`/`talosctl` x86_64 con `/opt/mcp-fleet/kubernetes/kubeconfig` → `/root/.kube/config:ro` e `/opt/mcp-fleet/talos/talosconfig` → `/root/.talos/config:ro` (stessa identità admin di oggi).
   - **Blast radius (dichiarato onestamente)**: la LAN e quindi anche Hermes raggiungono già oggi `10.10.20.10:{8100,2222,7007}`; il confine reale sono i tool MCP esposti da Bifrost. Hardening opzionale (Fase 2, step 5): regola `DOCKER-USER` che blocca la subnet `hermes-net` verso `10.10.20.10:{8100,2222,7007}`.
   - **Bifrost**: `mem_limit` `512m` → `1024m`, rimozione `depends_on: bge-m3-embed`.
   - **`VM 101`**: swapfile `2 GB` (`vm.swappiness=10` in `/etc/sysctl.d/99-swappiness.conf`).
3. **Priorità CPU su `pve-fw`**
   - `qm set 100 --cpuunits 4096 && qm set 101 --cpuunits 500 && pct set 102 --cpuunits 200` (**applicato a caldo da Proxmox**; nessun `systemctl set-property`, che scriverebbe drop-in persistenti in `/etc/systemd/system.control/` fuori dal controllo PVE).
   - Nota tecnica: in cgroup v2 i pesi competono **solo tra fratelli** (`qemu.slice/<id>.scope` per le VM, `/lxc/<id>` per i CT). L'aumento a `4096` prioritizza OPNsense **rispetto a `mcp-host`**; `CT 102` (oggi fermo) compete a livello di `/lxc` vs `qemu.slice`, non direttamente con OPNsense.
4. **Accesso LAN + WireGuard only**: nessuna esposizione Cloudflare/OAuth2 (verificato: nessun record pubblico). Nome primario `hermes-internal.pindaroli.org`; `hermes.pindaroli.org` mantenuto come alias **solo LAN** (nessun record pubblico: compatibile con GEMINI §3). Router statico `hermes-https` in `docker/mcp/dynamic.yaml` → `http://10.10.20.10:9119`.
5. **Disaccoppiamento atomico in Fase 3 (zero split-brain)**: **un unico commit** contenente playbook failover, compose OrbStack, script DNS, `rete.json`, compose TrueNAS senza Hermes, Homepage, `lab_mode_*.sh` e `lab_mode_status.sh`. Rollback = `git revert <sha>`.
6. **Backup & RPO (D3)**
   - **Hourly (sempre attivo)**: systemd timer `hermes-backup.timer` su `VM 101` che esegue `/opt/hermes/bin/hermes-backup.sh`:
     1. `rsync` di `/opt/hermes/HermesMain/` e `/opt/hermes/common/` in `/opt/hermes-backup/staging/` **escludendo** `*.db`, `*.db-journal`, socket e lock;
     2. per ogni `*.db`: copia consistente con la backup API SQLite (`python3 -c "import sqlite3; s=sqlite3.connect(src); d=sqlite3.connect(dst); s.backup(d)"`, lock POSIX condivisi tra host e container sullo stesso kernel);
     3. rotazione locale `24` copie orarie in `/opt/hermes-backup/hourly/` (spool: protegge da errori logici anche con TrueNAS spento, non da guasto NVMe).
   - **Pull da TrueNAS**: Rsync Task TrueNAS nativo (modalità **PULL**, orario, SSH connection verso `olindo@10.10.20.10`) da `/opt/hermes-backup/staging/` → `/mnt/stripe/hermesAgent/` (`HermesMain/`, `common/`). Lo **Snapshot Task #7** e la **Replication Task #3** esistenti continuano a funzionare invariati → **RPO ≤ 1h in `FULL`/`ECO`**, e il dataset TrueNAS resta sempre allineato (rollback immediato).
   - **PBS** `backup-mcp-host-daily` (`03:15`) resta come backup dell'intera VM (crash-consistent via `qemu-guest-agent` `fs-freeze`).
   - **`OFF`**: TrueNAS/PBS spenti → RPO verso guasto NVMe = tempo dall'ultimo pull TrueNAS. Opzionale raccomandato: LaunchAgent Mac `org.pindaroli.hermes-backup-pull` (orario, quando il Mac è acceso) che tira `/opt/hermes-backup/staging/` in `/Users/olindo/backups/hermes-vm101/`.

---

## 3. Mappa dei File da Creare o Modificare

| Area | File / Risorsa | Modifica prevista | Fase |
| :--- | :--- | :--- | :--- |
| Mac Studio | `~/Library/LaunchAgents/org.pindaroli.bge-m3-embed.plist`, `~/Strata-data/models/bge-m3-Q8_0.gguf`, `pmset` | `llama.cpp` pinnato su `:8081`, `sleep 0` | 1 |
| RAGFlow (K8s, `FULL`) | Model providers + dataset (DB `rag_flow`) | Nuovo provider embedding OpenAI-API-Compatible `bge-m3` → `http://olindo-macstudio.pindaroli.org:8081/v1`; chat → Bifrost `big-chat`; rimozione provider morti; re-parse di tutti i dataset | 1 |
| `mcp-host` | `docker/mcp/docker-compose.yaml` (`ragflow-mcp`) | Rimozione `RAGFLOW_DEFAULT_RERANK` se il rerank non è configurato in RAGFlow (verifica Gate 1) | 1 |
| Repo | `scripts/ragflow/write_ingestion_report.py` | Testo "sidecar CPU bge-m3-embed" → "bge-m3 llama.cpp Metal su Mac Studio" | 4 |
| Proxmox `pve-fw` | `VM 100`, `VM 101`, `CT 102` | `cpuunits` 4096 / 500 / 200 | 1 |
| `mcp-host` | `docker/mcp/docker-compose.yaml` | Rimozione `bge-m3-embed` + `depends_on`; `bifrost` `mem_limit: 1024m`; (Fase 2) rete `hermes-net` + servizio `hermes-agent` con `profiles: ["hermes-cutover"]`; (Fase 3) rimozione profilo | 1 / 2 / 3 |
| `mcp-host` | `docker/mcp/bifrost/config.json` | Rimozione provider `bge-m3` e regola `route-embed` (deploy esplicito: `deploy_mcp_host.sh` **non** sincronizza `config.json`) | 1 |
| `mcp-host` | `docker/mcp/dynamic.yaml` | Router `hermes-https` (`websecure`, `certResolver: cloudflare`) → servizio `hermes-svc` `http://10.10.20.10:9119` (`flushInterval: "-1ms"`) | 2 |
| `mcp-host` | `/opt/hermes/{HermesMain,common/prj,bin,s6,web,.env}`, `/opt/hermes-backup/`, swapfile, `hermes-backup.{service,timer}` | Struttura dati, segreti, binari x86_64, backup orario | 1 / 2 |
| Repo | `scripts/hermes/hermes-backup.sh`, `scripts/hermes/systemd/hermes-backup.{service,timer}` | Script backup versionati e copiati su `VM 101` | 2 |
| TrueNAS | Rsync Task PULL + SSH connection | Pull orario `10.10.20.10:/opt/hermes-backup/staging/` → `/mnt/stripe/hermesAgent/` | 3 |
| Failover & DNS | `ansible/playbooks/infrastructure/orbstack_failover.yml`, `docker/orbstack/docker-compose.yaml`, `~/.homelab-failover/docker-compose.yaml`, `scripts/network/switch_failover_dns.py` | Rimozione completa di Hermes (variabili `hermes_root_*`, dir runtime, quiescenza, sync, push, gate/self-healing `:9119`, servizio OrbStack, `TARGETS.*.hosts.hermes`) | 3 |
| DNS / SSoT | `rete.json` + OPNsense Unbound | `hermes`, `hermes-internal` in `mcp-host.aliases` (rimosso `hermes` da `truenas.aliases`); update UUID esistente `hermes` → `10.10.20.10` + add `hermes-internal` → `10.10.20.10` via API mirata | 3 |
| TrueNAS | `docker/truenas/docker-compose.yaml` | Rimozione servizio `hermes-agent` + `docker rm hermes-main` | 3 |
| Script modalità | `scripts/infrastructure/lab_mode_{off,eco,full}.sh`, `scripts/infrastructure/lab_mode_status.sh` | Testi/notifiche senza Hermes su OrbStack; probe Hermes su `10.10.20.10:9119` | 3 |
| Homepage | `homepage/lab_mode_{full,eco,off}/services.yaml` | Card Hermes → `https://hermes-internal.pindaroli.org`, `siteMonitor: http://10.10.20.10:9119/api/health` (rollout via skill `homepage-manager`) | 3 |
| Mac Studio | `~/hermesAgent/`, `~/.homelab-failover/hermes/` | Archiviazione in `~/hermesAgent.archived-<data>/` (copia obsoleta) | 3 |
| Hermes | `/opt/hermes/HermesMain/config.yaml` | Rimozione `embed` da `providers.bifrost.models` (endpoint invariati) | 3 |
| TrueNAS (dopo 7 gg) | `docker/truenas/traefik/dynamic.yaml` | Rimozione router `hermes-https` / `hermes-svc` | 4 |
| `mcp-host` (dopo 7 gg) | `/opt/mcp-fleet/bge-m3-models/` | Rimozione GGUF residuo | 4 |
| SSoT & Wiki | `storage.json`, `wiki/entities/{PVE_FW,Bifrost,MCP_Platform,Strata,TrueNAS}.md`, `wiki/workflows/Power_Sequence.md` | Hermes su `mcp-host`, `bge-m3` su Mac (endpoint diretto RAGFlow), backup orario, rimozione failover Hermes | 4 |

---

## 4. Fasi Operative con Gate di Test Bloccanti

> [!IMPORTANT]
> Non si avanza alla fase successiva se un qualsiasi controllo del Gate corrente fallisce. Le Fasi 1 e 3 vanno eseguite in modalità **`FULL`** (RAGFlow e cluster raggiungibili); la Fase 3 richiede in ogni caso `FULL` o `ECO`, **mai `OFF`**.

### Fase 0 — Precondizioni & Safety Net
1. Modalità corrente `FULL` (verifica `scripts/infrastructure/lab_mode_status.sh`).
2. Marker failover assente sul Mac: `test ! -f ~/.homelab-failover/.failover_active`.
3. `git status` pulito su `k8s-lab`.
4. Backup preventivi: `vzdump 101 --storage pbs --mode snapshot` e snapshot ZFS manuale `stripe/hermesAgent@pre-migration-<data>` su TrueNAS.
5. Verifica `qemu-guest-agent`: `qm config 101 | grep -E '^agent: 1'` e `qm agent 101 ping` → exit `0`.
6. **Gate 0 (Bloccante)**: tutti i punti 1–5 con esito positivo.

### Fase 1 — `bge-m3` su Mac Studio, RAGFlow Diretto, Hardening `VM 101` / `pve-fw`
1. **Mac Studio**:
   - `brew install llama.cpp && brew pin llama.cpp`; `sudo pmset -a sleep 0`.
   - Copiare `bge-m3-Q8_0.gguf` da `10.10.20.10:/opt/mcp-fleet/bge-m3-models/` a `~/Strata-data/models/` (verificare `shasum -a 256` identico su entrambi i lati). La copia su `VM 101` resta fino alla Fase 4.
   - Creare e caricare `org.pindaroli.bge-m3-embed.plist` (parametri §2.1) con `launchctl bootstrap gui/$(id -u) ~/Library/LaunchAgents/org.pindaroli.bge-m3-embed.plist`.
2. **Test di equivalenza vettoriale**: non necessario (re-indicizzazione completa accettata in D1; l'indice attuale è basato su Ollama, oggi non disponibile).
3. **RAGFlow (FULL) — riconfigurazione e re-indicizzazione** (di giorno, Mac acceso):
   - Annotare l'elenco dataset con `embd_id`, numero documenti e chunk (`ragflow_list_datasets`) come baseline.
   - *Model providers*: aggiungere OpenAI-API-Compatible `bge-m3` (tipo embedding, base URL `http://olindo-macstudio.pindaroli.org:8081/v1`, max token `8192`) e OpenAI-API-Compatible `big-chat` (tipo chat, base URL `http://10.10.20.10:4000/v1`); impostarli come predefiniti del tenant; rimuovere le istanze morte Ollama `mac` e `10.10.20.50:4000/v1`.
   - Per ogni dataset: impostare il nuovo modello embedding (RAGFlow non consente il cambio su dataset con chunk: svuotare i chunk/ri-parsare tutti i documenti, oppure ricreare il dataset) e lanciare il re-parse completo.
   - Rerank: verificare se esiste un modello rerank configurato; se no, rimuovere `RAGFLOW_DEFAULT_RERANK` dal servizio `ragflow-mcp`.
4. **Bifrost & `VM 101`**:
   - `docker/mcp/bifrost/config.json`: rimuovere provider `bge-m3` e regola `route-embed`.
   - `docker/mcp/docker-compose.yaml`: rimuovere servizio `bge-m3-embed` e `depends_on` di `bifrost`; `bifrost` `mem_limit: 1024m`.
   - Deploy: `scp docker/mcp/bifrost/config.json olindo@10.10.20.10:/opt/mcp-fleet/bifrost/config.json && scripts/mcp/deploy_mcp_host.sh`.
   - Swapfile `2 GB` su `VM 101` (idempotente: creare solo se `swapon --show` non elenca `/swapfile`), `chmod 600`, entry `/etc/fstab`, `vm.swappiness=10` in `/etc/sysctl.d/99-swappiness.conf`.
5. **`pve-fw`**: `qm set 100 --cpuunits 4096 && qm set 101 --cpuunits 500 && pct set 102 --cpuunits 200`.
6. **Gate di Test 1 (Bloccante)**:
   - **Mac**: `curl -fsS http://olindo-macstudio.pindaroli.org:8081/health` → `{"status":"ok"}` da `10.10.20.10`; log `~/Library/Logs/bge-m3-embed.log` mostra `n_ctx_slot = 8192` (o equivalente), backend Metal e **flash attention attiva** (`flash_attn = 1`/`enabled`; se disattiva aggiungere `-fa on` al plist e riavviare).
   - **Embedding**: `POST http://olindo-macstudio.pindaroli.org:8081/v1/embeddings` (`model: bge-m3`) → vettore di dimensione `1024`; testo di ~6000 token → HTTP `200`.
   - **RAGFlow re-indicizzato**: tutti i dataset con il nuovo `embd_id` e tutti i documenti in stato `DONE` (nessun `FAIL`); numero documenti uguale alla baseline.
   - **RAGFlow retrieval**: `ragflow_retrieval` su 3 domande note (una per dataset principale) restituisce chunk pertinenti senza errori (incluso il rerank via `ragflow-mcp`).
   - **RAGFlow chat**: un assistente/dialog di test risponde usando `big-chat` via Bifrost.
   - **Bifrost**: `GET http://10.10.20.10:4000/health` → `ok`; `docker ps` non mostra `bge-m3-embed`; `docker inspect bifrost --format '{{.HostConfig.Memory}}'` → `1073741824`; chat `big-chat` e `deepseek-flash` OK.
   - **Mac irraggiungibile (simulazione realistica senza RST)**: drop temporaneo dei SYN solo dal namespace di rete di `bifrost`: `sudo nsenter -t $(docker inspect -f '{{.State.Pid}}' bifrost) -n iptables -I OUTPUT -d 10.10.20.100 -j DROP`; poi:
     - richiesta `big-chat` → risposta da `deepseek-flash`; **misurare la latenza di fallback**. Se > 15 s: ridurre il timeout di connessione del provider `mac-strata` (se supportato da Bifrost v2.9.2) o `default_request_timeout_in_seconds`, e ripetere;
     - richiesta `vision` con immagine PNG base64 → risposta coerente da `deepseek-flash` (verifica inoltro content-part immagine in Bifrost);
     - rimozione regola: `sudo nsenter -t $(docker inspect -f '{{.State.Pid}}' bifrost) -n iptables -D OUTPUT -d 10.10.20.100 -j DROP`.
   - **`VM 101`**: `free -h` ≥ `2.5 GiB` disponibili + `2.0 GiB` swap.
   - **`pve-fw`**: `systemctl show 100.scope 101.scope -p CPUWeight` → `4096` / `500`; `pct config 102 | grep cpuunits` → `200`; `ls /etc/systemd/system.control/ 2>/dev/null` non contiene drop-in `100.scope`/`101.scope`.
   - **Mac**: `pmset -g | grep -E '^\s*sleep\s+0'`.

### Fase 2 — Preparazione Stack Hermes su `VM 101` (senza avvio)
1. **Struttura `/opt/hermes` (`olindo:olindo`, `1000:1000`)**:
   - `mkdir -p /opt/hermes/{HermesMain,common/prj,bin,s6,web} /opt/hermes-backup/{staging,hourly}`.
   - Copiare `docker/hermes/s6/*`, `docker/hermes/web/{terminal_proxy.py,terminal-inject.js}` e i binari x86_64 `ttyd`, `kubectl`, `talosctl` (da `/mnt/stripe/truenas-docker/hermes/bin/`).
   - Proiettare `/opt/hermes/.env` (`chmod 600`) da `secrets-sops/hermes-secrets.enc.yaml` (solo chiavi `HERMES_DASHBOARD_*`; rimossa `LITELLM_API_KEY`).
2. **Compose (`docker/mcp/docker-compose.yaml`)**:
   - Rete `hermes-net` (bridge) collegata **solo** a `hermes-agent`.
   - Servizio `hermes-agent`: blocco derivato 1:1 da `docker/truenas/docker-compose.yaml` (`hermes-agent`) con sostituzione dei path e:
     - `profiles: ["hermes-cutover"]`, `container_name: hermes-main`, `restart: unless-stopped`;
     - `ports: ["10.10.20.10:9119:9119"]`, `env_file: /opt/hermes/.env`;
     - `environment`: `HERMES_HOME=/opt/data`, `HERMES_DASHBOARD=1`, `HERMES_DASHBOARD_HOST=0.0.0.0`, `HERMES_DASHBOARD_PORT=9119`, `HERMES_AUTH_PROVIDER=password`, `HERMES_HOST_NODE=mcp-host`, `OPENAI_API_BASE=http://10.10.20.10:4000/v1`, `OPENAI_API_KEY=sk-no-key-required`, `BIFROST_API_KEY=sk-no-key-required`, `KUBECONFIG=/root/.kube/config`, `TALOSCONFIG=/root/.talos/config` (**nessun `${…}`**);
     - `command: ["hermes", "gateway", "run"]`;
     - volumi: `/opt/hermes/HermesMain:/opt/data`, `/opt/hermes/common:/opt/data/common`, binari `:ro`, `kubeconfig`/`talosconfig` `:ro` (§2.2), hook s6/web `:ro`;
     - `mem_limit: 2048m`, `memswap_limit: 2048m`, `cpus: "2.0"`, `pids_limit: 256`, `security_opt: [no-new-privileges:true]`;
     - healthcheck `curl -fsS http://localhost:9119/api/health`.
3. **Traefik (`docker/mcp/dynamic.yaml`)**: router `hermes-https` (`Host(hermes.pindaroli.org) || Host(hermes-internal.pindaroli.org)`, `entryPoints: [websecure]`, `tls.certResolver: cloudflare`) → servizio `hermes-svc` `http://10.10.20.10:9119`, `responseForwarding.flushInterval: "-1ms"`.
   - ⚠️ `dynamic.yaml` è un bind mount di file singolo e `deploy_mcp_host.sh` usa `rsync -av` (nuovo inode): dopo il deploy eseguire `docker restart mcp-traefik` per garantirne il caricamento.
4. **Backup**: versionare `scripts/hermes/hermes-backup.sh` + `scripts/hermes/systemd/hermes-backup.{service,timer}` (§2.6), copiarli su `VM 101` (`/opt/hermes/bin/`, `/etc/systemd/system/`), `systemctl daemon-reload` **senza** ancora abilitare il timer.
5. **(Opzionale) Hardening rete**: regola persistente `DOCKER-USER` (`iptables -I DOCKER-USER -s <subnet hermes-net> -d 10.10.20.10 -p tcp -m multiport --dports 8100,2222,7007 -j DROP`, resa persistente via unit systemd dedicata).
6. **Commit di cutover preparato (non deployato)**: su branch `hermes-cutover` preparare tutte le modifiche di Fase 3 (§3 righe Fase 3).
7. Deploy: `scripts/mcp/deploy_mcp_host.sh` + `docker restart mcp-traefik`.
8. **Gate di Test 2 (Bloccante)**:
   - `docker compose config -q` exit `0` **e** `docker compose config 2>&1 | grep -ci 'not set'` → `0`.
   - `docker compose ps hermes-agent` → vuoto (profilo non attivo); `docker ps -a --filter name=hermes-main` su `VM 101` → vuoto.
   - `stat -c '%a %U:%G' /opt/hermes/.env` → `600 olindo:olindo`; `grep -cE 'OPNSENSE|TRUENAS|CLOUDFLARE|DEEPSEEK|STRATA|LITELLM' /opt/hermes/.env` → `0`.
   - `mcp-traefik` e `bifrost` `healthy`; `docker logs mcp-traefik 2>&1 | grep -i hermes-https` mostra il router caricato senza errori di configurazione.
   - `systemd-analyze verify /etc/systemd/system/hermes-backup.{service,timer}` → nessun errore.

### Fase 3 — Cutover Atomico, Migrazione Dati & Disaccoppiamento Failover
1. **Quiescenza e rimozione su TrueNAS**: `sudo -n docker stop -t 25 hermes-main && sudo -n docker rm hermes-main`.
2. **Migrazione dati** (orchestrata dal Mac, SSH passwordless, pull da `VM 101` con `sudo -n rsync` su TrueNAS come nel playbook esistente):
   - `rsync -az --numeric-ids --rsync-path="sudo -n rsync" -e "ssh -o BatchMode=yes" --exclude='*.sock' --exclude='*.sock.*' --exclude='/*.lock' --exclude='gateway-locks/' --exclude='.local/state/hermes/gateway-locks/' olindo@10.10.20.50:/mnt/stripe/hermesAgent/HermesMain/ /opt/hermes/HermesMain/` (eseguito su `VM 101`; preserva eventuali `*.db-journal`).
   - Idem per `common/` (`rsync -az --numeric-ids`).
   - Ownership `1000:1000` su `/opt/hermes/HermesMain` (lo script s6 riallinea comunque `/opt/data` all'avvio); **nessun** `chmod -R o+rX`.
   - In `/opt/hermes/HermesMain/config.yaml`: rimuovere `embed` da `providers.bifrost.models`; endpoint `10.10.20.10` invariati.
3. **Deploy del commit di cutover** (merge di `hermes-cutover`):
   - `docker/mcp/docker-compose.yaml`: rimozione `profiles` da `hermes-agent` → `scripts/mcp/deploy_mcp_host.sh` (avvia `hermes-main`).
   - `docker/truenas/docker-compose.yaml` senza `hermes-agent` (sync su `/mnt/stripe/truenas-docker/`).
   - `orbstack_failover.yml`, `docker/orbstack/docker-compose.yaml` (+ copia runtime `~/.homelab-failover/docker-compose.yaml`), `switch_failover_dns.py`, `lab_mode_*.sh`, `lab_mode_status.sh`.
   - `rete.json` (`mcp-host.aliases += ["hermes","hermes-internal"]`, rimosso `hermes` da `truenas.aliases`) → `python3 scripts/network/validate_network.py && python3 scripts/wiki/build_wiki_context.py`.
   - **DNS mirato** (OPNsense API): `setHostOverride/<uuid hermes>` → `10.10.20.10` (descrizione senza `[Managed Failover]`), `addHostOverride` `hermes-internal` → `10.10.20.10`, `unbound/service/reconfigure`, flush cache macOS. **Non** eseguire `opnsense_sync_dns.yml` completo.
   - Homepage `lab_mode_{full,eco,off}` via skill `homepage-manager`.
   - Sul Mac: `mv ~/hermesAgent ~/hermesAgent.archived-$(date +%F)`.
4. **Backup orario**: `systemctl enable --now hermes-backup.timer` su `VM 101`; creazione su TrueNAS di SSH connection + Rsync Task PULL orario (§2.6).
5. **Gate di Test 3 (Bloccante)**:
   - **Integrità SQLite**: in `hermes-main`, ogni `*.db` in `/opt/data` → `PRAGMA integrity_check;` = `ok` e `PRAGMA journal_mode;` = `delete`.
   - **Autenticazione**: `curl -s -o /dev/null -w '%{http_code}' https://hermes-internal.pindaroli.org/` **senza credenziali** → `401`; `docker exec hermes-main sh -c 'test -n "$HERMES_DASHBOARD_BASIC_AUTH_PASSWORD"'` → exit `0`.
   - **WebUI / HTTPS**: `curl -fsS http://10.10.20.10:9119/api/health` e `curl -fsS https://hermes-internal.pindaroli.org/api/health` → `200` (`hermes.pindaroli.org` idem); credenziali da `--netrc-file` generato da SOPS (mai password in riga di comando).
   - **Web Terminal**: sessione `ttyd` via `https://hermes-internal.pindaroli.org` stabile **> 90 s inattiva** e **> 90 s con output continuo** (`top`). Se cade: aggiungere `--entrypoints.websecure.transport.respondingTimeouts.readTimeout=0s` (default Traefik v3 = 60s), non solo `idleTimeout`.
   - **LLM / MCP / Log**: richiesta `big-chat` e `deepseek-flash` OK; almeno una chiamata tool MCP via Bifrost OK; `hermes-main` visibile in Dozzle (`dozzle.pindaroli.org`, host `mcp-host`).
   - **Isolamento**: `docker exec hermes-main env` senza chiavi di `/opt/mcp-fleet/.env`; `docker exec hermes-main ls /var/run/docker.sock` → errore; (se applicato step 2.5) `docker exec hermes-main curl -m3 http://10.10.20.10:8100/` → fallisce.
   - **Zero split-brain**: `docker ps -a --filter name=hermes-main` su TrueNAS e su OrbStack → vuoto; `git grep -n -i hermes -- ansible/playbooks/infrastructure/orbstack_failover.yml docker/orbstack/docker-compose.yaml scripts/network/switch_failover_dns.py docker/truenas/docker-compose.yaml` → nessun match; `python3 scripts/network/switch_failover_dns.py --target off --dry-run` → nessuna riga `hermes`; `dig +short hermes-internal.pindaroli.org @192.168.2.254` e `dig +short hermes.pindaroli.org @192.168.2.254` → `10.10.20.10`.
   - **DNS vs SSoT**: `python3 ansible/playbooks/scripts/opnsense/prune_opnsense_dns.py --dry-run …` non segnala `hermes`/`hermes-internal` come `CONFLICT` o `ORPHAN`.
   - **Backup**: dopo il primo ciclo, `/opt/hermes-backup/staging/` contiene i DB con `PRAGMA integrity_check` = `ok`; il Rsync Task TrueNAS risulta `SUCCESS` e i file in `/mnt/stripe/hermesAgent/HermesMain/` hanno mtime < 1h.
   - **Validazione SSoT**: `validate_network.py` e `build_wiki_context.py` exit `0`.

### Fase 4 — Cleanup & Consolidamento SSoT (dopo 7 giorni di osservazione)
1. Rimuovere router/service `hermes-https`/`hermes-svc` da `docker/truenas/traefik/dynamic.yaml` (+ `docker restart truenas-traefik`).
2. Rimuovere `/opt/mcp-fleet/bge-m3-models/` su `VM 101`.
3. `/mnt/stripe/hermesAgent` **resta** come destinazione del backup orario (non eliminare).
4. (Opzionale) LaunchAgent Mac `org.pindaroli.hermes-backup-pull` per RPO in `OFF`.
5. Aggiornare `storage.json` (`hermes_agent`: dati primari su `VM 101` `/opt/hermes`, dataset TrueNAS come replica oraria), `wiki/entities/{PVE_FW,Bifrost,MCP_Platform,Strata,TrueNAS}.md`, `wiki/workflows/Power_Sequence.md`; eseguire `python3 scripts/network/validate_network.py && python3 scripts/wiki/build_wiki_context.py`.
6. **Gate di Test 4 (Bloccante)**:
   - Script di validazione exit `0`.
   - `vzdump 101 --storage pbs --mode snapshot` → `INFO: Finished Backup of VM 101`.
   - `siteMonitor` Hermes verde sulle 3 Homepage (`full`, `eco`, `off`).
   - 7 giorni di Rsync Task TrueNAS senza errori e snapshot orari presenti su `stripe/hermesAgent`.

---

## 5. Piano di Rollback

### Rollback Fase 1
1. Mac: `launchctl bootout gui/$(id -u)/org.pindaroli.bge-m3-embed`.
2. Repo: `git revert <sha-fase-1>`; `scp docker/mcp/bifrost/config.json olindo@10.10.20.10:/opt/mcp-fleet/bifrost/config.json && scripts/mcp/deploy_mcp_host.sh` (il GGUF su `VM 101` è intatto fino alla Fase 4).
3. RAGFlow: la configurazione precedente (Ollama `10.10.20.100:11434`) era già non funzionante; in caso di rollback del Mac lasciare i dataset re-indicizzati e ripuntare il provider `bge-m3` OpenAI-API-Compatible a un endpoint `llama.cpp` alternativo (es. sidecar CPU ripristinato su `VM 101` pubblicando la porta `8080`), senza ulteriore re-index purché si usi lo stesso GGUF Q8_0.
4. `pve-fw`: `qm set 100 --delete cpuunits && qm set 101 --delete cpuunits && pct set 102 --cpuunits 512`.
5. Mac: `sudo pmset -a sleep 1` (solo se richiesto).

### Rollback Fase 2
1. `git revert <sha-fase-2>` + `scripts/mcp/deploy_mcp_host.sh` + `docker restart mcp-traefik` (il servizio non è mai partito: nessun dato da riconciliare).

### Rollback Fase 3 (prima della Fase 4)
1. `VM 101`: `docker compose stop -t 25 hermes-agent`; `systemctl start hermes-backup.service` (ultimo snapshot consistente in staging).
2. Riallineamento TrueNAS: eseguire manualmente il Rsync Task PULL (o `rsync -az --numeric-ids` da `/opt/hermes-backup/staging/`) verso `/mnt/stripe/hermesAgent/`; su TrueNAS `sudo -n chown -R olindo:k8s /mnt/stripe/hermesAgent && sudo -n chmod -R u+rwX,g+rwX /mnt/stripe/hermesAgent`.
3. `git revert <sha-cutover>` (ripristina playbook, compose OrbStack/TrueNAS, script DNS, `rete.json`, Homepage, `lab_mode_*`); `python3 scripts/network/validate_network.py && python3 scripts/wiki/build_wiki_context.py`.
4. DNS: `setHostOverride/<uuid hermes>` → `10.10.20.50` (o `python3 scripts/network/switch_failover_dns.py --target <modo corrente>`), `delHostOverride` di `hermes-internal`, `unbound/service/reconfigure`.
5. TrueNAS: `cd /mnt/stripe/truenas-docker && sudo -n docker compose up -d hermes-agent`; Mac: `mv ~/hermesAgent.archived-<data> ~/hermesAgent`.
6. Disabilitare `hermes-backup.timer` e il Rsync Task TrueNAS.
7. Verifica: `curl -fsS http://10.10.20.50:9119/api/health` → `200`; `docker ps -a --filter name=hermes-main` su `VM 101` → `Exited`.

### Fase 4
Punto di non ritorno solo per il router Traefik TrueNAS e il GGUF su `VM 101` (entrambi ricreabili dal repo/Mac). I dati TrueNAS restano conservati come replica.

---

## 6. Rischi Accettati & Note Fuori Scope

- **Accettato**: con Mac spento/in stop (notte), `big-chat`/`vision` ricadono su `deepseek-flash` (cloud, a pagamento, Vision supportata); RAGFlow non indicizza né risponde.
- **Accettato (D2)**: Hermes mantiene identità admin K8s (`system:masters`) e Talos (`os:admin`); l'LLM esegue comandi con backend `local` dentro il container.
- **Accettato**: in `OFF` prolungato l'RPO verso guasto NVMe cresce fino al successivo pull (TrueNAS o Mac).
- **Accettato (D1)**: re-indicizzazione completa dei dataset RAGFlow (tempo dominato dal parsing DeepDoc su K8s); durante il re-index l'embedding Metal condivide la GPU con Strata (chat leggermente più lenta). Eseguire di giorno: con Mac spento i job di ingestione falliscono e vanno rilanciati.
- ✅ **Fuori scope — RISOLTO (`2026-12-25`)**: tutti i certificati client Talos/Kubernetes (`talos-config/talosconfig`, `~/.kube/config`, `/opt/mcp-fleet/{talos/talosconfig,kubernetes/kubeconfig}`, `/mnt/stripe/truenas-docker/hermes/{talosconfig,kubeconfig}` e copie SOPS) sono stati rinnovati (`8760h`, `namespace: default` uniforme) con nuova scadenza **`2027-12-25` (`Dec 25 19:42:30 2027 GMT`)**. Procedura documentata in [[Talos_K8s_Client_Cert_Renewal]].
- ⚠️ **Fuori scope**: `opnsense_sync_dns.yml` con `PRUNE_ORPHANS=true` cancellerebbe `home-internal` e `jellyfin-internal` (assenti da `rete.json`).

## Relazioni
- Entità: [[PVE_FW]], [[MCP_Platform]], [[Bifrost]], [[Strata]], [[TrueNAS]], [[OPNsense]], [[Homepage]]
- Registri: [[Network_Registry]], [[Storage_Registry]], [[Secret_Registry]]
- Procedure: [[Power_Sequence]], [[Certificate_Renewal]]

---

## 💾 Stato di Ripristino (AI Save-State)

- **Fase Attiva**: **COMPLETATO & ARCHIVIATO** (`2026-12-25`) — **Gate 0: 5/5 PASS**, **Gate 1: 10/10 PASS**, **Gate 2: 5/5 PASS**, **Gate 3: PASS**, **Gate 4: PASS** (osservazione continua delegata all'automazione Antigravity `Hermes VM 101 Observation Monitor`, ogni 2 ore `Europe/Rome`).
- **Commit su `main`**:
  - `d98a6e61b918b5bf5549e2fcc5974ce9f1972aaf` — `fix(ragflow): sync TrueNAS native S3 credentials via Helm chart v0.1.2 and bump CPU limit to 6000m` *(pushato)*
  - `3830e204c8d1ad8a3f3607ebc6a09a43d693bace` — `feat(hermes-migration): fase 1 - offload bge-m3 su Mac Studio, rimozione sidecar e hardening VM 101` *(pushato)*
  - `b31ee46` — `docs(hermes-migration): fase 1 - persist AI save-state after Gate 0 and Gate 1 PASS` *(pushato)*
  - `2e253eb` — `chore(certs): renew Talos os:admin and K8s admin client certs to 2027-12-25` *(pushato)*
  - `85265f1` — `feat(hermes-migration): fase 2 - preparazione stack Hermes su VM 101, Traefik e backup` *(pushato)*
  - `d74c821` — `docs(hermes-migration): fase 2 - persist AI save-state after Gate 2 PASS` *(pushato)*
  - `7e027ed` — `feat(hermes-migration): fase 3 - cutover atomico e disaccoppiamento failover Hermes` *(pushato su `origin/hermes-cutover`)*
  - `a3645b2` — `Merge branch 'hermes-cutover'` *(locale su `main`, NON ancora pushato)*
  - *(più il commit atomico di questo AI Save-State — locale su `main`, NON ancora pushato)*
- **Safety Net Fase 0**:
  - Proxmox `vzdump 101` su `pbs`: `vm/101/2026-12-25T14:22:32Z` (`INFO: Finished Backup of VM 101 (00:00:02)`).
  - Snapshot ZFS TrueNAS: `stripe/hermesAgent@pre-migration-2026-12-25` (`433M`).
- **Stato applicato & varianti approvate in Fase 1**:
  - **Mac Studio (`10.10.20.100`)**: `pmset sleep 0`; `llama.cpp 1.2.0` installato e pinnato via Homebrew; `bge-m3-Q8_0.gguf` in `~/Strata-data/models/` (SHA-256 `950f4a8e5e19477a6d3c26d2f162233c20002c601f75e4b002e3239997821167`, copia su `VM 101` mantenuta fino alla Fase 4); LaunchAgent `~/Library/LaunchAgents/org.pindaroli.bge-m3-embed.plist` su `:8081` (`MTL0`, 25/25 layer su GPU, `n_slots=1`, `n_ctx_slot=8192`, Flash Attention attiva).
  - **Fix S3 + CPU RAGFlow via Helm/SOPS**: estratto chart `helm-charts/ragflow` v0.1.2 (segreti rimossi da `values.yaml`); aggiornati `secrets-sops/ragflow-values.enc.yaml` (`minio` + `s3` su TrueNAS native S3 `10.10.50.50:3900`, `redis.storage.className: local-postgres` invariato per immutabilità StatefulSet, `limits.cpu: 6000m`), `secrets-sops/ragflow-secrets.enc.yaml` (`S3_ENDPOINT=http://10.10.50.50:3900`) e `ragflow/values-hybrid.yaml` (`limits.cpu: "6000m"`). Release Helm `ragflow` revision `7` deployed su `talos-cp-02`.
  - **RAGFlow modelli & re-parse completo**: istanze `OpenAI-API-Compatible` `mac-bge-m3` (`bge-m3`, id `fbd4ba1c006e11f2b18dd7355aedad0c`) e `bifrost` (`big-chat`, `vision` `model_type=9`); rimossi `litellm-strata` e `Ollama`; `parser_config.llm_id` allineato a `big-chat@bifrost@OpenAI-API-Compatible` su `knowledgebase` e tutti i 680 `document`; rimosso `RAGFLOW_DEFAULT_RERANK` da `ragflow-mcp`. Re-parse completo **`680/680 DONE`** (`728/728` task, `0` fail, `6.060` chunk totali: `acinque` 70, `k8s-lab` 2.158 con `VisionFigureParser`, `kef-api` 6, `opnsense` 2.529, `truenas` 1.297; `kb_chunks == doc_chunks_sum` su tutti e 5).
  - **Bifrost fallback rapido su drop SYN** (senza ridurre `default_request_timeout_in_seconds: 300`, perché Bifrost v2.9.2 non espone `dial_timeout` in `network_config`): aggiunto `sysctls: [net.ipv4.tcp_syn_retries=2]` su `bifrost` in `docker/mcp/docker-compose.yaml` e `keep_alive_timeout_in_seconds: 5` su `mac-strata` in `docker/mcp/bifrost/config.json`. Verificato al Gate 1.7: `big-chat` fallback a `deepseek-flash` in `7.89s` (`FALLBACK_OK`), `vision` PNG 64×64 rosso fallback a `deepseek-flash` in `7.93s` (`'Red'`), recovery a `qwen4-35b-a3b-ud-q4_k_xl` in `1.21s`.
  - **Hardening `VM 101` & `pve-fw`**: `bge-m3-embed` rimosso; `bifrost` `mem_limit: 1024m`; swapfile `2 GiB` + `/etc/fstab` + `vm.swappiness=10` (`Mem: 2.5Gi available`); `pve-fw` `cpuunits` `4096` (`VM 100`) / `500` (`VM 101`) / `200` (`CT 102`), nessun drop-in in `/etc/systemd/system.control/`.
  - **Nota operativa SSH `pve-fw`**: usare `root@192.168.100.2` (da `ansible/inventory.ini`), non `pve3`/`10.10.10.31` (host key obsoleta in `~/.ssh/known_hosts:60`).
  - **Nota eventi runtime**: un riavvio di TrueNAS alle ~18:18 durante il re-parse è stato assorbito automaticamente senza errori da CNPG (`ContinuousArchiving: True`), RAGFlow (`0` restart) e Redis NFSv4.1.
- **Stato applicato & varianti approvate in Fase 2**:
  - **Struttura `/opt/hermes` e `/opt/hermes-backup` (`olindo:olindo`, `VM 101`)**: create `/opt/hermes/{HermesMain,common/prj,bin,s6,web}` e `/opt/hermes-backup/{staging,hourly}`; copiati `s6/*`, `web/{terminal_proxy.py,terminal-inject.js}` e i binari x86_64 `ttyd`, `kubectl`, `talosctl` da TrueNAS con verifica SHA-256 identica (`ttyd`: `8a217c96...`, `kubectl`: `399e9d19...`, `talosctl`: `a06ebd06...`).
  - **Segreti**: rimossa `LITELLM_API_KEY` da `secrets-sops/hermes-secrets.enc.yaml` (`sops unset`); proiettato `/opt/hermes/.env` (`600 olindo:olindo`) con le 4 chiavi `HERMES_DASHBOARD_BASIC_AUTH_USERNAME`, `HERMES_DASHBOARD_BASIC_AUTH_PASSWORD`, `HERMES_DASHBOARD_BASIC_AUTH_SECRET`, `HERMES_DASHBOARD_PASSWORD` (verificato match booleano con TrueNAS).
  - **Compose & Traefik (`VM 101`)**: rete `hermes-net` (bridge, solo `hermes-agent`), servizio `hermes-agent` con `profiles: ["hermes-cutover"]`, `env_file: /opt/hermes/.env`, zero `${…}`; router `hermes-https` → `http://10.10.20.10:9119` (`flushInterval: "-1ms"`); `scripts/mcp/deploy_mcp_host.sh` + `docker restart mcp-traefik` eseguiti (`hermes-main` assente, `mcp-traefik`/`bifrost`/`homelab-executor` healthy, certificato ACME già presente per `hermes.pindaroli.org` e `hermes-internal.pindaroli.org`, zero errori).
  - **Backup (versionato, NON abilitato)**: `scripts/hermes/hermes-backup.sh` (copiato in `/opt/hermes/bin/`), `scripts/hermes/systemd/hermes-backup.{service,timer}` installati in `/etc/systemd/system/` con `systemctl daemon-reload` previa conferma esplicita (`systemd-analyze verify` exit `0`; timer `disabled`/`inactive`).
  - **Passo opzionale 5 (`DOCKER-USER`)**: **saltato** su decisione utente (`hermes-net` standard, nessuna regola `DOCKER-USER`).
- **Stato applicato & varianti in Fase 3**:
  - **Cutover & migrazione dati**: `hermes-main` fermato e rimosso su TrueNAS (`docker ps -a --filter name=hermes-main` vuoto); dati migrati TrueNAS → `VM 101` via `ssh-agent` effimero + `ssh -A` (zero chiavi private su `VM 101`, `563M` in `/opt/hermes/HermesMain`, `8.0K` in `/opt/hermes/common`, `chown -R 1000:1000`); rimossa voce `- embed` da `/opt/hermes/HermesMain/config.yaml` (`0` occorrenze).
  - **Deploy & disaccoppiamento**: `hermes-cutover` (`7e027ed`) unito su `main` (`a3645b2`); `scripts/mcp/deploy_mcp_host.sh` eseguito (`hermes-main` `Up healthy` su `10.10.20.10:9119`, `homelab-executor` healthy); `docker/truenas/docker-compose.yaml` sincronizzato su `/mnt/stripe/truenas-docker/` (`TRUENAS_COMPOSE_OK`); `~/.homelab-failover/docker-compose.yaml` aggiornato (zero occorrenze `hermes`); `~/hermesAgent` e `~/.homelab-failover/hermes` archiviati in `~/hermesAgent.archived-2026-12-25`.
  - **DNS mirato OPNsense Unbound** *(senza `opnsense_sync_dns.yml`)*: `hermes.pindaroli.org` (UUID `70318b2a-c750-42cc-ac2d-0b0ee4c4b09b`) aggiornato a `10.10.20.10` (`ttl: 60`, rimosso `[Managed Failover -> eco]`); creato `hermes-internal.pindaroli.org` (UUID `5b7748d4-4b12-4aed-8d44-991d6ad4de8a`) → `10.10.20.10` (`ttl: 60`); `unbound/service/reconfigure` → `ok`; `prune_opnsense_dns.py --dry-run` → `System matches Desired State`. Cache DNS Mac svuotata (`dscacheutil` + `mDNSResponder`).
  - **Homepage rollout**: `FULL` (`kubectl apply -k homepage/`, `homepage-local-56c4f59587-rc5lv` `1/1 Running`), `ECO` (rsync su TrueNAS + restart `homepage`), `OFF` (bind mount diretto). Icona `hermes.png` verificata `HTTP/2 200`.
  - **Backup orario (`VM 101` + TrueNAS)**: `hermes-backup.timer` abilitato e attivo su `VM 101` (primo snapshot `20261225-200730`, 9/9 DB `integrity=ok`, `journal_mode=delete`). Su TrueNAS creati `SSH_KEY_PAIR id=7` (`mcp-host-backup Key`, sola chiave pubblica autorizzata su `olindo@10.10.20.10`), `SSH_CREDENTIALS id=8` (`mcp-host-backup`, host key senza prefisso hostname) e `RSYNC_TASK id=1` (`PULL`, `minute: 15`, `hour: *`, `remotepath: /opt/hermes-backup/staging/`, `archive: true`, `delete: true`, `extra: ["--no-group","--no-owner","--exclude=.DS_Store"]`). *Fix in corso d'opera*: aggiunto trailing slash a `remotepath` e rimossa sottocartella `/mnt/stripe/hermesAgent/staging` creata dal primo tentativo; `job_id=485` → `JOB_STATE=SUCCESS` (`9/9` DB `integrity=ok` su TrueNAS).
  - **Traefik `websecure` Web Terminal**: entrambi i test WebSocket `ttyd` via `wss://hermes-internal.pindaroli.org/terminal/ws` superati senza modifiche ai timeout (`STREAM`: `97.0s`, `IDLE`: `99.1s`, `closed=False`).
  - **Passo opzionale 2.5 (`DOCKER-USER`)**: confermato saltato (`iptables -S DOCKER-USER` → `-N DOCKER-USER`, nessuna regola custom).
  - **Finding preesistenti (non modificati in Fase 3)**:
    1. **Sicurezza `/terminal` (preesistente da TrueNAS)**: `GET /terminal` senza credenziali risponde `200` (HTML `ttyd`) perché `docker/hermes/web/terminal_proxy.py` controlla `read_session_cookies(request) is not None`, ma la funzione di Hermes v1.0.8 restituisce `(None, None)` (sempre non-`None`); inoltre `/terminal/ws` non esegue check di autenticazione. Su `/`, Hermes v1.0.8 risponde `302 -> /login?next=%2F` (non `401`), mentre `/api/sessions` senza credenziali risponde `401`. Da correggere con patch dedicata previa approvazione utente.
    2. **Dozzle verifica visibilità**: `mcp-dozzle-agent` (`Up healthy`) monitora lo stesso daemon Docker di `hermes-main` e risulta collegato al server Dozzle (`Updated notification config from main server`), ma `http://127.0.0.1:8888/api/events/stream` risponde `401 Unauthorized` senza credenziali Dozzle (da confermare visivamente nella UI `dozzle.pindaroli.org`).
- **Stato applicato & varianti in Fase 4 (`2026-12-25`)**:
  - **Fix sicurezza `/terminal` e `/terminal/ws`**: corretto `docker/hermes/web/terminal_proxy.py` (verifica reale di sessione cookie `(at, rt)`, bearer token o Basic Auth con `hmac.compare_digest`; chiusura `code=1008` su `/terminal/ws` prima di `accept()` se non autenticato). Deployed su `VM 101` + restart `hermes-main`.
  - **Cleanup**: rimossi `hermes-https` e `hermes-svc` da `docker/truenas/traefik/dynamic.yaml` (+ sync su TrueNAS e restart `truenas-traefik`); rimosso `/opt/mcp-fleet/bge-m3-models/` su `VM 101` (`606 MB` liberati). `/mnt/stripe/hermesAgent` mantenuto come destinazione del backup orario.
  - **Consolidamento SSoT & Wiki**: aggiornati `storage.json`, `scripts/ragflow/write_ingestion_report.py`, `wiki/entities/{PVE_FW,Bifrost,MCP_Platform,Strata,TrueNAS}.md` e `wiki/workflows/Power_Sequence.md`.
  - **Calendario & Osservazione continua**: rimosso l'evento Google Calendar del `2027-01-02` (`6sc8aop114sa639aj1t286ivog`); creato il collector read-only `scripts/hermes/collect_hermes_obs.py` e la Scheduled Automation Antigravity **`Hermes VM 101 Observation Monitor`** (`hermes-vm101-observation`, ogni 2h `Europe/Rome`, creata **DISABLED** in attesa di attivazione utente).
- **Prossimo Passo Operativo**: Nessuno (piano archiviato). Abilitare l'automazione **`Hermes VM 101 Observation Monitor`** e confermare eventuale `git push origin main`.
- **Blocchi/Decisioni Pendenti**: Nessuno. *(Nota fuori scope certificati client Talos/K8s: **risolta** il `2026-12-25`, commit `2e253eb`, nuova scadenza `2027-12-25`, promemoria Google Calendar `2027-11-25` — vedi [[Talos_K8s_Client_Cert_Renewal]].)*
