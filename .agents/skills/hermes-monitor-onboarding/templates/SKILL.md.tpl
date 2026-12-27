---
name: __SYSTEM__-diag
description: Playbook diagnostico per __SYSTEM__
---

# Playbook Diagnostico __SYSTEM__

## Baseline & Ruolo
- Host / IP: `n/d`
- Dipendenze: vedi `lab-topology`.

## Falsi Positivi Noti
- Elencare qui eventuali warning attesi.

## Checklist
1. Controllare `get_recent_anomalies("__SYSTEM__", 24)`.
2. Verificare note recenti con `get_field_notes("__SYSTEM__", 30)`.
