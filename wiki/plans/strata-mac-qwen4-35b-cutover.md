---
title: "Cutover Strata Mac Studio a Qwen4-35B-A3B UD-Q4_K_XL e Allineamento Bifrost"
type: plan
status: archived
certified_for_ai: false
created_at: 2026-12-19
completed_at: 2026-12-19
tags:
  - "#plan"
  - "#strata"
  - "#llm"
  - "#mac"
  - "#bifrost"
  - "#qwen4"
---

# Cutover Strata Mac Studio a `Qwen4-35B-A3B UD-Q4_K_XL` e Allineamento Bifrost

## Decisioni (da `/grill-me`)
1. **Modello scelto:** `Qwen4-35B-A3B` quantizzazione **`UD-Q4_K_XL`** (Unsloth GGUF: `top-1 97.69%`, `KL 0.0153`, ~24.7 GB trunk 100% residente in memoria unificata su Mac Studio M2 Ultra 64 GB, + 11.5 GB tabella PLE da SSD, 1.7 GB MTP draft layer, 0.9 GB Vision `mmproj-BF16.gguf`).
2. **Strategia di cutover:** **Cutover completo** come modello primario su Mac Studio (`launchd` `org.pindaroli.strata`) e su **Bifrost** (`VM 101 mcp-host`, `10.10.20.10:4000`).
3. **Rollback & Storage:** mantenere `qwen3.8-flash-next-q2_0` su disco in `/Users/olindo/Strata-data/` (500 GiB liberi; download `UD-Q4_K_XL` ~38.8 GB) come profilo di fallback/rollback immediato tramite `scripts/strata-mac/strata-mac-switch-profile.sh`.
4. **Finestra di contesto:** **`128k`** (default Strata, stesso contesto attuale, massimo margine RAM per macOS e app locali) con `--vision on`, MTP attivo e `--tune skip`.
5. **Prerequisito già completato (2026-12-19):** Strata su Mac Studio aggiornato a **`0.2.35`** (Engine Metal `0.1.85`, Control `0.1.85`), macOS `27.3`.

---

## Fasi Operative

### Fase 1: Download e Preparazione Modello su Mac Studio
- Fermare temporaneamente il servizio `launchd`:
  ```bash
  ./scripts/strata-mac/strata-mac-pause-for-gui.sh
  ```
- Avviare download, preparazione e salvataggio profilo:
  ```bash
  strata launch --model ud-q4_k_xl --family qwen4-35b-a3b --context 128k --vision on --tune skip --access local --port 8080 --yes --no-tui
  ```
- Verificare il nome del profilo creato (`strata profile list --output json`), il file state in `~/.local/state/strata/launch/` e il `model_id` esatto esposto su `GET http://127.0.0.1:8080/v1/models`.

### Fase 2: Aggiornamento `launchd`, `rete.json` e Ansible
- Aggiornare in `rete.json` il servizio `strata` del nodo `mac studio`:
  - `profile`: nuovo profilo generato da Strata (es. `launch-qwen4-35b-a3b-ud-q4_k_xl-128k`)
  - `model`: `model_id` esatto rilevato in Fase 1
  - `notes`: descrizione aggiornata (`Qwen4-35B-A3B UD-Q4_K_XL + MTP + Vision GPU, 128k context`)
- Aggiornare `ansible/playbooks/infrastructure/configure_strata_fleet.yml` rimuovendo il path hardcoded `q2_0-128k.json` a favore del profilo dichiarato in `rete.json`.
- Applicare il nuovo profilo a `~/Library/LaunchAgents/org.pindaroli.strata.plist` (via playbook Ansible o `strata-mac-switch-profile.sh`) e riavviare `org.pindaroli.strata`.
- Verificare con `./scripts/strata-mac/strata-mac-status.sh` e smoke test diretto su `http://127.0.0.1:8080/v1/chat/completions`.

### Fase 3: Aggiornamento & Deploy Bifrost (`10.10.20.10:4000`)
- Aggiornare `docker/mcp/bifrost/config.json`:
  - `providers.mac-strata.keys[0].models`: aggiornare al nuovo `model_id` (mantenendo eventualmente `qwen3.8-flash-next-q2_0` per compatibilità rollback).
  - `governance.routing_rules` (`route-chat-models`): aggiornare target `mac-strata/<nuovo_model_id>` per gli alias `big-chat`, `chat`, `big-alt`, `vision`, `vision-light` (fallback `lxc-strata/qwen3.6-35b-a3b-ud-q4_k_xl` invariato).
- Sincronizzare `docker/mcp/bifrost/config.json` su `mcp-host` (`10.10.20.10:/opt/mcp-fleet/bifrost/config.json`) e riavviare il container `bifrost`.
- Verifica end-to-end su `http://10.10.20.10:4000/v1/chat/completions` con `model: "chat"` e controllo `/health`.

### Fase 4: Consolidamento Wiki & Validazione SSoT
- Aggiornare `[[Strata]]` (`wiki/entities/Strata.md`) e `[[Bifrost]]` (`wiki/entities/Bifrost.md`) con il nuovo modello attivo e la versione Strata `0.2.35`.
- Eseguire la validazione obbligatoria:
  ```bash
  python3 scripts/network/validate_network.py && python3 scripts/wiki/build_wiki_context.py
  ```
- Archiviare questo piano a cutover verificato (`status: archived`, `certified_for_ai: false`).
