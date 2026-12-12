"""Main application entrypoint and Dual Gateway aggregator (FastAPI + FastMCP)."""

from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from tuya_mcp.api import router as api_router
from tuya_mcp.client import TuyaClientManager
from tuya_mcp.config import TuyaSettings
from tuya_mcp.server import mcp


def create_app(settings: TuyaSettings | None = None) -> FastAPI:
    """Create and configure the unified FastAPI + FastMCP Dual Gateway application."""
    app_settings = settings or TuyaSettings()
    TuyaClientManager.get_instance(app_settings)
    mcp_app = mcp.http_app(path="/mcp")

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncGenerator[None, None]:
        async with mcp_app.lifespan(app):
            yield

    app = FastAPI(
        title="Tuya Local Dual Gateway",
        description="Local-only MCP server & REST API Gateway for Tuya Wi-Fi smart plugs via TinyTuya.",
        version="0.1.0",
        lifespan=lifespan,
    )
    app.add_middleware(
        CORSMiddleware,
        allow_origins=["*"],
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    @app.get("/healthz", tags=["System"], summary="Health check probe")
    async def healthz() -> dict[str, str]:
        return {"status": "ok", "service": "tuya-mcp"}

    app.include_router(api_router)
    app.mount("", mcp_app)
    return app
