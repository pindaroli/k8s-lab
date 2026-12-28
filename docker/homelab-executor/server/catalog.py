#!/usr/bin/env python3
"""Shared catalog loader, profile guardrails, and command builder (SSoT).

Pure module (stdlib + PyYAML only) shared by:
- docker/homelab-executor/server/main.py
- scripts/mcp/validate_mcp_tools.py
- scripts/unit-test/test_mcp_tools_harness.py
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any, Dict, List

import yaml

PROFILE_PATTERN = re.compile(r"^[a-z0-9_-]+$")
LOCAL_ONLY_PROFILE = "mac_local"
FORBIDDEN_CONTAINER_TOOLS = frozenset({"update_homelab_executor"})


class CatalogValidationError(ValueError):
    """Raised when scripts/mcp_tools.yaml or EXECUTOR_PROFILE violates invariants."""


def validate_profile_name(profile: str) -> str:
    """Validate and normalize an executor profile slug."""
    normalized = (profile or "").strip().lower()
    if not normalized or not PROFILE_PATTERN.fullmatch(normalized):
        raise CatalogValidationError(
            f"Invalid EXECUTOR_PROFILE {profile!r}: must match ^[a-z0-9_-]+$"
        )
    if normalized == LOCAL_ONLY_PROFILE:
        raise CatalogValidationError(
            f"Profile '{LOCAL_ONLY_PROFILE}' is strictly local to Mac and cannot run in a container"
        )
    return normalized


def validate_tool_profiles(tool_def: Dict[str, Any]) -> List[str]:
    """Validate the `profiles` field on a single tool entry (fail-fast, no legacy fallback)."""
    name = tool_def.get("name", "<unnamed>")
    if "http_surface" in tool_def:
        raise CatalogValidationError(
            f"Tool '{name}' uses removed legacy field 'http_surface'; migrate to 'profiles'"
        )
    profiles = tool_def.get("profiles")
    if not isinstance(profiles, list) or len(profiles) == 0:
        raise CatalogValidationError(
            f"Tool '{name}' is missing required non-empty 'profiles' list"
        )
    seen = set()
    cleaned: List[str] = []
    for raw in profiles:
        if not isinstance(raw, str) or not PROFILE_PATTERN.fullmatch(raw):
            raise CatalogValidationError(
                f"Tool '{name}' has invalid profile entry {raw!r}: must match ^[a-z0-9_-]+$"
            )
        if raw in seen:
            raise CatalogValidationError(
                f"Tool '{name}' contains duplicate profile entry '{raw}'"
            )
        seen.add(raw)
        cleaned.append(raw)

    if "ro" in seen and tool_def.get("read_only") is not True:
        raise CatalogValidationError(
            f"Tool '{name}' declares profile 'ro' but read_only is not true (fail-closed)"
        )

    container_profiles = seen - {LOCAL_ONLY_PROFILE}
    if name in FORBIDDEN_CONTAINER_TOOLS and container_profiles:
        raise CatalogValidationError(
            f"Tool '{name}' cannot be assigned to container profiles: {sorted(container_profiles)}"
        )

    return cleaned


def load_raw_catalog(catalog_path: Path) -> Dict[str, Any]:
    """Load and perform basic structural check of scripts/mcp_tools.yaml."""
    if not catalog_path.is_file():
        raise CatalogValidationError(f"mcp_tools.yaml not found at: {catalog_path}")

    with open(catalog_path, "r", encoding="utf-8") as fh:
        data = yaml.safe_load(fh)

    if not isinstance(data, dict):
        raise CatalogValidationError("Catalog root must be a YAML mapping")

    tools = data.get("tools")
    if not isinstance(tools, list):
        raise CatalogValidationError("Catalog 'tools' field must be a list")

    return data


def load_tools_catalog(catalog_path: Path, profile: str) -> List[Dict[str, Any]]:
    """Load, validate, and filter tools authorized for the given container profile.

    Validates every tool entry in the catalog before returning the filtered subset
    so invalid entries fail fast even when not attached to the active profile.
    """
    active_profile = validate_profile_name(profile)
    data = load_raw_catalog(catalog_path)

    seen_names = set()
    selected: List[Dict[str, Any]] = []
    for tool_def in data["tools"]:
        if not isinstance(tool_def, dict):
            raise CatalogValidationError("Each entry in 'tools' must be a YAML mapping")
        name = tool_def.get("name")
        if not isinstance(name, str) or not name.strip():
            raise CatalogValidationError("Every tool entry must define a non-empty string 'name'")
        if name in seen_names:
            raise CatalogValidationError(f"Duplicate tool name '{name}' in catalog")
        seen_names.add(name)

        profiles = validate_tool_profiles(tool_def)
        if active_profile in profiles:
            selected.append(tool_def)

    return selected


def build_tool_command(
    tool_def: Dict[str, Any],
    params: Dict[str, Any],
    base_dir: Path,
) -> List[str]:
    """Build subprocess argv list from a tool definition and input parameters."""
    tool_type = tool_def.get("type", "bash")
    rel_path = tool_def.get("path", "")
    script_path = base_dir / rel_path

    if tool_type == "python":
        cmd = ["python3", str(script_path)]
    elif tool_type == "bash":
        cmd = ["/bin/bash", str(script_path)]
    elif tool_type == "ansible":
        cmd = ["ansible-playbook", str(script_path)]
    else:
        cmd = [str(script_path)]

    cli_mapping = tool_def.get("cli_mapping", {}) or {}
    ansible_mapping = tool_def.get("ansible_mapping", {}) or {}

    if cli_mapping and "args" in cli_mapping:
        for arg in cli_mapping.get("args", []):
            arg_type = arg.get("type")
            flag = arg.get("flag", "")
            bind = arg.get("bind")

            if arg_type == "positional":
                pos_val = flag
                for k, v in params.items():
                    pos_val = pos_val.replace(f"{{{{ {k} }}}}", str(v)).replace(
                        f"{{{{{k}}}}}", str(v)
                    )
                if pos_val and "{{" not in pos_val:
                    cmd.append(pos_val)
                elif bind and bind in params:
                    cmd.append(str(params[bind]))

            elif arg_type == "option":
                val = params.get(bind) if bind else None
                if val is not None and val != "":
                    cmd.extend([flag, str(val)])

            elif arg_type in ("flag", "boolean_flag"):
                val = params.get(bind) if bind else None
                if bool(val) is True:
                    cmd.append(flag)

    elif ansible_mapping:
        limit = ansible_mapping.get("limit")
        if limit:
            for k, v in params.items():
                limit = limit.replace(f"{{{{ {k} }}}}", str(v)).replace(
                    f"{{{{{k}}}}}", str(v)
                )
            if limit and limit != "all" and "{{" not in limit:
                cmd.extend(["-l", str(limit)])

    else:
        if params.get("dry_run") is True:
            cmd.append("--dry-run")

    return cmd
