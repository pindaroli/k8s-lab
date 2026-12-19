# `run_promptfoo_ocr.sh` — Suite Benchmark OCR con Promptfoo

## Scopo
Valuta la qualità di estrazione OCR (Markdown strutturato con tabelle + JSON tipizzato) su fixture immagine (`benchmarks/promptfoo-ocr/fixtures/`) utilizzando la **Vision nativa di Strata** (`:8080/v1`) oppure **LiteLLM** (`:4000/v1`).

## Prerequisiti
- macOS (`Darwin`) con `promptfoo` (`brew install promptfoo` o `npx promptfoo`), `jq`, `sops`.
- `rete.json` aggiornato con i nodi `mac studio` e `lxc-strata`.

## Esempi CLI e Wizard `go.py`
```bash
# Wizard interattivo
./scripts/benchmarks/run_promptfoo_ocr.sh

# Esecuzione su Mac Studio Strata Vision
./scripts/benchmarks/run_promptfoo_ocr.sh -n mac-studio -f fattura_test.png eval

# Esecuzione su CT 300 Strata Vision (ROCm HIP)
./scripts/benchmarks/run_promptfoo_ocr.sh -n lxc-strata -f fattura_test.png eval

# Esecuzione tramite LiteLLM Gateway (alias vision)
./scripts/benchmarks/run_promptfoo_ocr.sh -n litellm -m vision -f fattura_test.png eval

# Apertura Web UI sui risultati
./scripts/benchmarks/run_promptfoo_ocr.sh view

# Mostra questa documentazione
./scripts/benchmarks/run_promptfoo_ocr.sh --doc
```

## Impatto sull'Ambiente di Produzione
- **Basso**: invia 2 richieste Vision (`markdown` e `json`) al nodo selezionato senza riavvii né modifiche di configurazione.

## Formato Output
Salva report JSON e HTML in `reports/report-<nodo>-<modello>-<memoria>-<YYYYMMDD-HHMMSS>.{json,html}`.

## Troubleshooting
- **HTTP 401**: verificare che `secrets-sops/strata-secrets.enc.yaml` (o `litellm-secrets.enc.yaml` per LiteLLM) sia decifrabile via `sops`.
- **Timeout su JSON**: verificare che il modello non consumi tutto `max_tokens` in token di ragionamento.
