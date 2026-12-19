# `strata-bench-compare.sh` — Confronto Storico Run Strata

## Scopo
Confronta due run di benchmark salvati in `reports/strata-bench/` tramite `strata bench compare`, evidenziando delta di throughput (tok/s), TTFT, latenza e conformance check.

## Prerequisiti
- macOS (`Darwin`) con `~/.local/bin/strata` installato.
- Almeno 2 directory di benchmark in `reports/strata-bench/` generate da `strata-bench-run.sh`.

## Esempi CLI e Wizard `go.py`
```bash
# Selettore interattivo di baseline e candidate
./scripts/benchmarks/strata-bench-compare.sh

# Confronto diretto da CLI
./scripts/benchmarks/strata-bench-compare.sh \
  reports/strata-bench/report-mac-studio-... \
  reports/strata-bench/report-lxc-strata-...

# Mostra questa documentazione
./scripts/benchmarks/strata-bench-compare.sh --doc
```

## Impatto sull'Ambiente di Produzione
- **Zero impatto (Sola Lettura)**: opera esclusivamente sui file JSON locali in `reports/strata-bench/`, senza contattare Mac Studio, CT 300 o GPU.

## Formato Output
Stampa a terminale la tabella comparativa (`human` o `--json` / `--markdown` se specificato) prodotta da `strata bench compare`.

## Troubleshooting
- **Meno di 2 run disponibili**: eseguire prima `strata-bench-run.sh` su due configurazioni o nodi diversi.
