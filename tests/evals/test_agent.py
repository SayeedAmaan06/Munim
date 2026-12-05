"""The agent loop, the model clients, the settings and the check, one piece at a time."""

from __future__ import annotations

import json
import sys
import types
from pathlib import Path
from typing import Any, cast

import pytest
from evals.clients import Request, Script, ScriptedClient, ToolCall, Turn, Usage
from evals.config import Limits, RunSettings
from evals.prompt import HANDLE_LINE
from evals.toolhost import ToolHost, ToolOutcome, open_host, server_settings
from kasauti.models import Case, CaseOutput

from evals import agent, arms, clients, config, scoring, scripts
from tests.evals.conftest import cases, clean_env


def _turn(text: str = "", calls: tuple[ToolCall, ...] = (), stop: str = "end_turn", tokens: int = 10) -> Turn:
    return Turn(
        text=text,
        tool_calls=calls,
        stop_reason=stop,
        usage=Usage(input_tokens=tokens, output_tokens=5, cache_read_tokens=2),
        content=[{"type": "text", "text": text}],
        provider="fake",
        model="fake",
    )


class FakeClient:
    def __init__(self, turns: list[Turn]) -> None:
        self.turns = turns
        self.requests: list[Request] = []

    async def turn(self, request: Request) -> Turn:
        self.requests.append(request)
        return self.turns[min(len(self.requests) - 1, len(self.turns) - 1)]

    async def aclose(self) -> None:
        return None


class FakeHost:
    def __init__(self, text: str = "{}") -> None:
        self.names = frozenset({"ledger_search"})
        self.specs = [{"name": "ledger_search", "description": "d", "input_schema": {"type": "object"}}]
        self.text = text

    async def call(self, name: str, arguments: dict[str, Any]) -> ToolOutcome:
        return ToolOutcome(text=self.text, is_error=False)


CALL = ToolCall(id="c1", name="ledger_search", arguments={"handle": "h"})


async def _run(
    turns: list[Turn], host: Any = None, limits: Limits = config.LIMITS
) -> tuple[agent.Outcome, FakeClient]:
    client = FakeClient(turns)
    outcome = await agent.run_agent(client, cast("ToolHost | None", host), "system", "prompt", limits)
    return outcome, client


async def test_an_answer_line_ends_the_loop() -> None:
    outcome, client = await _run([_turn("thinking\nANSWER: 12.00")])
    assert (outcome.answer, outcome.status) == ("12.00", "answered")
    event = outcome.trace[0]
    assert event["kind"] == "llm_call" and event["attrs"]["input_tokens"] == 10
    assert event["attrs"]["cache_read_tokens"] == 2 and client.requests[0].tools == []


async def test_no_answer_line_refusal_and_max_tokens_are_recorded() -> None:
    assert (await _run([_turn("I cannot tell.")]))[0].status == "no_answer_line"
    assert (await _run([_turn("", stop="refusal")]))[0].status == "refusal"
    assert (await _run([_turn("ANSWER: 1", stop="max_tokens")]))[0].status == "max_tokens"


async def test_the_step_limit_stops_a_looping_agent() -> None:
    outcome, client = await _run([_turn(calls=(CALL,), stop="tool_use")], FakeHost(), Limits(max_turns=3))
    assert outcome.status == "step_limit" and outcome.answer is None
    assert len(client.requests) == 3
    assert [e["kind"] for e in outcome.trace].count("tool_call") == 3


async def test_calls_beyond_the_tool_limit_do_not_run() -> None:
    two = (CALL, ToolCall(id="c2", name="ledger_search", arguments={}))
    outcome, client = await _run(
        [_turn(calls=two, stop="tool_use"), _turn("ANSWER: none")], FakeHost(), Limits(max_tool_calls=1)
    )
    results = client.requests[1].messages[-1]["content"]
    assert [r["is_error"] for r in results] == [False, True]
    assert "limit" in results[1]["content"]
    assert outcome.answer == "none"


async def test_a_tool_call_without_a_server_or_unknown_to_it_is_an_error_result() -> None:
    odd = ToolCall(id="x", name="delete_everything", arguments={})
    for host in (None, FakeHost()):
        _, client = await _run([_turn(calls=(odd,), stop="tool_use"), _turn("ANSWER: not shown")], host)
        result = client.requests[1].messages[-1]["content"][0]
        assert result["is_error"] and "Unknown tool" in result["content"]


async def test_a_long_tool_result_is_cut_and_the_cut_recorded() -> None:
    outcome, client = await _run(
        [_turn(calls=(CALL,), stop="tool_use"), _turn("ANSWER: 1")],
        FakeHost("x" * 50),
        Limits(max_tool_result_chars=10),
    )
    sent = client.requests[1].messages[-1]["content"][0]["content"]
    assert sent.startswith("x" * 10) and agent.CUT_MARK in sent and "x" * 11 not in sent
    assert outcome.trace[1]["attrs"]["cut"] is True and outcome.trace[1]["attrs"]["result_chars"] == 50


async def test_the_input_budget_stops_before_a_call_that_could_exceed_it() -> None:
    outcome, client = await _run([_turn("ANSWER: 1")], None, Limits(max_input_tokens_per_case=10))
    assert outcome.status == "budget" and client.requests == []
    outcome, client = await _run(
        [_turn(calls=(CALL,), stop="tool_use", tokens=40), _turn("ANSWER: 1")],
        FakeHost("y" * 100),
        Limits(max_input_tokens_per_case=150),
    )
    assert outcome.status == "budget" and len(client.requests) == 1


def test_the_token_bound_follows_the_limits() -> None:
    bound = config.token_bound(Limits(max_turns=4, max_output_tokens=100, max_input_tokens_per_case=5000))
    assert (bound.input_tokens, bound.output_tokens, bound.total) == (5000, 400, 5400)


def test_settings_come_from_the_environment_and_bad_values_are_refused() -> None:
    assert config.settings_from({}) == RunSettings("anthropic", "claude-sonnet-5-5", "high")
    got = config.settings_from({config.ENV_MODEL: "claude-haiku-5-5", config.ENV_EFFORT: "low"})
    assert (got.model, got.effort) == ("claude-haiku-5-5", "low")
    assert config.settings_from({config.ENV_CLIENT: "scripted:x.json"}).scripted_path == Path("x.json")
    with pytest.raises(ValueError, match="MUNIM_EVAL_CLIENT"):
        config.settings_from({config.ENV_CLIENT: "openai"})
    with pytest.raises(ValueError, match="MUNIM_EVAL_EFFORT"):
        config.settings_from({config.ENV_EFFORT: "extreme"})


def test_the_real_client_needs_the_runner_confirmation_and_a_key(monkeypatch: pytest.MonkeyPatch) -> None:
    clean_env(monkeypatch)
    settings = RunSettings("anthropic", "claude-sonnet-5-5", "high")
    with pytest.raises(clients.NotConfirmedError, match="--yes"):
        clients.AnthropicClient(settings)
    monkeypatch.setenv(config.ENV_CONFIRMED, "1")
    with pytest.raises(clients.NotConfirmedError, match="ANTHROPIC_API_KEY"):
        clients.AnthropicClient(settings)


class _FakeMessages:
    def __init__(self) -> None:
        self.kwargs: dict[str, Any] = {}

    async def create(self, **kwargs: Any) -> Any:
        self.kwargs = kwargs
        block = types.SimpleNamespace(type="tool_use", id="t1", name="books_open", input={"source": "files"})
        text = types.SimpleNamespace(type="text", text="Opening.")
        usage = types.SimpleNamespace(
            input_tokens=7, output_tokens=3, cache_read_input_tokens=100, cache_creation_input_tokens=None
        )
        return types.SimpleNamespace(content=[text, block], usage=usage, stop_reason="tool_use", model="m")


class _FakeAnthropic:
    def __init__(self, api_key: str, max_retries: int, timeout: float) -> None:
        self.api_key = api_key
        self.policy = (max_retries, timeout)
        self.messages = _FakeMessages()
        self.closed = False

    async def close(self) -> None:
        self.closed = True


async def test_the_real_client_sends_one_request_shape_with_caching(monkeypatch: pytest.MonkeyPatch) -> None:
    clean_env(monkeypatch)
    monkeypatch.setenv(config.ENV_CONFIRMED, "1")
    monkeypatch.setenv(config.ENV_API_KEY, "test-key-not-real")
    monkeypatch.setitem(sys.modules, "anthropic", types.SimpleNamespace(AsyncAnthropic=_FakeAnthropic))
    client = clients.AnthropicClient(RunSettings("anthropic", "claude-sonnet-5-5", "high"))
    tools = [{"name": "books_open", "description": "d", "input_schema": {"type": "object"}}]
    turn = await client.turn(Request(system="S", tools=tools, messages=[{"role": "user", "content": "q"}]))
    sent = client._client.messages.kwargs  # type: ignore[attr-defined]
    assert sent["system"][0]["cache_control"] == {"type": "ephemeral"}
    assert sent["cache_control"] == {"type": "ephemeral"} and sent["tools"] == tools
    assert sent["output_config"] == {"effort": "high"} and "temperature" not in sent
    assert turn.tool_calls == (ToolCall("t1", "books_open", {"source": "files"}),)
    assert turn.usage == Usage(input_tokens=7, output_tokens=3, cache_read_tokens=100, cache_write_tokens=0)
    await client.turn(Request(system="S", tools=[], messages=[]))
    assert "tools" not in client._client.messages.kwargs  # type: ignore[attr-defined]
    await client.aclose()
    assert client._client.closed  # type: ignore[attr-defined]
    assert client._client.policy == (config.LIMITS.api_max_retries, config.LIMITS.api_timeout_s)  # type: ignore[attr-defined]


async def test_the_scripted_client_fills_the_handle_and_falls_back_when_a_tool_failed(tmp_path: Path) -> None:
    script = Script(steps={"q": [{"call": "ledger_search", "args": {"handle": "{handle}"}}, {"answer": "4"}]})
    path = tmp_path / "s.json"
    script.dump(path)
    client = clients.make_client(RunSettings(f"scripted:{path}", "m", "high"), "q")
    assert isinstance(client, ScriptedClient)
    first = await client.turn(Request("S", [], [{"role": "user", "content": "q"}]))
    assert first.tool_calls[0].arguments == {"handle": ""}
    ok = [{"type": "tool_result", "tool_use_id": "call_0", "content": '{"handle":"h1"}', "is_error": False}]
    history: list[dict[str, Any]] = [
        {"role": "user", "content": "q"},
        {"role": "assistant", "content": []},
        {"role": "user", "content": ok},
    ]
    assert (await client.turn(Request("S", [], history))).text.endswith("ANSWER: 4")
    failed = [{**ok[0], "is_error": True}]
    history[-1] = {"role": "user", "content": failed}
    assert (await client.turn(Request("S", [], history))).text.endswith("ANSWER: not shown")
    unknown = clients.make_client(RunSettings(f"scripted:{path}", "m", "high"), "another question")
    assert (await unknown.turn(Request("S", [], []))).text.endswith("ANSWER: not shown")
    await unknown.aclose()


async def test_a_masked_alias_in_the_answer_is_turned_back_into_the_real_name(tmp_path: Path) -> None:
    settings = server_settings(tmp_path, "masked", config.ACME.parent)
    async with open_host(settings, "all") as host:
        opened = json.loads(
            (
                await host.call(
                    "books_open", {"source": "files", "path": str(config.ACME), "financial_year": "2025-26"}
                )
            ).text
        )
        found = await host.call(
            "ledger_search", {"handle": opened["handle"], "query": "Shri Ganesh Enterprises"}
        )
    alias = json.loads(found.text)["rows"][0]["name"]
    assert alias.startswith("MNM-") and "Ganesh" not in found.text
    assert arms._unmask(f"{alias}", tmp_path) == "Shri Ganesh Enterprises"
    assert arms._unmask(None, tmp_path) is None


class _AliasClient:
    """Reconciles October, then answers with the supplier alias of the mismatched document."""

    async def turn(self, request: Request) -> Turn:
        if len(request.messages) == 1:
            handle = str(request.messages[0]["content"]).split(HANDLE_LINE)[1].split()[0]
            call = ToolCall("r1", "gstr2b_reconcile", {"handle": handle, "period": "2025-10"})
            return _turn(calls=(call,), stop="tool_use")
        rows = json.loads(request.messages[-1]["content"][0]["content"])["rows"]
        alias = next(r["supplier"] for r in rows if r["category"] == "mismatched")
        return _turn(f"ANSWER: {alias}")

    async def aclose(self) -> None:
        return None


async def test_a_masked_name_answer_given_as_an_alias_is_scored_on_the_party_it_stands_for(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    clean_env(monkeypatch)
    monkeypatch.setattr(arms, "make_client", lambda settings, question: _AliasClient())
    case = next(c for c in cases() if c["id"] == "multistep-02")
    out = await arms.run_case("munim_masked", case["input"])
    assert out["answer_as_given"].startswith("MNM-P-")
    assert out["answer"] == "Deccan Office Mart"
    assert scoring.score(
        Case(id="m", input={}, expected=case["expected"]), CaseOutput(case_id="m", trial=0, output=out)
    )


async def test_the_harness_opens_the_books_and_hands_the_model_only_a_handle(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    clean_env(monkeypatch)
    case = next(c for c in cases() if c["id"] == "gst-10")
    path = tmp_path / "s.json"
    scripts.build([case], perfect=True).dump(path)
    monkeypatch.setenv(config.ENV_CLIENT, f"scripted:{path}")
    out = await arms.run_case("munim", case["input"])
    assert out["answer"] == "ABC Contractors; Shri Ganesh Enterprises"
    names = [e["name"] for e in out["_kasauti"]["trace"] if e["kind"] == "tool_call"]
    assert names == ["gstr2b_reconcile"]  # books_open was the harness's, not the model's
    async with open_host(server_settings(tmp_path / "empty", "full", config.ACME.parent), "empty") as host:
        assert await arms.open_books(host) is None


async def test_a_reply_cut_at_max_tokens_never_runs_its_tool_call() -> None:
    host = FakeHost()
    outcome, client = await _run([_turn(calls=(CALL,), stop="max_tokens")], host)
    assert outcome.status == "max_tokens" and len(client.requests) == 1
    assert [e["kind"] for e in outcome.trace] == ["llm_call"]


async def test_refused_tool_calls_are_recorded_as_not_run() -> None:
    odd = ToolCall(id="x", name="delete_everything", arguments={})
    outcome, _ = await _run([_turn(calls=(CALL, odd), stop="tool_use"), _turn("ANSWER: 1")], FakeHost())
    executed = [e["attrs"]["executed"] for e in outcome.trace if e["kind"] == "tool_call"]
    assert executed == [True, False]


async def test_the_empty_server_lists_no_tools(tmp_path: Path) -> None:
    async with open_host(server_settings(tmp_path, "full", config.ACME.parent), "empty") as host:
        assert host.specs == []
        outcome = await host.call("books_open", {})
    assert outcome.is_error


def test_the_check_scores_reports_not_run_and_refuses_odd_outputs() -> None:
    case = Case(id="c", input={}, expected={"kind": "amount", "answer": "10.00"})
    assert (
        scoring.score(case, CaseOutput(case_id="c", trial=0, output={"answer": "₹10", "status": "answered"}))
        is True
    )
    assert (
        scoring.score(case, CaseOutput(case_id="c", trial=0, output={"answer": "11", "status": "answered"}))
        is False
    )
    assert scoring.score(case, CaseOutput(case_id="c", trial=0, output="10.00")) is False
    assert scoring.score(case, CaseOutput(case_id="c", trial=0, output={"answer": 10})) is False
    not_run = scoring.score(
        case, CaseOutput(case_id="c", trial=0, output={"answer": None, "status": "not_run"})
    )
    assert (
        not isinstance(not_run, bool) and not_run.error is not None and not_run.error.startswith("not run:")
    )


async def test_books_that_cannot_be_opened_are_an_infrastructure_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    clean_env(monkeypatch)
    case = next(c for c in cases() if c["id"] == "gst-10")
    path = tmp_path / "s.json"
    scripts.build([case], perfect=True).dump(path)
    monkeypatch.setenv(config.ENV_CLIENT, f"scripted:{path}")
    monkeypatch.setattr(arms, "ACME", config.ACME.parent / "no-such-books")
    with pytest.raises(arms.BooksNotOpenedError):
        await arms.run_case("munim", case["input"])


async def test_a_tool_result_block_that_is_not_text_is_refused() -> None:
    class Odd:
        type = "image"

    class FakeClient:
        async def call_tool(self, name: str, arguments: dict[str, Any]) -> Any:
            return types.SimpleNamespace(content=[Odd()], is_error=False)

    host = ToolHost(cast("Any", FakeClient()), [{"name": "x", "description": "", "input_schema": {}}])
    with pytest.raises(TypeError, match="image"):
        await host.call("x", {})


def test_a_reply_without_usage_or_model_is_refused() -> None:
    text = types.SimpleNamespace(type="text", text="ANSWER: 1")
    usage = types.SimpleNamespace(
        input_tokens=1, output_tokens=1, cache_read_input_tokens=0, cache_creation_input_tokens=0
    )
    with pytest.raises(ValueError, match="usage"):
        clients._turn_from(
            types.SimpleNamespace(content=[text], usage=None, stop_reason="end_turn", model="m"), "m"
        )
    with pytest.raises(ValueError, match="model"):
        clients._turn_from(
            types.SimpleNamespace(content=[text], usage=usage, stop_reason="end_turn", model=None), "m"
        )
