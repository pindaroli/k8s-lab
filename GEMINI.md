# Project GEMINI: Kubernetes Homelab

Manuale operativo unico (Single Source of Truth) per l'agente in `k8s-lab`.

## 1. Fonti Canoniche di Verità (SSoT)
Non fare assunzioni su IP, nodi, VM, storage o stato del cluster: consulta sempre le SSoT reali:
- **Rete & Topologia**: [rete.json](file:///Users/olindo/prj/lab/k8s-lab/rete.json)
- **Storage ZFS & NFS**: [storage.json](file:///Users/olindo/prj/lab/k8s-lab/storage.json)
- **Ansible Inventory**: [ansible/inventory.ini](file:///Users/olindo/prj/lab/k8s-lab/ansible/inventory.ini)
- **Task List**: [todo.md](file:///Users/olindo/prj/lab/k8s-lab/todo.md)
- **Federazione Repository**: [federation.json](file:///Users/olindo/prj/lab/k8s-lab/federation.json) e indice generato [wiki/_meta/federated_index.md](file:///Users/olindo/prj/lab/k8s-lab/wiki/_meta/federated_index.md) (`wiki/_meta/` è saltato da `kb_search`; rigenerato da `scripts/wiki/sync_federation.py` e `build_wiki_context.py`)
- **Wiki (Entità, Piani, Incidenti, Pattern)**: [wiki/index.md](file:///Users/olindo/prj/lab/k8s-lab/wiki/index.md) e server MCP `llmwiki` (`kb_search`, `kb_get`, `kb_list`).
  - *Governance*: `[[purpose]]`, `[[SCHEMA]]`
  - *Core Entities*: `[[OPNsense]]`, `[[Talos_Cluster]]`, `[[TrueNAS]]`, `[[Traefik]]`, `[[OAuth2_Proxy]]`, `[[NUT_UPS]]`, `[[MCP_Platform]]`, `[[Homepage]]`, `[[Monitoring]]`, `[[Servarr]]`
  - *Registry & Procedure*: `[[Network_Registry]]`, `[[Storage_Registry]]`, `[[Secret_Registry]]`, `[[Power_Sequence]]`, `[[Certificate_Renewal]]`, `[[truenas-backup-restore]]`
- **Stato Live**: usa sempre i tool MCP dedicati (`opnsense`, `truenas-master-mcp`, `talos`, `kubernetes`, `exos`, `tuya`, `meross`).

---

## 2. Modello di Esecuzione e Sicurezza (Turbo & `/plan`)

- **Approvazione a livello di Piano/Task**: l'esecuzione autonoma (inclusa la modalità Turbo) è autorizzata a valle dell'approvazione del piano (`/plan`, `/grill-me`) o della richiesta esplicita dell'utente. Nessun gate per singolo comando.
- **Verifica Test-Driven (Obbligatoria)**: ogni modifica (file, script, ZFS, Kubernetes, Ansible, Docker) deve essere seguita da una verifica reale (ispezione di stato, query, `curl`, log audit, dry-run) per dimostrarne l'esito positivo prima di considerarla conclusa.
- **Gate su Azioni Distruttive / Alto Rischio**: prima di qualsiasi operazione irreversibile o ad alto rischio (es. `zfs destroy`, modifiche massive di dati, modifiche firewall/routing con rischio lockout, `rm -rf`, reset/reboot nodi Proxmox/Talos), fermati e chiedi conferma esplicita all'utente. Per modifiche massive esegui sempre prima un dry-run/listing del perimetro esatto.
- **User Decision Sovereignty**: davanti a domande conoscitive o diagnostiche (*"perché..."*, *"come mai..."*, *"e questi?"*), spiega oggettivamente i fatti e proponi opzioni senza decidere o modificare nulla autonomamente.
- **No Unauthorized External Library Modifications**: non modificare codice di librerie esterne o pacchetti di sistema (es. `.local/pipx/`, `/usr/`) salvo autorizzazione esplicita per bug bloccanti.

---

## 3. Golden Rules Infrastrutturali

- **External vs Internal Access**: tutti i servizi esposti via Cloudflare **DEVONO** avere OAuth2 abilitato (*eccezione approvata*: `jellyfin.pindaroli.org` in Direct DNS senza Cloudflare Proxy/OAuth2, con auth nativa, `jellyfin-ratelimit` Traefik e filtro GeoIP/WAN su OPNsense). I servizi `-internal.pindaroli.org` sono LAN-only (no OAuth2).
- **Addressing**: usa sempre **VIP** per Ingress/accesso esterno e **K8s DNS** per traffico intra-cluster. Mai IP fisici hardcoded nei manifest.
- **Anti-Loose-YAML Guard (Helm-First)**: su Kubernetes è vietato creare manifest `.yaml` isolati o eseguire `kubectl apply -f` / `kubectl patch` manuali. Ogni workload K8s deve essere gestito da una release Helm (chart upstream o Project Chart in `helm-charts/<app-name>/` con SemVer e `<app-name>/<app-name>-values.yaml`).
- **Port-Forward Policy (Debug-Only)**: `kubectl port-forward` è consentito solo per debug estemporaneo, mai come soluzione architetturale o permanente.
- **Secrets Sync (SOPS)**: gestisci i segreti in `secrets-sops/` con SOPS+Age; verifica la compatibilità con le chart in `pindaroli-arr-helm` quando modifichi segreti condivisi.
- **NFS Storage Schema**: i dataset ZFS NFS usati come volumi persistenti K8s (es. su pool `stripe`) devono avere permessi `777`, owner `olindo:k8s` ed export NFS con `maproot_user="root"` e `maproot_group="wheel"`.
- **Extreme Switch (Ansible Mandate)**: comandi CLI/SSH di sola lettura ammessi per diagnostica; ogni modifica di configurazione deve passare da Playbook Ansible salvati nel repository.
- **Passwordless SSH Mandate**: vietato hardcodare o trasmettere password in script o playbook; usa solo chiavi SSH (`ssh -o BatchMode=yes`).
- **Priorità Homebrew (`brew`)**: prima di scaricare o compilare tool su macOS, verifica se disponibili via `brew`.
- **MCP Server Management**: la configurazione client MCP è centralizzata in `~/.gemini/config/mcp_config.json` (symlinkata da `~/.gemini/antigravity/mcp_config.json`); eventuali script di supporto vanno in `scripts/<mcp-name>/`.
- **Script & Harness Governance**: segui `[[script-harness-integration-pattern]]` per wrapper `./go`, catalogo `scripts/mcp_tools.yaml` e profili `homelab-executor`; per menu e sottomenu interattivi in `./go` usa sempre `go_menus:` in `scripts/mcp_tools.yaml` (statici/parametrizzati) oppure `scripts/utils/menu.py` (`gum` + `<Esc>` back, per script dinamici); è vietato collegare Server MCP Dedicati (`opnsense`, `truenas-master-mcp`, `kubernetes`, `talos`, `arrstack-mcp`, …) a profili autonomi ristretti (es. `telegram-ro`).
- **RAGFlow Knowledge Base Policy**: usa `ragflow_retrieval_by_name` sui dataset `opnsense`, `truenas` e `k8s-lab` per manuali ufficiali, datasheet hardware, parametri OPNsense/TrueNAS e telecomando WHY EVO (citando sempre dataset e documento). Non usare RAGFlow per stato live (usa MCP) o codice Git locale.
- **Validazione & Rigenerazione Wiki/Rete**: dopo ogni modifica a `rete.json` o alla `wiki/`, esegui prima del commit:
  `python3 scripts/network/validate_network.py && python3 scripts/wiki/build_wiki_context.py`
- **Monitoring & Alerting Mode-Aware Rule**: ogni piano che aggiunge nuovi workload K8s (`Deployment`/`StatefulSet`/`DaemonSet`/`CNPG Cluster`/`CronJob`) o `VMRule` deve dichiararne esplicitamente il tier (`h24`, `eco`, `full`) tramite `nodeSelector`/tolerations coerenti e verificare nei Gate `python3 scripts/monitoring/sync_alertmanager_silences.py --mode <mode> --dry-run` (gestendo eventuali `WARNING`).

---

## 4. Operational Cheatsheet
- **Talos Config**: `export TALOSCONFIG=talos-config/talosconfig`
- **Kube Config**: `export KUBECONFIG=~/.kube/config`
- **Dashboard**: `talosctl dashboard`
- **Backup Manuale**: `velero backup create backup-pre-change-$(date +%F) --wait`

---

## 5. Flusso di Pianificazione Ibrido & Wiki-First

1. **Design & Approvazione**: usa `/grill-me` e `/plan` per chiarire requisiti e approvare il piano; usa `update_steps` e `/compact` durante l'esecuzione.
2. **Materializzazione in `wiki/plans/`**: crea un file dedicato in `wiki/plans/[[nome-piano]].md` **solo** per piani architetturali o multi-sessione; per fix o interventi singoli è sufficiente l'artifact `/plan`. Non duplicare manualmente i piani in `todo.md`: le sezioni `Incidenti Attivi` e `Piani Aperti` di `todo.md` sono auto-generate da `scripts/wiki/sync_todo.py` (invocato da `build_wiki_context.py` e dall'hook `pre-commit` `sync-todo`). Usa la sezione manuale di `todo.md` solo per task standalone senza piano.
3. **Gate di Test Bloccanti (Obbligatori)**: ogni piano (`/plan` o `wiki/plans/`) DEVE includere Gate di Test/Verifica bloccanti espliciti per ogni fase (comandi concreti e criteri oggettivi di pass/fail, in coerenza con `wiki/SCHEMA.md` §12) e un piano di rollback. Non si avanza alla fase successiva se un gate fallisce.
4. **AI Save-State (Opzionale)**: la sezione `## 💾 Stato di Ripristino (AI Save-State)` in un piano `wiki/plans/` non è più obbligatoria a ogni passo; va scritta/aggiornata **solo** su richiesta esplicita dell'utente o in caso di blocco/pausa multi-sessione.
5. **Knowledge Persistence**: a fine lavoro consolida sempre i cambiamenti stabili in `wiki/entities/`, `rete.json` e `storage.json`.

---

## 6. LLM Wiki Schema — Compiler Routing Rules

- **Query sullo stato corrente** (piani attivi, incidenti in corso): cerca in `wiki/plans/` e `wiki/incidents/` filtrando **solo** `status: active` e `certified_for_ai: true`. Ignora file archiviati.
- **Query storiche o di audit**: puoi leggere file `status: archived` / `certified_for_ai: false`, anteponendo sempre:
  `> [!NOTE] Questa informazione fa riferimento a un piano/incidente passato e archiviato: [[nome-file]].`
- **Nuovi piani / chiusura incidenti**: archivia i piani superati (`status: archived`, `certified_for_ai: false`, `superseded_by: [[nuovo-piano]]`) e chiudi gli incidenti risolti (`status: archived`, `certified_for_ai: false`, `resolved: true`, `resolved_at: <timestamp>`).
- **Pattern (`wiki/patterns/`)**: prima di progettare soluzioni architetturali, verifica pattern con `status: active` e `certified_for_ai: true`, proponili esplicitamente all'utente e, dopo l'adozione, aggiorna `in_use_by` nel frontmatter del pattern.
