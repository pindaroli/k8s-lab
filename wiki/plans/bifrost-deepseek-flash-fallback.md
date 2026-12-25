---
title: "Bifrost: DeepSeek Flash (V4.1) come Fallback H24 per Hermes + Alias Diretto"
date: "2026-12-25"
status: archived
certified_for_ai: false
completed_at: "2026-12-25"
tags:
  - "#plan"
  - "#bifrost"
  - "#deepseek"
  - "#hermes"
  - "#mcp-host"
  - "#strata"
provenance:
  - "docker/mcp/bifrost/config.json"
  - "docker/mcp/docker-compose.yaml"
  - "secrets-sops/deepseek-apikey.enc.yaml"
  - "scripts/infrastructure/sync_bifrost_mcp_mode.py"
  - "wiki/entities/Bifrost.md"
---

# Piano Operativo: Bifrost + DeepSeek Flash (`deepseek-flash`) Fallback H24

## 1. Obiettivo & Decisioni Architetturali (`/grill-me`)

Garantire che **Hermes Agent** (e gli altri client LAN di Bifrost) abbiano sempre un modello LLM disponibile **H24 anche quando il Mac Studio (`mac-strata`) è spento**, mantenendo il traffico locale come primario a costo zero e senza modifiche lato client.

| Area | Decisione | Motivazione |
| :--- | :--- | :--- |
| **Strategia Routing** | **Local-First + Fallback Cloud** (`mac-strata` primario su `route-chat-models`, fallback automatico `deepseek/deepseek-flash`) + regola dedicata `route-deepseek-flash` (`model == "deepseek-flash"`) | Zero costi a Mac acceso, continuità trasparente per Hermes a Mac spento, e possibilità di forzare `deepseek-flash` nei test anche a Mac acceso. |
| **Modello & Whitelist** | Provider nativo `deepseek`, solo modello `deepseek-flash` (ID verificato via `GET /v1/models`: punta automaticamente a `DeepSeek-V4.1-Flash-1214`) | Superficie minima, nessun rischio di instradamento accidentale verso modelli più costosi (`deepseek-v4-pro`). |
| **Auth & Controllo Costi** | `client.enforce_auth_on_inference: false` invariato; `max_retries: 1` su `deepseek`; tetto di spesa gestito dal credito prepagato lato DeepSeek (verificato: `\$9.89 USD`) | Fase sperimentale: zero modifiche a Hermes (TrueNAS/OrbStack), Cline e script LAN; hard cap garantito dal credito prepagato (HTTP `402` a esaurimento). |
| **Gestione Segreti** | `secrets-sops/deepseek-apikey.enc.yaml` (`stringData.deepseek-api-key`) → proiettata come `DEEPSEEK_API_KEY` in `/opt/mcp-fleet/.env` su `mcp-host` (`10.10.20.10`, permessi `600`) | Conformità SOPS+Age, nessuna API key in chiaro nel repository Git. |

### Pre-Verifiche Live Già Confermate (2026-12-25)
- **DeepSeek API**: chiave SOPS valida; `GET https://api.deepseek.com/v1/models` espone `deepseek-flash` e `deepseek-v4-pro`; saldo `\$9.89 USD` (`is_available: true`).
- **Bifrost `v2.9.2` su `mcp-host`**: tabella SQLite `routing_rules` in `config.db` confermata con colonna nativa `fallbacks`.

---

## 2. Architettura Target & Configurazione Bifrost

```mermaid
flowchart LR
    CLIENT["Hermes / Client LAN\n(model: chat, big-chat, vision, ...)"] --> BIFROST["Bifrost H24\n10.10.20.10:4000"]
    DIRECT["Test / Client LAN\n(model: deepseek-flash)"] --> BIFROST

    BIFROST -->|"Primario (route-chat-models)"| STRATA["mac-strata\nolindo-macstudio:8080\nqwen4-35b-a3b-ud-q4_k_xl"]
    BIFROST -.->|"Fallback automatico se Mac offline"| DS["DeepSeek API\ndeepseek-flash\n(DeepSeek-V4.1-Flash-1214)"]
    BIFROST -->|"Diretto (route-deepseek-flash)"| DS
```

### Modifiche previste in `docker/mcp/bifrost/config.json`

1. **Nuovo blocco `providers.deepseek`** (provider nativo, conforme a `provider_with_deepseek_config`):
   ```json
   "deepseek": {
     "network_config": {
       "default_request_timeout_in_seconds": 120,
       "max_retries": 1
     },
     "keys": [
       {
         "name": "deepseek-main",
         "value": "env.DEEPSEEK_API_KEY",
         "models": [
           "deepseek-flash"
         ],
         "weight": 1.0,
         "enabled": true
       }
     ]
   }
   ```
   > [!NOTE]
   > **Fallback di configurazione per `v2.9.2`**: se al boot/test (`G2.2` o `G3.1`) il provider nativo `deepseek` in `maximhq/bifrost:v2.9.2` dovesse rifiutare `deepseek-flash` per validazione su catalogo interno, sostituire il blocco `providers.deepseek` aggiungendo `"custom_provider_config": { "base_provider_type": "openai" }` e `"base_url": "https://api.deepseek.com"` dentro `network_config` (mantenendo invariato il nome provider `"deepseek"`).

2. **Aggiornamento `governance.routing_rules` (`route-chat-models`, priorità 1)**:
   - Aggiunta di `"fallbacks": ["deepseek/deepseek-flash"]` mantenendo invariato `targets` (`mac-strata/qwen4-35b-a3b-ud-q4_k_xl`).
   - *(Se `v2.9.2` segnalasse errore di parsing sulla stringa `"deepseek/deepseek-flash"`, usare la forma oggetto `[{"provider": "deepseek", "model": "deepseek-flash"}]`.)*

3. **Nuova regola `governance.routing_rules` (`route-deepseek-flash`, priorità 3)**:
   ```json
   {
     "id": "route-deepseek-flash",
     "name": "route-deepseek-flash",
     "description": "Route explicit deepseek-flash requests directly to DeepSeek API",
     "enabled": true,
     "scope": "global",
     "priority": 3,
     "cel_expression": "model == \"deepseek-flash\"",
     "targets": [
       {
         "provider": "deepseek",
         "model": "deepseek-flash",
         "weight": 1.0
       }
     ]
   }
   ```

### Modifiche previste in `docker/mcp/docker-compose.yaml`
- Nel servizio `bifrost.environment`, aggiunta di:
  ```yaml
  DEEPSEEK_API_KEY: ${DEEPSEEK_API_KEY}
  ```

---

## 3. Fasi Operative e Gate di Test (Bloccanti)

Ogni fase si conclude con uno o più **Test Gate bloccanti**: non si procede alla fase successiva se un gate fallisce.

### Fase 0 — Pre-Flight, Rilevamento Stato Lab & Backup Completo
1. Rilevare la **modalità corrente del lab** (`full`, `eco` o `off`) o salvare lo stato attuale `disabled` dei 12 client MCP su Bifrost prima del riavvio (poiché `source_of_truth: "config.json"` al riavvio riabilita tutti i 12 client MCP).
2. Eseguire uno smoke test diretto `POST https://api.deepseek.com/v1/chat/completions` (`model: "deepseek-flash"`, `max_tokens: 8`) usando la chiave decifrata in memoria da `secrets-sops/deepseek-apikey.enc.yaml` **senza mai stamparla**.
3. Eseguire backup timestampato su `mcp-host` (`10.10.20.10`) in `/opt/mcp-fleet/backups/pre-deepseek-<timestamp>/` di:
   - `/opt/mcp-fleet/bifrost/config.json`
   - `/opt/mcp-fleet/bifrost/config.db` (plus `-wal`/`-shm` se presenti)
   - `/opt/mcp-fleet/docker-compose.yaml`
   - `/opt/mcp-fleet/.env` (preservando permessi `600`).

- **Gate G0.1 (SOPS Decrypt & Stato MCP Salvato)**: chiave estratta non vuota senza errori Age; modalità corrente del lab (`full`/`eco`/`off`) identificata e registrata.
- **Gate G0.2 (DeepSeek Upstream Smoke Test)**: `POST https://api.deepseek.com/v1/chat/completions` con `model: "deepseek-flash"` restituisce **HTTP `200`** e `choices[0].message.content` non vuoto (nessun `401`/`402`/`404`).
- **Gate G0.3 (Backup Completo Verificato)**: tutti i 4 file (`config.json`, `config.db`, `docker-compose.yaml`, `.env`) presenti e non vuoti nella directory di backup su `mcp-host`.

---

### Fase 1 — Aggiornamento SSoT nel Repository
1. Aggiornare `docker/mcp/docker-compose.yaml` (aggiunta `DEEPSEEK_API_KEY: ${DEEPSEEK_API_KEY}` in `bifrost.environment`).
2. Aggiornare `docker/mcp/bifrost/config.json` (blocco `providers.deepseek`, `fallbacks` su `route-chat-models`, nuova regola `route-deepseek-flash` con `priority: 3`).

- **Gate G1.1 (Validazione Sintassi JSON/YAML)**:
  - `jq empty docker/mcp/bifrost/config.json` → exit code `0`.
  - Validazione sintattica di `docker/mcp/docker-compose.yaml` (`docker compose -f docker/mcp/docker-compose.yaml config --quiet` o parser YAML) → exit code `0`.
- **Gate G1.2 (Secret Hygiene Audit)**: `git diff` verificato per garantire assenza totale di API key o segreti in chiaro.

---

### Fase 2 — Proiezione Segreto, Deploy Mirato & Ripristino MCP Mode su `mcp-host`
1. Aggiornare in modo **idempotente** `DEEPSEEK_API_KEY` in `/opt/mcp-fleet/.env` su `mcp-host` (replace se già presente, append altrimenti; `chmod 600 /opt/mcp-fleet/.env`).
2. Eseguire `rsync` **mirato** (NON invocare `deploy_mcp_host.sh`, che non sincronizza `bifrost/config.json` e farebbe `pull` su tutti i 17 container):
   - `docker/mcp/bifrost/config.json` → `olindo@10.10.20.10:/opt/mcp-fleet/bifrost/config.json`
   - `docker/mcp/docker-compose.yaml` → `olindo@10.10.20.10:/opt/mcp-fleet/docker-compose.yaml`
3. Ricreare solo `bifrost` con **`docker compose up -d --force-recreate bifrost`** (garantisce ricaricamento di `.env` e `config.json` anche su re-run).
4. Riallineare subito lo stato MCP mode-aware alla modalità rilevata in Fase 0:
   `python3 scripts/infrastructure/sync_bifrost_mcp_mode.py --mode <current_mode>`

- **Gate G2.1 (Container Healthy)**: `docker ps` mostra `bifrost` `Up (healthy)` e `GET http://10.10.20.10:4000/health` restituisce `{"components":{"db_pings":"ok"},"status":"ok"}`.
- **Gate G2.2 (Boot Log Audit)**: `docker logs bifrost --tail 80` non mostra errori di parsing `config.json`, variabili `env.DEEPSEEK_API_KEY` non risolte, né warning su `priority` duplicate o regole scartate.
- **Gate G2.3 (MCP Mode-Aware Riallineato)**: `sync_bifrost_mcp_mode.py --mode <current_mode>` termina con exit code `0` e lo stato `disabled` dei 12 client MCP corrisponde alla modalità attiva (`full`/`eco`/`off`).

---

### Fase 3 — Verifica Funzionale End-to-End (Inference, Failover & Regressioni)
1. **Test diretto `deepseek-flash`**: chiamata via Bifrost con `"model": "deepseek-flash"`.
2. **Test primario `mac-strata`**: chiamata via Bifrost con `"model": "chat"` a Mac Studio acceso.
3. **Test failover reale (con misura latenza)**:
   - Verificare il passaggio automatico su `deepseek/deepseek-flash` con `"model": "chat"` quando `mac-strata` è irraggiungibile.
   - Misurare `time_total` con `curl -w '\ntime_total=%{time_total}s\n'` e annotare se il test è stato eseguito a **Strata fermo** (TCP `RST`, atteso `< 3s`) oppure a **Mac Studio spento** (ARP/dial timeout, verificare che resti sotto il timeout client di Hermes).
   - *(Prima di fermare temporaneamente Strata sul Mac Studio, chiedere conferma esplicita all'utente se il Mac è in uso.)*
4. **Test regressione `bge-m3` & MCP**: verifica embedding e endpoint `/mcp`.

- **Gate G3.1 (Inferenza Diretta `deepseek-flash`)**: `POST http://10.10.20.10:4000/v1/chat/completions` con `"model": "deepseek-flash"` (`max_tokens: 16`) → **HTTP `200`**, risposta valida e provider `deepseek` confermato nei log Bifrost.
- **Gate G3.2 (Local-First Intatto)**: a Mac Studio acceso, `POST http://10.10.20.10:4000/v1/chat/completions` con `"model": "chat"` → **HTTP `200`**, servito da `mac-strata` (zero chiamate verso DeepSeek).
- **Gate G3.3 (Failover Automatico Verificato)**: con `mac-strata` irraggiungibile, `POST http://10.10.20.10:4000/v1/chat/completions` con `"model": "chat"` → **HTTP `200`** servito in failover da `deepseek/deepseek-flash`, con latenza di switchover misurata e documentata.
- **Gate G3.4 (Zero Regressioni Embed & MCP)**: `POST http://10.10.20.10:4000/v1/embeddings` (`model: "embed"`) → **HTTP `200`** da `bge-m3`; endpoint `http://10.10.20.10:4000/mcp` operativo con i soli client coerenti con la modalità del lab.

---

### Fase 4 — Consolidamento Wiki & Chiusura Piano
1. Aggiornare `wiki/entities/Bifrost.md` (tabella provider, regole CEL con fallback e `route-deepseek-flash`, segreti SOPS).
2. Archiviare questo piano (`status: archived`, `certified_for_ai: false`) a valle del superamento di tutti i gate.

- **Gate G4.1 (Validazione Wiki & Rete)**: `python3 scripts/network/validate_network.py && python3 scripts/wiki/build_wiki_context.py` → exit code `0`.

---

## 4. Rollback Plan

In caso di anomalia bloccante in Fase 2 o Fase 3:
1. Ripristinare su `mcp-host` tutti i file da `/opt/mcp-fleet/backups/pre-deepseek-<timestamp>/` (`config.json`, `config.db`, `docker-compose.yaml`, `.env` con `chmod 600`).
2. Eseguire `cd /opt/mcp-fleet && docker compose up -d --force-recreate bifrost` e verificare `GET http://10.10.20.10:4000/health` → `ok`.
3. Rieseguire `python3 scripts/infrastructure/sync_bifrost_mcp_mode.py --mode <current_mode>` per ripristinare lo stato MCP mode-aware.
