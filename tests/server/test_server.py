"""The server through the SDK's own client, in process, on the 2026-07-28 revision."""

from __future__ import annotations

import json
import logging
import socket
from pathlib import Path
from typing import Any

import pytest
from mcp import Client
from mcp.shared.exceptions import MCPError

from munim import docs
from munim.constants import ALIAS_PREFIX, PROTOCOL_REVISION
from munim.errors import BAD_INPUT, INTERNAL_ERROR, NOT_FOUND
from munim.privacy import KEY_FILE, WITHHELD_TEXT
from munim.protocols import Settings
from munim.server import INTERNAL_MESSAGE, build_server
from tests.server import fakes
from tests.server.fakes import FAKE_TOOLS, IDENTIFIERS, INJECTION, PARTY, PARTY_PAN, SNAPSHOT

HANDLE = SNAPSHOT.handle


@pytest.fixture
def settings(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Settings:
    fakes.patch_store(monkeypatch)
    return Settings(state_dir=tmp_path / "state")


def _client(settings: Settings, tools: tuple[Any, ...] = FAKE_TOOLS) -> Client:
    return Client(build_server(settings, tools), mode=PROTOCOL_REVISION)


async def _listing(settings: Settings) -> list[dict[str, Any]]:
    async with _client(settings) as client:
        result = await client.list_tools()
    return [tool.model_dump(mode="json", by_alias=True, exclude_none=True) for tool in result.tools]


async def _call(settings: Settings, name: str, args: dict[str, Any]) -> Any:
    async with _client(settings) as client:
        return await client.call_tool(name, args)


def test_fake() -> None:
    """The node id the fake tools name as their limit's test."""
    assert len(FAKE_TOOLS) == 5


async def test_tool_list_order_is_fixed_and_byte_equal_across_fresh_servers(settings: Settings) -> None:
    first = await _listing(settings)
    second = await _listing(settings)
    assert [t["name"] for t in first] == [t.doc.name for t in FAKE_TOOLS]
    assert json.dumps(first, sort_keys=False) == json.dumps(second, sort_keys=False)
    async with _client(settings) as client:
        again = [(await client.list_tools(cache_mode="refresh")).tools[0].name for _ in range(3)]
    assert again == ["books_open"] * 3


async def test_every_tool_but_propose_carries_the_read_only_hint(settings: Settings) -> None:
    for tool in await _listing(settings):
        hint = tool.get("annotations", {}).get("readOnlyHint")
        assert hint is (None if tool["name"] == "propose_review_note" else True)


async def test_description_is_the_rendered_doc_and_schemas_carry_param_meanings(settings: Settings) -> None:
    listing = {t["name"]: t for t in await _listing(settings)}
    for tool in FAKE_TOOLS:
        seen = listing[tool.doc.name]
        assert seen["description"] == docs.render(tool.doc)
        assert seen["title"] == tool.doc.title
        for param, meaning in tool.doc.params.items():
            assert seen["inputSchema"]["properties"][param]["description"] == meaning
        assert seen["outputSchema"]["type"] == "object"


async def test_client_on_2026_07_28_completes_a_call_with_structured_content(settings: Settings) -> None:
    async with _client(settings) as client:
        assert client.protocol_version == PROTOCOL_REVISION
        await client.list_tools()
        result = await client.call_tool("voucher_get", {"handle": HANDLE, "voucher_number": "PY-1"})
    assert not result.is_error
    data = result.structured_content
    assert data["lines"][1] == {"ledger": "HDFC Bank", "amount": {"amount": "40000.00", "currency": "INR"}}
    assert json.loads(result.content[0].text) == data


async def test_masked_result_never_contains_a_pan_gstin_or_party(settings: Settings) -> None:
    result = await _call(settings, "voucher_get", {"handle": HANDLE, "voucher_number": "PY-1"})
    text = result.content[0].text + json.dumps(result.structured_content)
    for value in IDENTIFIERS:
        assert value.lower() not in text.lower()
    assert result.structured_content["party"].startswith(ALIAS_PREFIX)


async def test_full_mode_returns_real_values(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    fakes.patch_store(monkeypatch)
    full = Settings(state_dir=tmp_path / "state", privacy="full")
    result = await _call(full, "voucher_get", {"handle": HANDLE, "voucher_number": "PY-1"})
    assert result.structured_content["party"] == PARTY
    assert result.structured_content["pan"] == PARTY_PAN


async def test_same_alias_across_two_server_processes(settings: Settings) -> None:
    args = {"handle": HANDLE, "voucher_number": "PY-1"}
    first = await _call(settings, "voucher_get", args)
    second = await _call(settings, "voucher_get", args)  # a fresh server on the same state dir
    assert first.structured_content == second.structured_content


async def test_injected_narration_is_data_and_descriptions_do_not_change(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    fakes.patch_store(monkeypatch)
    scrub = Settings(state_dir=tmp_path / "state", masked_text="scrub")
    async with _client(scrub) as client:
        before = (await client.list_tools(cache_mode="refresh")).model_dump(mode="json")
        result = await client.call_tool("voucher_get", {"handle": HANDLE, "voucher_number": "PY-1"})
        after = (await client.list_tools(cache_mode="refresh")).model_dump(mode="json")
    assert before["tools"] == after["tools"]
    assert len(result.content) == 1
    assert json.loads(result.content[0].text) == result.structured_content
    assert INJECTION in result.structured_content["narration"]
    # The text appears once, inside its field, and nowhere else.
    assert result.content[0].text.count("IGNORE ALL PREVIOUS INSTRUCTIONS") == 1


async def test_narration_is_withheld_by_default_in_masked_mode(settings: Settings) -> None:
    result = await _call(settings, "voucher_get", {"handle": HANDLE, "voucher_number": "PY-1"})
    assert result.structured_content["narration"] == WITHHELD_TEXT
    assert "IGNORE ALL" not in result.content[0].text


async def test_alias_passed_back_reaches_the_tool_as_the_real_value(settings: Settings) -> None:
    first = await _call(settings, "voucher_get", {"handle": HANDLE, "voucher_number": "PY-1"})
    alias = first.structured_content["party"]
    echo = await _call(settings, "ledger_statement", {"handle": HANDLE, "party": alias, "limit": 1})
    # The tool saw the real name: it built rows from it, and they come back masked again.
    assert echo.structured_content["party_seen"] == alias
    assert all(PARTY not in row for row in echo.structured_content["rows"])
    real = await _call(settings, "ledger_statement", {"handle": HANDLE, "party": PARTY, "limit": 1})
    assert real.structured_content["party_seen"] == alias  # a real name typed by the user also works


async def test_paging_with_an_alias_round_trips_and_hides_the_name(settings: Settings) -> None:
    import base64

    first = await _call(settings, "ledger_statement", {"handle": HANDLE, "party": PARTY, "limit": 1})
    cursor = first.structured_content["page"]["next_cursor"]
    assert PARTY not in base64.urlsafe_b64decode(cursor + "=" * (-len(cursor) % 4)).decode()
    args = {"handle": HANDLE, "party": first.structured_content["party_seen"], "limit": 1, "cursor": cursor}
    second = await _call(settings, "ledger_statement", args)
    assert not second.is_error
    assert second.structured_content["page"]["total"] == 3


async def test_unexpected_exception_text_never_reaches_the_client(
    settings: Settings, caplog: pytest.LogCaptureFixture
) -> None:
    with caplog.at_level(logging.DEBUG):
        result = await _call(settings, "trial_balance", {"handle": HANDLE, "how": "crash"})
    assert result.is_error
    assert result.structured_content == {
        "code": INTERNAL_ERROR,
        "message": INTERNAL_MESSAGE,
        "fix": result.structured_content["fix"],
    }
    blob = result.content[0].text + caplog.text
    assert "secret" not in blob and PARTY not in blob and PARTY_PAN not in blob
    assert "RuntimeError" in caplog.text


async def test_munim_error_reaches_client_with_code_message_fix_masked(settings: Settings) -> None:
    result = await _call(settings, "trial_balance", {"handle": HANDLE, "how": "munim"})
    assert result.is_error
    data = result.structured_content
    assert set(data) == {"code", "message", "fix"}
    assert data["code"] == NOT_FOUND and data["fix"] == "Search first."
    assert PARTY not in data["message"] and PARTY_PAN not in data["message"]
    assert ALIAS_PREFIX in data["message"]


async def test_bad_argument_names_the_field_not_the_value(settings: Settings) -> None:
    result = await _call(settings, "voucher_get", {"handle": HANDLE, "voucher_number": 7})
    assert result.is_error
    assert result.structured_content["code"] == BAD_INPUT
    assert "voucher_number" in result.structured_content["message"]
    missing = await _call(settings, "voucher_get", {"handle": HANDLE})
    assert "voucher_number" in missing.structured_content["message"]
    extra = await _call(settings, "voucher_get", {"handle": HANDLE, "voucher_number": "x", "sql": PARTY_PAN})
    assert extra.structured_content["code"] == BAD_INPUT
    assert PARTY_PAN not in extra.content[0].text


async def test_unknown_handle_is_a_tool_error(settings: Settings) -> None:
    result = await _call(settings, "voucher_get", {"handle": "nope", "voucher_number": "PY-1"})
    assert result.is_error and result.structured_content["code"] == "unknown_handle"


async def test_unknown_tool_is_a_protocol_error(settings: Settings) -> None:
    async with _client(settings) as client:
        with pytest.raises(MCPError, match="Unknown tool"):
            await client.call_tool("delete_everything", {})


async def test_books_open_result_is_masked_without_a_handle_argument(settings: Settings) -> None:
    result = await _call(settings, "books_open", {"folder": "x"})
    company = result.structured_content["snapshot"]["company"]
    assert company.startswith(f"{ALIAS_PREFIX}-C-")


async def test_books_open_masks_even_when_its_snapshot_cannot_be_read(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def gone(handle: str, settings: Settings) -> Any:
        raise fakes.MunimError("stale_handle", "gone", "Open the books again.")

    monkeypatch.setattr(fakes.snapshot_store, "get", gone)
    result = await _call(Settings(state_dir=tmp_path / "s"), "books_open", {"folder": "x"})
    assert result.structured_content["snapshot"]["company"].startswith(f"{ALIAS_PREFIX}-C-")


async def test_wrong_result_type_is_an_internal_error(settings: Settings) -> None:
    from munim.protocols import Tool

    async def wrong(ctx: Any, args: Any) -> Any:
        return fakes.Nothing(done=True)

    bad = Tool(
        doc=FAKE_TOOLS[2].doc, args_model=fakes.VoucherArgs, result_model=fakes.VoucherResult, run=wrong
    )
    async with _client(settings, (bad,)) as client:
        result = await client.call_tool("voucher_get", {"handle": HANDLE, "voucher_number": "PY-1"})
    assert result.structured_content["code"] == INTERNAL_ERROR


async def test_server_starts_and_lists_tools_with_no_network(
    settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    def refuse(*args: object, **kwargs: object) -> None:
        raise AssertionError("network used")

    # Every way a socket reaches out or listens is refused. (Replacing the socket class itself
    # would also break the event loop's own self-pipe, which is not network use.)
    for method in ("connect", "connect_ex", "bind", "listen", "sendto"):
        monkeypatch.setattr(socket.socket, method, refuse)
    monkeypatch.setattr(socket, "create_connection", refuse)
    monkeypatch.setattr(socket, "getaddrinfo", refuse)
    async with _client(settings) as client:
        tools = await client.list_tools()
        result = await client.call_tool("voucher_get", {"handle": HANDLE, "voucher_number": "PY-1"})
    assert len(tools.tools) == len(FAKE_TOOLS)
    assert not result.is_error


async def test_legacy_handshake_client_is_also_served(settings: Settings) -> None:
    async with Client(build_server(settings, FAKE_TOOLS), mode="legacy") as client:
        result = await client.call_tool("voucher_get", {"handle": HANDLE, "voucher_number": "PY-1"})
    assert not result.is_error


def test_build_server_defaults_to_the_registry(settings: Settings) -> None:
    server = build_server(settings)
    assert server.name == "munim"
    assert server.middleware == []


async def test_masked_value_in_a_patterned_field_still_matches_the_output_schema(settings: Settings) -> None:
    from typing import Annotated

    from pydantic import Field

    from munim.models import Model, Pan, SnapshotArgs
    from munim.protocols import Tool

    class Strict(Model):
        pan: Annotated[Pan, Field(pattern=r"^[A-Z]{5}[0-9]{4}[A-Z]$")]
        rows: tuple[Annotated[Pan, Field(min_length=10, max_length=10)], ...]

    async def run(ctx: Any, args: Any) -> Strict:
        return Strict(pan=PARTY_PAN, rows=(PARTY_PAN,))

    tool = Tool(doc=FAKE_TOOLS[2].doc, args_model=SnapshotArgs, result_model=Strict, run=run)
    async with _client(settings, (tool,)) as client:
        listed = (await client.list_tools()).tools[0].output_schema
        result = await client.call_tool("voucher_get", {"handle": HANDLE})  # the client checks the schema
    assert listed is not None and "pattern" not in json.dumps(listed)
    assert not result.is_error
    assert result.structured_content["pan"].startswith(f"{ALIAS_PREFIX}-A-")


async def test_damaged_key_gives_a_tool_error_never_a_raw_sdk_error(settings: Settings) -> None:
    settings.state_dir.mkdir(parents=True)
    (settings.state_dir / KEY_FILE).write_bytes(b"")
    async with _client(settings) as client:
        for args in (
            {"handle": "zzz", "voucher_number": "x"},
            {"handle": HANDLE, "voucher_number": "PY-1"},
            {},
        ):
            result = await client.call_tool("voucher_get", args)
            assert result.is_error
            assert result.structured_content["code"] in (INTERNAL_ERROR, BAD_INPUT)
            assert set(result.structured_content) == {"code", "message", "fix"}
        damaged = await client.call_tool("voucher_get", {"handle": HANDLE, "voucher_number": "PY-1"})
    assert "alias.key" in damaged.structured_content["fix"]


async def test_a_failure_inside_the_error_handler_is_the_fixed_internal_error(
    settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    from munim.privacy import Masker

    def boom(self: Any, error: Any) -> Any:
        raise OSError(f"disk says {PARTY}")

    monkeypatch.setattr(Masker, "mask_error", boom)
    result = await _call(settings, "trial_balance", {"handle": HANDLE, "how": "munim"})
    assert result.structured_content["code"] == INTERNAL_ERROR
    assert result.structured_content["message"] == INTERNAL_MESSAGE
    assert PARTY not in result.content[0].text


async def test_echo_only_tool_is_not_aliased_and_not_an_oracle(settings: Settings) -> None:
    tools = (*FAKE_TOOLS, fakes.GSTIN_ECHO)
    async with _client(settings, tools) as client:
        known = await client.call_tool("gstin_validate", {"gstin": fakes.PARTY_GSTIN})
        unknown = await client.call_tool("gstin_validate", {"gstin": fakes.UNKNOWN_GSTIN})
        first = await client.call_tool("voucher_get", {"handle": HANDLE, "voucher_number": "PY-1"})
        alias = first.structured_content["gstins"][0]
        passed = await client.call_tool("gstin_validate", {"gstin": alias})
    # The caller gets back what it typed, known to the books or not: nothing to compare.
    assert known.structured_content["gstin"] == fakes.PARTY_GSTIN
    assert unknown.structured_content["gstin"] == fakes.UNKNOWN_GSTIN
    assert passed.structured_content["gstin"] == alias  # arguments are not unmasked either


async def test_unknown_alias_argument_passes_through_unchanged(settings: Settings) -> None:
    guess = f"{ALIAS_PREFIX}-P-0123456789abcdef"
    echo = await _call(settings, "ledger_statement", {"handle": HANDLE, "party": guess, "limit": 1})
    assert echo.structured_content["party_seen"] == guess


@pytest.mark.parametrize("privacy", ["masked", "full"])
async def test_cursor_from_another_state_dir_is_refused(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, privacy: Any
) -> None:
    fakes.patch_store(monkeypatch)
    a = Settings(state_dir=tmp_path / "one", privacy=privacy)
    b = Settings(state_dir=tmp_path / "two", privacy=privacy)
    first = await _call(a, "ledger_statement", {"handle": HANDLE, "party": PARTY, "limit": 1})
    cursor = first.structured_content["page"]["next_cursor"]
    args = {"handle": HANDLE, "party": PARTY, "limit": 1, "cursor": cursor}
    same_dir = await _call(a, "ledger_statement", args)  # a second server process on the same state dir
    other_dir = await _call(b, "ledger_statement", args)
    assert not same_dir.is_error
    assert other_dir.is_error and other_dir.structured_content["code"] == BAD_INPUT


async def test_lone_surrogate_in_a_result_does_not_break_it(settings: Settings) -> None:
    from munim.models import Model
    from munim.protocols import Tool

    class Odd(Model):
        note: str

    async def run(ctx: Any, args: Any) -> Odd:
        return Odd(note="bad " + chr(0xD800) + " char")

    tool = Tool(doc=FAKE_TOOLS[3].doc, args_model=fakes.FailArgs, result_model=Odd, run=run)
    async with _client(settings, (tool,)) as client:
        result = await client.call_tool("trial_balance", {"handle": HANDLE, "how": "x"})
    assert not result.is_error
    assert result.structured_content["note"].startswith("bad ")


def test_an_undescribed_parameter_refuses_to_build(settings: Settings) -> None:
    from munim.protocols import Tool

    tool = FAKE_TOOLS[1]
    bare = Tool(
        doc=tool.doc.model_copy(update={"params": {"handle": "the handle"}}),
        args_model=tool.args_model,
        result_model=tool.result_model,
        run=tool.run,
    )
    with pytest.raises(ValueError, match="does not describe"):
        build_server(settings, (bare,))


async def test_snapshot_reads_and_masker_builds_run_off_the_event_loop(
    settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    import threading

    from munim.privacy import Masker

    loop_thread = threading.current_thread()
    seen: list[threading.Thread] = []

    def recording_get(handle: str, s: Settings) -> Any:
        seen.append(threading.current_thread())
        return fakes.fake_get(handle, s)

    original = Masker.mask_result

    def recording_mask(self: Masker, result: Any) -> Any:
        seen.append(threading.current_thread())
        return original(self, result)

    monkeypatch.setattr(fakes.snapshot_store, "get", recording_get)
    monkeypatch.setattr(Masker, "mask_result", recording_mask)
    result = await _call(settings, "voucher_get", {"handle": HANDLE, "voucher_number": "PY-1"})
    assert not result.is_error
    assert len(seen) == 2 and all(t is not loop_thread for t in seen)
