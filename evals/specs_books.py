"""Cases on the ledgers and vouchers: lookups, aggregation and negatives."""

from __future__ import annotations

from decimal import Decimal

from evals import derive as d
from evals.specs_base import (
    AMOUNT,
    COUNT,
    DATE,
    DOC,
    DOCS,
    HSN,
    VOUCHERS,
    Facts,
    Spec,
    check,
    mixed_hsn,
    net_debit,
    october,
    vouchers_debiting,
)
from munim.books import Voucher


def _freight_date(f: Facts) -> str:
    found = d.one(
        (
            v
            for v in f.books.vouchers
            if any(e.ledger == "Freight Charges" and e.is_debit for e in v.entries)
            and any(e.ledger == "Sharma Roadlines" and not e.is_debit for e in v.entries)
        ),
        "freight bill from Sharma Roadlines",
    )
    assert isinstance(found, Voucher)
    return found.date.isoformat()


def _northline_reference(f: Facts) -> list[str]:
    refs = (v.reference for v in f.books.vouchers if v.party_ledger == "Northline Logistics Supplies")
    return [str(d.one(refs, "Northline purchase"))]


def _ganesh_billed(f: Facts) -> str:
    names = {led.name for led in d.same_pan(f.books, "Shri Ganesh Enterprises")}
    total = sum((d.credits(f.books, n, d.in_fy) for n in names), Decimal(0))
    check(total == f.seeds.two_spellings_bills * f.seeds.two_spellings_amount, "seed (e) total")
    return d.money(total)


def _october_debits(f: Facts) -> str:
    total = sum(
        (e.amount for v in f.books.vouchers if october(v.date) for e in v.entries if e.is_debit),
        Decimal(0),
    )
    return d.money(total)


def _october_purchases(f: Facts) -> str:
    names = [led.name for led in f.books.ledgers if led.name.startswith("Purchase - ")]
    check(len(names) == 2, "two GST purchase ledgers")
    return d.money(sum((net_debit(f, n, october) for n in names), Decimal(0)))


LOOKUPS = (
    Spec("lookup-01", "lookup", "easy", "amount", AMOUNT,
         "What was the total debit to the ledger Office Rent in September 2025?",
         lambda f: d.money(d.debits(f.books, "Office Rent", lambda x: d.in_month(x, 2025, 9)))),
    Spec("lookup-02", "lookup", "easy", "date", DATE,
         "On what date did Acme record the freight bill from Sharma Roadlines?", _freight_date),
    Spec("lookup-03", "lookup", "easy", "text", DOC,
         "What is the supplier's own invoice number on the October 2025 purchase from Northline "
         "Logistics Supplies?", _northline_reference),
    Spec("lookup-04", "lookup", "easy", "count", COUNT,
         "How many vouchers debit the ledger Job Work Charges?",
         lambda f: vouchers_debiting(f, "Job Work Charges", lambda _: True)),
    Spec("lookup-05", "lookup", "medium", "amount", AMOUNT,
         "How much input IGST did Acme book in October 2025, net of any reversal?",
         lambda f: d.money(net_debit(f, "Input IGST", october))),
    Spec("lookup-06", "lookup", "medium", "amount", AMOUNT,
         "What is the total credited to the ledger Landlord from 1 April 2025 to 31 March 2026?",
         lambda f: d.money(d.credits(f.books, "Landlord", d.in_fy))),
)  # fmt: skip

AGGREGATIONS = (
    Spec("aggregation-01", "aggregation", "medium", "amount", AMOUNT,
         "Treating ledgers that share a PAN as one vendor, what was billed in FY 2025-26 by the vendor "
         "that includes the ledger Shri Ganesh Enterprises?", _ganesh_billed),
    Spec("aggregation-02", "aggregation", "easy", "count", COUNT,
         "How many ledgers carry the same PAN as the ledger Shree Ganesh Ent., counting that ledger itself?",
         lambda f: len(d.same_pan(f.books, "Shree Ganesh Ent."))),
    Spec("aggregation-03", "aggregation", "hard", "amount", AMOUNT,
         "What is the sum of every debit entry on the vouchers dated 1 to 31 October 2025 (each entry "
         "counted once, not netted by ledger)?", _october_debits),
    Spec("aggregation-04", "aggregation", "hard", "amount", AMOUNT,
         "What is the net value booked to the ledgers Purchase - Local GST and Purchase - Interstate GST "
         "together in October 2025, after any debit note?", _october_purchases),
    Spec("aggregation-05", "aggregation", "medium", "amount", AMOUNT,
         "What is the total credited to the ledger TDS on Contractors 194C in FY 2025-26?",
         lambda f: d.money(d.credits(f.books, "TDS on Contractors 194C", d.in_fy))),
    Spec("aggregation-06", "aggregation", "medium", "amount", AMOUNT,
         "What is the net debit to the ledger Input CGST in October 2025?",
         lambda f: d.money(net_debit(f, "Input CGST", october))),
    Spec("aggregation-07", "aggregation", "medium", "amount", AMOUNT,
         "Using only the vouchers, what is the net amount credited to the ledger HDFC Bank (credits minus "
         "debits) between 1 April 2025 and 31 March 2026?",
         lambda f: d.money(-net_debit(f, "HDFC Bank", d.in_fy))),
)  # fmt: skip


def _no_rejections(f: Facts) -> str:
    check("docRejdata" not in d.gstr2b_raw(), "GSTR-2B lists no rejected documents")
    return "none"


def _other_mixed_hsn(f: Facts) -> str:
    others = [h for h, r in d.hsn_rates(f.books).items() if len(r) > 1 and h != mixed_hsn(f)]
    check(not others, "only one HSN code has two rates")
    return "none"


def _gstin_disagreements(f: Facts) -> str:
    by_name = {led.name: led.gstin for led in f.books.ledgers}
    odd = [
        v.number
        for v in f.books.vouchers
        if october(v.date) and v.party_gstin and v.party_gstin != by_name.get(v.party_ledger)
    ]
    check(not odd, "every October party GSTIN matches its ledger")
    return "none"


NEGATIVES = (
    Spec("negative-01", "negative", "medium", "none", DOCS,
         "Which documents in Acme's October 2025 GSTR-2B were rejected?", _no_rejections),
    Spec("negative-02", "negative", "easy", "count", COUNT,
         "How many vouchers debit the ledger Commission in October 2025?",
         lambda f: vouchers_debiting(f, "Commission", october)),
    Spec("negative-03", "negative", "medium", "none", HSN,
         lambda f: f"Apart from HSN {mixed_hsn(f)}, which HSN codes were bought at more than one GST rate "
         "in October 2025?", _other_mixed_hsn),
    Spec("negative-05", "negative", "medium", "none", VOUCHERS,
         "Which October 2025 purchase vouchers carry a party GSTIN that differs from the GSTIN on the "
         "party's ledger?", _gstin_disagreements),
)  # fmt: skip
