"""Munim's real server, in process, reached through the MCP SDK's own client.

The agent sees tools only as a model would: the listed name, description and input schema, and
each call's text result. Nothing here reads a tool's Python result model, so the eval follows
whatever shape the server returns. A server can be built with every tool, or with none (the
empty server of the benchmark audit).
"""

from __future__ import annotations

import json
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass
from functools import cache
from pathlib import Path
from typing import Any, Literal

from mcp import Client
from mcp.shared.exceptions import MCPError
from mcp_types import TextContent

from munim.constants import PROTOCOL_REVISION
from munim.protocols import Privacy, Settings
from munim.server import build_server

ToolSet = Literal["all", "empty"]
ENGINE_TOOL = "tds_exceptions"


@dataclass(frozen=True)
class ToolOutcome:
    text: str
    is_error: bool


class ToolHost:
    def __init__(self, client: Client, specs: list[dict[str, Any]]) -> None:
        self._client = client
        self.specs = specs
        self.names = frozenset(spec["name"] for spec in specs)

    async def call(self, name: str, arguments: dict[str, Any]) -> ToolOutcome:
        try:
            result = await self._client.call_tool(name, arguments)
        except MCPError as error:
            # A protocol error (an unknown tool): returned to the model as an error result.
            return ToolOutcome(text=json.dumps({"error": str(error.error.message)}), is_error=True)
        texts = []
        for part in result.content:
            if not isinstance(part, TextContent):
                kind = getattr(part, "type", type(part).__name__)
                raise TypeError(f"tool result holds a block of type {kind}, not text")
            texts.append(part.text)
        text = "".join(texts)
        return ToolOutcome(text=text, is_error=bool(result.is_error))


def server_settings(state_dir: Path, privacy: Privacy, books_root: Path) -> Settings:
    return Settings(state_dir=state_dir, books_roots=(books_root,), privacy=privacy)


@asynccontextmanager
async def open_host(settings: Settings, tools: ToolSet) -> AsyncIterator[ToolHost]:
    server = build_server(settings, () if tools == "empty" else None)
    async with Client(server, mode=PROTOCOL_REVISION) as client:
        listed = (await client.list_tools()).tools
        specs = [
            {"name": t.name, "description": t.description or "", "input_schema": t.input_schema}
            for t in listed
        ]
        yield ToolHost(client, specs)


@cache
def tool_names() -> frozenset[str]:
    """The tools a full server lists on this machine (the audit tools need the private engine)."""
    from munim import registry  # noqa: PLC0415

    return frozenset(tool.doc.name for tool in registry.load_tools())


def engine_available() -> bool:
    return ENGINE_TOOL in tool_names()
