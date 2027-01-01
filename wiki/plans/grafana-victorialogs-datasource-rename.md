---
title: "Piano Operativo: Rename Datasource Grafana victorialogs-k8s → victorialogs"
type: plan
status: archived
certified_for_ai: false
created_at: 2027-01-01
last_updated: 2027-01-01
tags:
  - "#plan"
  - "#observability"
  - "#monitoring"
  - "#grafana"
  - "#victorialogs"
---

# Piano Operativo: Rename Datasource Grafana `victorialogs-k8s` → `victorialogs`

## 1. Contesto e Obiettivo
A seguito dell'unificazione dello stack observability H24 su `talos-fw` (`2026-12-31`) e del consolidamento MCP [[victoriametrics-mcp-consolidation]] (`2027-01-01`, archiviato), la datasource Grafana definita in [monitoring/vm-stack-values.yaml](../../monitoring/vm-stack-values.yaml) usa ancora l'UID storico `victorialogs-k8s`, anche se raccoglie log H24 di tutto l'homelab (`k8s`, `docker-h24`, `opnsense`, `truenas-host`, `proxmox`).

Il riferimento compare **esclusivamente** in 5 righe di `monitoring/vm-stack-values.yaml`:
- riga `782`: ConfigMap `vm-datasource-victorialogs` (`uid: victorialogs-k8s`);
- riga `798`: ConfigMap `vm-dashboard-logs-k8s` (`logs-k8s.json`);
- riga `807`: ConfigMap `vm-dashboard-logs-docker-h24` (`logs-docker-h24.json`);
- riga `816`: ConfigMap `vm-dashboard-logs-opnsense` (`logs-opnsense.json`);
- riga `825`: ConfigMap `vm-dashboard-logs-host-syslog` (`logs-host-syslog.json`).

**Nota provisioning Grafana**: poiché `name: VictoriaLogs` resta invariato, il cambio di `uid` in file-provisioning richiede l'aggiunta temporanea di `deleteDatasources` per evitare conflitti di unicità sul nome o residui della vecchia entry `victorialogs-k8s` nel DB SQLite di Grafana.

*(Nota: il mini-cleanup dei testi stanti `CT 103` / `14d` / `dual-write` in `collect_h24_metrics.py`, `scripts/mcp_tools.yaml`, `scripts/hermes/telegram-ro/skills/h24-monitoring-diag/SKILL.md` e la rimozione di `VMAUTH_RO_BEARER_TOKEN` da `/opt/mcp-fleet/.env` sono già stati eseguiti il `2027-01-01`.)*

## 2. Perimetro
- **Incluso**: rename `uid: victorialogs-k8s` → `uid: victorialogs` in datasource + 4 dashboard JSON in `monitoring/vm-stack-values.yaml` + aggiornamento `wiki/entities/Monitoring.md` §3.
- **Fuori perimetro**: `vmauth-h24` (`10.10.20.12:8427`, usato da `collect_h24_metrics.py`), `docker/mcp/dynamic.yaml`, profilo `telegram-ro`.

## 3. Fasi Operative e Gate Bloccanti

### Fase 0 — Pre-flight Read-Only
1. Annotare revisione Helm corrente di `victoria-monitoring` (`helm list -n monitoring`).
2. Verificare via API Grafana (pod proxy o endpoint interno `grafana-internal.pindaroli.org`) la presenza di `victorialogs-k8s` e delle 4 dashboard log.

**Gate 0 (Bloccante)**:
- `helm list -n monitoring` mostra `victoria-monitoring` in stato `deployed` (versione chart `0.72.5`);
- nessuna modifica non salvata su `monitoring/vm-stack-values.yaml`.

### Fase 1 — Modifica Git
1. In `monitoring/vm-stack-values.yaml`:
   - in `vm-datasource-victorialogs`, impostare `uid: victorialogs` e aggiungere `deleteDatasources` per `name: VictoriaLogs, orgId: 1` (rimuovibile in un commit successivo una volta confermato il DB pulito);
   - nelle 4 dashboard JSON (`logs-k8s`, `logs-docker-h24`, `logs-opnsense`, `logs-host-syslog`), sostituire `"uid":"victorialogs-k8s"` → `"uid":"victorialogs"`.
2. Aggiornare `wiki/entities/Monitoring.md` §3 (`datasource victorialogs`).

**Gate 1 (Bloccante)**:
- `grep -n "victorialogs-k8s" monitoring/vm-stack-values.yaml` → **0 occorrenze**;
- `helm template victoria-monitoring vm/victoria-metrics-k8s-stack --namespace monitoring --version 0.72.5 -f monitoring/vm-stack-values.yaml >/dev/null` → exit `0`;
- `python3 scripts/network/validate_network.py && python3 scripts/wiki/build_wiki_context.py` → exit `0`.

### Fase 2 — Rollout Helm (`monitoring`) & Verifica Grafana
1. Eseguire:
   ```bash
   helm upgrade victoria-monitoring vm/victoria-metrics-k8s-stack \
     --namespace monitoring --version 0.72.5 -f monitoring/vm-stack-values.yaml
   ```
2. Attendere il reload del sidecar `grafana-sc-datasources` / `grafana-sc-dashboard` (o rollout pod `grafana` se necessario).
3. Verificare `python3 scripts/monitoring/sync_alertmanager_silences.py --mode full --dry-run` (Monitoring Mode-Aware Rule di `GEMINI.md`).

**Gate 2 (Bloccante)**:
- `helm status victoria-monitoring -n monitoring` → `STATUS: deployed`;
- API Grafana `/api/datasources`: presente **esattamente una** datasource `VictoriaLogs` con `uid: "victorialogs"`, **assente** `victorialogs-k8s`;
- Query di smoke test via Grafana datasource proxy su `* | limit 1` restituisce dati reali;
- Tutte e 4 le dashboard (`logs-k8s`, `logs-docker-h24`, `logs-opnsense`, `logs-host-syslog`) referenziano `uid: "victorialogs"` e caricano senza errori;
- `sync_alertmanager_silences.py --mode full --dry-run` → exit `0`.

## 4. Piano di Rollback
Tempo stimato: **< 2 minuti** (nessuna perdita di log su `vlogs`, solo metadata Grafana).
1. `helm rollback victoria-monitoring <revisione-pre-change> -n monitoring`.
2. Ripristinare `monitoring/vm-stack-values.yaml` e `wiki/entities/Monitoring.md` via `git checkout --`.
3. Verificare in Grafana che `uid: "victorialogs-k8s"` sia tornato attivo e le 4 dashboard funzionino.
