"""ledger_statement: what moved in this ledger in this period?"""

from __future__ import annotations

import asyncio
import datetime as dt

from pydantic import Field

from munim.books import Books, Entry, Voucher
from munim.models import (
    BookText,
    Evidence,
    LedgerName,
    Limit,
    Model,
    Money,
    Page,
    PagedArgs,
    Snapshot,
    ToolDoc,
)
from munim.protocols import Tool, ToolContext
from munim.tools._books_common import (
    CURSOR_DOC,
    HANDLE_DOC,
    LIMIT_DOC,
    OTHER_LEDGERS_CAP,
    Period,
    Side,
    evidence,
    ledger_key,
    period_filters,
    require_ledger,
    resolve_period,
    scope,
    side,
)
from munim.tools._books_index import EMPTY_LINES, index_for, span
from munim.util import money, paginate

_TESTS = "tests/tools/test_books_statement.py::"

DOC = ToolDoc(
    name="ledger_statement",
    title="Ledger statement",
    tier="read",
    purpose="Lists one ledger's entries over a period, in date order, with debit, credit and net totals.",
    use_when="You need what moved in a ledger, and the vouchers behind it.",
    limits=(
        Limit(
            text="At most 200 rows a call; totals cover every row",
            test=_TESTS + "test_statement_page_is_bounded",
        ),
        Limit(
            text="A period wholly outside the loaded vouchers is refused",
            test=_TESTS + "test_statement_period_outside_the_loaded_window_is_refused",
        ),
        Limit(
            text="The full name must match, ignoring case and edge spaces",
            test=_TESTS + "test_statement_matches_names_as_tally_does",
        ),
    ),
    params={
        "handle": HANDLE_DOC,
        "ledger": "Full ledger name, as ledger_search returns it",
        "date_from": "First day, default the financial year's first",
        "date_to": "Last day, default the financial year's last",
        "limit": LIMIT_DOC,
        "cursor": CURSOR_DOC,
        "format": "detailed adds narration and up to 20 other ledgers",
    },
)


class LedgerStatementArgs(PagedArgs):
    ledger: str = Field(min_length=1, max_length=200)
    date_from: dt.date | None = None
    date_to: dt.date | None = None


class StatementRow(Model):
    date: dt.date
    voucher_type: str
    side: Side
    amount: Money
    evidence: Evidence
    narration: BookText | None = None
    other_ledgers: tuple[LedgerName, ...] | None = None  # at most 20
    other_ledgers_total: int | None = None


class LedgerStatementResult(Model):
    ledger: LedgerName
    period: Period
    rows: tuple[StatementRow, ...]
    debit: Money
    credit: Money
    net: Money  # debit minus credit
    page: Page


def _row(voucher: Voucher, entry: Entry, *, key: str, detailed: bool) -> StatementRow:
    others = tuple(dict.fromkeys(e.ledger for e in voucher.entries if ledger_key(e.ledger) != key))
    return StatementRow(
        date=voucher.date,
        voucher_type=voucher.vtype,
        side=side(entry.is_debit),
        amount=money(entry.amount),
        evidence=evidence(voucher, entry.ledger),  # as the voucher spells it
        narration=voucher.narration if detailed else None,
        other_ledgers=others[:OTHER_LEDGERS_CAP] if detailed else None,
        other_ledgers_total=len(others) if detailed else None,
    )


def _answer(snapshot: Snapshot, books: Books, args: LedgerStatementArgs) -> LedgerStatementResult:
    index = index_for(snapshot, books)
    name = require_ledger(index.ledgers, args.ledger)
    key = ledger_key(name)
    period = resolve_period(snapshot, args.date_from, args.date_to)
    found = index.by_ledger.get(key, EMPTY_LINES)
    lo, hi = span(found.dates, period)
    cursor_scope = scope(DOC.name, snapshot.handle, key, *period_filters(period))
    # page over positions, so a page costs its own rows, not the whole ledger
    positions, page = paginate(range(lo, hi), args.limit, args.cursor, cursor_scope)
    detailed = args.format == "detailed"
    debit, credit = found.debit(lo, hi), found.credit(lo, hi)
    return LedgerStatementResult(
        ledger=name,
        period=period,
        rows=tuple(_row(*found.lines[i], key=key, detailed=detailed) for i in positions),
        debit=money(debit),
        credit=money(credit),
        net=money(debit - credit),
        page=page,
    )


async def _run(ctx: ToolContext, args: LedgerStatementArgs) -> LedgerStatementResult:
    snapshot, books = ctx.require()
    # The scan is CPU-bound; a worker thread keeps the event loop free for other requests.
    return await asyncio.to_thread(_answer, snapshot, books, args)


TOOL: Tool[LedgerStatementArgs, LedgerStatementResult] = Tool(
    doc=DOC, args_model=LedgerStatementArgs, result_model=LedgerStatementResult, run=_run
)
