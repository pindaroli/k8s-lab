---
title: "Piano: Fix OPNsense NAT Reflection (Opzione 3B) e Allineamento NFS Proxmox/TrueNAS"
type: plan
status: archived
certified_for_ai: false
created_at: 2026-12-22
completed_at: 2026-12-22
last_updated: 2026-12-22
tags:
  - "#plan"
  - "#network"
  - "#opnsense"
  - "#truenas"
  - "#proxmox"
  - "#nfs"
  - "#security"
---

# Piano Operativo: Fix OPNsense NAT Reflection (Opzione 3B) e Allineamento NFS Proxmox/TrueNAS

> **Percorso Canonico Wiki**: `wiki/plans/opnsense-nat-reflection-and-proxmox-nfs-alignment.md` (`[[opnsense-nat-reflection-and-proxmox-nfs-alignment]]`)
> **Governance Collegata**: [[OPNsense]], [[TrueNAS]], [[PVE_FW]], [[Network_Registry]], [[Storage_Registry]]
> **Profilo Esecuzione**: Deterministico / Test-Driven — progettato con comandi atomici, guard-rail di sicurezza e gate di verifica espliciti (eseguibile in sicurezza anche da modelli medi come **Gemini Helium Medium**, rispettando alla lettera i comandi e i gate).

---

## 1. Contesto, Root Cause e Decisioni Approvate

### Root Cause Verificata Live (`2026-12-22`)
1. Su **[[OPNsense]]** (`192.168.100.1`), `<enablenatreflectionhelper>` è disabilitato (`<unset>`), mentre nel blocco XML legacy `<nat><outbound>` esistono **due regole manuali errate su `opt2` (`vtnet0_vlan20`) con `source: any` e senza filtro protocollo/porta**:
   - `nat on vtnet0_vlan20 inet from any to 10.10.20.70/32 -> (vtnet0_vlan20:0) port 1024:65535`
   - `nat on vtnet0_vlan20 inet from any to <Active_Traefik_VIP> -> (vtnet0_vlan20:0) port 1024:65535`
2. Quando `Active_Traefik_VIP = 10.10.20.50` (`ECO`, o boot `ECO → FULL`), queste regole causano **tre problemi simultanei**:
   - **Blocco NFS da VLAN 10**: riscrivono l'IP sorgente in `10.10.20.1` e la porta sorgente in `1024:65535`, causando il rifiuto su TrueNAS (`illegal port` con `allow_nonroot=false`).
   - **Bypass dell'Anti-Bypass L7 di Traefik e rate-limit Jellyfin compromesso**: `from any` fa SNAT in `10.10.20.1` anche sul **traffico WAN HTTPS (`443`)**, facendo matchare `ClientIP('10.0.0.0/8')` sui router Traefik esterni (in `ECO` e `FULL`) e concentrando tutti i client remoti Jellyfin in un unico bucket `10.10.20.1`.
   - **SNAT su traffico WAN P2P e SSH**: in `ECO` riscrive in `10.10.20.1` tutti i peer in ingresso di qBittorrent (`30661/TCP+UDP`), e su `olilab-worker` (`10.10.20.70:22`) nasconde l'IP sorgente reale a `sshd`.
3. Su **[[PVE_FW]]** (`192.168.100.2`, `default via 192.168.100.1 dev vmbr0`), lo storage `backup-proxmox` (`server 10.10.20.50`) non ha il filtro `nodes`, tentando il mount da `pve-fw` (`192.168.100.2`) con conseguente routing asimmetrico verso TrueNAS (`enp8s0` su `192.168.100.50/24`).
4. Su **[[TrueNAS]]** (`10.10.20.50`), durante il debug è stato temporaneamente aggiunto `hosts: ['10.10.20.1']` sull'export NFS `/mnt/oliraid/backup-proxmox` (ID `3`).

### Decisioni Architetturali Approvate ("Opzione 3 + Fix OPNsense 3B")
| # | Componente | Azione Approvata |
| :- | :--- | :--- |
| **1** | **TrueNAS (`10.10.20.50`)** | Ripristinare `hosts: []` sull'export NFS ID `3` (`/mnt/oliraid/backup-proxmox`), lasciando `networks: ['10.10.10.0/24']` e `allow_nonroot: false`. |
| **2** | **Proxmox (`/etc/pve/storage.cfg`)** | Mantenere `server 10.10.20.50` per `backup-proxmox` e `truenas-media`; impostare `nodes pve2,pve1` su `backup-proxmox` via `pvesm set`. |
| **3** | **OPNsense (`192.168.100.1`, Opzione 3B)** | Abilitare **`Automatic outbound NAT for Reflection`** (`enablenatreflectionhelper = "yes"`, lasciando `disablenatreflection = "yes"` così agisce solo sui 2 port-forward `purenat`) ed **eliminare entrambe le regole manuali legacy su `opt2`** (`Active_Traefik_VIP` e `10.10.20.70/32`), preservando intatta la regola `wan` (`10.10.0.0/16`). |
| **4** | **Stati `pf` & Verifica** | Eseguire `kill_states` su `10.10.20.50`, verificare `pfctl -sn`, `pfctl -ss`, mount NFS reale da VLAN 10 (`pbs` `10.10.10.100`) e `pvesm status` su `pve-fw`. |
| **5** | **Governance Wiki** | Documentare `enablenatreflectionhelper` in [[OPNsense]], archiviare questo piano e rigenerare `todo.md` / `wiki_context.md`. |

---

## 2. Fasi Operative (Eseguire in Ordine Stretto)

> [!CAUTION]
> **Guard-rail OPNsense**: NON rimuovere né modificare MAI la regola Outbound NAT `[0]` su `wan` (`10.10.0.0/16` — `"NAT per VLAN Interne"`). Lo script PHP della Fase 3 integra un'asserzione bloccante che rifiuta il salvataggio se tale regola non è presente.

### Fase 0 — Backup Preventivi (Zero Impatto)
- [x] **0.1**: Salvare backup timestampati in locale (`backups/pre-nat-reflection-fix-2026-12-22/`, `chmod 600`) di `/conf/config.xml` OPNsense, `/etc/pve/storage.cfg` Proxmox e export NFS ID `3` TrueNAS:
  ```bash
  mkdir -p backups/pre-nat-reflection-fix-2026-12-22 && chmod 700 backups/pre-nat-reflection-fix-2026-12-22
  ssh -o BatchMode=yes root@192.168.100.1 'cat /conf/config.xml' > backups/pre-nat-reflection-fix-2026-12-22/opnsense-config.xml
  ssh -o BatchMode=yes root@192.168.100.2 'cat /etc/pve/storage.cfg' > backups/pre-nat-reflection-fix-2026-12-22/storage.cfg
  ssh -o BatchMode=yes olindo@10.10.20.50 'sudo midclt call sharing.nfs.get_instance 3' > backups/pre-nat-reflection-fix-2026-12-22/truenas-nfs-id3.json
  chmod 600 backups/pre-nat-reflection-fix-2026-12-22/*
  ls -la backups/pre-nat-reflection-fix-2026-12-22/
  ```
  - **Gate 0.1**: Tutti e 3 i file esistono e hanno dimensione > 0 byte.

---

### Fase 1 — TrueNAS: Pulizia Export NFS `/mnt/oliraid/backup-proxmox` (ID 3)
- [x] **1.1**: Rimuovere l'host temporaneo `10.10.20.1` dall'export ID `3` lasciando `networks: ['10.10.10.0/24']`:
  ```bash
  ssh -o BatchMode=yes olindo@10.10.20.50 "sudo midclt call sharing.nfs.update 3 '{\"hosts\": []}'"
  ```
- [x] **1.2**: Verificare sia via `midclt` sia via `exportfs -v` che resti solo `10.10.10.0/24` con `secure` (`allow_nonroot=false`):
  ```bash
  ssh -o BatchMode=yes olindo@10.10.20.50 "sudo midclt call sharing.nfs.get_instance 3 && echo '---' && sudo exportfs -v | grep -A 2 backup-proxmox"
  ```
  - **Gate 1.2**: `"hosts": []`, `"networks": ["10.10.10.0/24"]`, assenza di `10.10.20.1` in `exportfs -v`.

---

### Fase 2 — Proxmox (`pve-fw`): Restrizione Nodi su `backup-proxmox`
- [x] **2.1**: Applicare `nodes pve2,pve1` sullo storage `backup-proxmox` tramite CLI ufficiale `pvesm set` (evitando edit manuali di `/etc/pve/storage.cfg`):
  ```bash
  ssh -o BatchMode=yes root@192.168.100.2 "pvesm set backup-proxmox --nodes pve2,pve1"
  ```
- [x] **2.2**: Verificare `/etc/pve/storage.cfg` e `pvesm status` su `pve-fw`:
  ```bash
  ssh -o BatchMode=yes root@192.168.100.2 "grep -A 6 'nfs: backup-proxmox' /etc/pve/storage.cfg && echo '---' && pvesm status"
  ```
  - **Gate 2.2**: `backup-proxmox` mostra `nodes pve2,pve1` in `storage.cfg`; `pvesm status` restituisce **zero errori `mount.nfs`** con `backup-proxmox` `disabled`, `truenas-media` `disabled` e `pbs` `active`.

---

### Fase 3 — OPNsense (Opzione 3B): `Automatic outbound NAT for Reflection` + Pulizia Regole Legacy `opt2`
- [x] **3.1**: Eseguire prima il **dry-run in sola lettura** per confermare l'esatto indice delle regole:
  ```bash
  ssh -o BatchMode=yes root@192.168.100.1 'php -r '\''
  require_once("/usr/local/etc/inc/util.inc");
  require_once("/usr/local/etc/inc/config.inc");
  foreach ($config["nat"]["outbound"]["rule"] ?? [] as $i => $r) {
      $iface = $r["interface"] ?? "";
      $dst = $r["destination"]["address"] ?? (!empty($r["destination"]["any"]) ? "any" : "");
      $src = $r["source"]["network"] ?? "";
      $descr = $r["descr"] ?? "";
      $remove = ($iface === "opt2" && in_array($dst, ["10.10.20.70/32", "Active_Traefik_VIP"], true));
      echo "[$i] iface=$iface src=$src dst=$dst descr=\"$descr\" -> " . ($remove ? "REMOVE" : "KEEP") . "\n";
  }
  echo "enablenatreflectionhelper=" . ($config["system"]["enablenatreflectionhelper"] ?? "<unset>") . "\n";
  '\'''
  ```
  - **Gate 3.1**: Deve stampare esattamente `[0] iface=wan ... -> KEEP` e **solo** `[1]` (`10.10.20.70/32`) e `[2]` (`Active_Traefik_VIP`) come `REMOVE`. In caso diverso, **FERMARSI**.
- [x] **3.2**: Applicare atomicamente via `write_config()` (con backup automatico OPNsense e guard-rail sulla regola `wan`), validare l'XML e ricaricare `pf`:
  ```bash
  ssh -o BatchMode=yes root@192.168.100.1 'php -r '\''
  require_once("/usr/local/etc/inc/util.inc");
  require_once("/usr/local/etc/inc/config.inc");
  $orig = $config["nat"]["outbound"]["rule"] ?? [];
  $kept = [];
  $removed = 0;
  $has_wan = false;
  foreach ($orig as $r) {
      $iface = $r["interface"] ?? "";
      $dst = $r["destination"]["address"] ?? (!empty($r["destination"]["any"]) ? "any" : "");
      if ($iface === "opt2" && in_array($dst, ["10.10.20.70/32", "Active_Traefik_VIP"], true)) {
          $removed++;
          continue;
      }
      if ($iface === "wan" && (($r["source"]["network"] ?? "") === "10.10.0.0/16")) {
          $has_wan = true;
      }
      $kept[] = $r;
  }
  if (!$has_wan) {
      fwrite(STDERR, "ABORT: regola WAN 10.10.0.0/16 non trovata, nessuna modifica scritta!\n");
      exit(1);
  }
  $config["nat"]["outbound"]["rule"] = array_values($kept);
  $config["system"]["enablenatreflectionhelper"] = "yes";
  write_config("Enable Automatic outbound NAT for Reflection (3B) and remove legacy opt2 SNAT rules");
  echo "OK: removed=$removed, kept=" . count($kept) . ", enablenatreflectionhelper=yes\n";
  '\'' && xmllint --noout /conf/config.xml && configctl filter reload'
  ```
- [x] **3.3**: Svuotare gli stati `pf` preesistenti verso `10.10.20.50` (per eliminare subito i vecchi stati SNAT `10.10.20.1` su porta `30661`):
  ```bash
  ssh -o BatchMode=yes root@192.168.100.1 "pfctl -k 10.10.20.50 && pfctl -k 0.0.0.0/0 -k 10.10.20.50"
  ```

---

### Fase 4 — Verifica End-to-End (Test-Driven Gates Obbligatori)
- [x] **4.1 — Audit `pfctl -sn` su OPNsense**:
  ```bash
  ssh -o BatchMode=yes root@192.168.100.1 "pfctl -sn | grep -E '^nat on (vtnet1|vtnet0_vlan20)'"
  ```
  - **Gate 4.1**:
    1. Presente `nat on vtnet1 inet from 10.10.0.0/16 to any -> (vtnet1:0) port 1024:65535`.
    2. **Assente** qualsiasi regola `nat on vtnet0_vlan20 inet from any ...`.
    3. Presenti le 2 regole scoped generate automaticamente:
       - `nat on vtnet0_vlan20 inet proto tcp from (vtnet0_vlan20:network) to <Active_Traefik_VIP> port = https -> (vtnet0_vlan20) port 1024:65535`
       - `nat on vtnet0_vlan20 inet proto tcp from (vtnet0_vlan20:network) to 10.10.20.70 port = ssh -> (vtnet0_vlan20) port 1024:65535`
- [x] **4.2 — Test Reale Mount NFS da VLAN 10 (`pbs` `10.10.10.100`) verso `10.10.20.50`**:
  *(Dimostra end-to-end che un host VLAN 10 monta `/mnt/oliraid/backup-proxmox` su `10.10.20.50` con `allow_nonroot=false` mentre `Active_Traefik_VIP = 10.10.20.50`, senza dover accendere `pve1`/`pve2`.)*
  ```bash
  ssh -o BatchMode=yes root@10.10.10.100 "mkdir -p /tmp/test-nfs-bp && mount -t nfs -o ro,timeo=50,retrans=2 10.10.20.50:/mnt/oliraid/backup-proxmox /tmp/test-nfs-bp && ls -la /tmp/test-nfs-bp/template/iso/ && umount /tmp/test-nfs-bp && rmdir /tmp/test-nfs-bp"
  ```
  - **Gate 4.2**: Exit code `0`, visibile `nocloud-amd64.iso`, directory temporanea smontata e rimossa.
- [x] **4.3 — Verifica assenza SNAT su qBittorrent `30661` e connettività Internet**:
  ```bash
  ssh -o BatchMode=yes root@192.168.100.1 "echo '=== SNAT 10.10.20.1 su 30661 (atteso vuoto) ==='; pfctl -ss | grep ':30661' | grep '10.10.20.1:' | head -n 5; echo '=== Esempio stato pulito 30661 ==='; pfctl -ss | grep '10.10.20.50:30661' | head -n 6"
  curl -fsSI --max-time 5 https://1.1.1.1 >/dev/null && echo "Internet OK"
  ```
  - **Gate 4.3**: Zero righe `10.10.20.1:` sugli stati `:30661`; `Internet OK`.
- [x] **4.4 — Verifica Hairpinning VLAN 20 (da Mac Studio `10.10.20.100` verso IP WAN `128.116.132.183:443`)**:
  ```bash
  curl -sS -o /dev/null -w "HTTP %{http_code}\n" --max-time 5 --resolve jellyfin.pindaroli.org:443:128.116.132.183 https://jellyfin.pindaroli.org/web/index.html
  ```
  - **Gate 4.4**: Risposta `HTTP 200` (o `302` verso `/web/index.html`) e stato NAT presente su `vtnet0_vlan20` senza errori TLS.
- [ ] **4.5 — Nota di verifica differita al prossimo avvio di `pve1`/`pve2` (`lab_mode_full.sh`)**:
  - Alla prima riaccensione di `pve1` e `pve2`, confermare `pvesm status` `active` su `backup-proxmox` e `truenas-media` e controllare che `/var/lib/vz/snippets/wait-for-truenas.sh` sui due nodi non punti al vecchio IP dismesso `10.10.10.50`.

---

### Fase 5 — Consolidamento Wiki & Chiusura Piano
- [x] **5.1**: Aggiungere in [OPNsense.md](file:///Users/olindo/prj/k8s-lab/wiki/entities/OPNsense.md) (Sezione 1) una nota sintetica sulla policy NAT Reflection:
  - `disablenatreflection = yes` (globale disabilitata di default) + `enablenatreflectionhelper = yes` (`Automatic outbound NAT for Reflection` attivo).
  - La reflection si abilita **solo per-rule** sui Port Forward (`natreflection = purenat`, attualmente `Traefik Ingress HTTPS` e `olilab-worker SSH`); **vietato** aggiungere regole Outbound NAT manuali su `opt2` per la reflection.
- [x] **5.2**: Aggiornare il frontmatter di questo piano a `status: archived`, `certified_for_ai: false`, `completed_at: 2026-12-22`, spuntare tutte le checkbox completate e validare il repository:
  ```bash
  python3 scripts/network/validate_network.py && python3 scripts/wiki/build_wiki_context.py
  ```

---

## 3. Procedura di Rollback Rapido (< 1 min)

In caso di anomalia imprevista su OPNsense, Proxmox o TrueNAS:
1. **OPNsense**:
   ```bash
   ssh -o BatchMode=yes root@192.168.100.1 'cp /conf/config.xml /conf/config.xml.failed'
   cat backups/pre-nat-reflection-fix-2026-12-22/opnsense-config.xml | ssh -o BatchMode=yes root@192.168.100.1 'cat > /conf/config.xml && xmllint --noout /conf/config.xml && configctl filter reload'
   ```
2. **Proxmox**:
   ```bash
   ssh -o BatchMode=yes root@192.168.100.2 "pvesm set backup-proxmox --delete nodes"
   ```
3. **TrueNAS**:
   ```bash
   ssh -o BatchMode=yes olindo@10.10.20.50 "sudo midclt call sharing.nfs.update 3 '{\"hosts\": [\"10.10.20.1\"]}'"
   ```
