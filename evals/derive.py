"""Facts about the synthetic ACME books, computed straight from the fixture.

Nothing here calls a Munim tool. The sources are: the parsed books (``tests.support``), the
GSTR-2B download read as plain JSON, the expected-answer file the generator wrote, and the
seed list at the top of ``fixtures/acme/generate.py``, read as text. Where an answer would need
a tax rate or a due date, it comes from that seed text and nowhere else. Arithmetic is in
``Decimal``. Every lookup that should find exactly one thing raises ``FixtureMismatchError`` when it
finds none or several, so a changed fixture stops the build instead of changing an answer.
"""

from __future__ import annotations

import datetime as dt
import json
import re
from collections.abc import Callable, Iterable, Iterator
from dataclasses import dataclass
from decimal import Decimal
from pathlib import Path

from munim.books import Books, Ledger, Voucher

REPO = Path(__file__).resolve().parent.parent
ACME = REPO / "fixtures" / "acme"
GENERATOR = ACME / "generate.py"
GST_EXPECTED = ACME / "gst_expected.json"
GSTR2B = ACME / "gstr2b" / "acme_2025_10.json"
CENT = Decimal("0.01")
_GSTIN_SHAPE = re.compile(r"^[0-9]{2}[A-Z]{5}[0-9]{4}[A-Z][1-9A-Z]Z[0-9A-Z]$")
_BASE36 = "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ"


class FixtureMismatchError(RuntimeError):
    """The fixture no longer says what a case was built on."""


def one(items: Iterable[object], what: str) -> object:
    found = list(items)
    if len(found) != 1:
        raise FixtureMismatchError(f"expected exactly one {what}, found {len(found)}")
    return found[0]


def money(value: Decimal) -> str:
    return str(value.quantize(CENT))


# -- the seed text -------------------------------------------------------------------------------


def _generator_text() -> str:
    return GENERATOR.read_text(encoding="utf-8")


def _amount(text: str) -> Decimal:
    return Decimal(text.replace(",", ""))


@dataclass(frozen=True)
class Seeds:
    """The seeded TDS problems, as the generator's docstring states them."""

    no_tds_amount: Decimal
    no_tds_party: str
    professional_fee: Decimal
    professional_tds: Decimal
    professional_tds_rate_used: Decimal
    professional_tds_rate_due: Decimal
    professional_party: str
    rent_late_month: str
    rent_days_late: int
    no_pan_rate: Decimal
    no_pan_party: str
    two_spellings_bills: int
    two_spellings_amount: Decimal
    late_return_party: str
    late_return_deposit: dt.date


_SEED_PATTERNS = {
    "a": r"\(a\) contractor bill ([\d,]+) with no TDS \(([^)]+)\)",
    "b": r"\(b\) professional fees ([\d,]+) with TDS ([\d,]+), (\d+)% instead of (\d+)% \(([^)]+)\)",
    "c": r"\(c\) rent [\d,]+ a month with correct TDS; (\w+)'s TDS deposited (\d+) days late",
    "d": r"\(d\) vendor without PAN, TDS deducted at (\d+)% \(([^)]+)\)",
    "e": r"\(e\) contractor across two ledger spellings, one PAN, (\d+) x ([\d,]+), no TDS",
    "g": r"\(g\) contractor TDS deducted in \w+ \d{4} but deposited on (\d+ \w+ \d{4}), "
    r"after the return due date\s+\(([^)]+)\)",
}


def _seed(text: str, key: str) -> tuple[str, ...]:
    match = re.search(_SEED_PATTERNS[key], text)
    if match is None:
        raise FixtureMismatchError(f"seed ({key}) is not in generate.py as the cases expect")
    return match.groups()


def seeds() -> Seeds:
    text = _generator_text()
    a, b, c, d = _seed(text, "a"), _seed(text, "b"), _seed(text, "c"), _seed(text, "d")
    e, g = _seed(text, "e"), _seed(text, "g")
    return Seeds(
        no_tds_amount=_amount(a[0]),
        no_tds_party=a[1],
        professional_fee=_amount(b[0]),
        professional_tds=_amount(b[1]),
        professional_tds_rate_used=Decimal(b[2]),
        professional_tds_rate_due=Decimal(b[3]),
        professional_party=b[4],
        rent_late_month=c[0],
        rent_days_late=int(c[1]),
        no_pan_rate=Decimal(d[0]),
        no_pan_party=d[1],
        two_spellings_bills=int(e[0]),
        two_spellings_amount=_amount(e[1]),
        late_return_party=g[1],
        late_return_deposit=dt.datetime.strptime(g[0], "%d %b %Y").date(),
    )


# -- the books ------------------------------------------------------------------------------------


def acme() -> Books:
    """The books read from the raw XML with the standard library, never with Munim's parser."""
    from evals import rawbooks  # noqa: PLC0415

    return rawbooks.read(ACME, "Acme Traders")


def in_month(day: dt.date, year: int, month: int) -> bool:
    return (day.year, day.month) == (year, month)


def in_fy(day: dt.date) -> bool:
    return dt.date(2025, 4, 1) <= day <= dt.date(2026, 3, 31)


def lines(books: Books, name: str) -> Iterator[tuple[Voucher, Decimal, bool]]:
    """(voucher, amount, is_debit) for every entry to the ledger ``name``."""
    for voucher in books.vouchers:
        for entry in voucher.entries:
            if entry.ledger == name:
                yield voucher, entry.amount, entry.is_debit


DateFilter = Callable[[dt.date], bool]


def debits(books: Books, name: str, keep: DateFilter) -> Decimal:
    return sum((a for v, a, dr in lines(books, name) if dr and keep(v.date)), Decimal(0))


def credits(books: Books, name: str, keep: DateFilter) -> Decimal:
    return sum((a for v, a, dr in lines(books, name) if not dr and keep(v.date)), Decimal(0))


def ledger(books: Books, name: str) -> Ledger:
    found = one((led for led in books.ledgers if led.name == name), f"ledger {name!r}")
    assert isinstance(found, Ledger)
    return found


def same_pan(books: Books, name: str) -> list[Ledger]:
    pan = ledger(books, name).pan
    if pan is None:
        raise FixtureMismatchError(f"ledger {name!r} has no PAN")
    return [led for led in books.ledgers if led.pan == pan]


def creditors(books: Books) -> list[Ledger]:
    """Ledgers whose group chain reaches Sundry Creditors."""
    parent = {g.name: g.parent for g in books.groups}

    def under(group: str) -> bool:
        seen: set[str] = set()
        while group and group not in seen:
            if group == "Sundry Creditors":
                return True
            seen.add(group)
            group = parent.get(group, "")
        return False

    return [led for led in books.ledgers if under(led.parent)]


def tds_ledgers(books: Books) -> set[str]:
    return {led.name for led in books.ledgers if led.name.startswith("TDS on ")}


def has_tds(voucher: Voucher, books: Books) -> bool:
    names = tds_ledgers(books)
    return any(e.ledger in names for e in voucher.entries)


# -- GSTIN ----------------------------------------------------------------------------------------


def gstin_valid(gstin: str) -> bool:
    """Shape and base-36 check character, written here from the published algorithm."""
    if not _GSTIN_SHAPE.match(gstin):
        return False
    total = 0
    for index, char in enumerate(gstin[:14]):
        product = _BASE36.index(char) * (1 if index % 2 == 0 else 2)
        total += product // 36 + product % 36
    return _BASE36[(36 - total % 36) % 36] == gstin[14]


# -- GSTR-2B and the expected reconciliation ------------------------------------------------------


@dataclass(frozen=True)
class Return2B:
    """One document of the GSTR-2B download, read as plain JSON."""

    number: str
    supplier_gstin: str
    supplier: str
    date: dt.date
    taxable: Decimal
    igst: Decimal
    cgst: Decimal
    sgst: Decimal
    total: Decimal


def _doc(raw: dict[str, object], number_key: str, ctin: str, name: str) -> Return2B:
    def amount(key: str) -> Decimal:
        value = raw[key]
        assert isinstance(value, Decimal | int)
        return Decimal(value)

    return Return2B(
        number=str(raw[number_key]),
        supplier_gstin=ctin,
        supplier=name,
        date=dt.datetime.strptime(str(raw["dt"]), "%d-%m-%Y").date(),
        taxable=amount("txval"),
        igst=amount("igst"),
        cgst=amount("cgst"),
        sgst=amount("sgst"),
        total=amount("val"),
    )


def gstr2b_raw() -> dict[str, object]:
    data = json.loads(GSTR2B.read_text(encoding="utf-8"), parse_float=Decimal)["data"]
    assert isinstance(data, dict)
    return data


def gstr2b_documents() -> list[Return2B]:
    docdata = gstr2b_raw()["docdata"]
    assert isinstance(docdata, dict)
    found = []
    for section, key, number_key in (("b2b", "inv", "inum"), ("cdnr", "nt", "ntnum")):
        for supplier in docdata.get(section, []):
            for raw in supplier[key]:
                found.append(_doc(raw, number_key, supplier["ctin"], supplier["trdnm"]))
    return found


def _gst_expected() -> dict[str, object]:
    raw = json.loads(GST_EXPECTED.read_text(encoding="utf-8"))
    assert isinstance(raw, dict)
    return raw


def tolerance() -> Decimal:
    return Decimal(str(_gst_expected()["tolerance"]))


def expected_counts() -> dict[str, int]:
    counts = _gst_expected()["counts"]
    assert isinstance(counts, dict)
    return {str(k): int(v) for k, v in counts.items()}


@dataclass(frozen=True)
class Booked:
    """An October 2025 purchase or debit note in the books, by the supplier's document number."""

    voucher: Voucher
    taxable: Decimal
    igst: Decimal
    cgst: Decimal
    sgst: Decimal
    total: Decimal


def _side(voucher: Voucher, names: set[str]) -> Decimal:
    return sum((e.amount for e in voucher.entries if e.ledger in names), Decimal(0))


def booked_october(books: Books) -> dict[str, Booked]:
    purchase = {led.name for led in books.ledgers if led.parent == "Purchase Accounts"}
    by_head = {
        head: {led.name for led in books.ledgers if (led.gst_duty_head or "").upper().startswith(head)}
        for head in ("IGST", "CGST", "SGST")
    }
    found = {}
    for voucher in books.vouchers:
        if not voucher.reference or not in_month(voucher.date, 2025, 10):
            continue
        found[voucher.reference] = Booked(
            voucher=voucher,
            taxable=_side(voucher, purchase),
            igst=_side(voucher, by_head["IGST"]),
            cgst=_side(voucher, by_head["CGST"]),
            sgst=_side(voucher, by_head["SGST"]),
            total=_side(voucher, {voucher.party_ledger}),
        )
    return found


def differs(booked: Booked, filed: Return2B, limit: Decimal) -> bool:
    pairs = (
        (booked.taxable, filed.taxable),
        (booked.igst, filed.igst),
        (booked.cgst, filed.cgst),
        (booked.sgst, filed.sgst),
        (booked.total, filed.total),
    )
    return any(abs(b - f) > limit for b, f in pairs)


def hsn_rates(books: Books) -> dict[str, set[Decimal]]:
    rates: dict[str, set[Decimal]] = {}
    for voucher in books.vouchers:
        if not in_month(voucher.date, 2025, 10):
            continue
        for line in voucher.inventory:
            if line.hsn is not None and line.gst_rate is not None:
                rates.setdefault(line.hsn, set()).add(line.gst_rate)
    return rates
