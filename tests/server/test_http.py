"""End to end over Streamable HTTP on a loopback port, and the DNS-rebinding guard."""

from __future__ import annotations

import socket
import threading
import time
from collections.abc import Iterator
from pathlib import Path

import httpx
import pytest
import uvicorn
from mcp import Client

from munim.constants import ALIAS_PREFIX, PROTOCOL_REVISION
from munim.protocols import Settings
from munim.server import HTTP_PATH, build_server, http_app, security_settings
from tests.server import fakes
from tests.server.fakes import FAKE_TOOLS, PARTY, SNAPSHOT

BODY = {"jsonrpc": "2.0", "id": 1, "method": "tools/list", "params": {}}


@pytest.fixture
def base_url(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[str]:
    """A real server on a loopback port, run in its own thread and event loop.

    The test binds the socket itself and hands it to uvicorn, so the port is known before the app
    (whose Host check names the port) is built, with no probe-then-bind race.
    """
    fakes.patch_store(monkeypatch)
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    sock.bind(("127.0.0.1", 0))
    port: int = sock.getsockname()[1]
    app = http_app(build_server(Settings(state_dir=tmp_path / "state"), FAKE_TOOLS), "127.0.0.1", port)
    server = uvicorn.Server(uvicorn.Config(app, log_level="warning"))
    thread = threading.Thread(target=server.run, kwargs={"sockets": [sock]}, daemon=True)
    thread.start()
    deadline = time.monotonic() + 15
    while not server.started:
        if time.monotonic() > deadline or not thread.is_alive():
            raise RuntimeError("the HTTP server did not start")
        time.sleep(0.05)
    yield f"http://127.0.0.1:{port}"
    server.should_exit = True
    thread.join(timeout=15)
    sock.close()
    assert not thread.is_alive(), "the HTTP server did not stop"


async def test_client_completes_a_call_over_streamable_http(base_url: str) -> None:
    async with Client(f"{base_url}{HTTP_PATH}") as client:
        assert client.protocol_version == PROTOCOL_REVISION
        tools = await client.list_tools()
        result = await client.call_tool("voucher_get", {"handle": SNAPSHOT.handle, "voucher_number": "PY-1"})
    assert tools.tools[0].name == "books_open"
    assert result.structured_content["party"].startswith(ALIAS_PREFIX)
    assert PARTY not in result.content[0].text


async def _post(base_url: str, headers: dict[str, str]) -> httpx.Response:
    async with httpx.AsyncClient() as http:
        return await http.post(
            f"{base_url}{HTTP_PATH}",
            json=BODY,
            headers={"accept": "application/json, text/event-stream", **headers},
        )


async def test_a_foreign_host_header_is_refused(base_url: str) -> None:
    response = await _post(base_url, {"host": "evil.example.com"})
    assert response.status_code == 421


async def test_any_origin_header_is_refused(base_url: str) -> None:
    for origin in ("http://evil.example.com", "http://localhost:3000", base_url):
        response = await _post(base_url, {"origin": origin})
        assert response.status_code == 403, origin


def test_http_app_refuses_a_non_loopback_host() -> None:
    with pytest.raises(ValueError, match="loopback"):
        http_app(build_server(Settings(state_dir=Path()), FAKE_TOOLS), "0.0.0.0", 8000)  # noqa: S104


async def test_sdk_wildcard_port_weakness_is_not_reachable(base_url: str) -> None:
    port = base_url.rsplit(":", 1)[1]
    for host in ("localhost:x.evil.com", f"localhost:{port}.evil.com", "127.0.0.1", "127.0.0.1:1"):
        assert (await _post(base_url, {"host": host})).status_code == 421, host
    origin = await _post(base_url, {"origin": "http://localhost:1.evil.com"})
    assert origin.status_code == 403


async def test_get_and_delete_are_refused_at_once(base_url: str) -> None:
    async with httpx.AsyncClient(timeout=5) as http:
        get = await http.get(f"{base_url}{HTTP_PATH}", headers={"accept": "text/event-stream"})
        delete = await http.delete(f"{base_url}{HTTP_PATH}")
    assert get.status_code == 405 and delete.status_code == 405


def test_other_loopback_addresses_get_exact_host_checks() -> None:
    """The SDK turns its guard on only for three exact hosts; ours is always on."""
    settings = security_settings("127.0.0.2", 8123)
    assert settings.enable_dns_rebinding_protection
    assert settings.allowed_hosts == ["127.0.0.2:8123", "localhost:8123"]
    assert settings.allowed_origins == []
    assert security_settings("::1", 9).allowed_hosts == ["[::1]:9", "localhost:9"]
