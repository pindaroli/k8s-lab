# 🚨 Incidenti Attivi
<!-- Sezione gestita automaticamente da scripts/wiki/sync_todo.py (SSoT: wiki/incidents/) -->
<!-- BEGIN:AUTO-INCIDENTS -->
- 🔴 **[P1]** INC-2026-12-22: Reset Hardware Ricorrenti su TrueNAS (AMD Data Fabric Sync Flood 0x08000800) [[2026-12-22-truenas-amd-data-fabric-sync-flood-reboots]] *(2026-12-22)*
<!-- END:AUTO-INCIDENTS -->

# 🗺️ Piani Aperti
<!-- Sezione gestita automaticamente da scripts/wiki/sync_todo.py (SSoT: wiki/plans/) -->
<!-- BEGIN:AUTO-PLANS -->
- 🟢 **[ACTIVE]** Piano Operativo: Aggiornamento Progressivo degli Stack Docker (TrueNAS, MCP Fleet, OrbStack) + Allineamento K8s [[docker-stacks-progressive-upgrade]] *(2026-12-22)* — `[0/6]`
- 📝 **[DRAFT]** Refactoring Alerting Telegram su Supergruppo con Topic Dedicati [[telegram-topic-supergroup-alerting-refactoring]] *(2026-10-26)* — `[0/5]`
<!-- END:AUTO-PLANS -->

---

# 📝 Task Standalone / Backlog Rapido
> Sezione manuale per task veloci senza piano dedicato in `wiki/plans/`.
> Non inserire riferimenti `[[slug]]` a piani o incidenti `archived` (bloccato dal pre-commit `sync-todo`).

## 🚀 Pianificato: Creazione Record DNS per Indirizzi OOB (VLAN 99)
- [ ] Fase 1: Censimento e standardizzazione degli FQDN OOB in `rete.json` (`opnsense-oob`, `pve1-oob`, `pve2-oob`, `pve3-oob`, `mac-oob` su subnet `192.168.100.0/24`)
- [ ] Fase 2: Estensione del generatore DNS `ansible/playbooks/scripts/opnsense/validate_rete_dns.py` per il parsing e l'estrazione automatica delle porte di servizio OOB
- [ ] Fase 3: Esecuzione playbook Ansible `ansible/playbooks/opnsense/opnsense_sync_dns.yml` per l'applicazione degli Host Override su Unbound DNS di OPNsense
- [ ] Fase 4: Validazione test-driven della risoluzione DNS (`dig`/`ping` verso `*-oob.pindaroli.org`) e allineamento `Network_Registry.md`

## 🚀 In Corso: Script Controllo Aggiornamenti Immagini Docker su TrueNAS [[truenas-docker-image-updates-checker]]
- [x] Fase 1: Analisi e Definizione Contratti Dati (TrueNAS Docker Stack)
- [x] Fase 2: Implementazione Motore Core Python (`check_docker_registry_updates.py`)
- [ ] Fase 3: Implementazione Wrapper Shell Bash (`check_truenas_docker_updates.sh`)
- [ ] Fase 4: Test Operativo e Validazione End-to-End su TrueNAS
- [ ] Fase 5: Documentazione, Sync Todo e Rigenerazione Wiki Context

## 🚀 In Corso: Riprogettazione Reportistica ed Email Normalizzatori (Audio & Video) [[normalizer-reporting-and-email-redesign]]
- [x] Fase 1: Riprogettazione `utils.sh` & Supporto Email HTML nativo (`apprise -i html`).
- [x] Fase 2: Riprogettazione `normalize.sh` (Audio): esclusione `webhelp/`, cattura vero report SongKong `FixSongs*.html` ed estrazione metriche.
- [x] Fase 3: Riprogettazione `normalize-video.sh` (Video): cattura log FileBot AMC, generazione report HTML dedicato con TMDb ID/artwork/hardlink.
- [x] Fase 4: Validazione a caldo su TrueNAS, collaudo ricezione email Gmail e verifica allegati.
- [ ] Fase 5: Tag release `custom-normalizer:1.6.0` su GHCR e consolidamento documentale.

## 🚀 [ ] Automazione Rilevazione Dati SMART via Ansible [[ansible-smart-telemetry-integration]]
- [ ] Fase 1: Sviluppo playbook `ansible/playbooks/monitoring/collect_smart_data.yml` con scansione dinamica dischi (`smartctl --scan-open`).
- [ ] Fase 2: Estrazione e parsing JSON metriche S.M.A.R.T. per drive SATA (HDD/SSD) e NVMe su TrueNAS e nodi Proxmox.
- [ ] Fase 3: Logica di valutazione soglie critiche (settori riallocati, pending, temperatura, usura NVMe) e generazione report unificato.
- [ ] Fase 4: Integrazione opzionale per inoltro telemetrie verso Scrutiny (InfluxDB) o esecuzione via Semaphore (`ansible-engine`).

## 🚀 [ ] Out-of-Band Automation Engine: LXC su TrueNAS NFS (`oliraid`) + Semaphore + MCP Gateway [[out-of-band-automation-engine]]
### [ ] PARTE 1: PIANO PRINCIPALE (Parent Plan)
- [ ] Fase 1: Creazione dataset TrueNAS `oliraid/pve-shared-lxc` (ZFS Special VDEV 64K, recordsize 64K, atime=off, xattr=sa, lz4), export NFS e registrazione `truenas-nfs` su Proxmox VE.
- [ ] Fase 2: Provisioning LXC 200 (`ansible-engine`) unprivileged con nesting su storage `truenas-nfs`, IP `10.10.10.60/24`, registrazione su Proxmox HA Manager.
- [ ] Fase 3: Hardening LXC, creazione utente `semaphore`, virtualenv `/opt/ansible-runtime/venv`, collezioni Ansible e chiavi SSH passwordless.
- [ ] Fase 4: Installazione binario Semaphore, configurazione BoltDB `/opt/semaphore/database.bolt`, systemd service e primo avvio.
- [ ] Fase 5: Collaudo, acceptance test (verifica I/O Special VDEV SSD, test migrazione HA `pct migrate 200 pve2 --restart`), aggiornamento `rete.json` e `storage.json`.

### [ ] PARTE 2: SOTTOPIANO SPECIFICO (K8s MCP Gateway — Modello 3 Agile)
- [ ] Sottofase 1: Implementazione FastMCP in `scripts/semaphore-mcp/server.py`.
- [ ] Sottofase 2: Provisioning secret SOPS `semaphore-mcp-credentials` in `mcp-system`.
- [ ] Sottofase 3: Estensione `helm-charts/mcp-gateway` (ConfigMap mount `server.py`, bump versione semantica `Chart.yaml`, deploy `helm upgrade`).
- [ ] Sottofase 4: Esposizione Traefik IngressRoute `https://semaphore-mcp-internal.pindaroli.org/mcp` e configurazione client `mcp_config.json`.
- [ ] Sottofase 5: Validazione end-to-end e test del workflow agile (modifica codice -> reload in 2s).

## 🚀 [ ] Sincronizzazione & Allineamento TrueNAS NFS con storage.json [[truenas-storage-json-sync]]
- [x] Analizzare discrepanze e duplicazioni tra TrueNAS e `storage.json`.
- [ ] Riconciliare e snellire `storage.json` come Source of Truth per rimuovere duplicazioni e disallineamenti.
- [ ] Sviluppare Playbook Ansible per allineare ed applicare dichiarativamente le share NFS su TrueNAS da `storage.json` via REST API v2 (`/api/v2.0/sharing/nfs`).
- [ ] Verificare conformità permessi e maproot (`chmod 777`, `olindo:k8s`, `maproot_user="root"`, `maproot_group="wheel"`).

## [ ] Rivedere User e Pass PostgreSQL dei DB vari
- [ ] Mappare tutti i DB su `postgres-main` (es. autobrr, n8n, ecc.).
- [ ] Verificare ed eventualmente modificare la sicurezza delle credenziali (molte password coincidono con l'username/db_name).
- [ ] Assicurarsi che i nuovi secret siano cifrati via SOPS.

## [ ] Bonifica Database & Ruolo orfano lidarr_classic su postgres-main
- [ ] Identificare il pod primario di `postgres-main` nel namespace `cnpg-system`.
- [ ] Verificare l'assenza di dati/tabelle: `\c lidarr_classic` -> `\dt`.
- [ ] Eseguire l'eliminazione controllata: `DROP DATABASE IF EXISTS lidarr_classic;` e `DROP ROLE IF EXISTS lidarr_classic;`.
- [ ] Validare con `\l` e `\du` che non vi siano residui orfani.

## Vaultwarden Deployment (PAUSED)

### [ ] Deployment Vaultwarden nel Cluster K8s
- [ ] **Prerequisito manuale (TrueNAS)**: Creare dataset ZFS `stripe/k8s-vaultwarden` + NFS export verso `10.10.10.0/24` e `10.10.20.0/24`.
- [ ] Aggiungere ruolo `vaultwarden` in `postgres/cluster.yaml` (sezione `managed.roles`) e creare `vaultwarden/vaultwarden-db.yaml`.
- [ ] Creare `vaultwarden/namespace.yaml` e `vaultwarden/vaultwarden-pvc.yaml` (StorageClass: `csi-nfs-stripe-arr-conf`, 10Gi).
- [ ] Generare `ADMIN_TOKEN` (bcrypt) e `DATABASE_URL`, cifrare con SOPS → `secrets-sops/vaultwarden-secrets.enc.yaml`.
- [ ] Creare `vaultwarden/vaultwarden-deployment.yaml` + `vaultwarden/vaultwarden-service.yaml`.
- [ ] Creare `vaultwarden/vaultwarden-ingressroute.yaml` (TLS wildcard `pindaroli-wildcard-tls`, no OAuth2).
- [ ] Aggiornare `rete.json`: aggiungere `vaultwarden` e `vaultwarden-internal` agli aliases di `traefik-lb` → sync DNS: `ansible-playbook ansible/playbooks/opnsense_sync_dns.yml`.
- [ ] Aggiornare `storage.json`: aggiungere entry `k8s_vaultwarden`.
- [ ] Verifica: curl HTTPS, login browser, browser extension, admin panel `/admin`.
- [ ] Aggiungere widget Vaultwarden in Homepage.

## qBittorrent Exporter Sidecar & Monitoring

### [ ] Integrazione Sidecar qBittorrent Exporter & Scraping VictoriaMetrics [[qbittorrent-exporter-sidecar-integration]]
- [ ] **Fase 1: Analisi e Selezione Immagine Exporter (Risoluzione Bug Auth 204)**
  - [ ] Verificare il fallimento del login di `ghcr.io/martabal/qbittorrent-exporter:v1.12.1` dovuto al codice `HTTP 204 No Content` di qBittorrent 5.2.x.
  - [ ] Individuare o compilare una versione aggiornata/fork dell'exporter (o container custom) che supporti HTTP 204 e il cookie `QBT_SID_<PORT>`.
- [ ] **Fase 2: Standardizzazione nel Chart Helm (`pindaroli-arr-helm`)**
  - [ ] Verificare o estendere il template `charts/servarr/templates/qbittorrent/` con il supporto sidecar o parametrizzazione dedicata per l'exporter delle metriche.
  - [ ] Verificare l'esposizione della porta `metrics` (8090) nel Service `servarr-qbittorrent-web` e la risorsa `VMServiceScrape` (`monitoring.yaml`).
  - [ ] Incrementare la versione del chart (`Chart.yaml`) secondo SemVer.
- [ ] **Fase 3: Configurazione Cluster & GitOps (`k8s-lab`)**
  - [ ] Aggiornare `servarr/arr-values.yaml` con l'immagine corretta, secret credentials (`servarr-api-keys`), porte e configurazioni.
  - [ ] Verificare la Custom Resource `VMServiceScrape` `servarr-qbittorrent-metrics` nel namespace `arr`.
- [ ] **Fase 4: Deploy & Validazione Test-Driven**
  - [ ] Eseguire il deploy via Helm: `helm upgrade --install servarr charts/servarr -f ../k8s-lab/servarr/arr-values.yaml -n arr`.
  - [ ] Verificare che il container sidecar sia in stato Running senza errori nei log.
  - [ ] Eseguire test di scraping dell'endpoint `/metrics` da Pod interno.
  - [ ] Verificare la rilevazione del target in VictoriaMetrics (`vmagent`) e la visualizzazione su Grafana.

## Hardening Resilienza Bare-Metal (DeepSearch Insights)

### [ ] Networking L2 & Kube-VIP (Anti-Phantom VIP)
- [ ] Controllare e disabilitare `macfilter=0` sulle interfacce di rete (net0) delle VM Talos su Proxmox (PVE1, PVE3).
- [ ] Aggiungere env vars a kube-vip per persistenza ARP: `vip_preserve_on_leadership_loss=true`, `vip_arpRate=6000`.

### [ ] Ottimizzazione CNPG & Ingress
- [ ] Creare PodDisruptionBudget (PDB) per `postgres-main` con `maxUnavailable: 1`.
- [ ] Valutare impostazione `failoverDelay: 0` nella spec del Cluster CNPG per failover immediato.
- [ ] Implementare regole di "Retry" sull'Ingress Traefik per mascherare i drop TCP (5-10s) durante il failover L2 del VIP.

## Future Integrations (n8n & Prefect)
### [ ] Transizione a Metodo B (Helm Secrets)
- [ ] Valutare il passaggio dal Metodo A (Apply manuale) al Metodo B (Integrazione atomica Helm + SOPS) per migliorare la coerenza GitOps.
- [ ] Richiede l'installazione plugin `helm-secrets` in tutti gli ambienti CI/CD.

## 🔄 Migrazione Database n8n su postgres-main
- **Stato Attuale**: `n8n` utilizza SQLite all'interno di `n8n-config-pvc`.
- [ ] **Preparazione**: Creare database `n8n` e utente dedicato nel cluster `postgres-main` (CNPG).
- [ ] **Configurazione**: Aggiornare il deployment di `n8n` per puntare a `postgres-main-rw.cnpg-system.svc.cluster.local`.
- [ ] **Verifica**: Verificare la migrazione dei dati e stabilità n8n.
- [ ] **Cleanup**: Eliminare il vecchio cluster PostgreSQL locale `n8n/postgres-n8n`.
- [ ] **Monitoring**: Attivare lo scraping metriche per n8n su `postgres-main`.

### [ ] Integrazione Tdarr & Prefect (Fase 4)
- [ ] **Storage**: Definire se usare storage locale veloce (Talos nodes) o share NFS per la Transcode Cache.
- [ ] **Risorse**: Limiti CPU/Memory per i pod Tdarr-Node per evitare saturazione cluster.
- [ ] **Prefect Workflow**: Integrazione per l'attivazione nodi "on-demand" e definizione degli eventi trigger.
- [ ] **Sicurezza**: Abilitazione middleware `google-auth` per accesso esterno a Tdarr UI.

## Maintenance & Monitoring

### [ ] Studio e Risoluzione Dipendenza Incrociata NFS (TrueNAS ↔ PBS/PVE1)
  > **Contesto**: Durante lo shutdown del rack del 29/06/2026, lo spegnimento di TrueNAS (`VM 1100`) prima di PBS (`LXC 1400`) ha causato lo stato `Ds` (`rpc_wait_bit_killable`) dei processi legati a NFS (come `lxc-start` per il container 1400 e client dell'host PVE1). Questo ha reso impossibile l'arresto di PBS, mandando in timeout infinito `pct stop` per l'impossibilità del kernel di contattare il server NFS spento (con interfaccia di rete virtuale veth del container già disattivata).
  > **Risoluzione temporanea necessaria**:
  > 1. Avvio forzato di TrueNAS (`qm start 1100`) per rendere nuovamente disponibile il server NFS.
  > 2. Unmount lazy (`umount -f -l`) di tutte le share NFS su PVE1 (`backup-proxmox`, `games`, `truenas-media`).
  > 3. Sblocco automatico dei processi del kernel e completamento di `pct stop 1400`.
  > **Obiettivo**: Studiare e implementare una soluzione strutturale per disattivare/smontare automaticamente e in modo pulito le share NFS (es. tramite script di pre-shutdown Proxmox, autofs con timeout aggressivi, o systemd mount units robuste) prima che TrueNAS venga arrestato, prevenendo hang di sistema e dipendenze bloccanti in cascata.

### [ ] Migrazione Dataset di Sistema TrueNAS (ix-apps e .ix-virt) su oliraid
  > **Contesto**: Attualmente le cartelle di sistema di TrueNAS (`ix-apps` e `.ix-virt`) risiedono sul pool NVMe `stripe`. Questo "sporca" il pool ad alte prestazioni con file temporanei (cataloghi App, Docker images) che complicano inutilmente le procedure di backup e restore ricorsivo ZFS, mischiandole ai dischi essenziali (come la VM Talos). Inoltre, si verifica la **"stranezza ZFS"** dove le policy di snapshot desincronizzano le cartelle padre (es. `k8s-runner-1` ferma a Marzo) dalle cartelle figlio (es. `k8s-runner-1.block` aggiornata a Luglio), rendendo di fatto impossibili i ripristini ricorsivi completi con `-R`.
  > **Obiettivo 1**: Spostare l'App Pool e l'ambiente Virtualization di default su `oliraid`. In questo modo `stripe` rimarrà dedicato al 100% solo ed esclusivamente ai dataset ad alte prestazioni (`k8s-arr`, `qb_temp`) e ai dischi Zvol delle VM, rendendo i backup chirurgici ed esenti da errori ricorsivi.
  > **Obiettivo 2**: Investigare la retention policy degli snapshot automatici su TrueNAS per forzare l'allineamento degli snapshot gerarchici (Padre-Figlio) in modo da garantire che il flag `-R` funzioni sempre senza trovare "buchi" temporali nei dataset annidati.



### [x] 🗑️ OBSOLETO: Generalizzazione setup_postgres_dbs.sh (Dismesso a favore di CloudNativePG dichiarativo)
  > **Stato (2026-09-26)**: Lo script imperativo `setup_postgres_dbs.sh` è stato formalmente dismesso e rimosso. La gestione dei database e dei ruoli avviene esclusivamente in modo dichiarativo tramite `cluster.yaml` (`spec.managed.roles`) e secret protetti da SOPS.



### [ ] Configurazione Globale Ansible (ansible.cfg root)
  > **Contesto**: L'esecuzione dei playbook Ansible dalla root del progetto fallisce se non si specificano manualmente l'inventory e il file di password del vault.
  > **Risoluzione da applicare**: Aggiornare `ansible.cfg` nella root per mappare i percorsi di default:
  > ```ini
  > [defaults]
  > inventory = ansible/inventory.ini
  > vault_password_file = .ansible/vault_pass.txt
  > ```

### [ ] Ripristino Globale Cluster Kubernetes Talos (Post-Manutenzione PVE)
- [ ] Avviare VM 2300 (`talos-cp-02`) su PVE2.
- [ ] Verificare stato del boot di Talos ed integrazione in etcd.
- [ ] Sincronizzare e stabilizzare l'intero cluster Talos (nodi CP1, CP2, CP3 e Worker).

### [ ] Monitor Disk Usage on talos-cp-01
The disk `/var/mnt/postgres` was recently at 100%. Ensure the usage stays below 80%.
- Command: `talosctl -n 10.10.20.141 usage /var/mnt/postgres`

### [ ] Clean Up Emergency Scripts
- [ ] Delete `force-cleanup.yaml`
- [ ] Delete `force-cleanup-n8n` job (if not already deleted)

### [ ] Grafana Session Duration
Estendere la durata della sessione di login per evitare disconnessioni frequenti.
- Configurazione in `monitoring/vm-stack-values.yaml` (sezione `grafana.ini`).
- Parametri: `login_maximum_inactive_lifetime_duration` e `login_maximum_lifetime_duration`.

### [ ] Analizzare e ottimizzare lo stato di HA (High Availability) su Proxmox VE
- [x] ~~Analizzare il comportamento del cluster HA in caso di nodo offline e configurare al meglio le politiche di fencing/watchdog per evitare che le risorse (VM 2300, etc.) rimangano bloccate in stato 'error'.~~ **Risolto architetturalmente**: disabilitato HA su Proxmox per Talos. Resilienza demandata a K8s.

## 💿 Workload Futuro: Integrazione MakeMKV
- [ ] **⚠️ B. Il Task MakeMKV**: Configurare un pod per la conversione automatizzata ISO/DVD in MKV agganciato a Tdarr o come servizio standalone.

## 🛠️ Automazione Declarativa Storage (TrueNAS GitOps)
- [ ] **Configurazione Automatica TrueNAS**: Progettare ed implementare un meccanismo (es. playbook Ansible o script basato sulle API di TrueNAS SCALE) per allineare ed applicare dichiarativamente i dataset ZFS e le esportazioni NFS/SMB definiti nel file `storage.json` direttamente su TrueNAS.
- [ ] **Re-ingegnerizzazione Sincronizzazione via Ansible**: Re-ingegnerizzare le procedure di sincronizzazione dello storage (attualmente basate su `sync_storage.py` ed expect script) all'interno di playbook Ansible per garantire idempotenza ed una gestione unificata e dichiarativa degli share NFS e dei mountpoint Proxmox/K8s.

## 🚀 [ ] Integrazione Gestione Scaling App su Homepage Local via OliveTin (Iframe) [[homepage-app-scaling-buttons]]
- [ ] Fase 1: Deployment OliveTin e configurazione Webhook n8n.
- [ ] Fase 2: Aggiunta dell'Iframe OliveTin nella dashboard di Homepage.
