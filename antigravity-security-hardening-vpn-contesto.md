# Contesto Specifico: `antigravity-security-hardening-vpn` (v2)

## 1. Scheda del Piano
- **Titolo**: Piano: Hardening Antigravity Headless (`LXC 102`) e Isolamento Control Plane via WireGuard
- **Percorso Piano**: `wiki/plans/antigravity-security-hardening-vpn.md`
- **Stato**: `active` (`certified_for_ai: true`, revisione v2 consolidata il `2026-12-23`)
- **Tecnologie**: Proxmox VE 9.3.1 (Debian 13 Trixie, kernel `7.0.14-30-pve`, cluster 3 nodi `pmxcfs`), Proxmox VE Firewall (`pve-firewall` / `nftables`), LXC unprivileged (`nesting=1`), OpenSSH (`ssh.socket` → `ssh.service`), OPNsense 26.7 (kernel WireGuard `if_wg`, `pf`, `/conf/config.xml`), Bifrost `v2.9.2` (MCP Gateway), Traefik `v3.8.3`, Google OAuth / `agy remote-control`.
- **Indice Sezioni**:
  1. Contesto, Evidenze Live e Decisioni Architetturali (Filosofia B — Doppio Livello)
  2. Mappa dei File Coinvolti
  3. Fasi Operative e Verifiche (Fase 0 Pre-flight & Snapshot, Fase 1 Hardening `LXC 102` + Proxmox FW + Audit OPNsense, Fase 2 WireGuard OPNsense + Isolamento Control Plane & Bifrost)
  4. Piano di Rollback
  5. Stato di Ripristino (AI Save-State)

## 2. Nodi, IP e Rete Pertinenti (da `rete.json`)
- **`pve-fw`**: Proxmox VE 9.3.1 (`quorum_votes=3` su 5 → quorate da solo in `ECO`/`OFF`), 16 GB RAM (`~15 GiB` usabili), OOB `vmbr0` `192.168.100.2/24` (VLAN 99), VLAN 10 `vmbr1.10` `10.10.10.31/24`. Ospita:
  - `VM 100` (`opnsense`, OPNsense 26.7, 6 GiB RAM `balloon=0`, WAN Eolo IP statico `128.116.132.183/28` su `vtnet1` VLAN 100, Trunk LAN `vtnet0` VLAN `1,10,20,30,99`)
  - `VM 101` (`mcp-host`, Debian 13, `10.10.20.10/24`, VLAN 20, 5 GiB RAM — flotta 14 server MCP su `mcp-traefik :8100`, `homelab-executor :2222`, `bifrost :4000`, `bge-m3-embed`)
  - `CT 102` (`antigravity`, Debian 13 unprivileged `nesting=1`, `10.10.20.11/24`, VLAN 20, GW `10.10.20.1`, DNS `192.168.2.254`, 2 vCPU, 4 GiB RAM, 2 GiB Swap)
- **Cluster Proxmox `HomeLab`**: `pve1` (`10.10.10.11` / OOB `192.168.100.11`), `pve2` (`10.10.10.21` / OOB `192.168.100.21`), `pve-fw` (`10.10.10.31` / OOB `192.168.100.2`). In modalità `ECO`/`OFF`, `pve1` e `pve2` sono spenti.
- **PBS & TrueNAS**: `pbs` (`10.10.10.100`, VM su TrueNAS VLAN 10 — backup giornalieri `03:00` OPNsense, `03:15` `mcp-host`, `03:30` `CT 102`); `truenas` (`10.10.20.50` / OOB `192.168.100.50`).
- **Workstation censite (`rete.json`)**:
  - `olindo-macstudio`: `10.10.20.100` (`en0`), `10.10.20.101` (`en1` Wi-Fi), `192.168.100.99` (OOB VLAN 99), `192.168.2.99` (Transit VLAN 1). *Anomalia osservata nei test: IP dinamico `10.10.20.203` da verificare in Fase 0.*
  - `macfreud` (MacBook Air M4): `10.10.20.102` (VLAN 20 Wi-Fi).
- **OPNsense `opt2` (`LAN_CLIENT`, VLAN 20)**: policy attuale `Allow All`, quindi `10.10.20.11` raggiunge oggi sia VLAN 10 sia VLAN 99 OOB.
- **DNS**: Unbound interno `antigravity.pindaroli.org` → `10.10.20.11`; Cloudflare `pindaroli.org` verificato privo di record `antigravity` e wildcard `*.pindaroli.org`.

## 3. Storage ZFS & Share NFS Pertinenti (da `storage.json`)
- Nessuna modifica ZFS/NFS prevista. `CT 102` usa `local-lvm` NVMe (LVM-thin, 25 GiB) su `pve-fw`, che supporta snapshot atomici `pct snapshot` / `pct rollback`, oltre al backup PBS giornaliero alle `03:30` su `pbs-truenas` (`10.10.10.100`).

## 4. Vincoli Architetturali & Golden Rules (da `GEMINI.md`)
- **External vs Internal Access**: servizi esposti via Cloudflare con OAuth2; `antigravity` usa il relay outbound Google OAuth (`https://antigravity.google.com`) senza record Cloudflare né port-forward WAN.
- **Passwordless SSH Mandate**: vietato hardcodare password; solo chiavi SSH (`ssh -o BatchMode=yes`).
- **Gate su Azioni Distruttive / Alto Rischio**: nessuna modifica firewall/routing/hypervisor ad alto rischio senza verifica preventiva, backup e conferma utente.
- **Verifica Test-Driven Obbligatoria**: ogni passo deve avere gate positivi e negativi espliciti.
- **Wiki-First**: dopo modifiche alla wiki, eseguire `python3 scripts/network/validate_network.py && python3 scripts/wiki/build_wiki_context.py`.

## 5. Decisioni Già Consolidate (Non Ridiscutere Salvo Criticità P0/P1)
1. **Filosofia B (Doppio Livello)**: Google OAuth per app e `LXC 102`; Control Plane critico (`OPNsense` incluso `opnsense-mcp`, `pve-fw`, `PBS`, `truenas-mcp`) isolato da `LXC 102` e accessibile da remoto solo via **WireGuard nativo su OPNsense**.
2. **Proxmox Firewall su `CT 102`** (`ufw` rimosso dal piano): `cluster.fw` default `ACCEPT`, `102.fw` `IN DROP` + `ipfilter=1` + `macfilter=1`, whitelist SSH `22/tcp` solo per i Mac (`.100`/`.101`/`.102`/OOB `.99`) + futura VPN `10.10.90.0/24`.
3. **Revoche immediate in Fase 1**: SSH `root@pbs`, SSH `mcp-host`, `sudo NOPASSWD` su `olindo` in `CT 102`. Mantenuti `sops/age/keys.txt` e `.talos/config` su `CT 102`.
4. **Budget RAM `pve-fw`**: `CT 102` resta a `4 GiB` per ora, con verifica `free -h` in Fase 0.

## 6. Aree di Verifica Specifiche per il Consulto (Sonnet 5.5 Medium)
1. **Sicurezza attivazione `cluster.fw` su cluster Proxmox 3 nodi (`pve1`/`pve2` spenti in `ECO`, `pve-fw` quorate da solo)**: verificare se abilitare `/etc/pve/firewall/cluster.fw` (`enable: 1`, `policy_in: ACCEPT`, `policy_out: ACCEPT`) ha effetti collaterali imprevisti sul forwarding del bridge VLAN-aware `vmbr1` (traffico `VM 100` OPNsense, `VM 101` `mcp-host`, VLAN 100 WAN Eolo, Corosync dual-ring, o al prossimo boot di `pve1`/`pve2` in modalità `FULL`), e se `proxmox-firewall` (`nftables`) su PVE 9.3.1 richiede opzioni specifiche in `cluster.fw` o `host.fw`.
2. **Sintassi e semantica esatta di `/etc/pve/firewall/102.fw` (`ipfilter`, `macfilter`, `ndp`, `radv`, `[IPSET ipfilter-net0]`)**: verificare che i nomi delle chiavi e dell'IPSET siano 100% validi su Proxmox VE 9.3.1 (in particolare per evitare blocchi ARP/NDP o problemi con traffico verso il gateway `10.10.20.1` e DNS `192.168.2.254`).
3. **Effetto della rimozione `sudo NOPASSWD` su `olindo` in `LXC 102`**: verificare se qualche tool/script in `LXC 102` (`agy`, `sync-lxc-config.sh`, daemon `systemd --user`) presupponga `sudo` o se è 100% pulito rimuoverlo.
4. **Enforcement server-side del filtro MCP su Bifrost in Fase 2**: il piano segnala che l'header client-side `x-bf-mcp-include-clients` potrebbe essere aggirato se `LXC 102` inviasse una richiesta HTTP senza header verso `10.10.20.10:4000/mcp`. Verificare quale meccanismo KISS è realmente supportato da **Bifrost `v2.9.2`** (Virtual Key con lista client MCP consentiti? O router Traefik dedicato su `mcp-traefik` con `headers.customRequestHeaders` che sovrascrive/inietta forzatamente `x-bf-mcp-include-clients` lato server per la sorgente `10.10.20.11`?).
5. **Confronto Opzione B (`pmxcfs` key removal) vs `RevokedKeys` locale su `pve-fw` + eventuali corner case di `pct snapshot` / `pct rollback` su `CT 102`** (inclusa persistenza token `agy` dopo rollback).
6. **Completezza e assenza di errori nei comandi di Fase 0, Fase 1 e Rollback**: verificare che ogni comando sia copiabile, idempotente, sicuro contro lockout e coerente con Debian 13 + Proxmox VE 9.3.1 + OPNsense 26.7.
