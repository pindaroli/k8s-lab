# `strata-bench-run.sh` — Benchmark di Inferenza Strata

## Scopo
Esegue la suite di benchmark ufficiale di Strata (`strata bench run --no-start`) sul nodo **Mac Studio** (`127.0.0.1:8080`) oppure sul container **PVE3 CT 300 (`lxc-strata`)** (`10.10.20.33:8080` via SSH + `scp` automatico dei risultati).

## Prerequisiti
- macOS (`Darwin`) con `~/.local/bin/strata` installato.
- `sops` configurato per decifrare `secrets-sops/strata-secrets.enc.yaml` (`STRATA_API_KEY`).
- Accesso SSH passwordless (`root@10.10.20.33`) se il target è `lxc-strata`.
- Server Strata già avviato e pronto (`--no-start`).

## Esempi CLI e Wizard `go.py`
```bash
# Wizard interattivo (anche tramite python3 scripts/go.py)
./scripts/benchmarks/strata-bench-run.sh

# Smoke test su Mac Studio
./scripts/benchmarks/strata-bench-run.sh --node mac-studio --suite serving-smoke

# Smoke test su PVE3 CT 300 (lxc-strata)
./scripts/benchmarks/strata-bench-run.sh --node lxc-strata --suite serving-smoke --concurrency 1

# Mostra questa documentazione
./scripts/benchmarks/strata-bench-run.sh --doc
```

## Impatto sull'Ambiente di Produzione
- **Basso (`serving-smoke`)**: invia poche richieste di test all'istanza già attiva senza riavvii né modifiche di configurazione.
- **Medio/Alto (`standard-v1`, `parallel-overload-v1`)**: satura la GPU/UMA del nodo target per tutta la durata del test, introducendo latenza per eventuali client (Hermes, RAGFlow). Non riavvia il servizio né modifica i profili.

## Formato Output
I report vengono salvati localmente in:
`reports/strata-bench/report-<nodo>-<modello>-<suite>-<YYYYMMDD-HHMMSS>/`
Al termine viene stampato il riepilogo tramite `strata bench report`.

## Troubleshooting
- **HTTP 401 Unauthorized**: verificare che `STRATA_API_KEY` sia decifrabile da `secrets-sops/strata-secrets.enc.yaml`.
- **CT 300 non raggiungibile**: verificare che l'homelab non sia in `lab_mode_off` e che `lxc-steam` (CT 301) sia spento.
