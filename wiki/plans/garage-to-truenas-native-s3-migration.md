---
title: "Piano: Migrazione Object Storage S3 da Garage al Servizio S3 Nativo di TrueNAS 27.0.0"
type: plan
status: active
certified_for_ai: true
created_at: 2026-12-12
tags:
  - "#plan"
  - "#truenas"
  - "#s3"
  - "#garage"
  - "#storage"
  - "#cnpg"
  - "#velero"
  - "#ragflow"
  - "#backup"
---

# Piano Operativo: Migrazione Object Storage S3 da Garage al Servizio S3 Nativo di TrueNAS 27.0.0

> **Percorso Canonico Wiki**: `wiki/plans/garage-to-truenas-native-s3-migration.md` (alias: `[[garage-to-truenas-native-s3-migration]]`)
> **Governance Collegata**: [[TrueNAS]], [[truenas-27-migration]], [[garage-scrutiny-truenas-docker-migration]], [[Homepage]], [[SCHEMA]].

---

## 1. Contesto, Verifiche Live e Decisioni Architetturali (`/grill-me`)

A seguito dell'upgrade di **TrueNAS SCALE (`10.10.20.50`)** alla versione **`27.0.0`**, è disponibile il **servizio Object Storage S3 nativo integrato su OpenZFS** (dove ogni bucket corrisponde a un child dataset ZFS con snapshot, compressione e replica nativi).

### 1.1 Fotografia dello Stato Attuale (Verificato Live)
- **PBS (`10.10.10.100`)**: non utilizza Garage né S3 (`/etc/proxmox-backup/s3.cfg` vuoto; usa lo Zvol locale `oliraid/pbs-store-vol` montato su `/mnt/datastore/pbs-store`). Non è impattato dalla migrazione.
- **Garage (`10.10.20.50:3900`, container `dxflrs/garage:v2.3.0`)**: ospita i **3 bucket S3** dell'homelab (tutti accessibili tramite l'unica chiave `GKa73f49d96bda5d51199ff4b1` / `minio-migration-key`, occupazione fisica totale su ZFS `oliraid/garage-data`: **3.42 GB**):
  1. **`postgres-wal`**: **160.2 GB logici** (9.557 oggetti) — backup Barman e WAL archiving di **CloudNativePG** (`postgres-main`, namespace `cnpg-system`).
  2. **`velero`**: **620.3 MB** (210 oggetti) — backup dichiarativi del cluster Kubernetes **Velero** (namespace `velero`, release `velero-11.3.2`).
  3. **`ragflow-docs`**: **242.1 MB** (2.450 oggetti) — documenti indicizzati da **RAGFlow** (namespace `ragflow-system`, release `ragflow-0.1.1`).
- **Vincolo Porta `9000` su TrueNAS**: la porta di default `9000` del servizio S3 di TrueNAS è **già occupata** dal container Docker `webhook-normalizer` (`0.0.0.0:9000->9000/tcp`).
- **Vincolo Backup Pool `stripe`**: il pool NVMe `stripe` (3.29 TB liberi, non ridondato, `compression=lz4`) ha snapshot task per singolo dataset e replica su `oliraid/backup-stripe` (Replication Task #3) **solo** `stripe/k8s-arr` e `stripe/truenas-docker`. Un nuovo dataset `stripe/s3` **non sarebbe coperto da backup** senza esplicita configurazione.
- **Tool di Trasferimento**: `rclone` è già disponibile nativamente su TrueNAS (`/usr/bin/rclone`).

### 1.2 Matrice delle Decisioni Approvate

| # | Ambito | Decisione Approvata | Specifica Tecnica Vincolante |
| :- | :--- | :--- | :--- |
| **1** | **Perimetro** | **Migrazione integrale 3/3 bucket + dismissione Garage** | Migrare `postgres-wal`, `velero` e `ragflow-docs` su TrueNAS 27 S3 nativo e rimuovere definitivamente Garage (Docker, Ansible, Homepage, dataset ZFS). Nessun requisito di continuità di servizio durante il cutover. |
| **2** | **Storage & Backup ZFS** | **`stripe/s3` (NVMe) + Snapshot & Replica Oraria (24×/giorno) su `oliraid/backup-stripe`** | Impostare `managed_root_dataset = "stripe/s3"` con compressione ZFS `zstd` (ottimale per comprimere i 160 GB logici di WAL Postgres). Creare un **Periodic Snapshot Task** ricorsivo **orario (`0 * * * *`, 24×/giorno, `1WEEK`)** su `stripe/s3` e aggiungerlo al **Replication Task #3** (`auto: true`, trigger immediato a ogni snapshot) verso il pool ridondato `oliraid/backup-stripe` (RPO = 1 ora). |
| **3** | **Porta & Protocollo** | **HTTP su `10.10.20.50:3900` (via porta temporanea `9005` in fase di sync)** | Avviare inizialmente TrueNAS S3 su `10.10.20.50:9005` per eseguire il sync diretto da Garage (`:3900`), poi fermare Garage e spostare il listener di TrueNAS S3 su `10.10.20.50:3900`. Tutti gli endpoint URL (`http://10.10.20.50:3900`) restano invariati. |
| **4** | **Migrazione Dati** | **`rclone sync` locale completo su tutti e 3 i bucket** | Sincronizzazione locale su TrueNAS per `postgres-wal`, `velero` e `ragflow-docs` (preservando 30 giorni di PITR Postgres e storico Velero), seguita da verifica integrità (`rclone check` / conteggio oggetti). |
| **5** | **Credenziali & Region** | **1 Access Key unica condivisa (KISS) + `region: ""` (default TrueNAS)** | Generare 1 Access Key S3 su TrueNAS associata a un utente locale non-root (`olindo` o `minio`) con permessi R/W su tutti e 3 i bucket. Lasciare `region: ""` su TrueNAS (`Empty accepts whatever a client signs for`): i client K8s mantengono la propria region attuale senza dover toccare `velero-values.yaml` né `ragflow/values-hybrid.yaml` (si aggiornano solo le credenziali nei segreti SOPS). |
| **6** | **Pulizia & Homepage** | **Distruzione immediata `oliraid/garage-data` post-verifica + rimozione card Homepage** | Dopo la validazione end-to-end dei 3 client K8s, rimuovere `garage` da `docker-compose.yaml`, distruggere `oliraid/garage-data` (previa conferma esplicita del comando distruttivo), rimuovere la card `Garage` dalle 3 dashboard Homepage (`homepage-manager`) e aggiornare `ensure_storage_on.yml` e `storage.json`. |

---

## 2. Mappa Completa dei File e delle Risorse Impattate

| Azione | Percorso / Risorsa | Descrizione |
| :--- | :--- | :--- |
| **CONFIGURAZIONE** | TrueNAS ZFS `stripe/s3` | Creazione dataset radice `stripe/s3` (`compression=zstd`), Snapshot Task ricorsivo orario (`0 * * * *`, 24×/giorno, `1WEEK`) e aggiunta al Replication Task #3 (`auto: true`) → `oliraid/backup-stripe`. |
| **CONFIGURAZIONE** | TrueNAS Native S3 (`s3.*`, `sharing.s3.*`) | Configurazione servizio S3 (listener temporaneo `10.10.20.50:9005` → definitivo `10.10.20.50:3900`, `region=""` wildcard), creazione 3 bucket (`postgres-wal`, `velero`, `ragflow-docs`) e 1 Access Key condivisa. |
| **MODIFICA (SOPS)** | `secrets-sops/garage-creds.enc.yaml` | Aggiornamento `ACCESS_KEY_ID` e `SECRET_ACCESS_KEY` per CloudNativePG (`cnpg-system`). |
| **MODIFICA (SOPS)** | `secrets-sops/velero-creds.enc.yaml` | Aggiornamento credenziali AWS/S3 (`aws_access_key_id`, `aws_secret_access_key`) per Velero (`velero`). |
| **MODIFICA (SOPS)** | `secrets-sops/ragflow-values.enc.yaml` (+ `ragflow-secrets.enc.yaml` se presente) | Aggiornamento credenziali S3/MinIO per RAGFlow (`ragflow-system`). |
| **MODIFICA** | `docker/truenas/docker-compose.yaml` (e `/mnt/stripe/truenas-docker/docker-compose.yaml`) | Rimozione definitiva del servizio `garage`. |
| **MODIFICA** | `ansible/playbooks/infrastructure/ensure_storage_on.yml` | Rinomina nel Gate 3: `Garage S3 API` → `TrueNAS Native S3 API` (porta `3900` invariata). |
| **MODIFICA** | `homepage/{external,lab_mode_full,lab_mode_eco}/services.yaml` | Rimozione della card `Garage` secondo la procedura della skill `homepage-manager` e rollout Kustomize/Docker. |
| **MODIFICA** | `storage.json` & `wiki/entities/TrueNAS.md` | Sostituzione `garage_data` con `truenas_s3` (`stripe/s3`) e aggiornamento documentazione TrueNAS. |
| **ELIMINAZIONE** | TrueNAS ZFS `oliraid/garage-data` | Distruzione finale del vecchio dataset Garage (`zfs destroy -r oliraid/garage-data`) solo a cutover 100% validato e previa conferma esplicita. |

---

## 3. Fasi Operative di Implementazione (Protocollo Test-Driven §12)

> [!IMPORTANT]
> **PROTOCOLLO D'ESECUZIONE**: Ogni singolo passo deve essere preceduto da spiegazione ed esplicita approvazione dell'utente, seguito dal relativo test di verifica reale prima di procedere al passo successivo. Poiché non è richiesta continuità di servizio, durante le fasi di sync e cutover i workload K8s che scrivono su S3 possono essere messi in pausa/fermati brevemente per garantire consistenza al 100%.

---

### FASE 1: Creazione Dataset `stripe/s3` e Integrazione nel Piano di Backup ZFS

1. **Creazione del dataset radice `stripe/s3` con compressione `zstd`**:
   - Creare `stripe/s3` su TrueNAS (via Web UI **Datasets → stripe → Add Dataset** oppure via CLI `zfs create -o compression=zstd stripe/s3`), così i child dataset dei 3 bucket erediteranno `compression=zstd` (fondamentale per mantenere i 160 GB logici di `postgres-wal` intorno ai 3–4 GB fisici su NVMe).
2. **Creazione Periodic Snapshot Task ricorsivo orario (24×/giorno) su `stripe/s3`**:
   - Via Web UI (**Data Protection → Periodic Snapshot Tasks → Add**) o `midclt call pool.snapshottask.create`:
     - Dataset: `stripe/s3`
     - Recursive: `true`
     - Schedule: **ogni ora (`0 * * * *`, 24 volte al giorno)**, `naming_schema: auto-%Y-%m-%d_%H-%M`, `lifetime: 1 WEEK` (identico ai task #3 e #5).
3. **Inclusione di `stripe/s3` nel Replication Task #3 (`stripe/k8s-arr - oliraid/backup-stripe`, `auto: true`)**:
   - Il Replication Task #3 ha `auto: true` (`schedule: null`): scatta **automaticamente a ogni snapshot orario**, garantendo **24 repliche al giorno (RPO = 1 ora)** sul pool ridondato `oliraid/backup-stripe`.
   - Aggiornare il Replication Task #3 aggiungendo `stripe/s3` a `source_datasets` e il nuovo Snapshot Task ID a `periodic_snapshot_tasks`.
4. **Test di Verifica Fase 1**:
   - Verificare proprietà ZFS (`compression=zstd`), presenza dello Snapshot Task abilitato e presenza di `stripe/s3` nel Replication Task #3:
   ```bash
   ssh -o BatchMode=yes olindo@10.10.20.50 "zfs get -H -o name,property,value compression stripe/s3 && sudo midclt call pool.snapshottask.query '[[\"dataset\", \"=\", \"stripe/s3\"]]' | jq . && sudo midclt call replication.query '[[\"id\", \"=\", 3]]' | jq '.[0].source_datasets'"
   ```

---

### FASE 2: Configurazione Servizio S3 Nativo TrueNAS 27 (Porta Temporanea `9005`), Bucket e Access Key

1. **Configurazione Servizio S3 su porta temporanea `9005`**:
   - Via Web UI (**Shares → Object Storage (S3) Buckets → Config Service**) o `midclt call s3.update`:
     - `managed_root_dataset`: `"stripe/s3"`
     - `region`: `""` *(lasciato vuoto: per specifica TrueNAS 27 accetta qualsiasi region inviata dai client SigV4, evitando modifiche a `velero-values.yaml` e `ragflow/values-hybrid.yaml`)*
     - `listeners`: `[{"address": "10.10.20.50", "port": 9005, "tls": false}]`
   - Avviare e abilitare al boot il servizio `s3` (`service.start s3` + `service.update s3 '{"enable": true}'`).
2. **Creazione della Access Key S3 condivisa**:
   - Via Web UI (**Credentials → S3 Access Keys** / pannello S3) o `midclt call s3.accesskey.create`:
     - Associare la chiave a un utente locale non-root (es. `olindo` o `minio`).
     - Annotare in modo sicuro `access_key` e `secret_key` generati da TrueNAS (serviranno per `rclone` e per aggiornare i segreti SOPS).
3. **Creazione dei 3 Bucket S3 (`postgres-wal`, `velero`, `ragflow-docs`)**:
   - Via Web UI (**Shares → Object Storage (S3) Buckets → Add**) o `midclt call sharing.s3.create`:
     - Creare `postgres-wal`, `velero` e `ragflow-docs` sotto `stripe/s3`.
     - Assegnare alla Access Key creata i permessi completi (Read/Write) su tutti e 3 i bucket.
4. **Test di Verifica Fase 2**:
   - Verificare che il servizio `s3` sia `RUNNING` in ascolto su `10.10.20.50:9005`, che esistano i 3 child dataset ZFS sotto `stripe/s3/` e che `rclone lsd` autentichi correttamente sul nuovo endpoint:
   ```bash
   ssh -o BatchMode=yes olindo@10.10.20.50 "sudo midclt call service.query '[[\"service\", \"=\", \"s3\"]]' | jq '.[0] | {service, state, enable}' && sudo ss -tlnp | grep ':9005' && zfs list -r stripe/s3"
   ```

---

### FASE 3: Pausa Scritture Consumer & Sync Integrale Dati (`Garage :3900 → TrueNAS S3 :9005`)

> [!NOTE]
> Poiché non serve continuità di servizio, fermiamo temporaneamente le scritture dei 3 consumer prima del sync finale per ottenere una copia deterministica e consistente al 100% senza delta di WAL o oggetti in volo.

1. **Pausa temporanea dei 3 consumer K8s**:
   - **RAGFlow**: scalare temporaneamente il deployment `ragflow` a `0` repliche in `ragflow-system`.
   - **Velero**: mettere in pausa temporanea lo schedule `daily-backup` (nessun backup in corso) o scalare il deployment `velero` a `0`.
   - **CloudNativePG (`postgres-main`)**: verificare che non ci sia un backup in corso (`kubectl get backups -n cnpg-system`) e sospendere brevemente il cluster o l'archiviazione WAL durante il sync (in alternativa: eseguire un primo `rclone sync` a caldo per trasferire il 99.9% dei dati, poi mettere in manutenzione/pausa breve CNPG ed eseguire il secondo `rclone sync` incrementale da pochi secondi).
2. **Trasferimento locale tramite `rclone sync` su TrueNAS**:
   - Configurare temporaneamente i 2 remote `rclone` in memoria/env su TrueNAS (`garage` su `http://127.0.0.1:3900` region `garage`, `truenas_s3` su `http://10.10.20.50:9005` region `us-east-1`, `force_path_style=true`).
   - Eseguire `rclone sync --fast-list --transfers 16 --checkers 16 --stats 10s` per ciascuno dei 3 bucket:
     - `garage:ragflow-docs` → `truenas_s3:ragflow-docs`
     - `garage:velero` → `truenas_s3:velero`
     - `garage:postgres-wal` → `truenas_s3:postgres-wal`
3. **Test di Verifica Fase 3 (Integrità Dati & Compressione ZFS)**:
   - Eseguire `rclone check` su tutti e 3 i bucket (0 differenze attese) e verificare lo spazio fisico occupato su `stripe/s3` (`zfs list -r -o name,used,logicalused,compressratio stripe/s3`).

---

### FASE 4: Cutover Porta (`9005 → 3900`) & Arresto Garage

1. **Arresto del container `garage` su TrueNAS**:
   - Fermare e rimuovere il container attivo per liberare la porta `3900`:
   ```bash
   ssh -o BatchMode=yes olindo@10.10.20.50 "cd /mnt/stripe/truenas-docker && sudo docker compose stop garage && sudo docker compose rm -f garage"
   ```
2. **Switch del listener TrueNAS S3 su `10.10.20.50:3900`**:
   - Aggiornare la configurazione del servizio S3 di TrueNAS da porta `9005` a porta `3900` (`listeners: [{"address": "10.10.20.50", "port": 3900, "tls": false}]`) e riavviare il servizio `s3`.
3. **Test di Verifica Fase 4**:
   - Verificare che sulla porta `3900` sia in ascolto esclusivamente il servizio nativo TrueNAS S3 (non `garage`) e che `rclone lsd` su `http://10.10.20.50:3900` elenchi tutti e 3 i bucket (`postgres-wal`, `velero`, `ragflow-docs`):
   ```bash
   ssh -o BatchMode=yes olindo@10.10.20.50 "sudo ss -tlnp | grep ':3900' && sudo midclt call service.query '[[\"service\", \"=\", \"s3\"]]' | jq '.[0].state'"
   ```

---

### FASE 5: Aggiornamento Segreti SOPS, Values Helm e Riavvio dei 3 Consumer K8s

1. **CloudNativePG (`cnpg-system` / `postgres-main`)**:
   - Aggiornare `secrets-sops/garage-creds.enc.yaml` tramite `sops` con le nuove `ACCESS_KEY_ID` e `SECRET_ACCESS_KEY` (`REGION` resta invariata).
   - Applicare il segreto decifrato al cluster (`sops -d secrets-sops/garage-creds.enc.yaml | kubectl apply -f -`).
   - Ripristinare l'operatività di `postgres-main` (se messo in pausa) e forzare un test di archiviazione WAL / backup manuale CNPG.
   - **Verifica CNPG**: `kubectl cnpg status postgres-main -n cnpg-system` (o `kubectl get cluster postgres-main -n cnpg-system -o yaml` verificando `continuousArchiving: True` e assenza di errori Barman).
2. **Velero (`velero`)**:
   - Aggiornare `secrets-sops/velero-creds.enc.yaml` tramite `sops` con le nuove credenziali S3 e applicarlo in namespace `velero` (nessuna modifica richiesta a `backups/velero-values.yaml`).
   - Riportare le repliche del deployment `velero` a `1` (o riavviare il pod per ricaricare il secret).
   - **Verifica Velero**: `kubectl get backupstoragelocations -n velero` (`PHASE: Available`) e `kubectl get backups -n velero` (visibilità dei backup migrati + esecuzione di un backup di test).
3. **RAGFlow (`ragflow-system`)**:
   - Aggiornare `secrets-sops/ragflow-values.enc.yaml` (e `secrets-sops/ragflow-secrets.enc.yaml` se contiene le chiavi S3/MinIO) con le nuove credenziali (nessuna modifica richiesta a `ragflow/values-hybrid.yaml`).
   - Eseguire `helm upgrade` della release `ragflow` in `ragflow-system` (riportando le repliche a `1`).
   - **Verifica RAGFlow**: pod `Running`/`Ready`, verifica log senza errori S3/SignatureDoesNotMatch e test di lettura/preview di un documento esistente dalla Web UI o API RAGFlow.

---

### FASE 6: Verifica Replica Backup `stripe/s3 → oliraid/backup-stripe`, Dismissione Garage e Allineamento Repo/Homepage

> [!CAUTION]
> **PREVENZIONE PERDITA DATI IRREVERSIBILE**: Il passo 4 (`zfs destroy -r oliraid/garage-data`) è **irreversibile** e potrà essere eseguito **SOLO** dopo aver superato con successo 100% dei test di Fase 5 e Fase 6.1, e solo dietro **ulteriore conferma esplicita** dell'utente sul singolo comando.

1. **Test Reale della Replica ZFS (`stripe/s3 → oliraid/backup-stripe`)**:
   - Eseguire uno snapshot/run manuale del Replication Task #3 su TrueNAS e verificare che i child dataset di `stripe/s3` compaiano regolarmente sotto `oliraid/backup-stripe/s3`.
   - **Verifica**: `ssh -o BatchMode=yes olindo@10.10.20.50 "zfs list -r oliraid/backup-stripe | grep s3"`.
2. **Rimozione definitiva di Garage da Docker Compose e aggiornamento Gate Ansible**:
   - Rimuovere il blocco `garage:` da `docker/truenas/docker-compose.yaml` e sincronizzare `/mnt/stripe/truenas-docker/docker-compose.yaml` su TrueNAS.
   - Aggiornare `ansible/playbooks/infrastructure/ensure_storage_on.yml` rinominando `"Garage S3 API"` in `"TrueNAS Native S3 API"` (porta `3900` invariata) e verificare con `--syntax-check`.
3. **Rimozione Card `Garage` dalle 3 Dashboard Homepage (Skill `homepage-manager`)**:
   - Attivare e seguire la skill `.agents/skills/homepage-manager/` per rimuovere la card `Garage` in modo simmetrico da:
     - `homepage/external/services.yaml`
     - `homepage/lab_mode_full/services.yaml`
     - `homepage/lab_mode_eco/services.yaml`
   - Eseguire il rollout Kustomize/Docker previsto dalla skill e verificare l'assenza di errori/card orfane.
4. **Distruzione di `oliraid/garage-data`** *(solo dopo conferma esplicita finale)*:
   - Eseguire su TrueNAS:
   ```bash
   ssh -o BatchMode=yes olindo@10.10.20.50 "sudo zfs destroy -r oliraid/garage-data"
   ```
   - **Verifica**: `zfs list oliraid/garage-data` deve restituire `dataset does not exist`.
5. **Aggiornamento SSoT, Wiki e Validazione Finale (§13)**:
   - Aggiornare `storage.json` (sostituendo `garage_data` con `truenas_s3` su `/mnt/stripe/s3`) e `wiki/entities/TrueNAS.md`.
   - Eseguire la validazione obbligatoria:
   ```bash
   python3 scripts/network/validate_network.py && python3 scripts/wiki/build_wiki_context.py
   ```

---

## 💾 Stato di Ripristino (AI Save-State)
- **Fase Attiva**: Pianificazione Completata via `/grill-me` (Pronto per Fase 1: Creazione Dataset `stripe/s3` e Backup ZFS)
- **Ultima Azione Completata**: Intervista `/grill-me` completata con tutte e 6 le decisioni architetturali approvate e verifiche live eseguite su TrueNAS `27.0.0`, Garage, PBS e cluster Kubernetes (`cnpg-system`, `velero`, `ragflow-system`).
- **Prossimo Passo Operativo**: Attendere approvazione dell'utente per avviare la **Fase 1** (creazione `stripe/s3` con `compression=zstd`, Periodic Snapshot Task `1WEEK` e inclusione nel Replication Task #3 verso `oliraid/backup-stripe`).
- **Blocchi/Decisioni Pendenti**: Attesa autorizzazione esplicita dell'utente per passare alla fase di esecuzione.
