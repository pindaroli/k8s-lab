---
title: "Migrazione Permanente Stack MCP & Homelab Executor su pve-fw (VM 101 mcp-host)"
date: "2026-12-12"
status: "planned"
tags:
  - "#plan"
  - "#mcp"
  - "#pve-fw"
  - "#proxmox"
  - "#docker"
  - "#traefik"
  - "#homelab-executor"
  - "#orbstack"
provenance:
  - "rete.json"
  - "wiki/entities/PVE_FW.md"
  - "wiki/entities/MCP_Platform.md"
  - "docker/mcp/docker-compose.yaml"
  - "docker/mcp/dynamic.yaml"
  - "docker/orbstack/docker-compose.yaml"
  - "scripts/network/switch_failover_dns.py"
---

# Piano Operativo: Migrazione Permanente Stack MCP & Homelab Executor su `pve-fw` (`VM 101`)

## 1. Obiettivo & Motivazione Architetturale

Spostare **permanentemente H24** l'intera flotta di **14 server MCP** + **`homelab-executor`** + **Traefik MCP Gateway dedicato** da TrueNAS SCALE (`10.10.20.50`) a una **VM Debian 13 dedicata (`VM 101` / `mcp-host`, `10.10.20.10`)** ospitata sul nodo Proxmox stand-alone **`pve-fw`** (`192.168.100.2`).

### Benefici Chiave
1. **Continuità H24 Reale (`FULL` / `ECO` / `OFF`)**: `pve-fw` rimane sempre acceso 24/7 in tutte le modalità operative del lab. Tutti i 14 MCP e `homelab-executor` diventano sempre disponibili senza dipendere da TrueNAS né dal Mac Studio.
2. **Eliminazione del Failover MCP su OrbStack**: `mcp.pindaroli.org` ed `executor.pindaroli.org` diventano record DNS statici permanenti (`10.10.20.10`). Si rimuovono i 9 container MCP duplicati e la porta `:8100` da `docker/orbstack/docker-compose.yaml`.
3. **Separazione Pulita dei Ruoli Traefik**:
   - **VM `101` (`10.10.20.10`)**: Traefik dedicato esclusivamente a MCP (`:8100` + HTTPS `:443` per `mcp.pindaroli.org`, `executor.pindaroli.org`, `executor-internal.pindaroli.org`).
   - **TrueNAS (`10.10.20.50`)**: Traefik snello dedicato esclusivamente ai servizi TrueNAS/ECO mode (`:80/:443` + `dynamic.yaml` per `home-internal`, `home`, `hermes`, `litellm`, `dozzle`, `truenas`, `jellyfin`, `qbittorrent`, `prowlarr`, `auth`), evitando doppi hop per traffico media pesante (Jellyfin 4K).
4. **Isolamento Kernel & Sicurezza su `pve-fw`**: VM KVM/QEMU dedicata (invece di LXC) con totale isolamento dal kernel dell'hypervisor firewall (`pve-fw`) e piena compatibilità con tutti i flag di hardening Docker (`read_only`, `tmpfs`, `cap_drop: ALL`, `no-new-privileges`).
5. **100% Immagini Immutabili GHCR + Backup PBS Nativo**: pubblicazione di `ghcr.io/pindaroli/tuya-mcp:0.1.0` via GitHub Actions e inclusione di VM `101` nel backup notturno su `pbs-truenas`.

---

## 2. Architettura Target

```mermaid
flowchart TD
    subgraph Clients["Client & Automazioni"]
        AG["Antigravity (Mac Studio 10.10.20.100)"]
        HP["Homepage Widgets (4 modalità)"]
        OPN_DNS["OPNsense Unbound DNS\nmcp.pindaroli.org -> 10.10.20.10\nexecutor.pindaroli.org -> 10.10.20.10"]
    end

    subgraph PVE_FW["pve-fw (Proxmox VE 9.3.1 Stand-Alone - 192.168.100.2 - H24)"]
        VM100["VM 100: OPNsense 26.7\n(6 GB RAM, order=1)\nVLAN 10/20/30/99/100"]
        subgraph VM101["VM 101: mcp-host (Debian 13 - 10.10.20.10 - 4 vCPU, 4 GB RAM, order=2)"]
            SP["mcp-socket-proxy (read-only)"]
            TR_MCP["mcp-traefik\n:8100 (MCP Gateway)\n:443 (mcp/executor HTTPS)"]
            MCPS["14 Server MCP (GHCR)\ntruenas, opnsense, talos, gemini, k8s,\nollama, kef, nowaikit, github, arrstack,\nragflow, meross, tuya, google-contacts"]
            EXEC["homelab-executor\n:2222 (SSH) + /executor"]
        end
    end

    subgraph TrueNAS["TrueNAS SCALE (10.10.20.50 - FULL/ECO)"]
        TR_TN["truenas-traefik (:80/:443)\ndynamic.yaml (home, hermes, litellm,\njellyfin, qbittorrent, prowlarr, auth)"]
    end

    subgraph OrbStack["Mac Studio OrbStack (10.10.20.100 - solo OFF)"]
        ORB_SVC["hermes, litellm, dozzle, homepage\n+ traefik HTTPS (:80/:443)\n(ZERO container MCP)"]
    end

    AG & HP -->|http://mcp.pindaroli.org:8100/*| TR_MCP
    TR_MCP --> SP
    TR_MCP --> MCPS & EXEC
    VM101 -.->|vmbr1 tag=20| VM100
```

### Specifiche Risorse `pve-fw` & VM `101`
| Risorsa | Totale `pve-fw` | VM `100` (OPNsense) | VM `101` (`mcp-host`) | Margine Libero `pve-fw` |
| :--- | :--- | :--- | :--- | :--- |
| **CPU** | i3-12100 (4C/8T) | 4 vCPU (`host`) | 4 vCPU (`host`) | Condivisione leggera (idle <5%) |
| **RAM** | 16 GB DDR4 | 6 GB | **4 GB** | ~5,3 GB (host PVE ~0,7 GB) |
| **Disco** | 476.9 GB NVMe (`local-lvm`) | 40 GB | **50 GB** (thin, `discard=on`) | ~380 GB |
| **Rete** | `vmbr1` (X710 10G VLAN-aware) | `vtnet0` trunk + `vtnet1` V100 | `virtio` su `vmbr1` **`tag=20`** (`10.10.20.10/24`) | — |
| **Avvio** | — | `onboot=1, order=1` | `onboot=1, order=2, up=20` | Attende OPNsense operativo |

---

## 3. Fasi Operative (Test-Driven, Zero-Downtime Cutover)

> [!IMPORTANT]
> La migrazione avviene **in parallelo**: la vecchia flotta su TrueNAS (`10.10.20.50`) rimane attiva fino al completamento di tutti i test su `10.10.20.10`. Lo switchover avviene con un singolo cambio DNS Unbound, garantendo rollback istantaneo in caso di anomalie.

### Fase 0 — Pubblicazione Immagine GHCR per `tuya-mcp`
Obiettivo: portare 14/14 server MCP su immagini immutabili GHCR, eliminando il `build:` locale dalla VM `101`.
1. Creare `.github/workflows/docker-tuya-mcp.yml` (sullo schema di `docker-ragflow-mcp.yml`) per compilare `docker/mcp/in-house/tuya-mcp/Dockerfile` e pubblicare `ghcr.io/pindaroli/tuya-mcp:0.1.0` (multi-arch o `linux/amd64`).
2. Committare, pushare e innescare la build (o creare tag / workflow dispatch).
3. **Verifica obbligatoria**: verificare che l'immagine `ghcr.io/pindaroli/tuya-mcp:0.1.0` sia pullabile (`docker manifest inspect ghcr.io/pindaroli/tuya-mcp:0.1.0`).

---

### Fase 1 — Provisioning VM `101` (`mcp-host`) su `pve-fw`
Obiettivo: creare la VM Debian 13 minimale su `pve-fw`, con rete statica VLAN 20, Docker CE e accesso SSH passwordless.
1. Su `pve-fw` (`ssh root@192.168.100.2`):
   - Creare VM `101` (`mcp-host`) da cloud-image Debian 13 (Trixie) o ISO minimale:
     - `4 vCPU (host)`, `4096 MB RAM`, `50G` su `local-lvm` (`virtio-scsi-single`, `discard=on`, `ssd=1`).
     - NIC singola `virtio` su `vmbr1`, `tag=20`.
     - `agent=1`, `onboot=1`, `startup=order=2,up=20`.
   - Configurare rete statica su Debian 13:
     - IP: `10.10.20.10/24`, Gateway: `10.10.20.1`, DNS: `192.168.2.254`, Search domain: `pindaroli.org`, Hostname: `mcp-host`.
   - Configurare utente `olindo` (UID `1000`, GID `1000`) con chiave pubblica SSH da Mac Studio (accesso `ssh -o BatchMode=yes olindo@10.10.20.10`) e gruppo `docker`.
   - Installare `qemu-guest-agent`, `docker-ce`, `docker-ce-cli`, `containerd.io`, `docker-compose-plugin`, `rsync`, `curl`.
   - Creare struttura directory `/opt/mcp-fleet/{acme,talos,kubernetes,secrets}` con ownership `olindo:olindo`.
2. **Verifica obbligatoria**:
   - `ssh -o BatchMode=yes olindo@10.10.20.10 'docker --version && docker compose version && ip -4 addr show'`
   - Verificare raggiungibilità dalla VM `101` verso: OPNsense (`192.168.100.1`), TrueNAS (`10.10.20.50`), Mac Studio (`10.10.20.100`), Internet (`ghcr.io`), e guest-agent attivo su `pve-fw` (`qm agent 101 ping`).

---

### Fase 2 — Preparazione Compose & Dynamic YAML Separati (Repo Git)
Obiettivo: separare pulitamente lo stack MCP+Executor (destinato a `mcp-host`) dallo stack Traefik HTTPS di TrueNAS.
1. **Stack MCP su `mcp-host` (`docker/mcp/docker-compose.yaml` + `docker/mcp/dynamic.yaml`)**:
   - Rinominare `name: mcp-fleet` (ex `truenas-mcp-fleet`).
   - Aggiornare `traefik`:
     - `user: "1000:1000"` (su Debian `olindo:olindo`).
     - Volumi locali: `/opt/mcp-fleet/acme:/acme`, `/opt/mcp-fleet/dynamic.yaml:/etc/traefik/dynamic.yaml:ro`.
     - Mantenere entrypoint `:80`, `:443`, `:8100`.
   - Ridurre `docker/mcp/dynamic.yaml` **ai soli router/service di `mcp-host`**:
     - `mcp-gateway-https` (`Host(mcp.pindaroli.org)` → `http://127.0.0.1:8100` o `http://10.10.20.10:8100`)
     - `executor-https` (`Host(executor.pindaroli.org) || Host(executor-internal.pindaroli.org)` → `http://homelab-executor:8000`)
   - Aggiornare i bind mount dei container:
     - `talos-mcp`: `/opt/mcp-fleet/talos/talosconfig:/etc/talos/talosconfig:ro`
     - `kubernetes-mcp`: `/opt/mcp-fleet/kubernetes:/app/config:ro`
     - `homelab-executor`: `/opt/mcp-fleet/secrets/host-secrets:/run/host-secrets:ro` e `/opt/mcp-fleet/secrets/host_keys:/etc/ssh/host_keys:ro`
   - Aggiornare `arrstack-mcp`:
     - `MCP_ALLOWED_HOSTS=10.10.20.10:*,mcp.pindaroli.org:*,10.10.20.50:*,127.0.0.1:*,localhost:*`
   - Aggiornare `tuya-mcp`:
     - Rimuovere blocco `build:` e usare `image: ghcr.io/pindaroli/tuya-mcp:0.1.0`.
2. **Stack Traefik Snello su TrueNAS (`docker/truenas/traefik/docker-compose.yaml` + `dynamic.yaml`)**:
   - Creare un compose leggero dedicato solo a `traefik` (`:80/:443`) + `dynamic.yaml` con tutti i router dei servizi TrueNAS/ECO (`auth-external`, `home-external`, `jellyfin-external`, `qbittorrent-external`, `prowlarr-external`, `home-internal-https`, `hermes-https`, `litellm-https`, `dozzle-https`, `truenas-gui-https`), **rimuovendo** `mcp-gateway-https`, `executor-https`, `socket-proxy` (non necessario se usa solo file provider) e la porta `:8100`.
3. **Mini-script di Deploy KISS (`scripts/mcp/deploy_mcp_host.sh`)**:
   - Script bash idempotente (~30 righe) che esegue `rsync` di `docker/mcp/docker-compose.yaml` e `docker/mcp/dynamic.yaml` verso `olindo@10.10.20.10:/opt/mcp-fleet/` e lancia `docker compose pull && docker compose up -d --remove-orphans`.
4. **Verifica obbligatoria**:
   - `docker compose -f docker/mcp/docker-compose.yaml config --quiet` (validazione sintattica)
   - `docker compose -f docker/truenas/traefik/docker-compose.yaml config --quiet`

---

### Fase 3 — Migrazione Segreti & Avvio Parallelo su VM `101` (`10.10.20.10`)
Obiettivo: copiare in sicurezza segreti e certificati da TrueNAS a VM `101` e accendere l'intera flotta in parallelo per collaudo completo.
1. Copiare da TrueNAS (`/mnt/stripe/truenas-docker/mcp/`) a VM `101` (`/opt/mcp-fleet/`) via SSH/rsync (con `chmod 600` sui file sensibili):
   - `.env`
   - `acme/acme.json` (`chmod 600`, `chown 1000:1000`)
   - `talos/talosconfig`
   - `kubernetes/` (`kubeconfig`, `config.toml`)
   - `secrets/host-secrets/` e `secrets/host_keys/`
2. Eseguire `scripts/mcp/deploy_mcp_host.sh` per fare pull delle 16 immagini (`socket-proxy`, `traefik`, 14 MCP, `homelab-executor`) e avviare lo stack su `10.10.20.10`.
3. **Verifica obbligatoria (Pre-Cutover Gate su `10.10.20.10`)**:
   - `ssh olindo@10.10.20.10 'cd /opt/mcp-fleet && docker compose ps'` → tutti i 17 container `Up (healthy)`.
   - Test HTTP/MCP diretto verso `http://10.10.20.10:8100/<prefix>/...` per tutti i 14 MCP + `http://10.10.20.10:8100/executor/health` + `http://10.10.20.10:8100/tuya/api/v1/devices/presa-ups/power`.
   - Test SSH verso `homelab-executor` su `10.10.20.10:2222`.

---

### Fase 4 — Cutover DNS Atomico su OPNsense Unbound
Obiettivo: indirizzare permanentemente tutto il traffico MCP ed Executor verso VM `101` (`10.10.20.10`).
1. Aggiornare/creare gli Host Override su OPNsense Unbound (`192.168.100.1`):
   - `mcp.pindaroli.org` → **`10.10.20.10`** (permanente H24)
   - `executor.pindaroli.org` → **`10.10.20.10`** (permanente H24)
   - `executor-internal.pindaroli.org` → **`10.10.20.10`** (permanente H24)
   - `mcp-host.pindaroli.org` → **`10.10.20.10`** (permanente H24)
2. **Verifica obbligatoria (E2E da Mac Studio)**:
   - `dig +short mcp.pindaroli.org @192.168.2.254` → `10.10.20.10`
   - Test chiamata reale MCP da Antigravity (es. `opnsense`, `truenas-master-mcp`, `tuya`, `meross`, `kef`).
   - Verifica caricamento widget Tuya/Meross su Homepage (`http://mcp.pindaroli.org:8100/tuya/...`).
   - Verifica HTTPS `https://mcp.pindaroli.org` e `https://executor.pindaroli.org/health`.

---

### Fase 5 — Disattivazione MCP su TrueNAS & Switch a Traefik Snello TrueNAS
Obiettivo: liberare RAM e porte (`:8100`, `:2222`) su TrueNAS mantenendo intatto il reverse proxy HTTPS ECO mode.
1. Su TrueNAS (`10.10.20.50`):
   - Fermare il vecchio stack in `/mnt/stripe/truenas-docker/mcp` (`docker compose down`).
   - Deployare lo stack Traefik snello (`docker/truenas/traefik/`) in `/mnt/stripe/truenas-docker/traefik/` (riutilizzando `acme/acme.json` e `.env` Cloudflare per ACME).
   - Mantenere per 7 giorni un backup archiviato (spento) della vecchia directory `/mnt/stripe/truenas-docker/mcp` prima di eventuale rimozione.
2. **Verifica obbligatoria**:
   - `curl -skI https://home-internal.pindaroli.org` / `https://hermes.pindaroli.org` / `https://litellm.pindaroli.org` → HTTP 200/302 funzionanti via TrueNAS Traefik.
   - Verificare che su TrueNAS non giri più nessun container `mcp-*` né `homelab-executor` e che la porta `8100` su `10.10.20.50` sia chiusa.

---

### Fase 6 — Pulizia OrbStack Failover & Riallineamento Script/Ansible
Obiettivo: rimuovere la duplicazione MCP da OrbStack e aggiornare tutti gli script che ancora puntavano a `10.10.20.50:8100` o switchavano `mcp.pindaroli.org`.
1. **`docker/orbstack/docker-compose.yaml`**:
   - Rimuovere i 9 servizi MCP (`opnsense-mcp`, `gemini-deepsearch-mcp`, `ollama-mcp`, `kef-mcp`, `nowaikit-mcp`, `github-mcp`, `meross-mcp`, `tuya-mcp`, `google-contacts-mcp`) e la porta `8100:8100` / entrypoint `mcp` da `traefik`.
   - Mantenere intatti: `socket-proxy`, `traefik` (`:80/:443`), `litellm`, `hermes-agent`, `dozzle`, `homepage`.
2. **`scripts/network/switch_failover_dns.py`**:
   - Rimuovere `"mcp"` dai 3 dizionari `TARGETS["full"/"eco"/"off"]["hosts"]` (così `mcp.pindaroli.org` non viene mai più toccato dallo switch DNS e resta ancorato a `10.10.20.10`).
3. **Altri script & playbook da riallineare**:
   - `scripts/network/extreme_power.py`: sostituire fallback `10.10.20.50:8100` / `10.10.20.100:8100` con `10.10.20.10:8100` (dopo `mcp.pindaroli.org:8100`).
   - `scripts/infrastructure/update_homelab_executor.sh`: puntare `MCP_HOST="10.10.20.10"` e `/opt/mcp-fleet`.
   - `scripts/infrastructure/lab_mode_status.sh` e `lab_mode_{full,eco,off}.sh`: verificare `mcp.pindaroli.org == 10.10.20.10` come componente Core H24 (assieme a `pve-fw` e OPNsense) e aggiornare i testi delle tabelle report.
   - `ansible/playbooks/infrastructure/orbstack_failover.yml`: aggiornare i path TrueNAS da `/mnt/stripe/truenas-docker/mcp/` a `/mnt/stripe/truenas-docker/traefik/` (solo `acme.json`, `dynamic.yaml`, `.env` per Traefik HTTPS).
   - `scripts/truenas/check_truenas_docker_updates.sh` & `scripts/ragflow/ingestion_stats.sh`: aggiornare i riferimenti da TrueNAS a `10.10.20.10:/opt/mcp-fleet`.
4. **Verifica obbligatoria**:
   - Eseguire `scripts/infrastructure/lab_mode_status.sh` → stato coerente e verde.
   - `docker compose -f docker/orbstack/docker-compose.yaml config --quiet` → valido senza errori.
   - `python3 -m py_compile scripts/network/switch_failover_dns.py scripts/network/extreme_power.py`.

---

### Fase 7 — Backup PBS su `pve-fw` & Aggiornamento SSoT / Wiki
Obiettivo: mettere in sicurezza la VM `101` su PBS e aggiornare tutte le fonti di verità del repository.
1. Su `pve-fw` (`192.168.100.2`):
   - Aggiungere VM `101` (`mcp-host`) al job di backup giornaliero su `pbs-truenas` (`10.10.10.100`, datastore `pbs-store`, es. ore `03:15` o incluso nel job `backup-opnsense-daily` rinominato `backup-pve-fw-daily`).
   - Eseguire un backup manuale immediato di test (`vzdump 101 --storage pbs-truenas --mode snapshot`).
2. Aggiornare le fonti canoniche:
   - `rete.json`: aggiungere nodo/VM `mcp-host` (`10.10.20.10`, `host_node: pve-fw`, `vm_id: 101`) e rimuovere alias `mcp` da `truenas`.
   - `wiki/entities/PVE_FW.md`: documentare VM `101` (`mcp-host`) tra i carichi ospitati.
   - `wiki/entities/MCP_Platform.md`: aggiornare architettura e tabella endpoint a `10.10.20.10` (`pve-fw` H24).
   - `GEMINI.md`: registrare il piano nella mappa concettuale.
3. **Verifica obbligatoria (Obbligo di Validazione Wiki/Rete)**:
   - `python3 scripts/network/validate_network.py && python3 scripts/wiki/build_wiki_context.py` → exit code `0`.

---

## 4. Strategia di Rollback

- **Fino alla Fase 4 inclusa**: rollback istantaneo (<10 secondi) ripristinando l'Host Override `mcp.pindaroli.org` → `10.10.20.50` su OPNsense Unbound, poiché lo stack TrueNAS non è ancora stato fermato.
- **Dopo la Fase 5**: per 7 giorni la directory `/mnt/stripe/truenas-docker/mcp` resta intatta su TrueNAS; basta fermare `truenas-traefik`, rilanciare il vecchio compose su TrueNAS e ripuntare Unbound a `10.10.20.50`.

---

## 💾 Stato di Ripristino (AI Save-State)
- **Fase Attiva**: Pianificazione Completata (In attesa di approvazione esecuzione Fase 0)
- **Ultima Azione Completata**: Intervista architetturale `/grill-me` completata e piano salvato in `wiki/plans/mcp-fleet-pve-fw-permanent-migration.md`
- **Prossimo Passo Operativo**: Attendere conferma utente per avviare la **Fase 0** (creazione workflow `.github/workflows/docker-tuya-mcp.yml` per pubblicare `ghcr.io/pindaroli/tuya-mcp:0.1.0`)
- **Blocchi/Decisioni Pendenti**: Nessun blocco; tutte le 5 decisioni architetturali (VM Debian 13, perimetro 14 MCP + executor + Traefik dedicato, rete VLAN 20 `10.10.20.10`, rimozione MCP da OrbStack, approccio KISS + GHCR + PBS) sono state approvate dall'utente.
