"""Cases on GST and TDS, and the multi-step cases that need two or three tools.

TDS answers rest on the seed text of ``fixtures/acme/generate.py`` (amounts, rates, days, dates)
and are cross-checked against the books; no rate or due date is written here.
"""

from __future__ import annotations

import datetime as dt
from collections import defaultdict
from decimal import Decimal

from evals import derive as d
from evals.specs_base import (
    AMOUNT,
    COUNT,
    DATE,
    DOC,
    HSN,
    NAME,
    NAMES,
    RATES,
    YESNO,
    Facts,
    Spec,
    both,
    check,
    differing,
    mixed_hsn,
    only_booked,
    only_filed,
)
from munim.books import Voucher

RENT_TDS = "TDS on Rent 194I"


def _gstin_answer(f: Facts, name: str) -> str:
    gstin = d.ledger(f.books, name).gstin
    check(gstin is not None, f"{name} has a GSTIN")
    return "yes" if d.gstin_valid(str(gstin)) else "no"


def _rates(f: Facts) -> list[list[str]]:
    rates = sorted(d.hsn_rates(f.books)[mixed_hsn(f)])
    return [[str(r), f"{r}%"] for r in rates]


def _agreeing(f: Facts) -> int:
    count = sum(1 for n in both(f) if not d.differs(f.booked[n], f.filed[n], f.limit))
    check(count == d.expected_counts()["matched"], "matched count agrees with gst_expected.json")
    return count


def _invalid_gstins(f: Facts) -> list[list[str]]:
    bad = [led.name for led in f.books.ledgers if led.gstin and not d.gstin_valid(led.gstin)]
    check(bool(bad), "some ledger GSTIN is invalid")
    return [[name] for name in sorted(bad)]


GST = (
    Spec("gst-01", "gst", "easy", "yesno", YESNO,
         "Is the GSTIN on the ledger Shri Ganesh Enterprises valid in its format and check character?",
         lambda f: _gstin_answer(f, "Shri Ganesh Enterprises")),
    Spec("gst-02", "gst", "easy", "yesno", YESNO,
         "Is the GSTIN on the ledger Northline Logistics Supplies valid in its format and check character?",
         lambda f: _gstin_answer(f, "Northline Logistics Supplies")),
    Spec("gst-03", "gst", "medium", "text", DOC,
         "Which document in Acme's GSTR-2B for October 2025 has no matching purchase in the books?",
         lambda f: [only_filed(f)]),
    Spec("gst-04", "gst", "medium", "text", DOC,
         "Which October 2025 purchase recorded in the books is missing from GSTR-2B? Give the supplier's "
         "document number.", lambda f: [only_booked(f)]),
    Spec("gst-05", "gst", "medium", "text", DOC,
         lambda f: f"Which October 2025 document is in both the books and GSTR-2B but differs by more than "
         f"Rs {f.limit} in some amount?", lambda f: [differing(f)]),
    Spec("gst-06", "gst", "hard", "amount", AMOUNT,
         lambda f: f"For the October 2025 document that is in both the books and GSTR-2B but differs by more "
         f"than Rs {f.limit}, by how much does its total value in the books exceed the total in GSTR-2B?",
         lambda f: d.money(f.booked[differing(f)].total - f.filed[differing(f)].total)),
    Spec("gst-07", "gst", "medium", "text", HSN,
         "Which HSN code was bought at more than one GST rate in October 2025?", lambda f: [mixed_hsn(f)]),
    Spec("gst-08", "gst", "medium", "set", RATES,
         lambda f: f"At which GST rates were items under HSN {mixed_hsn(f)} bought in October 2025?", _rates),
    Spec("gst-09", "gst", "hard", "count", COUNT,
         lambda f: f"How many October 2025 documents agree between the books and GSTR-2B within Rs {f.limit} "
         "on every amount?", _agreeing),
    Spec("gst-10", "gst", "medium", "set", NAMES,
         "Which ledgers carry a GSTIN that fails the format or check-character test?", _invalid_gstins),
)  # fmt: skip


# -- TDS ---------------------------------------------------------------------------------------------


def _bills(f: Facts, party: str) -> list[Voucher]:
    return [v for v, _, debit in d.lines(f.books, party) if not debit and v.vtype == "Purchase"]


def _april_bill_without_tds(f: Facts) -> list[str]:
    credits = [
        (e.ledger, e.amount)
        for v, _, debit in d.lines(f.books, "Labour Charges")
        if debit and d.in_month(v.date, 2025, 4) and not d.has_tds(v, f.books)
        for e in v.entries
        if not e.is_debit
    ]
    found = d.one(credits, "April labour bill without TDS")
    assert isinstance(found, tuple)
    party, amount = found
    check(party == f.seeds.no_tds_party and amount == f.seeds.no_tds_amount, "seed (a) bill")
    return [party]


def _short_deducted(f: Facts) -> str:
    s = f.seeds
    bill = d.one(_bills(f, s.professional_party), "professional fee bill")
    assert isinstance(bill, Voucher)
    tds = sum((e.amount for e in bill.entries if e.ledger in d.tds_ledgers(f.books)), Decimal(0))
    check(tds == s.professional_tds, "seed (b) TDS in the books")
    check(tds == s.professional_fee * s.professional_tds_rate_used / 100, "seed (b) rate used")
    return d.money(s.professional_fee * s.professional_tds_rate_due / 100 - tds)


def _late_rent_deposit(f: Facts) -> str:
    month = dt.datetime.strptime(f.seeds.rent_late_month, "%B").month
    year = 2025 if month >= 4 else 2026
    after = (year + month // 12, month % 12 + 1)
    paid = [v for v, _, debit in d.lines(f.books, RENT_TDS) if debit and (v.date.year, v.date.month) == after]
    found = d.one(paid, "rent TDS deposit after the late month")
    assert isinstance(found, Voucher)
    return found.date.isoformat()


def _no_pan_party(f: Facts) -> list[str]:
    no_pan = {led.name for led in d.creditors(f.books) if led.pan is None}
    parties = {p for p in no_pan if any(d.has_tds(v, f.books) for v in _bills(f, p))}
    party = str(d.one(parties, "PAN-less party with TDS"))
    check(party == f.seeds.no_pan_party, "seed (d) party")
    return [party]


def _no_pan_tds(f: Facts) -> str:
    party = _no_pan_party(f)[0]
    bill = d.one(_bills(f, party), "PAN-less party's bill")
    assert isinstance(bill, Voucher)
    tds = sum((e.amount for e in bill.entries if e.ledger in d.tds_ledgers(f.books)), Decimal(0))
    gross = sum((e.amount for e in bill.entries if e.is_debit), Decimal(0))
    check(tds == gross * f.seeds.no_pan_rate / 100, "seed (d) rate")
    return d.money(tds)


def _late_return_party(f: Facts) -> list[str]:
    party = f.seeds.late_return_party
    deposits = [v for v, _, debit in d.lines(f.books, "TDS on Contractors 194C") if debit]
    check(any(v.date == f.seeds.late_return_deposit for v in deposits), "seed (g) deposit in the books")
    check(any(d.has_tds(v, f.books) for v in _bills(f, party)), "seed (g) deduction in the books")
    return [party]


def _two_spellings(f: Facts) -> list[str]:
    groups: dict[str, list[str]] = defaultdict(list)
    for led in f.books.ledgers:
        if led.pan is not None:
            groups[led.pan].append(led.name)
    s = f.seeds

    def seeded(names: list[str]) -> bool:
        bills = [b for n in names for b in _bills(f, n) if not d.has_tds(b, f.books)]
        return len(names) > 1 and len(bills) == s.two_spellings_bills

    found = [g for g in groups.values() if seeded(g)]
    check(len(found) == 1, "exactly one seed (e) PAN group")
    return sorted(found[0])


def _not_deducted(f: Facts) -> list[list[str]]:
    return [[f.seeds.no_tds_party], _two_spellings(f)]


def _rent_deposits(f: Facts) -> int:
    return len([v for v, _, debit in d.lines(f.books, RENT_TDS) if debit and d.in_fy(v.date)])


TDS = (
    Spec("tds-01", "tds", "easy", "text", NAME,
         "Which vendor's April 2025 labour bill had no TDS deducted?", _april_bill_without_tds),
    Spec("tds-02", "tds", "hard", "amount", AMOUNT,
         "By how much was TDS short deducted on the professional fees billed by XYZ & Co?",
         _short_deducted, engine=True),
    Spec("tds-03", "tds", "hard", "count", COUNT,
         "One deposit of TDS on rent in FY 2025-26 was late. By how many days was it late?",
         lambda f: f.seeds.rent_days_late, engine=True),
    Spec("tds-04", "tds", "medium", "date", DATE,
         "One deposit of TDS on rent in FY 2025-26 was late. On what date was it paid?",
         _late_rent_deposit, engine=True),
    Spec("tds-05", "tds", "medium", "text", NAME,
         "Which vendor with no PAN on record had TDS deducted from its bill?", _no_pan_party),
    Spec("tds-06", "tds", "medium", "amount", AMOUNT,
         "How much TDS was deducted in FY 2025-26 from bills of vendors that have no PAN on record?",
         _no_pan_tds),
    Spec("tds-07", "tds", "hard", "text", NAME,
         "Which vendor's TDS, deducted in January 2026, was deposited only after the due date of the "
         "TDS return?", _late_return_party, engine=True),
    Spec("tds-08", "tds", "hard", "set", NAMES,
         "Which vendors had TDS that should have been deducted but was not deducted at all in FY 2025-26? "
         "Treat ledgers that share a PAN as one vendor and name each once.", _not_deducted, engine=True),
    Spec("tds-09", "tds", "medium", "count", COUNT,
         "How many payments debit the ledger TDS on Rent 194I with a date from 1 April 2025 to "
         "31 March 2026, whichever month's tax each one pays?", _rent_deposits),
)  # fmt: skip


# -- multi-step ------------------------------------------------------------------------------------


def _filed_supplier_booked_value(f: Facts) -> str:
    gstin = f.filed[only_filed(f)].supplier_gstin
    total = sum((b.taxable for b in f.booked.values() if b.voucher.party_gstin == gstin), Decimal(0))
    check(total > 0, "the supplier has recorded purchases")
    return d.money(total)


def _low_rate_date(f: Facts) -> str:
    hsn = mixed_hsn(f)
    low = min(d.hsn_rates(f.books)[hsn])
    found = d.one(
        (v for v in f.books.vouchers for i in v.inventory if i.hsn == hsn and i.gst_rate == low),
        "voucher with the lower rate",
    )
    assert isinstance(found, Voucher)
    return found.date.isoformat()


def _low_rate_question(f: Facts) -> str:
    low = min(d.hsn_rates(f.books)[mixed_hsn(f)])
    return f"On what date was the purchase made that booked an item under HSN {mixed_hsn(f)} at {low}%?"


MULTISTEP = (
    Spec("multistep-01", "multistep", "hard", "amount", AMOUNT,
         "Find the October 2025 purchase that is in the books but missing from GSTR-2B, and give the "
         "CGST booked on it.", lambda f: d.money(f.booked[only_booked(f)].cgst)),
    Spec("multistep-02", "multistep", "medium", "text", NAME,
         "Which supplier issued the October 2025 document whose amounts differ between the books and "
         "GSTR-2B?", lambda f: [f.booked[differing(f)].voucher.party_ledger]),
    Spec("multistep-03", "multistep", "hard", "amount", AMOUNT,
         "One supplier has an October 2025 document in GSTR-2B that the books lack. What is the taxable "
         "value of that supplier's October 2025 purchases that the books do record?",
         _filed_supplier_booked_value),
    Spec("multistep-04", "multistep", "hard", "date", DATE, _low_rate_question, _low_rate_date),
)  # fmt: skip
