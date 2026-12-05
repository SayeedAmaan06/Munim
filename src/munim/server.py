"""The MCP server: the tool list, the call path and the privacy layer around every tool.

Built on the low-level ``mcp.server.Server`` of the official SDK (2.3), to the 2026-07-28
revision: no session state, the tool list in one fixed order, and every result as structured
content that matches the tool's output schema. Only stdio and Streamable HTTP are served; the
deprecated HTTP+SSE transport, Roots, Sampling and Logging are not used.

A call goes: validate the arguments; resolve the handle into a snapshot; in masked mode
translate aliases back to real values; run the tool on real values with the cursor key set;
mask the result; return it. Whatever fails on the way, the client receives a tool result, a
``ToolError``, or the fixed ``internal_error``: never an exception's text.
"""

from __future__ import annotations

import importlib.metadata
import json
import logging
from collections import OrderedDict
from collections.abc import Callable
from typing import Annotated, Any, Final, TypeVar, get_args, get_origin

import anyio
import anyio.to_thread
import mcp_types as types
from mcp.server import CacheHint, Server, ServerRequestContext
from mcp.shared.exceptions import MCPError
from pydantic import BaseModel, ValidationError

from munim import docs, registry, util
from munim.books import Books
from munim.constants import DISTRIBUTION, PRODUCT, SERVER_NAME
from munim.errors import BAD_INPUT, INTERNAL_ERROR, MunimError
from munim.models import Sensitive, Snapshot, ToolError
from munim.privacy import Masker, cursor_key, load_key, redact_ids
from munim.protocols import Settings, Tool, ToolContext
from munim.server_http import HTTP_PATH, http_app, loopback_host, security_settings
from munim.sources import snapshot as snapshot_store

__all__ = [
    "HTTP_PATH",
    "INTERNAL_MESSAGE",
    "build_server",
    "http_app",
    "input_schema",
    "loopback_host",
    "output_schema",
    "security_settings",
    "server_version",
    "tool_definition",
]

logger = logging.getLogger("munim.server")

AnyTool = Tool[Any, Any]
T = TypeVar("T")
INTERNAL_MESSAGE: Final = "The tool failed unexpectedly. Nothing was changed."
INTERNAL_FIX: Final = f"Retry once; if it fails again, report it to the {PRODUCT} maintainers."
MAX_CACHED_MASKERS: Final = 8
TOOL_LIST_TTL_MS: Final = 60 * 60 * 1000
_STRING_CONSTRAINTS: Final = ("pattern", "minLength", "maxLength", "format")
_NO_SNAPSHOT: Final = ""


def server_version() -> str:
    try:
        return importlib.metadata.version(DISTRIBUTION)
    except importlib.metadata.PackageNotFoundError:
        logger.warning("the %s distribution is not installed; reporting version 0", DISTRIBUTION)
        return "0"


# -- the tool list -------------------------------------------------------------------------


def input_schema(tool: AnyTool) -> dict[str, Any]:
    """The args model's JSON schema, with each parameter's meaning from the ``ToolDoc``.

    The lint reports a parameter the ``ToolDoc`` does not describe; ``tool_definition`` refuses it.
    """
    schema: dict[str, Any] = tool.args_model.model_json_schema()
    props = schema.get("properties", {})
    for name in props:
        if name in tool.doc.params:
            props[name] = {**props[name], "description": tool.doc.params[name]}
    return schema


def output_schema(tool: AnyTool) -> dict[str, Any]:
    """The result model's JSON schema, with no shape rule on a sensitive field.

    A masked value is an alias (or the withheld-text marker), so a pattern or length on a
    sensitive string would make the masked result fail its own schema.
    """
    schema: dict[str, Any] = tool.result_model.model_json_schema(mode="serialization")
    marked: dict[str, set[str]] = {}
    _sensitive_fields(tool.result_model, marked, set())
    for model_name, fields in marked.items():
        target = schema if schema.get("title") == model_name else schema.get("$defs", {}).get(model_name)
        if not isinstance(target, dict):
            continue
        props = target.get("properties", {})
        for field in fields:
            if field in props:
                props[field] = _relax(props[field])
    return schema


def _relax(node: object) -> object:
    if isinstance(node, dict):
        return {k: _relax(v) for k, v in node.items() if k not in _STRING_CONSTRAINTS}
    if isinstance(node, list):
        return [_relax(v) for v in node]
    return node


def _sensitive_fields(
    model: type[BaseModel], marked: dict[str, set[str]], seen: set[type[BaseModel]]
) -> None:
    """Model title -> fields holding a sensitive string. Two models sharing a title are merged."""
    if model in seen:
        return
    seen.add(model)
    fields = marked.setdefault(model.model_config.get("title") or model.__name__, set())
    for name, info in model.model_fields.items():
        nested: list[type[BaseModel]] = []
        if any(isinstance(m, Sensitive) for m in info.metadata) | _marks(info.annotation, nested):
            fields.add(info.alias or name)
        for sub in nested:
            _sensitive_fields(sub, marked, seen)


def _marks(annotation: object, nested: list[type[BaseModel]]) -> bool:
    """Whether an annotation carries a ``Sensitive`` marker; collects nested models on the way."""
    if isinstance(annotation, type) and issubclass(annotation, BaseModel):
        nested.append(annotation)
        return False
    if get_origin(annotation) is Annotated:
        base, *extra = get_args(annotation)
        return _marks(base, nested) | any(isinstance(m, Sensitive) for m in extra)
    found = False
    for arg in get_args(annotation):
        found = _marks(arg, nested) or found
    return found


def tool_definition(tool: AnyTool) -> types.Tool:
    """What a client sees for one tool. The description is ``docs.render`` and nothing else."""
    doc = tool.doc
    missing = sorted(set(tool.args_model.model_fields) - set(doc.params))
    if missing:
        # The server refuses to build rather than list a tool whose description is incomplete.
        raise ValueError(f"tool {doc.name} does not describe its parameters {missing}")
    if doc.tier == "read":
        annotations = types.ToolAnnotations(read_only_hint=True, open_world_hint=False)
    else:
        annotations = types.ToolAnnotations(destructive_hint=False, open_world_hint=False)
    return types.Tool(
        name=doc.name,
        title=doc.title,
        description=docs.render(doc),
        input_schema=input_schema(tool),
        output_schema=output_schema(tool),
        annotations=annotations,
    )


# -- results ---------------------------------------------------------------------------------


def _clean(value: object) -> object:
    """JSON data with any lone surrogate replaced, so the result can always be serialised."""
    if isinstance(value, str):
        return value.encode("utf-8", "replace").decode("utf-8")
    if isinstance(value, list):
        return [_clean(v) for v in value]
    if isinstance(value, dict):
        return {_clean(k): _clean(v) for k, v in value.items()}
    return value


def _result(data: dict[str, Any], *, error: bool) -> types.CallToolResult:
    clean = _clean(data)
    text = json.dumps(clean, ensure_ascii=False, separators=(",", ":"))
    return types.CallToolResult(
        content=[types.TextContent(text=text)], structured_content=clean, is_error=error
    )


def _internal() -> types.CallToolResult:
    internal = ToolError(code=INTERNAL_ERROR, message=INTERNAL_MESSAGE, fix=INTERNAL_FIX)
    return _result(internal.model_dump(mode="json"), error=True)


def _bad_input(error: ValidationError) -> MunimError:
    """A validation failure that names the field, never the value that was sent."""
    first = error.errors(include_url=False, include_input=False)[0]
    field = ".".join(str(part) for part in first["loc"]) or "arguments"
    return MunimError(
        BAD_INPUT,
        f"Argument '{field}' is invalid: {first['msg']}.",
        "Correct that argument as the tool's input schema describes, then call again.",
    )


def _validate(tool: AnyTool, arguments: object) -> BaseModel:
    try:
        args: BaseModel = tool.args_model.model_validate(arguments)
    except ValidationError as error:
        raise _bad_input(error) from None
    return args


def _snapshot_in(result: BaseModel) -> Snapshot | None:
    """A snapshot a result carries at its top level (``books_open`` returns one)."""
    if isinstance(result, Snapshot):
        return result
    return next((v for v in result.__dict__.values() if isinstance(v, Snapshot)), None)


async def _off_loop(func: Callable[..., T], *args: Any) -> T:
    """Disk and CPU work runs in a worker thread, so one large book never stalls other calls."""
    return await anyio.to_thread.run_sync(func, *args)


# -- the call path ---------------------------------------------------------------------------


class _Runtime:
    """The state of one server process: settings, tools, the key and a few cached maskers.

    A masker is built once per snapshot (keyed by its content hash) and never changes, so it is
    shared by concurrent calls. Builds are serialised by a lock so one hash is never built twice.
    """

    def __init__(self, settings: Settings, tools: tuple[AnyTool, ...]) -> None:
        self.settings = settings
        self.tools = {tool.doc.name: tool for tool in tools}
        self.masked = settings.privacy == "masked"
        self._key: bytes | None = None
        self._lock = anyio.Lock()
        self._maskers: OrderedDict[str, Masker] = OrderedDict()

    async def key(self) -> bytes:
        async with self._lock:
            if self._key is None:
                self._key = await _off_loop(load_key, self.settings.state_dir)
            return self._key

    async def masker(self, snapshot: Snapshot | None, books: Books | None) -> Masker:
        """The masker for a snapshot, learned from its books once and kept for a while."""
        if not self.masked:
            return Masker("full")
        key = await self.key()
        name = snapshot.content_hash if snapshot is not None else _NO_SNAPSHOT
        async with self._lock:
            cached = self._maskers.get(name)
            if cached is None:
                cached = await _off_loop(Masker, "masked", key, books, self.settings.masked_text)
                self._maskers[name] = cached
                while len(self._maskers) > MAX_CACHED_MASKERS:
                    self._maskers.popitem(last=False)
            self._maskers.move_to_end(name)
            return cached

    async def call(self, name: str, arguments: dict[str, Any]) -> types.CallToolResult:
        tool = self.tools.get(name)
        if tool is None:
            raise MCPError(code=types.INVALID_PARAMS, message="Unknown tool.")
        try:
            return await self._call(tool, arguments)
        except Exception as error:
            # The text of an unexpected exception can quote the books: log its type only.
            logger.error("tool %s raised %s", name, type(error).__name__)
            return _internal()

    async def _call(self, tool: AnyTool, arguments: dict[str, Any]) -> types.CallToolResult:
        masker: Masker | None = None
        try:
            args = _validate(tool, arguments)
            secret = await self.key()  # both modes: the cursor key derives from it
            context = ToolContext(settings=self.settings)
            if tool.needs_snapshot:
                snap, books = await _off_loop(
                    snapshot_store.get, str(getattr(args, "handle", "")), self.settings
                )
                context = ToolContext(settings=self.settings, snapshot=snap, books=books)
                if self.masked and tool.masks_result:
                    masker = await self.masker(snap, books)
                    raw = await _off_loop(masker.unmask, args.model_dump(mode="json"))
                    args = _validate(tool, raw)
            result = await self._run(tool, context, args, cursor_key(secret))
            data = await self._mask(tool, result, masker)
            return _result(data, error=False)
        except MunimError as error:
            return _result(await self._error(tool, error, masker), error=True)

    @staticmethod
    async def _run(tool: AnyTool, context: ToolContext, args: BaseModel, key: bytes) -> BaseModel:
        token = util.CURSOR_KEY.set(key)
        try:
            result: BaseModel = await tool.run(context, args)
        finally:
            util.CURSOR_KEY.reset(token)
        expected = isinstance(result, tool.result_model)
        if not expected:
            raise TypeError("the tool returned the wrong result type")
        return result

    async def _mask(self, tool: AnyTool, result: BaseModel, masker: Masker | None) -> dict[str, Any]:
        if not self.masked or not tool.masks_result:
            return result.model_dump(mode="json", by_alias=True)
        chosen = masker or await self._result_masker(result)
        return await _off_loop(chosen.mask_result, result)

    async def _result_masker(self, result: BaseModel) -> Masker:
        """For a tool without a snapshot: the masker of a snapshot its result names, if readable."""
        found = _snapshot_in(result)
        if found is None:
            return await self.masker(None, None)
        try:
            snap, books = await _off_loop(snapshot_store.get, found.handle, self.settings)
        except MunimError as error:
            # Still masked: marked fields are aliased and the net runs; only names are missing.
            logger.warning("could not read a snapshot for masking: %s", error.code)
            return await self.masker(None, None)
        return await self.masker(snap, books)

    async def _error(self, tool: AnyTool, error: MunimError, masker: Masker | None) -> dict[str, Any]:
        """The error as data. In masked mode its text is scrubbed, with no key if none loads."""
        data = error.to_model()
        if not self.masked or not tool.masks_result:
            return data.model_dump(mode="json")
        if masker is None and self._key is not None:
            masker = await self.masker(None, None)
        if masker is not None:
            return masker.mask_error(data)
        return {"code": data.code, "message": redact_ids(data.message), "fix": redact_ids(data.fix)}


def build_server(settings: Settings, tools: tuple[AnyTool, ...] | None = None) -> Server[Any]:
    """The MCP server over these tools (default: every tool the registry finds), in order."""
    chosen = registry.load_tools() if tools is None else tools
    listing = tuple(tool_definition(tool) for tool in chosen)
    schemas = {tool.name: tool.input_schema for tool in listing}
    runtime = _Runtime(settings, chosen)

    async def list_tools(
        ctx: ServerRequestContext[Any], params: types.PaginatedRequestParams | None
    ) -> types.ListToolsResult:
        return types.ListToolsResult(tools=[tool.model_copy(deep=True) for tool in listing])

    async def call_tool(
        ctx: ServerRequestContext[Any], params: types.CallToolRequestParams
    ) -> types.CallToolResult:
        return await runtime.call(params.name, dict(params.arguments or {}))

    server: Server[Any] = Server(
        SERVER_NAME,
        version=server_version(),
        cache_hints={"tools/list": CacheHint(ttl_ms=TOOL_LIST_TTL_MS, scope="public")},
        get_tool_input_schema=schemas.get,
        on_list_tools=list_tools,
        on_call_tool=call_tool,
    )
    # The SDK wraps every request in an OpenTelemetry span by default. This server sends no
    # telemetry, so the span is dropped.
    server.middleware = []
    return server
