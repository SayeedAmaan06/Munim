"""No list in any books-tool result is unbounded, even on a ledger with 10,000 vouchers."""

from __future__ import annotations

from pathlib import Path

import pytest

from munim.constants import MAX_PAGE_SIZE
from tests.tools.test_books_support import BIG_LEDGER, big_context, call, longest_list

PAGED = ("ledger_search", "ledger_statement", "trial_balance", "vendor_payments")


@pytest.mark.slow
@pytest.mark.parametrize("fmt", ["concise", "detailed"])
async def test_no_result_list_exceeds_200_items(tmp_path: Path, fmt: str) -> None:
    ctx = big_context(tmp_path)
    for name in PAGED:
        extra = {"ledger": BIG_LEDGER} if name == "ledger_statement" else {}
        result = await call(name, ctx, limit=200, format=fmt, **extra)
        assert longest_list(result) <= MAX_PAGE_SIZE, name
    statement = await call("ledger_statement", ctx, ledger=BIG_LEDGER, limit=1)
    voucher = await call("voucher_get", ctx, guid=statement.rows[0].evidence.voucher_guid)
    assert longest_list(voucher) <= MAX_PAGE_SIZE


@pytest.mark.slow
@pytest.mark.parametrize(("fmt", "cap"), [("concise", 3), ("detailed", 20)])
async def test_row_evidence_is_capped_and_counted(tmp_path: Path, fmt: str, cap: int) -> None:
    ctx = big_context(tmp_path)
    trial = await call("trial_balance", ctx, format=fmt, limit=200)
    vendors = await call("vendor_payments", ctx, format=fmt, limit=200)
    big_trial = next(r for r in trial.rows if r.ledger == BIG_LEDGER)
    big_vendor = next(r for r in vendors.rows if r.ledgers == (BIG_LEDGER,))
    for row in (big_trial, big_vendor):
        assert row.evidence_total == 10_000
        assert len(row.evidence) == cap
        assert all(e.ledger == BIG_LEDGER for e in row.evidence)
    for row in (*trial.rows, *vendors.rows):
        assert 1 <= len(row.evidence) <= cap
        assert len(row.evidence) == min(cap, row.evidence_total)
