"""API-key login for the HTTP transport.

Clients must send the key on every request, either as
``Authorization: Bearer <key>`` or as ``X-API-Key: <key>``. The key is read from
the ACCREDITATION_MCP_API_KEY environment variable (or a file named by
ACCREDITATION_MCP_API_KEY_FILE) and is never logged.

Always serve over HTTPS (a reverse proxy such as Caddy or nginx): an API key sent
over plain HTTP can be read by anyone on the path.
"""

from __future__ import annotations

import hmac
import os
from pathlib import Path

MIN_KEY_LENGTH = 24


def load_api_key() -> str | None:
    key = os.environ.get("ACCREDITATION_MCP_API_KEY", "").strip()
    key_file = os.environ.get("ACCREDITATION_MCP_API_KEY_FILE", "").strip()
    if not key and key_file:
        key = Path(key_file).expanduser().read_text(encoding="utf-8").strip()
    if not key:
        return None
    if len(key) < MIN_KEY_LENGTH:
        raise ValueError(
            f"API key is too short ({len(key)} characters); use at least {MIN_KEY_LENGTH}. "
            'Generate one with: python -c "import secrets; print(secrets.token_urlsafe(32))"'
        )
    return key


class ApiKeyMiddleware:
    """Pure-ASGI middleware: reject HTTP requests that lack the correct key."""

    def __init__(self, app, api_key: str, exempt_paths: tuple[str, ...] = ("/health",)):
        self.app = app
        self._key = api_key.encode("utf-8")
        self._exempt = exempt_paths

    def _provided(self, scope) -> bytes:
        headers = {k.lower(): v for k, v in scope.get("headers", [])}
        auth = headers.get(b"authorization", b"")
        if auth[:7].lower() == b"bearer ":
            return auth[7:].strip()
        return headers.get(b"x-api-key", b"").strip()

    async def __call__(self, scope, receive, send):
        if scope["type"] == "lifespan":
            await self.app(scope, receive, send)
            return
        if scope["type"] != "http":  # no websockets here: refuse rather than pass through
            return
        path = scope.get("path", "")
        if path in self._exempt:
            await send({"type": "http.response.start", "status": 200, "headers": [(b"content-type", b"text/plain")]})
            await send({"type": "http.response.body", "body": b"ok"})
            return
        if scope.get("method") != "OPTIONS" and hmac.compare_digest(self._provided(scope), self._key):
            await self.app(scope, receive, send)
            return
        body = b'{"error":"unauthorized","message":"Missing or invalid API key."}'
        await send(
            {
                "type": "http.response.start",
                "status": 401,
                "headers": [
                    (b"content-type", b"application/json"),
                    (b"www-authenticate", b'Bearer realm="accreditation-mcp"'),
                    (b"content-length", str(len(body)).encode()),
                ],
            }
        )
        await send({"type": "http.response.body", "body": body})
