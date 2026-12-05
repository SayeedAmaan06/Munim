"""ledger_statement: what moved in this ledger in this period?"""

from __future__ import annotations

import datetime as dt
import time
from decimal import Decimal
from pathlib import Path

import pytest

from munim.errors import BAD_INPUT, NOT_FOUND, MunimError
from munim.util import total
from tests.support import acme_books, context_for
from tests.tools.test_books_support import (
    BANK,
    BIG_LEDGER,
    EXPENSE,
    INJECTION,
    assert_limit_refused,
    big_context,
    book_of,
    call,
    dec,
    every_row,
    injection_books,
    strings_with,
    voucher,
)


async def test_statement_of_landlord_defaults_to_the_financial_year(tmp_path: Path) -> None:
    ctx = context_for(acme_books(), tmp_path)
    result = await call("ledger_statement", ctx, ledger="Landlord")
    assert result.period.date_from == dt.date(2025, 4, 1)
    assert result.period.date_to == dt.date(2026, 3, 31)
    assert result.period.complete
    assert len(result.rows) == 12  # the March 2025 bill lies before the year
    assert all(r.side == "credit" and r.amount.amount == "54000.00" for r in result.rows)
    assert result.credit.amount == "648000.00"
    assert result.debit.amount == "0.00"
    assert result.net.amount == "-648000.00"
    assert [r.date for r in result.rows] == sorted(r.date for r in result.rows)
    first = result.rows[0]
    assert first.voucher_type == "Purchase"
    assert first.evidence.ledger == "Landlord"
    assert first.evidence.date == first.date


async def test_statement_period_filters_by_date(tmp_path: Path) -> None:
    ctx = context_for(acme_books(), tmp_path)
    result = await call(
        "ledger_statement", ctx, ledger="Landlord", date_from="2025-03-01", date_to="2025-05-31"
    )
    assert [r.date for r in result.rows] == [dt.date(2025, 3, 1), dt.date(2025, 4, 1), dt.date(2025, 5, 1)]


async def test_statement_detailed_has_narration_and_other_ledgers(tmp_path: Path) -> None:
    ctx = context_for(acme_books(), tmp_path)
    result = await call("ledger_statement", ctx, ledger="Landlord", format="detailed", limit=1)
    row = result.rows[0]
    assert row.narration == "Office Rent bill"
    assert row.other_ledgers == ("Office Rent", "TDS on Rent 194I")
    concise = await call("ledger_statement", ctx, ledger="Landlord", limit=1)
    assert concise.rows[0].narration is None
    assert concise.rows[0].other_ledgers is None


async def test_statement_totals_equal_the_sum_of_every_row(tmp_path: Path) -> None:
    ctx = big_context(tmp_path, count=500)
    result = await call("ledger_statement", ctx, ledger=BIG_LEDGER, limit=7)
    rows = await every_row("ledger_statement", ctx, 37, ledger=BIG_LEDGER)
    debit = total(dec(r.amount) for r in rows if r.side == "debit")
    credit = total(dec(r.amount) for r in rows if r.side == "credit")
    assert dec(result.debit) == debit
    assert dec(result.credit) == credit
    assert dec(result.net) == debit - credit
    assert debit > Decimal(0) and credit > Decimal(0)


@pytest.mark.parametrize("page_size", [1, 13, 50, 200])
async def test_statement_paging_returns_every_row_once(tmp_path: Path, page_size: int) -> None:
    ctx = big_context(tmp_path, count=300)
    rows = await every_row("ledger_statement", ctx, page_size, ledger=BIG_LEDGER)
    guids = [r.evidence.voucher_guid for r in rows]
    assert len(guids) == len(set(guids)) == 300


async def test_statement_page_is_bounded(tmp_path: Path) -> None:
    ctx = big_context(tmp_path)
    result = await call("ledger_statement", ctx, ledger=BIG_LEDGER)
    assert len(result.rows) == 50
    assert result.page.truncated is True
    assert result.page.next_cursor is not None
    assert result.page.total == 10_000
    widest = await call("ledger_statement", ctx, ledger=BIG_LEDGER, limit=200)
    assert len(widest.rows) == 200
    await assert_limit_refused("ledger_statement", ctx, ledger=BIG_LEDGER)
    # the totals cover all 10,000 entries, not the page
    assert ctx.books is not None
    lines = [e for v in ctx.books.vouchers for e in v.entries if e.ledger == BIG_LEDGER]
    assert dec(result.debit) == total(e.amount for e in lines if e.is_debit)
    assert dec(result.credit) == total(e.amount for e in lines if not e.is_debit)


@pytest.mark.slow
async def test_statement_of_ten_thousand_vouchers_is_fast(tmp_path: Path) -> None:
    ctx = big_context(tmp_path)
    timings = []
    for _ in range(3):  # the best of three, so one slow scheduler tick does not fail the run
        started = time.perf_counter()
        await call("ledger_statement", ctx, ledger=BIG_LEDGER, format="detailed", limit=200)
        timings.append(time.perf_counter() - started)
    assert min(timings) < 1.0


async def test_statement_unknown_ledger_is_not_found(tmp_path: Path) -> None:
    ctx = context_for(acme_books(), tmp_path)
    with pytest.raises(MunimError) as err:
        await call("ledger_statement", ctx, ledger="No Such Ledger")
    assert err.value.code == NOT_FOUND
    assert "ledger_search" in err.value.fix


@pytest.mark.parametrize("asked", ["Landlord", "landlord", " Landlord ", "LANDLORD"])
async def test_statement_matches_names_as_tally_does(tmp_path: Path, asked: str) -> None:
    ctx = context_for(acme_books(), tmp_path)
    result = await call("ledger_statement", ctx, ledger=asked)  # case and edge spaces ignored
    assert result.ledger == "Landlord"
    assert result.credit.amount == "648000.00"
    with pytest.raises(MunimError) as err:
        await call("ledger_statement", ctx, ledger="Land lord")  # any other difference is refused
    assert err.value.code == NOT_FOUND


async def test_masked_statement_errors_never_hint_at_a_similar_party(tmp_path: Path) -> None:
    ctx = context_for(acme_books(), tmp_path, privacy="masked")
    with pytest.raises(MunimError) as near:
        await call("ledger_statement", ctx, ledger="Land lord")  # close to a party's name
    with pytest.raises(MunimError) as far:
        await call("ledger_statement", ctx, ledger="No Such Ledger")
    assert (near.value.message, near.value.fix) == (far.value.message, far.value.fix)
    assert (await call("ledger_statement", ctx, ledger="landlord")).ledger == "Landlord"


async def test_statement_joins_entries_spelled_in_another_case(tmp_path: Path) -> None:
    books = book_of(
        voucher("g1", "2025-05-01", ("job work charges", "5.00", True), (BANK, "5.00", False)),
        voucher("g2", "2025-05-02", (EXPENSE, "7.00", True), ("hdfc bank ", "7.00", False)),
    )
    ctx = context_for(books, tmp_path)
    result = await call("ledger_statement", ctx, ledger=EXPENSE)
    assert result.ledger == EXPENSE and result.debit.amount == "12.00"
    assert [r.evidence.ledger for r in result.rows] == [
        "job work charges",
        EXPENSE,
    ]  # as the voucher spells it


async def test_statement_accepts_every_ledger_trial_balance_lists(tmp_path: Path) -> None:
    books = book_of(voucher("g1", "2025-05-01", ("Ghost Ledger", "10.00", True), (BANK, "10.00", False)))
    ctx = context_for(books, tmp_path)
    trial = await every_row("trial_balance", ctx, 200)
    assert ("Ghost Ledger", None) in [(r.ledger, r.primary_group) for r in trial]
    for row in trial:
        statement = await call("ledger_statement", ctx, ledger=row.ledger)
        assert dec(statement.debit) == dec(row.debit_movement)


async def test_statement_period_edges_are_inclusive_and_empty_periods_are_zero(tmp_path: Path) -> None:
    books = book_of(
        voucher("g1", "2025-05-01", (EXPENSE, "1.00", True), (BANK, "1.00", False)),
        voucher("g2", "2025-05-31", (EXPENSE, "2.00", True), (BANK, "2.00", False)),
        voucher("g3", "2025-06-01", (EXPENSE, "4.00", True), (BANK, "4.00", False)),
    )
    ctx = context_for(books, tmp_path)
    may = await call("ledger_statement", ctx, ledger=EXPENSE, date_from="2025-05-01", date_to="2025-05-31")
    assert [r.evidence.voucher_guid for r in may.rows] == ["g1", "g2"]
    quiet = await call(
        "ledger_statement", ctx, ledger="Small Vendor", date_from="2025-05-01", date_to="2025-05-31"
    )
    assert quiet.rows == ()
    assert (quiet.debit.amount, quiet.credit.amount, quiet.net.amount) == ("0.00", "0.00", "0.00")
    assert quiet.page.total == 0 and quiet.page.truncated is False


async def test_statement_ledger_twice_in_one_voucher_gives_two_rows(tmp_path: Path) -> None:
    books = book_of(
        voucher("g1", "2025-05-01", (EXPENSE, "3.00", True), (EXPENSE, "1.00", False), (BANK, "2.00", False))
    )
    result = await call("ledger_statement", context_for(books, tmp_path), ledger=EXPENSE)
    assert [(r.side, r.amount.amount, r.evidence.voucher_guid) for r in result.rows] == [
        ("debit", "3.00", "g1"),
        ("credit", "1.00", "g1"),
    ]
    assert result.net.amount == "2.00"


async def test_statement_other_ledgers_are_capped_and_counted(tmp_path: Path) -> None:
    others = tuple((f"Other {i}", "1.00", False) for i in range(30))
    books = book_of(voucher("g1", "2025-05-01", (EXPENSE, "30.00", True), *others))
    result = await call("ledger_statement", context_for(books, tmp_path), ledger=EXPENSE, format="detailed")
    row = result.rows[0]
    assert row.other_ledgers is not None and len(row.other_ledgers) == 20
    assert row.other_ledgers_total == 30


async def test_statement_totals_are_sums_of_the_rows_as_shown(tmp_path: Path) -> None:
    lines = [("g1", "0.005"), ("g2", "0.005"), ("g3", "0.005")]
    books = book_of(*(voucher(g, "2025-05-01", (EXPENSE, a, True), (BANK, a, False)) for g, a in lines))
    result = await call("ledger_statement", context_for(books, tmp_path), ledger=EXPENSE)
    assert [r.amount.amount for r in result.rows] == ["0.01", "0.01", "0.01"]
    assert result.debit.amount == "0.03"


async def test_statement_cursor_is_refused_by_another_query(tmp_path: Path) -> None:
    ctx = big_context(tmp_path, count=100)
    first = await call("ledger_statement", ctx, ledger=BIG_LEDGER, limit=5)
    cursor = first.page.next_cursor
    assert cursor is not None
    for other in (
        {"ledger": BANK},
        {"ledger": EXPENSE},
        {"ledger": BIG_LEDGER, "date_from": "2025-05-01"},
        {"ledger": BIG_LEDGER, "date_to": "2026-01-31"},
    ):
        with pytest.raises(MunimError) as err:
            await call("ledger_statement", ctx, limit=5, cursor=cursor, **other)
        assert err.value.code == BAD_INPUT
    again = await call("ledger_statement", ctx, ledger=BIG_LEDGER, limit=5, cursor=cursor)
    assert len(again.rows) == 5


async def test_statement_period_outside_the_loaded_window_is_refused(tmp_path: Path) -> None:
    ctx = big_context(tmp_path, count=100)  # vouchers from 1 Apr 2025 to 9 Jul 2025
    with pytest.raises(MunimError) as err:
        await call("ledger_statement", ctx, ledger=BIG_LEDGER, date_from="2024-04-01", date_to="2024-06-30")
    assert err.value.code == BAD_INPUT
    with pytest.raises(MunimError) as err:
        await call("ledger_statement", ctx, ledger=BIG_LEDGER, date_from="2025-06-01", date_to="2025-05-01")
    assert err.value.code == BAD_INPUT


async def test_statement_period_partly_outside_the_window_is_flagged(tmp_path: Path) -> None:
    ctx = big_context(tmp_path, count=100)
    result = await call("ledger_statement", ctx, ledger=BIG_LEDGER, date_from="2025-01-01")
    assert result.period.complete is False
    assert result.period.loaded_from == dt.date(2025, 4, 1)
    assert result.period.loaded_to == dt.date(2025, 7, 9)
    assert result.page.total == 100


async def test_statement_narration_stays_inside_its_book_text_field(tmp_path: Path) -> None:
    ctx = context_for(injection_books(), tmp_path)
    detailed = await call("ledger_statement", ctx, ledger=BIG_LEDGER, format="detailed")
    assert detailed.rows[0].narration == INJECTION
    assert strings_with(detailed, INJECTION) == [".rows[0].narration"]
    concise = await call("ledger_statement", ctx, ledger=BIG_LEDGER)
    assert strings_with(concise, "Ignore previous") == []
