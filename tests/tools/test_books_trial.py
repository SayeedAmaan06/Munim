"""trial_balance: ledger and group movements between two dates."""

from __future__ import annotations

import datetime as dt
from collections import defaultdict
from decimal import Decimal
from pathlib import Path

import pytest

from munim.errors import BAD_INPUT, MunimError
from munim.util import total
from tests.support import acme_books, context_for
from tests.tools.test_books_support import (
    BANK,
    BIG_LEDGER,
    EXPENSE,
    assert_limit_refused,
    big_context,
    book_of,
    call,
    dec,
    every_row,
    many_vendor_books,
    voucher,
)


async def test_trial_balance_debits_equal_credits_on_acme(tmp_path: Path) -> None:
    ctx = context_for(acme_books(), tmp_path)
    result = await call("trial_balance", ctx)
    assert result.period.date_from == dt.date(2025, 4, 1)
    assert result.period.date_to == dt.date(2026, 3, 31)
    assert result.debit_movement == result.credit_movement
    assert result.difference.amount == "0.00"
    assert dec(result.debit_movement) > Decimal(0)


async def test_trial_balance_rows_carry_group_and_movement(tmp_path: Path) -> None:
    ctx = context_for(acme_books(), tmp_path)
    rows = await every_row("trial_balance", ctx, 200, as_of="2025-09-30")
    by_name = {r.ledger: r for r in rows}
    landlord = by_name["Landlord"]
    assert landlord.primary_group == "Sundry Creditors"
    assert landlord.credit_movement.amount == "324000.00"  # April to September, 6 x 54,000
    assert landlord.debit_movement.amount == "0.00"
    assert landlord.net_movement.amount == "-324000.00"
    shri = by_name["Shri Ganesh Enterprises"]
    assert shri.credit_movement.amount == "60000.00"
    assert shri.evidence_total == 2


async def test_trial_balance_is_movement_not_closing_balance(tmp_path: Path) -> None:
    books = book_of(
        voucher("g1", "2025-04-10", (EXPENSE, "100.00", True), (BANK, "100.00", False)),
        voucher("g2", "2025-06-10", (EXPENSE, "7.00", True), (BANK, "7.00", False)),
    )
    ctx = context_for(books, tmp_path)
    result = await call("trial_balance", ctx, date_from="2025-06-01", as_of="2025-06-30")
    expense = next(r for r in result.rows if r.ledger == EXPENSE)
    # the April voucher lies before the period and is not carried in as an opening balance
    assert expense.debit_movement.amount == "7.00"
    assert [e.voucher_guid for e in expense.evidence] == ["g2"]
    assert not any("balance" in name for name in type(expense).model_fields)


async def test_trial_balance_totals_equal_the_sum_of_every_row(tmp_path: Path) -> None:
    ctx = context_for(acme_books(), tmp_path)
    result = await call("trial_balance", ctx, limit=3)
    rows = await every_row("trial_balance", ctx, 4)
    assert dec(result.debit_movement) == total(dec(r.debit_movement) for r in rows)
    assert dec(result.credit_movement) == total(dec(r.credit_movement) for r in rows)
    groups: dict[str | None, list[Decimal]] = defaultdict(lambda: [Decimal(0), Decimal(0)])
    for r in rows:
        groups[r.primary_group][0] += dec(r.debit_movement)
        groups[r.primary_group][1] += dec(r.credit_movement)
    assert {g.primary_group: [dec(g.debit_movement), dec(g.credit_movement)] for g in result.groups} == groups
    assert sum(g.ledgers for g in result.groups) == len(rows) == result.page.total


@pytest.mark.parametrize("page_size", [1, 5, 9, 200])
async def test_trial_balance_paging_returns_every_ledger_once(tmp_path: Path, page_size: int) -> None:
    ctx = context_for(acme_books(), tmp_path)
    everything = await call("trial_balance", ctx, limit=200)
    rows = await every_row("trial_balance", ctx, page_size)
    assert [r.ledger for r in rows] == [r.ledger for r in everything.rows]
    assert len({r.ledger for r in rows}) == len(rows)


async def test_trial_balance_page_is_bounded(tmp_path: Path) -> None:
    ctx = context_for(many_vendor_books(260), tmp_path)  # 261 ledgers move
    first = await call("trial_balance", ctx)
    assert len(first.rows) == 50 and first.page.truncated and first.page.total == 261
    widest = await call("trial_balance", ctx, limit=200)
    assert len(widest.rows) == 200 and widest.page.next_cursor is not None
    await assert_limit_refused("trial_balance", ctx)
    rows = await every_row("trial_balance", ctx, 200)
    assert dec(first.debit_movement) == total(dec(r.debit_movement) for r in rows)
    assert dec(first.credit_movement) == total(dec(r.credit_movement) for r in rows)


async def test_trial_balance_lists_a_ledger_without_a_master(tmp_path: Path) -> None:
    books = book_of(voucher("g1", "2025-05-01", ("Ghost Ledger", "10.00", True), (BANK, "10.00", False)))
    result = await call("trial_balance", context_for(books, tmp_path))
    assert [(r.ledger, r.primary_group) for r in result.rows] == [
        ("Ghost Ledger", None),
        (BANK, "Bank Accounts"),
    ]
    assert result.unclassified_ledgers == 1


async def test_trial_balance_joins_names_differing_only_in_case(tmp_path: Path) -> None:
    books = book_of(
        voucher("g1", "2025-05-01", (EXPENSE, "5.00", True), ("hdfc bank", "5.00", False)),
        voucher("g2", "2025-05-02", (" job work charges", "2.00", True), (BANK, "2.00", False)),
    )
    result = await call("trial_balance", context_for(books, tmp_path))
    assert [(r.ledger, r.debit_movement.amount, r.credit_movement.amount) for r in result.rows] == [
        (BANK, "0.00", "7.00"),
        (EXPENSE, "7.00", "0.00"),
    ]
    assert result.unclassified_ledgers == 0


async def test_trial_balance_detailed_carries_more_evidence(tmp_path: Path) -> None:
    ctx = big_context(tmp_path, count=30)
    rows = await every_row("trial_balance", ctx, 200, format="detailed")
    big = next(r for r in rows if r.ledger == BIG_LEDGER)
    assert big.evidence_total == 30 and len(big.evidence) == 20
    concise = await call("trial_balance", ctx)
    big = next(r for r in concise.rows if r.ledger == BIG_LEDGER)
    assert len(big.evidence) == 3
    assert all(e.ledger == BIG_LEDGER for e in big.evidence)


async def test_trial_balance_period_outside_the_loaded_window_is_refused(tmp_path: Path) -> None:
    ctx = big_context(tmp_path, count=30)
    with pytest.raises(MunimError) as err:
        await call("trial_balance", ctx, date_from="2027-04-01", as_of="2028-03-31")
    assert err.value.code == BAD_INPUT


async def test_trial_balance_cursor_is_refused_by_another_query(tmp_path: Path) -> None:
    ctx = context_for(acme_books(), tmp_path)
    first = await call("trial_balance", ctx, limit=2)
    with pytest.raises(MunimError) as err:
        await call("trial_balance", ctx, limit=2, as_of="2025-12-31", cursor=first.page.next_cursor)
    assert err.value.code == BAD_INPUT
