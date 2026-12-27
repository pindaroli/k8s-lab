# Restore Runbook (Invariante I6)

## Principi
1. **Dati** (`diag/`, `state.db`, `cron/executions.db`): riprendere sempre la copia valida più recente tra quelle raggiungibili (L1 SATA su `pve-fw`, L2 TrueNAS, PBS, L4 `vzdump`).
2. **Logica e config** (`SOUL.md`, `config.yaml`, `cron/`, `scripts/`, `skills/`): **sempre** ri-proiettare da Git con `deploy-telegram-ro.sh --apply` come utente `hermes`.

## Drill Container L1 (usa-e-getta, rete `--network none`)
1. Avviare un container con lo stesso `RepoDigest` di `hermes-main` e `--entrypoint sleep 600` (nota: prima di `99-hermes-terminal.sh`, l'utente `hermes` nell'immagine base è UID `10000`).
2. Eseguire `docker exec -u hermes hermes-restore-test hermes profile install /opt/dist/telegram-ro --force -y`.
3. Copiare `diag/`, `state.db` e `cron/executions.db` dall'ultimo snapshot `/opt/hermes-backup/hourly/<TS>/HermesMain/profiles/telegram-ro/`.
4. Verificare:
   - `PRAGMA integrity_check == ok` su `state.db` e `cron/executions.db`;
   - 100% dei record JSONL leggibili tramite `common.envelope.normalize_record()`;
   - tutti i job cron importati in stato `enabled: False` (in pausa).
5. Misurare l'RTO (target `< 30 min`) e rimuovere container + directory temporanea.

## Verifica Archivio L4 (`vzdump` su `pve-fw`)
- Verifica integrità a 0 MB RAM: `zstd -t /zfs-sata/vzdump/dump/vzdump-qemu-101-*.vma.zst`.
- Boot completo `qmrestore` (solo con RAM libera sufficiente, es. ≥ 32 GB su `pve-fw`): aggiungere `--net0 ...,link_down=1 --onboot 0` prima di `qm start`, verificare in-guest via `qm guest exec`, rimuovere solo dopo conferma utente.
