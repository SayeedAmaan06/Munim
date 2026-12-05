"""The result rows of ``hsn_summary`` and the functions that build them."""

from __future__ import annotations

from decimal import Decimal
from typing import Final

from munim.gst.hsn import HsnGroup, Line
from munim.gst.reconcile_rows import evidence
from munim.models import Evidence, Model, Money
from munim.util import money

MAX_EVIDENCE_PER_RATE: Final = 20  # detailed format
CONCISE_EVIDENCE_PER_RATE: Final = 3  # concise format (ruling R20: evidence in every format)


class RateRow(Model):
    rate: str | None  # percent as the books record it; None for lines without a rate
    lines: int
    taxable_value: Money
    evidence: tuple[Evidence, ...]  # at most 3 lines (concise) or 20 (detailed)
    evidence_total: int  # how many lines the evidence would list without the cap


class HsnRow(Model):
    hsn: str | None  # None: the lines that carry no HSN code
    lines: int
    taxable_value: Money
    quantity: str | None
    unit: str | None
    rates_differ: bool
    rates: tuple[RateRow, ...]


def _line_evidence(x: Line) -> Evidence:
    return evidence(x.voucher, x.party_ledger)


def plain(value: Decimal) -> str:
    return format(value.normalize(), "f")


def hsn_row(group: HsnGroup, detailed: bool) -> HsnRow:
    cap = MAX_EVIDENCE_PER_RATE if detailed else CONCISE_EVIDENCE_PER_RATE
    rates = tuple(
        RateRow(
            rate=plain(r.rate) if r.rate is not None else None,
            lines=len(r.lines),
            taxable_value=money(r.taxable_value),
            evidence=tuple(_line_evidence(x) for x in r.lines[:cap]),
            evidence_total=len(r.lines),
        )
        for r in group.rates
    )
    return HsnRow(
        hsn=group.hsn,
        lines=len(group.lines),
        taxable_value=money(group.taxable_value),
        quantity=plain(group.quantity) if group.quantity is not None else None,
        unit=group.unit,
        rates_differ=group.rates_differ,
        rates=rates,
    )
