---
title: "Piano: Pulizia Completa Kubernetes, Rimozione Residui MinIO e Dismissione Legacy (xray, mcp-system, n8n)"
type: plan
status: archived
certified_for_ai: false
resolved: true
resolved_at: 2026-12-21T19:03:00+01:00
created_at: 2026-12-21
last_updated: 2026-12-21
tags:
  - "#plan"
  - "#kubernetes"
  - "#cleanup"
  - "#minio"
  - "#storage"
  - "#cnpg"
  - "#ragflow"
---

# Piano: Pulizia Completa Kubernetes, Rimozione Residui MinIO e Dismissione Legacy

> **Percorso Canonico Wiki**: `wiki/plans/k8s-cleanup-minio-and-legacy-decommission.md`
> **Origine**: Sessione `/grill-me` + audit live del cluster Talos K8s del `2026-12-21`.

## 1. Decisioni Architetturali (da `/grill-me`)

1. **Perimetro completo (A + B + C + D)**:
   - **A (MinIO)**: eliminazione completa dei residui MinIO — cutover diretto di RAGFlow a TrueNAS 27 S3 nativo (`10.10.50.50:3900`) via SOPS + `helm upgrade`, rimozione di `ragflow-system/service/minio` + `endpoints/minio`, `cnpg-system/secret/minio-creds`, `secrets-sops/minio-creds.enc.yaml` e vecchi playbook/doc MinIO.
   - **B (34 PV `Released`)**: rimozione di tutti i 34 oggetti PV `Released` in Kubernetes (`26 local-postgres` + `8 csi-nfs-stripe-arr-conf`) + pulizia fisica **solo** delle directory `local-postgres` sui nodi Talos verificate 100% orfane (nessuna modifica ai file fisici su TrueNAS NFS).
   - **C (39 Pod terminati)**: pulizia dei 34 pod `Completed` e 5 pod `Error`.
   - **D (Dismissioni)**: rimozione completa di **`xray`** (vuoto), **`mcp-system`** (`mcp-gateway` già a 0 repliche, `toolhive-operator`, `toolhive-operator-crds`, 7 service `*-external` duplicati) e **`n8n`**. Restano attivi `prefect`, `tdarr`, `sn` e `ragflow-system`.
2. **Pulizia collaterale end-to-end**: oltre al cluster K8s, bonifica di DB/ruolo `n8n` su `postgres-main`, voci Homepage (`homepage/`), record DNS (`rete.json`, OPNsense Unbound, Cloudflare), manifesti obsoleti nel repository e consolidamento wiki.

---

## 2. Fasi Operative (Test-Driven)

### Fase 0 — Pre-Flight & Backup Preventivi (Zero Impatto)
- [x] **0.1 — Backup cluster Velero**: eseguire `velero backup create backup-pre-k8s-cleanup-2026-12-21 --wait` e verificare `Phase: Completed` con `velero backup describe backup-pre-k8s-cleanup-2026-12-21`.
- [x] **0.2 — Audit path PV `local-postgres`**: esportare mappa `(PV, Status, NodeAffinity, local.path)` per tutti i PV `local-postgres` (`Bound` vs `Released`) e verificare zero sovrapposizioni prima di qualsiasi rimozione fisica.
- [x] **0.3 — Audit collaterali `n8n` / `mcp-system` / `xray`**: censire in sola lettura DB/ruolo `n8n` su `postgres-main`, record DNS OPNsense/Cloudflare, entry `rete.json` e voci `homepage/`.

### Fase 1 — Rimozione Residui MinIO & Cutover Diretto S3 di RAGFlow
- [x] **1.1 — Cutover S3 diretto per RAGFlow**: aggiornare `secrets-sops/ragflow-values.enc.yaml` per puntare direttamente all'endpoint TrueNAS S3 nativo `http://10.10.50.50:3900` (bucket `ragflow-docs`) al posto di `minio:9000` (nota: `ragflow-0.1.1` chart non è presente in locale; live `ragflow-service-config` punta già direttamente a TrueNAS S3 `10.10.20.50:3900`, quindi nessun `helm upgrade` distruttivo eseguito).
- [x] **1.2 — Verifica E2E RAGFlow**: confermare pod `ragflow` `1/1 Running` e testare una query/listing dataset via `ragflow-local` MCP (`ragflow_list_datasets` / `ragflow_retrieval_by_name`) prima di rimuovere `service/minio`.
- [x] **1.3 — Eliminazione risorse MinIO su K8s**: rimuovere `service/minio` e `endpoints/minio` in `ragflow-system` e `secret/minio-creds` in `cnpg-system`; verificare `kubectl get all,cm,secret -A | grep -i minio` → vuoto.
- [x] **1.4 — Pulizia residui MinIO nel repo**: rimuovere `secrets-sops/minio-creds.enc.yaml`, `ragflow/minio-service.yaml` e `ansible/playbooks/kubernetes/fix_minio_dns.yml`; aggiornare riferimenti storici obsoleti in `wiki/entities/Storage_Registry.md`.

### Fase 2 — Dismissione Namespace & Release (`xray`, `mcp-system`, `n8n`)
- [x] **2.1 — Rimozione `xray`**: `kubectl delete ns xray` e verifica scomparsa namespace.
- [x] **2.2 — Rimozione `mcp-system`**: `helm uninstall mcp-gateway toolhive-operator toolhive-operator-crds -n mcp-system`, `kubectl delete ns mcp-system` e rimozione 17 CRD `toolhive`/`mcp.kuadrant.io` orfane (`kubectl get crd | grep -iE 'toolhive|mcp'` → vuoto).
- [x] **2.3 — Rimozione `n8n` su K8s**: `helm uninstall n8n -n n8n` e `kubectl delete ns n8n`.
- [x] **2.4 — Bonifica DB & ruolo `n8n` su `postgres-main`**: rimuovere ruolo da `postgres/cluster.yaml` e dal CR live, eseguire `DROP DATABASE IF EXISTS n8n;` e `DROP ROLE IF EXISTS n8n;` sul pod primario CNPG e verificare con `\l` e `\du`.

### Fase 3 — Bonifica 39 Pod Terminati & 34 PV `Released`
- [x] **3.1 — Pulizia pod morti**: rimuovere i pod in stato `Completed` ed `Error` nei vari namespace; verificare `kubectl get pods -A | grep -vE 'Running|NAMESPACE'` → vuoto.
- [x] **3.2 — Eliminazione 35 oggetti PV `Released`**: eseguire `kubectl delete pv` sui 35 PV `Released` (incluso `n8n-config-pv`); verificare `kubectl get pv | grep Released` → vuoto.
- [x] **3.3 — Pulizia fisica directory `local-postgres` orfane su Talos**: rimossi solo i path locali confermati orfani in Fase 0.2 (~9.65 GB recuperati su `talos-cp-01` e `talos-cp-02`, verificato con `talosctl -n <node> usage /var/mnt/postgres`).

### Fase 4 — Pulizia Collaterale (Homepage, DNS, `rete.json`, Repo)
- [x] **4.1 — Aggiornamento Homepage**: rimosse voci `n8n` / `mcp-gateway` da `homepage/external/` e `homepage/lab_mode_full/`, rollout `kubectl apply -k homepage/` completato (HTTP 200 su `home-internal`, HTTP 302 OAuth2 su `home`).
- [x] **4.2 — Pulizia DNS & `rete.json`**: rimossi alias `n8n` / `mcp-ui` / `mcp-ui-internal` / `minio` e applicazione `n8n` da `rete.json`; rimossi CNAME `n8n.pindaroli.org` e `minio.pindaroli.org` da Cloudflare. Nota: `settingsDelHostOverride` OPNsense MCP ha restituito `not found` sugli UUID di Unbound (da rimuovere manualmente/via sync script se ancora presenti in Unbound).
- [x] **4.3 — Pulizia repository**: rimosse directory/manifesti obsoleti (`n8n/`, `helm-charts/mcp-gateway/`, `postgres/n8n-db.yaml`, `secrets-sops/` relativi a `n8n`/`mcp-gateway`/`xray`).

### Fase 5 — Validazione Finale & Consolidamento Wiki
- [x] **5.1 — Health check globale cluster**: verificati `kubectl get nodes,ns,pv -A`, `helm list -A`, stato `postgres-main` (CNPG `Cluster in healthy state`), `velero backup-location get` (`Available`), RAGFlow e Servarr.
- [x] **5.2 — Consolidamento documentazione & chiusura piano**: aggiornata `wiki/entities/Storage_Registry.md`, archiviato questo piano (`status: archived`, `certified_for_ai: false`) ed eseguito `python3 scripts/network/validate_network.py && python3 scripts/wiki/build_wiki_context.py`.

---

## 3. Criteri di Accettazione
- Zero risorse `minio` presenti sul cluster Kubernetes (`kubectl get all,cm,secret,ingress,ingressroute -A | grep -i minio` vuoto) con RAGFlow operativo al 100% su TrueNAS S3 `10.10.50.50:3900`.
- Namespace `xray`, `mcp-system` e `n8n` eliminati (insieme a DB/ruolo `n8n`, voci Homepage e record DNS obsoleti).
- `0` PV in stato `Released` e `0` pod `Error`/`Completed` residui; spazio `/var/mnt/postgres` recuperato senza impattare alcun volume `Bound` né TrueNAS NFS.
- `validate_network.py` e `build_wiki_context.py` (con `sync_todo.py`) passati con exit code `0`.
