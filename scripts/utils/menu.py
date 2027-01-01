#!/usr/bin/env python3
"""Shared interactive menu engine for ./go and homelab scripts.

Uses `gum` (Homebrew) when available, with automatic stdlib termios/tty fallback.
Safe to import on CI/Linux even when `gum`, `yq`, or `PyYAML` are absent.
"""

from __future__ import annotations

import json
import os
import re
import select
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any, Optional

try:
    import termios
    import tty
except ImportError:  # pragma: no cover - non-POSIX fallback
    termios = None  # type: ignore[assignment]
    tty = None  # type: ignore[assignment]

try:
    import yaml  # type: ignore[import-untyped]
except ImportError:
    yaml = None  # type: ignore[assignment]

_TEMPLATE_VAR_RE = re.compile(r"\{\{\s*([a-zA-Z0-9_]+)\s*\}\}")
_HOMEBREW_DIRS = ("/opt/homebrew/bin", "/usr/local/bin")
_LABEL_SEP = "  —  "


class BackToMenu(Exception):
    """Raised when the user presses Esc/Ctrl-C to go back one menu level."""


def _augmented_path(env_path: Optional[str] = None) -> str:
    current = env_path if env_path is not None else os.environ.get("PATH", "")
    parts = [p for p in current.split(os.pathsep) if p]
    for candidate in reversed(_HOMEBREW_DIRS):
        if candidate not in parts:
            parts.insert(0, candidate)
    return os.pathsep.join(parts)


def _find_bin(name: str) -> Optional[str]:
    return shutil.which(name, path=_augmented_path())


def _gum_env() -> dict[str, str]:
    env = os.environ.copy()
    env["PATH"] = _augmented_path(env.get("PATH", ""))
    return env


def load_go_menus(catalog_path: Path | str) -> dict[str, Any]:
    """Load top-level `go_menus:` mapping from scripts/mcp_tools.yaml without requiring a venv."""
    path = Path(catalog_path)
    if not path.is_file():
        return {}

    if yaml is not None:
        with open(path, "r", encoding="utf-8") as fh:
            data = yaml.safe_load(fh) or {}
        menus = data.get("go_menus")
        return menus if isinstance(menus, dict) else {}

    yq_bin = _find_bin("yq")
    if yq_bin is None:
        raise RuntimeError(
            "Impossibile caricare go_menus: né PyYAML né 'yq' sono disponibili nel sistema."
        )

    proc = subprocess.run(
        [yq_bin, "-o=json", ".go_menus // {}", str(path)],
        capture_output=True,
        text=True,
        check=True,
        env=_gum_env(),
    )
    menus = json.loads(proc.stdout or "{}")
    return menus if isinstance(menus, dict) else {}


def _read_key() -> str:
    """Read a single keypress from stdin (distinguishing bare Esc from ANSI sequences)."""
    if termios is None or tty is None or not sys.stdin.isatty():
        line = sys.stdin.readline()
        if not line:
            return "ESC"
        return "\r" if line in ("\n", "\r\n") else line.strip()

    fd = sys.stdin.fileno()
    old = termios.tcgetattr(fd)
    try:
        tty.setraw(fd)
        ch = sys.stdin.read(1)
        if ch == "\x1b":
            # Check if more bytes follow immediately (arrow key / escape sequence)
            if select.select([sys.stdin], [], [], 0.05)[0]:
                seq = sys.stdin.read(2)
                if seq == "[A":
                    return "UP"
                if seq == "[B":
                    return "DOWN"
                return "ESC_SEQ"
            return "ESC"
        if ch in ("\r", "\n"):
            return "ENTER"
        if ch == "\x03":
            return "CTRL_C"
        if ch in ("\x7f", "\x08"):
            return "BACKSPACE"
        return ch
    finally:
        termios.tcsetattr(fd, termios.TCSADRAIN, old)


def _fallback_choose(title: str, options: list[str]) -> int:
    print(f"\n{title}")
    for idx, opt in enumerate(options, start=1):
        print(f"  [{idx:2d}] {opt}")
    print("  [ 0] Indietro / Esc")

    while True:
        raw = ask(f"Seleziona [0-{len(options)}]", default="")
        if raw == "0":
            raise BackToMenu()
        if raw.isdigit():
            val = int(raw)
            if 1 <= val <= len(options):
                return val - 1
        print(f"Scelta non valida: '{raw}'.")


def _fallback_choose_multi(title: str, options: list[str]) -> list[int]:
    print(f"\n{title}")
    for idx, opt in enumerate(options, start=1):
        print(f"  [{idx:2d}] {opt}")
    print("  (Indici separati da virgola, es. 1,3 | 'all' tutti | 0/Esc indietro)")

    while True:
        raw = ask("Selezione multipla", default="")
        low = raw.strip().lower()
        if not low or low == "0":
            raise BackToMenu()
        if low == "all":
            return list(range(len(options)))
        indices: list[int] = []
        valid = True
        for part in raw.split(","):
            token = part.strip()
            if not token.isdigit():
                valid = False
                break
            num = int(token)
            if not (1 <= num <= len(options)):
                valid = False
                break
            if (num - 1) not in indices:
                indices.append(num - 1)
        if valid and indices:
            return indices
        print(f"Selezione non valida: '{raw}'.")


def choose(title: str, options: list[str], *, searchable: bool = False) -> int:
    """Display a single-select menu and return the 0-based index. Esc raises BackToMenu."""
    if not options:
        raise BackToMenu("Nessuna opzione disponibile.")

    gum_bin = _find_bin("gum")
    if gum_bin is None:
        return _fallback_choose(title, options)

    if searchable:
        cmd = [
            gum_bin,
            "filter",
            "--header",
            title,
            "--header.foreground",
            "255",
            "--placeholder",
            "Filtra per nome o numero...",
            "--placeholder.foreground",
            "246",
            "--prompt.foreground",
            "117",
            "--indicator.foreground",
            "117",
            "--match.foreground",
            "117",
            "--height",
            "20",
            "--limit",
            "1",
        ]
    else:
        height = min(max(len(options) + 2, 5), 20)
        cmd = [
            gum_bin,
            "choose",
            "--header",
            title,
            "--header.foreground",
            "255",
            "--cursor.foreground",
            "117",
            "--height",
            str(height),
            "--limit",
            "1",
        ]

    input_payload = "\n".join(options)
    proc = subprocess.run(
        cmd,
        input=input_payload,
        stdout=subprocess.PIPE,
        text=True,
        env=_gum_env(),
    )
    if proc.returncode in (1, 130):
        raise BackToMenu()
    if proc.returncode != 0:
        raise BackToMenu(f"gum exited with code {proc.returncode}")

    selected = proc.stdout.rstrip("\n")
    if not selected:
        raise BackToMenu()
    try:
        return options.index(selected)
    except ValueError:
        stripped = selected.strip()
        for i, opt in enumerate(options):
            if opt.strip() == stripped:
                return i
        raise BackToMenu(f"Opzione non riconosciuta: {selected!r}")


def choose_multi(title: str, options: list[str]) -> list[int]:
    """Display a multi-select menu and return 0-based indices. Esc raises BackToMenu."""
    if not options:
        return []

    gum_bin = _find_bin("gum")
    if gum_bin is None:
        return _fallback_choose_multi(title, options)

    height = min(max(len(options) + 2, 5), 20)
    cmd = [
        gum_bin,
        "choose",
        "--header",
        title,
        "--height",
        str(height),
        "--no-limit",
    ]
    proc = subprocess.run(
        cmd,
        input="\n".join(options),
        stdout=subprocess.PIPE,
        text=True,
        env=_gum_env(),
    )
    if proc.returncode in (1, 130):
        raise BackToMenu()
    if proc.returncode != 0:
        raise BackToMenu(f"gum exited with code {proc.returncode}")

    lines = [line for line in proc.stdout.splitlines() if line]
    if not lines:
        return []

    indices: list[int] = []
    used: set[int] = set()
    for line in lines:
        found: Optional[int] = None
        for i, opt in enumerate(options):
            if i not in used and (opt == line or opt.strip() == line.strip()):
                found = i
                break
        if found is not None:
            indices.append(found)
            used.add(found)
    return indices


def _fallback_ask(prompt: str, default: str = "") -> str:
    suffix = f" [{default}]" if default else ""
    if termios is None or tty is None or not sys.stdin.isatty():
        try:
            val = input(f"{prompt}{suffix}: ")
        except (EOFError, KeyboardInterrupt):
            raise BackToMenu()
        return val if val != "" else default

    sys.stdout.write(f"{prompt}{suffix}: ")
    sys.stdout.flush()
    buf: list[str] = []
    while True:
        key = _read_key()
        if key in ("ESC", "CTRL_C"):
            sys.stdout.write("\n")
            sys.stdout.flush()
            raise BackToMenu()
        if key == "ENTER":
            sys.stdout.write("\n")
            sys.stdout.flush()
            val = "".join(buf)
            return val if val != "" else default
        if key == "BACKSPACE":
            if buf:
                buf.pop()
                sys.stdout.write("\b \b")
                sys.stdout.flush()
        elif len(key) == 1 and key.isprintable():
            buf.append(key)
            sys.stdout.write(key)
            sys.stdout.flush()


def ask(prompt: str, default: str = "") -> str:
    """Prompt for a text value. Esc/Ctrl-C raises BackToMenu."""
    gum_bin = _find_bin("gum")
    if gum_bin is None:
        return _fallback_ask(prompt, default=default)

    cmd = [gum_bin, "input", "--header", prompt]
    if default:
        cmd.extend(["--value", default])
    else:
        cmd.extend(["--placeholder", "Premi Esc per tornare indietro"])

    proc = subprocess.run(
        cmd,
        stdout=subprocess.PIPE,
        text=True,
        env=_gum_env(),
    )
    if proc.returncode == 130:
        raise BackToMenu()
    if proc.returncode != 0:
        raise BackToMenu()
    return proc.stdout.rstrip("\n")


def confirm(prompt: str, default: bool = False) -> bool:
    """Ask for yes/no confirmation. Esc (exit 130) raises BackToMenu."""
    gum_bin = _find_bin("gum")
    if gum_bin is None:
        hint = "[S/n]" if default else "[s/N]"
        raw = _fallback_ask(f"{prompt} {hint}", default="").strip().lower()
        if not raw:
            return default
        return raw in ("s", "si", "sì", "y", "yes")

    cmd = [
        gum_bin,
        "confirm",
        prompt,
        "--affirmative",
        "Conferma",
        "--negative",
        "Annulla",
    ]
    if default:
        cmd.append("--default")

    proc = subprocess.run(cmd, env=_gum_env())
    if proc.returncode == 0:
        return True
    if proc.returncode == 1:
        return False
    if proc.returncode == 130:
        raise BackToMenu()
    return False


def wait_return_or_exit(
    prompt: str = "Esecuzione terminata. [Invio] torna al menu ./go | [Esc] esci",
) -> bool:
    """Wait for a single key: Enter returns True (back to menu), Esc/'q'/Ctrl-C returns False."""
    if not sys.stdin.isatty():
        return False

    sys.stdout.write(f"\n{prompt} ")
    sys.stdout.flush()
    while True:
        key = _read_key()
        if key == "ENTER":
            sys.stdout.write("\n")
            sys.stdout.flush()
            return True
        if key in ("ESC", "CTRL_C", "q", "Q"):
            sys.stdout.write("\n")
            sys.stdout.flush()
            return False


def _format_item_label(item: dict[str, Any]) -> str:
    label = str(item["label"])
    prefix = "[▸] " if "submenu" in item else ""
    desc = item.get("description")
    if desc:
        return f"{prefix}{label}{_LABEL_SEP}{desc}"
    return f"{prefix}{label}"


def _resolve_prompts_and_args(item: dict[str, Any]) -> list[str]:
    base_args = [str(a) for a in item.get("args", [])]
    prompts = item.get("prompts") or []
    values: dict[str, Any] = {}
    flag_args: list[str] = []

    for p in prompts:
        name = str(p["name"])
        ptype = str(p["type"])
        text = str(p.get("prompt", name))
        default = p.get("default")
        flag = p.get("flag")
        optional = bool(p.get("optional", False))

        if ptype == "confirm":
            val_bool = confirm(text, default=bool(default) if default is not None else False)
            values[name] = "true" if val_bool else "false"
            if flag and val_bool:
                flag_args.append(str(flag))
        elif ptype == "choice":
            choices = [str(c) for c in p.get("choices", [])]
            idx = choose(text, choices, searchable=len(choices) > 12)
            chosen = choices[idx]
            values[name] = chosen
            if flag:
                flag_args.extend([str(flag), chosen])
        elif ptype == "int":
            default_str = "" if default is None else str(default)
            while True:
                raw = ask(text, default=default_str).strip()
                if not raw and optional:
                    values[name] = ""
                    break
                if raw.lstrip("-").isdigit():
                    values[name] = raw
                    if flag:
                        flag_args.extend([str(flag), raw])
                    break
                print(f"Inserisci un numero intero valido (ricevuto: {raw!r}).")
        else:  # text
            default_str = "" if default is None else str(default)
            raw = ask(text, default=default_str).strip()
            values[name] = raw
            if flag and (raw or not optional):
                flag_args.extend([str(flag), raw])

    def _subst(arg: str) -> str:
        return _TEMPLATE_VAR_RE.sub(lambda m: str(values.get(m.group(1), "")), arg)

    resolved: list[str] = []
    for a in base_args:
        sub = _subst(a)
        if sub != "" or not _TEMPLATE_VAR_RE.search(a):
            resolved.append(sub)
    resolved.extend(flag_args)
    return resolved


def run_declarative_menu(menu_def: dict[str, Any]) -> list[str]:
    """Navigate a declarative `go_menus:` definition recursively and return CLI args.

    Pressing Esc in a submenu pops back one level; pressing Esc at level 0 raises BackToMenu.
    """
    stack: list[dict[str, Any]] = [menu_def]

    while stack:
        current = stack[-1]
        title = str(current.get("title", "Menu"))
        items = list(current.get("items", []))
        options = [_format_item_label(item) for item in items]

        try:
            idx = choose(title, options, searchable=False)
        except BackToMenu:
            stack.pop()
            if not stack:
                raise
            continue

        selected = items[idx]
        if "submenu" in selected:
            stack.append(selected["submenu"])
            continue

        try:
            args = _resolve_prompts_and_args(selected)
            confirm_msg = selected.get("confirm_before_run")
            if confirm_msg:
                if not confirm(str(confirm_msg), default=False):
                    continue
        except BackToMenu:
            continue

        return args

    raise BackToMenu()
