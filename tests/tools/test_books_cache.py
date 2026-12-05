"""The per-snapshot index: built once, reused across calls and pages, bounded, and invisible in results."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from munim.tools import _books_vendors
from munim.tools._books_index import CACHE_SNAPSHOTS, INDEX
from tests.support import acme_books, context_for
from tests.tools.test_books_support import BIG_LEDGER, big_books, call, every_row

CALLS: list[tuple[str, dict[str, Any]]] = [
    ("ledger_search", {"query": "an"}),
    ("ledger_statement", {"ledger": "Landlord", "format": "detailed"}),
    ("ledger_statement", {"ledger": "landlord", "date_from": "2025-03-01", "date_to": "2025-09-30"}),
    ("voucher_get", {"guid": "acme-guid-0003"}),
    ("trial_balance", {"limit": 200}),
    ("trial_balance", {"as_of": "2025-09-30", "format": "detailed", "limit": 7}),
    ("vendor_payments", {"limit": 200, "format": "detailed"}),
    ("vendor_payments", {"date_from": "2025-06-01", "date_to": "2025-12-31"}),
]


def _clear() -> None:
    INDEX.clear()
    _books_vendors._CLASSIFIED.clear()


@pytest.mark.parametrize(("name", "kwargs"), CALLS, ids=[f"{n}-{i}" for i, (n, _) in enumerate(CALLS)])
async def test_cold_and_warm_cache_give_the_same_result(
    tmp_path: Path, name: str, kwargs: dict[str, Any]
) -> None:
    ctx = context_for(acme_books(), tmp_path)
    _clear()
    cold = (await call(name, ctx, **kwargs)).model_dump_json()
    warm = (await call(name, ctx, **kwargs)).model_dump_json()
    assert cold == warm
    _clear()
    assert (await call(name, ctx, **kwargs)).model_dump_json() == cold


@pytest.mark.slow
async def test_paging_a_large_statement_builds_the_index_once(tmp_path: Path) -> None:
    ctx = context_for(big_books(), tmp_path)
    _clear()
    before = INDEX.builds
    rows = await every_row("ledger_statement", ctx, 200, ledger=BIG_LEDGER)
    assert len(rows) == 10_000
    await call("trial_balance", ctx, limit=200)
    await call("voucher_get", ctx, guid=rows[-1].evidence.voucher_guid)
    assert INDEX.builds - before == 1


async def test_the_cache_holds_a_bounded_number_of_snapshots(tmp_path: Path) -> None:
    _clear()
    contexts = [context_for(big_books(count=5 + i), tmp_path / str(i)) for i in range(CACHE_SNAPSHOTS + 1)]
    for ctx in contexts:
        await call("trial_balance", ctx)
    before = INDEX.builds
    await call("trial_balance", contexts[-1])  # still cached
    assert INDEX.builds == before
    await call("trial_balance", contexts[0])  # evicted, so built again
    assert INDEX.builds == before + 1
