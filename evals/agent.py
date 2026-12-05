"""The agent loop: ask the model, run the tools it calls, stop at an answer or a limit.

The loop is the same for every arm. An arm without tools offers none; a tool call the server
does not know (or any call in an arm without a server) comes back as an error result, exactly as
the MCP server reports an unknown tool. Every model call and tool call is recorded as a Kasauti
trace event: tokens on model calls, the tool's name and arguments on tool calls.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any

from evals.answers import extract_answer
from evals.clients import Message, ModelClient, Request, ToolCall, Turn
from evals.config import LIMITS, Limits
from evals.toolhost import ToolHost, ToolOutcome

UNKNOWN_TOOL = ToolOutcome(text=json.dumps({"error": "Unknown tool."}), is_error=True)
OVER_LIMIT = ToolOutcome(
    text=json.dumps({"error": "The tool-call limit for this task is reached."}), is_error=True
)
CUT_MARK = "\n[cut: the result was longer than the eval's limit]"


@dataclass(frozen=True)
class Outcome:
    answer: str | None
    status: str  # answered, no_answer_line, refusal, max_tokens or step_limit
    trace: list[dict[str, Any]]


def _llm_event(turn: Turn, number: int, limits: Limits) -> dict[str, Any]:
    usage = turn.usage
    return {
        "kind": "llm_call",
        "name": "messages.create",
        "args": {"turn": number},
        "text": turn.text[: limits.max_reply_chars_in_trace],
        "attrs": {
            "provider": turn.provider,
            "response_model": turn.model,
            "finish_reasons": [turn.stop_reason],
            "input_tokens": usage.input_tokens,
            "output_tokens": usage.output_tokens,
            "cache_read_tokens": usage.cache_read_tokens,
            "gen_ai.usage.cache_write.input_tokens": usage.cache_write_tokens,
        },
    }


def _tool_event(call: ToolCall, outcome: ToolOutcome, cut: bool, executed: bool) -> dict[str, Any]:
    return {
        "kind": "tool_call",
        "name": call.name,
        "args": call.arguments,
        "attrs": {
            "call_id": call.id,
            "executed": executed,
            "is_error": outcome.is_error,
            "result_chars": len(outcome.text),
            "cut": cut,
        },
    }


async def _run_call(host: ToolHost | None, call: ToolCall, used: int, limits: Limits) -> ToolOutcome:
    if used >= limits.max_tool_calls:
        return OVER_LIMIT
    if host is None or call.name not in host.names:
        return UNKNOWN_TOOL
    return await host.call(call.name, call.arguments)


async def _tools(
    turn: Turn, host: ToolHost | None, used: int, limits: Limits
) -> tuple[Message, list[dict[str, Any]]]:
    results, events = [], []
    for offset, call in enumerate(turn.tool_calls):
        outcome = await _run_call(host, call, used + offset, limits)
        cut = len(outcome.text) > limits.max_tool_result_chars
        text = outcome.text[: limits.max_tool_result_chars] + (CUT_MARK if cut else "")
        executed = outcome is not OVER_LIMIT and outcome is not UNKNOWN_TOOL
        events.append(_tool_event(call, outcome, cut, executed))
        results.append(
            {"type": "tool_result", "tool_use_id": call.id, "content": text, "is_error": outcome.is_error}
        )
    return {"role": "user", "content": results}, events


def _finish(turn: Turn) -> tuple[str | None, str]:
    answer = extract_answer(turn.text)
    if turn.stop_reason in ("refusal", "max_tokens"):
        return answer, turn.stop_reason
    return answer, "answered" if answer is not None else "no_answer_line"


def _measured_input(turn: Turn) -> int:
    u = turn.usage
    return u.input_tokens + u.cache_read_tokens + u.cache_write_tokens


def _added_chars(reply: Message) -> int:
    return sum(len(str(block["content"])) for block in reply["content"])


async def run_agent(
    client: ModelClient,
    host: ToolHost | None,
    system: str,
    prompt: str,
    limits: Limits = LIMITS,
) -> Outcome:
    messages: list[Message] = [{"role": "user", "content": prompt}]
    tools = host.specs if host is not None else []
    trace: list[dict[str, Any]] = []
    used, spent = 0, 0
    projected = len(system) + len(json.dumps(tools)) + len(prompt)
    for number in range(limits.max_turns):
        if spent + projected > limits.max_input_tokens_per_case:
            return Outcome(answer=None, status="budget", trace=trace)
        turn = await client.turn(Request(system=system, tools=tools, messages=list(messages)))
        spent += max(projected, _measured_input(turn))
        trace.append(_llm_event(turn, number, limits))
        messages.append({"role": "assistant", "content": turn.content})
        if not turn.tool_calls or turn.stop_reason == "max_tokens":
            # A reply cut at max_tokens may hold a truncated tool call: it is never run.
            answer, status = _finish(turn)
            return Outcome(answer=answer, status=status, trace=trace)
        reply, events = await _tools(turn, host, used, limits)
        used += len(turn.tool_calls)
        trace.extend(events)
        messages.append(reply)
        projected = _measured_input(turn) + turn.usage.output_tokens + _added_chars(reply)
    return Outcome(answer=None, status="step_limit", trace=trace)
