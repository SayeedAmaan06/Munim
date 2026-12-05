"""The ``munim-mcp`` command: start the server over stdio (the default) or Streamable HTTP.

On stdio, stdout is the protocol channel: nothing else is ever printed there. Logs go to stderr.
"""

from __future__ import annotations

import argparse
import ipaddress
import logging
import os
import sys
from collections.abc import Sequence
from pathlib import Path
from typing import Any, Final
from urllib.parse import urlsplit

import anyio
import platformdirs
import uvicorn
from mcp.server import Server
from mcp.server.stdio import stdio_server

from munim.constants import DEFAULT_TALLY_URL, DISTRIBUTION, PRODUCT, STATE_DIR_ENV, STATE_DIR_NAME
from munim.protocols import Settings
from munim.server import build_server, server_version
from munim.server_http import http_app, loopback_host

logger = logging.getLogger("munim.cli")

DEFAULT_HOST: Final = "127.0.0.1"
DEFAULT_PORT: Final = 8765
MAX_PORT: Final = 65535
HTTP_CONCURRENCY: Final = 32
HTTP_KEEP_ALIVE_SECONDS: Final = 5


def cli_parser() -> argparse.ArgumentParser:
    """The command's parser. Its flags are part of the public surface."""
    parser = argparse.ArgumentParser(
        prog=DISTRIBUTION,
        description=f"{PRODUCT}: a read-only MCP server over Tally books and GST files.",
    )
    parser.add_argument("--transport", choices=("stdio", "http"), default="stdio", help="default: stdio")
    parser.add_argument("--host", default=DEFAULT_HOST, help="loopback address for http (default: 127.0.0.1)")
    parser.add_argument("--port", type=int, default=DEFAULT_PORT, help="port for http")
    parser.add_argument(
        "--books-root",
        action="append",
        default=[],
        metavar="DIR",
        help="a folder that export folders may be read from; repeat for more",
    )
    parser.add_argument("--allow-tally", action="store_true", help="allow reading live books from Tally")
    parser.add_argument(
        "--tally-url", default=DEFAULT_TALLY_URL, help="Tally's HTTP server, on this computer"
    )
    parser.add_argument(
        "--allow-remote-tally",
        action="store_true",
        help="allow a --tally-url that is not on this computer",
    )
    parser.add_argument("--privacy", choices=("masked", "full"), default="masked", help="default: masked")
    parser.add_argument(
        "--masked-text",
        choices=("withhold", "scrub"),
        default="withhold",
        help="in masked mode, withhold narrations (default) or return them with known identifiers "
        "replaced, which is best effort",
    )
    parser.add_argument(
        "--state-dir",
        default=None,
        metavar="DIR",
        help=f"where snapshots and the alias key live (default: ${STATE_DIR_ENV}, else the user data dir)",
    )
    parser.add_argument("--version", action="version", version=f"{DISTRIBUTION} {server_version()}")
    return parser


def state_dir(flag: str | None) -> Path:
    """The flag, else the environment variable, else the platform's user data directory."""
    chosen = flag or os.environ.get(STATE_DIR_ENV)
    path = (
        Path(chosen).expanduser()
        if chosen
        else Path(platformdirs.user_data_dir(STATE_DIR_NAME, appauthor=False))
    )
    return path.resolve()


def check_tally_url(url: str, *, allow_remote: bool) -> str:
    """The URL, if it is an http URL on this computer (or anywhere, when allowed). Raises ValueError."""
    parts = urlsplit(url)
    if parts.scheme not in ("http", "https") or not parts.hostname:
        raise ValueError("--tally-url must be an http URL such as http://127.0.0.1:9000")
    if parts.username or parts.password:
        raise ValueError("--tally-url must not carry a user name or password")
    if allow_remote:
        return url
    if parts.scheme != "http":
        raise ValueError("--tally-url must be http on this computer; add --allow-remote-tally otherwise")
    host = parts.hostname
    if host.casefold() != "localhost":
        try:
            loopback = ipaddress.ip_address(host).is_loopback
        except ValueError:
            loopback = False
        if not loopback:
            raise ValueError("--tally-url must be on this computer; add --allow-remote-tally to allow it")
    return url


def settings_from(args: argparse.Namespace) -> Settings:
    tally_url = check_tally_url(args.tally_url, allow_remote=args.allow_remote_tally)
    return Settings(
        state_dir=state_dir(args.state_dir),
        books_roots=tuple(Path(p).resolve() for p in args.books_root),
        tally_url=tally_url,
        allow_tally=args.allow_tally,
        privacy=args.privacy,
        masked_text=args.masked_text,
    )


async def _serve_stdio(server: Server[Any]) -> None:
    async with stdio_server() as (read_stream, write_stream):
        await server.run(read_stream, write_stream, server.create_initialization_options())


def main(argv: Sequence[str] | None = None) -> None:
    """Parse the flags, refuse unsafe ones, and serve until the client goes away."""
    parser = cli_parser()
    args = parser.parse_args(argv)
    try:
        settings = settings_from(args)
        bind = loopback_host(args.host) if args.transport == "http" else args.host
        if args.transport == "http" and not 0 < args.port <= MAX_PORT:
            raise ValueError("--port must be between 1 and 65535")
    except ValueError as error:
        parser.error(str(error))
    logging.basicConfig(stream=sys.stderr, level=logging.WARNING)
    server = build_server(settings)
    if args.transport == "http":
        app = http_app(server, bind, args.port)
        uvicorn.run(
            app,
            host=bind,
            port=args.port,
            log_level="warning",
            access_log=False,
            limit_concurrency=HTTP_CONCURRENCY,
            timeout_keep_alive=HTTP_KEEP_ALIVE_SECONDS,
        )
    else:
        anyio.run(_serve_stdio, server)


if __name__ == "__main__":
    main()
