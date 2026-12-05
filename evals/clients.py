"""Model clients behind one small interface: the real Anthropic client and a scripted one.

``AnthropicClient`` calls the Messages API through the official ``anthropic`` SDK, with tool use
and prompt caching of the stable prefix: a cache breakpoint on the system prompt (which, in the
API's render order, comes after the tool list and so caches both), and the request's automatic
breakpoint for the growing conversation. Both arms send the same breakpoints. It runs only when
``MUNIM_EVAL_CONFIRMED`` is ``1``, which the runner sets after ``--yes``: a real run spends money.

``ScriptedClient`` replays a fixed sequence of tool calls and a final answer, so the whole
pipeline (server, agent loop, Kasauti, scoring, report) runs with no network. Its token counts
are synthetic (characters / 4) and are labelled as such wherever they are shown.
"""

from __future__ import annotations

import json
import os
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Protocol

from evals.config import ENV_API_KEY, ENV_CONFIRMED, LIMITS, Limits, RunSettings
from evals.prompt import HANDLE_LINE

Message = dict[str, Any]


@dataclass(frozen=True)
class ToolCall:
    id: str
    name: str
    arguments: dict[str, Any]


@dataclass(frozen=True)
class Usage:
    input_tokens: int = 0
    output_tokens: int = 0
    cache_read_tokens: int = 0
    cache_write_tokens: int = 0


@dataclass(frozen=True)
class Turn:
    """One model reply. ``content`` is what goes back into the conversation, unchanged."""

    text: str
    tool_calls: tuple[ToolCall, ...]
    stop_reason: str
    usage: Usage
    content: list[Any]
    provider: str
    model: str


@dataclass(frozen=True)
class Request:
    system: str
    tools: list[dict[str, Any]]
    messages: list[Message]


class ModelClient(Protocol):
    async def turn(self, request: Request) -> Turn: ...

    async def aclose(self) -> None: ...


class NotConfirmedError(RuntimeError):
    """A real model call was attempted without the runner's explicit confirmation."""


# -- the Anthropic client --------------------------------------------------------------------------


class AnthropicClient:
    def __init__(self, settings: RunSettings, limits: Limits = LIMITS) -> None:
        if os.environ.get(ENV_CONFIRMED) != "1":
            raise NotConfirmedError("a real model run needs `python -m evals.run --yes`; it spends money")
        key = os.environ.get(ENV_API_KEY)
        if not key:
            raise NotConfirmedError(f"{ENV_API_KEY} is not set")
        from anthropic import AsyncAnthropic  # noqa: PLC0415 - only the real run needs the SDK

        self._client = AsyncAnthropic(
            api_key=key, max_retries=limits.api_max_retries, timeout=limits.api_timeout_s
        )
        self._settings = settings
        self._limits = limits

    async def turn(self, request: Request) -> Turn:
        kwargs: dict[str, Any] = {
            "model": self._settings.model,
            "max_tokens": self._limits.max_output_tokens,
            "system": [{"type": "text", "text": request.system, "cache_control": {"type": "ephemeral"}}],
            "messages": request.messages,
            "output_config": {"effort": self._settings.effort},
            "cache_control": {"type": "ephemeral"},
        }
        if request.tools:
            kwargs["tools"] = request.tools
        response = await self._client.messages.create(**kwargs)
        return _turn_from(response, self._settings.model)

    async def aclose(self) -> None:
        await self._client.close()


def _turn_from(response: Any, model: str) -> Turn:
    texts, calls = [], []
    for block in response.content:
        if block.type == "text":
            texts.append(block.text)
        elif block.type == "tool_use":
            calls.append(ToolCall(id=block.id, name=block.name, arguments=dict(block.input)))
    usage = response.usage
    if usage is None or usage.input_tokens is None or usage.output_tokens is None:
        raise ValueError("the reply carries no usage counts")
    if not getattr(response, "model", None):
        raise ValueError("the reply does not name the model that served it")
    return Turn(
        text="\n".join(texts),
        tool_calls=tuple(calls),
        stop_reason=str(response.stop_reason),
        usage=Usage(
            input_tokens=int(usage.input_tokens or 0),
            output_tokens=int(usage.output_tokens or 0),
            cache_read_tokens=int(getattr(usage, "cache_read_input_tokens", 0) or 0),
            cache_write_tokens=int(getattr(usage, "cache_creation_input_tokens", 0) or 0),
        ),
        content=list(response.content),
        provider="anthropic",
        model=str(response.model),
    )


# -- the scripted client ---------------------------------------------------------------------------

HANDLE = "{handle}"
_HANDLE_RE = re.compile(re.escape(HANDLE_LINE) + r"(\S+)")


@dataclass(frozen=True)
class Script:
    """Steps per question. A step is ``{"call": name, "args": {...}}`` or ``{"answer": text}``.

    With ``grounded`` set, the client answers ``not shown`` instead of its scripted answer when
    any tool call it made failed: it stands in for an agent that answers only from evidence.
    """

    steps: Mapping[str, Sequence[Mapping[str, Any]]]
    grounded: bool = True
    fallback: Sequence[Mapping[str, Any]] = field(default_factory=lambda: ({"answer": "not shown"},))

    @classmethod
    def load(cls, path: Path) -> Script:
        raw = json.loads(path.read_text(encoding="utf-8"))
        return cls(steps=raw["steps"], grounded=bool(raw.get("grounded", True)))

    def dump(self, path: Path) -> None:
        body = {"grounded": self.grounded, "steps": self.steps}
        path.write_text(json.dumps(body, ensure_ascii=False, indent=1) + "\n", encoding="utf-8", newline="\n")


def _tool_results(messages: Sequence[Message]) -> list[Mapping[str, Any]]:
    return [
        block
        for m in messages
        if m["role"] == "user" and isinstance(m["content"], list)
        for block in m["content"]
        if isinstance(block, Mapping) and block.get("type") == "tool_result"
    ]


def _fill(value: Any, handle: str) -> Any:
    if isinstance(value, str):
        return value.replace(HANDLE, handle)
    if isinstance(value, Mapping):
        return {k: _fill(v, handle) for k, v in value.items()}
    return value


class ScriptedClient:
    def __init__(self, script: Script, question: str) -> None:
        self._steps = list(script.steps.get(question, script.fallback))
        self._grounded = script.grounded

    def _reply(self, request: Request) -> tuple[str, tuple[ToolCall, ...]]:
        done = sum(1 for m in request.messages if m["role"] == "assistant")
        results = _tool_results(request.messages)
        step = self._steps[min(done, len(self._steps) - 1)]
        if "answer" in step:
            failed = any(r.get("is_error") for r in results)
            answer = "not shown" if self._grounded and failed else str(step["answer"])
            return f"From the books.\nANSWER: {answer}", ()
        first = str(request.messages[0]["content"]) if request.messages else ""
        found = _HANDLE_RE.search(first)
        handle = found.group(1) if found else ""
        call = ToolCall(
            id=f"call_{done}", name=str(step["call"]), arguments=_fill(step.get("args", {}), handle)
        )
        return "", (call,)

    async def turn(self, request: Request) -> Turn:
        text, calls = self._reply(request)
        sent = (
            len(request.system)
            + len(json.dumps(request.tools))
            + len(json.dumps(request.messages, default=str))
        )
        content: list[Any] = [{"type": "text", "text": text}] if text else []
        content += [{"type": "tool_use", "id": c.id, "name": c.name, "input": c.arguments} for c in calls]
        return Turn(
            text=text,
            tool_calls=calls,
            stop_reason="tool_use" if calls else "end_turn",
            usage=Usage(input_tokens=sent // 4, output_tokens=len(json.dumps(content)) // 4),
            content=content,
            provider="scripted",
            model="scripted",
        )

    async def aclose(self) -> None:
        return None


def make_client(settings: RunSettings, question: str) -> ModelClient:
    path = settings.scripted_path
    if path is None:
        return AnthropicClient(settings)
    return ScriptedClient(Script.load(path), question)
