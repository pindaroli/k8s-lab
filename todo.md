# 🚨 Incidenti Attivi
<!-- Sezione gestita automaticamente da scripts/wiki/sync_todo.py (SSoT: wiki/incidents/) -->
<!-- BEGIN:AUTO-INCIDENTS -->
- 🔴 **[P1]** INC-2026-12-22: Reset Hardware Ricorrenti su TrueNAS (AMD Data Fabric Sync Flood 0x08000800) [[2026-12-22-truenas-amd-data-fabric-sync-flood-reboots]] *(2026-12-22)*
<!-- END:AUTO-INCIDENTS -->

# 🗺️ Piani Aperti
<!-- Sezione gestita automaticamente da scripts/wiki/sync_todo.py (SSoT: wiki/plans/) -->
<!-- BEGIN:AUTO-PLANS -->
- 🟢 **[ACTIVE]** Migrazione Prowlarr (Hotio + PostgreSQL CNPG) & FlareSolverr su talos-fw (tier=h24) [[prowlarr-flaresolverr-h24-talos-fw]] *(2026-12-31)*
- 🟢 **[ACTIVE]** VictoriaLogs Full-Stack Observability (K8s + Hub & Spoke Vector H24 + MCP) [[victorialogs-full-stack]] *(2026-12-30)*
- 🟢 **[ACTIVE]** arrstack-mcp v0.3.0 — Filtri nativi e metadati qBittorrent [[arrstack-mcp-qbt-filter-enrichment]] *(2026-12-27)*
- 📝 **[DRAFT]** Refactoring Alerting Telegram su Supergruppo con Topic Dedicati [[telegram-topic-supergroup-alerting-refactoring]] *(2026-10-26)* — `[0/5]`
<!-- END:AUTO-PLANS -->

---

# 📝 Task Standalone / Backlog Rapido
> Sezione manuale per task veloci senza piano dedicato in `wiki/plans/`.
> Non inserire riferimenti `[[slug]]` a piani o incidenti `archived` (bloccato dal pre-commit `sync-todo`).

## [ ] Rimozione automazione residua categoria `lidarr` da `webhook-normalizer` (post-piano `qb-fw-off-staging-drain`)
- [ ] A valle del completamento del piano `qb-fw-off-staging-drain`, rimuovere la voce inutilizzata `lidarr` (`/app/normalize.sh` -> `/media/music`) da `/app/categories.yaml` (via `ConfigMap` in `helm-charts/webhook-normalizer` o nuova release di `ghcr.io/pindaroli/custom-normalizer`) e dal fallback cablato in `/app/webhook_server.py`, lasciando su `webhook-normalizer` le sole categorie `video-filebot`, `lidarr-classical` e `autobrr-classical`.
- [ ] Verificare con `curl -X POST .../hooks/normalize -d "path=/tmp/test&category=lidarr"` che la risposta sia `Category 'lidarr' ignored (no normalization configured)`.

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

## Hardening Resilienza Bare-Metal (DeepSearch Insights)

### [ ] Networking L2 & Kube-VIP (Anti-Phantom VIP)
- [ ] Controllare e disabilitare `macfilter=0` sulle interfacce di rete (net0) delle VM Talos su Proxmox (PVE1, PVE3).
- [ ] Aggiungere env vars a kube-vip per persistenza ARP: `vip_preserve_on_leadership_loss=true`, `vip_arpRate=6000`.

### [ ] Ottimizzazione CNPG & Ingress
- [ ] Creare PodDisruptionBudget (PDB) per `postgres-main` con `maxUnavailable: 1`.
- [ ] Valutare impostazione `failoverDelay: 0` nella spec del Cluster CNPG per failover immediato.
- [ ] Implementare regole di "Retry" sull'Ingress Traefik per mascherare i drop TCP (5-10s) durante il failover L2 del VIP.

## Maintenance & Monitoring

### [ ] Studio e Risoluzione Dipendenza Incrociata NFS (TrueNAS ↔ PBS/PVE1)
  > **Contesto**: Durante lo shutdown del rack del 29/06/2026, lo spegnimento di TrueNAS (`VM 1100`) prima di PBS (`LXC 1400`) ha causato lo stato `Ds` (`rpc_wait_bit_killable`) dei processi legati a NFS (come `lxc-start` per il container 1400 e client dell'host PVE1). Questo ha reso impossibile l'arresto di PBS, mandando in timeout infinito `pct stop` per l'impossibilità del kernel di contattare il server NFS spento (con interfaccia di rete virtuale veth del container già disattivata).
  > **Risoluzione temporanea necessaria**:
  > 1. Avvio forzato di TrueNAS (`qm start 1100`) per rendere nuovamente disponibile il server NFS.
  > 2. Unmount lazy (`umount -f -l`) di tutte le share NFS su PVE1 (`backup-proxmox`, `games`, `truenas-media`).
  > 3. Sblocco automatico dei processi del kernel e completamento di `pct stop 1400`.
  > **Obiettivo**: Studiare e implementare una soluzione strutturale per disattivare/smontare automaticamente e in modo pulito le share NFS (es. tramite script di pre-shutdown Proxmox, autofs con timeout aggressivi, o systemd mount units robuste) prima che TrueNAS venga arrestato, prevenendo hang di sistema e dipendenze bloccanti in cascata.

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

## 💿 Workload Futuro: Integrazione MakeMKV
- [ ] **⚠️ B. Il Task MakeMKV**: Configurare un pod per la conversione automatizzata ISO/DVD in MKV agganciato a Tdarr o come servizio standalone.

## 🛠️ Automazione Declarativa Storage (TrueNAS GitOps)
- [ ] **Configurazione Automatica TrueNAS**: Progettare ed implementare un meccanismo (es. playbook Ansible o script basato sulle API di TrueNAS SCALE) per allineare ed applicare dichiarativamente i dataset ZFS e le esportazioni NFS/SMB definiti nel file `storage.json` direttamente su TrueNAS.
- [ ] **Re-ingegnerizzazione Sincronizzazione via Ansible**: Re-ingegnerizzare le procedure di sincronizzazione dello storage (attualmente basate su `sync_storage.py` ed expect script) all'interno di playbook Ansible per garantire idempotenza ed una gestione unificata e dichiarativa degli share NFS e dei mountpoint Proxmox/K8s.

## [ ] Valutare Filtro Server-Side su Bitmagnet (`minSeeders`, `videoCodecs`)
- [ ] Discutere e valutare se implementare il filtraggio reale lato server per `bitmagnet_complex_search` in `arrstack-mcp` (attualmente applicato client-side perché lo schema GraphQL di Bitmagnet `v0.10.1` non espone filtri per `seeders`/`minSeeders` né `videoCodec` in `TorrentContentSearchQueryInput` / `TorrentContentFacetsInput`).
  > **Note**: L'unica alternativa per filtrare davvero lato server sarebbe interrogare direttamente il DB Postgres di Bitmagnet (`bitmagnet-postgres`) o verificare se esista una sintassi di filtro in `queryString` (comunque non tipizzata nello schema GraphQL). Da discutere prima di qualsiasi implementazione.

## [ ] Piano separato: Autenticazione Bifrost `:4000/mcp` in LAN & poteri del profilo Hermes `default`
- [ ] Bifrost espone `/mcp` senza autenticazione dalla LAN (`enforce_auth_on_inference: false`; Hermes `default` si collega senza credenziali): chiunque in VLAN 20 può invocare `truenas` (`shutdown_system`, `delete_dataset`), `talos`, `opnsense`.
- [ ] Valutare virtual key / header auth Bifrost per tutti i client MCP e la riduzione dei poteri del profilo Hermes `default` (Bifrost `*`, `kubectl`/`talosctl` admin, terminale). Rischio residuo documentato nel piano archiviato `hermes-truenas-sync-flood-monitor` (§6).

## [ ] Drill Restore VM L4 (`GB4-L4`) su `pve-fw` (post-upgrade 32 GB RAM)
- [ ] Prerequisito: upgrade fisico RAM su `pve-fw` da 16 GB (attuali `15745 MB`, ~`3041 MB` disponibili) a 32 GB.
- [ ] `qmrestore` dell'ultimo archivio `/zfs-sata/vzdump/dump/vzdump-qemu-101-*.vma.zst` su VMID temporaneo con `--net0 ...,link_down=1` e `--onboot 0` **prima** di `qm start`.
- [ ] Verifica in-guest via `qm guest exec`: avvio `dockerd`/flotta, `PRAGMA integrity_check` sui DB SQLite, SHA-256 contro `/opt/hermes/dist/telegram-ro`, `hermes -p telegram-ro cron list` (job in pausa).
- [ ] Distruzione VM temporanea solo dopo conferma esplicita. (Residuo del piano archiviato `hermes-truenas-agentic-diagnostics`.)
