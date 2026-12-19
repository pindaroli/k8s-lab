# `strata-tune.sh` — Tuning Guidato Engine Strata

## Scopo
Wrapper interattivo e CLI per `strata tune` (`plan`, `auto`, `apply`, `rollback`, `report`) su **Mac Studio** (`launch-q2_0-128k`) o su **PVE3 CT 300 (`lxc-strata`)** via SSH.

## Prerequisiti
- macOS (`Darwin`) con `~/.local/bin/strata` installato.
- Per CT 300: accesso SSH passwordless (`root@10.10.20.33`).

## Esempi CLI e Wizard `go.py`
```bash
# Wizard interattivo
./scripts/benchmarks/strata-tune.sh

# Piano di tuning in sola lettura su Mac Studio
./scripts/benchmarks/strata-tune.sh --node mac-studio --action plan

# Piano di tuning in sola lettura su CT 300
./scripts/benchmarks/strata-tune.sh --node lxc-strata --action plan

# Mostra questa documentazione
./scripts/benchmarks/strata-tune.sh --doc
```

## Impatto sull'Ambiente di Produzione
- **`plan` / `report`**: **Zero impatto** (sola lettura dei parametri engine e storico).
- **`auto`**: **INVASIVO** (~20 minuti di sweep GPU, può riavviare o occupare l'engine in produzione). Richiede conferma esplicita prima dell'esecuzione.
- **`apply` / `rollback`**: **Modifica configurazione locale del profilo** (richiede restart del servizio `launchd` o `systemd` per diventare effettivo).

## Troubleshooting
- Se `auto` fallisce per memoria o porta occupata, verificare che non vi siano altri carichi pesanti in corso sul nodo target.
