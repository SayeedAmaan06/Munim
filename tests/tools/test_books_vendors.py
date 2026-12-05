"""vendor_payments: billed by and paid to each vendor, combined by PAN."""

from __future__ import annotations

from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest

from munim.books import Ledger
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


async def _row_for(tmp_path: Path, ledger: str, **kwargs: Any) -> Any:
    ctx = context_for(acme_books(), tmp_path)
    rows = await every_row("vendor_payments", ctx, 200, **kwargs)
    return next(r for r in rows if ledger in r.ledgers)


async def test_vendors_combine_by_pan(tmp_path: Path) -> None:
    ctx = context_for(acme_books(), tmp_path)
    rows = await every_row("vendor_payments", ctx, 200)
    ganesh = [r for r in rows if r.pan == "AAACG1234F"]
    assert len(ganesh) == 1
    row = ganesh[0]
    assert row.ledgers == ("Shree Ganesh Ent.", "Shri Ganesh Enterprises")
    statements = [await call("ledger_statement", ctx, ledger=name) for name in row.ledgers]
    assert dec(row.billed) == total(dec(s.credit) for s in statements) == Decimal("120000.00")
    assert dec(row.paid) + dec(row.other_debits) == total(dec(s.debit) for s in statements)
    assert dec(row.net) == -total(dec(s.net) for s in statements)
    assert all(r.party != "Shree Ganesh Ent." for r in rows if r is not row)


async def test_vendor_names_match_as_tally_does_and_unknown_ledgers_are_counted(tmp_path: Path) -> None:
    # the silent-failure reviewer's trigger: a bill spelled in lower case, a bank spelled in lower
    # case, and a bill on a ledger with no master record
    extra = (
        Ledger("ABC Traders", "Sundry Creditors", None, None),
        Ledger("HDFC", "Bank Accounts", None, None),
    )
    books = book_of(
        voucher("g1", "2025-05-01", (EXPENSE, "1000.00", True), ("abc traders", "1000.00", False)),
        voucher("g2", "2025-05-09", ("ABC Traders", "400.00", True), ("hdfc", "400.00", False)),
        voucher("g3", "2025-05-10", (EXPENSE, "250.00", True), ("Ghost Co", "250.00", False)),
        extra=extra,
    )
    result = await call("vendor_payments", context_for(books, tmp_path))
    abc = next(r for r in result.rows if r.party == "ABC Traders")
    assert abc.ledgers == ("ABC Traders",)
    assert (abc.billed.amount, abc.paid.amount, abc.other_debits.amount, abc.net.amount) == (
        "1000.00",
        "400.00",
        "0.00",
        "600.00",
    )
    assert abc.evidence_total == 2
    assert (result.unclassified_entries, result.unclassified_amount.amount) == (1, "250.00")


async def test_vendor_payment_through_bank_is_paid(tmp_path: Path) -> None:
    row = await _row_for(tmp_path, "Om Stationers")
    assert row.pan is None
    assert (row.billed.amount, row.paid.amount, row.other_debits.amount, row.net.amount) == (
        "5000.00",
        "5000.00",
        "0.00",
        "0.00",
    )


async def test_vendor_debit_without_bank_is_other_debit(tmp_path: Path) -> None:
    row = await _row_for(tmp_path, "Sharma Roadlines")
    assert (row.billed.amount, row.paid.amount, row.other_debits.amount, row.net.amount) == (
        "50000.00",
        "0.00",
        "1000.00",
        "49000.00",
    )


async def test_vendor_period_filter(tmp_path: Path) -> None:
    row = await _row_for(tmp_path, "Landlord", date_from="2025-03-01", date_to="2025-04-30")
    assert row.billed.amount == "108000.00"


async def test_vendor_totals_equal_the_sum_of_every_row(tmp_path: Path) -> None:
    ctx = context_for(acme_books(), tmp_path)
    result = await call("vendor_payments", ctx, limit=2)
    rows = await every_row("vendor_payments", ctx, 3)
    for name in ("billed", "paid", "other_debits", "net"):
        assert dec(getattr(result, name)) == total(dec(getattr(r, name)) for r in rows), name
    for r in rows:
        assert dec(r.net) == dec(r.billed) - dec(r.paid) - dec(r.other_debits)


@pytest.mark.parametrize("page_size", [1, 2, 5, 200])
async def test_vendor_paging_returns_every_vendor_once(tmp_path: Path, page_size: int) -> None:
    ctx = context_for(acme_books(), tmp_path)
    everything = await call("vendor_payments", ctx, limit=200)
    rows = await every_row("vendor_payments", ctx, page_size)
    assert [r.ledgers for r in rows] == [r.ledgers for r in everything.rows]
    assert len({r.ledgers for r in rows}) == len(rows)


async def test_vendor_page_is_bounded(tmp_path: Path) -> None:
    ctx = context_for(many_vendor_books(260), tmp_path)
    first = await call("vendor_payments", ctx)
    assert len(first.rows) == 50 and first.page.truncated and first.page.total == 260
    widest = await call("vendor_payments", ctx, limit=200)
    assert len(widest.rows) == 200 and widest.page.next_cursor is not None
    await assert_limit_refused("vendor_payments", ctx)
    rows = await every_row("vendor_payments", ctx, 200)
    assert dec(first.billed) == total(dec(r.billed) for r in rows)


async def test_vendors_without_a_valid_pan_stay_apart(tmp_path: Path) -> None:
    extra = (
        Ledger("Bad Pan One", "Sundry Creditors", "AAAC1234", None),
        Ledger("Bad Pan Two", "Sundry Creditors", "AAAC1234", None),
        Ledger("ABCDE1234F", "Sundry Creditors", None, None),  # a PAN-shaped name is not a PAN
    )
    books = book_of(
        *(
            voucher(f"g{i}", "2025-05-01", (EXPENSE, "10.00", True), (name, "10.00", False))
            for i, name in enumerate(["Bad Pan One", "Bad Pan Two", "ABCDE1234F"])
        ),
        extra=extra,
    )
    rows = await every_row("vendor_payments", context_for(books, tmp_path), 200)
    assert sorted(r.ledgers for r in rows) == [("ABCDE1234F",), ("Bad Pan One",), ("Bad Pan Two",)]
    assert all(r.pan is None for r in rows)


async def test_vendor_refund_through_bank_is_billed_not_paid(tmp_path: Path) -> None:
    books = book_of(voucher("g1", "2025-05-01", (BANK, "9.00", True), ("Small Vendor", "9.00", False)))
    rows = await every_row("vendor_payments", context_for(books, tmp_path), 200)
    assert (rows[0].billed.amount, rows[0].paid.amount) == ("9.00", "0.00")  # credited means billed


async def test_vendor_evidence_is_bounded_by_format(tmp_path: Path) -> None:
    ctx = big_context(tmp_path, count=30)
    detailed = await call("vendor_payments", ctx, format="detailed")
    big = next(r for r in detailed.rows if r.ledgers == (BIG_LEDGER,))
    assert big.evidence_total == 30 and len(big.evidence) == 20
    assert all(e.ledger == BIG_LEDGER for e in big.evidence)
    concise = await call("vendor_payments", ctx)
    big = next(r for r in concise.rows if r.ledgers == (BIG_LEDGER,))
    assert len(big.evidence) == 3


async def test_vendor_period_outside_the_loaded_window_is_refused(tmp_path: Path) -> None:
    ctx = big_context(tmp_path, count=12)
    with pytest.raises(MunimError) as err:
        await call("vendor_payments", ctx, date_from="2024-04-01", date_to="2025-03-31")
    assert err.value.code == BAD_INPUT
    partial = await call("vendor_payments", ctx, date_to="2026-03-31")
    assert partial.period.complete is False


async def test_vendor_cursor_is_refused_by_another_query(tmp_path: Path) -> None:
    ctx = context_for(acme_books(), tmp_path)
    first = await call("vendor_payments", ctx, limit=1)
    with pytest.raises(MunimError) as err:
        await call("vendor_payments", ctx, limit=1, date_to="2025-12-31", cursor=first.page.next_cursor)
    assert err.value.code == BAD_INPUT
