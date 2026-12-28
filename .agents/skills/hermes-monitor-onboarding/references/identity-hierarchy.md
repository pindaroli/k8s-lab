# Gerarchia Identità Read-Only (Invariante I5)

1. **API nativa read-only** (preferenza massima):
   - TrueNAS: gruppo built-in `truenas_readonly_administrators` (`READONLY_ADMIN`).
   - OPNsense: API key utente dedicato con soli permessi di lettura/diagnostica.
   - Proxmox: ruolo `PVEAuditor` su token API dedicato.
2. **Utente OS non-root + singolo wrapper root zero-argomenti**:
   - `password_disabled: true`, `ssh_password_enabled: false`, `smb: false`.
   - `sudo_commands_nopasswd: ["/path/wrapper \"\""]`, rifiuta qualsiasi argomento (`len(sys.argv) != 1` → `rc=2`).
   - Ogni antenata da `/` al wrapper e al padre della home SSH deve essere `root:root` e non scrivibile da group/other (`mode & 0o022 == 0`).
   - Hash verificato sia da `provision_*.py --check` sia dal sensore via `probe_hashes`.
3. **Eccezioni**: ammesse solo se documentate e approvate nel piano dedicato.

I segreti vivono in `secrets-sops/<sys>-diag-ro.enc.yaml` e sono proiettati secondo il modello `1 profilo = 1 container` (Archetipo 3 di `mcp-secret-projection-pattern.md`): directory dedicata `/opt/mcp-fleet/secrets/executor-ro/` montata `:ro` sul solo container `homelab-executor` (`EXECUTOR_PROFILE=ro`) con staging in `tmpfs` per l'utente non-root `executor-ro`.
