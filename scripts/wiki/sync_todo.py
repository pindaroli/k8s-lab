#!/usr/bin/env python3
"""
Sincronizza e valida todo.md rispetto a wiki/plans/ e wiki/incidents/ (SSoT).
=============================================================================
sync_todo.py — Single Source of Truth enforcement per piani e incidenti.

Regole:
  - wiki/plans/*.md    : status valido in {active, draft, archived}
  - wiki/incidents/*.md: status valido in {active, archived}
  - Rigenera deterministicamente le sezioni delimitate da:
      <!-- BEGIN:AUTO-INCIDENTS --> ... <!-- END:AUTO-INCIDENTS -->
      <!-- BEGIN:AUTO-PLANS -->     ... <!-- END:AUTO-PLANS -->
  - Preserva intatta la sezione manuale (Task Standalone / Backlog Rapido).
  - Blocca (exit 1) se:
      1. Un piano o incidente ha frontmatter/status mancante o fuori schema.
      2. La sezione manuale di todo.md contiene un wikilink [[slug]] che punta
         a un piano o incidente con status: archived.
      3. I marker AUTO-INCIDENTS / AUTO-PLANS mancano o sono malformati.

Modalità d'uso:
  python3 scripts/wiki/sync_todo.py               # Auto-fix todo.md (exit 0 se valido)
  python3 scripts/wiki/sync_todo.py --check       # Solo verifica read-only (exit 1 se drift)
  python3 scripts/wiki/sync_todo.py --pre-commit  # Auto-fix + exit 1 se todo.md è stato modificato
"""

from __future__ import annotations

import argparse
import re
import sys
from dataclasses import dataclass
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent
WIKI_DIR = PROJECT_ROOT / "wiki"
PLANS_DIR = WIKI_DIR / "plans"
INCIDENTS_DIR = WIKI_DIR / "incidents"
TODO_FILE = PROJECT_ROOT / "todo.md"

VALID_PLAN_STATUSES = {"active", "draft", "archived"}
VALID_INCIDENT_STATUSES = {"active", "archived"}

INCIDENTS_BEGIN = "<!-- BEGIN:AUTO-INCIDENTS -->"
INCIDENTS_END = "<!-- END:AUTO-INCIDENTS -->"
PLANS_BEGIN = "<!-- BEGIN:AUTO-PLANS -->"
PLANS_END = "<!-- END:AUTO-PLANS -->"

FRONTMATTER_RE = re.compile(r"^---\s*\n(.*?)\n---\s*(?:\n|$)", re.DOTALL)
WIKILINK_RE = re.compile(r"\[\[([^\]|]+)(?:\|[^\]]+)?\]\]")
CHECKBOX_DONE_RE = re.compile(r"^\s*-\s+\[[xX]\]\s+", re.MULTILINE)
CHECKBOX_OPEN_RE = re.compile(r"^\s*-\s+\[\s\]\s+", re.MULTILINE)


@dataclass
class WikiItem:
    slug: str
    path: Path
    kind: str  # "plan" | "incident"
    title: str
    status: str
    date: str
    severity: str = ""
    certified_for_ai: str = ""
    tasks_done: int = 0
    tasks_total: int = 0


def parse_frontmatter(raw: str) -> tuple[dict[str, str], str]:
    """Estrae i campi scalari di primo livello dal frontmatter YAML senza dipendenze esterne."""
    m = FRONTMATTER_RE.match(raw)
    if not m:
        return {}, raw
    fm_text = m.group(1)
    body = raw[m.end():]
    meta: dict[str, str] = {}
    for line in fm_text.splitlines():
        # Ignora righe vuote, commenti e righe indentate (liste/oggetti)
        if not line.strip() or line.lstrip().startswith("#") or line[0].isspace():
            continue
        if ":" not in line:
            continue
        key, val = line.split(":", 1)
        key = key.strip().lower()
        val = val.strip()
        # Rimuovi eventuale commento inline non quotato (es. `active  # in vigore`)
        if val and val[0] in ('"', "'"):
            quote = val[0]
            end_q = val.find(quote, 1)
            val = val[1:end_q] if end_q != -1 else val.strip(quote)
        else:
            if " #" in val:
                val = val.split(" #", 1)[0].strip()
        meta[key] = val
    return meta, body


def scan_collection(
    directory: Path,
    kind: str,
    valid_statuses: set[str],
) -> tuple[list[WikiItem], list[str], list[str]]:
    """Scansiona wiki/plans o wiki/incidents restituendo (items, errors, warnings)."""
    items: list[WikiItem] = []
    errors: list[str] = []
    warnings: list[str] = []

    if not directory.is_dir():
        return items, errors, warnings

    for path in sorted(directory.glob("*.md")):
        if path.name.startswith("."):
            continue
        raw = path.read_text(encoding="utf-8", errors="replace")
        meta, body = parse_frontmatter(raw)
        rel = path.relative_to(PROJECT_ROOT)

        if not meta:
            errors.append(f"{rel}: frontmatter YAML mancante.")
            continue

        status = meta.get("status", "").strip().lower()
        if status not in valid_statuses:
            allowed = ", ".join(sorted(valid_statuses))
            errors.append(
                f"{rel}: status '{meta.get('status', '')}' non valido (ammessi: {allowed})."
            )
            continue

        cert = meta.get("certified_for_ai", "").strip().lower()
        if status == "archived" and cert == "true":
            warnings.append(
                f"{rel}: status è 'archived' ma certified_for_ai è 'true' (consigliato: false)."
            )

        title = meta.get("title", "").strip() or path.stem
        # Pulisci prefisso ridondante "Piano: " per leggibilità compatta
        clean_title = re.sub(r"^Piano:\s*", "", title, flags=re.IGNORECASE)
        date = (
            meta.get("date")
            or meta.get("last_updated")
            or meta.get("created_at")
            or ""
        ).strip()
        severity = meta.get("severity", "").strip().upper()

        done = len(CHECKBOX_DONE_RE.findall(body))
        open_cnt = len(CHECKBOX_OPEN_RE.findall(body))

        items.append(
            WikiItem(
                slug=path.stem,
                path=path,
                kind=kind,
                title=clean_title,
                status=status,
                date=date,
                severity=severity,
                certified_for_ai=cert,
                tasks_done=done,
                tasks_total=done + open_cnt,
            )
        )

    return items, errors, warnings


def render_incidents(incidents: list[WikiItem]) -> str:
    active = [i for i in incidents if i.status == "active"]
    if not active:
        return "_Nessun incidente attivo._"

    sev_rank = {"P1": 1, "P2": 2, "P3": 3, "P4": 4}
    active.sort(key=lambda i: (sev_rank.get(i.severity, 9), i.date or "", i.slug))

    lines: list[str] = []
    for inc in active:
        sev = f"**[{inc.severity}]** " if inc.severity else ""
        date_str = f" *({inc.date})*" if inc.date else ""
        lines.append(f"- 🔴 {sev}{inc.title} [[{inc.slug}]]{date_str}")
    return "\n".join(lines)


def render_plans(plans: list[WikiItem]) -> str:
    open_plans = [p for p in plans if p.status in ("active", "draft")]
    if not open_plans:
        return "_Nessun piano aperto._"

    status_rank = {"active": 0, "draft": 1}
    # Ordine: active prima di draft; poi data decrescente; poi slug alfabetico
    open_plans.sort(key=lambda p: (status_rank.get(p.status, 9), p.slug))
    open_plans.sort(key=lambda p: p.date or "", reverse=True)
    open_plans.sort(key=lambda p: status_rank.get(p.status, 9))

    lines: list[str] = []
    for plan in open_plans:
        badge = "🟢 **[ACTIVE]**" if plan.status == "active" else "📝 **[DRAFT]**"
        date_str = f" *({plan.date})*" if plan.date else ""
        progress = (
            f" — `[{plan.tasks_done}/{plan.tasks_total}]`"
            if plan.tasks_total > 0
            else ""
        )
        lines.append(f"- {badge} {plan.title} [[{plan.slug}]]{date_str}{progress}")
    return "\n".join(lines)


def replace_block(content: str, begin_marker: str, end_marker: str, new_body: str) -> tuple[str, bool]:
    pattern = re.compile(
        rf"({re.escape(begin_marker)}\n)(.*?)(\n{re.escape(end_marker)})",
        re.DOTALL,
    )
    if not pattern.search(content):
        return content, False
    replacement = f"\\1{new_body}\\3"
    updated = pattern.sub(lambda m: f"{m.group(1)}{new_body}{m.group(3)}", content, count=1)
    return updated, True


def extract_manual_content(content: str) -> str:
    """Rimuove i blocchi auto-generati per ispezionare solo il contenuto manuale."""
    manual = content
    for begin_m, end_m in ((INCIDENTS_BEGIN, INCIDENTS_END), (PLANS_BEGIN, PLANS_END)):
        manual = re.sub(
            rf"{re.escape(begin_m)}.*?{re.escape(end_m)}",
            "",
            manual,
            flags=re.DOTALL,
        )
    return manual


def validate_manual_section(
    manual_text: str,
    plans: list[WikiItem],
    incidents: list[WikiItem],
) -> list[str]:
    """Segnala come errore qualsiasi wikilink nella sezione manuale che punta a un piano/incidente archived."""
    archived_map: dict[str, WikiItem] = {}
    for item in (*plans, *incidents):
        if item.status == "archived":
            archived_map[item.slug.lower()] = item

    errors: list[str] = []
    seen: set[str] = set()
    for line_no, line in enumerate(manual_text.splitlines(), start=1):
        for match in WIKILINK_RE.finditer(line):
            target = match.group(1).strip()
            key = target.lower()
            if key in archived_map and key not in seen:
                seen.add(key)
                item = archived_map[key]
                rel = item.path.relative_to(PROJECT_ROOT)
                errors.append(
                    f"todo.md (sezione manuale): trovato riferimento [[{target}]] "
                    f"al {item.kind} archiviato '{rel}'. Rimuovilo da todo.md."
                )
    return errors


def sync_todo(check_only: bool = False, pre_commit: bool = False, quiet: bool = False) -> int:
    plans, plan_errors, plan_warnings = scan_collection(
        PLANS_DIR, "plan", VALID_PLAN_STATUSES
    )
    incidents, inc_errors, inc_warnings = scan_collection(
        INCIDENTS_DIR, "incident", VALID_INCIDENT_STATUSES
    )

    errors = [*plan_errors, *inc_errors]
    warnings = [*plan_warnings, *inc_warnings]

    if not TODO_FILE.exists():
        errors.append("todo.md non trovato nella root del repository.")
    else:
        original = TODO_FILE.read_text(encoding="utf-8")
        manual_text = extract_manual_content(original)
        errors.extend(validate_manual_section(manual_text, plans, incidents))

        inc_block = render_incidents(incidents)
        plan_block = render_plans(plans)

        updated, ok_inc = replace_block(original, INCIDENTS_BEGIN, INCIDENTS_END, inc_block)
        if not ok_inc:
            errors.append(
                f"todo.md: marker '{INCIDENTS_BEGIN}' / '{INCIDENTS_END}' mancanti."
            )

        updated, ok_plans = replace_block(updated, PLANS_BEGIN, PLANS_END, plan_block)
        if not ok_plans:
            errors.append(
                f"todo.md: marker '{PLANS_BEGIN}' / '{PLANS_END}' mancanti."
            )

    if warnings and not quiet:
        for w in warnings:
            print(f"⚠️  [sync_todo] {w}", file=sys.stderr)

    if errors:
        for e in errors:
            print(f"❌ [sync_todo] {e}", file=sys.stderr)
        return 1

    changed = updated != original
    if not changed:
        if not quiet:
            open_p = sum(1 for p in plans if p.status in ("active", "draft"))
            open_i = sum(1 for i in incidents if i.status == "active")
            print(
                f"✅ [sync_todo] todo.md allineato ({open_i} incidenti attivi, {open_p} piani aperti)."
            )
        return 0

    if check_only:
        print(
            "❌ [sync_todo] todo.md non è allineato con wiki/plans/ o wiki/incidents/.\n"
            "   Esegui: python3 scripts/wiki/sync_todo.py",
            file=sys.stderr,
        )
        return 1

    TODO_FILE.write_text(updated, encoding="utf-8")
    open_p = sum(1 for p in plans if p.status in ("active", "draft"))
    open_i = sum(1 for i in incidents if i.status == "active")

    if pre_commit:
        print(
            f"🔄 [sync_todo] todo.md riallineato automaticamente ({open_i} incidenti attivi, {open_p} piani aperti).\n"
            "   Controlla con 'git diff todo.md', poi esegui 'git add todo.md' e ripeti il commit.",
            file=sys.stderr,
        )
        return 1

    if not quiet:
        print(
            f"🔄 [sync_todo] todo.md aggiornato ({open_i} incidenti attivi, {open_p} piani aperti)."
        )
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Sincronizza e valida todo.md con wiki/plans/ e wiki/incidents/."
    )
    parser.add_argument(
        "--check",
        action="store_true",
        help="Modalità solo lettura: fallisce (exit 1) se todo.md è disallineato.",
    )
    parser.add_argument(
        "--pre-commit",
        action="store_true",
        help="Modalità pre-commit auto-fix: aggiorna todo.md e restituisce exit 1 se modificato.",
    )
    parser.add_argument(
        "--quiet",
        action="store_true",
        help="Riduce l'output informativo in caso di successo.",
    )
    args = parser.parse_args()
    return sync_todo(check_only=args.check, pre_commit=args.pre_commit, quiet=args.quiet)


if __name__ == "__main__":
    sys.exit(main())
