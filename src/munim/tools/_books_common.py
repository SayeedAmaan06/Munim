"""Parts the five books tools share: the period, cursor scopes, evidence and ledger lookup."""

from __future__ import annotations

import datetime as dt
import json
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from decimal import Decimal
from types import MappingProxyType
from typing import Final, Literal, TypeVar

from munim.books import Books, Ledger, Voucher, fy_bounds, primary_group, q2
from munim.errors import BAD_INPUT, NOT_FOUND, MunimError
from munim.models import Evidence, Model, Snapshot
from munim.util import total

K = TypeVar("K")
T = TypeVar("T")

Side = Literal["debit", "credit"]
Format = Literal["concise", "detailed"]

# Evidence items a row carries; ``evidence_total`` says how many exist, and ledger_statement
# lists every one.
EVIDENCE_CAP: Final[dict[Format, int]] = {"concise": 3, "detailed": 20}
# Items in any other nested list of one result (a voucher's entries or stock lines).
NESTED_CAP: Final = 200
OTHER_LEDGERS_CAP: Final = 20

HANDLE_DOC = "The snapshot handle from books_open."
LIMIT_DOC = "Rows a page, 1 to 200; default 50."
CURSOR_DOC = "next_cursor from the previous page of this query."


class Period(Model):
    """The dates a result covers, and the dates the snapshot holds vouchers for.

    ``complete`` is false when the asked period starts before or ends after the loaded window:
    the result then holds only what is loaded.
    """

    date_from: dt.date
    date_to: dt.date
    loaded_from: dt.date
    loaded_to: dt.date
    complete: bool


def resolve_period(snapshot: Snapshot, date_from: dt.date | None, date_to: dt.date | None) -> Period:
    """The asked period, defaulting to the snapshot's financial year.

    Refuses a period that ends before it starts or lies wholly outside the loaded window.
    """
    fy_start, fy_end = fy_bounds(snapshot.financial_year)
    start = date_from or fy_start
    end = date_to or fy_end
    if start > end:
        raise MunimError(
            BAD_INPUT,
            "The period ends before it starts.",
            "Pass a start date on or before the end date.",
        )
    if end < snapshot.loaded_from or start > snapshot.loaded_to:
        raise MunimError(
            BAD_INPUT,
            f"No vouchers are loaded for this period; the snapshot holds "
            f"{snapshot.loaded_from.isoformat()} to {snapshot.loaded_to.isoformat()}.",
            "Ask for dates inside the loaded window, or open the books for that period.",
        )
    complete = start >= snapshot.loaded_from and end <= snapshot.loaded_to
    return Period(
        date_from=start,
        date_to=end,
        loaded_from=snapshot.loaded_from,
        loaded_to=snapshot.loaded_to,
        complete=complete,
    )


def scope(tool: str, handle: str, *filters: str | None) -> str:
    """A cursor scope naming the tool, the handle and every (normalised) filter of the query."""
    return json.dumps([tool, handle, *filters], separators=(",", ":"))


def period_filters(period: Period) -> tuple[str, str]:
    return period.date_from.isoformat(), period.date_to.isoformat()


def evidence(voucher: Voucher, ledger: str) -> Evidence:
    return Evidence(
        voucher_guid=voucher.guid, voucher_number=voucher.number, date=voucher.date, ledger=ledger
    )


def side(is_debit: bool) -> Side:
    return "debit" if is_debit else "credit"


def line_total(amounts: Iterable[Decimal]) -> Decimal:
    """The sum of the amounts as each is shown (quantised to paise), so rows add up to totals."""
    return total(q2(a) for a in amounts)


def decimal_text(value: Decimal | None) -> str | None:
    """An exact decimal as plain text, never in exponent form."""
    return None if value is None else format(value, "f")


def group_by(items: Iterable[tuple[K, T]]) -> dict[K, tuple[T, ...]]:
    """The values of ``(key, value)`` pairs gathered per key, in first-seen order, as tuples."""
    gathered: dict[K, list[T]] = {}
    for key, value in items:
        gathered.setdefault(key, []).append(value)
    return {key: tuple(values) for key, values in gathered.items()}


def primary_groups(books: Books) -> dict[str, str]:
    """Each ledger master's primary group, resolving each distinct parent group once."""
    by_parent: dict[str, str] = {}
    for parent in {ledger.parent for ledger in books.ledgers}:
        by_parent[parent] = primary_group(Ledger("", parent, None, None), books.groups)
    return {ledger.name: by_parent[ledger.parent] for ledger in books.ledgers}


def normalise_name(name: str) -> str:
    """A name trimmed, with inner whitespace collapsed, and case-folded."""
    return " ".join(name.split()).casefold()


def ledger_key(name: str) -> str:
    """The one rule every books tool uses to say two ledger names are the same ledger.

    Tally keeps ledger names unique ignoring case, so a voucher may spell a ledger in another case
    than its master; stray edge spaces are dropped too, as the GST reader's index does with case.
    """
    return name.strip().casefold()


@dataclass(frozen=True)
class LedgerIndex:
    """Every ledger the books name, keyed by ``ledger_key``: the masters and any ledger that
    appears only in vouchers. ``group`` is None for a ledger with no master record."""

    names: Mapping[str, str]  # key -> the master's name, else the first spelling seen in a voucher
    groups: Mapping[str, str | None]

    def name(self, raw: str) -> str:
        return self.names[ledger_key(raw)]

    def group(self, raw: str) -> str | None:
        return self.groups.get(ledger_key(raw))


def ledger_index(books: Books) -> LedgerIndex:
    masters = primary_groups(books)
    names: dict[str, str] = {}
    groups: dict[str, str | None] = {}
    for ledger in books.ledgers:
        names.setdefault(ledger_key(ledger.name), ledger.name)
        groups.setdefault(ledger_key(ledger.name), masters[ledger.name])
    for voucher in books.vouchers:
        for entry in voucher.entries:
            names.setdefault(ledger_key(entry.ledger), entry.ledger.strip())
            groups.setdefault(ledger_key(entry.ledger), None)
    return LedgerIndex(names=MappingProxyType(names), groups=MappingProxyType(groups))


def require_ledger(index: LedgerIndex, name: str) -> str:
    """The ledger's name as the index gives it, or ``not_found``.

    The error is the same for every miss: it never says whether a similar name exists, so in
    masked mode it cannot confirm a party's name (ruling R25).
    """
    key = ledger_key(name)
    if key not in index.names:
        raise MunimError(
            NOT_FOUND,
            "No ledger has this name.",
            "Call ledger_search to find the ledger's full name, then pass it unchanged.",
        )
    return index.names[key]
