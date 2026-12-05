"""The result models of ``gstr2b_reconcile`` and the functions that build them."""

from __future__ import annotations

import datetime as dt
from collections.abc import Sequence
from typing import Final, Literal

from munim.books import Voucher
from munim.gst.files import Unreadable
from munim.gst.gstr2b import Gstr2bDocument
from munim.gst.purchases import PurchaseDoc, Unreconcilable
from munim.gst.reconcile import (
    CATEGORIES,
    AmountDifference,
    Category,
    DateDifference,
    Difference,
    Pair,
)
from munim.gst.values import Values, sum_values
from munim.models import Evidence, Gstin, LedgerName, Model, Money, Party
from munim.util import money

# Side lists in a result are capped; each carries the full count beside it.
MAX_SIDE_ROWS: Final = 50


def evidence(voucher: Voucher, ledger: LedgerName) -> Evidence:
    return Evidence(
        voucher_guid=voucher.guid, voucher_number=voucher.number, date=voucher.date, ledger=ledger
    )


class Taxes(Model):
    igst: Money
    cgst: Money
    sgst: Money
    cess: Money


class Amounts(Model):
    value: Money
    taxable_value: Money
    tax: Money
    taxes: Taxes | None  # the split by tax head: in the detailed format and in totals


def amounts(values: Values, detailed: bool) -> Amounts:
    taxes = Taxes(
        igst=money(values.igst), cgst=money(values.cgst), sgst=money(values.sgst), cess=money(values.cess)
    )
    return Amounts(
        value=money(values.value),
        taxable_value=money(values.taxable_value),
        tax=money(values.tax),
        taxes=taxes if detailed else None,
    )


DiffField = Literal["value", "taxable_value", "igst", "cgst", "sgst", "cess", "date", "kind"]


class DifferenceRow(Model):
    field: DiffField
    books: str
    gstr2b: str
    amount: Money | None  # books less GSTR-2B, for an amount
    days: int | None  # books date less GSTR-2B date, for a date


class BooksDocument(Model):
    evidence: Evidence
    kind: Literal["invoice", "credit_note"]
    number: str
    date: dt.date
    amounts: Amounts
    inventory_taxable: Money | None


class Gstr2bRow(Model):
    section: str
    kind: Literal["invoice", "credit_note", "debit_note"]
    number: str
    date: dt.date
    original_number: str | None
    rejected: bool
    amounts: Amounts


class ReconcileRow(Model):
    category: Category
    supplier: Party
    supplier_gstin: Gstin
    books: BooksDocument | None
    gstr2b: Gstr2bRow | None
    differences: tuple[DifferenceRow, ...]


class CategoryTotal(Model):
    category: Category
    documents: int
    books: Amounts  # credit notes count negative
    gstr2b: Amounts


class UnreconcilableRow(Model):
    evidence: Evidence
    kind: Literal["invoice", "credit_note"] | None  # None when no line shows the direction
    lacks: Literal["reference", "gstin", "reference and gstin", "ledger master"]
    amounts: Amounts


class UnreadableFile(Model):
    name: str
    reason: str


def difference(diff: Difference) -> DifferenceRow:
    if isinstance(diff, AmountDifference):
        b, g = money(diff.books), money(diff.gstr2b)
        return DifferenceRow(
            field=diff.field,
            books=b.amount,
            gstr2b=g.amount,
            amount=money(diff.books - diff.gstr2b),
            days=None,
        )
    if isinstance(diff, DateDifference):
        days = (diff.books - diff.gstr2b).days
        return DifferenceRow(
            field="date", books=diff.books.isoformat(), gstr2b=diff.gstr2b.isoformat(), amount=None, days=days
        )
    return DifferenceRow(field="kind", books=diff.books, gstr2b=diff.gstr2b, amount=None, days=None)


def _books_document(doc: PurchaseDoc, detailed: bool) -> BooksDocument:
    inventory = doc.inventory_taxable
    return BooksDocument(
        evidence=evidence(doc.voucher, doc.party_ledger),
        kind=doc.kind,
        number=doc.number,
        date=doc.date,
        amounts=amounts(doc.values, detailed),
        inventory_taxable=money(inventory) if inventory is not None else None,
    )


def _gstr2b_row(doc: Gstr2bDocument, detailed: bool) -> Gstr2bRow:
    return Gstr2bRow(
        section=doc.section,
        kind=doc.kind,
        number=doc.number,
        date=doc.date,
        original_number=doc.original_number,
        rejected=doc.rejected,
        amounts=amounts(doc.values, detailed),
    )


def row(pair: Pair, detailed: bool) -> ReconcileRow:
    b, g = pair.books, pair.gstr2b
    supplier = b.party_ledger if b else (g.supplier_name if g else "")
    gstin = b.supplier_gstin if b else (g.supplier_gstin if g else "")
    return ReconcileRow(
        category=pair.category,
        supplier=supplier,
        supplier_gstin=gstin,
        books=_books_document(b, detailed) if b else None,
        gstr2b=_gstr2b_row(g, detailed) if g else None,
        differences=tuple(difference(d) for d in pair.differences),
    )


def _signed(kind: str, values: Values) -> Values:
    return values.negated() if kind == "credit_note" else values


def totals(pairs: Sequence[Pair]) -> tuple[CategoryTotal, ...]:
    out = []
    for category in CATEGORIES:
        chosen = [p for p in pairs if p.category == category]
        books = sum_values(_signed(p.books.kind, p.books.values) for p in chosen if p.books)
        gstr2b = sum_values(_signed(p.gstr2b.kind, p.gstr2b.values) for p in chosen if p.gstr2b)
        out.append(
            CategoryTotal(
                category=category,
                documents=len(chosen),
                books=amounts(books, detailed=True),
                gstr2b=amounts(gstr2b, detailed=True),
            )
        )
    return tuple(out)


def unreconcilable_rows(items: Sequence[Unreconcilable]) -> tuple[UnreconcilableRow, ...]:
    return tuple(
        UnreconcilableRow(
            evidence=evidence(u.voucher, u.party_ledger),
            kind=u.kind,
            lacks=u.lacks,
            amounts=amounts(u.values, detailed=False),
        )
        for u in items[:MAX_SIDE_ROWS]
    )


def unreadable_rows(items: Sequence[Unreadable]) -> tuple[UnreadableFile, ...]:
    return tuple(UnreadableFile(name=u.name, reason=u.reason) for u in items[:MAX_SIDE_ROWS])
