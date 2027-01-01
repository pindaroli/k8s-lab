#!/usr/bin/env bash
# Sposta torrent mai partiti (0%) da TrueNAS qBittorrent a qb-fw (VM 101)

set -euo pipefail

REMOTE_HOST="${QB_FW_HOST:-olindo@10.10.20.10}"

show_help() {
    cat <<'EOF'
qb_handoff.sh — Sposta torrent MAI PARTITI (0%) da TrueNAS (servarr-qbittorrent) a qb-fw (VM 101)

UTILIZZO:
  ./go 39                       Avvia la modalità interattiva guidata (nessun parametro da ricordare)
  ./go 39 -h | --help           Mostra questa schermata di aiuto
  ./go 39 [opzioni]             Esegue in modalità diretta CLI su VM 101

OPZIONI CLI:
  --list                        Elenca tutti i torrent mai partiti su TrueNAS (sola lettura)
  --queued-only                 Considera solo i torrent in stato queuedDL (esclude stalledDL/metaDL)
  --category <nome>             Filtra per categoria esatta (es. video-filebot)
  --tag <nome>                  Sposta solo i torrent con questo tag (rimosso all'arrivo su qb-fw)
  --hashes <h1,h2,...>          Sposta gli hash (o prefissi) specificati separati da virgola
  --limit <N>                   Sposta al massimo i primi N torrent in ordine FIFO (più vecchi prima)
  --all                         Autorizza lo spostamento di tutti i candidati trovati
  --stopped                     Aggiunge i torrent fermi (stopped) su qb-fw
  --dry-run                     Simula lo spostamento senza modificare nulla
  --allow-low-space             Ignora la guardia di spazio libero (50 GiB) su /srv/qb-fw

PROTEZIONI ATTIVE:
  • Accetta solo torrent con progress=0, downloaded=0, completed=0, uploaded=0, dlspeed=0, upspeed=0
    e stato in {queuedDL, stoppedDL, stalledDL, metaDL, forcedMetaDL}.
  • Gestisce automaticamente magnet (size=0) e .torrent con metadati (+ filePrio=0 e contentLayout).
  • Rimuove solo il riferimento su TrueNAS (deleteFiles=false) DOPO conferma su qb-fw.
  • Al 100%, il rientro verso TrueNAS è gestito automaticamente da qb-fw-drain.timer (ogni 5 min).

ESEMPI:
  ./go 39                                     # Menu guidato (scegli per numero, es. 1,3 o 1-4)
  ./go 39 --list                              # Vedi cosa è pronto da spostare
  ./go 39 --category video-filebot --limit 3 --dry-run
  ./go 39 --tag to-fw                         # Sposta solo quelli taggati 'to-fw' in WebUI
  ./go 39 --hashes a25c4234,5a4b7b62          # Sposta torrent specifici
EOF
}

run_remote() {
    local args_q=""
    local arg
    for arg in "$@"; do
        args_q+=" $(printf '%q' "$arg")"
    done
    ssh -o BatchMode=yes "$REMOTE_HOST" "set -a; . /opt/qb-fw/drain.env; set +a; exec python3 /opt/qb-fw/handoff.py${args_q}"
}

if [[ "${1:-}" == "-h" || "${1:-}" == "--help" || "${1:-}" == "help" ]]; then
    show_help
    exit 0
fi

# Modalità diretta CLI: passa tutti i parametri a handoff.py su VM 101
if [[ $# -gt 0 ]]; then
    run_remote "$@"
    exit $?
fi

# Modalità non-interattiva senza argomenti: sola lettura (--list)
if [[ ! -t 0 ]]; then
    run_remote --list
    exit $?
fi

# Modalità interattiva guidata (stdlib Python locale via -c per mantenere stdin collegato al TTY)
PY_CODE=$(cat <<'PY'
import json
import os
import re
import shlex
import subprocess
import sys
from collections import Counter
from pathlib import Path

_SCRIPTS_DIR = Path(os.environ.get("SCRIPTS_DIR", Path.cwd() / "scripts"))
if str(_SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(_SCRIPTS_DIR))
from utils.menu import BackToMenu, ask, confirm as menu_confirm  # noqa: E402

REMOTE_HOST = os.environ["REMOTE_HOST"]

def fmt_size(n: int) -> str:
    if n <= 0:
        return "magnet(?)"
    gb = n / (1024**3)
    return f"{gb:.1f} GiB" if gb >= 1 else f"{n / (1024**2):.1f} MiB"

def ssh_handoff(args: list[str], capture: bool = False) -> subprocess.CompletedProcess:
    quoted = " ".join(shlex.quote(a) for a in args)
    remote = f"set -a; . /opt/qb-fw/drain.env; set +a; exec python3 /opt/qb-fw/handoff.py {quoted}"
    return subprocess.run(
        ["ssh", "-o", "BatchMode=yes", REMOTE_HOST, remote],
        text=True,
        capture_output=capture,
    )

def fetch_candidates(queued_only: bool = False) -> dict:
    cmd = ["--list-json"] + (["--queued-only"] if queued_only else [])
    proc = ssh_handoff(cmd, capture=True)
    if proc.returncode != 0:
        print(f"❌ Errore nel recupero lista da {REMOTE_HOST}:", proc.stderr.strip(), file=sys.stderr)
        sys.exit(proc.returncode)
    return json.loads(proc.stdout)

def parse_selection(raw: str, max_n: int) -> list[int] | None:
    """Parse '1,3,5-7' into sorted unique 1-based indices, or None if invalid."""
    chosen: set[int] = set()
    for part in raw.split(","):
        part = part.strip()
        if not part:
            continue
        m = re.fullmatch(r"(\d+)-(\d+)", part)
        if m:
            a, b = int(m.group(1)), int(m.group(2))
            if a > b:
                a, b = b, a
            if a < 1 or b > max_n:
                return None
            chosen.update(range(a, b + 1))
        elif part.isdigit():
            idx = int(part)
            if idx < 1 or idx > max_n:
                return None
            chosen.add(idx)
        else:
            return None
    return sorted(chosen) if chosen else None

def render_list(data: dict, queued_only: bool) -> list[dict]:
    cands = data["candidates"]
    free_b = data.get("free_bytes")
    free_str = f"{free_b / (1024**3):.1f} GiB liberi su /srv/qb-fw" if free_b is not None else "spazio qb-fw n/d"
    mode_lbl = " (solo queuedDL)" if queued_only else ""
    print(f"\n📦 Torrent MAI PARTITI su TrueNAS{mode_lbl}: {len(cands)}  |  💾 {free_str}")
    print("-" * 92)
    for i, t in enumerate(cands, start=1):
        kind = "TOR" if t["has_metadata"] else "MAG"
        cat = t["category"] or "-"
        tags = f" [{','.join(t['tags'])}]" if t["tags"] else ""
        name = t["name"]
        if len(name) > 68:
            name = name[:65] + "..."
        print(f" [{i:2d}] {kind} {t['state']:9s} {fmt_size(t['size']):>9s}  {cat:<13s}  {name}{tags}")
    print("-" * 92)
    return cands

def main() -> int:
    queued_only = False
    while True:
        data = fetch_candidates(queued_only=queued_only)
        cands = render_list(data, queued_only)
        if not cands:
            print("Nessun torrent mai partito in coda su TrueNAS.")
            return 0

        cats = Counter(t["category"] or "(senza categoria)" for t in cands)
        tags = Counter(tg for t in cands for tg in t["tags"])
        print("Come vuoi selezionare?")
        print("  • Numeri / range  : es.  1,3  oppure  1-4  (scegli direttamente dalla lista)")
        print(f"  • [n] Primi N FIFO: sposta i più vecchi (1..{len(cands)})")
        print(f"  • [c] Categoria   : {', '.join(f'{k} ({v})' for k, v in cats.most_common())}")
        if tags:
            print(f"  • [t] Tag         : {', '.join(f'{k} ({v})' for k, v in tags.most_common())}")
        else:
            print("  • [t] Tag         : nessun tag presente ora (es. to-fw)")
        toggle_lbl = "mostra anche stalledDL/metaDL" if queued_only else "filtra solo queuedDL"
        print(f"  • [q] {toggle_lbl}")
        print("  • [a] Tutti       |  [Esc / 0 / Invio] Esci")

        try:
            choice = ask("\nScelta: ", "0")
        except BackToMenu:
            print("Uscita.")
            return 0
        low = choice.lower()

        if low in {"0", "exit", "quit", "esci"}:
            print("Uscita.")
            return 0
        if low == "q":
            queued_only = not queued_only
            continue

        try:
            cli_args: list[str] = []
            if low == "n":
                num = ask(f"Quanti torrent (più vecchi, 1-{len(cands)}) [Esc=indietro]: ")
                if not num.isdigit() or not (1 <= int(num) <= len(cands)):
                    print("❌ Numero non valido.")
                    continue
                cli_args = ["--limit", num]
            elif low == "c":
                cat_list = list(cats.keys())
                while True:
                    print("\nCategorie disponibili:")
                    for idx, (ck, cv) in enumerate(cats.most_common(), start=1):
                        print(f"  [{idx}] {ck} ({cv})")
                    pick = ask("Numero categoria (o nome esatto) [Esc=indietro]: ")
                    if pick.isdigit() and 1 <= int(pick) <= len(cat_list):
                        cat_name = cats.most_common()[int(pick) - 1][0]
                    else:
                        cat_name = pick
                    if cat_name == "(senza categoria)":
                        cat_name = ""
                    try:
                        lim = ask("Quanti torrent spostare (Invio = tutti, Esc=indietro): ")
                    except BackToMenu:
                        continue
                    cli_args = ["--category", cat_name]
                    if lim.isdigit() and int(lim) > 0:
                        cli_args += ["--limit", lim]
                    else:
                        cli_args += ["--all"]
                    break
            elif low == "t":
                tag_name = ask("Nome tag [to-fw] (Esc=indietro): ", "to-fw")
                cli_args = ["--tag", tag_name]
            elif low == "a":
                cli_args = ["--all"]
            else:
                idxs = parse_selection(choice, len(cands))
                if not idxs:
                    print(f"❌ Selezione non valida: {choice!r}. Usa numeri (es. 1,3-5), n, c, t, q, a o 0.")
                    continue
                selected_hashes = [cands[i - 1]["hash"] for i in idxs]
                cli_args = ["--hashes", ",".join(selected_hashes)]

            if queued_only and "--hashes" not in cli_args:
                cli_args.append("--queued-only")

            if menu_confirm("Aggiungere fermi (stopped) su qb-fw?", default=False):
                cli_args.append("--stopped")

            print("\n=== Anteprima (dry-run) ===")
            ssh_handoff(cli_args + ["--dry-run"])
            print("")
            if menu_confirm("Confermi lo spostamento REALE verso qb-fw?", default=False):
                return ssh_handoff(cli_args).returncode
            print("Annullato (nessuna modifica effettuata).")
            return 0
        except BackToMenu:
            continue

if __name__ == "__main__":
    sys.exit(main())
PY
)
export PATH="/opt/homebrew/bin:/usr/local/bin:$PATH"
SCRIPTS_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
SCRIPTS_DIR="$SCRIPTS_DIR" REMOTE_HOST="$REMOTE_HOST" python3 -c "$PY_CODE"
