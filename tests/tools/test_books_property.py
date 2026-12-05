"""Property tests over generated books: every figure reconciles, whatever the spelling of a name.

The books mix ledgers with and without a master record, and spell each name in several cases and
with stray edge spaces, as Tally (which matches ledger names ignoring case) accepts.
"""

from __future__ import annotations

import datetime as dt
import random
from collections import defaultdict
from decimal import Decimal
from pathlib import Path

import pytest

from munim.books import Books, Entry, Voucher
from munim.util import total
from tests.support import context_for
from tests.tools.test_books_support import BANK, BIG_LEDGER, EXPENSE, GROUPS, call, dec, every_row, ledgers

GHOSTS = ("Ghost Traders", "Unknown Ledger")
NAMES = (BIG_LEDGER, "Small Vendor", BANK, EXPENSE, "TDS on Contractors 194C", *GHOSTS)
VENDORS = {BIG_LEDGER.casefold(), "small vendor"}


def _spell(rng: random.Random, name: str) -> str:
    return rng.choice([name, name.lower(), name.upper(), f" {name} "])


def _amounts(rng: random.Random, count: int) -> list[Decimal]:
    return [Decimal(rng.randint(1, 500_000)) / 100 for _ in range(count)]


def _voucher(rng: random.Random, i: int) -> Voucher:
    debits = _amounts(rng, rng.randint(1, 2))
    credits = _amounts(rng, rng.randint(0, 1))
    credits.append(total(debits) - total(credits))
    if credits[-1] <= 0:
        credits = [total(debits)]
    names = rng.sample(NAMES, len(debits) + len(credits))
    lines = [(n, a, True) for n, a in zip(names, debits, strict=False)]
    lines += [(n, a, False) for n, a in zip(names[len(debits) :], credits, strict=True)]
    return Voucher(
        guid=f"p-{i}",
        date=dt.date(2025, 4, 1) + dt.timedelta(days=rng.randint(0, 364)),
        vtype=rng.choice(["Purchase", "Payment", "Journal"]),
        number=f"P-{i}",
        narration="",
        entries=tuple(Entry(_spell(rng, n), a, dr) for n, a, dr in lines),
    )


def _books(seed: int) -> Books:
    rng = random.Random(seed)  # noqa: S311 - seeded test data, not cryptography
    vouchers = tuple(_voucher(rng, i) for i in range(120))
    return Books(company="Generated", groups=GROUPS, ledgers=ledgers(), vouchers=vouchers)


def _key(name: str) -> str:
    return name.strip().casefold()


def _expected_vendors(books: Books) -> dict[str, list[Decimal]]:
    """billed, paid and other debits per vendor, worked out here from the raw entries."""
    out: dict[str, list[Decimal]] = defaultdict(lambda: [Decimal(0)] * 3)
    for v in books.vouchers:
        pays = any(not e.is_debit and _key(e.ledger) == _key(BANK) for e in v.entries)
        for e in v.entries:
            if _key(e.ledger) in VENDORS:
                slot = 0 if not e.is_debit else 1 if pays else 2
                out[_key(e.ledger)][slot] += e.amount
    return out


SEEDS = [1, 7, 42, 2025, 31337]


@pytest.mark.parametrize("seed", SEEDS)
async def test_trial_balance_reconciles_on_generated_books(tmp_path: Path, seed: int) -> None:
    books = _books(seed)
    ctx = context_for(books, tmp_path)
    result = await call("trial_balance", ctx)
    rows = await every_row("trial_balance", ctx, 200)
    assert result.debit_movement == result.credit_movement
    for r in rows:
        assert dec(r.net_movement) == dec(r.debit_movement) - dec(r.credit_movement)
    assert sum(r.evidence_total for r in rows) == sum(len(v.entries) for v in books.vouchers)
    assert len(rows) == len({_key(e.ledger) for v in books.vouchers for e in v.entries})
    used_ghosts = {_key(e.ledger) for v in books.vouchers for e in v.entries} & {_key(g) for g in GHOSTS}
    assert result.unclassified_ledgers == len(used_ghosts)


@pytest.mark.parametrize("seed", SEEDS)
async def test_vendor_figures_reconcile_on_generated_books(tmp_path: Path, seed: int) -> None:
    books = _books(seed)
    result = await call("vendor_payments", context_for(books, tmp_path), limit=200)
    expected = _expected_vendors(books)
    assert {_key(r.party): [dec(r.billed), dec(r.paid), dec(r.other_debits)] for r in result.rows} == expected
    for r in result.rows:
        assert dec(r.net) == dec(r.billed) - dec(r.paid) - dec(r.other_debits)
    ghosts = [e for v in books.vouchers for e in v.entries if _key(e.ledger) in {_key(g) for g in GHOSTS}]
    assert result.unclassified_entries == len(ghosts)
    assert dec(result.unclassified_amount) == total(e.amount for e in ghosts)


@pytest.mark.parametrize("seed", SEEDS[:2])
async def test_statement_agrees_with_trial_balance_on_generated_books(tmp_path: Path, seed: int) -> None:
    ctx = context_for(_books(seed), tmp_path)
    for row in await every_row("trial_balance", ctx, 200):
        statement = await call("ledger_statement", ctx, ledger=row.ledger.upper())
        assert (statement.debit, statement.credit) == (row.debit_movement, row.credit_movement)
        assert dec(statement.net) == dec(statement.debit) - dec(statement.credit)
