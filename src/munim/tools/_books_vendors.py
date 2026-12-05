"""vendor_payments: what each vendor was credited and debited, combined by PAN."""

from __future__ import annotations

import asyncio
import datetime as dt
from collections.abc import Iterator, Mapping
from decimal import Decimal
from types import MappingProxyType
from typing import Final, Literal, NamedTuple

from munim.books import BANK_CASH_GROUPS, Books, Ledger, Voucher, valid_pan
from munim.models import (
    Evidence,
    LedgerName,
    Limit,
    Model,
    Money,
    Page,
    PagedArgs,
    Pan,
    Party,
    Snapshot,
    ToolDoc,
)
from munim.protocols import Tool, ToolContext
from munim.tools._books_common import (
    CURSOR_DOC,
    EVIDENCE_CAP,
    HANDLE_DOC,
    LIMIT_DOC,
    Format,
    Period,
    evidence,
    group_by,
    ledger_index,
    ledger_key,
    line_total,
    period_filters,
    resolve_period,
    scope,
)
from munim.tools._books_index import SnapshotCache, by_date, span
from munim.util import money, paginate

VENDOR_GROUP = "Sundry Creditors"
_TESTS = "tests/tools/test_books_vendors.py::"

Kind = Literal["billed", "paid", "other"]

DOC = ToolDoc(
    name="vendor_payments",
    title="Vendor payments",
    tier="read",
    purpose="Per vendor (Sundry Creditors) over a period: credits billed, debits paid from bank or cash, "
    "and other debits. Ledgers sharing a valid PAN form one row.",
    use_when="You need a vendor's bills and payments.",
    limits=(
        Limit(
            text="Entries on ledgers without a master are only counted",
            test=_TESTS + "test_vendor_names_match_as_tally_does_and_unknown_ledgers_are_counted",
        ),
        Limit(
            text="Ledgers combine only by a valid PAN",
            test=_TESTS + "test_vendors_without_a_valid_pan_stay_apart",
        ),
        Limit(text="At most 200 rows a call; totals cover all", test=_TESTS + "test_vendor_page_is_bounded"),
        Limit(
            text="A period wholly outside the loaded vouchers is refused",
            test=_TESTS + "test_vendor_period_outside_the_loaded_window_is_refused",
        ),
    ),
    params={
        "handle": HANDLE_DOC,
        "date_from": "First day, default the financial year's first",
        "date_to": "Last day, default the financial year's last",
        "limit": LIMIT_DOC,
        "cursor": CURSOR_DOC,
        "format": "evidence per row: concise 3, detailed 20",
    },
)


class VendorPaymentsArgs(PagedArgs):
    date_from: dt.date | None = None
    date_to: dt.date | None = None


class VendorRow(Model):
    party: Party  # the first of the combined ledger names
    pan: Pan | None
    ledgers: tuple[LedgerName, ...]
    billed: Money  # credited to the vendor
    paid: Money  # debited to the vendor in a voucher that credits bank or cash
    other_debits: Money  # every other debit, such as a debit note or a TDS journal
    net: Money  # billed minus paid minus other_debits
    evidence: tuple[Evidence, ...]  # the first 3 (concise) or 20 (detailed) lines
    evidence_total: int


class VendorPaymentsResult(Model):
    period: Period
    rows: tuple[VendorRow, ...]
    billed: Money
    paid: Money
    other_debits: Money
    net: Money
    # Entries on ledgers with no master record: they cannot be told to be a vendor's or not, so
    # they are counted here instead of in any row.
    unclassified_entries: int
    unclassified_amount: Money
    page: Page


class _Line(NamedTuple):
    voucher: Voucher
    ledger: str  # the master's name
    spelled: str  # the name as the voucher spells it, for evidence
    kind: Kind
    amount: Decimal


VendorKey = tuple[str, str]


def _key(ledger: Ledger) -> VendorKey:
    """A valid PAN joins ledgers; without one, each ledger stands alone."""
    pan = valid_pan(ledger.pan)
    return ("pan", pan) if pan else ("name", ledger_key(ledger.name))


def _lines(books: Books) -> Iterator[tuple[VendorKey | None, _Line]]:
    """Each vendor entry under its vendor key, and each entry on a ledger with no master under None,
    in date order. None of this depends on the period, so it is built once per snapshot."""
    index = ledger_index(books)
    vendors = {ledger_key(x.name): x for x in books.ledgers if index.group(x.name) == VENDOR_GROUP}
    for voucher in by_date(books.vouchers):
        pays_out = any(not e.is_debit and index.group(e.ledger) in BANK_CASH_GROUPS for e in voucher.entries)
        for entry in voucher.entries:
            if index.group(entry.ledger) is None:
                yield None, _Line(voucher, entry.ledger, entry.ledger, "other", entry.amount)
                continue
            ledger = vendors.get(ledger_key(entry.ledger))
            if ledger is None:
                continue
            kind: Kind = "billed" if not entry.is_debit else "paid" if pays_out else "other"
            yield _key(ledger), _Line(voucher, ledger.name, entry.ledger, kind, entry.amount)


class _Dated(NamedTuple):
    lines: tuple[_Line, ...]
    dates: tuple[dt.date, ...]

    def within(self, period: Period) -> tuple[_Line, ...]:
        lo, hi = span(self.dates, period)
        return self.lines[lo:hi]


def _classify(books: Books) -> Mapping[VendorKey | None, _Dated]:
    grouped = group_by(_lines(books))
    return MappingProxyType(
        {k: _Dated(lines, tuple(line.voucher.date for line in lines)) for k, lines in grouped.items()}
    )


_CLASSIFIED: Final[SnapshotCache[Mapping[VendorKey | None, _Dated]]] = SnapshotCache(_classify)


def _sum(lines: tuple[_Line, ...], kind: Kind) -> Decimal:
    return line_total(line.amount for line in lines if line.kind == kind)


def _row(key: VendorKey, lines: tuple[_Line, ...], fmt: Format) -> VendorRow:
    names = tuple(sorted({line.ledger for line in lines}, key=lambda n: (n.casefold(), n)))
    billed, paid, other = _sum(lines, "billed"), _sum(lines, "paid"), _sum(lines, "other")
    return VendorRow(
        party=names[0],
        pan=key[1] if key[0] == "pan" else None,
        ledgers=names,
        billed=money(billed),
        paid=money(paid),
        other_debits=money(other),
        net=money(billed - paid - other),
        evidence=tuple(evidence(line.voucher, line.spelled) for line in lines[: EVIDENCE_CAP[fmt]]),
        evidence_total=len(lines),
    )


def _answer(snapshot: Snapshot, books: Books, args: VendorPaymentsArgs) -> VendorPaymentsResult:
    period = resolve_period(snapshot, args.date_from, args.date_to)
    key = scope(DOC.name, snapshot.handle, *period_filters(period))
    classified = _CLASSIFIED.get(snapshot, books)
    unclassified = classified[None].within(period) if None in classified else ()
    found = {k: lines for k, dated in classified.items() if k is not None and (lines := dated.within(period))}
    order = sorted(found, key=lambda k: (min(line.ledger.casefold() for line in found[k]), k))
    page_keys, page = paginate(order, args.limit, args.cursor, key)
    every = tuple(line for lines in found.values() for line in lines)
    billed, paid, other = _sum(every, "billed"), _sum(every, "paid"), _sum(every, "other")
    return VendorPaymentsResult(
        period=period,
        rows=tuple(_row(k, found[k], args.format) for k in page_keys),
        billed=money(billed),
        paid=money(paid),
        other_debits=money(other),
        net=money(billed - paid - other),
        unclassified_entries=len(unclassified),
        unclassified_amount=money(line_total(line.amount for line in unclassified)),
        page=page,
    )


async def _run(ctx: ToolContext, args: VendorPaymentsArgs) -> VendorPaymentsResult:
    snapshot, books = ctx.require()
    return await asyncio.to_thread(_answer, snapshot, books, args)


TOOL: Tool[VendorPaymentsArgs, VendorPaymentsResult] = Tool(
    doc=DOC, args_model=VendorPaymentsArgs, result_model=VendorPaymentsResult, run=_run
)
