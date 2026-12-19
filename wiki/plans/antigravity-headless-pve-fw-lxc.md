---
title: "Piano: Antigravity Headless su pve-fw (LXC 102)"
type: plan
status: archived
certified_for_ai: false
created_at: 2026-12-19
tags:
  - "#plan"
  - "#antigravity"
  - "#pve-fw"
  - "#lxc"
  - "#proxmox"
  - "#remote-control"
---

# Piano: Antigravity Headless su `pve-fw` (LXC `102`)

Piano consolidato a valle del `/grill-me` e della verifica live delle risorse su `pve-fw` (`192.168.100.2`, Proxmox VE 9.3.1) per l'accesso remoto via browser/tablet ad Antigravity tramite daemon headless (`agy remote-control start`) sempre attivo H24.

---

## 1. Budget Risorse su `pve-fw` (Zero Overcommit)

Verifica live eseguita su `pve-fw` (Intel Core i3-12100 4C/8T, load `0.15`, `local-lvm` NVMe 322 GiB liberi, `15 GiB` RAM usabili):

| Workload | Prima | Dopo | Note |
| :--- | :--- | :--- | :--- |
| **VM 100 (`opnsense`)** | `6 GiB` | **`6 GiB`** | Intoccata (`balloon=0`) |
| **VM 101 (`mcp-host`)** | `4 GiB` (`1.7` usati) | **`3 GiB`** | Buffer residuo ~1.3 GiB (`mcp-google-contacts` lasciato intatto) |
| **LXC 102 (`antigravity`)** | — | **`4 GiB`** | Hard cap cgroup v2 (~100–500 MB idle / 1 sessione) + `2 GiB` swap |
| **Host Proxmox VE** | `~1 GiB` | **`~1 GiB`** | — |
| **Totale allocato max** | `11 GiB` | **`14 GiB`** | **Zero overcommit** su `15 GiB` usabili (≥1 GiB margine garantito) |

### Specifiche LXC `102` (`antigravity`)
- **Host:** `pve-fw` (`192.168.100.2`, Proxmox VE 9.3.1, kernel `7.0.14-30-pve`)
- **Template:** `debian-13-standard` (Unprivileged, `nesting=1`)
- **Risorse:** `2 vCPU` (`cpuunits=512`), `4096 MiB` RAM, `2048 MiB` Swap, `25 GiB` su `local-lvm`
- **Rete:** `vmbr1`, `tag=20`, IP statico `10.10.20.11/24`, GW `10.10.20.1`, DNS `192.168.2.254`
- **Boot & Backup:** `onboot=1`, `startup=order=3,up=30`; job PBS `backup-antigravity-daily` alle `03:30` su `pbs-truenas` (`mode snapshot`)

---

## 2. Fasi di Esecuzione

### Fase 0 — Ridimensionamento Prudente RAM di `mcp-host` (VM 101)
- [x] Ridurre RAM VM `101` da `4096 MiB` a `3072 MiB` su `pve-fw` (`qm set 101 --memory 3072`).
- [x] Riavviare `mcp-host` (`qm shutdown 101 && qm start 101`, ~30s di breve interruzione dei soli MCP; zero impatto su OPNsense).
- [x] Verificare `docker ps` (tutti i container operativi `healthy`, lasciando `mcp-google-contacts` invariato) e `free -h` su `mcp-host` (~1.3 GiB liberi) e su `pve-fw` (~5.5 GiB disponibili).

### Fase 1 — Provisioning LXC `102` su `pve-fw`
- [x] Scaricare `debian-13-standard` su storage `local` di `pve-fw` via `pveam`.
- [x] Creare e avviare LXC `102` (`antigravity`) con i parametri di sezione 1.
- [x] Creare utente non-root `olindo` (`sudo` passwordless, chiave SSH pubblica del Mac Studio in `authorized_keys`) e abilitare `loginctl enable-linger olindo` per persistenza `systemd --user` al boot senza login.

### Fase 2 — Stack Full-Featured DevOps & Antigravity CLI (`agy`)
- [x] Installare pacchetti base (`curl`, `git`, `ca-certificates`, `gnupg`, `jq`, `python3`, `python3-venv`, `openssh-client`, `rsync`, `dbus-user-session`).
- [x] Installare i binari CLI on-demand (0 MB RAM a riposo): `kubectl`, `helm`, `talosctl`, `sops`, `age`.
- [x] Installare Antigravity CLI come utente `olindo`:
  ```bash
  curl -fsSL https://antigravity.google/cli/install.sh | bash
  ```
  e configurare `~/.local/bin` nel `PATH`.

### Fase 3 — Chiave SSH Dedicata, Segreti & Autenticazione
- [x] Generare una chiave SSH dedicata sull'LXC (`~/.ssh/id_ed25519` con commento `olindo@antigravity`).
- [x] Autorizzare la nuova chiave pubblica **solo sui nodi lab** (`mcp-host`, `truenas`, `pve1`, `pve2`, `pve3`, `pbs`) — **escludendo esplicitamente `root@pve-fw`** per preservare l'isolamento dell'hypervisor/firewall.
- [x] *(Passaggio interattivo utente)* Aggiungere la chiave pubblica SSH dell'LXC su GitHub per `git pull`/`push`.
- [x] Copiare una tantum dal Mac Studio dentro l'LXC (permessi `600`): `~/.config/sops/age/keys.txt`, `~/.kube/config`, `talosconfig`.
- [x] *(Passaggio interattivo utente)* Eseguire `agy login --no-browser` sull'LXC, completare il login OAuth dal browser e incollare il codice di autorizzazione.
- [x] Avviare il daemon persistente:
  ```bash
  agy remote-control start --name "pve-fw-antigravity"
  ```

### Fase 4 — Repository, MCP Config & Script di Sync
- [x] Clonare `k8s-lab` e `pindaroli-arr-helm` in `/home/olindo/prj/`.
- [x] Creare lo script on-demand `scripts/antigravity/sync-lxc-config.sh` in `k8s-lab` per sincronizzare dal Mac Studio:
  - `~/.gemini/config/skills/` e regole globali via `rsync`;
  - `mcp_config.json` filtrato Linux (tutti gli MCP HTTP di `mcp-host` `10.10.20.10:8100`, escludendo `office_mac`, `macos_automator`, `chrome-bookmarks`).
- [x] Eseguire lo script per il popolamento iniziale dell'LXC.

### Fase 5 — Backup PBS, DNS & Aggiornamento SSoT
- [x] Aggiungere in `/etc/pve/jobs.cfg` su `pve-fw` il job giornaliero `backup-antigravity-daily` alle `03:30` su `pbs-truenas` (`vmid 102`, `mode snapshot`).
- [x] Aggiungere host override DNS `antigravity.pindaroli.org` → `10.10.20.11` su OPNsense Unbound via MCP `opnsense`.
- [x] Aggiornare `rete.json` (`mcp-host` → `3 GB RAM`, aggiunta `antigravity` `10.10.20.11`) e `ansible/inventory.ini`.
- [x] Validare con `python3 scripts/network/validate_network.py && python3 scripts/wiki/build_wiki_context.py`.

---

## 3. Piano di Verifica (Test-Driven)

- **Risorse `pve-fw` e `mcp-host`:** `free -h` su entrambi, `qm status 100`, `docker ps` su `mcp-host`.
- **Daemon & Persistenza:** `agy --version`, `agy login --status`, `agy remote-control status`, `journalctl --user -u antigravity-cli-daemon -n 20`, seguito da `pct reboot 102` per confermare il riavvio automatico senza login SSH.
- **Tool & Accessi:** verifica `kubectl get nodes`, `helm version`, `sops --version`, SSH passwordless verso nodi lab e **verifica negativa** che `root@pve-fw` rifiuti la chiave dell'LXC.
- **Test End-to-End da Tablet:** connessione su `https://antigravity.google.com` → selezione `pve-fw-antigravity`.
