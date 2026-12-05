"""Regenerate the synthetic `acme` FY 2025-26 Tally exports: python fixtures/acme/generate.py [out-dir]

Writes groups.xml, ledgers.xml, vouchers.xml and gst_expected.json into out-dir (default: this folder).
The output is the same on every OS: the XML files keep the CRLF line ends they were first written with.

These are synthetic bookkeeping entries. Every amount and percentage below is what the fictional
bookkeeper entered; no rate here is a statement of the law.

Seeded TDS problems (and nothing else):
 (a) contractor bill 40,000 with no TDS (ABC Contractors)
 (b) professional fees 60,000 with TDS 1,200, 2% instead of 10% (XYZ & Co)
 (c) rent 60,000 a month with correct TDS; May's TDS deposited 8 days late (Landlord)
 (d) vendor without PAN, TDS deducted at 20% (No Pan Traders)
 (e) contractor across two ledger spellings, one PAN, 4 x 30,000, no TDS (Shree/Shri Ganesh)
 (f) TDS booked through a separate journal, fully correct (Sharma Roadlines)
 (g) contractor TDS deducted in January 2026 but deposited on 20 Nov 2026, after the return due date
     (Om Builders): NOT_DEPOSITED at 30 Sep 2026; LATE_DEPOSIT plus a 21(b) disallowance at 31 Dec 2026
Also, from the previous year: a March 2025 rent bill whose TDS is paid by a 25 April 2025 challan, which
must not be credited to April 2025's deduction.
Clean vendors below every limit: Quick Courier, Kumar Agencies, Om Stationers.

Seeded GST differences, October 2025, against gstr2b/acme_2025_10.json (the twelve documents of
fixtures/gstr2b/acme_2025_10.md; data in gst_purchases.py, the answer in gst_expected.json):
 (h) nine documents recorded exactly as in GSTR-2B, one of them Hebbal Paper Traders' credit note
     HPT-CN-07, booked as a Debit Note voucher that debits the supplier
 (i) TSS/25-26/230 recorded with taxable value 18,600.60 instead of 18,600.00: matches (within Rs 1)
 (j) DOM/0491 recorded with taxable value 5,250.00 instead of 4,750.00, tax 131.25 + 131.25 instead of
     118.75 + 118.75: mismatched
 (k) MCP-1206 (Malnad Cleaning Products) not recorded in the books: missing in the books
 (l) KPS/126 (Kaveri Packaging Supplies, 29 Oct 2025, 7,200.00 + 180.00 + 180.00) recorded in the books
     but not in GSTR-2B: missing in GSTR-2B
 (m) HSN 4820 bought at 12% (Office Files, DOM/0457) and at 5% (Ruled Registers, DOM/0491): the one
     HSN rate inconsistency. HSN codes are synthetic sample data, not a classification.
The GST vouchers come after the 44 TDS vouchers, which stay byte for byte as they were.
"""

from __future__ import annotations

import sys
from datetime import date
from pathlib import Path
from xml.sax.saxutils import escape

import gst_purchases

HERE = Path(__file__).parent

GROUPS = [
    ("Current Liabilities", "\x04 Primary"), ("Current Assets", "\x04 Primary"),
    ("Sundry Creditors", "Current Liabilities"), ("Duties & Taxes", "Current Liabilities"),
    ("Bank Accounts", "Current Assets"), ("Direct Expenses", "\x04 Primary"),
    ("Indirect Expenses", "\x04 Primary"), ("Contract Work", "Direct Expenses"),
    ("Local Vendors", "Sundry Creditors"), ("Purchase Accounts", "\x04 Primary"),
]

LEDGERS: list[tuple[str, str, str | None, str | None]] = [  # name, parent, PAN, GSTIN
    ("ABC Contractors", "Local Vendors", "ABCCT1234F", "29ABCCT1234F1Z5"),
    ("XYZ & Co", "Sundry Creditors", "ABCFX1234K", None),
    ("Landlord", "Sundry Creditors", "ABCPL1234Q", None),
    ("No Pan Traders", "Sundry Creditors", None, None),
    ("Shree Ganesh Ent.", "Local Vendors", "AAACG1234F", None),
    ("Shri Ganesh Enterprises", "Local Vendors", "AAACG1234F", "29AAACG1234F1Z9"),
    ("Sharma Roadlines", "Sundry Creditors", "AAFFS1234K", None),
    ("Quick Courier", "Sundry Creditors", "AAACQ1234C", None),
    ("Kumar Agencies", "Sundry Creditors", "AAKPK1234A", None),
    ("Om Builders", "Sundry Creditors", "AAFCO1234B", None),
    ("Om Stationers", "Sundry Creditors", None, None),
    ("Labour Charges", "Contract Work", None, None),
    ("Job Work Charges", "Direct Expenses", None, None),
    ("Freight Charges", "Direct Expenses", None, None),
    ("Professional Fees", "Indirect Expenses", None, None),
    ("Office Rent", "Indirect Expenses", None, None),
    ("Courier Charges", "Indirect Expenses", None, None),
    ("Commission", "Indirect Expenses", None, None),
    ("Printing & Stationery", "Indirect Expenses", None, None),
    ("TDS on Contractors 194C", "Duties & Taxes", None, None),
    ("TDS on Professional 194J", "Duties & Taxes", None, None),
    ("TDS on Rent 194I", "Duties & Taxes", None, None),
    ("HDFC Bank", "Bank Accounts", None, None),
]

vouchers: list[str] = []
_n = 0


def voucher(d: date, vtype: str, narration: str, lines: list[tuple[str, int, bool]]) -> None:
    """lines: (ledger, amount in rupees, is_debit)."""
    global _n
    _n += 1
    entries = "".join(
        "<ALLLEDGERENTRIES.LIST>"
        f"<LEDGERNAME>{escape(ledger)}</LEDGERNAME>"
        f"<ISDEEMEDPOSITIVE>{'Yes' if dr else 'No'}</ISDEEMEDPOSITIVE>"
        f"<AMOUNT>{'-' if dr else ''}{amount}.00</AMOUNT>"
        "</ALLLEDGERENTRIES.LIST>\n"
        for ledger, amount, dr in lines
    )
    vouchers.append(
        f'<VOUCHER REMOTEID="acme-{_n:04d}" VCHTYPE="{vtype}" ACTION="Create">\n'
        f"<DATE>{d:%Y%m%d}</DATE><GUID>acme-guid-{_n:04d}</GUID>"
        f"<VOUCHERTYPENAME>{vtype}</VOUCHERTYPENAME><VOUCHERNUMBER>{vtype[0]}-{_n}</VOUCHERNUMBER>"
        f"<NARRATION>{escape(narration)}</NARRATION><ISCANCELLED>No</ISCANCELLED><ISOPTIONAL>No</ISOPTIONAL>\n"
        f"{entries}</VOUCHER>\n"
    )


def bill(d: date, party: str, expense: str, amount: int, tds: int = 0, tds_ledger: str = "") -> None:
    lines = [(expense, amount, True), (party, amount - tds, False)]
    if tds:
        lines.append((tds_ledger, tds, False))
    voucher(d, "Purchase", f"{expense} bill", lines)


def deposit(d: date, tds_ledger: str, amount: int) -> None:
    voucher(d, "Payment", "TDS challan", [(tds_ledger, amount, True), ("HDFC Bank", amount, False)])


def next_month(d: date, day: int) -> date:
    return date(d.year + (d.month == 12), d.month % 12 + 1, day)


# previous year: March 2025 rent, TDS paid by the 25 April 2025 challan
bill(date(2025, 3, 1), "Landlord", "Office Rent", 60000, 6000, "TDS on Rent 194I")
deposit(date(2025, 4, 25), "TDS on Rent 194I", 6000)
# (a) contractor bill 40,000, no TDS
bill(date(2025, 4, 15), "ABC Contractors", "Labour Charges", 40000)
# (b) professional fees 60,000, TDS 1,200 (2%), deposited on time
bill(date(2025, 6, 1), "XYZ & Co", "Professional Fees", 60000, 1200, "TDS on Professional 194J")
deposit(date(2025, 7, 5), "TDS on Professional 194J", 1200)
# (c) rent 60,000 a month, TDS 6,000; May's deposited on 15 June (due 7 June)
for m in range(12):
    d = date(2025 + (m >= 9), (3 + m) % 12 + 1, 1)
    bill(d, "Landlord", "Office Rent", 60000, 6000, "TDS on Rent 194I")
    if d.month == 5:
        deposit(date(2025, 6, 15), "TDS on Rent 194I", 6000)
    elif d.month == 3:
        deposit(date(2026, 4, 25), "TDS on Rent 194I", 6000)
    else:
        deposit(next_month(d, 5), "TDS on Rent 194I", 6000)
# (d) vendor without PAN, TDS at 20%, deposited on time
bill(date(2025, 7, 10), "No Pan Traders", "Labour Charges", 50000, 10000, "TDS on Contractors 194C")
deposit(date(2025, 8, 6), "TDS on Contractors 194C", 10000)
# (e) one PAN, two ledger spellings, 4 x 30,000, no TDS
for day, party in ((5, "Shree Ganesh Ent."), (12, "Shree Ganesh Ent."), (19, "Shri Ganesh Enterprises"),
                   (26, "Shri Ganesh Enterprises")):
    bill(date(2025, 9, day), party, "Job Work Charges", 30000)
# (f) TDS through a separate journal in the same month, deposited on time
bill(date(2025, 8, 10), "Sharma Roadlines", "Freight Charges", 50000)
voucher(date(2025, 8, 20), "Journal", "TDS on freight",
        [("Sharma Roadlines", 1000, True), ("TDS on Contractors 194C", 1000, False)])
deposit(date(2025, 9, 5), "TDS on Contractors 194C", 1000)
# (g) TDS deducted in January 2026, deposited after the return due date
bill(date(2026, 1, 10), "Om Builders", "Labour Charges", 60000, 1200, "TDS on Contractors 194C")
deposit(date(2026, 11, 20), "TDS on Contractors 194C", 1200)
# clean vendors below every limit
bill(date(2025, 10, 3), "Quick Courier", "Courier Charges", 8000)
bill(date(2025, 11, 3), "Kumar Agencies", "Commission", 15000)
bill(date(2025, 12, 3), "Om Stationers", "Printing & Stationery", 5000)
voucher(date(2025, 12, 20), "Payment", "paid stationer", [("Om Stationers", 5000, True), ("HDFC Bank", 5000, False)])

# (h) to (m): the October 2025 GST purchases, appended after the TDS vouchers
gst_numbers: dict[str, int] = {}
for doc in gst_purchases.booked():
    _n += 1
    gst_numbers[doc.number] = _n
    vouchers.append(gst_purchases.voucher_xml(doc, _n))


def envelope(body: str) -> str:
    return ("<ENVELOPE><HEADER><VERSION>1</VERSION><STATUS>1</STATUS></HEADER><BODY><DESC></DESC>"
            f"<DATA><COLLECTION>\n{body}</COLLECTION></DATA></BODY></ENVELOPE>\n")


def ctrl(text: str) -> str:
    return escape(text).replace("\x04", "&#4;")


def write(out: Path) -> None:
    def put(name: str, text: str, newline: str) -> None:
        (out / name).write_text(text, encoding="utf-8", newline=newline)

    # The XML was first written on Windows with CRLF line ends; keep them on every OS.
    put("groups.xml", envelope("".join(
        f'<GROUP NAME="{ctrl(n)}"><PARENT>{ctrl(p)}</PARENT></GROUP>\n' for n, p in GROUPS)), "\r\n")
    put("ledgers.xml", envelope("".join(
        f'<LEDGER NAME="{escape(n)}"><PARENT>{escape(p)}</PARENT>'
        + (f"<INCOMETAXNUMBER>{pan}</INCOMETAXNUMBER>" if pan else "")
        + (f"<PARTYGSTIN>{gst}</PARTYGSTIN>" if gst else "")
        + "</LEDGER>\n" for n, p, pan, gst in LEDGERS) + gst_purchases.ledgers_xml()), "\r\n")
    put("vouchers.xml", envelope("".join(vouchers)), "\r\n")
    put("gst_expected.json", gst_purchases.expected_json(gst_numbers), "\n")


if __name__ == "__main__":
    write(Path(sys.argv[1]) if len(sys.argv) > 1 else HERE)
