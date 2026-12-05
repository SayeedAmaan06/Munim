"""Per-snapshot indexes for the books tools, built once and reused across calls and pages.

A snapshot never changes, so what the tools derive from it (ledger lookups, each ledger's entries in
date order with cumulative totals, vouchers by date and by guid) is built on the first call and kept
in a small in-process cache keyed by the snapshot's content hash. Nothing is written to disk, and
the cached values are immutable.
"""

from __future__ import annotations

import datetime as dt
import threading
from bisect import bisect_left, bisect_right
from collections import OrderedDict
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass
from decimal import Decimal
from itertools import accumulate
from types import MappingProxyType
from typing import Final, Generic, TypeVar

from munim.books import ZERO, Books, Entry, Voucher, q2
from munim.models import Snapshot
from munim.tools._books_common import LedgerIndex, Period, group_by, ledger_index, ledger_key

T = TypeVar("T")
Line = tuple[Voucher, Entry]

CACHE_SNAPSHOTS: Final = 4  # snapshots whose indexes one process keeps


def by_date(vouchers: Iterable[Voucher]) -> tuple[Voucher, ...]:
    """Vouchers in date order; vouchers on one day keep their order in the books."""
    return tuple(sorted(vouchers, key=lambda v: v.date))


def span(dates: tuple[dt.date, ...], period: Period) -> tuple[int, int]:
    """The slice of a date-ordered sequence that falls inside the period, both ends inclusive."""
    return bisect_left(dates, period.date_from), bisect_right(dates, period.date_to)


def _running(amounts: Iterable[Decimal]) -> tuple[Decimal, ...]:
    """Cumulative sums of the amounts as shown (quantised to paise), starting at zero."""
    return tuple(accumulate((q2(a) for a in amounts), initial=ZERO))


@dataclass(frozen=True)
class LedgerLines:
    """One ledger's entries in date order, with their dates and cumulative debits and credits."""

    lines: tuple[Line, ...]
    dates: tuple[dt.date, ...]
    debits: tuple[Decimal, ...]  # debits[i] is the sum of the first i debit amounts as shown
    credits: tuple[Decimal, ...]

    def debit(self, lo: int, hi: int) -> Decimal:
        return self.debits[hi] - self.debits[lo]

    def credit(self, lo: int, hi: int) -> Decimal:
        return self.credits[hi] - self.credits[lo]


def ledger_lines(lines: tuple[Line, ...]) -> LedgerLines:
    return LedgerLines(
        lines=lines,
        dates=tuple(v.date for v, _ in lines),
        debits=_running(e.amount if e.is_debit else ZERO for _, e in lines),
        credits=_running(ZERO if e.is_debit else e.amount for _, e in lines),
    )


EMPTY_LINES: Final = ledger_lines(())  # a ledger with no entries at all


@dataclass(frozen=True)
class BookIndex:
    ledgers: LedgerIndex
    by_ledger: Mapping[str, LedgerLines]  # keyed by ledger_key
    by_guid: Mapping[str, Voucher]  # the first voucher with each guid, as a scan would find it


def build_index(books: Books) -> BookIndex:
    vouchers = by_date(books.vouchers)
    grouped = group_by((ledger_key(e.ledger), (v, e)) for v in vouchers for e in v.entries)
    by_guid: dict[str, Voucher] = {}
    for voucher in books.vouchers:
        by_guid.setdefault(voucher.guid, voucher)
    return BookIndex(
        ledgers=ledger_index(books),
        by_ledger=MappingProxyType({k: ledger_lines(lines) for k, lines in grouped.items()}),
        by_guid=MappingProxyType(by_guid),
    )


class SnapshotCache(Generic[T]):
    """A bounded, thread-safe cache of one derived value per snapshot, keyed by content hash.

    The tools run in worker threads, so access is locked. Two threads that miss together may both
    build; the values are equal, and the first stored wins. ``builds`` counts builds, for tests.
    """

    def __init__(self, build: Callable[[Books], T], size: int = CACHE_SNAPSHOTS) -> None:
        self._build = build
        self._size = size
        self._values: OrderedDict[str, T] = OrderedDict()
        self._lock = threading.Lock()
        self.builds = 0

    def get(self, snapshot: Snapshot, books: Books) -> T:
        key = snapshot.content_hash
        with self._lock:
            if key in self._values:
                self._values.move_to_end(key)
                return self._values[key]
        value = self._build(books)
        with self._lock:
            self.builds += 1
            stored = self._values.setdefault(key, value)
            self._values.move_to_end(key)
            while len(self._values) > self._size:
                self._values.popitem(last=False)
            return stored

    def clear(self) -> None:
        with self._lock:
            self._values.clear()


INDEX: Final[SnapshotCache[BookIndex]] = SnapshotCache(build_index)


def index_for(snapshot: Snapshot, books: Books) -> BookIndex:
    return INDEX.get(snapshot, books)
