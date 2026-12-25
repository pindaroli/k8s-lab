---
title: "Piano: Disabilitazione Reversibile Antigravity Headless (CT 102 su pve-fw)"
type: plan
status: archived
certified_for_ai: false
created_at: 2026-12-25
archived_at: 2026-12-25
tags:
  - "#plan"
  - "#antigravity"
  - "#pve-fw"
  - "#lxc"
  - "#proxmox"
  - "#standby"
provenance:
  - "rete.json"
  - "wiki/entities/PVE_FW.md"
  - "wiki/plans/antigravity-headless-pve-fw-lxc.md"
  - "wiki/plans/antigravity-security-hardening-vpn.md"
---

# Piano: Disabilitazione Reversibile di Antigravity Headless (`CT 102` su `pve-fw`)

## 1. Obiettivo & Decisioni Approvate (`2026-12-25`)

Liberare risorse (RAM, vCPU, I/O e backup giornalieri) su **`pve-fw`** (`192.168.100.2`) arrestando in modo pulito e reversibile il container LXC **`102` (`antigravity`, `10.10.20.11`)**, preservando integralmente configurazioni, rootfs, firewall e integrazioni così da consentire la riattivazione in ~30 secondi.

### Decisioni Confermate dall'Utente
1. **Card Homepage (`homepage/*/services.yaml`)**: **lasciate intatte** (puntano a `https://antigravity.google.com` senza healthcheck su `10.10.20.11`, quindi non generano errori).
2. **RAM liberata su `pve-fw`**: **mantenuta come margine libero sull'hypervisor** (`+4 GiB` di budget su `15 GiB` usabili), senza riallocarla a `VM 101` (`mcp-host`).

### Stato Attuale e Budget Risorse su `pve-fw`
Hardware: Intel Core i3-12100 (4C/8T), `15 GiB` RAM usabili (`12 GiB` usati / `3.2 GiB` disponibili prima dello stop).

| Guest | Tipo | Stato Attuale | vCPU | RAM Allocata | Avvio | Azione |
| :--- | :--- | :---: | :---: | :---: | :---: | :--- |
| **`VM 100` (`opnsense`)** | VM | `running` | 4 | `6 GiB` | `onboot=1`, `order=1` | Intoccata |
| **`VM 101` (`mcp-host`)** | VM | `running` | 4 | `5 GiB` | `onboot=1`, `order=2` | Intoccata |
| **`CT 102` (`antigravity`)** | LXC | `running` | 2 | `4 GiB` (+`2 GiB` swap) | `onboot=1`, `order=3` | **Stop + `onboot=0`** |

- **Consumo `CT 102` pre-stop (idle)**: ~`143 MiB` RAM + `20 MiB` swap + ~`250 MiB` cache (**~`400 MiB` reali** su `pve-fw`, poiché un LXC non pre-alloca RAM), `1.97 GiB` su `25 GiB` LVM-thin (`local-lvm:vm-102-disk-0`), 11 unit `systemd` di sistema + `antigravity-cli-daemon.service` utente.
- **Risorse liberate post-stop**: ~`400 MiB` di RAM fisica immediata + eliminazione del **tetto di picco da `4 GiB` RAM / `2 GiB` swap / `2 vCPU`** (budget allocato max su `pve-fw` da **`15 GiB`** a **`11 GiB`**).

---

## 2. Perimetro: Cosa Disabilitiamo vs Cosa Preserviamo

| Componente | Azione | Motivazione |
| :--- | :---: | :--- |
| **`CT 102` (`antigravity`) su `pve-fw`** | **Stop + `onboot=0`** | Libera 100% di RAM/CPU/I/O; rootfs `25 GiB` (`1.97 GiB` usati) e configurazione `/etc/pve/lxc/102.conf` restano intatti. |
| **Job PBS `backup-antigravity-daily`** (`/etc/pve/jobs.cfg`) | **Ultimo backup "golden" → `enabled 0`** | Conserva uno stato pulito su PBS evitando backup giornalieri superflui di un CT fermo. |
| **Proxmox Firewall `/etc/pve/firewall/102.fw`** | **Preservato intatto** | Nessun impatto a CT spento; alla riaccensione l'isolamento L3/egress allow-list è già attivo. |
| **Servizi interni CT (`antigravity-cli-daemon.service`, `linger`, config MCP/skills)** | **Preservati intatti** | Alla riaccensione di `CT 102` il daemon `agy remote-control` riparte automaticamente senza riconfigurazione. |
| **`mcp-traefik :8101` (`docker/mcp/docker-compose.yaml`, `dynamic.yaml`)** | **Preservato intatto** | Semplice listener/router dentro `mcp-traefik` già attivo su `VM 101`, consumo risorse ≈ 0; protetto da `ipAllowList: 10.10.20.11/32`. |
| **DNS Unbound (`antigravity.pindaroli.org`), `ansible/inventory.ini`, `scripts/antigravity/sync-lxc-config.sh`** | **Preservati intatti** | Consumo risorse = 0; pronti per riattivazione immediata. *(Nota: `antigravity` resta nel gruppo `[lxc]` di `inventory.ini`; un eventuale `ansible all -m ping` lo segnalerà `UNREACHABLE` finché spento.)* |
| **Card Homepage** (`homepage/*/services.yaml`) | **Preservate intatte** | Scelta utente confermata; nessun healthcheck su `10.10.20.11`. |
| **SSoT (`rete.json`, `wiki/entities/PVE_FW.md`)** | **Aggiornamento stato** | Documenta `CT 102` come `standby` (`stopped`, `onboot=0`). |

---

## 3. Fasi Operative e Gate di Verifica (Test-Driven)

> [!IMPORTANT]
> Ogni fase prevede un **Gate bloccante**: non si avanza alla fase successiva se la verifica fallisce.

### Fase 0 — Pre-Flight PBS (Read-Only)
- [x] Verificare che lo storage `pbs` sia online (richiesto dalla Fase 1; non disponibile in Lab Mode `OFF`):
  ```bash
  ssh -o BatchMode=yes root@192.168.100.2 "pvesm status --storage pbs"
  ```
- **Gate 0 (BLOCCANTE)**: lo stato di `pbs` risulta `active`.

### Fase 1 — Backup pre-spegnimento su PBS
- [x] Eseguire un ultimo backup consistente prima dello stop:
  ```bash
  ssh -o BatchMode=yes root@192.168.100.2 "vzdump 102 --storage pbs --mode snapshot --notes-template 'pre-standby-{{guestname}}'"
  ```
- **Gate 1 (BLOCCANTE)**: exit code `0` e presenza di `INFO: Finished Backup of VM 102` nell'output.

### Fase 2 — Stop grazioso di `CT 102` e disabilitazione avvio automatico
- [x] Arrestare il container e impostare `onboot=0`:
  ```bash
  ssh -o BatchMode=yes root@192.168.100.2 "pct shutdown 102 --timeout 60 && pct set 102 --onboot 0"
  ```
- **Gate 2 (BLOCCANTE)**:
  ```bash
  ssh -o BatchMode=yes root@192.168.100.2 "pct status 102; pct config 102 | grep -E '^(onboot|memory|net0|rootfs):'; free -h; qm status 100; qm status 101"
  ```
  - `pct status 102` → `status: stopped`.
  - `pct config 102` → `onboot: 0`, con `memory: 4096`, `net0` (`firewall=1`) e `rootfs` inalterati.
  - `VM 100` (`opnsense`) e `VM 101` (`mcp-host`) entrambi `status: running`.

### Fase 3 — Pausa del job di backup giornaliero `backup-antigravity-daily`
- [x] Disabilitare (senza eliminare) il job dedicato in `/etc/pve/jobs.cfg` su `pve-fw`:
  ```bash
  ssh -o BatchMode=yes root@192.168.100.2 "pvesh set /cluster/backup/backup-antigravity-daily --enabled 0"
  ```
- **Gate 3 (BLOCCANTE)**:
  ```bash
  ssh -o BatchMode=yes root@192.168.100.2 "pvesh get /cluster/backup/backup-antigravity-daily --output-format json-pretty"
  ```
  - `enabled` risulta `0`; gli altri job (`backup-opnsense-daily`, `backup-mcp-host-daily`) risultano ancora `enabled: 1`.
  - *(Scelta KISS: il job globale `e46da171-7d43-4a08-a0fd-d3bff02f4316` delle `02:00` con `all: 1` resta invariato; su un CT fermo PBS deduplica a costo trascurabile ~1–2s / ~0 byte.)*

### Fase 4 — Allineamento SSoT (`rete.json` e `wiki/entities/PVE_FW.md`)
- [x] Aggiornare il nodo `antigravity` in `rete.json` aggiungendo `"status": "standby"` e annotando nelle `notes` che `CT 102` è fermo con `onboot=0` (configurazione preservata).
- [x] Aggiornare `wiki/entities/PVE_FW.md` indicando `CT 102` in standby (`onboot=0`, backup giornaliero in pausa).
- [x] Validare e rigenerare il contesto wiki:
  ```bash
  python3 scripts/network/validate_network.py && python3 scripts/wiki/build_wiki_context.py
  ```
- **Gate 4 (BLOCCANTE)**: entrambi gli script terminano con exit code `0` senza errori.

---

## 4. Procedura di Riattivazione Rapida (Rollback / Resume)

Per riattivare Antigravity Headless in qualsiasi momento (tempo stimato: **~30 secondi**):

```bash
# 1. Riabilita boot automatico e avvia CT 102 su pve-fw
ssh -o BatchMode=yes root@192.168.100.2 "pct set 102 --onboot 1 && pct start 102"

# 2. Riattiva il job di backup giornaliero PBS
ssh -o BatchMode=yes root@192.168.100.2 "pvesh set /cluster/backup/backup-antigravity-daily --enabled 1"

# 3. Verifica daemon remote-control e stato auth OAuth
ssh -o BatchMode=yes olindo@10.10.20.11 "agy login --status && agy remote-control status"

# 4. (Opzionale) Allinea repo Git e skills/regole/MCP dal Mac Studio se modificati nel frattempo
ssh -o BatchMode=yes olindo@10.10.20.11 "git -C /home/olindo/prj/k8s-lab pull --ff-only && git -C /home/olindo/prj/pindaroli-arr-helm pull --ff-only"
./scripts/antigravity/sync-lxc-config.sh

# 5. Riallinea SSoT (rimuovere status: "standby" in rete.json e aggiornare wiki/entities/PVE_FW.md)
python3 scripts/network/validate_network.py && python3 scripts/wiki/build_wiki_context.py
```

> [!NOTE]
> - Con `pct shutdown 102`, l'istanza `pve-fw-antigravity` resta registrata su `https://antigravity.google.com` come *offline* e torna *online* automaticamente al `pct start 102`.
> - Se `CT 102` rimane spento per un periodo prolungato (settimane/mesi), il token OAuth Google potrebbe scadere: in quel caso basterà eseguire `ssh olindo@10.10.20.11 "agy login --no-browser"` e riavviare il daemon utente (`systemctl --user restart antigravity-cli-daemon.service`).
