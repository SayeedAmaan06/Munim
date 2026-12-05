"""Match the books' supplier documents with GSTR-2B documents and sort each into one category.

Match key: the supplier GSTIN and the document number, each with surrounding space removed and
upper-cased. Nothing else is normalised and nothing is matched fuzzily: "KPS/101" and "KPS-101"
are different documents. An amendment (``b2ba``, ``cdnra``) is matched on its amended number.
Place of supply is never used.

Documents sharing a key are paired in date order; any left over are missing on their side,
unless a document with the same key is in the adjacent months (books dated in the month before
or after, or a GSTR-2B for the period before or after): then the pair is ``matched_other_period``.
GSTR-2B documents rejected on IMS are paired after the others and reported as rejected, whether
or not the books carry them. Amounts within ``books.TOLERANCE`` (Rs 1) agree.
"""

from __future__ import annotations

import datetime as dt
from collections import defaultdict
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from decimal import Decimal
from typing import Final, Literal

from munim.books import TOLERANCE
from munim.gst.gstr2b import Gstr2bDocument
from munim.gst.purchases import PurchaseDoc
from munim.gst.values import AMOUNT_FIELDS, AmountField

Category = Literal[
    "matched",
    "mismatched",
    "matched_other_period",
    "missing_in_gstr2b",
    "missing_in_books",
    "rejected",
]
CATEGORIES: Final[tuple[Category, ...]] = (
    "matched",
    "mismatched",
    "matched_other_period",
    "missing_in_gstr2b",
    "missing_in_books",
    "rejected",
)
Key = tuple[str, str]


@dataclass(frozen=True)
class AmountDifference:
    field: AmountField
    books: Decimal
    gstr2b: Decimal


@dataclass(frozen=True)
class DateDifference:
    books: dt.date
    gstr2b: dt.date


@dataclass(frozen=True)
class KindDifference:
    books: str
    gstr2b: str


Difference = AmountDifference | DateDifference | KindDifference


@dataclass(frozen=True)
class Pair:
    category: Category
    books: PurchaseDoc | None
    gstr2b: Gstr2bDocument | None
    differences: tuple[Difference, ...] = ()


def key(gstin: str, number: str) -> Key:
    return gstin.strip().upper(), number.strip().upper()


def amounts_agree(a: Decimal, b: Decimal) -> bool:
    return abs(a - b) <= TOLERANCE


def _direction(kind: str) -> str:
    return "out" if kind == "credit_note" else "in"


def differences(books: PurchaseDoc, gstr2b: Gstr2bDocument) -> tuple[Difference, ...]:
    """Every field on which the two documents disagree, in a fixed order."""
    left, right = books.values, gstr2b.values
    found: list[Difference] = [
        AmountDifference(name, left.get(name), right.get(name))
        for name in AMOUNT_FIELDS
        if not amounts_agree(left.get(name), right.get(name))
    ]
    if books.date != gstr2b.date:
        found.append(DateDifference(books.date, gstr2b.date))
    if _direction(books.kind) != _direction(gstr2b.kind):
        found.append(KindDifference(books.kind, gstr2b.kind))
    return tuple(found)


def _paired(books: PurchaseDoc, gstr2b: Gstr2bDocument) -> Pair:
    diffs = differences(books, gstr2b)
    if gstr2b.rejected:
        return Pair("rejected", books, gstr2b, diffs)
    return Pair("mismatched" if diffs else "matched", books, gstr2b, diffs)


@dataclass(frozen=True)
class _Twins:
    books: dict[Key, PurchaseDoc]
    gstr2b: dict[Key, Gstr2bDocument]


def _leftover_books(b: PurchaseDoc, k: Key, twins: _Twins) -> Pair:
    twin = twins.gstr2b.get(k)
    if twin is None:
        return Pair("missing_in_gstr2b", b, None)
    return Pair("matched_other_period", b, twin, differences(b, twin))


def _leftover_gstr2b(g: Gstr2bDocument, k: Key, twins: _Twins) -> Pair:
    twin = twins.books.get(k)
    if g.rejected:
        return Pair("rejected", None, g)
    if twin is None:
        return Pair("missing_in_books", None, g)
    return Pair("matched_other_period", twin, g, differences(twin, g))


def _pairs_for_key(
    k: Key, books: Sequence[PurchaseDoc], gstr2b: Sequence[Gstr2bDocument], twins: _Twins
) -> list[Pair]:
    left = sorted(books, key=lambda d: (d.date, d.voucher.guid))
    right = sorted(gstr2b, key=lambda d: (d.rejected, d.date))
    out = [_paired(b, g) for b, g in zip(left, right, strict=False)]
    out.extend(_leftover_books(b, k, twins) for b in left[len(right) :])
    out.extend(_leftover_gstr2b(g, k, twins) for g in right[len(left) :])
    return out


def _twins(books: Iterable[PurchaseDoc], gstr2b: Iterable[Gstr2bDocument]) -> _Twins:
    """The earliest document per key in the adjacent months; rejected 2B documents are no twins."""
    by_books: dict[Key, PurchaseDoc] = {}
    for b in sorted(books, key=lambda x: x.date):
        by_books.setdefault(key(b.supplier_gstin, b.number), b)
    by_2b: dict[Key, Gstr2bDocument] = {}
    for g in sorted(gstr2b, key=lambda x: x.date):
        if not g.rejected:
            by_2b.setdefault(key(g.supplier_gstin, g.number), g)
    return _Twins(by_books, by_2b)


def reconcile(
    books: Iterable[PurchaseDoc],
    gstr2b: Iterable[Gstr2bDocument],
    *,
    other_books: Iterable[PurchaseDoc] = (),
    other_gstr2b: Iterable[Gstr2bDocument] = (),
) -> tuple[Pair, ...]:
    """Every document of the month on either side exactly once, sorted by category, GSTIN, number."""
    left: defaultdict[Key, list[PurchaseDoc]] = defaultdict(list)
    right: defaultdict[Key, list[Gstr2bDocument]] = defaultdict(list)
    for b in books:
        left[key(b.supplier_gstin, b.number)].append(b)
    for g in gstr2b:
        right[key(g.supplier_gstin, g.number)].append(g)
    twins = _twins(other_books, other_gstr2b)
    order = {c: i for i, c in enumerate(CATEGORIES)}
    ranked = [
        ((order[p.category], k), p)
        for k in sorted(left.keys() | right.keys())
        for p in _pairs_for_key(k, left[k], right[k], twins)
    ]
    return tuple(p for _, p in sorted(ranked, key=lambda item: item[0]))
