# 🚨 Incidenti Attivi
<!-- Sezione gestita automaticamente da scripts/wiki/sync_todo.py (SSoT: wiki/incidents/) -->
<!-- BEGIN:AUTO-INCIDENTS -->
- 🔴 **[P1]** INC-2026-12-22: Reset Hardware Ricorrenti su TrueNAS (AMD Data Fabric Sync Flood 0x08000800) [[2026-12-22-truenas-amd-data-fabric-sync-flood-reboots]] *(2026-12-22)*
<!-- END:AUTO-INCIDENTS -->

# 🗺️ Piani Aperti
<!-- Sezione gestita automaticamente da scripts/wiki/sync_todo.py (SSoT: wiki/plans/) -->
<!-- BEGIN:AUTO-PLANS -->
- 📝 **[DRAFT]** Refactoring Alerting Telegram su Supergruppo con Topic Dedicati [[telegram-topic-supergroup-alerting-refactoring]] *(2026-10-26)* — `[0/5]`
<!-- END:AUTO-PLANS -->

---

# 📝 Task Standalone / Backlog Rapido
> Sezione manuale per task veloci senza piano dedicato in `wiki/plans/`.
> Non inserire riferimenti `[[slug]]` a piani o incidenti `archived` (bloccato dal pre-commit `sync-todo`).

## [ ] Rimozione automazione residua categoria `lidarr` da `webhook-normalizer` (post-piano `qb-fw-off-staging-drain`)
- [ ] A valle del completamento del piano `qb-fw-off-staging-drain`, rimuovere la voce inutilizzata `lidarr` (`/app/normalize.sh` -> `/media/music`) da `/app/categories.yaml` (via `ConfigMap` in `helm-charts/webhook-normalizer` o nuova release di `ghcr.io/pindaroli/custom-normalizer`) e dal fallback cablato in `/app/webhook_server.py`, lasciando su `webhook-normalizer` le sole categorie `video-filebot`, `lidarr-classical` e `autobrr-classical`.
- [ ] Verificare con `curl -X POST .../hooks/normalize -d "path=/tmp/test&category=lidarr"` che la risposta sia `Category 'lidarr' ignored (no normalization configured)`.

## [ ] Rivedere User e Pass PostgreSQL dei DB vari
- [ ] Mappare tutti i DB su `postgres-main` (es. autobrr, n8n, ecc.).
- [ ] Verificare ed eventualmente modificare la sicurezza delle credenziali (molte password coincidono con l'username/db_name).
- [ ] Assicurarsi che i nuovi secret siano cifrati via SOPS.

## Hardening Resilienza Bare-Metal (DeepSearch Insights)

### [ ] Networking L2 & Kube-VIP (Anti-Phantom VIP)
- [ ] Controllare e disabilitare `macfilter=0` sulle interfacce di rete (net0) delle VM Talos su Proxmox (PVE1, PVE3).
- [ ] Aggiungere env vars a kube-vip per persistenza ARP: `vip_preserve_on_leadership_loss=true`, `vip_arpRate=6000`.

### [ ] Ottimizzazione CNPG & Ingress
- [ ] Valutare impostazione `failoverDelay: 0` nella spec del Cluster CNPG per failover immediato.
- [ ] Implementare regole di "Retry" sull'Ingress Traefik per mascherare i drop TCP (5-10s) durante il failover L2 del VIP.

## 💿 Workload Futuro: Integrazione MakeMKV
- [ ] **⚠️ B. Il Task MakeMKV**: Configurare un pod per la conversione automatizzata ISO/DVD in MKV agganciato a Tdarr o come servizio standalone.

## [ ] Valutare Filtro Server-Side su Bitmagnet (`minSeeders`, `videoCodecs`)
- [ ] Discutere e valutare se implementare il filtraggio reale lato server per `bitmagnet_complex_search` in `arrstack-mcp` (attualmente applicato client-side perché lo schema GraphQL di Bitmagnet `v0.10.1` non espone filtri per `seeders`/`minSeeders` né `videoCodec` in `TorrentContentSearchQueryInput` / `TorrentContentFacetsInput`).
  > **Note**: L'unica alternativa per filtrare davvero lato server sarebbe interrogare direttamente il DB Postgres di Bitmagnet (`bitmagnet-postgres`) o verificare se esista una sintassi di filtro in `queryString` (comunque non tipizzata nello schema GraphQL). Da discutere prima di qualsiasi implementazione.

## [ ] Piano separato: Autenticazione Bifrost `:4000/mcp` in LAN & poteri del profilo Hermes `default`
- [ ] Bifrost espone `/mcp` senza autenticazione dalla LAN (`enforce_auth_on_inference: false`; Hermes `default` si collega senza credenziali): chiunque in VLAN 20 può invocare `truenas` (`shutdown_system`, `delete_dataset`), `talos`, `opnsense`.
- [ ] Valutare virtual key / header auth Bifrost per tutti i client MCP e la riduzione dei poteri del profilo Hermes `default` (Bifrost `*`, `kubectl`/`talosctl` admin, terminale). Rischio residuo documentato nel piano archiviato `hermes-truenas-sync-flood-monitor` (§6).

## [x] Drill Restore VM L4 (`GB4-L4`) su `pve-fw` (post-upgrade 32 GB RAM) — ✅ COMPLETATO `2027-01-01`
- [x] Prerequisito: upgrade fisico RAM su `pve-fw` a 32 GB — **completato il `2026-12-30`** (2×16 GB Crucial `CT16G4DFD824A.M16FE` in `Controller0-DIMMA1`/`Controller1-DIMMB1`; verifica live `2027-01-01`: `free -h` → `Mem: 31Gi` total, `dmidecode -t memory` coerente; registrato in `rete.json` (`hardware: 32GB DDR4`) e `wiki/entities/PVE_FW.md` §1). Task ora eseguibile.
- [x] `qmrestore` dell'ultimo archivio `/zfs-sata/vzdump/dump/vzdump-qemu-101-*.vma.zst` su VMID temporaneo con `--net0 ...,link_down=1` e `--onboot 0` **prima** di `qm start`. — **Eseguito `2027-01-01`**: archivio `vzdump-qemu-101-2026_12_30-16_53_51.vma.zst` (11 GB) → VMID `9991` (`mcp-host-drill`), hardening `onboot=0` + `startup` rimosso + `net0 link_down=1` applicato prima del primo avvio. Nota: `scsi1`/`scsi2` hanno `backup=0` → non nel backup (atteso); il drill verifica il disco OS `scsi0` 50G.
- [x] Verifica in-guest via `qm guest exec`: flotta Docker **22/22 container healthy** (eccezioni da sandbox isolata: `mcp-google-contacts` in restart per DNS assente — atteso con `link_down=1`; `hermes-main` `Exited 255` perché fa bind della porta su IP `10.10.20.10` inesistente in sandbox — artefatto, non corruzione). **9/9 DB SQLite `PRAGMA quick_check → ok`** (bifrost `config.db`, ragflow `ragflow.db`, Hermes `state/projects/kanban/shared-state/response_store/runs_idempotency/cron-executions`). **SHA-256 `/opt/hermes/dist/telegram-ro` identico prod** (`fb266459…`). `hermes cron list` CLI non eseguibile in sandbox (profile loader con EPERM su `plugins/` + network isolation), ma dir `cron/` **byte-identica alla prod** tranne `ticker_heartbeat`/`ticker_last_success` (file runtime che la prod aggiorna di continuo) → integrità cron dimostrata via hash.
- [x] Distruzione VM temporanea dopo conferma esplicita utente ("vai", `2027-01-01`): `qm destroy 9991 --purge` → `exit=0`, `qm list` pulito (solo VM `100`/`101`/`104`), zero volumi `vm-9991-*` residui su `local-zfs-nvme` e `local-zfs-sata` (`pvesm list | grep 9991` → vuoto). Esito drill: **backup VM 101 verificato** — caveat: `scsi1`/`scsi2` (`backup=0`) non sono nel backup, il drill copre solo il disco OS; il backup restore `memory: 5120` (prod ora `6144`). Note backlog: `hermes-main` binda la porta su IP host `10.10.20.10` → non avviabile in restore isolati senza rete; vedi `wiki/entities/PVE_FW.md` §5. (Residuo del piano archiviato `hermes-truenas-agentic-diagnostics`.)
