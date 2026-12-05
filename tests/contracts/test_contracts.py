"""The Wave 0 contract tests: models round-trip, a ToolDoc renders fully, helpers are exact."""

from __future__ import annotations

import datetime as dt
from decimal import Decimal
from pathlib import Path
from typing import Any, get_type_hints

import pytest
from pydantic import BaseModel, ValidationError

from munim import constants, docs, registry, util
from munim.books import Ledger, fy_bounds, fy_of, primary_group, q2, valid_pan
from munim.errors import BAD_INPUT, UNKNOWN_HANDLE, MunimError
from munim.models import (
    Evidence,
    Finding,
    Limit,
    Model,
    Money,
    Page,
    PagedArgs,
    Sensitive,
    Snapshot,
    ToolDoc,
    ToolError,
)
from munim.protocols import Settings, Tool, ToolContext

EVIDENCE = Evidence(
    voucher_guid="acme-guid-0003", voucher_number="P-3", date=dt.date(2025, 4, 15), ledger="ABC Contractors"
)
DOC = ToolDoc(
    name="ledger_statement",
    title="Ledger statement",
    tier="read",
    purpose="Lists what moved in one ledger in a period, with exact totals",
    use_when="you need the entries behind a ledger balance",
    limits=(
        Limit(text="Returns at most 200 rows a call", test="tests/tools/test_books.py::test_page_is_bounded"),
        Limit(
            text="Reads one snapshot and changes nothing", test="tests/tools/test_books.py::test_read_only"
        ),
    ),
    params={"handle": "the snapshot handle from books_open", "ledger": "the exact ledger name"},
)
SAMPLES: tuple[Model, ...] = (
    Money(amount="40000.00"),
    EVIDENCE,
    Page(total=120, next_cursor="abc", truncated=True),
    Finding(
        kind="NOT_DEDUCTED",
        party="ABC Contractors",
        amount=Money(amount="400.00"),
        rule_id="194C",
        financial_year="2025-26",
        evidence=(EVIDENCE,),
        explanation="No TDS was deducted on a contractor bill.",
        unverified_rule=True,
    ),
    Snapshot(
        handle="snap_abc",
        company="Acme Traders",
        financial_year="2025-26",
        source="files",
        content_hash="0" * 64,
        counts={"vouchers": 3},
        loaded_from=dt.date(2025, 2, 1),
        loaded_to=dt.date(2026, 3, 31),
    ),
    DOC,
    ToolError(code=UNKNOWN_HANDLE, message="No such snapshot.", fix="Call books_open."),
    PagedArgs(handle="snap_abc"),
)


@pytest.mark.parametrize("sample", SAMPLES, ids=lambda s: type(s).__name__)
def test_every_model_round_trips_through_json(sample: Model) -> None:
    assert type(sample).model_validate_json(sample.model_dump_json()) == sample


def test_models_are_frozen_and_reject_unknown_fields() -> None:
    with pytest.raises(ValidationError):
        Money(amount="1.00").amount = "2.00"  # type: ignore[misc]
    with pytest.raises(ValidationError):
        Money.model_validate({"amount": "1.00", "extra": 1})


@pytest.mark.parametrize("bad", ["1", "1.0", "1.000", "1,000.00", "abc", "1e3", ""])
def test_money_must_be_a_two_place_decimal_string(bad: str) -> None:
    with pytest.raises(ValidationError):
        Money(amount=bad)


def test_a_finding_needs_evidence_and_a_limit_needs_a_test() -> None:
    with pytest.raises(ValidationError):
        Finding(
            kind="K",
            party="P",
            amount=Money(amount="1.00"),
            rule_id="R",
            financial_year="2025-26",
            evidence=(),
            explanation="x",
            unverified_rule=False,
        )
    with pytest.raises(ValidationError):
        Limit(text="Bounded", test="somewhere")


def test_paged_args_bound_the_page_size() -> None:
    assert PagedArgs(handle="h").limit == constants.DEFAULT_PAGE_SIZE == 50
    with pytest.raises(ValidationError):
        PagedArgs(handle="h", limit=constants.MAX_PAGE_SIZE + 1)
    with pytest.raises(ValidationError):
        PagedArgs(handle="h", limit=0)


def test_sensitive_fields_carry_their_marker() -> None:
    hints = get_type_hints(Finding, include_extras=True)
    assert Sensitive("party") in hints["party"].__metadata__
    assert Sensitive("company") in Snapshot.model_fields["company"].metadata
    assert Sensitive("ledger") in Evidence.model_fields["ledger"].metadata


def test_a_tool_doc_renders_purpose_usage_limits_and_parameters() -> None:
    text = docs.render(DOC)
    assert DOC.purpose in text
    assert DOC.use_when in text
    for limit in DOC.limits:
        assert limit.text in text
    for name, meaning in DOC.params.items():
        assert f"{name}: {meaning}" in text
    assert "tests/" not in text  # the test id is for CI, not for the model
    assert docs.word_count(text) <= constants.MAX_DESCRIPTION_WORDS


def test_the_doc_hash_changes_with_the_description_only() -> None:
    reworded = DOC.model_copy(update={"purpose": "Something else"})
    retested = DOC.model_copy(
        update={"limits": tuple(lm.model_copy(update={"test": "tests/x.py::t"}) for lm in DOC.limits)}
    )
    assert docs.doc_hash(DOC) == docs.doc_hash(DOC.model_copy())
    assert docs.doc_hash(reworded) != docs.doc_hash(DOC)
    assert docs.doc_hash(retested) == docs.doc_hash(DOC)


def test_money_helpers_are_exact() -> None:
    assert util.money(Decimal("0.1") + Decimal("0.2")).amount == "0.30"
    assert util.money(Decimal("-12.345")).amount == "-12.35"
    assert util.total([Decimal("0.10")] * 3) == Decimal("0.30")
    with pytest.raises(TypeError):
        util.total([0.1])  # type: ignore[list-item]
    assert q2(Decimal("2.675")) == Decimal("2.68")


def test_paginate_returns_every_row_once() -> None:
    rows = list(range(125))
    seen: list[int] = []
    cursor: str | None = None
    while True:
        page_rows, page = util.paginate(rows, 50, cursor, "q1")
        seen.extend(page_rows)
        assert page.total == 125
        assert page.truncated == (page.next_cursor is not None)
        cursor = page.next_cursor
        if cursor is None:
            break
    assert seen == rows


@pytest.mark.parametrize(
    "cursor", ["not-base64!", "e30", "eyJvIjotMSwicyI6InExIn0", "eyJvIjp0cnVlLCJzIjoicTEifQ"]
)
def test_a_damaged_cursor_is_refused(cursor: str) -> None:
    with pytest.raises(MunimError) as err:
        util.decode_cursor(cursor, "q1")
    assert err.value.code == BAD_INPUT


def test_a_cursor_never_carries_its_scope_in_the_clear() -> None:
    import base64

    cursor = util.encode_cursor(50, "ledger_statement|snap|ABC Contractors")
    decoded = base64.urlsafe_b64decode(cursor + "=" * (-len(cursor) % 4)).decode("utf-8")
    assert "ABC Contractors" not in decoded
    assert util.decode_cursor(cursor, "ledger_statement|snap|ABC Contractors") == 50


def test_a_cursor_made_under_one_key_is_refused_under_another() -> None:
    token = util.CURSOR_KEY.set(b"key-one")
    try:
        cursor = util.encode_cursor(50, "q1")
        assert util.decode_cursor(cursor, "q1") == 50
    finally:
        util.CURSOR_KEY.reset(token)
    with pytest.raises(MunimError):
        util.decode_cursor(cursor, "q1")


def test_a_tool_masks_its_result_unless_it_says_otherwise() -> None:
    assert _tool("books_open").masks_result is True
    assert Settings(state_dir=Path(".")).masked_text == "withhold"


def test_a_cursor_from_another_query_is_refused() -> None:
    _, page = util.paginate(list(range(10)), 5, None, "q1")
    with pytest.raises(MunimError):
        util.paginate(list(range(10)), 5, page.next_cursor, "q2")


def test_financial_year_helpers() -> None:
    assert fy_of(dt.date(2026, 3, 31)) == "2025-26"
    assert fy_of(dt.date(2026, 4, 1)) == "2026-27"
    assert fy_bounds("2025-26") == (dt.date(2025, 4, 1), dt.date(2026, 3, 31))
    assert fy_bounds("1999-00") == (dt.date(1999, 4, 1), dt.date(2000, 3, 31))
    for bad in ("2025", "2025-27", "25-26", "2025/26", "２０２５-２６"):
        with pytest.raises(ValueError, match="financial year"):
            fy_bounds(bad)


def test_pan_and_primary_group() -> None:
    assert valid_pan(" abcct1234f ") == "ABCCT1234F"
    assert valid_pan("ABC") is None
    assert valid_pan(None) is None
    ledger = Ledger("ABC Contractors", "Local Vendors", "ABCCT1234F", None)
    assert ledger.gst_duty_head is None
    from munim.books import Group

    groups = (Group("Local Vendors", "Sundry Creditors"), Group("Sundry Creditors", "Current Liabilities"))
    assert primary_group(ledger, groups) == "Sundry Creditors"


def test_an_error_carries_a_known_code_and_a_fix() -> None:
    err = MunimError(UNKNOWN_HANDLE, "No such snapshot.", "Call books_open.")
    assert err.to_model() == ToolError(
        code=UNKNOWN_HANDLE, message="No such snapshot.", fix="Call books_open."
    )
    with pytest.raises(ValueError, match="unknown error code"):
        MunimError("made_up", "m", "f")


def test_a_context_without_a_snapshot_names_the_fix(tmp_path: Any) -> None:
    ctx = ToolContext(settings=Settings(state_dir=tmp_path))
    with pytest.raises(MunimError) as err:
        ctx.require()
    assert err.value.code == UNKNOWN_HANDLE
    assert "books_open" in err.value.fix


class _Args(BaseModel):
    x: int = 0


async def _run(ctx: ToolContext, args: _Args) -> _Args:
    return args


def _tool(name: str) -> Tool[_Args, _Args]:
    return Tool(doc=DOC.model_copy(update={"name": name}), args_model=_Args, result_model=_Args, run=_run)


def test_the_tool_order_is_twelve_distinct_names() -> None:
    assert len(constants.TOOL_ORDER) == len(set(constants.TOOL_ORDER)) == 12


def test_the_registry_sorts_by_the_fixed_order_and_rejects_strays(monkeypatch: pytest.MonkeyPatch) -> None:
    import sys
    import types

    def module(name: str, *tools: Tool[_Args, _Args]) -> None:
        mod = types.ModuleType(name)
        mod.TOOLS = tools  # type: ignore[attr-defined]
        monkeypatch.setitem(sys.modules, name, mod)

    module("fake_a", _tool("voucher_get"), _tool("books_open"))
    module("fake_b", _tool("ledger_search"))
    module("fake_empty")
    names = [t.doc.name for t in registry.load_tools(("fake_a", "fake_empty", "fake_b"))]
    assert names == ["books_open", "ledger_search", "voucher_get"]

    module("fake_stray", _tool("delete_everything"))
    with pytest.raises(ValueError, match="not in TOOL_ORDER"):
        registry.load_tools(("fake_stray",))
    module("fake_dup", _tool("books_open"))
    with pytest.raises(ValueError, match="defined twice"):
        registry.load_tools(("fake_a", "fake_dup"))
    mod = types.ModuleType("fake_bad")
    mod.TOOLS = ["not a tuple"]  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "fake_bad", mod)
    with pytest.raises(TypeError, match="tuple of Tool"):
        registry.load_tools(("fake_bad",))


def test_the_real_modules_load_in_the_fixed_order() -> None:
    names = [t.doc.name for t in registry.load_tools()]
    assert names == [n for n in constants.TOOL_ORDER if n in names]
