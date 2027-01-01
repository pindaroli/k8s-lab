#!/usr/bin/env python3
"""Static validator for scripts/mcp_tools.yaml against schemas/mcp-tools.schema.json.

Validates:
1. JSON Schema (Draft 2020-12) compliance
2. Unique tool names
3. Existence of `path` (and optional `inventory`) inside the repository root
4. Profile invariants via shared catalog.py (fail-closed `ro => read_only: true`,
   forbidden container tools, no legacy `http_surface`)
5. Anti-loop HTTP rule: `type: python` tools must point to `.py` files
6. Complete mapping coverage for declared parameters in `cli_mapping` / `ansible_mapping`
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
from pathlib import Path
from typing import Any, Dict, List, Set

from jsonschema import Draft202012Validator

REPO_ROOT = Path(__file__).resolve().parents[2]
SERVER_DIR = REPO_ROOT / "docker" / "homelab-executor" / "server"
if str(SERVER_DIR) not in sys.path:
    sys.path.insert(0, str(SERVER_DIR))

from catalog import (  # noqa: E402
    CatalogValidationError,
    load_raw_catalog,
    validate_tool_profiles,
)

DEFAULT_CATALOG = REPO_ROOT / "scripts" / "mcp_tools.yaml"
DEFAULT_SCHEMA = REPO_ROOT / "schemas" / "mcp-tools.schema.json"
TEMPLATE_VAR_RE = re.compile(r"\{\{\s*([a-zA-Z0-9_]+)\s*\}\}")


def _collect_mapped_params(tool_def: Dict[str, Any]) -> Set[str]:
    mapped: Set[str] = set()
    cli_mapping = tool_def.get("cli_mapping") or {}
    for arg in cli_mapping.get("args", []) or []:
        if not isinstance(arg, dict):
            continue
        bind = arg.get("bind")
        if isinstance(bind, str) and bind:
            mapped.add(bind)
        flag = arg.get("flag")
        if isinstance(flag, str):
            mapped.update(TEMPLATE_VAR_RE.findall(flag))

    ansible_mapping = tool_def.get("ansible_mapping") or {}
    if isinstance(ansible_mapping, dict):
        for value in ansible_mapping.values():
            if isinstance(value, str):
                mapped.update(TEMPLATE_VAR_RE.findall(value))
            elif isinstance(value, dict):
                mapped.update(value.keys())

    return mapped


def _resolve_within_root(repo_root: Path, rel_path: str) -> Path | None:
    root_resolved = repo_root.resolve()
    candidate = (root_resolved / rel_path).resolve()
    try:
        candidate.relative_to(root_resolved)
    except ValueError:
        return None
    return candidate


def validate_catalog(
    catalog_path: Path = DEFAULT_CATALOG,
    schema_path: Path = DEFAULT_SCHEMA,
    repo_root: Path = REPO_ROOT,
) -> List[str]:
    """Return a list of validation error strings (empty list means valid)."""
    errors: List[str] = []

    if not schema_path.is_file():
        return [f"Schema file not found: {schema_path}"]
    with open(schema_path, "r", encoding="utf-8") as fh:
        schema = json.load(fh)

    try:
        data = load_raw_catalog(catalog_path)
    except CatalogValidationError as exc:
        return [str(exc)]

    validator = Draft202012Validator(schema)
    for err in sorted(validator.iter_errors(data), key=lambda e: list(e.path)):
        loc = ".".join(str(p) for p in err.path) or "<root>"
        errors.append(f"Schema error at {loc}: {err.message}")

    seen_names: Set[str] = set()
    for tool_def in data.get("tools", []):
        if not isinstance(tool_def, dict):
            continue
        name = tool_def.get("name", "<unnamed>")
        if name in seen_names:
            errors.append(f"Duplicate tool name: '{name}'")
        seen_names.add(name)

        # Shared profile invariants (fail-closed ro, forbidden container tools, no http_surface)
        try:
            validate_tool_profiles(tool_def)
        except CatalogValidationError as exc:
            errors.append(str(exc))

        # Path existence and containment inside repo_root
        rel_path = tool_def.get("path", "")
        if rel_path:
            target = _resolve_within_root(repo_root, rel_path)
            if target is None:
                errors.append(f"Tool '{name}' path escapes repository root: '{rel_path}'")
            elif not target.is_file():
                errors.append(f"Tool '{name}' path does not exist: '{rel_path}'")

        # Optional Ansible inventory existence
        inv_path = tool_def.get("inventory")
        if inv_path:
            inv_target = _resolve_within_root(repo_root, inv_path)
            if inv_target is None:
                errors.append(f"Tool '{name}' inventory escapes repository root: '{inv_path}'")
            elif not inv_target.is_file():
                errors.append(f"Tool '{name}' inventory does not exist: '{inv_path}'")

        # Anti-loop rule: python tools must point to .py scripts
        if tool_def.get("type") == "python" and rel_path and not rel_path.endswith(".py"):
            errors.append(
                f"Tool '{name}' has type 'python' but path does not end with '.py': '{rel_path}'"
            )

        # Parameter mapping coverage
        params = tool_def.get("parameters") or {}
        props = params.get("properties") or {}
        if props:
            mapped = _collect_mapped_params(tool_def)
            has_explicit_mapping = bool(tool_def.get("cli_mapping") or tool_def.get("ansible_mapping"))
            for param_name in props:
                if param_name == "dry_run" and not has_explicit_mapping:
                    continue
                if param_name not in mapped:
                    errors.append(
                        f"Tool '{name}' declares parameter '{param_name}' without cli_mapping/ansible_mapping binding"
                    )

    # Validate optional `go_menus` section
    go_menus = data.get("go_menus")
    if isinstance(go_menus, dict):
        for rel_script, menu_def in go_menus.items():
            if not isinstance(rel_script, str) or not rel_script.endswith(".sh"):
                errors.append(f"go_menus key must end with '.sh': '{rel_script}'")
                continue
            target = _resolve_within_root(repo_root, rel_script)
            if target is None:
                errors.append(f"go_menus path escapes repository root: '{rel_script}'")
            elif not target.is_file():
                errors.append(f"go_menus script does not exist: '{rel_script}'")
            elif not os.access(target, os.X_OK):
                errors.append(f"go_menus script is not executable: '{rel_script}'")

            def _check_node(node: Any, ctx: str) -> None:
                if not isinstance(node, dict):
                    return
                for idx, item in enumerate(node.get("items") or []):
                    if not isinstance(item, dict):
                        continue
                    item_ctx = f"{ctx}.items[{idx}]"
                    has_sub = "submenu" in item
                    has_args = "args" in item
                    if has_sub and has_args:
                        errors.append(f"go_menus node {item_ctx} cannot define both 'submenu' and 'args'")
                    elif not has_sub and not has_args:
                        errors.append(f"go_menus node {item_ctx} must define either 'submenu' or 'args'")
                    if has_sub:
                        _check_node(item["submenu"], f"{item_ctx}.submenu")

            _check_node(menu_def, f"go_menus['{rel_script}']")

    return errors


def main() -> int:
    parser = argparse.ArgumentParser(description="Validate scripts/mcp_tools.yaml")
    parser.add_argument("--catalog", type=Path, default=DEFAULT_CATALOG)
    parser.add_argument("--schema", type=Path, default=DEFAULT_SCHEMA)
    parser.add_argument("--repo-root", type=Path, default=REPO_ROOT)
    args = parser.parse_args()

    errors = validate_catalog(args.catalog, args.schema, args.repo_root)
    if errors:
        print(f"VALIDATION FAILED ({len(errors)} error(s)):", file=sys.stderr)
        for err in errors:
            print(f"  - {err}", file=sys.stderr)
        return 1

    data = load_raw_catalog(args.catalog)
    tools = data.get("tools", [])
    ro_tools = [t["name"] for t in tools if "ro" in t.get("profiles", [])]
    print(f"VALIDATION OK: {len(tools)} tools validated (ro={ro_tools})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
