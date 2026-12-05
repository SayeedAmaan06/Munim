"""HSN-wise totals of the inventory lines of one side's GST documents, and codes with several rates.

Only vouchers that ``documents.classify`` finds to be documents of the side asked for are read
(purchases by default). A credit note's lines are subtracted. More than one ``gst_rate`` under one
HSN code is a pattern in the books. It says nothing about which rate the law applies to any goods.
"""

from __future__ import annotations

import datetime as dt
from collections import defaultdict
from collections.abc import Sequence
from dataclasses import dataclass
from decimal import Decimal

from munim.books import Books, InventoryLine, Voucher
from munim.gst.documents import LedgerIndex, Side, classify
from munim.util import total


@dataclass(frozen=True)
class Line:
    voucher: Voucher
    party_ledger: str
    line: InventoryLine
    sign: int  # +1 for an invoice, -1 for a credit note

    @property
    def amount(self) -> Decimal:
        return self.line.amount * self.sign


@dataclass(frozen=True)
class RateGroup:
    rate: Decimal | None
    lines: tuple[Line, ...]

    @property
    def taxable_value(self) -> Decimal:
        return total(x.amount for x in self.lines)


@dataclass(frozen=True)
class HsnGroup:
    hsn: str | None  # None: the lines that carry no HSN code
    lines: tuple[Line, ...]
    rates: tuple[RateGroup, ...]
    quantity: Decimal | None  # only when every line has a quantity and all share one unit
    unit: str | None

    @property
    def taxable_value(self) -> Decimal:
        return total(x.amount for x in self.lines)

    @property
    def rates_differ(self) -> bool:
        return len({r.rate for r in self.rates if r.rate is not None}) > 1


def _hsn(line: InventoryLine) -> str | None:
    code = (line.hsn or "").strip()
    return code or None


def _unit(line: InventoryLine) -> str:
    return (line.unit or "").strip().casefold()


def _quantity(lines: Sequence[Line]) -> tuple[Decimal | None, str | None]:
    if any(x.line.quantity is None for x in lines) or len({_unit(x.line) for x in lines}) != 1:
        return None, None
    unit = (lines[0].line.unit or "").strip() or None
    return total((x.line.quantity or Decimal(0)) * x.sign for x in lines), unit


def _rates(lines: Sequence[Line]) -> tuple[RateGroup, ...]:
    by_rate: defaultdict[Decimal | None, list[Line]] = defaultdict(list)
    for x in lines:
        by_rate[x.line.gst_rate].append(x)
    ordered = sorted(by_rate, key=lambda r: (r is None, r if r is not None else Decimal(0)))
    return tuple(RateGroup(rate, tuple(by_rate[rate])) for rate in ordered)


def _group(hsn: str | None, lines: Sequence[Line]) -> HsnGroup:
    quantity, unit = _quantity(lines)
    return HsnGroup(hsn=hsn, lines=tuple(lines), rates=_rates(lines), quantity=quantity, unit=unit)


@dataclass(frozen=True)
class HsnSummary:
    groups: tuple[HsnGroup, ...]
    # Documents of the side with no stock line (service or ledger-mode invoices): their taxable
    # value is in no HSN row, so it is counted here. Credit notes count negative.
    without_stock_lines: int
    taxable_without_stock_lines: Decimal
    # Vouchers with stock lines that are a GST document of neither side (for example, a party
    # ledger without a master and no purchase or sales line): their lines are in no row.
    stock_vouchers_not_read: int


OTHER_SIDE: dict[Side, Side] = {"purchases": "sales", "sales": "purchases"}


def hsn_groups(books: Books, start: dt.date, end: dt.date, side: Side) -> HsnSummary:
    """One group per HSN code over the side's inventory lines dated in the range, "no HSN" last."""
    index = LedgerIndex.of(books)
    by_hsn: defaultdict[str | None, list[Line]] = defaultdict(list)
    no_stock: list[Decimal] = []
    not_read = 0
    for voucher in books.vouchers:
        if not start <= voucher.date <= end:
            continue
        doc = classify(voucher, index, side)
        if doc is None:
            other = classify(voucher, index, OTHER_SIDE[side])
            not_read += bool(voucher.inventory) and other is None
            continue
        sign = 1 if doc.direction == "invoice" else -1
        if not voucher.inventory:
            no_stock.append(doc.values.taxable_value * sign)
        for line in voucher.inventory:
            by_hsn[_hsn(line)].append(Line(voucher, doc.party_ledger, line, sign))
    ordered = sorted(by_hsn, key=lambda h: (h is None, h or ""))
    return HsnSummary(
        groups=tuple(_group(h, by_hsn[h]) for h in ordered),
        without_stock_lines=len(no_stock),
        taxable_without_stock_lines=total(no_stock),
        stock_vouchers_not_read=not_read,
    )
