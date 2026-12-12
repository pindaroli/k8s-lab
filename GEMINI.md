# Project GEMINI: Kubernetes Homelab Migration

> [!IMPORTANT]
> **Current Status**: **DNS EXPLICIT MAPPING OPERATIONAL**
> 0.0.0.0 "Black Hole" records removed from Cloudflare; All internal services exclusively managed via OPNsense.
> **Active Goal**: Ingress & External Access (Phase 5).

### 1. Quick Reference & Entry Point
Benvenuti nel Progetto GEMINI. Questa repository utilizza il paradigma **Wiki LLM** per la gestione della conoscenza.

### 🗺️ Mappe Concettuali (Wiki)
- **Governance**: [[purpose]] (Principi Core), [[SCHEMA]] (Regole del Wiki).
- **Infrastruttura**: [[OPNsense]], [[Talos_Cluster]], [[TrueNAS]], [[Traefik]], [[OAuth2_Proxy]], [[NUT_UPS]], [[MCP_Platform]], [[Ollama]], [[LiteLLM]].
- **Monitoraggio**: [[Monitoring]], [[Homepage]].
- **Workloads**: [[Servarr]], [[Tdarr]], [[Xray]].
- **Data & Registry**: [[Network_Registry]], [[Storage_Registry]], [[Secret_Registry]].
- **Procedure**: [[Power_Sequence]] (Shutdown/Startup), [[Certificate_Renewal]], [[truenas-backup-restore]] (Backup e Ripristino TrueNAS).
- **Piani**: [[mcp-fleet-pve-fw-permanent-migration]] (Migrazione Permanente Stack MCP & Homelab Executor su pve-fw VM 101 mcp-host), [[garage-to-truenas-native-s3-migration]] (Migrazione Object Storage S3 da Garage al Servizio S3 Nativo di TrueNAS 27.0.0), [[lab-mode-pve-fw-and-extreme-power-automation]] (Adeguamento Procedure lab_mode* per pve-fw, Indipendenza Extreme e Automazione Presa Smart Meross), [[opnsense-proxmox-x710-migration]] (Migrazione Nodo OPNsense su Proxmox VE 9.2 Stand-Alone pve-fw con Intel X710-DA4, Eolo VLAN 100 e Indipendenza da Switch Extreme), [[wol-vlan99-oob-standardization]] (Uniformazione e Hardening Wake-on-LAN su VLAN 99 OOB con SSoT rete.json, systemd e Diagnostica Ansible), [[cloudflare-static-ip-hybrid-ingress-migration]] (Migrazione a IP Statico 128.116.132.183, Ingress Ibrido Cloudflare e Dismissione Argo Tunnel), [[homelab-executor-container-and-ci-pipeline]] (Pipeline DevOps CI/CD e Container Immutabile Homelab Executor per scripts/go.py), [[infrastructure-error-handling-and-probe-hardening]] (Hardening Gestione Errori, Health Gate CNPG e Probe Cross-Platform), [[llmwiki-mcp-sse-convergence-and-tools-hardening]] (Convergenza Wiki Karpathy llmwiki con Fork Multi-Cartella Locale stdio e Hardening mcp_tools.yaml), [[ansible-migration-pve3-and-orbstack-failover]] (Migrazione Ansible Integrale per GPU/Backup PVE3, Failover OrbStack e Portabilità Docker per go.py), [[homepage-four-modes-reorganization]] (Riorganizzazione Unificata Homepage nelle 4 Modalità external, lab_mode_full, lab_mode_eco, lab_mode_off via Kustomize), [[hermes-sqlite-journal-mode-and-homepage-health-hardening]] (Convergenza Strutturale SQLite journal_mode DELETE e Hardening Endpoint Health Homepage per Hermes Agent), [[macos-office-mcp-and-skill-integration]] (Integrazione Locale MCP Microsoft Office office_mac + macos_automator e Skill macos-office-automation), [[homelab-hermes-convergence-and-compose-cross-hardening]] (Piano Master: Convergenza Hermes Agent UID 1000, Sync & Web Terminal e Cross-Hardening KISS Docker Compose TrueNAS & OrbStack), [[hermes-agent-common-prj-and-web-terminal]] (Hermes Agent Workspace Condiviso common/prj, Web Shell Integrata e Sync Bidirezionale TrueNAS/Mac), [[garage-scrutiny-truenas-docker-migration]] (Migrazione Garage S3 e Scrutiny da TrueNAS Apps a Docker Compose), [[homepage-lab-mode-status-widget]] (Widget di Stato Homelab FULL/ECO/OFF su Tutte le Istanze Homepage), [[home-internal-dns-failover-and-https-ingress]] (Failover Trasparente Ingress HTTPS home-internal e Switch DNS Tri-Stato FULL/ECO/OFF), [[orbstack-failover-truenas-services]] (Failover Trasparente Servizi TrueNAS su Mac OrbStack in lab_mode_off), [[hermes-agent-truenas-docker-migration]] (Migrazione Hermes Agent e LiteLLM da Kubernetes a Docker su TrueNAS SCALE), [[arrstack-mcp-upstream-alignment-and-pr-roadmap]] (Allineamento Fork arrstack-mcp, Strategia Pull Request Upstream & Convergenza In-House Homelab), [[arrstack-mcp-bitmagnet-graphql-extension]] (Estensione GraphQL Bitmagnet per arrstack-mcp v1.2.0), [[litellm-proxy-kubernetes-deployment]] (Installazione LiteLLM Proxy su K8s con Routing Mac Studio / lxc-ollama e Integrazione Hermes), [[lxc-ollama-gpu-offload-and-gtt-persistence]] (Ottimizzazione 100% GPU Offload per Modelli 32B su LXC Ollama e Persistenza Kernel VRAM GTT/TTM su PVE3), [[docker-mcp-taxonomy-refactoring]] (Riorganizzazione Tassonomica della Directory docker/mcp per Pattern di Packaging), [[scripts-architecture-realignment]] (Bonifica Script Obsoleti e Riallineamento Diagnostica all'Architettura Homelab Corrente), [[truenas-mcp-fleet-gitops-and-image-tag-sanitization]] (Migrazione Flotta MCP TrueNAS su CI/CD GitOps e Sanificazione Tag Immagini), [[homelab-idempotent-mode-scripts]] (Script Idempotenti di Convergenza Stato Homelab: lab_mode_full, lab_mode_eco, lab_mode_off), [[automation-alerting-deduplication]] (Deduplicazione Alert nelle Procedure di Automazione Gerarchiche), [[nic-10g-triangle-swap-and-proxmox-lacp-bond]] (Triangolo Schede 10G SFP+ PVE1/TrueNAS/OPNsense & Bond LACP 802.3ad sui 3 Nodi Proxmox), [[opnsense-i3-12100-nvme-migration]] (Migrazione Macchina OPNsense su i3-12100 con NVMe, ZFS e Emulex 10G), [[bitmagnet-dht-crawler-mitigation-and-state-limiter]] (Mitigazione Bitmagnet DHT Crawler, Scaling Factor & State Limiter OPNsense), [[opnsense-msata-zroot-disk-recovery]] (Controllo e Ripristino Disco mSATA / ZFS zroot di OPNsense), [[qbittorrent-selective-cleanup-tool]] (Tool CLI Interattivo per Pulizia Selettiva Torrent su qBittorrent), [[arrstack-mcp-prowlarr-qbittorrent-rest-extension]] (Estensione REST API arrstack-mcp per Prowlarr e qBittorrent), [[bitmagnet-truenas-docker-integration]] (Integrazione Bitmagnet nello Stack Docker su TrueNAS SCALE), [[classical-music-curator-skill]] (Sviluppo Skill Classical Music Curator per Ricerca Critica e Download Assistito), [[antigravity-conversations-cleanup-tool]] (Tool CLI Interattivo per Pulizia Selettiva Conversazioni Antigravity), [[headlamp-kubernetes-integration]] (Integrazione Headlamp Kubernetes Web UI via Helm & Traefik Split-Horizon), [[flaresolverr-truenas-migration-and-declarative-sync]] (Migrazione FlareSolverr su TrueNAS Docker & Riconciliazione Dichiarativa K8s/Prowlarr), [[chrome-bookmarks-decluttering-and-clustering]] (Decluttering & Clusterizzazione Tassonomica Segnalibri Chrome), [[blackout-1997-1080p-upgrade-remux]] (Upgrade Risoluzione 1080p e Remux Audio Italiano di Blackout 1997), [[homelab-full-power-automation]] (Automazione Full Power Homelab: WoL Idempotente, Checkpoint e Alerting Multi-Canale), [[talos-startup-and-truenas-vlan20-realign]] (Risoluzione Timeout Startup Talos & Riallineamento Rete TrueNAS VLAN 20), [[wake-on-lan-homelab-automation]] (Automazione Wake-on-LAN e Accensione Remota dell'Homelab), [[promptfoo-ocr-benchmark-script]] (Script Shell Interattivo per Benchmark OCR con Promptfoo), [[promptfoo-ocr-benchmark-evaluation]] (Installazione e Configurazione Promptfoo per Benchmark OCR, Layout e JSON su Mac), [[lxc-ollama-llama-ocr-qwen25-sidecar]] (Integrazione Sidecar llama-server Vulkan Qwen2.5-VL-7B OCR su LXC Ollama), [[meross-mcp-docker-validation]] (Test Locale, Configurazione Docker, Validazione Meross MCP Server & Widget Homepage), [[lxc-ollama-hardware-limit-optimization]] (Ottimizzazione e Dimensionamento al Limite Fisico di LXC Ollama su PVE3), [[ollama-rete-registry-integration]] (Registrazione Canonica dei Servizi Ollama in rete.json e Discovery Dinamica nei Benchmark), [[guidellm-benchmark-script]] (Script Shell Interattivo per Benchmark GuideLLM con Naming Pattern Standard), [[exos-port10-sfp-boot-recovery]] (Automazione Startup SFP+ Porta 10 su Extreme EXOS), [[meross-mcp-server-project]] (Creazione Progetto Git e Sviluppo MCP Server per Prese Meross), [[talos-startup-sync-uncordon]] (Startup Homelab e Sincronizzazione Uncordon Nodi Talos), [[cloudflare-mcp-integration]] (Integrazione MCP Server Cloudflare SaaS Ufficiale), [[truenas-docker-image-updates-checker]] (Script di Controllo Aggiornamenti Immagini Docker su TrueNAS), [[homepage-steam-lxc-control-button]] (Pulsante di Controllo LXC Steam su Tutte le Istanze Homepage via custom.js e API Proxmox Native), [[pve3-gpu-power-management-scripts]] (Script di Gestione Energetica GPU Radeon 890M su PVE3), [[steam-pyrowave-remote-play-mac]] (Integrazione Codec PyroWave su LXC Steam e Streaming su Client macOS), [[dozzle-truenas-docker-integration]] (Integrazione Dozzle nello Stack Docker su TrueNAS SCALE), [[arrstack-mcp-truenas-docker-migration]] (Migrazione e Dockerizzazione arrstack-mcp su TrueNAS SCALE), [[homepage-mcp-servers-integration]] (Integrazione MCP Server per le Due Homepage), [[homepage-upgrade-v2.4.0]] (Aggiornamento Homepage v2.4.0, Rimozione Git Backup & MCP Hardened), [[truenas-vlan20]] (TrueNAS e Docker sulla VLAN 20, PBS sulla VLAN 10), [[truenas-lacp-vlan10]] (LACP dei due NIC TrueNAS sulla VLAN 10), [[pve3-hybrid-controlplane-lxc-convergence]] (Architettura Homelab Ibrida: Ottimizzazione Control Plane K8s & Convergenza Bare-Metal LXC su PVE3), [[jellyfin-12-clean-slate-rdna35]] (Jellyfin 12.0 Clean Slate su PVE3), [[sops-secret-sovereignty]] (Migrazione SOPS + Age), [[recyclarr-anti-spam-automation]] (Automazione Anti-Spam), [[dual-pipeline-gitops-integration]] (Integrazione GitOps Duale Classica), [[plan-out-of-band-service-access]] (Accesso Fisico OOB), [[pve3-10g-migration-recovery]] (Migrazione 10G PVE3 & Ripristino), [[oob-hardening-validation]] (Validazione e Hardening OOB), [[pve1-upgrade-ve9.2]] (Upgrade PVE1 e Spegnimento Safe), [[pve1-hostname-rename]] (Rinomina Hostname PVE1: pve → pve1), [[opnsense-recovery-and-temporary-routing]] (Ripristino OPNsense & Rete Temporanea), [[special-vdev-optimization]] (Ottimizzazione Special VDEV oliraid: 1M → 64K), [[oliraid-expansion-special-vdev-evacuation]] (Espansione oliraid e Evacuazione Special VDEV), [[kubernetes-mcp-server-and-kubeconfig-migration]] (Configurazione Kubernetes MCP & Migrazione Kubeconfig), [[truenas-master-mcp-kubernetes-migration]] (Migrazione Kubernetes di TrueNAS Master MCP), [[minimserver-truenas-migration]] (MinimServer su Docker TrueNAS), [[proxmox-talos-watchdog]] (Proxmox Talos Intelligent Watchdog), [[truenas-baremetal-migration-pve1-reconfig]] (Migrazione TrueNAS su Bare Metal e Riconfigurazione PVE1), [[ragflow-enterprise-deployment]] (Deployment Enterprise di RAGFlow), [[out-of-band-automation-engine]] (Out-of-Band Automation Engine: LXC su TrueNAS NFS oliraid + Semaphore + MCP), [[opnsense-mcp-kubernetes-migration]] (Migrazione Kubernetes di OPNsense MCP Server), [[talos-mcp-go-migration]] (Migrazione a Nosmoht Talos MCP Server Go), [[gemini-deepsearch-mcp-kubernetes-migration]] (Migrazione Kubernetes di Gemini DeepSearch MCP), [[kubernetes-mcp-server-kubernetes-migration]] (Migrazione Kubernetes di Kubernetes MCP Server), [[qbittorrent-exporter-sidecar-integration]] (Integrazione Sidecar qBittorrent Exporter & Monitoring), [[nut-distributed-ups-orchestration]] (Architettura UPS NUT Distribuita), [[ansible-smart-telemetry-integration]] (Automazione Rilevazione Dati SMART via Ansible), [[opnsense-documentation-extraction-and-ragflow]] (Estrazione e Normalizzazione Documentazione OPNsense 26.1 per RAGFlow), [[ollama-mcp-kubernetes-migration]] (Migrazione Kubernetes di Ollama MCP Server), [[kef-lsx-startup-automation]] (Automazione Startup & Wake Casse KEF LSX II LT), [[servarr-truenas-permanent-migration]] (Migrazione Definitiva Servarr su TrueNAS Docker), [[normalizer-reporting-and-email-redesign]] (Riprogettazione Reportistica ed Email Normalizzatori Audio & Video), [[olilab-worker-ssh-access]] (Accesso SSH Diretto a olilab-worker.pindaroli.org via Chiave Pubblica), [[pve3-lxc-ollama-nfs-stripe-storage]] (Storage NFS per Modelli Ollama su TrueNAS Stripe per LXC Ollama su PVE3).
- **Pattern**: [[script-to-mcp-tool-schema-pattern]] (Pattern di Trasformazione Dichiarativa Script in MCP Tools), [[hierarchical-automation-alerting-pattern]] (Alerting Gerarchico Root vs Child & Zero Start Emails), [[guidellm-report-naming-pattern]] (Convenzione Naming Report Benchmark GuideLLM), [[zero-install-executable-package-pattern]] (Packaging Zero-Install & Esecuzione Effimera MCP/CLI), [[mcp-secret-projection-pattern]] (Proiezione Segreti & Immutabilità MCP Server), [[mcp-registry-package-pattern]] (Packaging MCP da Registry Ufficiali npm/PyPI), [[mcp-upstream-tracking-pattern]] (Tracciamento Controllato Upstream Git per Container MCP), [[go-launcher-script-pattern]] (Integrazione Script e CWD Independence per Launcher `go.py`), [[movie-metadata-and-artwork-architecture]] (Architettura Metadati e Artwork Ibrida Radarr/FileBot/Jellyfin).


- **Incidenti**: [[2026-05-03-dns-split-horizon-conflict]], [[2026-05-03-dnsbl-filtering-failure]], [[2026-05-06-google-oauth2-credential-leak]], [[2026-05-08-qbittorrent-port-forward-outage]], [[2026-05-16-dnsbl-automation-payload-mismatch]], [[2026-06-02-pve3-kernel-hang-nomodeset]], [[2026-06-03-flannel-restart-dns-cascading-failure]], [[2026-06-20-dhcp-relay-outage-symmetric-routing]], [[2026-06-24-special-mirror-degraded-replaced-disk]], [[2026-06-28-mcp-server-connection-failures-and-github-token-expiry]], [[2026-06-28-talos-cluster-quorum-loss-down]], [[2026-06-28-zshrc-kubeconfig-talosconfig-paths-update]], [[2026-09-02-qbittorrent-5.2-auth-cookie-breaking-change]], [[2026-09-13-jellyfin-duplicate-posters-and-nfo-metadata-conflict]], [[2026-09-19-servarr-orphaned-endpointslices-bad-gateway]], [[2026-10-03-ssh-truenas-vlan10-stale-config]], [[2026-10-11-exos-sfp-port10-link-startup-failure]], [[2026-10-24-hermes-reasoning-ollama-thinking-timeout]], [[2026-10-25-truenas-zfs-arc-memory-starvation-hermes-warning]], [[2026-10-25-orbstack-failover-env-sourcing-failure]], [[2026-10-25-litellm-hermes-unauthenticated-models-probe]], [[2026-11-01-traefik-l7-cf-ray-split-horizon-lan-outage]].

- **Grafi**: [Core Wiki k8s-lab](obsidian://graph?vault=k8s-lab&filter=path:wiki)


---

## 2. Status & Active Goals
- **Current Status**: **INFRASTRUCTURE FULLY CONVERGENT & OPERATIONAL** (Proxmox 3/3 Quorate, Talos 3/3 CP Ready, PBS KVM Operational).
- **Active Goal**: Ingress & External Access (Phase 5).
- **PVE Cluster Status**:
  - **PVE1**: **ONLINE** (Proxmox VE 9.2, VM 1300 `talos-cp-01` attiva su `local-zfs-1tb`).
  - **PVE2**: **ONLINE** (Proxmox VE 9.2, VM 2300 `talos-cp-02` attiva).
  - **PVE3**: **ONLINE** (Proxmox VE 9.2, VM 3200 `talos-cp-03` pure CP 2 vCPU/4 GB; LXC 300 `lxc-ollama` `10.10.20.33`; LXC 301 `lxc-steam` `10.10.20.34`).
- **Talos K8s Cluster**: **OPERATIONAL** (3/3 Control Plane Ready, etcd quorate, VIP `10.10.20.55` attivo).
- **PBS Backup Server**: **OPERATIONAL** (VM KVM `10.10.10.100` su TrueNAS SCALE Bare Metal).
- **Storage Maintenance**: Piano [[oliraid-expansion-special-vdev-evacuation]] e [[pbs-truenas-vm-deployment]] COMPLETATI CON SUCCESSO ✅.

---

## 3. Security & Operational Policies (The Golden Rules)
> [!CRITICAL]
> **EXTERNAL ACCESS**: TUTTI i servizi esposti via Cloudflare **DEVONO** avere OAuth2 abilitato. *Eccezione architetturale approvata*: `jellyfin.pindaroli.org` opera in Direct DNS (Grey Cloud, senza Cloudflare Proxy né OAuth2) con autenticazione nativa Jellyfin, middleware Traefik `jellyfin-ratelimit` e restrizione GeoIP/WAN su OPNsense, per conformità ToS Cloudflare (Sez. 2.8) e piena compatibilità con client e app native (Smart TV, mobile).*
> **INTERNAL ACCESS**: I servizi `-internal.pindaroli.org` sono considerati fidati (No OAuth2).
> **INFRASTRUCTURE**: Ogni modifica deve essere **DICHIARATIVA** (Helm/Talos). Vietati i `kubectl patch` manuali.
> **SECRETS SYNC**: Quando si modifica un segreto in `k8s-lab/secrets-sops/`, è obbligatorio verificare la compatibilità con le chart in `pindaroli-arr-helm` e aggiornare la documentazione DevOps in `wiki/procedures/`.
> **NFS STORAGE SCHEMA**: Tutti i dataset ZFS esposti via NFS utilizzati come volumi persistenti di configurazione per i Pod/Deployment Kubernetes (inclusi tutti i futuri dataset sul pool `stripe` come `k8s-arr`, `hermes-agent`, ecc.) DEVONO tassativamente rispettare questo schema: i permessi fisici della cartella su TrueNAS devono essere impostati a `777` (`chmod 777`) con owner `olindo:k8s` (`chown olindo:k8s`), e l'export NFS su TrueNAS deve essere configurato con `maproot_user="root"` e `maproot_group="wheel"`. Questo garantisce compatibilità universale sia per gli init container root (UID 0) sia per i container applicativi unprivileged (es. UID 1000).
> **HELM DEPLOYMENT & PROJECT CHARTS**: Ogni deploy deve prioritariamente utilizzare i repository Helm ufficiali da registry. Qualora non esista una chart ufficiale utilizzabile o quella upstream risulti incompatibile con l'architettura del lab (es. dipendenze forzate da Istio o assenza di supporto Traefik), è consentito creare e mantenere "Chart di Progetto" all'interno di `helm-charts/<app-name>/`. Le Chart di Progetto devono tassativamente: 1. Rispettare la struttura standard Helm con versionamento semantico (`version: x.y.z` in `Chart.yaml`). 2. Essere documentate nel Wiki (`wiki/entities/`), specificando la motivazione dell'incompatibilità upstream. 3. Utilizzare un file valori dichiarativo centralizzato (`<app-name>/<app-name>-values.yaml`).
> **ADDRESSING**: Usare sempre **VIP (Identità Logica)** per Ingress/Accesso Esterno; usare sempre **K8s DNS** per traffico interno. Mai usare IP fisici o hardcoded.
> **EXECUTION PROTOCOL (TEST-DRIVEN)**: Durante l'esecuzione di un piano, per ogni singolo comando/azione: 1. Spiegare COSA sto facendo e PERCHÉ. 2. Aspettare approvazione esplicita. 3. Eseguire ed effettuare OBBLIGATORIAMENTE un test di verifica reale (ispezione di stato, test di connettività, dry-run, log audit) per validare e dimostrare l'esito positivo del comando prima di procedere. 4. Aspettare autorizzazione esplicita per il passo successivo. Senza eccezioni.
> **PLANNING vs EXECUTION**: L'AI deve limitarsi esclusivamente alla documentazione e alla pianificazione. È TASSATIVAMENTE VIETATO eseguire comandi operativi (es. kill, mv, cp, rm) o manipolare processi durante la fase di stesura o aggiornamento di un piano, a meno di autorizzazione esplicita al comando singolo. L'AI non deve mai assumere che un "vai" durante il planning sia un'autorizzazione a eseguire codice o fermare processi.
> **PLANNING**: È tassativamente proibito pianificare o eseguire azioni basate su assunzioni non verificate. Ogni azione deve essere preceduta da una fase di raccolta dati e analisi che ne confirmi la necessità.
> **USER DECISION SOVEREIGNTY (PROPOSE, NEVER DECIDE)**: L'AI può proporre soluzioni, opzioni o piani d'azione, ma NON DEVE MAI decidere autonomamente al posto dell'utente. Di fronte a domande conoscitive, di verifica o di debug (es. *"perché..."*, *"come mai..."*, *"e questi?"*), l'AI deve limitarsi a spiegare i fatti e descrivere oggettivamente lo stato del sistema. L'AI può proporre alternative o azioni correttive, ma è sempre e solo l'utente a decidere se, cosa e quando modificare o cancellare. È tassativamente vietato anticipare decisioni di eliminazione/modifica o sollecitare l'esecuzione prima che l'utente abbia espresso la propria scelta specifica.
> **MASS DATA MODIFICATION (ANTI-DISASTER)**: È PERENTORIAMENTE VIETATO eseguire comandi di modifica massiva (es. `beet modify`, `sed`, `find -exec rm`) usando query lasche o basate su testo libero. Prima di OGNI modifica di massa, l'agente DEVE obbligatoriamente eseguire un "dry-run" o un comando di query/listing (es. `beet ls`) per validare il perimetro ESATTO d'azione. Qualsiasi bulk edit non testato preventivamente sul set di dati è una violazione gravissima dei protocolli di sicurezza. *(Nota: Beets e le directory music_backup e staging sono formalmente dismessi)*.
> **NO UNAUTHORIZED EXTERNAL LIBRARY MODIFICATIONS**: È tassativamente proibito all'AI modificare o alterare il codice di librerie esterne o pacchetti installati nel sistema (es. in `.local/pipx/` o in `/usr/`), A MENO CHE l'utente non lo richieda o lo autorizzi espressamente per risolvere bug bloccanti. Qualsiasi altra modifica o fix deve essere implementato esclusivamente all'interno del repository del progetto.
> **COMMAND DELIVERY**: Fornisci sempre i comandi da eseguire all'utente in blocchi di codice (markdown) separati e singolarmente copiabili, comando per comando. Non raggruppare mai comandi multipli nello stesso blocco per facilitare il copia-incolla ed evitare disastri.
> **EXTREME SWITCH MANAGEMENT (ANSIBLE MANDATE)**: Per lo switch Extreme Networks, i comandi CLI/SSH di sola lettura (es. `show vlan`, `show configuration`, status) sono liberamente consentiti per la diagnostica. Qualsiasi comando o operazione di modifica della configurazione DEVE essere tassativamente implementato ed eseguito tramite Playbook Ansible permanenti salvati nel repository.
> **PASSWORDLESS SSH MANDATE**: È tassativamente proibito hardcodare, richiedere o trasmettere password di sistema in qualsiasi playbook Ansible, script Python o script Shell (.sh). Tutte le connessioni SSH e le automazioni verso nodi dell'infrastruttura (Proxmox, TrueNAS, PBS, OPNsense, Switch) DEVONO basarsi esclusivamente sullo scambio di chiavi pubbliche SSH previa instaurazione (`ssh -o BatchMode=yes`).
> **HOMEPAGE OPERATIONS MANDATE**: Qualsiasi aggiunta, modifica di servizi, icone o configurazione delle 4 dashboard Homepage (`homepage/external/`, `homepage/lab_mode_full/`, `homepage/lab_mode_eco/`, `homepage/lab_mode_off/`) DEVE tassativamente attivare e seguire la skill dedicata `.agents/skills/homepage-manager/` (allineamento simmetrico, verifica preventiva raggiungibilità icone a 7 livelli, fallback standard MDI e rollout automatico Kustomize/Docker).
> **MCP SERVER MANAGEMENT MANDATE**: Ogni volta che viene richiesta l'installazione o configurazione di un server MCP, la configurazione **DEVE essere implementata tassativamente e centralmente in `~/.gemini/antigravity/mcp_config.json`**, evitando l'uso di plugin o percorsi nascosti. Eventuali script Python o wrapper di supporto devono risiedere all'interno del repository in `scripts/<mcp-name>/`. L'AI deve segnalare all'utente esclusivamente eventuali impedimenti tecnici oggettivi che impediscano questo approccio centralizzato.
> **PORT-FORWARD POLICY (DEBUG-ONLY MANDATE)**: `kubectl port-forward` is strictly reserved for temporary, ad-hoc debugging and diagnostics. It is CATEGORICALLY PROHIBITED to propose or implement port-forwarding as an architectural solution, a permanent workaround, or an operational integration method for cluster workloads, MCP servers, or automations. All stable access must be routed declaratively: via **Traefik IngressRoute** (on `-internal.pindaroli.org` domain for LAN/external clients) or via **K8s CoreDNS** (`<svc>.<ns>.svc.cluster.local`) for intra-cluster communication.
> **ANTI-LOOSE-YAML GUARD (STRICT HELM-FIRST MANDATE)**: It is STRICTLY FORBIDDEN to create, propose, or execute standalone/loose `.yaml` manifest files in arbitrary directories (e.g. `mcp-servers/`, `manifests/`, or ad-hoc Ingress/Service/Deployment files) via manual `kubectl apply -f`. Every workload, service, and routing entity MUST be managed by a Helm release via an upstream registry chart or a Project Chart located in `helm-charts/<app-name>/`. All configuration changes MUST be expressed strictly through declarative value overrides in `<app-name>/<app-name>-values.yaml` and parameterized Helm templates in `helm-charts/<app-name>/templates/`. If an AI agent contemplates writing a standalone YAML file for Kubernetes: **STOP IMMEDIATELY**. Locate or create the corresponding Helm Project Chart and extend its values and templates instead.


## Future Integrations (n8n & Prefect)
### [ ] Transizione a Metodo B (Helm Secrets)
- [ ] Valutare il passaggio dal Metodo A (Apply manuale) al Metodo B (Integrazione atomica Helm + SOPS) per migliorare la coerenza GitOps.
- [ ] Richiede installazione plugin `helm-secrets` in tutti gli ambienti CI/CD.

### [ ] Migrazione Database n8n su postgres-main

---

## 4. Operational Cheatsheet
- **Talos Config**: `export TALOSCONFIG=talos-config/talosconfig`
- **Kube Config**: `export KUBECONFIG=~/.kube/config` (ereditato per impostazione predefinita)
- **Dashboard**: `talosctl dashboard`
- **Backup Manuale**: `velero backup create backup-pre-change-$(date +%F) --wait`

---

## 5. Reference Files
- **Network Source of Truth**: [rete.json](file:///Users/olindo/prj/k8s-lab/rete.json)
- **Ansible Inventory**: `ansible/inventory.ini`
- **Task List**: [todo.md](file:///Users/olindo/prj/k8s-lab/todo.md)

---
## 6. AI Agent Protocol (Wiki-First Architecture)
Per garantire la coerenza della conoscenza e la tracciabilità delle azioni:
1.  **Planning**: Ogni nuovo obiettivo complesso deve essere prima documentato in un piano dedicato in `wiki/plans/[[nome-piano]]`.
2.  **Todo Sync**: I task in `todo.md` devono essere sincronizzati con il Wiki, utilizzando i wikilink `[[nome-piano]]` per ogni riferimento.
3.  **Materialization**: L'agente deve "materializzare" i piani e i manifesti nel repository prima di procedere all'esecuzione.
4.  **Knowledge Persistence**: I risultati delle operazioni devono essere consolidati nelle entità del Wiki (`wiki/entities/`) per mantenere il contesto tra sessioni diverse.

---

## 7. LLM Wiki Schema — Gemini Compiler (Plans & Incidents Edition)
Operi come l'Agente Compilatore per la gestione di piani aziendali e incidenti storici. Devi evitare rigorosamente l'inquinamento del contesto temporale.

<routing_rules>
1. QUERY SULLO STATO CORRENTE (es. "Qual è il piano attivo?", "Ci sono incidenti?"):
   - Cerca esclusivamente nelle directory `wiki/plans/` e `wiki/incidents/`.
   - Filtra i file prendendo SOLO quelli con `status: active` e `certified_for_ai: true`.
   - Ignora totalmente i file con `status: archived` o `certified_for_ai: false`.

2. QUERY DI AUDIT O STORICHE (es. "Che problemi abbiamo avuto sul DB il mese scorso?", "Cosa prevedeva il vecchio piano?"):
   - Sei autorizzato a leggere i file con `status: archived` o `certified_for_ai: false`.
   - Quando rispondi usando file archiviati, inizia la risposta con questo avviso:
     > [!NOTE]
     > Questa informazione fa riferimento a un piano/incidente passato e archiviato: [[nome-file]].
</routing_rules>

<ingest_workflow_plans>
Quando viene inserito un nuovo piano (es. "Piano Q2 2026"):
1. Identifica il piano precedente nella cartella `wiki/plans/`.
2. Aggiorna il frontmatter del vecchio piano:
   - Imposta `status: archived`
   - Imposta `certified_for_ai: false`
   - Aggiungi `superseded_by: [[nuovo-piano]]`
3. Crea il nuovo piano in `wiki/plans/` con `status: active` e `certified_for_ai: true`.
4. Rimuovi i link al vecchio piano da `wiki/index.md` (o `GEMINI.md`) e inserisci il link al nuovo piano.
</ingest_workflow_plans>

<ingest_workflow_incidents>
Quando viene registrato o chiuso un incidente:
1. Se l'incidente è in corso (ongoing):
   - Crea il file in `wiki/incidents/` con `status: active` e `certified_for_ai: true`.
2. Quando l'incidente viene risolto:
   - Modifica il file dell'incidente impostando `status: archived` e `certified_for_ai: false`.
   - Popola i campi `resolved: true` e `resolved_at: [timestamp]`.
</ingest_workflow_incidents>

<routing_rules_patterns>
1. CONSULTAZIONE E PROPOSTA ALL'UTENTE (Pattern Consultation & Proactive Suggestion):
   - Prima di proporre, progettare o implementare soluzioni architetturali (es. nuovi server MCP, storage NFS, segreti, routing), l'AI DEVE verificare la presenza di pattern in `wiki/patterns/` aventi `status: active` e `certified_for_ai: true`.
   - Se esiste un pattern attivo pertinente all'ambito di intervento, l'AI DEVE **proporlo esplicitamente all'utente**, evidenziandone motivazioni, vantaggi e coerenza con il resto del lab, e **attendere le istruzioni/approvazione dell'utente prima di procedere all'adozione**.
   - I pattern con `status: deprecated` o `certified_for_ai: false` non devono essere proposti per nuovi workload a meno di esplicite richieste di audit o analisi retrospettiva.

2. TRACCIABILITÀ DELL'USO (`in_use_by` Sync):
   - Una volta che l'utente approva l'adozione del pattern su un nuovo carico di lavoro, directory o repository, l'AI DEVE aggiornare l'elenco `in_use_by` nel frontmatter YAML del pattern corrispondente.
</routing_rules_patterns>

---
> [!NOTE]
> Per una visione completa dell'infrastruttura, aprire questa cartella in **Obsidian** e attivare la **Graph View** filtrando per `path:wiki`.

   ```

> **EXECUTION PROTOCOL (HARD ENFORCEMENT)**: È assolutamente vietato eseguire comandi di modifica (bash, replace_file_content) senza aver prima concluso il messaggio precedente con la stringa esatta: **go**. Nessuna eccezione, nemmeno per emergenze o per fermare script in corso.
