#!/usr/bin/env python3
"""
Homelab Executor Server (Multi-Profile, 1 profile = 1 container)
Exposes profile-filtered homelab automation tools via:
1. FastMCP (Streamable HTTP transport at /mcp, stateless_http=True)
2. FastAPI REST API (/api/tools, /api/run/{tool_name}, and unauthenticated /health)
"""

import asyncio
import hmac
import logging
import os
import sys
import time
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any, Dict, List, Optional

from fastapi import Body, FastAPI, HTTPException
from fastapi.responses import JSONResponse
from mcp.server.fastmcp import FastMCP
from starlette.types import ASGIApp, Receive, Scope, Send

try:
    from server.catalog import (
        build_tool_command,
        load_tools_catalog as load_profile_tools,
        validate_profile_name,
    )
except ImportError:
    from catalog import (  # type: ignore[no-redef]
        build_tool_command,
        load_tools_catalog as load_profile_tools,
        validate_profile_name,
    )

# Setup logging
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    stream=sys.stdout,
)
logger = logging.getLogger("homelab-executor")

# Configuration & Paths
APP_VERSION = os.getenv("APP_VERSION", "2.0.0")
EXECUTOR_PROFILE = validate_profile_name(os.getenv("EXECUTOR_PROFILE", "ro"))
SERIALIZED_TOOLS = {"truenas_sync_flood_diag"}

# Determine base repository directory (/app in container, repo root for local dev)
CONTAINER_APP_DIR = Path("/app")
if CONTAINER_APP_DIR.exists() and (CONTAINER_APP_DIR / "scripts").exists():
    BASE_DIR = CONTAINER_APP_DIR
else:
    BASE_DIR = Path(__file__).resolve().parents[3]

MCP_TOOLS_FILE = BASE_DIR / "scripts" / "mcp_tools.yaml"

# Global state
active_jobs: int = 0
active_jobs_lock = asyncio.Lock()
tool_locks: Dict[str, asyncio.Lock] = {}
is_draining: bool = False
loaded_tools: Dict[str, Dict[str, Any]] = {}


def load_executor_token() -> str:
    """Load profile bearer token (env takes precedence over staged file; supports legacy RO fallback)."""
    for env_key in ("EXECUTOR_TOKEN", "EXECUTOR_RO_TOKEN"):
        token = os.getenv(env_key, "").strip()
        if token:
            return token

    candidates = [
        Path(os.getenv("EXECUTOR_TOKEN_FILE", "/home/executor-ro/.executor_token")),
        Path(os.getenv("EXECUTOR_RO_TOKEN_FILE", "/home/executor-ro/.executor_ro_token")),
    ]
    for token_file in candidates:
        try:
            if token_file.is_file():
                val = token_file.read_text(encoding="utf-8").strip()
                if val:
                    return val
        except OSError as exc:
            logger.error("Unable to read token file %s: %s", token_file, exc)
    return ""


def verify_bearer_token(provided: Optional[str]) -> bool:
    """Constant-time bearer token check (fail-closed if no token is configured)."""
    expected = load_executor_token()
    if not expected or not provided:
        return False
    return hmac.compare_digest(provided, expected)


class BearerAuthMiddleware:
    """Single ASGI bearer-token gate for all HTTP routes (/api/* and /mcp) except /health."""

    def __init__(self, app: ASGIApp):
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope.get("type") == "http":
            path = scope.get("path", "")
            if path != "/health":
                auth_header = ""
                for key, value in scope.get("headers") or []:
                    if key.lower() == b"authorization":
                        auth_header = value.decode("latin-1").strip()
                        break

                scheme, _, token = auth_header.partition(" ")
                if scheme.lower() != "bearer" or not verify_bearer_token(token.strip()):
                    resp = JSONResponse(status_code=401, content={"detail": "Unauthorized"})
                    await resp(scope, receive, send)
                    return

        await self.app(scope, receive, send)


# FastMCP setup (stateless Streamable HTTP)
mcp = FastMCP("homelab-executor", stateless_http=True)
# Allow all hosts / disable DNS rebinding checks behind reverse proxy (Traefik)
if hasattr(mcp.settings, "transport_security") and mcp.settings.transport_security:
    mcp.settings.transport_security.enable_dns_rebinding_protection = False
    mcp.settings.transport_security.allowed_hosts = ["*"]


async def _run_tool_subprocess(tool_name: str, tool_def: Dict[str, Any], params: Dict[str, Any]) -> Dict[str, Any]:
    """Execute an automation tool subprocess with timeout and draining checks."""
    global active_jobs

    rel_path = tool_def.get("path", "")
    script_path = BASE_DIR / rel_path
    if not script_path.exists():
        return {
            "tool": tool_name,
            "status": "error",
            "returncode": -1,
            "stdout": "",
            "stderr": f"Script file not found: {script_path}",
            "duration_seconds": 0.0,
        }

    cmd = build_tool_command(tool_def, params, BASE_DIR)

    env = os.environ.copy()
    env["PYTHONPATH"] = str(BASE_DIR)
    env["PYTHONUNBUFFERED"] = "1"
    # Strip HTTP bearer tokens and token paths from child processes
    for secret_env in (
        "EXECUTOR_TOKEN",
        "EXECUTOR_RO_TOKEN",
        "EXECUTOR_TOKEN_FILE",
        "EXECUTOR_RO_TOKEN_FILE",
    ):
        env.pop(secret_env, None)

    timeout = tool_def.get("timeout_seconds", 60)
    start_time = time.time()

    async with active_jobs_lock:
        active_jobs += 1

    logger.info("Starting execution of tool '%s': %s (timeout: %ds)", tool_name, " ".join(cmd), timeout)
    try:
        proc = await asyncio.create_subprocess_exec(
            *cmd,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            cwd=str(BASE_DIR),
            env=env,
        )

        try:
            stdout_bytes, stderr_bytes = await asyncio.wait_for(
                proc.communicate(), timeout=float(timeout)
            )
            rc = proc.returncode
            duration = round(time.time() - start_time, 2)
            stdout_str = stdout_bytes.decode("utf-8", errors="replace")
            stderr_str = stderr_bytes.decode("utf-8", errors="replace")

            status = "success" if rc == 0 else "error"
            logger.info("Finished tool '%s' with code %d in %ss", tool_name, rc, duration)
            return {
                "tool": tool_name,
                "status": status,
                "returncode": rc,
                "stdout": stdout_str,
                "stderr": stderr_str,
                "duration_seconds": duration,
            }

        except asyncio.TimeoutError:
            duration = round(time.time() - start_time, 2)
            logger.warning("Tool '%s' timed out after %ds, killing process...", tool_name, timeout)
            try:
                proc.kill()
            except ProcessLookupError:
                pass
            stdout_bytes, stderr_bytes = await proc.communicate()
            return {
                "tool": tool_name,
                "status": "timeout",
                "returncode": -1,
                "stdout": stdout_bytes.decode("utf-8", errors="replace"),
                "stderr": f"Execution timed out after {timeout} seconds\n"
                + stderr_bytes.decode("utf-8", errors="replace"),
                "duration_seconds": duration,
            }

    finally:
        async with active_jobs_lock:
            active_jobs -= 1


async def execute_tool(tool_name: str, params: Dict[str, Any]) -> Dict[str, Any]:
    """Execute an automation tool asynchronously, serializing configured tools."""
    if is_draining:
        return {
            "tool": tool_name,
            "status": "error",
            "returncode": -1,
            "stdout": "",
            "stderr": "Server is in draining state for shutdown/maintenance. Requests rejected.",
            "duration_seconds": 0.0,
        }

    if tool_name not in loaded_tools:
        return {
            "tool": tool_name,
            "status": "error",
            "returncode": -1,
            "stdout": "",
            "stderr": f"Tool '{tool_name}' is not recognized.",
            "duration_seconds": 0.0,
        }

    tool_def = loaded_tools[tool_name]
    if tool_name in SERIALIZED_TOOLS:
        lock = tool_locks.setdefault(tool_name, asyncio.Lock())
        if lock.locked():
            logger.info("Tool '%s' already running; serializing request", tool_name)
        async with lock:
            return await _run_tool_subprocess(tool_name, tool_def, params)

    return await _run_tool_subprocess(tool_name, tool_def, params)


def register_mcp_tool(tool_def: Dict[str, Any]) -> None:
    """Dynamically registers an MCP tool on FastMCP."""
    name = tool_def["name"]
    desc = tool_def.get("description", "")
    params_schema = tool_def.get("parameters", {})
    props = params_schema.get("properties", {})
    required = params_schema.get("required", [])

    sig_params: List[str] = []
    for p_name, p_spec in props.items():
        t = p_spec.get("type", "string")
        if t == "string":
            py_type = "str"
        elif t == "boolean":
            py_type = "bool"
        elif t == "integer":
            py_type = "int"
        else:
            py_type = "Any"

        default = p_spec.get("default")
        if default is not None:
            if isinstance(default, str):
                sig_params.append(f'{p_name}: {py_type} = "{default}"')
            else:
                sig_params.append(f"{p_name}: {py_type} = {default}")
        elif p_name in required:
            sig_params.append(f"{p_name}: {py_type}")
        else:
            sig_params.append(f"{p_name}: Optional[{py_type}] = None")

    args_str = ", ".join(sig_params)
    func_code = f"""async def {name}({args_str}) -> str:
    params = locals()
    # Filter out None values
    clean_params = {{k: v for k, v in params.items() if v is not None}}
    res = await execute_tool('{name}', clean_params)
    if res.get('status') == 'success' and res.get('returncode') == 0:
        out = res.get('stdout', '') or 'Execution completed successfully with no output.'
        return out
    else:
        err = res.get('stderr', '') or res.get('stdout', '') or 'Unknown execution error'
        return f"ERROR (Exit Code {{res.get('returncode')}}):\\n{{err}}"
"""
    local_scope = {"execute_tool": execute_tool, "Optional": Optional, "Any": Any}
    exec(func_code, globals(), local_scope)
    fn = local_scope[name]
    mcp.add_tool(fn, name=name, description=desc)
    logger.debug("Registered MCP tool: %s", name)


def load_tools_catalog() -> None:
    """Loads and registers tools from scripts/mcp_tools.yaml for EXECUTOR_PROFILE (fail-fast)."""
    loaded_tools.clear()
    tools = load_profile_tools(MCP_TOOLS_FILE, EXECUTOR_PROFILE)
    for tool_def in tools:
        name = tool_def["name"]
        loaded_tools[name] = tool_def
        register_mcp_tool(tool_def)

    logger.info(
        "Loaded %d tools from %s (profile=%s)",
        len(loaded_tools),
        MCP_TOOLS_FILE,
        EXECUTOR_PROFILE,
    )


# Load catalog and build Streamable HTTP app BEFORE lifespan runs so mcp.session_manager exists
load_tools_catalog()
mcp_http_app = mcp.streamable_http_app()


# Lifespan management for FastMCP session manager + graceful drain
@asynccontextmanager
async def app_lifespan(app: FastAPI):
    global is_draining
    logger.info(
        "Homelab Executor starting up (Version: %s, profile: %s, tools: %d, token_configured: %s)...",
        APP_VERSION,
        EXECUTOR_PROFILE,
        len(loaded_tools),
        bool(load_executor_token()),
    )
    async with mcp.session_manager.run():
        yield
    logger.info("Initiating graceful shutdown drain. Active jobs: %d", active_jobs)
    is_draining = True
    drain_timeout = 60
    start = time.time()
    while active_jobs > 0 and (time.time() - start) < drain_timeout:
        await asyncio.sleep(0.5)
    logger.info("Drain finished. Exiting server.")


# FastAPI Application
app = FastAPI(
    title="Homelab Executor Service",
    version=APP_VERSION,
    description="Remote execution gateway for homelab automation scripts",
    lifespan=app_lifespan,
)

# Single bearer-token middleware guarding /api/* and /mcp (exempting only /health)
app.add_middleware(BearerAuthMiddleware)


@app.get("/health")
async def health():
    """Health check endpoint for Docker and Traefik (unauthenticated)."""
    status = "draining" if is_draining else "healthy"
    status_code = 503 if is_draining else 200
    return JSONResponse(
        status_code=status_code,
        content={
            "status": status,
            "version": APP_VERSION,
            "profile": EXECUTOR_PROFILE,
            "draining": is_draining,
            "active_jobs": active_jobs,
        },
    )


@app.get("/api/tools")
async def list_tools():
    """List all automation tools exposed on this profile."""
    return {
        "count": len(loaded_tools),
        "profile": EXECUTOR_PROFILE,
        "tools": [
            {
                "name": name,
                "description": t.get("description", ""),
                "type": t.get("type", ""),
                "read_only": bool(t.get("read_only", False)),
                "parameters": t.get("parameters", {}),
            }
            for name, t in loaded_tools.items()
        ],
    }


@app.post("/api/run/{tool_name}")
async def run_tool_api(tool_name: str, payload: Dict[str, Any] = Body(default={})):
    """Run an automation tool via REST API."""
    if tool_name not in loaded_tools:
        raise HTTPException(status_code=404, detail=f"Tool '{tool_name}' not found")
    if is_draining:
        raise HTTPException(
            status_code=503,
            detail="Server is draining for maintenance/restart. Requests rejected.",
        )

    result = await execute_tool(tool_name, payload)
    return result


# Mount FastMCP Streamable HTTP app at root (serves POST/GET/DELETE /mcp without redirect)
app.mount("/", mcp_http_app)

if __name__ == "__main__":
    import uvicorn

    uvicorn.run("main:app", host="0.0.0.0", port=8000, log_level="info")
