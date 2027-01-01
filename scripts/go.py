#!/usr/bin/env python3
"""
Launcher interattivo per gli script del progetto Homelab.
Scansiona la directory corrente (o 'scripts/' se lanciato dalla root),
elenca gli script eseguibili e permette all'utente di selezionarne uno tramite numero.
Supporta anche il lancio diretto tramite argomento (es. ./go 5) e la stampa
non-interattiva del catalogo tramite --list.
"""

import os
import platform
import re
import subprocess
import sys
from pathlib import Path

# Aggiungi scripts/ al path per poter importare utils.common e utils.menu
_base = os.path.dirname(os.path.realpath(__file__))
sys.path.insert(0, _base)
from utils.common import Colors
from utils.menu import (
    BackToMenu,
    choose,
    load_go_menus,
    run_declarative_menu,
    wait_return_or_exit,
)

# Determina la cartella degli script e la root del repository
SCRIPT_DIR = _base
REPO_ROOT = Path(SCRIPT_DIR).parent
CATALOG_PATH = REPO_ROOT / "scripts" / "mcp_tools.yaml"

_REQUIRES_RE = re.compile(r"^#\s*@requires:\s*([a-zA-Z0-9_-]+)\s*$", re.IGNORECASE)


def get_script_requires(filepath):
    """Restituisce la piattaforma richiesta da '# @requires: darwin|linux', se presente."""
    try:
        with open(filepath, "r", encoding="utf-8") as f:
            for _ in range(15):
                line = f.readline()
                if not line:
                    break
                m = _REQUIRES_RE.match(line.strip())
                if m:
                    return m.group(1).lower()
    except Exception:
        pass
    return None


def is_compatible_platform(filepath, current_os=None):
    """Verifica se lo script è compatibile con il sistema operativo corrente."""
    req = get_script_requires(filepath)
    if not req:
        return True
    actual = (current_os or platform.system()).strip().lower()
    return req == actual


def get_script_description(filepath):
    """Estrae una breve descrizione dallo script guardando i primi commenti/docstring."""
    desc = "Nessuna descrizione."
    my_basename = os.path.basename(filepath)
    try:
        with open(filepath, 'r', encoding='utf-8') as f:
            lines = []
            for _ in range(15):
                line = f.readline()
                if not line:
                    break
                lines.append(line)

            in_docstring = False
            doc_lines = []
            for line in lines:
                l = line.strip()
                if l.startswith('"""') or l.startswith("'''"):
                    if in_docstring:
                        break
                    in_docstring = True
                    if len(l) > 3:
                        doc_lines.append(l[3:])
                    continue
                if in_docstring:
                    doc_lines.append(l)
            if doc_lines:
                return doc_lines[0][:60] + ("..." if len(doc_lines[0]) > 60 else "")

            for line in lines:
                stripped = line.strip()
                if stripped.startswith("#") and not stripped.startswith("#!"):
                    text = stripped[1:].strip()
                    if text.startswith("@"):
                        continue
                    if (
                        text
                        and text != my_basename
                        and not text.startswith("=")
                        and not text.startswith("-")
                    ):
                        return text[:60] + ("..." if len(text) > 60 else "")
    except Exception:
        pass

    return desc


def print_menu(scripts, go_menus=None):
    """Stampa il menu ad albero raggruppato per sottocartella."""
    go_menus = go_menus or {}
    print(f"\n{Colors.HEADER}{Colors.BOLD}HOMELAB SCRIPT LAUNCHER{Colors.ENDC}")
    print(f"[{SCRIPT_DIR}]\n")

    current_dir = None
    for idx, s in enumerate(scripts, start=1):
        parts = s['name'].split(os.sep)
        if len(parts) > 1:
            dir_name = os.sep.join(parts[:-1])
            file_name = parts[-1]
        else:
            dir_name = ""
            file_name = s['name']

        if dir_name != current_dir:
            current_dir = dir_name
            display_dir = current_dir if current_dir else "root"
            print(f"\n{Colors.HEADER}📁 {display_dir}/{Colors.ENDC}")

        indent = "  " if current_dir else ""
        badge = f"{Colors.OKGREEN}▸{Colors.ENDC} " if s['repo_rel'] in go_menus else "  "
        print(f"{indent}{Colors.OKGREEN}[{idx:2d}]{Colors.ENDC} {badge}{Colors.OKCYAN}{file_name:<30}{Colors.ENDC} - {s['desc']}")

    print(f"\n{Colors.WARNING}[ 0]{Colors.ENDC} {Colors.BOLD}Esci{Colors.ENDC}")


def _build_env():
    """Prepara l'ambiente di esecuzione con PATH robusto e PYTHONPATH su scripts/."""
    env = os.environ.copy()
    common_paths = ["/opt/homebrew/bin", "/usr/local/bin", "/usr/bin", "/bin"]
    current_path = env.get("PATH", "")
    parts = [p for p in current_path.split(os.pathsep) if p]
    for p in reversed(common_paths):
        if p not in parts:
            parts.insert(0, p)
    env["PATH"] = os.pathsep.join(parts)
    env["PYTHONPATH"] = f"{SCRIPT_DIR}:{env.get('PYTHONPATH', '')}".strip(':')

    for var in ["HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "http_proxy", "https_proxy", "all_proxy"]:
        env.pop(var, None)
    return env


def _execute_script(choice_idx, selected, extra_args, env):
    """Esegue lo script selezionato e restituisce il returncode."""
    args_str = " ".join(extra_args)
    suffix = f" {args_str}" if args_str else ""
    print(f"\n{Colors.BOLD}Eseguo [{choice_idx}]: {selected['name']}{suffix}...{Colors.ENDC}")
    print("-" * 50)
    rc = 0
    try:
        if selected['path'].endswith('.py'):
            cmd = [sys.executable, selected['path']] + extra_args
        else:
            cmd = [selected['path']] + extra_args
        rc = subprocess.call(cmd, env=env)
    except KeyboardInterrupt:
        print(f"\n{Colors.WARNING}Esecuzione di {selected['name']} interrotta dall'utente.{Colors.ENDC}")
        rc = 130
    except Exception as e:
        print(f"\n{Colors.WARNING}Errore nell'esecuzione: {e}{Colors.ENDC}")
        rc = 1
    print("-" * 50)
    return rc


def main():
    # Trova tutti gli script .sh eseguibili validi compatibili con l'OS corrente
    scripts = []
    my_name = os.path.basename(__file__)
    exclude_dirs = {"unit-test", "utils"}

    for root, dirs, files in os.walk(SCRIPT_DIR):
        dirs[:] = [d for d in dirs if not d.startswith('.') and d not in exclude_dirs]

        for f in files:
            if f == "go.py" or f == my_name or f.startswith('.'):
                continue
            # Gli entry-point per l'utente sono esclusivamente gli script shell (.sh)
            if f.endswith('.sh'):
                full_path = os.path.join(root, f)
                if os.path.isfile(full_path) and os.access(full_path, os.X_OK):
                    if not is_compatible_platform(full_path):
                        continue
                    rel_path = os.path.relpath(full_path, SCRIPT_DIR)
                    repo_rel = os.path.relpath(full_path, str(REPO_ROOT)).replace(os.sep, "/")
                    scripts.append({
                        'name': rel_path,
                        'repo_rel': repo_rel,
                        'path': full_path,
                        'desc': get_script_description(full_path),
                    })

    # Ordina gli script in base al percorso relativo
    scripts.sort(key=lambda x: x['name'])

    # Carica eventuali submenu dichiarativi da scripts/mcp_tools.yaml
    try:
        go_menus = load_go_menus(CATALOG_PATH)
    except Exception:
        go_menus = {}

    # Modalità non-interattiva --list
    if len(sys.argv) > 1 and sys.argv[1] == "--list":
        print_menu(scripts, go_menus)
        sys.exit(0)

    env = _build_env()

    # Modalità CLI con numero: ./go <N> [args...]
    if len(sys.argv) > 1 and sys.argv[1].isdigit():
        choice_idx = int(sys.argv[1])
        extra_args = sys.argv[2:]
        if choice_idx == 0:
            print("Uscita.")
            sys.exit(0)
        if not (1 <= choice_idx <= len(scripts)):
            print(f"{Colors.WARNING}Scelta non valida: {choice_idx}. Inserisci un numero tra 1 e {len(scripts)}.{Colors.ENDC}")
            sys.exit(1)

        selected = scripts[choice_idx - 1]
        # Pass-through diretto se ci sono extra args o terminale non interattivo
        if extra_args or not sys.stdin.isatty():
            rc = _execute_script(choice_idx, selected, extra_args, env)
            print(f"{Colors.BOLD}Esecuzione terminata.{Colors.ENDC}")
            sys.exit(rc)

        # ./go <N> interattivo senza extra args: entra nel submenu (se presente) o esegue
        pending_idx = choice_idx
    else:
        if not sys.stdin.isatty():
            print_menu(scripts, go_menus)
            print(f"\n{Colors.FAIL}ATTENZIONE: Il terminale attuale non è interattivo.{Colors.ENDC}")
            print("Esegui lo script direttamente in un terminale reale usando: ./go o ./go <numero>")
            sys.exit(1)
        pending_idx = None

    # Raggruppa gli script per cartella mantenendo l'indice globale (1..N) invariato
    folders = {}
    for idx, s in enumerate(scripts, start=1):
        parts = s['name'].split(os.sep)
        folder = os.sep.join(parts[:-1]) if len(parts) > 1 else "root"
        folders.setdefault(folder, []).append((idx, s))

    sorted_folders = sorted(folders.keys())
    folder_options = [f"* Tutti gli script (ricerca globale) ({len(scripts)})"]
    for folder in sorted_folders:
        count = len(folders[folder])
        folder_options.append(f"📁 {folder}/ ({count})")

    def _build_script_options(entries, show_dir=False):
        label_key = (lambda s: s['name']) if show_dir else (lambda s: os.path.basename(s['name']))
        max_len = max((len(label_key(s)) for _, s in entries), default=20)
        opts = []
        for idx, s in entries:
            badge = "[▸]" if s['repo_rel'] in go_menus else "   "
            opts.append(f"[{idx:2d}] {badge} {label_key(s):<{max_len}} — {s['desc']}")
        return opts

    # Loop interattivo a 2 livelli (Esc risale sempre di 1 livello; da root esce)
    active_folder = None
    while True:
        if pending_idx is not None:
            choice_idx = pending_idx
            pending_idx = None
        else:
            if active_folder is None:
                try:
                    f_pos = choose(
                        "HOMELAB SCRIPT LAUNCHER — Cartelle (↑/↓ muovi, digita per filtrare, Enter apre, Esc esci)",
                        folder_options,
                        searchable=True,
                    )
                except (BackToMenu, KeyboardInterrupt):
                    print("Uscita.")
                    sys.exit(0)
                active_folder = "__ALL__" if f_pos == 0 else sorted_folders[f_pos - 1]

            if active_folder == "__ALL__":
                entries = list(enumerate(scripts, start=1))
                title = "HOMELAB SCRIPT LAUNCHER — Tutti gli script (Esc=cartelle)"
                script_options = _build_script_options(entries, show_dir=True)
            else:
                entries = folders[active_folder]
                title = f"HOMELAB SCRIPT LAUNCHER — {active_folder}/ (Esc=cartelle)"
                script_options = _build_script_options(entries, show_dir=False)

            try:
                sel_pos = choose(title, script_options, searchable=True)
            except (BackToMenu, KeyboardInterrupt):
                active_folder = None
                continue
            choice_idx = entries[sel_pos][0]

        selected = scripts[choice_idx - 1]
        menu_def = go_menus.get(selected['repo_rel'])
        if menu_def:
            try:
                run_args = run_declarative_menu(menu_def)
            except (BackToMenu, KeyboardInterrupt):
                continue
        else:
            run_args = []

        _execute_script(choice_idx, selected, run_args, env)
        if not wait_return_or_exit():
            print("Uscita.")
            sys.exit(0)


if __name__ == "__main__":
    main()
