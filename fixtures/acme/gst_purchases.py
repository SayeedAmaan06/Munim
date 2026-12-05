"""October 2025 GST purchases of the synthetic Acme Traders, against fixtures/gstr2b/acme_2025_10.md.

Imported by generate.py, which appends these vouchers after the TDS ones. The XML shape is the one
docs/formats/tally.md documents (TallyPrime Release 3.0 GST tags, invoice mode). All names, GSTINs,
HSN codes, quantities and rates are synthetic sample data, not a statement of law or a tariff
classification.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from xml.sax.saxutils import escape

ZERO = Decimal("0.00")
TOLERANCE = Decimal("1.00")
COMPANY_GSTIN = "29ZZACM0001A1ZD"  # Acme Traders, the recipient in the GSTR-2B file
PLACE_OF_SUPPLY = "Karnataka"  # state code 29 in the GSTR-2B file; Tally keeps a state name
PURCHASE_LOCAL = "Purchase - Local GST"
PURCHASE_INTERSTATE = "Purchase - Interstate GST"
INPUT_CGST, INPUT_SGST, INPUT_IGST = "Input CGST", "Input SGST", "Input IGST"

# name -> GSTIN, exactly as in fixtures/gstr2b/acme_2025_10.md. The PAN is characters 3 to 12.
SUPPLIERS: dict[str, str] = {
    "Kaveri Packaging Supplies": "29ZZKPS0002B1Z3",
    "Hebbal Paper Traders": "29ZZHPT0003C1Z2",
    "Deccan Office Mart": "29ZZDOM0004D1ZC",
    "Tungabhadra Steel Stores": "29ZZTSS0005E1ZF",
    "Northline Logistics Supplies": "06ZZNLS0006F1Z4",
    "Malnad Cleaning Products": "29ZZMCP0007G1ZG",
}

# Stock items: name -> (HSN code, unit). SYNTHETIC SAMPLE DATA: plausible-looking codes, not a
# classification. "Office Files" and "Ruled Registers" share HSN 4820 but are bought at 12% and 5%:
# the one HSN rate inconsistency the fixture seeds.
STOCK_ITEMS: dict[str, tuple[str, str]] = {
    "Corrugated Boxes": ("4819", "Nos"),
    "Kraft Paper Rolls": ("4804", "Kgs"),
    "Office Files": ("4820", "Nos"),
    "Ruled Registers": ("4820", "Nos"),
    "MS Angles": ("7216", "Kgs"),
    "Stretch Film Rolls": ("3920", "Rolls"),
    "Floor Cleaner": ("3402", "Ltrs"),
}

# (ledger name, duty head as books.py spells it). See docs/formats/tally.md section 4.
TAX_LEDGERS = ((INPUT_CGST, "CGST"), (INPUT_SGST, "SGST/UTGST"), (INPUT_IGST, "IGST"))


@dataclass(frozen=True)
class Amounts:
    taxable: Decimal
    igst: Decimal
    cgst: Decimal
    sgst: Decimal

    @property
    def total(self) -> Decimal:
        return self.taxable + self.igst + self.cgst + self.sgst

    def as_json(self) -> dict[str, str]:
        return {"taxable_value": f"{self.taxable:.2f}", "igst": f"{self.igst:.2f}",
                "cgst": f"{self.cgst:.2f}", "sgst": f"{self.sgst:.2f}", "cess": "0.00",
                "total": f"{self.total:.2f}"}


def _local(taxable: str, half_tax: str) -> Amounts:
    return Amounts(Decimal(taxable), ZERO, Decimal(half_tax), Decimal(half_tax))


@dataclass(frozen=True)
class Doc:
    number: str
    day: int  # October 2025
    supplier: str
    item: str
    quantity: int
    rate: int  # integrated GST rate in percent
    gstr2b: Amounts | None  # None: not in the GSTR-2B file
    books: Amounts | None  # None: not recorded in the books
    category: str
    credit_note: bool = False

    @property
    def when(self) -> date:
        return date(2025, 10, self.day)


def _same(number: str, day: int, supplier: str, item: str, qty: int, rate: int, amounts: Amounts,
          credit_note: bool = False) -> Doc:
    return Doc(number, day, supplier, item, qty, rate, amounts, amounts, "matched", credit_note)


KPS, HPT, DOM = "Kaveri Packaging Supplies", "Hebbal Paper Traders", "Deccan Office Mart"
TSS, NLS, MCP = "Tungabhadra Steel Stores", "Northline Logistics Supplies", "Malnad Cleaning Products"

# In the order of the GSTR-2B file, then the extra purchase. See the seeds in generate.py.
DOCS: tuple[Doc, ...] = (
    _same("KPS/101", 3, KPS, "Corrugated Boxes", 500, 5, _local("10000.00", "250.00")),
    _same("KPS/118", 17, KPS, "Corrugated Boxes", 1200, 5, _local("24000.00", "600.00")),
    _same("HPT-2025-341", 6, HPT, "Kraft Paper Rolls", 250, 12, _local("15000.00", "900.00")),
    _same("HPT-2025-362", 21, HPT, "Kraft Paper Rolls", 140, 12, _local("8500.00", "510.00")),
    _same("HPT-CN-07", 28, HPT, "Kraft Paper Rolls", 25, 12, _local("1500.00", "90.00"), credit_note=True),
    _same("DOM/0457", 9, DOM, "Office Files", 160, 12, _local("3200.00", "192.00")),
    Doc("DOM/0491", 24, DOM, "Ruled Registers", 105, 5, _local("4750.00", "118.75"),
        _local("5250.00", "131.25"), "mismatched"),
    _same("TSS/25-26/212", 13, TSS, "MS Angles", 700, 12, _local("42000.00", "2520.00")),
    Doc("TSS/25-26/230", 27, TSS, "MS Angles", 310, 12, _local("18600.00", "1116.00"),
        _local("18600.60", "1116.00"), "matched"),
    _same("NLS/OCT/0093", 15, NLS, "Stretch Film Rolls", 120, 12,
          Amounts(Decimal("36000.00"), Decimal("4320.00"), ZERO, ZERO)),
    _same("MCP-1182", 20, MCP, "Floor Cleaner", 320, 5, _local("6400.00", "160.00")),
    Doc("MCP-1206", 30, MCP, "Floor Cleaner", 0, 12, _local("2900.00", "174.00"), None, "missing_in_books"),
    Doc("KPS/126", 29, KPS, "Corrugated Boxes", 360, 5, None, _local("7200.00", "180.00"), "missing_in_gstr2b"),
)


def _money(amount: Decimal, debit: bool) -> str:
    return f"{'-' if debit else ''}{amount:.2f}"


def _ledger_line(ledger: str, amount: Decimal, debit: bool) -> str:
    return (f"<LEDGERENTRIES.LIST><LEDGERNAME>{escape(ledger)}</LEDGERNAME>"
            f"<ISDEEMEDPOSITIVE>{'Yes' if debit else 'No'}</ISDEEMEDPOSITIVE>"
            f"<AMOUNT>{_money(amount, debit)}</AMOUNT></LEDGERENTRIES.LIST>\n")


def _rate_rows(rate: int) -> str:
    half = Decimal(rate) / 2
    rows = (("CGST", f"{half:g}"), ("SGST/UTGST", f"{half:g}"), ("IGST", str(rate)))
    return "".join(f"<RATEDETAILS.LIST><GSTRATEDUTYHEAD>{escape(head)}</GSTRATEDUTYHEAD>"
                   f"<GSTRATE> {value}</GSTRATE></RATEDETAILS.LIST>" for head, value in rows)


def _stock_line(doc: Doc, amounts: Amounts, inward: bool) -> str:
    hsn, unit = STOCK_ITEMS[doc.item]
    ledger = PURCHASE_LOCAL if amounts.igst == ZERO else PURCHASE_INTERSTATE
    flag = "Yes" if inward else "No"
    qty = f" {doc.quantity} {unit}"
    return (f"<ALLINVENTORYENTRIES.LIST><STOCKITEMNAME>{escape(doc.item)}</STOCKITEMNAME>"
            f"<GSTHSNNAME>{hsn}</GSTHSNNAME>{_rate_rows(doc.rate)}"
            f"<ISDEEMEDPOSITIVE>{flag}</ISDEEMEDPOSITIVE><AMOUNT>{_money(amounts.taxable, inward)}</AMOUNT>"
            f"<ACTUALQTY>{qty}</ACTUALQTY><BILLEDQTY>{qty}</BILLEDQTY>\n"
            f"<ACCOUNTINGALLOCATIONS.LIST><LEDGERNAME>{escape(ledger)}</LEDGERNAME>"
            f"<ISDEEMEDPOSITIVE>{flag}</ISDEEMEDPOSITIVE><AMOUNT>{_money(amounts.taxable, inward)}</AMOUNT>"
            "</ACCOUNTINGALLOCATIONS.LIST></ALLINVENTORYENTRIES.LIST>\n")


def vtype_of(doc: Doc) -> str:
    return "Debit Note" if doc.credit_note else "Purchase"


def voucher_xml(doc: Doc, n: int) -> str:
    """One invoice-mode voucher. A purchase debits stock and tax and credits the supplier; the debit
    note for a supplier's credit note does the reverse."""
    assert doc.books is not None
    amounts, inward, vtype = doc.books, not doc.credit_note, vtype_of(doc)
    taxes = ((INPUT_CGST, amounts.cgst), (INPUT_SGST, amounts.sgst), (INPUT_IGST, amounts.igst))
    narration = (f"Debit note for credit note {doc.number}" if doc.credit_note
                 else f"Purchase invoice {doc.number}")
    return (
        f'<VOUCHER REMOTEID="acme-{n:04d}" VCHTYPE="{vtype}" ACTION="Create">\n'
        f"<DATE>{doc.when:%Y%m%d}</DATE><GUID>acme-guid-{n:04d}</GUID>"
        f"<VOUCHERTYPENAME>{vtype}</VOUCHERTYPENAME><VOUCHERNUMBER>{vtype[0]}-{n}</VOUCHERNUMBER>"
        f"<NARRATION>{escape(narration)}</NARRATION><ISCANCELLED>No</ISCANCELLED><ISOPTIONAL>No</ISOPTIONAL>\n"
        f"<ISINVOICE>Yes</ISINVOICE><REFERENCE>{escape(doc.number)}</REFERENCE>"
        f"<REFERENCEDATE>{doc.when:%Y%m%d}</REFERENCEDATE>"
        f"<PARTYLEDGERNAME>{escape(doc.supplier)}</PARTYLEDGERNAME>"
        f"<PARTYGSTIN>{SUPPLIERS[doc.supplier]}</PARTYGSTIN><PLACEOFSUPPLY>{PLACE_OF_SUPPLY}</PLACEOFSUPPLY>"
        f"<CMPGSTIN>{COMPANY_GSTIN}</CMPGSTIN>\n"
        f"{_stock_line(doc, amounts, inward)}"
        f"{_ledger_line(doc.supplier, amounts.total, not inward)}"
        + "".join(_ledger_line(name, tax, inward) for name, tax in taxes if tax != ZERO)
        + "</VOUCHER>\n"
    )


def booked() -> tuple[Doc, ...]:
    return tuple(d for d in DOCS if d.books is not None)


def ledgers_xml() -> str:
    """Supplier, purchase and tax ledgers, in the shape docs/formats/tally.md documents."""
    suppliers = "".join(
        f'<LEDGER NAME="{escape(name)}"><PARENT>Sundry Creditors</PARENT>'
        f"<INCOMETAXNUMBER>{gstin[2:12]}</INCOMETAXNUMBER>"
        "<LEDGSTREGDETAILS.LIST><APPLICABLEFROM>20170701</APPLICABLEFROM>"
        f"<GSTREGISTRATIONTYPE>Regular</GSTREGISTRATIONTYPE><GSTIN>{gstin}</GSTIN></LEDGSTREGDETAILS.LIST>"
        "</LEDGER>\n"
        for name, gstin in SUPPLIERS.items()
    )
    purchases = "".join(f'<LEDGER NAME="{escape(n)}"><PARENT>Purchase Accounts</PARENT></LEDGER>\n'
                        for n in (PURCHASE_LOCAL, PURCHASE_INTERSTATE))
    taxes = "".join(f'<LEDGER NAME="{escape(n)}"><PARENT>Duties &amp; Taxes</PARENT>'
                    f"<GSTDUTYHEAD>{escape(head)}</GSTDUTYHEAD></LEDGER>\n" for n, head in TAX_LEDGERS)
    return suppliers + purchases + taxes


def _differences(doc: Doc) -> dict[str, str] | None:
    if doc.books is None or doc.gstr2b is None:
        return None
    books, gstr2b = doc.books.as_json(), doc.gstr2b.as_json()
    return {k: f"{Decimal(books[k]) - Decimal(gstr2b[k]):.2f}" for k in books}


def _document(doc: Doc, numbers: dict[str, int]) -> dict[str, object]:
    n = numbers.get(doc.number)
    books: dict[str, object] | None = None
    if doc.books is not None and n is not None:
        books = {"voucher_guid": f"acme-guid-{n:04d}", "voucher_number": f"{vtype_of(doc)[0]}-{n}",
                 "voucher_type": vtype_of(doc), **doc.books.as_json()}
    return {
        "document_number": doc.number,
        "document_type": "credit_note" if doc.credit_note else "invoice",
        "document_date": doc.when.isoformat(),
        "supplier": doc.supplier,
        "supplier_gstin": SUPPLIERS[doc.supplier],
        "category": doc.category,
        "books": books,
        "gstr2b": doc.gstr2b.as_json() if doc.gstr2b is not None else None,
        "differences": _differences(doc),
    }


def _hsn_inconsistencies(numbers: dict[str, int]) -> list[dict[str, object]]:
    by_hsn: dict[str, list[Doc]] = {}
    for doc in booked():
        by_hsn.setdefault(STOCK_ITEMS[doc.item][0], []).append(doc)
    out: list[dict[str, object]] = []
    for hsn, docs in sorted(by_hsn.items()):
        rates = sorted({d.rate for d in docs})
        if len(rates) > 1:
            lines = [{"voucher_number": f"{vtype_of(d)[0]}-{numbers[d.number]}", "reference": d.number,
                      "item": d.item, "gst_rate": str(d.rate)} for d in docs]
            out.append({"hsn": hsn, "rates": [str(r) for r in rates], "lines": lines})
    return out


def expected_json(numbers: dict[str, int]) -> str:
    """The reconciliation answer for fixtures/acme against its GSTR-2B file, as JSON text."""
    counts: dict[str, int] = {}
    for doc in DOCS:
        counts[doc.category] = counts.get(doc.category, 0) + 1
    data = {
        "description": "Expected GSTR-2B reconciliation and HSN check for the synthetic Acme Traders "
                       "books (fixtures/acme) against gstr2b/acme_2025_10.json. Written by generate.py.",
        "recipient_gstin": COMPANY_GSTIN,
        "return_period": "102025",
        "gstr2b_file": "gstr2b/acme_2025_10.json",
        "tolerance": f"{TOLERANCE:.2f}",
        "categories": {
            "matched": "in both, every amount within the tolerance",
            "mismatched": "in both, some amount differs by more than the tolerance",
            "missing_in_books": "in GSTR-2B, no purchase voucher carries the document number",
            "missing_in_gstr2b": "a purchase voucher whose document number GSTR-2B does not list",
        },
        "differences_are": "books minus GSTR-2B",
        "counts": dict(sorted(counts.items())),
        "documents": [_document(d, numbers) for d in DOCS],
        "hsn_inconsistencies": _hsn_inconsistencies(numbers),
    }
    return json.dumps(data, indent=2, ensure_ascii=False) + "\n"
