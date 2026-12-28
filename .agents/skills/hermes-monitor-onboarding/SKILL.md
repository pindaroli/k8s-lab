---
name: hermes-monitor-onboarding
description: Onboarding guidato di un nuovo sistema esterno su Hermes External System Monitor (profilo telegram-ro, envelope Schema v2, regole per sistema, skill <sys>-diag, deploy GitOps e drill di restore). Applica il pattern attivo id: hermes-external-monitor.
---

# Hermes External Monitor Onboarding

Procedura operativa standard per aggiungere un nuovo sistema esterno (es. OPNsense, Proxmox, UPS) al profilo `telegram-ro` su `hermes-main` (`mcp-host`), nel pieno rispetto delle invarianti I1–I6 definite in `wiki/patterns/hermes-external-monitor-pattern.md` (`id: hermes-external-monitor`).

## Quando attivarla
Quando l'utente chiede di monitorare o diagnosticare un nuovo host/servizio esterno tramite Hermes (`telegram-ro`) e `homelab-executor`.

> **Separazione dei ruoli & wrapper `./go`**:
> - I **Server MCP Dedicati** della flotta (`opnsense`, `truenas-master-mcp`, `kubernetes`, `talos`, `arrstack-mcp`, …) restano strumenti interattivi/admin per Mac/LAN e non devono **mai** essere collegati a `telegram-ro`.
> - Eventuali procedure operative lanciabili da Mac (es. `scripts/<sys>/diag-ro/provision_*.py` o debug locale del sensore) vanno esposte via wrapper `.sh` eseguibile per `./go` con descrizione chiara in riga 2, secondo `wiki/patterns/script-harness-integration-pattern.md`.

## Flusso in 6 Fasi (Gate Bloccanti)
1. **Identità RO & Provisioning (I5):**
   - Consulta `references/identity-hierarchy.md`.
   - Crea `scripts/<sys>/diag-ro/provision_<sys>_ro.py` (`--check|--apply|--remove`) e il segreto in `secrets-sops/<sys>-diag-ro.enc.yaml`.
   - Verifica `0` drift e catena path `root:root 0755` (`mode & 0o022 == 0`).
2. **Sensore stateless Schema v2 (I2, I3):**
   - Parti da `templates/collect_diag.py.tpl` → `scripts/<sys>/collect_<sys>_diag.py`.
   - Emetti l'envelope `schemas/hermes-monitor/sensor-envelope.schema.json` con sezione `core` per prima, deadline per sezione, `redact()` sui soli segreti e `probe_hashes`.
   - Esponi il tool in `scripts/mcp_tools.yaml` (`read_only: true`, `profiles: ["ro", "mac_local"]`), fai bump `docker/homelab-executor/VERSION` e pinna il nuovo digest GHCR in `docker/mcp/docker-compose.yaml`.
3. **Regole v2 & Test (I3):**
   - Parti da `templates/rules.py.tpl` → `scripts/hermes/telegram-ro/scripts/<sys>/rules.py` e `templates/tick.py.tpl` → entrypoint piatto `scripts/hermes/telegram-ro/scripts/<sys>_tick.py`.
   - **Non modificare `scripts/common/engine.py`:** la logica di dedupe `epoch` vs `condition`, `warn_streaks`, `signature.txt` rate-limited e flock è già condivisa.
   - Estendi i test (`envelope.validate_envelope()`, test di leak, ciclo *anomalia condition → rientro → recidiva*).
4. **Skill `<sys>-diag` & Topologia (I4):**
   - Parti da `templates/SKILL.md.tpl` → `scripts/hermes/telegram-ro/skills/<sys>-diag/SKILL.md` (≤ 6 KB, **zero** esempi che matchino `_CRON_SKILL_ASSEMBLED_PATTERNS` e **zero** pseudo-tag XML tipo `<system>` nelle descrizioni MCP).
   - Aggiorna `scripts/hermes/telegram-ro/skills/lab-topology/SKILL.md`.
5. **Cron Job & Deploy GitOps (I1, I4):**
   - Aggiungi `<sys>-tick` (finestra `:08–:10` / `:38–:40`) e `<sys>-digest` in `scripts/hermes/telegram-ro/cron/jobs.json`. Gli analisti trasversali (`c0ffee000001`, `c0ffee000002`) raccolgono automaticamente il nuovo sistema da `diag/<sys>/`.
   - Deploy **sempre** come utente `hermes` (`bash scripts/hermes/deploy-telegram-ro.sh --apply` fuori da `:08–:10` / `:38–:40`), poi `cron resume <id>` sui job nuovi.
6. **Drill di Restore & Consolidamento (I6):**
   - Segui `references/restore-runbook.md` per il drill container L1 (`PRAGMA integrity_check`, parsing JSONL, job importati in pausa, RTO < 30 min).
   - Aggiorna `in_use_by` in `wiki/patterns/hermes-external-monitor-pattern.md` e le entità wiki del sistema.

## Riferimenti
- `references/checklist.md` — Gate di verifica rapidi per fase.
- `references/identity-hierarchy.md` — Gerarchia identità di sola lettura.
- `references/restore-runbook.md` — Procedura L1/L4 e regole di restore.
