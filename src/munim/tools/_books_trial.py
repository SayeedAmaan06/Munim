"""trial_balance: ledger and group movements between two dates."""

from __future__ import annotations

import asyncio
import datetime as dt
from decimal import Decimal
from typing import NamedTuple

from munim.books import Books
from munim.models import Evidence, LedgerName, Limit, Model, Money, Page, PagedArgs, Snapshot, ToolDoc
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
    ledger_key,
    period_filters,
    resolve_period,
    scope,
)
from munim.tools._books_index import BookIndex, LedgerLines, index_for, span
from munim.util import money, paginate, total

_TESTS = "tests/tools/test_books_trial.py::"

DOC = ToolDoc(
    name="trial_balance",
    title="Trial balance",
    tier="read",
    purpose="Each ledger's debit and credit movement between two dates, with primary group subtotals "
    "and grand totals.",
    use_when="You need ledger or group movements, or a check that debits equal credits.",
    limits=(
        Limit(
            text="Movement only, not closing balances: the books hold no opening balances",
            test=_TESTS + "test_trial_balance_is_movement_not_closing_balance",
        ),
        Limit(
            text="At most 200 ledgers a call; totals cover all",
            test=_TESTS + "test_trial_balance_page_is_bounded",
        ),
        Limit(
            text="A period wholly outside the loaded vouchers is refused",
            test=_TESTS + "test_trial_balance_period_outside_the_loaded_window_is_refused",
        ),
    ),
    params={
        "handle": HANDLE_DOC,
        "date_from": "First day, default the financial year's first",
        "as_of": "Last day, default the financial year's last",
        "limit": LIMIT_DOC,
        "cursor": CURSOR_DOC,
        "format": "evidence per row: concise 3, detailed 20; ledger_statement lists all",
    },
)


class TrialBalanceArgs(PagedArgs):
    date_from: dt.date | None = None
    as_of: dt.date | None = None


class TrialRow(Model):
    ledger: LedgerName
    primary_group: str | None  # None when the ledger has no master in the books
    debit_movement: Money
    credit_movement: Money
    net_movement: Money  # debit minus credit
    evidence: tuple[Evidence, ...]  # the first 3 (concise) or 20 (detailed) lines
    evidence_total: int


class GroupTotal(Model):
    primary_group: str | None
    ledgers: int
    debit_movement: Money
    credit_movement: Money


class TrialBalanceResult(Model):
    period: Period
    rows: tuple[TrialRow, ...]
    groups: tuple[GroupTotal, ...]
    debit_movement: Money
    credit_movement: Money
    difference: Money  # debit minus credit; zero when every voucher balances
    unclassified_ledgers: int  # ledgers with movement but no master record (primary_group None)
    page: Page


class _Movement(NamedTuple):
    """One ledger's entries inside the period: ``found.lines[lo:hi]``."""

    name: str
    group: str | None
    found: LedgerLines
    lo: int
    hi: int

    @property
    def debit(self) -> Decimal:
        return self.found.debit(self.lo, self.hi)

    @property
    def credit(self) -> Decimal:
        return self.found.credit(self.lo, self.hi)


def _row(move: _Movement, fmt: Format) -> TrialRow:
    shown = move.found.lines[move.lo : min(move.hi, move.lo + EVIDENCE_CAP[fmt])]
    return TrialRow(
        ledger=move.name,
        primary_group=move.group,
        debit_movement=money(move.debit),
        credit_movement=money(move.credit),
        net_movement=money(move.debit - move.credit),
        evidence=tuple(evidence(v, e.ledger) for v, e in shown),
        evidence_total=move.hi - move.lo,
    )


def _group_total(group: str | None, members: tuple[_Movement, ...]) -> GroupTotal:
    return GroupTotal(
        primary_group=group,
        ledgers=len(members),
        debit_movement=money(total(m.debit for m in members)),
        credit_movement=money(total(m.credit for m in members)),
    )


def _movements(index: BookIndex, period: Period) -> list[_Movement]:
    """Every ledger that moved in the period, in report order (primary group, then name)."""
    moves = []
    for key, found in index.by_ledger.items():
        lo, hi = span(found.dates, period)
        if lo < hi:
            moves.append(_Movement(index.ledgers.names[key], index.ledgers.groups[key], found, lo, hi))
    return sorted(moves, key=lambda m: (m.group or "", ledger_key(m.name), m.name))


def _answer(snapshot: Snapshot, books: Books, args: TrialBalanceArgs) -> TrialBalanceResult:
    period = resolve_period(snapshot, args.date_from, args.as_of)
    key = scope(DOC.name, snapshot.handle, *period_filters(period))
    moves = _movements(index_for(snapshot, books), period)
    page_moves, page = paginate(moves, args.limit, args.cursor, key)
    by_group = group_by((m.group, m) for m in moves)
    debit, credit = total(m.debit for m in moves), total(m.credit for m in moves)
    return TrialBalanceResult(
        period=period,
        rows=tuple(_row(m, args.format) for m in page_moves),
        groups=tuple(_group_total(g, members) for g, members in by_group.items()),
        debit_movement=money(debit),
        credit_movement=money(credit),
        difference=money(debit - credit),
        unclassified_ledgers=sum(1 for m in moves if m.group is None),
        page=page,
    )


async def _run(ctx: ToolContext, args: TrialBalanceArgs) -> TrialBalanceResult:
    snapshot, books = ctx.require()
    return await asyncio.to_thread(_answer, snapshot, books, args)


TOOL: Tool[TrialBalanceArgs, TrialBalanceResult] = Tool(
    doc=DOC, args_model=TrialBalanceArgs, result_model=TrialBalanceResult, run=_run
)
