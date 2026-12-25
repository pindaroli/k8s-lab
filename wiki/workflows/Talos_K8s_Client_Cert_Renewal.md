---
title: "Workflow: Rinnovo Certificati Client Talos & Kubernetes"
last_updated: "2026-12-25"
confidence: "High"
tags:
  - "#security"
  - "#talos"
  - "#k8s"
  - "#mtls"
  - "#runbook"
  - "#active"
provenance:
  - "talos-config/talosconfig"
  - "secrets-sops/talos-mcp-credentials.enc.yaml"
  - "secrets-sops/hermes-kubeconfig.enc.yaml"
---

# Rinnovo Certificati Client Talos (`os:admin`) & Kubernetes (`admin`)

Runbook operativo per il rinnovo annuale dei certificati client mTLS amministrativi di [[Talos_Cluster]] (`O=os:admin`) e Kubernetes (`CN=admin, O=system:masters`).

> [!NOTE]
> Per i certificati server HTTPS/TLS pubblici e interni gestiti da `cert-manager` (Let's Encrypt), fare riferimento a [[Certificate_Renewal]].

---

## 1. Architettura e Scadenze Root CA

- **Talos Root CA** (`O=talos`): valida fino a **`Dec 31 16:39:17 2035 GMT`**.
- **Kubernetes Root CA** (`O=kubernetes`): valida fino a **`Dec 31 16:39:17 2035 GMT`**.
- **TTL adottato (Opzione A)**: **`8760h` (1 anno)** — default nativo Talos per sia `talosconfig` sia `cluster.adminKubeconfig.certLifetime` (nessuna patch richiesta sui `controlplane-cp-0{1,2,3}.yaml`).
- **Namespace Kubernetes uniforme**: **`default`** (output pulito nativo di `talosctl kubeconfig --merge=false`).
- **Context Talos canonico**: **`talos-k8s-lab`** (endpoints e nodes: `10.10.20.143`, `10.10.20.141`, `10.10.20.142`).
  - *Nota*: `talosctl config new` genera il context con nome `admin@talos-k8s-lab`; prima della distribuzione va riallineato a `talos-k8s-lab` per compatibilità con `scripts/kubernetes/check_k8s.py` e `talos-mcp-credentials`.

---

## 2. Inventario File, Host, Permessi e Consumatori

| Host / Ambito | Percorso / Risorsa | Tipo | Permessi / Owner | Consumatore | Riavvio post-sostituzione |
| :--- | :--- | :--- | :--- | :--- | :--- |
| **Mac Studio** (`10.10.20.100`) | `talos-config/talosconfig` *(symlink → `/Users/olindo/talos-config/talosconfig`)* | `os:admin` | `0600 olindo:staff` | `talosctl` (`~/.zshrc`), `check_k8s.py` | No |
| **Mac Studio** (`10.10.20.100`) | `~/.kube/config` *(e copia `talos-config/kubeconfig.bak`)* | `system:masters` | `0600 olindo:staff` | `kubectl`, `helm`, `check_k8s.py` | No |
| **VM 101 `mcp-host`** (`10.10.20.10`) | `/opt/mcp-fleet/talos/talosconfig` | `os:admin` | `0644 olindo:olindo` | Container `mcp-talos` (bind mount `:ro` singolo file) → `mcp-traefik` `:8100` & [[Bifrost]] `:4000` | `docker restart mcp-talos` |
| **VM 101 `mcp-host`** (`10.10.20.10`) | `/opt/mcp-fleet/kubernetes/kubeconfig` | `system:masters` | `0644 olindo:olindo` | Container `mcp-kubernetes` (mount dir `:ro`) → `mcp-traefik` `:8100` & [[Bifrost]] `:4000` | `docker restart mcp-kubernetes` |
| **TrueNAS** (`10.10.20.50`) | `/mnt/stripe/truenas-docker/hermes/talosconfig` | `os:admin` | `0664 olindo:k8s` | Container `hermes-main` (bind mount `:ro` singolo file) | `sudo -n docker restart hermes-main` |
| **TrueNAS** (`10.10.20.50`) | `/mnt/stripe/truenas-docker/hermes/kubeconfig` | `system:masters` | `0664 olindo:k8s` | Container `hermes-main` (bind mount `:ro` singolo file) | `sudo -n docker restart hermes-main` |
| **Repo (SOPS)** | `secrets-sops/talos-mcp-credentials.enc.yaml` | `os:admin` | cifrato Age | Standby K8s (`mcp-system/talos-mcp-credentials`, `replicas: 0`) | — |
| **Repo (SOPS legacy)** | `secrets-sops/hermes-kubeconfig.enc.yaml` | `os:admin` | cifrato Age | Legacy inutilizzato (`hermes/hermes-kube-config`, namespace assente) | — |
| **MacBook Air (`macfreud`)** (`10.10.20.102`) | Verificare quando online | — | — | Eventuale copia locale CLI | — |

> [!IMPORTANT]
> Dopo la migrazione di `hermes-main` su `VM 101` ([[hermes-agent-pve-fw-lxc-migration]]), Hermes monterà direttamente `/opt/mcp-fleet/{talos/talosconfig,kubernetes/kubeconfig}`: non serviranno più file separati su TrueNAS.

---

## 3. Audit Scadenze in Sola Lettura (mai stampare chiavi/PEM)

```bash
python3 - <<'PY'
import re, base64, subprocess, os
b64_re = re.compile(r'([A-Za-z0-9+/]{80,}={0,2})')
for p in [
    os.path.expanduser("~/talos-config/talosconfig"),
    os.path.expanduser("~/.kube/config"),
]:
    for line in open(p):
        kh = line.split(":")[0].strip() if ":" in line else ""
        if kh in ("ca", "crt", "certificate-authority-data", "client-certificate-data"):
            m = b64_re.search(line)
            if m:
                ox = subprocess.run(
                    ["openssl", "x509", "-noout", "-subject", "-issuer", "-dates", "-serial"],
                    input=base64.b64decode(m.group(1)), capture_output=True
                )
                print(p, f"[{kh}] ->", " | ".join(l.strip() for l in ox.stdout.decode().splitlines()))
PY
```

Per `secrets-sops/*.enc.yaml`, eseguire la decrittazione solo **in memoria** (`subprocess.run(["sops", "-d", path], capture_output=True)`) senza mai scrivere chiavi o PEM su stdout.

---

## 4. Procedura di Rinnovo (Modalità `FULL`)

### Prerequisiti
- Lab in modalità **`FULL`** (tutti i nodi Control Plane `10.10.20.141/142/143` raggiungibili).
- Il `talosconfig` attuale è **ancora valido** (se scaduto, vedi §6).

### Passo 1 — Generazione in staging e Gate 1
```bash
STAGING=$(mktemp -d) && chmod 700 "$STAGING"
TS=$(date +%Y%m%d-%H%M%S)

talosctl --talosconfig /Users/olindo/talos-config/talosconfig \
  -n 10.10.20.141 config new "$STAGING/talosconfig" --roles os:admin --crt-ttl 8760h

talosctl --talosconfig "$STAGING/talosconfig" config endpoint 10.10.20.143 10.10.20.141 10.10.20.142
talosctl --talosconfig "$STAGING/talosconfig" config node 10.10.20.143 10.10.20.141 10.10.20.142

# Riallineare context name admin@talos-k8s-lab -> talos-k8s-lab
python3 -c '
import sys; p=sys.argv[1]; t=open(p).read()
t=t.replace("context: admin@talos-k8s-lab","context: talos-k8s-lab",1).replace("    admin@talos-k8s-lab:","    talos-k8s-lab:",1)
open(p,"w").write(t)
' "$STAGING/talosconfig"

talosctl --talosconfig "$STAGING/talosconfig" -n 10.10.20.141 kubeconfig --merge=false "$STAGING/kubeconfig"
```
**Gate 1**:
- `openssl x509 -noout -subject -enddate` conferma `O=os:admin` e `O=system:masters, CN=admin` con nuova scadenza (+1 anno).
- `talosctl --talosconfig "$STAGING/talosconfig" --context talos-k8s-lab -n 10.10.20.141,10.10.20.142,10.10.20.143 version --short` → 3/3 nodi CP OK.
- `kubectl --kubeconfig "$STAGING/kubeconfig" get nodes` → 3/3 `Ready`.

### Passo 2 — Rollout Mac Studio + Gate 2
- Backup `cp -p` con suffisso `.bak-$TS` (`chmod 600`) accanto a `/Users/olindo/talos-config/talosconfig`, `~/.kube/config` e `/Users/olindo/talos-config/kubeconfig.bak`.
- Sostituzione atomica (`install -m 600 ... .new && mv ...`).
- **Gate 2**: `talosctl -n 10.10.20.141,10.10.20.142,10.10.20.143 version --short` e `kubectl get nodes` OK.

### Passo 3 — Rollout VM 101 (`mcp-host`, `10.10.20.10`) + Gate 3
- Backup `.bak-$TS` di `/opt/mcp-fleet/talos/talosconfig` e `/opt/mcp-fleet/kubernetes/kubeconfig`.
- Copia atomica preservando `0644 olindo:olindo`, poi `docker restart mcp-talos mcp-kubernetes`.
- **Gate 3**:
  - `mcp-talos` e `mcp-kubernetes` `healthy`; `sha256sum` dentro i container identico allo staging.
  - Chiamata JSON-RPC `initialize` + `tools/call` (`talos_version`, `namespaces_list`) OK sia via `http://10.10.20.10:8100/{talos,kubernetes}/mcp` sia via **Bifrost** (`http://10.10.20.10:4000/mcp`).

### Passo 4 — Rollout TrueNAS (`10.10.20.50`, finché Hermes è su TrueNAS) + Gate 4
- Backup `.bak-$TS` di `/mnt/stripe/truenas-docker/hermes/{talosconfig,kubeconfig}`.
- Copia atomica preservando `0664 olindo:k8s` (`sudo -n chgrp k8s`), poi `sudo -n docker restart hermes-main`.
- **Gate 4**: `http://10.10.20.50:9119/api/health` → `200`; `sha256sum` dentro `hermes-main` identico allo staging; `talosctl` e `kubectl get nodes` funzionanti dall'interno di `hermes-main`.

### Passo 5 — Aggiornamento SOPS, Pulizia e Commit
- Backup cifrati timestampati in `/Users/olindo/talos-config/backups/`.
- Rigenerazione cifrata con `sops --encrypt --config .sops.yaml --filename-override secrets-sops/<file> ...` per `talos-mcp-credentials.enc.yaml` e `hermes-kubeconfig.enc.yaml`.
- Verifica `sops -d` in memoria + controllo assenza stringhe PEM in chiaro in `secrets-sops/*.enc.yaml`.
- `rm -rf "$STAGING"`.
- `python3 scripts/network/validate_network.py && python3 scripts/wiki/build_wiki_context.py`.

---

## 5. Rollback

Se una qualsiasi fase fallisce, ripristinare i file `.bak-$TS` sugli host coinvolti preservando i permessi originali ed eseguire `docker restart` dei container interessati (`mcp-talos`, `mcp-kubernetes`, `hermes-main`). I certificati precedenti restano validi fino alla loro scadenza naturale.

---

## 6. Recovery se `talosconfig` è già scaduto

1. I certificati client X.509 di Talos/K8s non usano CRL/OCSP: il `kubeconfig` è sempre rigenerabile con un valido `talosconfig`.
2. Se anche `talosconfig` (`os:admin`) è scaduto, usare la chiave della CA `machine.ca` presente nei file `talos-config/controlplane-cp-0*.yaml` per firmare offline un nuovo certificato client `O=os:admin` (oppure `talosctl gen config` partendo dal secrets bundle, se esportato), quindi rigenerare `kubeconfig`.

---

## 7. Registro Rinnovi

| Data rinnovo | TTL | Nuova scadenza Talos (`os:admin`) | Nuova scadenza K8s (`system:masters`) | Serial Talos | Serial K8s | Promemoria prossimo rinnovo | Note |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| **`2026-12-25`** | `8760h` (1a) | `Dec 25 19:42:30 2027 GMT` | `Dec 25 19:42:30 2027 GMT` | `4B4916994A003E1AD8BE17D7BA97BEEE` | `014790AAD42C583C0B851A62D561F2BA` | **`2027-11-25`** (GCal ID `26k6db67m19uabfn58633icdeg`) | Rinnovo completo Mac, VM 101, TrueNAS e SOPS (commit `2e253eb`); `namespace: default` uniforme. `macfreud` (`10.10.20.102`) offline al momento del rinnovo: verificare quando acceso. |

---

## Relazioni
- Complementare a: [[Certificate_Renewal]] (TLS Let's Encrypt via `cert-manager`).
- Gestisce accesso a: [[Talos_Cluster]], [[MCP_Platform]], [[Bifrost]].
- Chiude nota urgente in: [[hermes-agent-pve-fw-lxc-migration]].
