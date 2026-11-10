"""API-key login for the HTTP transport (plain ASGI calls, no network)."""

import asyncio

import pytest

from accreditation_mcp.auth import ApiKeyMiddleware, load_api_key

KEY = "k" * 32


async def _inner(scope, receive, send):
    await send({"type": "http.response.start", "status": 200, "headers": []})
    await send({"type": "http.response.body", "body": b"inner"})


def call(headers=None, path="/mcp", method="POST", key=KEY):
    sent = []

    async def send(msg):
        sent.append(msg)

    async def receive():
        return {"type": "http.request"}

    scope = {"type": "http", "path": path, "method": method, "headers": headers or []}
    asyncio.run(ApiKeyMiddleware(_inner, key)(scope, receive, send))
    return sent[0]["status"], b"".join(m.get("body", b"") for m in sent[1:])


def test_missing_key_rejected():
    assert call()[0] == 401


def test_wrong_key_rejected():
    assert call([(b"authorization", b"Bearer " + b"x" * 32)])[0] == 401
    assert call([(b"x-api-key", b"nope")])[0] == 401


def test_bearer_and_header_accepted():
    assert call([(b"authorization", b"Bearer " + KEY.encode())]) == (200, b"inner")
    assert call([(b"authorization", b"bearer " + KEY.encode())])[0] == 200
    assert call([(b"x-api-key", KEY.encode())])[0] == 200


def test_health_is_open_and_does_not_reach_app():
    assert call(path="/health", method="GET") == (200, b"ok")


def test_options_without_key_rejected():
    assert call(method="OPTIONS")[0] == 401


def test_load_key(monkeypatch, tmp_path):
    monkeypatch.delenv("ACCREDITATION_MCP_API_KEY", raising=False)
    monkeypatch.delenv("ACCREDITATION_MCP_API_KEY_FILE", raising=False)
    assert load_api_key() is None
    monkeypatch.setenv("ACCREDITATION_MCP_API_KEY", "short")
    with pytest.raises(ValueError):
        load_api_key()
    f = tmp_path / "key.txt"
    f.write_text(KEY + "\n")
    monkeypatch.delenv("ACCREDITATION_MCP_API_KEY")
    monkeypatch.setenv("ACCREDITATION_MCP_API_KEY_FILE", str(f))
    assert load_api_key() == KEY
