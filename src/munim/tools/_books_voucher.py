"""voucher_get: show me this voucher in full."""

from __future__ import annotations

import asyncio
import datetime as dt
from collections.abc import Mapping

from pydantic import Field

from munim.books import Books, InventoryLine, Voucher
from munim.errors import NOT_FOUND, MunimError
from munim.models import (
    BookText,
    Evidence,
    Gstin,
    LedgerName,
    Limit,
    Model,
    Money,
    Party,
    Snapshot,
    SnapshotArgs,
    ToolDoc,
)
from munim.protocols import Tool, ToolContext
from munim.tools._books_common import HANDLE_DOC, NESTED_CAP, Side, decimal_text, evidence, line_total, side
from munim.tools._books_index import index_for
from munim.util import money

_TESTS = "tests/tools/test_books_voucher.py::"

DOC = ToolDoc(
    name="voucher_get",
    title="Get a voucher",
    tier="read",
    purpose="Returns one voucher in full: its ledger entries, narration, supplier reference, party, "
    "party GSTIN and stock lines.",
    use_when="You have a voucher_guid from a figure's evidence and need the whole voucher.",
    limits=(
        Limit(text="An unknown guid is refused", test=_TESTS + "test_voucher_get_unknown_guid_is_not_found"),
        Limit(
            text="At most 200 entries and 200 stock lines; the totals count them all",
            test=_TESTS + "test_voucher_entries_are_capped_and_counted",
        ),
    ),
    params={"handle": HANDLE_DOC, "guid": "The voucher_guid from a figure's evidence"},
)


class VoucherGetArgs(SnapshotArgs):
    guid: str = Field(min_length=1, max_length=200)


class EntryRow(Model):
    ledger: LedgerName
    side: Side
    amount: Money
    evidence: Evidence


class InventoryRow(Model):
    item: str
    amount: Money
    hsn: str | None
    gst_rate: str | None  # percent, as an exact decimal string
    quantity: str | None
    unit: str | None


class VoucherGetResult(Model):
    guid: str
    number: str
    date: dt.date
    voucher_type: str
    narration: BookText
    reference: BookText
    reference_date: dt.date | None
    party: Party | None
    party_gstin: Gstin | None
    place_of_supply: str
    entries: tuple[EntryRow, ...]  # at most 200
    entries_total: int
    inventory: tuple[InventoryRow, ...]  # at most 200
    inventory_total: int
    debit: Money  # over every entry
    credit: Money


def _inventory(line: InventoryLine) -> InventoryRow:
    return InventoryRow(
        item=line.item,
        amount=money(line.amount),
        hsn=line.hsn,
        gst_rate=decimal_text(line.gst_rate),
        quantity=decimal_text(line.quantity),
        unit=line.unit,
    )


def _find(by_guid: Mapping[str, Voucher], guid: str) -> Voucher:
    voucher = by_guid.get(guid)
    if voucher is None:
        raise MunimError(
            NOT_FOUND,
            "No voucher has this guid.",
            "Take the voucher_guid from the evidence of a ledger_statement row and pass it unchanged.",
        )
    return voucher


def _answer(snapshot: Snapshot, books: Books, args: VoucherGetArgs) -> VoucherGetResult:
    v = _find(index_for(snapshot, books).by_guid, args.guid)
    entries = tuple(
        EntryRow(
            ledger=e.ledger, side=side(e.is_debit), amount=money(e.amount), evidence=evidence(v, e.ledger)
        )
        for e in v.entries[:NESTED_CAP]
    )
    return VoucherGetResult(
        guid=v.guid,
        number=v.number,
        date=v.date,
        voucher_type=v.vtype,
        narration=v.narration,
        reference=v.reference,
        reference_date=v.reference_date,
        party=v.party_ledger or None,
        party_gstin=v.party_gstin,
        place_of_supply=v.place_of_supply,
        entries=entries,
        entries_total=len(v.entries),
        inventory=tuple(_inventory(line) for line in v.inventory[:NESTED_CAP]),
        inventory_total=len(v.inventory),
        debit=money(line_total(e.amount for e in v.entries if e.is_debit)),
        credit=money(line_total(e.amount for e in v.entries if not e.is_debit)),
    )


async def _run(ctx: ToolContext, args: VoucherGetArgs) -> VoucherGetResult:
    snapshot, books = ctx.require()
    return await asyncio.to_thread(_answer, snapshot, books, args)


TOOL: Tool[VoucherGetArgs, VoucherGetResult] = Tool(
    doc=DOC, args_model=VoucherGetArgs, result_model=VoucherGetResult, run=_run
)
