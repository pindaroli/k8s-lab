import os
import sys

# Ensure /app and /app/src are importable (upstream uses `from src.config import ...` and `from tools import ...`)
sys.path.insert(0, "/app")
sys.path.insert(0, "/app/src")

from mcp.server.fastmcp import FastMCP
from tools import init_service, register_tools


def main() -> None:
    transport = os.environ.get("MCP_TRANSPORT", "streamable-http")
    host = os.environ.get("MCP_HOST", "0.0.0.0")
    port = int(os.environ.get("MCP_PORT", "8080"))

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
