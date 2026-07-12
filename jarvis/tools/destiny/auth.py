"""Bungie OAuth2 (authorization-code) login with token cache + auto-refresh.

One-time setup (per user):
  1. Create an app at https://www.bungie.net/en/Application
  2. Set OAuth Client Type to Confidential (you'll get a client secret)
  3. Set the Redirect URL to exactly the value of destiny.redirect_url in
     config.yaml (default https://localhost:4443/callback)
  4. Put BUNGIE_API_KEY / BUNGIE_CLIENT_ID / BUNGIE_CLIENT_SECRET in .env

The first authenticated call opens your browser to approve access; the code is
caught by a tiny local HTTPS server (self-signed cert — your browser will warn
once, that's expected). Tokens are cached in data/destiny_token.json and
refreshed automatically thereafter.
"""

from __future__ import annotations

import json
import logging
import secrets
import ssl
import threading
import time
import urllib.parse
import webbrowser
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

from jarvis.config import DATA_DIR

log = logging.getLogger(__name__)

AUTHORIZE_URL = "https://www.bungie.net/en/OAuth/Authorize"
TOKEN_URL = "https://www.bungie.net/Platform/App/OAuth/Token/"
_TOKEN_FILE = DATA_DIR / "destiny_token.json"


class TokenStore:
    """Loads/saves the OAuth token bundle and knows when it's expired."""

    def __init__(self, path: Path = _TOKEN_FILE):
        self._path = path
        self.data: dict = {}
        if path.exists():
            try:
                self.data = json.loads(path.read_text("utf-8"))
            except Exception:  # noqa: BLE001
                log.warning("Couldn't read token cache; will re-authenticate.")

    def save(self, token: dict) -> None:
        now = int(time.time())
        token = dict(token)
        token["expires_at"] = now + int(token.get("expires_in", 3600)) - 60
        token["refresh_expires_at"] = now + int(token.get("refresh_expires_in", 0)) - 60
        self.data = token
        self._path.write_text(json.dumps(token, indent=2), "utf-8")

    @property
    def access_valid(self) -> bool:
        return bool(self.data.get("access_token")) and time.time() < self.data.get("expires_at", 0)

    @property
    def can_refresh(self) -> bool:
        return bool(self.data.get("refresh_token")) and time.time() < self.data.get(
            "refresh_expires_at", 0
        )


def get_access_token(cfg) -> str:
    """Return a valid access token, refreshing or logging in as needed."""
    cfg.secrets.require("bungie_api_key", "bungie_client_id")
    store = TokenStore()

    if store.access_valid:
        return store.data["access_token"]
    if store.can_refresh:
        try:
            token = _exchange(
                cfg,
                {"grant_type": "refresh_token", "refresh_token": store.data["refresh_token"]},
            )
            store.save(token)
            return token["access_token"]
        except Exception:  # noqa: BLE001
            log.warning("Token refresh failed; starting a fresh login.")

    token = _interactive_login(cfg)
    store.save(token)
    return token["access_token"]


def _exchange(cfg, form: dict) -> dict:
    import requests

    form = dict(form)
    form["client_id"] = cfg.secrets.bungie_client_id
    if cfg.secrets.bungie_client_secret:
        form["client_secret"] = cfg.secrets.bungie_client_secret
    resp = requests.post(
        TOKEN_URL,
        data=form,
        headers={"Content-Type": "application/x-www-form-urlencoded"},
        timeout=15,
    )
    resp.raise_for_status()
    return resp.json()


def _interactive_login(cfg) -> dict:
    redirect_url = str(cfg.destiny.get("redirect_url", "https://localhost:4443/callback"))
    parsed = urllib.parse.urlparse(redirect_url)
    host = parsed.hostname or "localhost"
    port = parsed.port or (443 if parsed.scheme == "https" else 80)
    state = secrets.token_urlsafe(16)

    auth_url = (
        f"{AUTHORIZE_URL}?"
        + urllib.parse.urlencode(
            {
                "client_id": cfg.secrets.bungie_client_id,
                "response_type": "code",
                "state": state,
                "redirect_uri": redirect_url,
            }
        )
    )

    holder: dict = {}
    server = _make_server(host, port, parsed.scheme == "https", parsed.path or "/", state, holder)

    print("\nOpening your browser to authorize Jarvis with Bungie...")
    print("(If it doesn't open, visit this URL manually:)\n", auth_url, "\n")
    webbrowser.open(auth_url)

    server_thread = threading.Thread(target=server.serve_forever, daemon=True)
    server_thread.start()

    deadline = time.time() + 180
    while "code" not in holder and "error" not in holder and time.time() < deadline:
        time.sleep(0.25)
    server.shutdown()

    if "error" in holder:
        raise RuntimeError(f"Bungie authorization failed: {holder['error']}")
    if "code" not in holder:
        raise RuntimeError("Timed out waiting for Bungie authorization.")

    return _exchange(
        cfg,
        {
            "grant_type": "authorization_code",
            "code": holder["code"],
            "redirect_uri": redirect_url,
        },
    )


def _make_server(host, port, use_https, callback_path, expected_state, holder) -> HTTPServer:
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):  # silence default logging
            pass

        def do_GET(self):
            parsed = urllib.parse.urlparse(self.path)
            if parsed.path != callback_path:
                self.send_response(404)
                self.end_headers()
                return
            params = urllib.parse.parse_qs(parsed.query)
            if params.get("state", [""])[0] != expected_state:
                holder["error"] = "state mismatch"
            elif "code" in params:
                holder["code"] = params["code"][0]
            else:
                holder["error"] = params.get("error", ["unknown"])[0]

            body = b"<h2>Jarvis is connected to Bungie. You can close this tab.</h2>"
            self.send_response(200)
            self.send_header("Content-Type", "text/html")
            self.end_headers()
            self.wfile.write(body)

    server = HTTPServer((host, port), Handler)
    if use_https:
        server.socket = _wrap_tls(server.socket, host)
    return server


def _wrap_tls(sock, host):
    """Wrap the socket in TLS using an ephemeral self-signed cert."""
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import rsa
    from cryptography.x509.oid import NameOID
    import datetime as _dt
    import tempfile

    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, host)])
    cert = (
        x509.CertificateBuilder()
        .subject_name(name)
        .issuer_name(name)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(_dt.datetime.utcnow() - _dt.timedelta(days=1))
        .not_valid_after(_dt.datetime.utcnow() + _dt.timedelta(days=1))
        .add_extension(x509.SubjectAlternativeName([x509.DNSName(host)]), critical=False)
        .sign(key, hashes.SHA256())
    )

    tmp = Path(tempfile.mkdtemp())
    cert_file, key_file = tmp / "cert.pem", tmp / "key.pem"
    cert_file.write_bytes(cert.public_bytes(serialization.Encoding.PEM))
    key_file.write_bytes(
        key.private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.TraditionalOpenSSL,
            serialization.NoEncryption(),
        )
    )
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    ctx.load_cert_chain(cert_file, key_file)
    return ctx.wrap_socket(sock, server_side=True)
