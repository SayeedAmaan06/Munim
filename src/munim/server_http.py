"""Streamable HTTP for the server: loopback only, guarded against DNS rebinding and web pages.

v0.1 has no authentication: any process of any user on this computer can reach the port, so stdio
is the recommended transport (ruling R28).
"""

from __future__ import annotations

import ipaddress
from typing import Any, Final

from mcp.server import Server
from mcp.server.transport_security import TransportSecuritySettings
from starlette.responses import Response
from starlette.types import ASGIApp, Receive, Scope, Send

HTTP_PATH: Final = "/mcp"


def loopback_host(host: str) -> str:
    """The address to bind for ``host``, which must be a loopback address. Raises ValueError.

    v0.1 has no authentication, so the HTTP transport serves this computer only.
    """
    if host.strip().casefold() == "localhost":
        return "127.0.0.1"
    try:
        address = ipaddress.ip_address(host.strip().strip("[]"))
    except ValueError:
        raise ValueError(f"{host!r} is not an IP address or localhost") from None
    if not address.is_loopback:
        raise ValueError(f"{host!r} is not a loopback address; v0.1 serves this computer only")
    return str(address)


class _PostOnly:
    """Answers anything but POST with 405: in stateless mode no GET stream is ever needed."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] == "http" and scope["method"] != "POST":
            await Response("Method Not Allowed", status_code=405, headers={"Allow": "POST"})(
                scope, receive, send
            )
            return
        await self.app(scope, receive, send)


def security_settings(bind: str, port: int) -> TransportSecuritySettings:
    """Exact Host values for this address and port, and no allowed Origin at all.

    Exact entries avoid the SDK's wildcard-port matching, which accepts ``localhost:x.evil.com``.
    An empty Origin list refuses every request a web page can make, including from another
    localhost port, which the SDK's automatic list would allow.
    """
    literal = f"[{bind}]" if ":" in bind else bind
    hosts = sorted({f"{literal}:{port}", f"localhost:{port}"})
    return TransportSecuritySettings(
        enable_dns_rebinding_protection=True, allowed_hosts=hosts, allowed_origins=[]
    )


def http_app(server: Server[Any], host: str, port: int) -> ASGIApp:
    """The Streamable HTTP app for a loopback address, guarded against DNS rebinding.

    There is no authentication: any process of any user on this computer can reach the port.
    """
    bind = loopback_host(host)
    app = server.streamable_http_app(
        streamable_http_path=HTTP_PATH,
        stateless_http=True,
        json_response=True,
        transport_security=security_settings(bind, port),
        host=bind,
    )
    return _PostOnly(app)
