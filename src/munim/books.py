"""The books as read from Tally: masters, vouchers and attached documents.

All data classes are frozen. Money is ``decimal.Decimal``. The first six fields of ``Voucher`` and
the fields of ``Group``, ``Ledger`` and ``Entry`` match tdscheck's domain model, so the audit tools
can convert without loss. Everything after them is what the GST tools need.

Owned by the lead; agents never edit this file.
"""

from __future__ import annotations

import datetime as dt
import re
from collections.abc import Sequence
from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal

TOLERANCE = Decimal("1.00")
CENT = Decimal("0.01")
ZERO = Decimal("0")

PAN_RE = re.compile(r"^[A-Z]{5}[0-9]{4}[A-Z]$")


@dataclass(frozen=True)
class Group:
    name: str
    parent: str


@dataclass(frozen=True)
class Ledger:
    name: str
    parent: str
    pan: str | None
    gstin: str | None
    # Set on tax ledgers only: the duty head exactly as Tally wrote it on the ledger master.
    # Readers compare it case-insensitively. None for every other ledger.
    gst_duty_head: str | None = None


@dataclass(frozen=True)
class Entry:
    """One ledger line of a voucher. ``amount`` is always positive; ``is_debit`` gives the side."""

    ledger: str
    amount: Decimal
    is_debit: bool


@dataclass(frozen=True)
class InventoryLine:
    """One stock line of an invoice-mode voucher. Any field Tally did not export is None."""

    item: str
    amount: Decimal  # taxable value of the line, always positive
    hsn: str | None = None
    gst_rate: Decimal | None = None  # the integrated rate in percent, e.g. Decimal("18")
    quantity: Decimal | None = None
    unit: str | None = None


@dataclass(frozen=True)
class Voucher:
    guid: str
    date: dt.date
    vtype: str
    number: str
    narration: str
    entries: tuple[Entry, ...]
    # The supplier's own invoice number and date, which is what GSTR-2B carries.
    reference: str = ""
    reference_date: dt.date | None = None
    party_ledger: str = ""
    party_gstin: str | None = None
    place_of_supply: str = ""
    inventory: tuple[InventoryLine, ...] = ()


@dataclass(frozen=True)
class Document:
    """A file that travels with the books, such as a GSTR-2B download. ``text`` is its content."""

    kind: str  # "gstr2b" in v0.1
    name: str  # the file name, without any directory
    text: str


@dataclass(frozen=True)
class Books:
    company: str
    groups: tuple[Group, ...]
    ledgers: tuple[Ledger, ...]
    vouchers: tuple[Voucher, ...]
    documents: tuple[Document, ...] = ()


# Tally's 28 predefined groups, except the two that are too broad to be useful
# (Current Liabilities, Current Assets).
PREDEFINED_GROUPS: frozenset[str] = frozenset(
    {
        "Branch / Divisions",
        "Capital Account",
        "Direct Expenses",
        "Direct Incomes",
        "Fixed Assets",
        "Indirect Expenses",
        "Indirect Incomes",
        "Investments",
        "Loans (Liability)",
        "Misc. Expenses (ASSET)",
        "Purchase Accounts",
        "Sales Accounts",
        "Suspense A/c",
        "Bank Accounts",
        "Bank OD A/c",
        "Cash-in-Hand",
        "Deposits (Asset)",
        "Duties & Taxes",
        "Loans & Advances (Asset)",
        "Provisions",
        "Reserves & Surplus",
        "Secured Loans",
        "Stock-in-Hand",
        "Sundry Creditors",
        "Sundry Debtors",
        "Unsecured Loans",
    }
)
PARTY_GROUPS: frozenset[str] = frozenset(
    {"Sundry Creditors", "Sundry Debtors", "Unsecured Loans", "Secured Loans", "Loans (Liability)"}
)
EXPENSE_GROUPS: frozenset[str] = frozenset(
    {"Direct Expenses", "Indirect Expenses", "Purchase Accounts", "Fixed Assets"}
)
BANK_CASH_GROUPS: frozenset[str] = frozenset({"Bank Accounts", "Bank OD A/c", "Cash-in-Hand"})
TAX_GROUP = "Duties & Taxes"

_PREDEFINED_BY_FOLD = {g.casefold(): g for g in PREDEFINED_GROUPS}
_ROOTS = frozenset({"", "primary"})


def fy_of(d: dt.date) -> str:
    """Indian financial year label, April to March: 31 Mar 2026 -> "2025-26"."""
    start = d.year if d.month >= 4 else d.year - 1
    return f"{start}-{(start + 1) % 100:02d}"


def fy_bounds(fy: str) -> tuple[dt.date, dt.date]:
    """First and last day of a financial year label such as "2025-26". Raises ValueError."""
    if not re.fullmatch(r"[0-9]{4}-[0-9]{2}", fy):
        raise ValueError(f"financial year {fy!r} is not of the form 2025-26")
    start = int(fy[:4])
    if int(fy[5:]) != (start + 1) % 100:
        raise ValueError(f"financial year {fy!r} does not span consecutive years")
    return dt.date(start, 4, 1), dt.date(start + 1, 3, 31)


def valid_pan(pan: str | None) -> str | None:
    """Upper-cased PAN if it has the PAN shape, else None."""
    if pan is None:
        return None
    p = pan.strip().upper()
    return p if PAN_RE.match(p) else None


def primary_group(ledger: Ledger, groups: Sequence[Group]) -> str:
    """Nearest predefined Tally group among the ledger's ancestors, else the topmost ancestor."""
    parents = {g.name.casefold(): g.parent for g in groups}
    name = ledger.parent.strip()
    seen: set[str] = set()
    while True:
        fold = name.casefold()
        if fold in _PREDEFINED_BY_FOLD:
            return _PREDEFINED_BY_FOLD[fold]
        parent = parents.get(fold)
        if parent is None or parent.strip().casefold() in _ROOTS or fold in seen:
            return name
        seen.add(fold)
        name = parent.strip()


def party_key(ledger: Ledger) -> str:
    """The PAN, upper-cased, when valid; otherwise the ledger name."""
    return valid_pan(ledger.pan) or ledger.name


def q2(x: Decimal) -> Decimal:
    """Quantise money to paise."""
    return x.quantize(CENT, rounding=ROUND_HALF_UP)
