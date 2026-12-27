"""HTTP start-up rules, and one real MCP request through the whole app (no network)."""

import asyncio
import json

import pytest

from accreditation_mcp import server

KEY = "k" * 32


@pytest.fixture
def start(monkeypatch):
    """Run main() with uvicorn replaced; returns the settings it would serve with."""
    import uvicorn

    served = {}
    monkeypatch.setattr(uvicorn, "run", lambda app, **kw: served.update(kw))
    monkeypatch.setattr(server, "build_http_app", lambda *a: None)
    for name in ("ROOT", "API_KEY", "API_KEY_FILE", "ALLOWED_HOSTS"):
        monkeypatch.delenv(f"ACCREDITATION_MCP_{name}", raising=False)

    def run(*args):
        monkeypatch.setattr("sys.argv", ["accreditation-mcp", "--http", *args])
        server.main()
        return served

    return run


def test_refuses_without_root(start):
    with pytest.raises(SystemExit, match="ACCREDITATION_MCP_ROOT"):
        start()


def test_no_root_flag_allows_it(start):
    assert start("--no-root")["host"] == "127.0.0.1"


def test_starts_with_root(start, monkeypatch, tmp_path):
    monkeypatch.setenv("ACCREDITATION_MCP_ROOT", str(tmp_path))
    assert start("--port", "9000")["port"] == 9000


def test_root_must_be_a_folder(start, monkeypatch, tmp_path):
    monkeypatch.setenv("ACCREDITATION_MCP_ROOT", str(tmp_path / "missing"))
    with pytest.raises(SystemExit, match="not a folder"):
        start()


def test_public_address_still_needs_key(start, monkeypatch, tmp_path):
    monkeypatch.setenv("ACCREDITATION_MCP_ROOT", str(tmp_path))
    with pytest.raises(SystemExit, match="without a login"):
        start("--host", "0.0.0.0")


def test_login_and_host_check_end_to_end():
    app = server.build_http_app("127.0.0.1", KEY, ["nba.example.edu"])
    body = json.dumps(
        {
            "jsonrpc": "2.0",
            "id": 1,
            "method": "initialize",
            "params": {
                "protocolVersion": "2025-03-26",
                "capabilities": {},
                "clientInfo": {"name": "test", "version": "1"},
            },
        }
    ).encode()

    async def post(host, key):
        sent, pending = [], [{"type": "http.request", "body": body, "more_body": False}]

        async def receive():
            if pending:
                return pending.pop()
            await asyncio.Event().wait()

        async def send(message):
            sent.append(message)

        headers = {
            "host": host,
            "authorization": f"Bearer {key}",
            "content-type": "application/json",
            "accept": "application/json, text/event-stream",
        }
        scope = {
            "type": "http",
            "asgi": {"version": "3.0"},
            "http_version": "1.1",
            "method": "POST",
            "scheme": "http",
            "path": "/mcp",
            "raw_path": b"/mcp",
            "query_string": b"",
            "root_path": "",
            "headers": [(k.encode(), v.encode()) for k, v in headers.items()],
            "client": ("127.0.0.1", 1),
            "server": ("127.0.0.1", 80),
        }
        await asyncio.wait_for(app(scope, receive, send), 20)
        return sent[0]["status"]

    async def run():
        inner = app.app
        async with inner.router.lifespan_context(inner):
            return [await post("nba.example.edu", KEY), await post("nba.example.edu", "bad"), await post("evil.com", KEY)]

    assert asyncio.run(run()) == [200, 401, 421]
