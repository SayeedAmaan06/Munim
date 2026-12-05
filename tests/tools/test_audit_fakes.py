"""Fakes for the audit tests (no tests here). Small stand-ins for the tdscheck engine.

They copy only the shape Munim reads (attribute names and types), never the engine's rules.
"""

from __future__ import annotations

import datetime as dt
import threading
from collections.abc import Sequence
from dataclasses import dataclass, field
from decimal import Decimal
from enum import StrEnum
from pathlib import Path
from types import SimpleNamespace
from typing import Any

from munim.books import Books, Entry, Group, Ledger, Voucher, fy_bounds, fy_of
from munim.tools._audit_engine import Engine

PAN = "AAACG1234F"


class Kind(StrEnum):
    NO_DEDUCTION = "NO_DEDUCTION"
    SHORT_DEDUCTION = "SHORT_DEDUCTION"
    WRONG_RATE = "WRONG_RATE"
    PAN_MISSING = "PAN_MISSING"
    LATE_DEDUCTION = "LATE_DEDUCTION"
    LATE_DEPOSIT = "LATE_DEPOSIT"
    NOT_DEPOSITED = "NOT_DEPOSITED"
    DEDUCTION_WITHOUT_LIABILITY = "DEDUCTION_WITHOUT_LIABILITY"
    UNATTRIBUTED_TDS_ENTRY = "UNATTRIBUTED_TDS_ENTRY"


class PayType(StrEnum):
    CONTRACTOR = "CONTRACTOR"
    PROFESSIONAL = "PROFESSIONAL"
    INTEREST = "INTEREST"
    RENT_LAND_BUILDING = "RENT_LAND_BUILDING"


@dataclass(frozen=True)
class FGroup:
    name: str
    parent: str


@dataclass(frozen=True)
class FLedger:
    name: str
    parent: str
    pan: str | None
    gstin: str | None


@dataclass(frozen=True)
class FEntry:
    ledger: str
    amount: Decimal
    is_debit: bool


@dataclass(frozen=True)
class FVoucher:
    guid: str
    date: dt.date
    vtype: str
    number: str
    narration: str
    entries: tuple[FEntry, ...]


@dataclass(frozen=True)
class FBooks:
    company: str
    groups: tuple[FGroup, ...]
    ledgers: tuple[FLedger, ...]
    vouchers: tuple[FVoucher, ...]


DOMAIN = SimpleNamespace(Group=FGroup, Ledger=FLedger, Entry=FEntry, Voucher=FVoucher, Books=FBooks)


class RulesMissingError(Exception):
    pass


@dataclass(frozen=True)
class FRule:
    id: str
    payment_type: PayType
    ids_by_deductee: dict[str, str] = field(default_factory=dict)


@dataclass(frozen=True)
class FRuleSet:
    fy: str
    rules: tuple[FRule, ...]
    unverified: tuple[str, ...]


ROWS = (
    FRule("C1", PayType.CONTRACTOR, {"INDIVIDUAL_HUF": "C1-ind"}),
    FRule("P1", PayType.PROFESSIONAL),
    FRule("I1", PayType.INTEREST),
    FRule("R1", PayType.RENT_LAND_BUILDING),
)


def rule_set(fy: str, verified: Sequence[str] = ()) -> FRuleSet:
    """Every row unverified except those named; "settings" names the settings row."""
    unverified = tuple(r.id for r in ROWS if r.id not in verified)
    if "settings" not in verified:
        unverified = (*unverified, f"settings-{fy}")
    return FRuleSet(fy, ROWS, unverified)


def finding(
    kind: Kind = Kind.NO_DEDUCTION,
    *,
    party: str = "Shri Ganesh Enterprises",
    party_key: str = PAN,
    payment_type: PayType | None = PayType.CONTRACTOR,
    rule_id: str | None = "C1",
    evidence: tuple[str, ...] = ("g1", "g2"),
    shortfall: str = "2400.00",
    actual: str = "0",
    note: str = "no TDS booked; year total exceeds the limit",
    fy: str = "2025-26",
) -> SimpleNamespace:
    return SimpleNamespace(
        kind=kind,
        party_key=party_key,
        party_name=party,
        payment_type=payment_type,
        rule_id=rule_id,
        fy=fy,
        base=Decimal("120000.00"),
        expected=Decimal("2400.00"),
        actual=Decimal(actual),
        shortfall=Decimal(shortfall),
        interest=Decimal("0"),
        evidence=evidence,
        note=note,
    )


def disallowance(
    evidence: tuple[str, ...] = ("g1", "g2"), payment_type: PayType = PayType.CONTRACTOR
) -> SimpleNamespace:
    return SimpleNamespace(
        party_key=PAN,
        party_name="Shri Ganesh Enterprises",
        payment_type=payment_type,
        fy="2025-26",
        ref="S-1",
        base=Decimal("120000.00"),
        pct=Decimal("0.50"),
        amount=Decimal("60000.00"),
        reason="not deducted",
        evidence=evidence,
    )


@dataclass
class Recorder:
    """A fake ``run_check``: records its call, loads the source, writes into the run folder.

    ``hold`` (when set) blocks the run until it is released, to test cancellation.
    """

    findings: tuple[Any, ...] = ()
    disallowances: tuple[Any, ...] = ()
    warnings: tuple[str, ...] = ("Unbalanced voucher g9",)
    unverified_rules: tuple[str, ...] | None = None
    calls: list[dict[str, Any]] = field(default_factory=list)
    loaded: list[Any] = field(default_factory=list)
    rule_dates: list[dt.date] = field(default_factory=list)
    fail_with: Exception | None = None
    started: threading.Event = field(default_factory=threading.Event)
    hold: threading.Event | None = None

    def __call__(
        self,
        source: Any,
        company: str,
        fy: str,
        store: Any,
        keyword: Any,
        llm: Any,
        run_dir: Path,
        as_of: dt.date,
    ) -> SimpleNamespace:
        self.calls.append(
            {
                "company": company,
                "fy": fy,
                "store": store,
                "keyword": keyword,
                "llm": llm,
                "run_dir": run_dir,
                "as_of": as_of,
            }
        )
        (store.path).write_text("labels", encoding="utf-8", newline="\n")
        self.started.set()
        if self.hold is not None:
            self.hold.wait(timeout=10)
        if self.fail_with is not None:
            raise self.fail_with
        start, end = fy_bounds(fy)
        self.loaded.append(source.load(company, dt.date(start.year, 2, 1), max(end, as_of)))
        run_dir.mkdir(parents=True)
        (run_dir / "snapshot.json").write_text("{}", encoding="utf-8", newline="\n")
        unverified = rule_set(fy).unverified if self.unverified_rules is None else self.unverified_rules
        return SimpleNamespace(
            findings=self.findings,
            disallowances=self.disallowances,
            awaiting_review=1,
            warnings=self.warnings,
            unverified_rules=unverified,
        )


@dataclass
class Store:
    path: Path


def fake_engine(recorder: Recorder, verified: Sequence[str] = ()) -> Engine:
    def rules_for(d: dt.date) -> FRuleSet:
        recorder.rule_dates.append(d)
        return rule_set(fy_of(d), verified)

    return Engine(
        run_check=recorder,
        label_store=Store,
        keyword_classifier=lambda: "keyword-classifier",
        rules_for=rules_for,
        domain=DOMAIN,
        rules_not_found=RulesMissingError,
    )


def small_books() -> Books:
    """Two spellings of one vendor (one PAN), a TDS challan, and a voucher outside the year."""

    def v(guid: str, day: dt.date, lines: tuple[tuple[str, str, bool], ...]) -> Voucher:
        entries = tuple(Entry(ledger, Decimal(amount), dr) for ledger, amount, dr in lines)
        return Voucher(guid, day, "Purchase", f"P-{guid}", "bill", entries, reference="INV-1")

    return Books(
        company="Test Co",
        groups=(Group("Local Vendors", "Sundry Creditors"),),
        ledgers=(
            Ledger("Shree Ganesh Ent.", "Local Vendors", PAN.lower(), None),
            Ledger("Shri Ganesh Enterprises", "Local Vendors", PAN, "29AAACG1234F1Z9", None),
            Ledger("Job Work Charges", "Direct Expenses", None, None),
            Ledger("TDS on Contractors", "Duties & Taxes", None, None, None),
            Ledger("HDFC Bank", "Bank Accounts", None, None),
        ),
        vouchers=(
            v(
                "g0",
                dt.date(2024, 12, 1),
                (("Job Work Charges", "10.00", True), ("HDFC Bank", "10.00", False)),
            ),
            v(
                "g1",
                dt.date(2025, 9, 5),
                (("Job Work Charges", "60000.00", True), ("Shree Ganesh Ent.", "60000.00", False)),
            ),
            v(
                "g2",
                dt.date(2025, 9, 19),
                (("Job Work Charges", "60000.00", True), ("Shri Ganesh Enterprises", "60000.00", False)),
            ),
            v(
                "g3",
                dt.date(2025, 10, 5),
                (("TDS on Contractors", "100.00", True), ("HDFC Bank", "100.00", False)),
            ),
            v("g1", dt.date(2025, 9, 6), (("Job Work Charges", "1.00", True), ("HDFC Bank", "1.00", False))),
            v(
                "g4",
                dt.date(2026, 11, 20),
                (("TDS on Contractors", "5.00", True), ("HDFC Bank", "5.00", False)),
            ),
        ),
    )


def large_books(n: int) -> Books:
    """``n`` bills of one vendor in FY 2025-26, for bound tests."""
    vouchers = tuple(
        Voucher(
            f"b{i}",
            dt.date(2025, 4, 1) + dt.timedelta(days=i % 360),
            "Purchase",
            f"B-{i}",
            "bill",
            (
                Entry("Job Work Charges", Decimal("100.00"), True),
                Entry("Shri Ganesh Enterprises", Decimal("100.00"), False),
            ),
        )
        for i in range(n)
    )
    base = small_books()
    return Books(company=base.company, groups=base.groups, ledgers=base.ledgers, vouchers=vouchers)
