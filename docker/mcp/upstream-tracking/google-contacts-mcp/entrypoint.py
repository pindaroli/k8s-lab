import os
import sys

# Ensure /app and /app/src are importable (upstream uses `from src.config import ...` and `from tools import ...`)
sys.path.insert(0, "/app")
sys.path.insert(0, "/app/src")

from google.auth.transport.requests import Request
from google.oauth2.credentials import Credentials
from mcp.server.fastmcp import FastMCP
from src.config import config
from tools import init_service, register_tools


def ensure_token_file() -> None:
    """Pre-populate token.json from env vars so Credentials has an expiry."""
    client_id = os.environ.get("GOOGLE_CLIENT_ID")
    client_secret = os.environ.get("GOOGLE_CLIENT_SECRET")
    refresh_token = os.environ.get("GOOGLE_REFRESH_TOKEN")
    if not (client_id and client_secret and refresh_token):
        return
    if config.token_path.exists():
        return

    creds = Credentials(
        None,
        refresh_token=refresh_token,
        token_uri="https://oauth2.googleapis.com/token",
        client_id=client_id,
        client_secret=client_secret,
        scopes=config.scopes,
    )
    creds.refresh(Request())
    config.token_path.parent.mkdir(parents=True, exist_ok=True)
    config.token_path.write_text(creds.to_json())


def main() -> None:
    transport = os.environ.get("MCP_TRANSPORT", "streamable-http")
    host = os.environ.get("MCP_HOST", "0.0.0.0")
    port = int(os.environ.get("MCP_PORT", "8080"))

    ensure_token_file()
    service = init_service()
    if not service:
        print(
            "Warning: Google Contacts credentials not initialized at startup.",
            file=sys.stderr,
        )

    mcp = FastMCP("google-contacts", host=host, port=port)
    register_tools(mcp)
    mcp.run(transport=transport)


if __name__ == "__main__":
    main()
