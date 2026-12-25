---
title: "Piano: Hardening Antigravity Headless (LXC 102) e Isolamento Control Plane via WireGuard"
type: plan
status: archived
certified_for_ai: false
resolved: true
resolved_at: 2026-12-23
created_at: 2026-12-23
last_updated: 2026-12-23
tags:
  - "#plan"
  - "#security"
  - "#antigravity"
  - "#pve-fw"
  - "#lxc"
  - "#vpn"
  - "#wireguard"
---

# Piano: Hardening Antigravity Headless (`LXC 102`) e Isolamento Control Plane via WireGuard

> **Versione**: `v3` (consolidata dopo doppia revisione architetturale Neon High + Sonnet 5.5 Medium e approvazione utente del `2026-12-23`).
> **Profilo Esecuzione**: Deterministico / Test-Driven — **Fase 0 e Fase 1** sono progettate con comandi atomici e gate bloccanti eseguibili in sicurezza anche da **Gemini Helium Medium** (rispettando alla lettera comandi, rami condizionali e gate). **Fase 2** (WireGuard OPNsense + `mcp-traefik :8101` + egress allow-list) è da eseguire in una sessione dedicata su modello **High**.

---

## 1. Contesto, Evidenze Live e Decisioni Architetturali (v3 Definitiva)

### Evidenze Live Raccolte (`2026-12-23`)
- **Esposizione Internet**:
  - `agy login --status` → `Signed in as o.pindaro@gmail.com (Google OAuth).`
  - `agy remote-control status` → `active`, istanza `pve-fw-antigravity` raggiungibile via relay outbound Google (`https://antigravity.google.com`).
  - `ss -tlnp` su `LXC 102` → `agy` in ascolto **solo su loopback** (`127.0.0.1:36623`). Unica porta esterna in ascolto: `22/tcp` (SSH).
  - **Cloudflare DNS (`pindaroli.org`)**, **Traefik** e **K8s Ingress**: nessun record o router espone `antigravity` (esiste solo host override interno Unbound `antigravity.pindaroli.org → 10.10.20.11`).
- **Analisi Blast Radius Reale**:
  - **Isolamento `root@pve-fw` violato**: test da `olindo@10.10.20.11` verso `root@192.168.100.2` e `root@10.10.10.31` ha restituito `uid=0(root)` perché nel cluster Proxmox `HomeLab` `/etc/pve/priv/authorized_keys` è sincronizzato via `pmxcfs`.
  - **Vettori ad alto impatto presenti su `LXC 102`**: SSH `root@pbs` (`10.10.10.100`), SSH `mcp-host` (`10.10.20.10`), `sudo NOPASSWD` su `olindo`, `~/.config/sops/age/keys.txt` (che decifra anche `opnsense-mcp-credentials.enc.yaml`, `truenas-mcp-credentials.enc.yaml`, `cloudflare-token.enc.yaml`, `oauth2-proxy.enc.yaml`, `macos-admin-credentials.enc.yaml`), ed endpoint LAN non autenticati (`10.10.20.10:8100`, `10.10.20.10:2222`, `10.10.20.1:443`, `192.168.2.254:443`, `10.10.20.50:8443`).
  - **Stale host key**: `/home/olindo/.ssh/known_hosts` su `LXC 102` contiene un vecchio fingerprint ED25519 per `10.10.10.31` (precedente a `pve3 → pve-fw`).
  - **Anomalia IP Mac Studio**: durante i test il Mac Studio risultava con `10.10.20.203` (pool DHCP dinamico `201–253`) invece delle reservation statiche di `rete.json` (`10.10.20.100` `en0` / `10.10.20.101` `en1`).
  - **Audit OPNsense**: `firewall_manage.filterBaseGet` MCP ha restituito `404` (API MVC Automation, che comunque non copre le regole legacy `<nat><rule>` e `<filter><rule>` di `/conf/config.xml`); verifica autorevole tramite `pfctl -sn`, `pfctl -sr -v` e dump PHP di `/conf/config.xml`.

### Decisioni Architetturali Definitivamente Approvate
1. **Filosofia Globale a Doppio Livello (Filosofia B)**:
   - **Livello 1 — Google OAuth**: servizi applicativi `*.pindaroli.org` + `LXC 102` (`antigravity` via relay `https://antigravity.google.com`, account `o.pindaro@gmail.com` protetto da 2FA hardware/passkey).
   - **Livello 2 — Solo LAN / WireGuard nativo OPNsense**: il **Control Plane critico** (**OPNsense** incluso `opnsense-mcp`, **`pve-fw`/`pve1`/`pve2`**, **`PBS`**, **`truenas-mcp`** e decifratura **`SOPS`**) è isolato da `LXC 102` e accessibile da remoto solo tramite VPN WireGuard dai dispositivi personali (mentre i Mac in LAN mantengono il 100% degli accessi invariati).
2. **Fase 1 (Hardening Locale, Revoche Immediate & Proxmox Firewall `CT 102`)**:
   - **OpenSSH**: sostituzione di `99-hardening.conf` con **`00-hardening.conf`** (precedenza *first-match-wins*) + direttive complete (`AuthenticationMethods publickey`, `PermitRootLogin no`, `PasswordAuthentication no`, `KbdInteractiveAuthentication no`, `PermitEmptyPasswords no`, `MaxAuthTries 3`, `X11Forwarding no`, `AllowUsers olindo`) + passaggio da `ssh.socket` a **`ssh.service`** (`disable --now ssh.socket && enable --now ssh.service`).
   - **Pulizia `known_hosts`**: eseguita **come utente `olindo`** (`runuser -u olindo`), mai come `root`, con confronto esplicito del fingerprint ED25519 reale di `pve-fw`.
   - **Revoche immediate Blast Radius**:
     - Rimozione chiave `olindo@antigravity` (match esatto sul **blob** della chiave, non sul commento) da **`root@pbs` (`10.10.10.100`)** e da **`mcp-host` (`10.10.20.10`)**.
     - Rimozione **`sudo NOPASSWD`** per `olindo` dentro `LXC 102` (manutenzione OS via `pct enter 102` da `pve-fw`).
     - Rimozione **`~/.config/sops/age/keys.txt`** da `LXC 102` (soluzione KISS; `.kube/config` e `.talos/config` mantenuti; la cifratura di nuovi segreti resta possibile via chiave pubblica in `.sops.yaml`).
   - **Proxmox Firewall esclusivo su `CT 102` (`ufw` eliminato)**:
     - Attivazione `/etc/pve/firewall/cluster.fw` (`enable: 1`, `policy_in: ACCEPT`, `policy_out: ACCEPT`; **con `nf_conntrack_allow_invalid: 1` obbligatorio se il backend è `iptables`** per evitare drop su flussi VLAN/hairpin di OPNsense `VM 100`).
     - Abilitazione `firewall=1` **solo** su `CT 102` (`/etc/pve/firewall/102.fw`: `policy_in: DROP`, `ipfilter: 1`, `macfilter: 1`, `ndp` allineato a `ip -6 addr`, IPSET `mgmt-clients` con i soli Mac `.100`, `.101`, `.102`, OOB `.99` per `22/tcp` e `icmp`), seguita immediatamente da **`pct reboot 102`** prima dei gate di verifica e di non-regressione su OPNsense.
   - **RAM `pve-fw`**: `LXC 102` mantenuto a `4 GiB` con monitoraggio `free -h` in Fase 0.
3. **Fase 2 (WireGuard Nativo OPNsense & Isolamento Completo Control Plane — Sessione Dedicata)**:
   - **WireGuard nativo su OPNsense (`VM 100`)**: `if_wg` kernel, `wg0` (`10.10.90.0/24`), IP statico WAN Eolo `128.116.132.183`, peer con `PresharedKey`, split-tunnel (`192.168.100.0/24, 10.10.20.0/24, 10.10.10.0/24, 192.168.2.254/32`), *On-Demand* su dispositivi Apple.
   - **Opzione B definitiva su Proxmox**: rimozione chiave `olindo@antigravity` da `/etc/pve/priv/authorized_keys` (dopo verifica symlink `/root/.ssh/authorized_keys`); nessuna chiave `root` Proxmox su `LXC 102`, gestione `pve-fw`/`pve1`/`pve2` da Mac o via WireGuard.
   - **Egress Allow-List (`policy_out: DROP`) su `102.fw`**: aperti esclusivamente DNS (`192.168.2.254:53`), entrypoint MCP dedicato (`10.10.20.10:8101`), K8s API (`10.10.20.55:6443`) + Talos (`10.10.20.141-143:50000`), e Internet pubblico (`443/tcp`, `22/tcp` GitHub) — bloccando automaticamente tutto il resto RFC1918 (`10.10.20.1:443`, `192.168.2.254:443`, `10.10.20.50:8443`, `192.168.100.0/24`, `10.10.10.31`, `10.10.10.100`, `10.10.20.10:80/443/4000/8100/2222`).
   - **Entrypoint dedicato `mcp-traefik :8101`**: espone **un solo** router (`ipAllowList: 10.10.20.11/32`) verso `bifrost:4000/mcp` con `headers.customRequestHeaders` che sovrascrive forzatamente lato server `x-bf-mcp-include-clients` escludendo `opnsense` e `truenas` — zero modifiche a Hermes Agent o Cline, zero bypass via `Host:` header.

---

## 2. Mappa dei File Coinvolti

| Target | Percorso | Fase | Azione |
| :--- | :--- | :---: | :--- |
| `LXC 102` SSH | `/etc/ssh/sshd_config.d/00-hardening.conf` | 1 | Sostituisce `99-hardening.conf` + switch a `ssh.service` |
| `LXC 102` Known Hosts | `/home/olindo/.ssh/known_hosts` | 1 | Pulizia `10.10.10.31` / `pve3` come `olindo` + fingerprint verificato |
| `LXC 102` Sudoers & SOPS | `/etc/sudoers.d/*`, `/home/olindo/.config/sops/age/keys.txt` | 1 | Rimozione `NOPASSWD` e rimozione `keys.txt` (copia su Mac) |
| `pbs` (`10.10.10.100`) | `/root/.ssh/authorized_keys` | 1 | Backup `.bak` + rimozione blob chiave `olindo@antigravity` |
| `mcp-host` (`10.10.20.10`) | `/home/olindo/.ssh/authorized_keys` *(e `/root/` se presente)* | 1 | Backup `.bak` + rimozione blob chiave `olindo@antigravity` |
| `pve-fw` Proxmox FW | `/etc/pve/firewall/cluster.fw`, `/etc/pve/firewall/102.fw`, `/etc/pve/lxc/102.conf` | 1 | Datacenter FW `ACCEPT` (+ `nf_conntrack_allow_invalid: 1` se iptables) + `102.fw` strict |
| `pve-fw` Proxmox Cluster | `/etc/pve/priv/authorized_keys` | 2 | Rimozione blob chiave `olindo@antigravity` (Opzione B) |
| `OPNsense` | `/conf/config.xml` | 2 | WireGuard `wg0` (`10.10.90.0/24`) + blocco `opt2` per `10.10.20.11` |
| `mcp-host` & Repo | `docker/mcp/docker-compose.yaml`, `docker/mcp/dynamic.yaml`, `scripts/antigravity/sync-lxc-config.sh` | 2 | Entrypoint `:8101` con header `x-bf-mcp-include-clients` forzato lato server |
| Wiki | `wiki/entities/PVE_FW.md`, `wiki/entities/OPNsense.md`, `wiki/wiki_context.md` | 1–2 | Aggiornamento documentazione SSoT + validazione |

---

## 3. Fasi Operative e Verifiche (Protocollo Test-Driven)

> [!CAUTION]
> **REGOLA PER L'ESECUTORE (BLOCCANTE)**:
> - Eseguire i passi **strettamente nell'ordine indicato** (Fase 0 → 1.1 → 1.2 → 1.3 → 1.4 → 1.5 → 1.6).
> - Non passare MAI al passo successivo se il **Gate** del passo corrente fallisce o mostra un'anomalia imprevista: **FERMARSI** e segnalare all'utente.
> - **Non eseguire la Fase 2** in questa sessione: fermarsi a fine Fase 1.6.

---

### Fase 0 — Pre-Flight Read-Only & Snapshot Atomico (Zero Impatto)

#### Passo 0.1 — Verifica IP Mac Studio & Canale OOB VLAN 99
```bash
echo "=== Interfacce Mac Studio ==="
ifconfig en0 | grep 'inet ' || true
ifconfig en1 | grep 'inet ' || true
route -n get 10.10.20.11 | grep -E 'interface:|gateway:'
echo "=== Test OOB VLAN 99 ==="
ssh -o BatchMode=yes root@192.168.100.2 "hostname"
ssh -o BatchMode=yes root@192.168.100.1 "hostname"
```
- **Gate 0.1 (BLOCCANTE)**:
  1. Entrambi gli SSH OOB (`192.168.100.2` e `192.168.100.1`) rispondono correttamente.
  2. L'IP del Mac Studio usato verso `10.10.20.11` è **`10.10.20.100`** o **`10.10.20.101`**.
  3. **STOP CONDITION**: se il Mac Studio risulta ancora su `10.10.20.203` (o altro IP dinamico `.201–.253`), **FERMARSI** e risolvere prima con l'utente (disabilitare *Indirizzo Wi-Fi privato* su macOS o verificare la reservation Kea su OPNsense) prima di procedere al Passo 1.5!

#### Passo 0.2 — Diagnostica Proxmox Firewall, Cluster & RAM su `pve-fw`
```bash
ssh -o BatchMode=yes root@192.168.100.2 "free -h"
ssh -o BatchMode=yes root@192.168.100.2 "pve-firewall status; systemctl is-active proxmox-firewall pve-firewall || true"
ssh -o BatchMode=yes root@192.168.100.2 "ls -la /etc/pve/firewall/ 2>/dev/null || echo 'DIR_ASSENTE'; cat /etc/pve/firewall/cluster.fw 2>/dev/null || true; cat /etc/pve/nodes/pve-fw/host.fw 2>/dev/null || true"
ssh -o BatchMode=yes root@192.168.100.2 "grep -rl 'firewall=1' /etc/pve/qemu-server /etc/pve/lxc /etc/pve/nodes/ 2>/dev/null || echo 'NESSUN_FIREWALL_1_NEL_CLUSTER'"
ssh -o BatchMode=yes root@192.168.100.2 "grep -E '^(net[0-9]+|memory|swap):' /etc/pve/lxc/102.conf /etc/pve/qemu-server/100.conf /etc/pve/qemu-server/101.conf"
```
- **Gate 0.2 (BLOCCANTE)**:
  1. Annotare il backend attivo: **`nftables`** (`proxmox-firewall` active o `nftables: 1` in `host.fw`) vs **`iptables`** (`pve-firewall` senza `proxmox-firewall`). *(Questo determina se inserire `nf_conntrack_allow_invalid: 1` nel Passo 1.5.)*
  2. Annotare `free -h` reale su `pve-fw`.
  3. **STOP CONDITION**: se `grep -rl 'firewall=1'` trova VM/LXC inattesi (in particolare `VM 100` OPNsense o `VM 101` `mcp-host`, o nodi con `host.fw` restrittivo), **FERMARSI** e riportare all'utente prima di toccare `cluster.fw`.

#### Passo 0.3 — Diagnostica `CT 102` (IPv6, `sudo`, Gruppi, Password & Blob Chiave)
```bash
ssh -o BatchMode=yes root@192.168.100.2 "pct exec 102 -- bash -c '
echo \"=== IPv6 ===\"; ip -6 addr show dev eth0
echo \"=== Utente & Gruppi ===\"; id olindo; passwd -S olindo
echo \"=== Sudoers ===\"; ls -la /etc/sudoers.d/; grep -rn \"olindo\" /etc/sudoers.d/ /etc/sudoers 2>/dev/null || true
echo \"=== Dipendenze sudo utente ===\"; runuser -u olindo -- bash -c \"grep -rn sudo ~/.config/systemd ~/.local/bin 2>/dev/null || echo NONE; crontab -l 2>/dev/null || echo NO_CRON\"
echo \"=== Storico sudo 30d ===\"; journalctl _COMM=sudo --since \"-30d\" --no-pager 2>/dev/null | tail -n 15 || true
echo \"=== Chiave pubblica LXC 102 ===\"; cat /home/olindo/.ssh/id_ed25519.pub
'"
```
- **Gate 0.3 (BLOCCANTE)**:
  1. Annotare se su `eth0` esiste solo link-local `fe80::` (→ `ndp: 0` OK) oppure un IPv6 globale/ULA (→ usare `ndp: 1` in `102.fw`).
  2. Verificare che `olindo` **non** sia nei gruppi `docker` o `lxd`, e che nessuno script `systemd --user` / cron usi `sudo`.
  3. Estrarre e annotare il **blob** esatto (campo `$2`, la stringa `AAAAC3NzaC1lZDI1NTE5...`) di `/home/olindo/.ssh/id_ed25519.pub` per il Passo 1.3.
  4. Verificare che la copia locale di `keys.txt` sul Mac Studio esista e sia identica prima di rimuoverla al Passo 1.3:
     ```bash
     ls -la ~/.config/sops/age/keys.txt && sha256sum ~/.config/sops/age/keys.txt
     ssh -o BatchMode=yes root@192.168.100.2 "pct exec 102 -- sha256sum /home/olindo/.config/sops/age/keys.txt"
     ```
     **STOP CONDITION**: se gli SHA-256 non coincidono o `~/.config/sops/age/keys.txt` manca sul Mac Studio, **FERMARSI** e non cancellare `keys.txt` da `CT 102`!

#### Passo 0.4 — Snapshot LVM-thin Atomico `CT 102` & Backup OPNsense (`umask 077`)
```bash
ssh -o BatchMode=yes root@192.168.100.2 "pct snapshot 102 pre-hardening-2026-12-23 --description 'Pre Fase 1 hardening LXC 102' && pct listsnapshot 102"
(umask 077 && mkdir -p backups/pre-antigravity-hardening-2026-12-23 && ssh -o BatchMode=yes root@192.168.100.1 "cat /conf/config.xml" > backups/pre-antigravity-hardening-2026-12-23/opnsense-config.xml && ls -la backups/pre-antigravity-hardening-2026-12-23/)
```
- **Gate 0.4**: `pre-hardening-2026-12-23` presente in `pct listsnapshot 102`; `opnsense-config.xml` > 0 byte con permessi `-rw-------` (`600`).

---

### Fase 1 — Hardening Locale `LXC 102`, Revoche Blast Radius, Audit OPNsense & Proxmox Firewall

#### Passo 1.1 — Hardening OpenSSH (`00-hardening.conf` + `ssh.service`)
```bash
ssh -o BatchMode=yes root@192.168.100.2 "pct exec 102 -- bash -euo pipefail -c '
if [ -f /etc/ssh/sshd_config.d/99-hardening.conf ]; then
  cp -a /etc/ssh/sshd_config.d/99-hardening.conf /root/99-hardening.conf.bak-2026-12-23
fi
cat <<\"EOF\" > /etc/ssh/sshd_config.d/00-hardening.conf
PermitRootLogin no
PasswordAuthentication no
KbdInteractiveAuthentication no
PubkeyAuthentication yes
AuthenticationMethods publickey
PermitEmptyPasswords no
MaxAuthTries 3
X11Forwarding no
AllowUsers olindo
EOF
chmod 644 /etc/ssh/sshd_config.d/00-hardening.conf
rm -f /etc/ssh/sshd_config.d/99-hardening.conf
sshd -t
systemctl disable --now ssh.socket
systemctl enable --now ssh.service
'"
```
- **Gate 1.1 (Test Positivi + Negativi)**:
  ```bash
  ssh -o BatchMode=yes root@192.168.100.2 "pct exec 102 -- bash -c 'systemctl is-active ssh.service; systemctl is-active ssh.socket || true; sshd -T | grep -E \"^(permitrootlogin|passwordauthentication|kbdinteractiveauthentication|authenticationmethods|permitemptypasswords|allowusers)\"'"
  ssh -o BatchMode=yes olindo@10.10.20.11 "id"
  ssh -o BatchMode=yes root@10.10.20.11 "id" 2>&1 || echo "OK_ROOT_DENIED"
  ssh -o PreferredAuthentications=password -o PubkeyAuthentication=no -o NumberOfPasswordPrompts=0 olindo@10.10.20.11 "id" 2>&1 || echo "OK_PASS_DENIED"
  ```
  *Atteso*: `ssh.service` = `active`, `ssh.socket` = `inactive`; `olindo@10.10.20.11` restituisce `uid=1000(olindo)`; `root` e `password` falliscono con `Permission denied (publickey)`.

#### Passo 1.2 — Pulizia `known_hosts` come Utente `olindo` & Fingerprint Verificato
1. Leggere il fingerprint reale ED25519 di `pve-fw`:
   ```bash
   ssh -o BatchMode=yes root@192.168.100.2 "ssh-keygen -lf /etc/ssh/ssh_host_ed25519_key.pub && cat /etc/ssh/ssh_host_ed25519_key.pub"
   ```
2. Pulire le voci stale **come utente `olindo`** (mai come `root`!) e aggiungere la chiave verificata di `10.10.10.31`:
   ```bash
   ssh -o BatchMode=yes root@192.168.100.2 '
   HOSTKEY="$(awk "{print \$1\" \"\$2}" /etc/ssh/ssh_host_ed25519_key.pub)"
   pct exec 102 -- runuser -u olindo -- bash -euo pipefail -c "
     cp -a ~/.ssh/known_hosts ~/.ssh/known_hosts.bak-2026-12-23
     ssh-keygen -f ~/.ssh/known_hosts -R 10.10.10.31 || true
     ssh-keygen -f ~/.ssh/known_hosts -R pve3 2>/dev/null || true
     ssh-keygen -f ~/.ssh/known_hosts -R pve3.pindaroli.org 2>/dev/null || true
     printf \"10.10.10.31 %s\n\" \"$HOSTKEY\" >> ~/.ssh/known_hosts
     chmod 600 ~/.ssh/known_hosts
   "'
   ```
- **Gate 1.2**:
  ```bash
  ssh -o BatchMode=yes root@192.168.100.2 "pct exec 102 -- ls -la /home/olindo/.ssh/known_hosts*"
  ssh -o BatchMode=yes olindo@10.10.20.11 "ssh -o BatchMode=yes -o StrictHostKeyChecking=yes root@10.10.10.31 hostname"
  ```
  *Atteso*: owner `olindo:olindo`, permessi `600`, comando SSH verso `10.10.10.31` senza warning MITM (fino alla revoca di Fase 2).

#### Passo 1.3 — Riduzione Immediata Blast Radius (`pbs`, `mcp-host`, `sudoers`, `age/keys.txt`)
*(Sostituire `<KEY_BLOB>` con il campo `$2` esatto letto nel Passo 0.3.)*
1. **Revoca chiave su `pbs` (`10.10.10.100`) — match su blob**:
   ```bash
   KEY_BLOB="<INCOLLA_BLOB_DA_0.3>"
   ssh -o BatchMode=yes root@10.10.10.100 "cp -a /root/.ssh/authorized_keys /root/.ssh/authorized_keys.bak-2026-12-23 && grep -vF '${KEY_BLOB}' /root/.ssh/authorized_keys > /root/.ssh/authorized_keys.new && install -m 600 -o root -g root /root/.ssh/authorized_keys.new /root/.ssh/authorized_keys && rm -f /root/.ssh/authorized_keys.new && diff -u /root/.ssh/authorized_keys.bak-2026-12-23 /root/.ssh/authorized_keys || true"
   ```
2. **Revoca chiave su `mcp-host` (`10.10.20.10`) — match su blob** *(verificare prima in quale file compare, es. `/home/olindo/.ssh/authorized_keys` e/o `/root/.ssh/authorized_keys`)*:
   ```bash
   ssh -o BatchMode=yes olindo@10.10.20.10 "grep -F '${KEY_BLOB}' ~/.ssh/authorized_keys && cp -a ~/.ssh/authorized_keys ~/.ssh/authorized_keys.bak-2026-12-23 && grep -vF '${KEY_BLOB}' ~/.ssh/authorized_keys > ~/.ssh/authorized_keys.new && install -m 600 ~/.ssh/authorized_keys.new ~/.ssh/authorized_keys && rm -f ~/.ssh/authorized_keys.new || echo 'NON_PRESENTE_IN_OLINDO'"
   ```
   *(Se presente anche in `/root/.ssh/authorized_keys` su `mcp-host`, eseguire analoga rimozione con backup `.bak-2026-12-23`.)*
3. **Rimozione `sudo NOPASSWD` su `olindo` dentro `CT 102`**:
   - Ispezionare il file esatto rilevato nel Passo 0.3 (es. `/etc/sudoers.d/olindo`), spostarlo in `/root/sudoers-olindo.bak-2026-12-23` e validare con `visudo -c`:
     ```bash
     ssh -o BatchMode=yes root@192.168.100.2 "pct exec 102 -- bash -euo pipefail -c '
     for f in /etc/sudoers.d/*; do
       [ -f \"\$f\" ] || continue
       if grep -q \"olindo\" \"\$f\"; then
         mv \"\$f\" \"/root/sudoers-\$(basename \"\$f\").bak-2026-12-23\"
       fi
     done
     visudo -c
     '"
     ```
     *(Nota: se `olindo` non ha password locale come verificato al Passo 0.3, rimuovere il file `NOPASSWD` disabilita del tutto `sudo` per `olindo` — comportamento voluto; la manutenzione OS avviene via `pct enter 102` da `pve-fw`.)*
4. **Rimozione `~/.config/sops/age/keys.txt` da `CT 102`** *(solo dopo Gate 0.3 confermato su SHA-256 Mac Studio!)*:
   ```bash
   ssh -o BatchMode=yes root@192.168.100.2 "pct exec 102 -- rm -f /home/olindo/.config/sops/age/keys.txt"
   ```
- **Gate 1.3 (Test Negativi + Non-Regressione)**:
  ```bash
  ssh -o BatchMode=yes olindo@10.10.20.11 "ssh -o BatchMode=yes root@10.10.10.100 id 2>&1 || echo OK_PBS_DENIED"
  ssh -o BatchMode=yes olindo@10.10.20.11 "ssh -o BatchMode=yes olindo@10.10.20.10 id 2>&1 || echo OK_MCPHOST_DENIED"
  ssh -o BatchMode=yes olindo@10.10.20.11 "sudo -n true 2>&1 || echo OK_SUDO_DENIED"
  ssh -o BatchMode=yes olindo@10.10.20.11 "test ! -e ~/.config/sops/age/keys.txt && echo OK_AGE_KEY_REMOVED"
  ssh -o BatchMode=yes olindo@10.10.20.11 "curl -fsS --max-time 3 http://10.10.20.10:4000/health && echo ' OK_BIFROST'"
  ```
  *Atteso*: tutti e 4 i test negativi confermati (`OK_*`), Bifrost HTTP raggiungibile (`OK_BIFROST`).

#### Passo 1.4 — Audit Read-Only OPNsense 26.7 (WAN NAT, `pfctl`, UPnP & Baseline Fase 2)
```bash
ssh -o BatchMode=yes root@192.168.100.1 "echo '=== INTERFACES ==='; ifconfig -l; echo '=== PF NAT ==='; pfctl -sn; echo '=== UPNP ==='; pgrep -la miniupnpd || echo 'miniupnpd OFF'"
ssh -o BatchMode=yes root@192.168.100.1 'php -r '\''
require_once("/usr/local/etc/inc/config.inc");
echo "=== XML NAT PORT FORWARDS ===\n";
foreach ($config["nat"]["rule"] ?? [] as $i => $r) {
    $st = isset($r["disabled"]) ? "OFF" : "ON";
    echo "[$i] $st if=" . ($r["interface"] ?? "") . " proto=" . ($r["protocol"] ?? "")
       . " dport=" . ($r["destination"]["port"] ?? "any")
       . " -> " . ($r["target"] ?? "") . ":" . ($r["local-port"] ?? "")
       . " (" . ($r["descr"] ?? "") . ")\n";
}
echo "=== XML FILTER WAN/OPT2/FLOATING ===\n";
foreach ($config["filter"]["rule"] ?? [] as $i => $r) {
    $if = $r["interface"] ?? "floating";
    if (!in_array($if, ["wan", "opt2", "floating"], true)) continue;
    $st = isset($r["disabled"]) ? "OFF" : "ON";
    $type = $r["type"] ?? "pass";
    $src = $r["source"]["network"] ?? $r["source"]["address"] ?? (isset($r["source"]["any"]) ? "any" : "?");
    $dst = $r["destination"]["network"] ?? $r["destination"]["address"] ?? (isset($r["destination"]["any"]) ? "any" : "?");
    $dport = $r["destination"]["port"] ?? "any";
    echo "[$i] $st if=$if $type src=$src -> dst=$dst:$dport (" . ($r["descr"] ?? "") . ")\n";
}
'\'''
```
- **Gate 1.4**: zero `rdr`/`binat` WAN verso `10.10.20.11` o `:36623`, `miniupnpd OFF`, elenco regole `opt2` annotato per la Fase 2.

#### Passo 1.5 — Attivazione Proxmox Firewall Esclusivo su `CT 102` + `pct reboot 102` + Non-Regressione OPNsense
> [!IMPORTANT]
> **Ramo condizionale basato sul Passo 0.2 e Passo 0.3**:
> - Se nel Passo 0.2 il backend su `pve-fw` è **`iptables`** (`proxmox-firewall` NON attivo), **INCLUDERE OBBLIGATORIAMENTE** `nf_conntrack_allow_invalid: 1` in `/etc/pve/firewall/cluster.fw` per proteggere i flussi VLAN/hairpin di OPNsense (`VM 100`).
> - Se nel Passo 0.3 `eth0` di `CT 102` aveva un IPv6 globale/ULA, usare `ndp: 1` al posto di `ndp: 0` in `/etc/pve/firewall/102.fw`.

1. **Scrivere `/etc/pve/firewall/cluster.fw` e `/etc/pve/firewall/102.fw` (ancora con `firewall=0` su `net0`) e validare sintassi**:
   ```bash
   ssh -o BatchMode=yes root@192.168.100.2 'bash -euo pipefail -c '\''
   mkdir -p /etc/pve/firewall
   # Adattare nf_conntrack_allow_invalid in base a Gate 0.2 (lasciarlo a 1 se iptables, innocuo comunque)
   cat <<EOF > /etc/pve/firewall/cluster.fw
   [OPTIONS]
   enable: 1
   policy_in: ACCEPT
   policy_out: ACCEPT
   nf_conntrack_allow_invalid: 1
   EOF

   cat <<EOF > /etc/pve/firewall/102.fw
   [OPTIONS]
   enable: 1
   dhcp: 0
   ipfilter: 1
   macfilter: 1
   ndp: 0
   radv: 0
   policy_in: DROP
   policy_out: ACCEPT

   [IPSET mgmt-clients]
   10.10.20.100 # Mac Studio en0
   10.10.20.101 # Mac Studio en1 Wi-Fi
   10.10.20.102 # MacBook Air macfreud
   192.168.100.99 # Mac Studio OOB VLAN 99

   [RULES]
   IN ACCEPT -source +mgmt-clients -p tcp -dport 22 -log nolog # SSH solo Mac
   IN ACCEPT -source +mgmt-clients -p icmp -log nolog # Ping diagnostico Mac
   EOF

   pve-firewall compile >/dev/null && echo "COMPILE_OK"
   '\'''
   ```
   *(Verificare che `pve-firewall compile` esca con `0` prima di proseguire!)*
2. **Avviare/ricaricare il firewall, abilitare `firewall=1` su `net0` di `CT 102` in modo idempotente e riavviare subito `CT 102`** (garantisce creazione del ponte `fwbr102i0`):
   ```bash
   ssh -o BatchMode=yes root@192.168.100.2 'bash -euo pipefail -c '\''
   pct config 102 | grep -q "^net0:.*firewall=1" || pct set 102 --net0 "$(pct config 102 | sed -n "s/^net0: //p"),firewall=1"
   pve-firewall restart
   pct reboot 102
   '\'''
   sleep 30
   ```
- **Gate 1.5 (Test Positivi + Negativi + Persistenza Reboot + Non-Regressione OPNsense — TUTTI OBBLIGATORI)**:
  ```bash
  # 1. Persistenza CT 102 dopo reboot (senza login SSH interattivo)
  ssh -o BatchMode=yes root@192.168.100.2 "pct exec 102 -- bash -c '
    systemctl is-active ssh.service
    systemctl is-active ssh.socket || echo ssh_socket_inactive_OK
    ss -tlnp
    runuser -u olindo -- env XDG_RUNTIME_DIR=/run/user/\$(id -u olindo) /home/olindo/.local/bin/agy remote-control status
  '"

  # 2. Test positivi dai Mac (SSH + Ping)
  ping -c 2 -W 2 10.10.20.11
  ssh -o BatchMode=yes olindo@10.10.20.11 "id"

  # 3. Test negativo da host LAN non in whitelist (mcp-host 10.10.20.10)
  ssh -o BatchMode=yes olindo@10.10.20.10 "nc -zv -w 3 10.10.20.11 22 2>&1 || echo OK_SSH_BLOCKED_FROM_MCPHOST"

  # 4. Non-regressione OPNsense (VM 100) & contatori conntrack INVALID
  ping -c 5 -i 0.5 1.1.1.1
  curl -fsSI --max-time 5 https://cloudflare.com >/dev/null && echo "OK_WAN_HTTPS"
  ssh -o BatchMode=yes root@192.168.100.2 "pve-firewall status; conntrack -S 2>/dev/null | grep -i invalid || true; iptables -vnL PVEFW-FORWARD 2>/dev/null | head -n 15 || nft list ruleset 2>/dev/null | grep -E 'tap100|tap101|veth102' | head -n 20"
  ```
  *Atteso*:
  - `ssh.service` = `active`, `ssh.socket` = `inactive`, `agy remote-control status` = `active`, `ss -tlnp` solo `:22` + `127.0.0.1:*`.
  - SSH e ping dal Mac Studio = **OK**; `nc` da `10.10.20.10` verso `10.10.20.11:22` = **TIMEOUT** (`OK_SSH_BLOCKED_FROM_MCPHOST`).
  - Zero packet loss verso `1.1.1.1`, `OK_WAN_HTTPS`, nessuna catena `DROP` su `tap100i*`/`tap101i*`, contatori `INVALID` fermi a `0`.

#### Passo 1.6 — Pulizia Snapshot Pre-Hardening & Consolidamento Wiki
- **Solo dopo che tutti i Gate 1.1–1.5 hanno avuto esito positivo al 100%**:
  1. Rimuovere lo snapshot LVM-thin `pre-hardening-2026-12-23` (evita crescita LVM-thin e rimuove la copia congelata di `keys.txt`):
     ```bash
     ssh -o BatchMode=yes root@192.168.100.2 "pct delsnapshot 102 pre-hardening-2026-12-23 && pct listsnapshot 102"
     ```
  2. Aggiornare `wiki/entities/PVE_FW.md` con:
     - Configurazione Proxmox Firewall su `CT 102` (`102.fw`, `ipfilter=1`, `macfilter=1`, `mgmt-clients`) e stato `cluster.fw`.
     - Nota sul rischio residuo temporaneo (`root@pve-fw` e `:8100` attivi fino alla Fase 2).
  3. Aggiornare la sezione `Stato di Ripristino (AI Save-State)` in fondo a questo piano (marcando Fase 0 e Fase 1 completate).
  4. Validare e rigenerare il contesto Wiki:
     ```bash
     python3 scripts/network/validate_network.py && python3 scripts/wiki/build_wiki_context.py
     ```
  5. **Promemoria utente (manuale)**: verifica 2FA hardware/passkey (o Advanced Protection) e sessioni attive sull'account Google `o.pindaro@gmail.com`.

---

### Fase 2 — WireGuard Nativo OPNsense & Isolamento Control Plane (Sessione Dedicata su Modello High)

1. **Deployment WireGuard Nativo su OPNsense (`VM 100`)**:
   - Configurare `if_wg` (`wg0`, `10.10.90.0/24`, porta UDP `51820/UDP` su WAN `vtnet1` `128.116.132.183`, peer dedicati Mac/iPad/iPhone con `PresharedKey` univoca, split-tunnel `192.168.100.0/24, 10.10.20.0/24, 10.10.10.0/24, 192.168.2.254/32`, DNS `192.168.2.254`, *On-Demand* su Apple).
   - Aggiungere `10.10.90.0/24` in `[IPSET mgmt-clients]` di `102.fw` se si desidera SSH da VPN verso `LXC 102`.
   - **Gate 2.1**: da dispositivo mobile su 4G/5G con WireGuard attivo → accesso verificato a `https://192.168.100.2:8006`, `https://192.168.100.1` e `ssh root@192.168.100.2 id`.

2. **Isolamento Crittografico Proxmox (Opzione B Definitiva)**:
   - Verificare `ls -l /root/.ssh/authorized_keys` su `pve-fw` (symlink a `/etc/pve/priv/authorized_keys`, nessuna copia parallela locale).
   - Backup preventivo `/etc/pve/priv/authorized_keys.bak-2026-12-23` e rimozione del **blob** chiave `olindo@antigravity` da `/etc/pve/priv/authorized_keys`.

3. **Entrypoint Dedicato `mcp-traefik :8101` verso Bifrost (Server-Enforced)**:
   - Aggiungere in `docker/mcp/docker-compose.yaml` su `mcp-host` l'entrypoint `:8101` su `mcp-traefik` (`ports: "8101:8101"`) e un **unico** router in `docker/mcp/dynamic.yaml` vincolato a `entrypoints: [mcp-antigravity]` (`:8101`) con:
     - middleware `ipAllowList`: `10.10.20.11/32`
     - middleware `headers.customRequestHeaders`: forza `x-bf-mcp-include-clients: "arrstack,github,ragflow,kef,meross,tuya,google_contacts,kubernetes,talos"` (escludendo `opnsense` e `truenas`)
     - backend: `http://bifrost:4000/mcp`
   - Aggiornare `scripts/antigravity/sync-lxc-config.sh` affinché `LXC 102` usi **solo** `http://10.10.20.10:8101/mcp` (zero modifiche a Hermes Agent o Cline).
   - **Gate 2.3 (Test Anti-Override Obbligatorio)**: da `10.10.20.11`, eseguire chiamata MCP `tools/list` su `http://10.10.20.10:8101/mcp` sia senza header sia inviando esplicitamente `-H "x-bf-mcp-include-clients: opnsense,truenas"` → in entrambi i casi `opnsense` e `truenas` **NON devono comparire**.

4. **Egress Allow-List (`policy_out: DROP`) su `102.fw` + Difesa in Profondità OPNsense `opt2`**:
   - Aggiornare `/etc/pve/firewall/102.fw` passando a **`policy_out: DROP`** con allow-list minimale:
     - `OUT ACCEPT -dest 192.168.2.254 -p udp -dport 53` (e `tcp/53`) — DNS Unbound
     - `OUT ACCEPT -dest 10.10.20.10 -p tcp -dport 8101` — Entrypoint MCP filtrato (blocca automaticamente `:80`, `:443`, `:4000`, `:8100`, `:2222`)
     - `OUT ACCEPT -dest 10.10.20.55 -p tcp -dport 6443` — Kubernetes API VIP
     - `OUT ACCEPT -dest 10.10.20.141-10.10.20.143 -p tcp -dport 50000` — Talos API
     - `OUT DROP -dest 10.0.0.0/8` e `OUT DROP -dest 192.168.0.0/16` e `OUT DROP -dest 172.16.0.0/12` (blocca automaticamente `10.10.20.1:443`, `192.168.2.254:443`, `10.10.20.50:8443`, `192.168.100.0/24`, `10.10.10.31`, `10.10.10.100`)
     - `OUT ACCEPT -p tcp -dport 443` — Internet HTTPS (`agy` relay Google, GitHub HTTPS, package/API)
     - `OUT ACCEPT -p tcp -dport 22` — GitHub SSH pubblico (dopo i `DROP` RFC1918!)
   - Aggiungere su OPNsense (`opt2`, **sopra** `Allow All`) blocco equivalente `src=10.10.20.11/32 → VLAN 99 / 10.10.10.31/32 / This Firewall:443,22`.

5. **Suite Finale Test Anti-Bypass (Gate 2.4)**:
   - Da `olindo@10.10.20.11`:
     - `ssh -o BatchMode=yes root@192.168.100.2 id` e `root@10.10.10.31 id` → **TIMEOUT / Permission denied**.
     - `curl -sk --max-time 3 https://10.10.20.1`, `https://192.168.2.254`, `https://192.168.100.1`, `https://192.168.100.2:8006`, `https://10.10.20.50:8443` → **TUTTI TIMEOUT**.
     - `nc -zv -w 3 10.10.20.10 8100`, `:4000`, `:443`, `:2222` → **TUTTI TIMEOUT**.
     - `agy remote-control status` → **`active`**; `git ls-remote`, `tools/list` su `:8101` (`github`, `ragflow`, `arrstack`) → **OK**; `opnsense`/`truenas` → **ASSENTI**.
     - Dal Mac Studio (`10.10.20.100`): accesso a `10.10.20.10:8100`, Bifrost, Hermes, Cline, `pve-fw`, OPNsense, TrueNAS e PBS → **100% INVARIATO**.

---

## 4. Piano di Rollback (Componenti Separati)

> [!WARNING]
> Un `pct rollback` di `CT 102` ripristina **solo** disco e `/etc/pve/lxc/102.conf` (`net0`), ma **NON** annulla `/etc/pve/firewall/cluster.fw`, `/etc/pve/firewall/102.fw` (su `pmxcfs`) né le revoche su `pbs` / `mcp-host`. Eseguire solo il rollback del componente interessato.

- **Rollback Proxmox Firewall (Immediato, Zero Impatto su `VM 100` OPNsense)**:
  ```bash
  # Solo CT 102:
  ssh -o BatchMode=yes root@192.168.100.2 "sed -i 's/^enable: 1/enable: 0/' /etc/pve/firewall/102.fw && pve-firewall restart"
  # Disattivazione totale cluster (se problemi su OPNsense / bridge):
  ssh -o BatchMode=yes root@192.168.100.2 "sed -i 's/^enable: 1/enable: 0/' /etc/pve/firewall/cluster.fw && systemctl stop pve-firewall && pve-firewall stop && iptables-save | grep -c PVEFW || true"
  ```
  *(Atteso: `0` regole `PVEFW` residue.)*
- **Rollback Selettivo SSH (`CT 102`)**:
  ```bash
  ssh -o BatchMode=yes root@192.168.100.2 "pct exec 102 -- bash -c 'rm -f /etc/ssh/sshd_config.d/00-hardening.conf && [ -f /root/99-hardening.conf.bak-2026-12-23 ] && cp -a /root/99-hardening.conf.bak-2026-12-23 /etc/ssh/sshd_config.d/99-hardening.conf || true; sshd -t && systemctl restart ssh.service'"
  ```
- **Rollback Completo `CT 102` da Snapshot LVM-thin** *(solo prima del Passo 1.6)*:
  ```bash
  ssh -o BatchMode=yes root@192.168.100.2 "pct stop 102 && pct rollback 102 pre-hardening-2026-12-23 && pct start 102"
  ```
  *(Se dopo il rollback il token `agy` risultasse scaduto, eseguire `pct exec 102 -- runuser -u olindo -- /home/olindo/.local/bin/agy login --no-browser` e completare il codice OAuth dal browser.)*
- **Rollback Revoche (`pbs`, `mcp-host`, `sudoers`, `known_hosts`, `keys.txt`)**:
  - `pbs` / `mcp-host`: ripristinare `authorized_keys.bak-2026-12-23` con `install -m 600`.
  - `sudoers`: spostare `/root/sudoers-*.bak-2026-12-23` di nuovo in `/etc/sudoers.d/` + `visudo -c`.
  - `known_hosts`: `runuser -u olindo -- cp -a ~/.ssh/known_hosts.bak-2026-12-23 ~/.ssh/known_hosts`.
  - `keys.txt`: ricopiare con `scp` dal Mac Studio (`chmod 600`).
- **Rollback OPNsense *(Fase 2)***: ripristino da `backups/pre-antigravity-hardening-2026-12-23/opnsense-config.xml` via OOB VLAN 99 (`192.168.100.99 → 192.168.100.1`) + `xmllint --noout /conf/config.xml && configctl filter reload`.

---

## 💾 Stato di Ripristino (AI Save-State)
- **Stato Piano**: **COMPLETATO & ARCHIVIATO** (`2026-12-23`). Fase 0, Fase 1 e Fase 2 eseguite e verificate al 100% con tutti i gate verdi (`0.1–0.4`, `1.1–1.5`, `2.1–2.4`). Snapshot `pre-hardening-2026-12-23` e `pre-fase2-2026-12-23` eliminati.
- **Completato in Fase 2 (`2026-12-23`)**:
  - **Passo 2.1 (Gate 2.1 VERDE)**: `miniupnpd` disabilitato su OPNsense; WireGuard nativo `wg0` (`10.10.90.1/24`, `51820/UDP`, `128.116.132.183`) attivo con peer `pixel9` (`10.10.90.2/32`), `ipad` (`10.10.90.3/32`), `macfreud` (`10.10.90.4/32`), Unbound ACL `VLANs_Allow` aggiornata con `10.10.90.0/24`, regole PF WAN/wireguard attive; file `.conf`/QR salvati in `backups/wireguard-clients-2026-12-23/` (`700`/`600`, gitignored). Verificato handshake reale da Pixel 9 su rete cellulare (`93.35.44.149:28675`) verso `192.168.100.2:8006` e `:22`.
  - **Passo 2.2 (Gate 2.2 VERDE)**: Entrypoint `mcp-antigravity` (`:8101`, `PathPrefix(/mcp)`) aggiunto su `mcp-traefik` (`docker/mcp/docker-compose.yaml` + `docker/mcp/dynamic.yaml`) con `ipAllowList: 10.10.20.11/32` e `x-bf-mcp-include-clients` forzato lato server (`arrstack,github,ragflow,kef,meross,tuya,google_contacts,kubernetes,talos`) verso `http://bifrost:4000/mcp`. `scripts/antigravity/sync-lxc-config.sh` aggiornato ed eseguito. Verificato blocco override (`opnsense`/`truenas` assenti anche con header spoofati e in Code Mode), `/api/mcp/clients` → `404`, Mac Studio → `403`, `:8100`/`:4000` invariati.
  - **Passo 2.3 (Gate 2.3 VERDE)**: Symlink `/root/.ssh/authorized_keys -> /etc/pve/priv/authorized_keys` verificato; chiave `olindo@antigravity` rimossa per blob esatto (owner `root:www-data`, mode `600` preservati). `LXC 102 → root@192.168.100.2` / `root@10.10.10.31` = `Permission denied`; Mac Studio = `uid=0(root)`.
  - **Passo 2.4 (Gate 2.4 VERDE)**: `/etc/pve/firewall/102.fw` aggiornato con `10.10.90.0/24` in `mgmt-clients` e `policy_out: DROP` (allow-list minimale DNS/MCP `:8101`/K8s `:6443`/Talos `:50000`/Internet `443,22` dopo `DROP` RFC1918), validato con `pve-firewall compile` e applicato. Aggiunte 4 regole MVC difesa-in-profondità su OPNsense `opt2` sopra `Allow All`. Suite anti-bypass e non-regressione 100% verde (`drop=0` su `conntrack`, WAN `0.0%` loss).
  - **Passo 2.5**: Snapshot `pre-fase2-2026-12-23` eliminato; `rete.json`, `wiki/entities/OPNsense.md`, `wiki/entities/PVE_FW.md`, `wiki/entities/MCP_Platform.md` aggiornati; piano archiviato.
- **Promemoria utente manuale**: verifica 2FA hardware/passkey e sessioni attive sull'account Google `o.pindaro@gmail.com`; importare i profili `ipad.conf` e `macfreud.conf` (e opzionalmente attivare On-Demand su Apple).
