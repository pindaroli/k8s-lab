#!/usr/bin/env python3
"""
Sincronizza e valida l'indice federato wiki/_meta/federated_index.md da federation.json.
========================================================================================
sync_federation.py — 100% Python stdlib-only (zero PyYAML, zero dipendenze terze).

Contratto di uscita:
  - exit 0: indice allineato (eventuali drift solo su stderr senza --strict)
  - exit 1: drift rilevato con --strict (version_check exact/git_ref o sezioni sibling)
  - exit 2: errore strutturale / bloccante (manifest invalido, file Hub mancanti,
            dynamic su exact, marker malformati o parte Hub disallineata in --check)

Modalità d'uso:
  python3 scripts/wiki/sync_federation.py                  # Rigenera federated_index.md
  python3 scripts/wiki/sync_federation.py --check          # Solo lettura (Hub strict, drift stderr)
  python3 scripts/wiki/sync_federation.py --check --strict # Promuove anche i drift a exit 1
"""

from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
import tomllib
from dataclasses import dataclass
from pathlib import Path
from typing import Any

PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent
DEFAULT_MANIFEST = PROJECT_ROOT / "federation.json"

VALID_VERSION_CHECKS = {"exact", "git_ref", "info"}
ALLOWED_ROOT_DOCS = ("README.md", "GEMINI.md", "AGENTS.md", "CLAUDE.md")
BEGIN_RE = re.compile(r"^<!-- BEGIN project:([A-Za-z0-9_.-]+) -->$")
END_RE = re.compile(r"^<!-- END project:([A-Za-z0-9_.-]+) -->$")
SHA_RE = re.compile(r"^[0-9a-fA-F]{7,40}$")
VAR_DEFAULT_RE = re.compile(r"\$\{[^:}]+:?-(.*?)\}")
ABS_LINK_FORBIDDEN = "/Users/olindo"


class StructuralError(Exception):
    """Errore strutturale / bloccante (exit code 2)."""


@dataclass(frozen=True)
class HubConfig:
    id: str
    name: str
    wiki: str
    meta_index: str
    compose_manifest: str


@dataclass(frozen=True)
class ProjectConfig:
    id: str
    name: str
    path: str
    type: str
    upstream_fork: bool
    local_only: bool
    runtime: str
    compose_service: str | None
    wiki_home: str | None
    repo: str | None
    version_source: str | None
    version_check: str


@dataclass(frozen=True)
class Manifest:
    schema_version: int
    hub: HubConfig
    projects: list[ProjectConfig]


# ---------------------------------------------------------------------------
# Parser stdlib puri (testabili in isolamento)
# ---------------------------------------------------------------------------
def _strip_unquoted_comment(value: str) -> str:
    """Rimuove eventuale commento inline '#' non quotato e quote esterne."""
    val = value.strip()
    if not val:
        return ""
    if val[0] in ('"', "'"):
        quote = val[0]
        end = val.find(quote, 1)
        if end != -1:
            return val[1:end].strip()
        return val.strip(quote).strip()
    if "#" in val:
        # In YAML un commento inline è preceduto da whitespace o a inizio riga
        val = re.split(r"(?:^|\s)#", val, maxsplit=1)[0].strip()
    return val


def parse_chart_version(text: str) -> str | None:
    """Estrae solo `^version:` a colonna 0 da Chart.yaml (ignora appVersion e dependencies)."""
    match = re.search(r"^version:\s*(.+?)\s*$", text, re.MULTILINE)
    if not match:
        return None
    val = _strip_unquoted_comment(match.group(1))
    return val or None


def parse_pyproject_version(text: str, *, require_static: bool = False) -> str | None:
    """Estrae project.version da pyproject.toml via tomllib."""
    try:
        data = tomllib.loads(text)
    except tomllib.TOMLDecodeError as exc:
        raise StructuralError(f"pyproject.toml non valido: {exc}") from exc

    project = data.get("project")
    if not isinstance(project, dict):
        if require_static:
            raise StructuralError("pyproject.toml privo della sezione [project].")
        return None

    dynamic = project.get("dynamic")
    if isinstance(dynamic, list) and "version" in dynamic:
        if require_static:
            raise StructuralError(
                "pyproject.toml dichiara dynamic = ['version'] con version_check='exact'."
            )
        return None

    ver = project.get("version")
    if not isinstance(ver, str) or not ver.strip():
        if require_static:
            raise StructuralError(
                "pyproject.toml privo di project.version statica con version_check='exact'."
            )
        return None
    return ver.strip()


def parse_cargo_version(text: str, *, require_static: bool = False) -> str | None:
    """Estrae package.version da Cargo.toml via tomllib."""
    try:
        data = tomllib.loads(text)
    except tomllib.TOMLDecodeError as exc:
        raise StructuralError(f"Cargo.toml non valido: {exc}") from exc

    package = data.get("package")
    ver = package.get("version") if isinstance(package, dict) else None
    if not isinstance(ver, str) or not ver.strip():
        if require_static:
            raise StructuralError(
                "Cargo.toml privo di package.version statica con version_check='exact'."
            )
        return None
    return ver.strip()


def parse_compose_service_image(compose_text: str, service_name: str) -> str | None:
    """Estrae `image:` solo all'interno del blocco `  <service_name>:` sotto `services:`."""
    lines = compose_text.splitlines()
    in_services = False
    in_target = False
    svc_indent = -1
    svc_header_re = re.compile(rf"^(\s+){re.escape(service_name)}:\s*(?:#.*)?$")
    top_level_re = re.compile(r"^[A-Za-z0-9_.-]+:\s*(?:#.*)?$")

    for line in lines:
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue

        if not in_services:
            if re.match(r"^services:\s*(?:#.*)?$", line):
                in_services = True
            continue

        # Uscita dal blocco top-level services:
        if top_level_re.match(line):
            break

        indent = len(line) - len(line.lstrip(" "))
        if not in_target:
            m = svc_header_re.match(line)
            if m and indent == 2:
                in_target = True
                svc_indent = indent
            continue

        # Fine del blocco servizio corrente
        if indent <= svc_indent:
            break

        img_match = re.match(r"^\s+image:\s*(.+?)\s*$", line)
        if img_match:
            val = _strip_unquoted_comment(img_match.group(1))
            return val or None

    return None


def extract_image_tag(image: str) -> str | None:
    """Espande `${VAR:-default}`, rimuove `@sha256:...` e restituisce il tag dopo `:`."""
    expanded = VAR_DEFAULT_RE.sub(lambda m: m.group(1), image.strip())
    without_digest = expanded.split("@", 1)[0]
    name_part = without_digest.rsplit("/", 1)[-1]
    if ":" not in name_part:
        return None
    tag = name_part.rsplit(":", 1)[1].strip()
    return tag or None


def parse_upstream_ref(path: Path) -> str:
    """Legge UPSTREAM_REF con .strip() e valida formato SHA git."""
    if not path.is_file():
        raise StructuralError(f"File UPSTREAM_REF mancante: {path}")
    ref = path.read_text(encoding="utf-8", errors="replace").strip()
    if not SHA_RE.fullmatch(ref):
        raise StructuralError(
            f"UPSTREAM_REF non valido in {path}: atteso SHA git esadecimale (7-40 char), trovato '{ref}'."
        )
    return ref


def read_git_head(repo_dir: Path) -> str | None:
    """Legge `git rev-parse HEAD` (con .strip()) se la directory è un repo git valido."""
    proc = subprocess.run(
        ["git", "-C", str(repo_dir), "rev-parse", "HEAD"],
        capture_output=True,
        text=True,
        check=False,
    )
    if proc.returncode != 0:
        return None
    head = proc.stdout.strip()
    return head or None


def read_source_version(
    project: ProjectConfig,
    sibling_dir: Path,
) -> str | None:
    """Legge la versione sorgente del sibling secondo il tipo di file."""
    if not project.version_source:
        if project.version_check == "exact":
            raise StructuralError(
                f"Progetto '{project.id}': version_check='exact' richiede version_source."
            )
        return None

    require_static = project.version_check == "exact"
    src_path = sibling_dir / project.version_source
    if not src_path.is_file():
        if require_static:
            raise StructuralError(
                f"Progetto '{project.id}': version_source mancante ({project.version_source})."
            )
        return None

    text = src_path.read_text(encoding="utf-8", errors="replace")
    name = src_path.name
    if name == "pyproject.toml":
        return parse_pyproject_version(text, require_static=require_static)
    if name == "Cargo.toml":
        return parse_cargo_version(text, require_static=require_static)
    if name in ("Chart.yaml", "Chart.yml"):
        ver = parse_chart_version(text)
        if not ver and require_static:
            raise StructuralError(
                f"Progetto '{project.id}': impossibile estrarre '^version:' da {project.version_source}."
            )
        return ver

    # Fallback generico non supportato per exact
    if require_static:
        raise StructuralError(
            f"Progetto '{project.id}': tipo version_source non supportato per 'exact' ({name})."
        )
    return None


# ---------------------------------------------------------------------------
# Caricamento e validazione federation.json
# ---------------------------------------------------------------------------
def _require_non_empty_str(obj: dict[str, Any], key: str, ctx: str) -> str:
    val = obj.get(key)
    if not isinstance(val, str) or not val.strip():
        raise StructuralError(f"{ctx}: campo obbligatorio '{key}' mancante o non valido.")
    return val.strip()


def _require_rel_path(val: str, ctx: str) -> str:
    if val.startswith("/") or Path(val).is_absolute():
        raise StructuralError(f"{ctx}: percorso assoluto non ammesso ('{val}').")
    return val


def load_manifest(manifest_path: Path) -> Manifest:
    if not manifest_path.is_file():
        raise StructuralError(f"Manifest non trovato: {manifest_path}")
    try:
        raw = json.loads(manifest_path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise StructuralError(f"federation.json non valido: {exc}") from exc

    if not isinstance(raw, dict):
        raise StructuralError("federation.json deve essere un oggetto JSON.")

    schema_version = raw.get("schema_version")
    if schema_version != 1:
        raise StructuralError(
            f"schema_version non supportata: {schema_version!r} (atteso 1)."
        )

    hub_raw = raw.get("hub")
    if not isinstance(hub_raw, dict):
        raise StructuralError("federation.json: sezione 'hub' mancante o non valida.")

    hub = HubConfig(
        id=_require_non_empty_str(hub_raw, "id", "hub"),
        name=_require_non_empty_str(hub_raw, "name", "hub"),
        wiki=_require_rel_path(_require_non_empty_str(hub_raw, "wiki", "hub"), "hub.wiki"),
        meta_index=_require_rel_path(
            _require_non_empty_str(hub_raw, "meta_index", "hub"), "hub.meta_index"
        ),
        compose_manifest=_require_rel_path(
            _require_non_empty_str(hub_raw, "compose_manifest", "hub"),
            "hub.compose_manifest",
        ),
    )

    projects_raw = raw.get("projects")
    if not isinstance(projects_raw, list) or not projects_raw:
        raise StructuralError(
            "federation.json: sezione 'projects' mancante o vuota."
        )

    seen_ids: set[str] = set()
    projects: list[ProjectConfig] = []
    for idx, entry in enumerate(projects_raw):
        ctx = f"projects[{idx}]"
        if not isinstance(entry, dict):
            raise StructuralError(f"{ctx}: deve essere un oggetto JSON.")
        pid = _require_non_empty_str(entry, "id", ctx)
        if pid in seen_ids:
            raise StructuralError(f"{ctx}: id progetto duplicato '{pid}'.")
        seen_ids.add(pid)

        rel_path = _require_rel_path(_require_non_empty_str(entry, "path", ctx), f"{ctx}.path")
        vcheck = _require_non_empty_str(entry, "version_check", ctx)
        if vcheck not in VALID_VERSION_CHECKS:
            allowed = ", ".join(sorted(VALID_VERSION_CHECKS))
            raise StructuralError(
                f"{ctx}.version_check '{vcheck}' non valido (ammessi: {allowed})."
            )

        compose_service = entry.get("compose_service")
        if compose_service is not None and (
            not isinstance(compose_service, str) or not compose_service.strip()
        ):
            raise StructuralError(f"{ctx}.compose_service non valido.")

        wiki_home = entry.get("wiki_home")
        if wiki_home is not None:
            if not isinstance(wiki_home, str) or not wiki_home.strip():
                raise StructuralError(f"{ctx}.wiki_home non valido.")
            _require_rel_path(wiki_home.strip(), f"{ctx}.wiki_home")

        version_source = entry.get("version_source")
        if version_source is not None:
            if not isinstance(version_source, str) or not version_source.strip():
                raise StructuralError(f"{ctx}.version_source non valido.")
            _require_rel_path(version_source.strip(), f"{ctx}.version_source")

        repo = entry.get("repo")
        if repo is not None and (not isinstance(repo, str) or not repo.strip()):
            raise StructuralError(f"{ctx}.repo non valido.")

        for bool_field in ("upstream_fork", "local_only"):
            if not isinstance(entry.get(bool_field, False), bool):
                raise StructuralError(f"{ctx}.{bool_field} deve essere booleano.")

        projects.append(
            ProjectConfig(
                id=pid,
                name=_require_non_empty_str(entry, "name", ctx),
                path=rel_path,
                type=_require_non_empty_str(entry, "type", ctx),
                upstream_fork=bool(entry.get("upstream_fork", False)),
                local_only=bool(entry.get("local_only", False)),
                runtime=_require_non_empty_str(entry, "runtime", ctx),
                compose_service=compose_service.strip() if compose_service else None,
                wiki_home=wiki_home.strip() if wiki_home else None,
                repo=repo.strip() if repo else None,
                version_source=version_source.strip() if version_source else None,
                version_check=vcheck,
            )
        )

    return Manifest(schema_version=schema_version, hub=hub, projects=projects)


# ---------------------------------------------------------------------------
# Link relativi POSIX e discovery documentazione sibling
# ---------------------------------------------------------------------------
def rel_posix(target: Path, base_dir: Path) -> str:
    """Calcola link relativo POSIX senza mai emettere path assoluti."""
    rel = Path(os.path.relpath(target.resolve(), base_dir.resolve())).as_posix()
    if rel.startswith("/") or ABS_LINK_FORBIDDEN in rel:
        raise StructuralError(f"Generato link non portabile: '{rel}'.")
    return rel


def _is_hidden_rel(path: Path, root: Path) -> bool:
    return any(part.startswith(".") for part in path.relative_to(root).parts)


def discover_docs(project: ProjectConfig, sibling_dir: Path) -> list[tuple[str, Path]]:
    """Scopre i file Markdown rilevanti nel sibling, deduplicati per target risolto."""
    docs: list[tuple[str, Path]] = []
    seen_real: set[Path] = set()

    def add_doc(candidate: Path) -> None:
        if not candidate.is_file():
            return
        real = candidate.resolve()
        if real in seen_real:
            return
        seen_real.add(real)
        label = candidate.relative_to(sibling_dir).as_posix()
        docs.append((label, candidate))

    wiki_dir = sibling_dir / "wiki"
    docs_dir = sibling_dir / "docs"

    if wiki_dir.is_dir():
        if project.wiki_home:
            add_doc(sibling_dir / project.wiki_home)
        for md in sorted(wiki_dir.rglob("*.md"), key=lambda p: p.relative_to(sibling_dir).as_posix()):
            if _is_hidden_rel(md, sibling_dir):
                continue
            if "_meta" in md.relative_to(wiki_dir).parts:
                continue
            add_doc(md)
        if docs_dir.is_dir():
            for md in sorted(docs_dir.rglob("*.md"), key=lambda p: p.relative_to(sibling_dir).as_posix()):
                if _is_hidden_rel(md, sibling_dir):
                    continue
                add_doc(md)
        for root_name in ALLOWED_ROOT_DOCS:
            candidate = sibling_dir / root_name
            if root_name == "README.md" and candidate.is_file() and candidate.stat().st_size == 0:
                continue
            add_doc(candidate)
    else:
        for root_name in ALLOWED_ROOT_DOCS:
            candidate = sibling_dir / root_name
            if root_name == "README.md" and candidate.is_file() and candidate.stat().st_size == 0:
                continue
            add_doc(candidate)
        if docs_dir.is_dir():
            for md in sorted(docs_dir.rglob("*.md"), key=lambda p: p.relative_to(sibling_dir).as_posix()):
                if _is_hidden_rel(md, sibling_dir):
                    continue
                add_doc(md)

    return docs


# ---------------------------------------------------------------------------
# Parsing e preservazione marker in federated_index.md
# ---------------------------------------------------------------------------
def parse_existing_index(text: str) -> tuple[str, list[tuple[str, str]], str]:
    """
    Parsing rigoroso dei marker BEGIN/END project:<id>.
    Ritorna (prefix, [(project_id, body), ...], suffix).
    """
    lines = text.splitlines()
    prefix_lines: list[str] = []
    blocks: list[tuple[str, str]] = []
    suffix_lines: list[str] = []
    seen_ids: set[str] = set()

    current_id: str | None = None
    current_body: list[str] = []
    finished_blocks = False

    for line_no, line in enumerate(lines, start=1):
        bm = BEGIN_RE.match(line.strip())
        em = END_RE.match(line.strip())

        if bm:
            pid = bm.group(1)
            if current_id is not None:
                raise StructuralError(
                    f"federated_index.md:{line_no}: marker BEGIN annidato per '{pid}'."
                )
            if finished_blocks:
                raise StructuralError(
                    f"federated_index.md:{line_no}: trovato marker BEGIN dopo il blocco finale."
                )
            if pid in seen_ids:
                raise StructuralError(
                    f"federated_index.md:{line_no}: marker BEGIN duplicato per '{pid}'."
                )
            # Eventuali righe vuote o testo dopo l'ultimo END appartengono al separatore inter-blocco
            current_id = pid
            current_body = []
            continue

        if em:
            pid = em.group(1)
            if current_id is None:
                raise StructuralError(
                    f"federated_index.md:{line_no}: marker END senza BEGIN corrispondente ('{pid}')."
                )
            if pid != current_id:
                raise StructuralError(
                    f"federated_index.md:{line_no}: marker END '{pid}' non corrisponde a BEGIN '{current_id}'."
                )
            blocks.append((current_id, "\n".join(current_body).strip("\n")))
            seen_ids.add(current_id)
            current_id = None
            current_body = []
            continue

        if current_id is not None:
            current_body.append(line)
        elif not blocks:
            prefix_lines.append(line)
        else:
            if line.strip():
                suffix_lines.append(line)
                finished_blocks = True
            elif finished_blocks:
                suffix_lines.append(line)

    if current_id is not None:
        raise StructuralError(
            f"federated_index.md: marker BEGIN non chiuso per '{current_id}'."
        )

    prefix = "\n".join(prefix_lines).rstrip()
    suffix = "\n".join(suffix_lines).strip()
    return prefix, blocks, suffix


def split_block_hub_and_sibling(body: str) -> tuple[str, str]:
    """Separa le righe Hub-derived dalle righe sibling-derived dentro un blocco progetto."""
    lines = body.splitlines()
    split_idx = len(lines)
    for idx, line in enumerate(lines):
        if line.startswith("- **Versione sorgente**") or line.startswith("- **Documentazione**:"):
            split_idx = idx
            break
    hub_part = "\n".join(lines[:split_idx]).rstrip()
    sibling_part = "\n".join(lines[split_idx:]).strip("\n")
    return hub_part, sibling_part


# ---------------------------------------------------------------------------
# Rendering deterministico (zero dati volatili)
# ---------------------------------------------------------------------------
def _origin_label(project: ProjectConfig) -> str:
    if project.local_only:
        return "Locale (`local_only`)"
    if project.upstream_fork:
        return "Fork upstream"
    return "Repository proprio"


def _render_prefix(
    hub_root: Path,
    manifest: Manifest,
    meta_index_path: Path,
    compose_images: dict[str, str],
    upstream_refs: dict[str, str],
) -> str:
    base_dir = meta_index_path.parent
    manifest_rel = rel_posix(hub_root / "federation.json", base_dir)
    wiki_rel = rel_posix(hub_root / manifest.hub.wiki, base_dir)
    compose_rel = rel_posix(hub_root / manifest.hub.compose_manifest, base_dir)

    lines = [
        f"# Indice Federato — {manifest.hub.name}",
        "",
        "> **Generato automaticamente** da `scripts/wiki/sync_federation.py` (stdlib-only).",
        f"> **Manifest**: [`federation.json`]({manifest_rel}) · **Wiki Hub**: [`{manifest.hub.wiki}`]({wiki_rel}) · **Compose**: [`{manifest.hub.compose_manifest}`]({compose_rel})",
        "",
        "## Panoramica Hub",
        "",
        "| Progetto | Tipo | Runtime | Origine | Immagine / Pin Hub |",
        "| :--- | :--- | :--- | :--- | :--- |",
    ]

    for p in manifest.projects:
        pin = "—"
        if p.compose_service and p.compose_service in compose_images:
            pin = f"`{compose_images[p.compose_service]}`"
            if p.version_check == "git_ref" and p.id in upstream_refs:
                pin += f" (pin `{upstream_refs[p.id][:12]}`)"
        elif p.version_check == "git_ref" and p.id in upstream_refs:
            pin = f"pin `{upstream_refs[p.id][:12]}`"
        lines.append(
            f"| [`{p.id}`](#{p.id}) | `{p.type}` | `{p.runtime}` | {_origin_label(p)} | {pin} |"
        )

    lines.extend(["", "## Progetti Federati"])
    return "\n".join(lines)


def _render_hub_lines(
    hub_root: Path,
    project: ProjectConfig,
    meta_index_path: Path,
    compose_images: dict[str, str],
    upstream_refs: dict[str, str],
) -> str:
    base_dir = meta_index_path.parent
    lines = [
        f"### `{project.id}` — {project.name} {{#{project.id}}}",
        "",
        f"- **Tipo**: `{project.type}` · **Runtime**: `{project.runtime}` · **Origine**: {_origin_label(project)}",
    ]

    if project.local_only or not project.repo:
        lines.append("- **Repository**: Locale (`local_only`)")
    else:
        lines.append(f"- **Repository**: [{project.repo}]({project.repo})")

    if project.compose_service:
        image = compose_images[project.compose_service]
        lines.append(
            f"- **Compose (`{project.compose_service}`)**: `{image}` (`version_check: {project.version_check}`)"
        )

    if project.version_check == "git_ref" and project.version_source:
        ref = upstream_refs[project.id]
        ref_rel = rel_posix(hub_root / project.version_source, base_dir)
        lines.append(
            f"- **Pin Hub**: [`{project.version_source}`]({ref_rel}) (`{ref[:12]}`)"
        )

    return "\n".join(lines)


def _render_sibling_lines(
    project: ProjectConfig,
    sibling_dir: Path,
    meta_index_path: Path,
    source_version: str | None,
) -> str:
    base_dir = meta_index_path.parent
    lines: list[str] = []

    if project.version_check != "git_ref" and project.version_source and source_version:
        lines.append(f"- **Versione sorgente** (`{project.version_source}`): `{source_version}`")

    docs = discover_docs(project, sibling_dir)
    if docs:
        lines.append("- **Documentazione**:")
        for label, doc_path in docs:
            link = rel_posix(doc_path, base_dir)
            lines.append(f"  - [`{label}`]({link})")

    return "\n".join(lines)


def _assemble_document(prefix: str, blocks: list[tuple[str, str]], suffix: str) -> str:
    parts = [prefix]
    for pid, body in blocks:
        parts.append("")
        parts.append(f"<!-- BEGIN project:{pid} -->")
        parts.append(body)
        parts.append(f"<!-- END project:{pid} -->")
    if suffix:
        parts.append("")
        parts.append(suffix)
    raw = "\n".join(parts)
    clean_lines = [line.rstrip() for line in raw.splitlines()]
    return "\n".join(clean_lines).rstrip("\n") + "\n"


# ---------------------------------------------------------------------------
# Engine principale
# ---------------------------------------------------------------------------
def run_sync(
    manifest_path: Path,
    *,
    check_only: bool = False,
    strict: bool = False,
    quiet: bool = False,
) -> int:
    hub_root = manifest_path.resolve().parent
    manifest = load_manifest(manifest_path.resolve())

    hub_wiki_path = hub_root / manifest.hub.wiki
    hub_compose_path = hub_root / manifest.hub.compose_manifest
    meta_index_path = hub_root / manifest.hub.meta_index

    if not hub_wiki_path.is_file():
        raise StructuralError(f"File Hub wiki mancante: {hub_wiki_path}")
    if not hub_compose_path.is_file():
        raise StructuralError(f"File Hub compose mancante: {hub_compose_path}")

    compose_text = hub_compose_path.read_text(encoding="utf-8", errors="replace")

    compose_images: dict[str, str] = {}
    upstream_refs: dict[str, str] = {}
    drift_warnings: list[str] = []

    # 1. Validazione dati Hub-derived per tutti i progetti
    for p in manifest.projects:
        if p.compose_service:
            image = parse_compose_service_image(compose_text, p.compose_service)
            if not image:
                raise StructuralError(
                    f"Progetto '{p.id}': servizio compose '{p.compose_service}' non trovato o privo di 'image:' in {manifest.hub.compose_manifest}."
                )
            compose_images[p.compose_service] = image
            if p.version_check == "exact" and not extract_image_tag(image):
                raise StructuralError(
                    f"Progetto '{p.id}': immagine '{image}' priva di tag estraibile con version_check='exact'."
                )

        if p.version_check == "git_ref":
            if not p.version_source:
                raise StructuralError(
                    f"Progetto '{p.id}': version_check='git_ref' richiede version_source (es. UPSTREAM_REF)."
                )
            upstream_refs[p.id] = parse_upstream_ref(hub_root / p.version_source)

    # 2. Caricamento indice esistente (se presente)
    existing_prefix = ""
    existing_blocks_list: list[tuple[str, str]] = []
    existing_blocks_map: dict[str, str] = {}
    existing_suffix = ""
    existing_text: str | None = None

    if meta_index_path.is_file():
        existing_text = meta_index_path.read_text(encoding="utf-8", errors="replace")
        existing_prefix, existing_blocks_list, existing_suffix = parse_existing_index(existing_text)
        existing_blocks_map = dict(existing_blocks_list)

    # 3. Costruzione sezione Hub & blocchi progetti
    expected_prefix = _render_prefix(
        hub_root, manifest, meta_index_path, compose_images, upstream_refs
    )
    expected_suffix = ""

    new_blocks: list[tuple[str, str]] = []
    hub_errors: list[str] = []

    if check_only:
        if existing_text is None:
            raise StructuralError(
                f"Indice federato mancante: {meta_index_path}. Esegui: python3 scripts/wiki/sync_federation.py"
            )
        if existing_prefix != expected_prefix:
            hub_errors.append(
                "Intestazione / tabella Panoramica Hub non allineata a federation.json o compose."
            )
        expected_ids = [p.id for p in manifest.projects]
        existing_ids = [pid for pid, _ in existing_blocks_list]
        if existing_ids != expected_ids:
            hub_errors.append(
                f"Lista progetti in federated_index.md ({existing_ids}) diversa da federation.json ({expected_ids})."
            )
        if existing_suffix != expected_suffix:
            hub_errors.append("Contenuto inatteso dopo l'ultimo marker END in federated_index.md.")

    for p in manifest.projects:
        sibling_dir = (hub_root / p.path).resolve()
        sibling_present = sibling_dir.is_dir()

        hub_part = _render_hub_lines(
            hub_root, p, meta_index_path, compose_images, upstream_refs
        )

        old_hub_part = ""
        old_sibling_part = ""
        if p.id in existing_blocks_map:
            old_hub_part, old_sibling_part = split_block_hub_and_sibling(existing_blocks_map[p.id])

        if check_only and p.id in existing_blocks_map and old_hub_part != hub_part:
            hub_errors.append(
                f"Sezione Hub del progetto '{p.id}' non allineata a federation.json/compose/UPSTREAM_REF."
            )

        if sibling_present:
            source_version = (
                read_source_version(p, sibling_dir)
                if p.version_check != "git_ref"
                else None
            )

            # Controllo drift exact
            if p.version_check == "exact":
                if not p.compose_service:
                    raise StructuralError(
                        f"Progetto '{p.id}': version_check='exact' richiede compose_service."
                    )
                compose_tag = extract_image_tag(compose_images[p.compose_service])
                if not compose_tag:
                    raise StructuralError(
                        f"Progetto '{p.id}': tag compose non estraibile da '{compose_images[p.compose_service]}'."
                    )
                if source_version != compose_tag:
                    drift_warnings.append(
                        f"DRIFT [{p.id}]: versione sorgente '{source_version}' != tag compose '{compose_tag}'."
                    )

            # Controllo drift git_ref
            if p.version_check == "git_ref":
                head_sha = read_git_head(sibling_dir)
                pin_sha = upstream_refs[p.id]
                if head_sha is None:
                    drift_warnings.append(
                        f"DRIFT [{p.id}]: impossibile leggere git HEAD in {sibling_dir}."
                    )
                elif head_sha.lower() != pin_sha.lower():
                    drift_warnings.append(
                        f"DRIFT [{p.id}]: git HEAD '{head_sha[:12]}' != UPSTREAM_REF '{pin_sha[:12]}'."
                    )

            sibling_part = _render_sibling_lines(
                p, sibling_dir, meta_index_path, source_version
            )

            if check_only and p.id in existing_blocks_map and old_sibling_part != sibling_part:
                drift_warnings.append(
                    f"DRIFT [{p.id}]: sezione locale (versione/docs) in federated_index.md diversa dal sibling su disco."
                )
        else:
            # Sibling assente: preserva sezione locale precedente se presente
            sibling_part = old_sibling_part

        body = f"{hub_part}\n{sibling_part}" if sibling_part else hub_part
        new_blocks.append((p.id, body))

    if hub_errors:
        details = "\n  - ".join(hub_errors)
        raise StructuralError(
            f"federated_index.md non allineato all'Hub:\n  - {details}\n"
            "Esegui: python3 scripts/wiki/sync_federation.py"
        )

    rendered = _assemble_document(expected_prefix, new_blocks, expected_suffix)

    if not check_only:
        meta_index_path.parent.mkdir(parents=True, exist_ok=True)
        changed = existing_text != rendered
        if changed:
            meta_index_path.write_text(rendered, encoding="utf-8")
        if not quiet:
            rel_out = meta_index_path.relative_to(hub_root).as_posix()
            status = "aggiornato" if changed else "già allineato"
            print(f"✅ [sync_federation] {rel_out} {status} ({len(manifest.projects)} progetti).")
    else:
        if not quiet and not drift_warnings:
            print(f"✅ [sync_federation] Check OK ({len(manifest.projects)} progetti federati).")

    if drift_warnings:
        for w in drift_warnings:
            print(f"⚠️  [sync_federation] {w}", file=sys.stderr)
        if strict:
            return 1

    return 0


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Sincronizza e valida wiki/_meta/federated_index.md da federation.json (stdlib-only)."
    )
    parser.add_argument(
        "--check",
        action="store_true",
        help="Modalità sola lettura: exit 2 su errori strutturali/Hub, drift solo su stderr.",
    )
    parser.add_argument(
        "--strict",
        action="store_true",
        help="Promuove i warning di drift da exit 0 a exit 1.",
    )
    parser.add_argument(
        "--manifest",
        type=Path,
        default=DEFAULT_MANIFEST,
        help="Percorso alternativo di federation.json (default: root repo).",
    )
    parser.add_argument(
        "--quiet",
        action="store_true",
        help="Riduce l'output informativo su stdout in caso di successo.",
    )
    args = parser.parse_args()

    try:
        return run_sync(
            args.manifest,
            check_only=args.check,
            strict=args.strict,
            quiet=args.quiet,
        )
    except StructuralError as exc:
        print(f"❌ [sync_federation] {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
