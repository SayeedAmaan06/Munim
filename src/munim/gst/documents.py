"""Which vouchers are GST documents, told from the books' structure alone.

A voucher is a **purchase document** (a supplier's invoice or credit note) when:

- it names a party ledger whose primary group is Sundry Creditors;
- no entry is on a Bank Accounts, Bank OD A/c or Cash-in-Hand ledger (so a payment is not one);
- at least one entry on the side opposite the party is on a purchase or expense ledger (Purchase
  Accounts, Direct Expenses, Indirect Expenses, Fixed Assets) or on a GST tax ledger (so a journal
  that only moves TDS or an advance is not one).

A party ledger with no master record is not a reason to drop a voucher: its side is then read
from a purchase or sales line alone. A line on another ledger with no master is reported, never
skipped (``GstDocument.complete``).

A **sales document** is the same with Sundry Debtors and Sales Accounts, Direct Incomes or
Indirect Incomes. It is an invoice when the party ledger is credited on balance (purchases) or
debited (sales), and a credit note otherwise.

The document's taxable value is the net of the purchase or sales lines, its taxes the net of the
GST tax-ledger lines, both on the side opposite the party; its value is their sum. So TDS or any
other line that is neither does not change it. A tax ledger is one whose ``gst_duty_head`` is, in
any case, IGST, CGST, SGST/UTGST or Cess (``books.py``), or the long names Integrated Tax, Central
Tax or State Tax that ``docs/formats/tally.md`` records from Tally Help (T5).
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from decimal import Decimal
from typing import Final, Literal

from munim.books import BANK_CASH_GROUPS, EXPENSE_GROUPS, ZERO, Books, Voucher, primary_group
from munim.gst.values import Values
from munim.util import total

Side = Literal["purchases", "sales"]
DocDirection = Literal["invoice", "credit_note"]
TaxField = Literal["igst", "cgst", "sgst", "cess"]

DUTY_HEADS: Final[Mapping[str, TaxField]] = {
    "igst": "igst",
    "integrated tax": "igst",
    "cgst": "cgst",
    "central tax": "cgst",
    "sgst/utgst": "sgst",
    "state tax": "sgst",
    "cess": "cess",
}
PARTY_GROUP: Final[Mapping[Side, str]] = {"purchases": "Sundry Creditors", "sales": "Sundry Debtors"}
COUNTER_GROUPS: Final[Mapping[Side, frozenset[str]]] = {
    "purchases": EXPENSE_GROUPS,
    "sales": frozenset({"Sales Accounts", "Direct Incomes", "Indirect Incomes"}),
}


def tax_field(duty_head: str | None) -> TaxField | None:
    return DUTY_HEADS.get((duty_head or "").strip().casefold())


@dataclass(frozen=True)
class LedgerIndex:
    """Each ledger's primary group and GST tax field, by case-folded name. Built once per call."""

    group: Mapping[str, str]
    tax: Mapping[str, TaxField]
    name: Mapping[str, str]
    gstin: Mapping[str, str | None]

    @staticmethod
    def of(books: Books) -> LedgerIndex:
        group, tax, name, gstin = {}, {}, {}, {}
        by_parent: dict[str, str] = {}  # primary_group depends only on the parent: resolve each once
        for ledger in books.ledgers:
            fold = ledger.name.casefold()
            parent = ledger.parent.strip().casefold()
            if parent not in by_parent:
                by_parent[parent] = primary_group(ledger, books.groups)
            group[fold] = by_parent[parent]
            name[fold] = ledger.name
            gstin[fold] = ledger.gstin
            field = tax_field(ledger.gst_duty_head)
            if field is not None:
                tax[fold] = field
        return LedgerIndex(group=group, tax=tax, name=name, gstin=gstin)


@dataclass(frozen=True)
class GstDocument:
    voucher: Voucher
    party_ledger: str  # the ledger's own spelling
    direction: DocDirection
    values: Values
    party_known: bool = True  # the party ledger has a master record
    complete: bool = True  # every other ledger the voucher names has a master record


def _signed(voucher: Voucher, ledgers: frozenset[str], debit_positive: bool) -> Decimal:
    return total(
        e.amount if e.is_debit == debit_positive else -e.amount
        for e in voucher.entries
        if e.ledger.casefold() in ledgers
    )


def _values(voucher: Voucher, index: LedgerIndex, counter: frozenset[str], debit_positive: bool) -> Values:
    taxable = total(
        e.amount if e.is_debit == debit_positive else -e.amount
        for e in voucher.entries
        if e.ledger.casefold() in counter
    )
    taxes: dict[TaxField, Decimal] = {"igst": ZERO, "cgst": ZERO, "sgst": ZERO, "cess": ZERO}
    for e in voucher.entries:
        field = index.tax.get(e.ledger.casefold())
        if field is not None:
            taxes[field] += e.amount if e.is_debit == debit_positive else -e.amount
    value = total((taxable, *taxes.values()))
    return Values(value, taxable, taxes["igst"], taxes["cgst"], taxes["sgst"], taxes["cess"])


def has_bank_or_cash(voucher: Voucher, index: LedgerIndex) -> bool:
    return any(index.group.get(e.ledger.casefold()) in BANK_CASH_GROUPS for e in voucher.entries)


def has_ledger_master(voucher: Voucher, index: LedgerIndex) -> bool:
    """Whether the party ledger the voucher names has a master record."""
    return voucher.party_ledger.casefold() in index.group


def _recognised(
    voucher: Voucher, index: LedgerIndex, party: str, party_is_debit: bool, counter: frozenset[str]
) -> bool:
    """Whether a line opposite the party shows the side. Without a party master only a purchase
    or sales line does; with one, a GST line or a line on a ledger without a master also does."""
    opposite = [e.ledger.casefold() for e in voucher.entries if e.is_debit != party_is_debit]
    if any(f in counter for f in opposite):
        return True
    if party not in index.group:
        return False
    return any(f in index.tax or f not in index.group for f in opposite)


def classify(voucher: Voucher, index: LedgerIndex, side: Side) -> GstDocument | None:
    """The voucher as a GST document of ``side``, or None when its structure is not one.

    A party ledger without a master is never refused for that alone: the side is then read from
    the purchase or sales lines, and the document says ``party_known=False``. A document with
    any line on a ledger without a master says ``complete=False``: its values miss that line.
    """
    party = voucher.party_ledger.casefold()
    party_group = index.group.get(party)
    if not party or (party_group is not None and party_group != PARTY_GROUP[side]):
        return None
    if has_bank_or_cash(voucher, index):
        return None
    party_credit = _signed(voucher, frozenset({party}), debit_positive=False)
    if party_credit == ZERO:
        return None
    party_is_debit = party_credit < ZERO
    folds = {e.ledger.casefold() for e in voucher.entries}
    counter = frozenset(f for f in folds if index.group.get(f) in COUNTER_GROUPS[side])
    if not _recognised(voucher, index, party, party_is_debit, counter):
        return None
    invoice = party_is_debit if side == "sales" else not party_is_debit
    return GstDocument(
        voucher=voucher,
        party_ledger=index.name.get(party, voucher.party_ledger),
        direction="invoice" if invoice else "credit_note",
        values=_values(voucher, index, counter, debit_positive=not party_is_debit),
        party_known=party_group is not None,
        complete=all(f in index.group for f in folds - {party}),
    )
