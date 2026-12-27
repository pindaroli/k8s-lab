# Checklist Gate di Onboarding (`hermes-external-monitor`)

- [ ] **Identità RO:** `provision_<sys>_ro.py --check` → `drift_count == 0`, catena directory `0:0`, `mode & 0o022 == 0`, `restrict,from="10.10.20.10"`.
- [ ] **Sensore v2:** `envelope.validate_envelope()` = `[]`, payload < 32 KB, p95 < 20s su 20 chiamate consecutive, fixture di leak = 0 segreti emessi.
- [ ] **Regole & Test:** `unittest` 100% PASS, incluso ciclo `condition` (alert → rientro → recidiva), `warn_streaks` e zero modifiche a `scripts/common/engine.py`.
- [ ] **Skill & MCP:** `skills/<sys>-diag/SKILL.md` ≤ 6 KB; somma skill analisti ≤ 30 KB; 0 match su `cron/prompt_scan.py:_CRON_SKILL_ASSEMBLED_PATTERNS`; 0 warning `suspicious description content` nei log gateway.
- [ ] **Deploy GitOps:** `deploy-telegram-ro.sh --check` → `drift_count == 0`, `orphan_count == 0`, `wrong_owner_count == 0`, `unmigrated_diag == []`.
- [ ] **Restore L1:** `PRAGMA integrity_check == ok` su `state.db` e `cron/executions.db`, JSONL parsati via `normalize_record()`, job importati in pausa, RTO < 30 min.
- [ ] **Wiki:** `in_use_by` aggiornato su `hermes-external-monitor-pattern.md`; `validate_network.py` e `build_wiki_context.py` exit `0`.
