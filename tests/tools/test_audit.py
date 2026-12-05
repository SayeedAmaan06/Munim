"""Audit tools with a fake engine: these run everywhere, with or without tdscheck installed."""

from __future__ import annotations

import asyncio
import datetime as dt
import json
import logging
import os
import subprocess
import sys
import tempfile
import textwrap
import time
from dataclasses import replace
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest
from pydantic import BaseModel, ValidationError

from munim import docs
from munim.constants import MAX_DESCRIPTION_WORDS, MAX_PAGE_SIZE
from munim.errors import BAD_INPUT, INTERNAL_ERROR, NOT_FOUND, MunimError
from munim.protocols import Tool
from munim.tools import _audit_engine as eng
from munim.tools import _audit_map as amap
from munim.tools import audit
from tests.support import REPO, context_for
from tests.tools.test_audit_fakes import (
    DOMAIN,
    PAN,
    Kind,
    PayType,
    Recorder,
    RulesMissingError,
    disallowance,
    fake_engine,
    finding,
    large_books,
    small_books,
)

AS_OF = dt.date(2026, 9, 30)


@pytest.fixture(autouse=True)
def private_temp(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Every engine folder of a test goes under its own temp root, so leftovers can be counted."""
    root = tmp_path / "temp-root"
    root.mkdir()
    monkeypatch.setattr(tempfile, "tempdir", str(root))
    return root


def _left(root: Path) -> list[Path]:
    return [p for p in root.iterdir() if p.name.startswith(eng.TEMP_PREFIX)]


def _tool(tools: tuple[Tool[Any, Any], ...], name: str) -> Tool[Any, Any]:
    return next(t for t in tools if t.doc.name == name)


# --- adapter -------------------------------------------------------------------------------------


def test_engine_books_drop_munim_only_fields() -> None:
    books = eng.to_engine_books(small_books(), DOMAIN)  # the fake types take keywords only by name
    ledger = next(lg for lg in books.ledgers if lg.name == "Shri Ganesh Enterprises")
    assert (ledger.name, ledger.parent, ledger.pan, ledger.gstin) == (
        "Shri Ganesh Enterprises",
        "Local Vendors",
        PAN,
        "29AAACG1234F1Z9",
    )
    voucher = books.vouchers[1]
    assert not hasattr(voucher, "reference")
    assert (voucher.number, voucher.entries[0].amount) == ("P-g1", Decimal("60000.00"))


def test_memory_source_keeps_range_drops_repeated_guid_and_sorts() -> None:
    source = eng.MemorySource(eng.to_engine_books(small_books(), DOMAIN))
    loaded = source.load("Test Co", dt.date(2025, 2, 1), dt.date(2026, 3, 31))
    assert [v.guid for v in loaded.vouchers] == ["g1", "g2", "g3"]
    assert loaded.vouchers[0].date == dt.date(2025, 9, 5)  # the first g1 wins


def test_run_uses_keyword_classifier_no_llm_and_removes_its_temp_folder(private_temp: Path) -> None:
    rec = Recorder(findings=(finding(),))
    run = eng.run_engine(fake_engine(rec), small_books(), "2025-26", AS_OF)
    call = rec.calls[0]
    assert call["llm"] is None and call["keyword"] == "keyword-classifier"
    assert call["fy"] == "2025-26" and call["as_of"] == AS_OF and call["company"] == "Test Co"
    assert call["store"].path == call["run_dir"].parent / "labels.db"
    assert call["run_dir"].parent.parent == private_temp
    assert _left(private_temp) == []
    assert [v.guid for v in rec.loaded[0].vouchers] == ["g1", "g2", "g3"]
    assert run.as_of == AS_OF and run.awaiting_review == 1
    assert run.warnings == ("Unbalanced voucher g9",)
    assert run.unverified_rules == ("C1", "P1", "I1", "R1", "settings-2025-26")


def test_run_without_rules_for_the_year_is_not_found(private_temp: Path) -> None:
    rec = Recorder(fail_with=RulesMissingError("no rules"))
    with pytest.raises(MunimError) as info:
        eng.run_engine(fake_engine(rec), small_books(), "2019-20", AS_OF)
    assert info.value.code == NOT_FOUND and info.value.fix
    assert _left(private_temp) == []


def test_other_engine_errors_stay_bugs_and_the_folder_goes(private_temp: Path) -> None:
    rec = Recorder(fail_with=ValueError("engine bug"))
    with pytest.raises(ValueError, match="engine bug"):
        eng.run_engine(fake_engine(rec), small_books(), "2025-26", AS_OF)
    assert _left(private_temp) == []


def test_cleanup_retries_while_windows_holds_a_file(
    private_temp: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    real = eng.shutil.rmtree
    failures = iter([PermissionError("held"), PermissionError("held")])

    def flaky(path: Any) -> None:
        err = next(failures, None)
        if err is not None:
            raise err
        real(path)

    monkeypatch.setattr(eng.shutil, "rmtree", flaky)
    monkeypatch.setattr(eng.time, "sleep", lambda s: None)
    eng.run_engine(fake_engine(Recorder()), small_books(), "2025-26", AS_OF)
    assert _left(private_temp) == []


def test_cleanup_that_keeps_failing_names_the_folder(
    private_temp: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    def held(path: Any) -> None:
        raise PermissionError("held")

    monkeypatch.setattr(eng.shutil, "rmtree", held)
    monkeypatch.setattr(eng.time, "sleep", lambda s: None)
    with (
        caplog.at_level(logging.ERROR, logger="munim.tools._audit_engine"),
        pytest.raises(MunimError) as info,
    ):
        eng.run_engine(fake_engine(Recorder()), small_books(), "2025-26", AS_OF)
    (folder,) = _left(private_temp)
    assert info.value.code == INTERNAL_ERROR
    # The path holds the user name: it goes to the server log only, never to the model.
    assert str(folder) not in info.value.message and str(folder) not in info.value.fix
    assert folder.name not in info.value.message + info.value.fix
    assert "copy of the books" in info.value.message and "server log" in info.value.message
    assert "Delete" in info.value.fix and "server log" in info.value.fix
    assert str(folder) in caplog.text


@pytest.mark.parametrize(
    ("engine_error", "raised"),
    [(RulesMissingError("no rules"), MunimError), (ValueError("engine bug"), ValueError)],
)
def test_a_cleanup_failure_never_replaces_the_engine_error(
    engine_error: Exception,
    raised: type[Exception],
    private_temp: Path,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    def held(path: Any) -> None:
        raise PermissionError("held")

    monkeypatch.setattr(eng.shutil, "rmtree", held)
    monkeypatch.setattr(eng.time, "sleep", lambda s: None)
    with caplog.at_level(logging.ERROR, logger="munim.tools._audit_engine"), pytest.raises(raised) as info:
        eng.run_engine(fake_engine(Recorder(fail_with=engine_error)), small_books(), "2025-26", AS_OF)
    (folder,) = _left(private_temp)
    if raised is MunimError:
        assert info.value.code == NOT_FOUND  # type: ignore[attr-defined]
    else:
        assert str(info.value) == "engine bug"
    notes = getattr(info.value, "__notes__", [])
    assert any("temporary folder" in n and "could not be removed" in n for n in notes)
    assert str(folder) in caplog.text


def test_run_cache_is_bounded() -> None:
    cache = eng.RunCache(size=2)
    runs: list[int] = []

    def run(n: int) -> eng.EngineRun:
        runs.append(n)
        return eng.EngineRun(AS_OF, (), (), n, (), ())

    for n in (1, 2, 1, 3, 2):
        cache.get_or_run(("h", "2025-26", AS_OF + dt.timedelta(days=n)), lambda n=n: run(n))
    assert runs == [1, 2, 3, 2]  # 1 was reused; 2 was evicted by 3


# --- engine output to items --------------------------------------------------------------------


def _item(f: Any, verified: tuple[str, ...] = ()) -> eng.EngineItem:
    return eng.item_from_finding(f, fake_engine(Recorder(), verified).rules_for)


def test_amount_is_the_shortfall_else_the_tds_booked() -> None:
    assert _item(finding()).amount == Decimal("2400.00")
    late = finding(Kind.LATE_DEPOSIT, shortfall="0", actual="6000.00")
    assert _item(late).amount == Decimal("6000.00")


def test_unverified_rule_row_sets_the_flag() -> None:
    assert _item(finding()).unverified_rule is True
    assert _item(finding(), verified=("C1",)).unverified_rule is False


NO_PAN = "No Pan Traders"  # the engine's party key is the ledger name when the PAN is not valid

ROW_CASES = [
    # (finding, rows verified, flag): the flag is set only while a row it rests on is unverified.
    (finding(), ("settings",), True),  # the rule row
    (finding(rule_id="C1-ind"), ("C1",), False),  # a deductee code resolves to its row
    (finding(party_key=NO_PAN), ("C1",), True),  # no PAN: the settings no-PAN rate
    (finding(party_key=NO_PAN), ("C1", "settings"), False),
    (finding(Kind.PAN_MISSING), ("C1",), True),
    (finding(Kind.WRONG_RATE), ("C1",), True),  # known rates include the settings no-PAN rate
    (finding(Kind.SHORT_DEDUCTION), ("C1",), False),
    (finding(payment_type=PayType.INTEREST, rule_id="I1"), ("I1",), True),  # exempt payees
    (finding(payment_type=PayType.RENT_LAND_BUILDING, rule_id="R1"), ("R1",), True),  # period words
    (finding(payment_type=PayType.RENT_LAND_BUILDING, rule_id="R1"), ("R1", "settings"), False),
    (finding(Kind.LATE_DEDUCTION), ("C1",), True),  # due dates and interest
    (finding(Kind.LATE_DEPOSIT), ("C1",), True),
    (finding(Kind.NOT_DEPOSITED), ("C1", "settings"), False),
    (finding(Kind.NOT_DEPOSITED, rule_id=None), ("settings",), False),
    (finding(Kind.NOT_DEPOSITED, rule_id=None), (), True),
    (finding(Kind.UNATTRIBUTED_TDS_ENTRY, rule_id=None, party_key="(unattributed)"), (), False),
    (finding(Kind.DEDUCTION_WITHOUT_LIABILITY, rule_id=None), (), False),
    (finding(rule_id="ZZ"), ("C1", "settings"), True),  # a rule id the set does not list
]


@pytest.mark.parametrize(("f", "verified", "flag"), ROW_CASES)
def test_unverified_rule_follows_each_row_kind(f: Any, verified: tuple[str, ...], flag: bool) -> None:
    assert _item(f, verified).unverified_rule is flag


@pytest.mark.parametrize(("verified", "flag"), [((), True), (("C1",), True), (("C1", "settings"), False)])
def test_disallowance_rests_on_its_row_and_the_settings(verified: tuple[str, ...], flag: bool) -> None:
    item = eng.item_from_disallowance(disallowance(), fake_engine(Recorder(), verified).rules_for)
    assert item.unverified_rule is flag


def test_disallowance_item_uses_the_engine_fields() -> None:
    d = replace_ns(disallowance(), pct=Decimal("1E+2"))
    item = eng.item_from_disallowance(d, fake_engine(Recorder()).rules_for)
    assert (item.kind, item.rule_id, item.amount, item.note) == (
        "not_deducted",
        "S-1",
        Decimal("60000.00"),
        "not deducted",
    )
    assert ("pct", "100") in item.figures


def replace_ns(ns: Any, **changes: Any) -> Any:
    return type(ns)(**{**vars(ns), **changes})


def test_finding_without_a_rule_keeps_rule_id_none() -> None:
    item = _item(finding(Kind.UNATTRIBUTED_TDS_ENTRY, rule_id=None))
    out = amap.to_finding(item, amap.BooksIndex.of(small_books()), detailed=False)
    assert out.rule_id is None and out.model_dump(mode="json")["rule_id"] is None


async def test_rules_follow_the_finding_year_not_as_of(tmp_path: Path) -> None:
    rec = Recorder(findings=(finding(), finding(Kind.LATE_DEPOSIT)), disallowances=(disallowance(),))
    tools = audit.make_tools(fake_engine(rec))
    ctx = context_for(small_books(), tmp_path)
    for name in ("tds_exceptions", "tds_disallowance"):
        run = _tool(tools, name)
        await run.run(ctx, run.args_model(handle="h", as_of=dt.date(2027, 1, 31)))
    assert rec.calls[0]["fy"] == "2025-26"  # the snapshot's year, not as_of's
    assert rec.rule_dates and set(rec.rule_dates) == {dt.date(2025, 4, 1)}


# --- items to Munim findings -------------------------------------------------------------------


def test_evidence_resolves_each_voucher_and_names_the_vendor_spelling_on_it() -> None:
    index = amap.BooksIndex.of(small_books())
    out = amap.to_finding(_item(finding(evidence=("g1", "g2", "g3"))), index, detailed=False)
    assert [(e.voucher_guid, e.voucher_number, e.ledger) for e in out.evidence] == [
        ("g1", "P-g1", "Shree Ganesh Ent."),
        ("g2", "P-g2", "Shri Ganesh Enterprises"),
        ("g3", "P-g3", "TDS on Contractors"),
    ]
    assert out.evidence[0].date == dt.date(2025, 9, 5) and out.evidence_total == 3
    assert (out.party, out.rule_id, out.financial_year) == ("Shri Ganesh Enterprises", "C1", "2025-26")


def test_evidence_is_capped_with_a_count_of_all() -> None:
    books = large_books(60)
    index = amap.BooksIndex.of(books)
    item = _item(finding(evidence=tuple(v.guid for v in books.vouchers)))
    concise = amap.to_finding(item, index, detailed=False)
    detailed = amap.to_finding(item, index, detailed=True)
    assert (len(concise.evidence), len(detailed.evidence)) == (amap.EVIDENCE_CONCISE, amap.EVIDENCE_DETAILED)
    assert concise.evidence_total == detailed.evidence_total == 60
    with pytest.raises(amap.EngineOutputError):  # a missing voucher past the cap still fails
        amap.to_finding(replace(item, evidence=(*item.evidence, "nope")), index, detailed=False)


def test_evidence_falls_back_to_the_first_line_when_nothing_is_debited() -> None:
    books = small_books()
    v = books.vouchers[3]
    credit_only = replace(v, entries=tuple(replace(e, is_debit=False) for e in v.entries))
    books = replace(books, vouchers=(*books.vouchers[:3], credit_only))
    out = amap.to_finding(_item(finding(evidence=("g3",))), amap.BooksIndex.of(books), detailed=False)
    assert out.evidence[0].ledger == "TDS on Contractors"


def test_evidence_missing_from_the_books_fails_loudly() -> None:
    index = amap.BooksIndex.of(small_books())
    with pytest.raises(amap.EngineOutputError):
        amap.to_finding(_item(finding(evidence=("nope",))), index, detailed=False)


def test_finding_without_evidence_fails_loudly() -> None:
    index = amap.BooksIndex.of(small_books())
    with pytest.raises(amap.EngineOutputError):
        amap.to_finding(_item(finding(evidence=())), index, detailed=False)


def test_voucher_without_lines_fails_loudly() -> None:
    books = small_books()
    books = replace(books, vouchers=(replace(books.vouchers[1], entries=()),))
    with pytest.raises(amap.EngineOutputError):
        amap.to_finding(_item(finding(evidence=("g1",))), amap.BooksIndex.of(books), detailed=False)


def test_explanation_is_the_engine_note_only() -> None:
    index = amap.BooksIndex.of(small_books())
    f = finding(note="engine note")
    assert amap.to_finding(_item(f), index, detailed=False).explanation == "engine note"
    detailed = amap.to_finding(_item(f), index, detailed=True).explanation
    assert (
        detailed
        == "engine note; base 120000.00, expected 2400.00, actual 0.00, shortfall 2400.00, interest 0.00"
    )
    dis = eng.item_from_disallowance(disallowance(), fake_engine(Recorder()).rules_for)
    assert amap.to_finding(dis, index, detailed=False).explanation == "not deducted"
    assert (
        amap.to_finding(dis, index, detailed=True).explanation
        == "not deducted; base 120000.00, pct 0.50, amount 60000.00"
    )


def test_totals_cover_every_row_by_kind() -> None:
    items = (_item(finding()), _item(finding()), _item(finding(Kind.PAN_MISSING, shortfall="0", actual="10")))
    totals = amap.kind_totals(items)
    assert [(t.kind, t.count, t.amount.amount) for t in totals] == [
        ("no_deduction", 2, "4800.00"),
        ("pan_missing", 1, "10.00"),
    ]


# --- the tools over a fake engine --------------------------------------------------------------


def _recorder() -> Recorder:
    return Recorder(
        findings=(finding(), finding(Kind.PAN_MISSING, shortfall="0", actual="10")),
        disallowances=(disallowance(),),
    )


@pytest.fixture
def rec() -> Recorder:
    return _recorder()


@pytest.fixture
def tools(rec: Recorder) -> tuple[Tool[Any, Any], ...]:
    return audit.make_tools(fake_engine(rec))


async def test_as_of_defaults_to_last_voucher_or_year_end(
    tools: tuple[Tool[Any, Any], ...], tmp_path: Path
) -> None:
    run = _tool(tools, "tds_exceptions")
    books = small_books()
    result = await run.run(context_for(books, tmp_path), run.args_model(handle="h"))
    assert result.as_of == dt.date(2026, 11, 20)  # the last voucher, after the year end
    early = replace(books, vouchers=books.vouchers[:3])
    result = await run.run(context_for(early, tmp_path), run.args_model(handle="h"))
    assert result.as_of == dt.date(2026, 3, 31)  # the year end, after the last voucher


async def test_as_of_before_the_year_is_refused(tools: tuple[Tool[Any, Any], ...], tmp_path: Path) -> None:
    run = _tool(tools, "tds_disallowance")
    with pytest.raises(MunimError) as info:
        await run.run(
            context_for(small_books(), tmp_path), run.args_model(handle="h", as_of=dt.date(2025, 3, 31))
        )
    assert info.value.code == BAD_INPUT


async def test_paging_runs_the_engine_once(
    tools: tuple[Tool[Any, Any], ...], rec: Recorder, tmp_path: Path
) -> None:
    run = _tool(tools, "tds_exceptions")
    ctx = context_for(small_books(), tmp_path)
    first = await run.run(ctx, run.args_model(handle="h", limit=1, as_of=AS_OF))
    assert len(first.findings) == 1 and first.page.total == 2 and first.page.truncated
    assert [t.kind for t in first.totals] == ["no_deduction", "pan_missing"]
    second = await run.run(
        ctx, run.args_model(handle="h", limit=1, as_of=AS_OF, cursor=first.page.next_cursor)
    )
    assert second.findings[0].kind == "pan_missing" and second.page.next_cursor is None
    dis = _tool(tools, "tds_disallowance")
    await dis.run(ctx, dis.args_model(handle="h", as_of=AS_OF))
    assert len(rec.calls) == 1  # one engine run served both pages and the other tool
    with pytest.raises(MunimError):
        await run.run(ctx, run.args_model(handle="h", limit=1, cursor=first.page.next_cursor))
    with pytest.raises(ValidationError):
        run.args_model(handle="h", limit=201)


async def test_results_carry_run_fields(tools: tuple[Tool[Any, Any], ...], tmp_path: Path) -> None:
    run = _tool(tools, "tds_disallowance")
    result = await run.run(context_for(small_books(), tmp_path), run.args_model(handle="h", as_of=AS_OF))
    assert result.total_disallowed.amount == "60000.00"
    assert (result.awaiting_review, result.warnings, result.warnings_total) == (
        1,
        ("Unbalanced voucher g9",),
        1,
    )
    assert result.unverified_rules == ("C1", "P1", "I1", "R1", "settings-2025-26")
    assert result.unverified_rules_total == 5
    assert result.findings[0].evidence[0].ledger == "Shree Ganesh Ent."


def _list_lengths(value: Any, path: str = "") -> list[tuple[str, int]]:
    """Every list or tuple inside a result, with its length, walked recursively."""
    if isinstance(value, BaseModel):
        return [x for k, v in value for x in _list_lengths(v, f"{path}.{k}")]
    if isinstance(value, dict):
        return [x for k, v in value.items() for x in _list_lengths(v, f"{path}.{k}")]
    if isinstance(value, (list, tuple)):
        return [(path, len(value)), *(x for v in value for x in _list_lengths(v, f"{path}[]"))]
    return []


@pytest.mark.parametrize("fmt", ["concise", "detailed"])
async def test_no_list_in_a_result_exceeds_its_cap(fmt: str, tmp_path: Path) -> None:
    books = large_books(3000)
    guids = tuple(v.guid for v in books.vouchers)
    kinds = list(Kind)
    many = tuple(finding(kinds[i % len(kinds)], evidence=guids[i : i + 500]) for i in range(1000))
    rec = Recorder(
        findings=many,
        disallowances=tuple(disallowance(guids[:900]) for _ in range(1000)),
        warnings=tuple(f"warning {i}" for i in range(1000)),
        unverified_rules=tuple(f"R{i}" for i in range(500)),
    )
    tools = audit.make_tools(fake_engine(rec))
    ctx = context_for(books, tmp_path)
    for tool in tools:
        result = await tool.run(
            ctx, tool.args_model(handle="h", limit=MAX_PAGE_SIZE, as_of=AS_OF, format=fmt)
        )
        lengths = _list_lengths(result)
        assert lengths and max(n for _, n in lengths) <= MAX_PAGE_SIZE
        cap = amap.EVIDENCE_CONCISE if fmt == "concise" else amap.EVIDENCE_DETAILED
        assert max(n for p, n in lengths if p.endswith(".evidence")) == cap
        assert len(result.warnings) == audit.MAX_WARNINGS and result.warnings_total == 1000
        assert (
            len(result.unverified_rules) == audit.MAX_UNVERIFIED_RULES
            and result.unverified_rules_total == 500
        )
        assert result.findings[0].evidence_total in {500, 900}


async def test_concurrent_calls_leave_no_folder(private_temp: Path, tmp_path: Path) -> None:
    rec = _recorder()
    tools = audit.make_tools(fake_engine(rec))
    run = _tool(tools, "tds_exceptions")
    ctx = context_for(small_books(), tmp_path)
    dates = [AS_OF + dt.timedelta(days=n) for n in range(8)]
    results = await asyncio.gather(*(run.run(ctx, run.args_model(handle="h", as_of=d)) for d in dates))
    assert [r.as_of for r in results] == dates
    assert len({c["run_dir"] for c in rec.calls}) == 8  # one folder a call
    assert _left(private_temp) == []


async def test_a_cancelled_call_removes_its_folder_before_it_returns(
    private_temp: Path, tmp_path: Path
) -> None:
    import threading

    hold = threading.Event()
    rec = Recorder(findings=(finding(),), hold=hold)
    run = _tool(audit.make_tools(fake_engine(rec)), "tds_exceptions")
    task = asyncio.ensure_future(
        run.run(context_for(small_books(), tmp_path), run.args_model(handle="h", as_of=AS_OF))
    )
    await asyncio.to_thread(rec.started.wait, 10)
    assert len(_left(private_temp)) == 1  # the engine is running in its folder
    task.cancel()
    asyncio.get_running_loop().call_later(0.05, hold.set)
    with pytest.raises(asyncio.CancelledError):
        await task
    assert hold.is_set() and _left(private_temp) == []


# --- docs ----------------------------------------------------------------------------------------


@pytest.mark.parametrize("doc", [audit.EXCEPTIONS_DOC, audit.DISALLOWANCE_DOC])
def test_docs_are_short_and_cover_every_parameter(doc: Any) -> None:
    assert docs.word_count(docs.render(doc)) <= MAX_DESCRIPTION_WORDS
    tool = _tool(audit.make_tools(fake_engine(Recorder())), doc.name)
    assert set(doc.params) == set(tool.args_model.model_fields)
    for limit in doc.limits:
        path, name = limit.test.split("::")
        assert path == "tests/tools/test_audit.py", "a limit's test must run without the engine"
        assert f"def {name}(" in (REPO / path).read_text(encoding="utf-8"), limit.test


# --- without the engine --------------------------------------------------------------------------

_BLOCKED = textwrap.dedent(
    """
    import sys
    from importlib.abc import MetaPathFinder

    class Block(MetaPathFinder):
        def find_spec(self, fullname, path, target=None):
            if fullname.split(".")[0] == "tdscheck":
                raise ModuleNotFoundError(f"No module named {fullname!r}", name=fullname)
            return None

    sys.meta_path.insert(0, Block())
    from munim import registry
    from munim.tools import audit
    names = [t.doc.name for t in registry.load_tools()]
    print(len(audit.TOOLS), "tds_exceptions" in names, "tds_disallowance" in names, "books_open" in names)
    """
)


def test_without_tdscheck_both_tools_are_absent_and_others_load() -> None:
    # A fresh interpreter, so blocking tdscheck leaves no state behind in this test session.
    out = subprocess.run(  # noqa: S603 (fixed arguments, this interpreter)
        [sys.executable, "-c", _BLOCKED],
        capture_output=True,
        text=True,
        cwd=REPO,
        check=False,
        timeout=120,
    )
    assert out.returncode == 0, out.stderr[-2000:]
    assert out.stdout.split() == ["0", "False", "False", "True"]


def test_load_engine_is_none_without_tdscheck(monkeypatch: pytest.MonkeyPatch) -> None:
    def missing(name: str) -> Any:
        raise ModuleNotFoundError("No module named 'tdscheck.pipeline'", name="tdscheck.pipeline")

    monkeypatch.setattr(audit.importlib, "import_module", missing)
    assert audit.load_engine() is None
    assert audit.tools_for(None) == ()


def test_other_import_errors_are_not_swallowed(monkeypatch: pytest.MonkeyPatch) -> None:
    def broken(name: str) -> Any:
        raise ModuleNotFoundError("No module named 'yaml'", name="yaml")

    monkeypatch.setattr(audit.importlib, "import_module", broken)
    with pytest.raises(ModuleNotFoundError):
        audit.load_engine()


# --- leftovers of a killed process ---------------------------------------------------------------


def _aged(folder: Path, hours: float) -> Path:
    folder.mkdir()
    (folder / "labels.db").write_text("x", encoding="utf-8", newline="\n")
    then = time.time() - hours * 3600
    os.utime(folder, (then, then))
    return folder


def test_old_leftover_folders_are_removed_at_the_start_of_a_run(
    private_temp: Path, caplog: pytest.LogCaptureFixture
) -> None:
    old = _aged(private_temp / f"{eng.TEMP_PREFIX}old", 2)
    young = _aged(private_temp / f"{eng.TEMP_PREFIX}young", 0.5)
    other = _aged(private_temp / "someone-else", 5)
    with caplog.at_level(logging.INFO, logger="munim.tools._audit_engine"):
        eng.run_engine(fake_engine(Recorder()), small_books(), "2025-26", AS_OF)
    assert not old.exists() and young.exists() and other.exists()
    assert str(old) in caplog.text


def test_a_leftover_that_cannot_be_removed_does_not_fail_the_call(
    private_temp: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    old = _aged(private_temp / f"{eng.TEMP_PREFIX}stuck", 2)
    real = eng.shutil.rmtree

    def held(path: Any) -> None:
        if Path(path) == old:
            raise PermissionError("held")
        real(path)

    monkeypatch.setattr(eng.shutil, "rmtree", held)
    with caplog.at_level(logging.WARNING, logger="munim.tools._audit_engine"):
        run = eng.run_engine(fake_engine(Recorder()), small_books(), "2025-26", AS_OF)
    assert run.as_of == AS_OF and old.exists()
    assert str(old) in caplog.text
    assert _left(private_temp) == [old]


# --- offline tools, for the description lint ------------------------------------------------------

_DESCRIBE = """
import json
from munim.tools import audit
print(json.dumps([[t.doc.model_dump(), t.args_model.model_json_schema(), t.result_model.model_json_schema()]
                  for t in audit.offline_tools()], sort_keys=True))
"""


def _described(blocked: bool) -> Any:
    code = (_BLOCKED.split("from munim import registry")[0] if blocked else "") + _DESCRIBE
    out = subprocess.run(  # noqa: S603 (fixed arguments, this interpreter)
        [sys.executable, "-c", code], capture_output=True, text=True, cwd=REPO, check=False, timeout=120
    )
    assert out.returncode == 0, out.stderr[-2000:]
    return json.loads(out.stdout)


def test_offline_tools_are_the_same_with_and_without_the_engine() -> None:
    without, here = _described(blocked=True), _described(blocked=False)
    assert without == here
    assert [d[0]["name"] for d in without] == ["tds_exceptions", "tds_disallowance"]


async def test_offline_tools_without_the_engine_say_how_to_get_it(tmp_path: Path) -> None:
    tools = audit.offline_tools_for(None)
    assert [t.doc for t in tools] == [audit.EXCEPTIONS_DOC, audit.DISALLOWANCE_DOC]
    for tool in tools:
        with pytest.raises(MunimError) as info:
            await tool.run(context_for(small_books(), tmp_path), tool.args_model(handle="h"))
        assert info.value.code == NOT_FOUND and "tdscheck" in info.value.fix
    engine = fake_engine(Recorder())
    assert [t.result_model for t in audit.offline_tools_for(engine)] == [
        audit.TdsExceptionsResult,
        audit.TdsDisallowanceResult,
    ]
