# Suite Benchmarking Locale Mac (`scripts/benchmarks/`)

Suite di benchmark e tuning locale per macOS (`Darwin`), integrata con `scripts/go.py` ed esclusa da `homelab-executor` (`scripts/mcp_tools.yaml`).

## Strumenti Disponibili

| Script | Scopo | Scheda Tecnica |
| :--- | :--- | :--- |
| `strata-bench-run.sh` | Esegue `strata bench run` su Mac Studio o `lxc-strata` (via SSH + `scp`) e salva report in `reports/strata-bench/` | [strata-bench-run.md](docs/strata-bench-run.md) |
| `strata-bench-compare.sh` | Confronta 2 run salvati in `reports/strata-bench/` tramite `strata bench compare` | [strata-bench-compare.md](docs/strata-bench-compare.md) |
| `strata-tune.sh` | Wrapper guidato per `strata tune` (`plan`, `auto`, `apply`, `rollback`, `report`) | [strata-tune.md](docs/strata-tune.md) |
| `run_promptfoo_ocr.sh` | Suite OCR Markdown + JSON con Promptfoo su Vision nativa Strata o LiteLLM | [run_promptfoo_ocr.md](docs/run_promptfoo_ocr.md) |

Ogni script supporta il flag `--doc` (e la voce `[D]` nel wizard interattivo) per consultare la rispettiva scheda tecnica direttamente da terminale.
