#!/usr/bin/env python3
"""
Refresh GOOGLE_REFRESH_TOKEN for a Desktop OAuth client (google-contacts-mcp)
and update /opt/mcp-fleet/.env on mcp-host (10.10.20.10) automatically.

Uses only Python stdlib (no pip dependencies required).
"""

import base64
import http.server
import json
import os
import secrets
import subprocess
import sys
import urllib.parse
import urllib.request
import webbrowser

MCP_HOST = os.environ.get("MCP_HOST_SSH", "olindo@10.10.20.10")
REMOTE_ENV = "/opt/mcp-fleet/.env"
SCOPES = [
    "https://www.googleapis.com/auth/contacts",
    "https://www.googleapis.com/auth/directory.readonly",
]


def read_remote_credentials() -> tuple[str, str]:
    out = subprocess.check_output(
        [
            "ssh",
            "-o",
            "BatchMode=yes",
            MCP_HOST,
            f"grep -E '^GOOGLE_CLIENT_(ID|SECRET)=' {REMOTE_ENV}",
        ],
        text=True,
    )
    vals = {}
    for line in out.splitlines():
        if "=" in line:
            k, v = line.split("=", 1)
            vals[k.strip()] = v.strip().strip('"').strip("'")
    cid = vals.get("GOOGLE_CLIENT_ID")
    csec = vals.get("GOOGLE_CLIENT_SECRET")
    if not cid or not csec:
        raise RuntimeError(f"GOOGLE_CLIENT_ID / GOOGLE_CLIENT_SECRET mancanti in {MCP_HOST}:{REMOTE_ENV}")
    return cid, csec


def run_desktop_oauth(client_id: str, client_secret: str) -> str:
    state = secrets.token_urlsafe(16)
    auth_result: dict[str, str] = {}

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            qs = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
            if "error" in qs:
                auth_result["error"] = qs["error"][0]
                body = b"<h1>Errore autorizzazione</h1><p>Torna al terminale.</p>"
            elif qs.get("state", [""])[0] != state:
                auth_result["error"] = "state_mismatch"
                body = b"<h1>State non valido</h1>"
            elif "code" in qs:
                auth_result["code"] = qs["code"][0]
                body = b"<h1>Autorizzazione completata!</h1><p>Puoi chiudere questa scheda e tornare al terminale.</p>"
            else:
                self.send_response(404)
                self.end_headers()
                return
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, format, *args):
            pass

    server = http.server.HTTPServer(("127.0.0.1", 0), Handler)
    port = server.server_address[1]
    redirect_uri = f"http://127.0.0.1:{port}"

    params = urllib.parse.urlencode(
        {
            "client_id": client_id,
            "redirect_uri": redirect_uri,
            "response_type": "code",
            "scope": " ".join(SCOPES),
            "access_type": "offline",
            "prompt": "consent",
            "state": state,
        }
    )
    auth_url = f"https://accounts.google.com/o/oauth2/v2/auth?{params}"
    print("Apro il browser per l'autorizzazione Google...")
    print(f"Se il browser non si apre, visita:\n{auth_url}\n")
    webbrowser.open(auth_url)

    while "code" not in auth_result and "error" not in auth_result:
        server.handle_request()
    server.server_close()

    if "error" in auth_result:
        raise RuntimeError(f"Errore OAuth: {auth_result['error']}")

    data = urllib.parse.urlencode(
        {
            "code": auth_result["code"],
            "client_id": client_id,
            "client_secret": client_secret,
            "redirect_uri": redirect_uri,
            "grant_type": "authorization_code",
        }
    ).encode("utf-8")
    req = urllib.request.Request("https://oauth2.googleapis.com/token", data=data, method="POST")
    with urllib.request.urlopen(req, timeout=15) as resp:
        tokens = json.loads(resp.read().decode("utf-8"))

    refresh = tokens.get("refresh_token")
    if not refresh:
        raise RuntimeError(f"Nessun refresh_token ricevuto: {list(tokens.keys())}")
    return refresh


def update_remote_env_and_restart(refresh_token: str) -> None:
    remote_py = (
        "import os, sys\n"
        "tok = sys.stdin.read().strip()\n"
        f"p = {REMOTE_ENV!r}\n"
        "with open(p, 'r') as f: lines = f.read().splitlines()\n"
        "new = [l for l in lines if not l.startswith('GOOGLE_REFRESH_TOKEN=')]\n"
        "new.append(f'GOOGLE_REFRESH_TOKEN={tok}')\n"
        "with open(p, 'w') as f: f.write('\\n'.join(new) + '\\n')\n"
        "os.chmod(p, 0o600)\n"
        "print('GOOGLE_REFRESH_TOKEN aggiornato in', p)\n"
    )
    b64 = base64.b64encode(remote_py.encode("utf-8")).decode("ascii")
    subprocess.run(
        [
            "ssh",
            "-o",
            "BatchMode=yes",
            MCP_HOST,
            f"python3 -c \"import base64; exec(base64.b64decode('{b64}'))\"",
        ],
        input=refresh_token,
        text=True,
        check=True,
    )
    subprocess.run(
        [
            "ssh",
            "-o",
            "BatchMode=yes",
            MCP_HOST,
            "cd /opt/mcp-fleet && docker compose up -d --force-recreate google-contacts-mcp",
        ],
        check=True,
    )


def main() -> int:
    cid, csec = read_remote_credentials()
    print(f"Client ID caricato da {MCP_HOST} ({cid[:12]}...).")
    refresh_token = run_desktop_oauth(cid, csec)
    update_remote_env_and_restart(refresh_token)
    print("✅ Completato! Controllo stato container tra pochi secondi con:")
    print(f"   ssh {MCP_HOST} 'docker ps --filter name=mcp-google-contacts'")
    return 0


if __name__ == "__main__":
    sys.exit(main())
