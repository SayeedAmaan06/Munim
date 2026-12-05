"""Supplier documents in the books: the purchase invoices and supplier credit notes GSTR-2B lists.

A voucher is read when ``documents.classify`` finds it to be a purchase document (see there for
the structural rule). It can be reconciled only when it also has a supplier GSTIN (the voucher's
``party_gstin``, else the party ledger's GSTIN) and a supplier reference number. One without
either is returned as unreconcilable, with the reason, so it never vanishes.

A missing ledger master is handled explicitly. A voucher whose party ledger has no master is
reconciled when it carries its own ``party_gstin`` and a reference; otherwise, or when any other
line is on a ledger without a master, it is unreconcilable with the reason "ledger master".
"""

from __future__ import annotations

import datetime as dt
from dataclasses import dataclass
from decimal import Decimal
from typing import Literal

from munim.books import Books, Voucher
from munim.gst.documents import GstDocument, LedgerIndex, classify, has_bank_or_cash, has_ledger_master
from munim.gst.values import ZERO_VALUES, Values
from munim.util import total

PurchaseKind = Literal["invoice", "credit_note"]
Lack = Literal["reference", "gstin", "reference and gstin", "ledger master"]


@dataclass(frozen=True)
class PurchaseDoc:
    voucher: Voucher
    party_ledger: str
    supplier_gstin: str
    kind: PurchaseKind
    number: str
    date: dt.date  # the supplier's date when the voucher records it, else the voucher date
    values: Values
    inventory_taxable: Decimal | None  # sum of the inventory lines, when there are any


@dataclass(frozen=True)
class Unreconcilable:
    voucher: Voucher
    party_ledger: str
    kind: PurchaseKind | None  # None when no line shows the direction
    lacks: Lack
    values: Values


@dataclass(frozen=True)
class PurchaseBooks:
    documents: tuple[PurchaseDoc, ...]
    unreconcilable: tuple[Unreconcilable, ...]


def _lack(has_reference: bool, has_gstin: bool) -> Lack | None:
    if has_reference and has_gstin:
        return None
    if has_gstin:
        return "reference"
    return "gstin" if has_reference else "reference and gstin"


def _unmastered(voucher: Voucher, index: LedgerIndex) -> Unreconcilable | None:
    """A voucher that is no GST document of either side but names a party ledger without a
    master, carries a reference and has no bank or cash line: it may be a purchase, so it is
    listed rather than dropped."""
    if not voucher.party_ledger or has_ledger_master(voucher, index) or not voucher.reference.strip():
        return None
    if has_bank_or_cash(voucher, index) or classify(voucher, index, "sales") is not None:
        return None
    return Unreconcilable(voucher, voucher.party_ledger, None, "ledger master", ZERO_VALUES)


def _read(voucher: Voucher, doc: GstDocument, index: LedgerIndex) -> PurchaseDoc | Unreconcilable:
    ledger_gstin = index.gstin.get(voucher.party_ledger.casefold())
    gstin = (voucher.party_gstin or ledger_gstin or "").strip().upper()
    lack = _lack(bool(voucher.reference.strip()), bool(gstin))
    if not doc.complete or (lack is not None and not doc.party_known):
        lack = "ledger master"
    if lack is not None:
        return Unreconcilable(voucher, doc.party_ledger, doc.direction, lack, doc.values)
    lines = voucher.inventory
    return PurchaseDoc(
        voucher=voucher,
        party_ledger=doc.party_ledger,
        supplier_gstin=gstin,
        kind=doc.direction,
        number=voucher.reference,
        date=voucher.reference_date or voucher.date,
        values=doc.values,
        inventory_taxable=total(line.amount for line in lines) if lines else None,
    )


def purchase_documents(
    books: Books, start: dt.date, end: dt.date, index: LedgerIndex | None = None
) -> PurchaseBooks:
    """The supplier documents among the vouchers dated from ``start`` to ``end``, both included."""
    index = index or LedgerIndex.of(books)
    found: list[PurchaseDoc] = []
    lacking: list[Unreconcilable] = []
    for voucher in books.vouchers:
        if not start <= voucher.date <= end:
            continue
        doc = classify(voucher, index, "purchases")
        read = _read(voucher, doc, index) if doc is not None else _unmastered(voucher, index)
        if isinstance(read, PurchaseDoc):
            found.append(read)
        elif read is not None:
            lacking.append(read)
    return PurchaseBooks(tuple(found), tuple(lacking))
