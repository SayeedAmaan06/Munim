"""In-memory books for the GST tool tests. Every name and GSTIN is synthetic."""

from __future__ import annotations

import datetime as dt
from decimal import Decimal
from pathlib import Path
from typing import Any

from munim.books import Books, Document, Entry, Group, InventoryLine, Ledger, Voucher
from munim.protocols import ToolContext
from munim.tools.gst import TOOLS

DATA = Path(__file__).resolve().parent / "data"

KPS = "Kaveri Packaging Supplies"
HPT = "Hebbal Paper Traders"
DOM = "Deccan Office Mart"
TSS = "Tungabhadra Steel Stores"
NLS = "Northline Logistics Supplies"
MCP = "Malnad Cleaning Products"
CUSTOMER = "Bangalore Retail House"
HARDWARE = "Local Hardware Stores"
BANK = "HDFC Bank"
TDS = "TDS on Contracts"

GSTINS = {
    KPS: "29ZZKPS0002B1Z3",
    HPT: "29ZZHPT0003C1Z2",
    DOM: "29ZZDOM0004D1ZC",
    TSS: "29ZZTSS0005E1ZF",
    NLS: "06ZZNLS0006F1Z4",
    MCP: "29ZZMCP0007G1ZG",
    CUSTOMER: "29ZZBRH0008H1Z1",
}

GROUPS = (
    Group("Local Suppliers", "Sundry Creditors"),
    Group("Sundry Creditors", "Current Liabilities"),
    Group("Sundry Debtors", "Current Assets"),
    Group("Duties & Taxes", "Current Liabilities"),
    Group("Purchase Accounts", "Primary"),
    Group("Sales Accounts", "Primary"),
)
LEDGERS = (
    *(Ledger(name, "Local Suppliers", None, GSTINS[name]) for name in (KPS, HPT, DOM, TSS, MCP)),
    Ledger(NLS, "Sundry Creditors", None, GSTINS[NLS]),
    Ledger(CUSTOMER, "Sundry Debtors", None, GSTINS[CUSTOMER]),
    Ledger("Input CGST", "Duties & Taxes", None, None, "CGST"),
    Ledger("Input SGST", "Duties & Taxes", None, None, "SGST/UTGST"),
    Ledger("Input IGST", "Duties & Taxes", None, None, "IGST"),
    Ledger("Output CGST", "Duties & Taxes", None, None, "CGST"),
    Ledger("Output SGST", "Duties & Taxes", None, None, "SGST/UTGST"),
    Ledger("Purchases", "Purchase Accounts", None, None),
    Ledger("Sales", "Sales Accounts", None, None),
    Ledger(HARDWARE, "Local Suppliers", None, None),  # a creditor without a GSTIN
    Ledger(BANK, "Bank Accounts", None, None),
    Ledger(TDS, "Duties & Taxes", None, None),  # no GST duty head
)


def d(text: str) -> dt.date:
    return dt.date.fromisoformat(text)


def purchase(
    guid: str,
    date: str,
    party: str,
    reference: str,
    taxable: str,
    *,
    cgst: str = "0",
    sgst: str = "0",
    igst: str = "0",
    reference_date: str | None = None,
    credit_note: bool = False,
    party_gstin: str | None = None,
    inventory: tuple[InventoryLine, ...] = (),
    vtype: str | None = None,
    tds: str = "0",
) -> Voucher:
    """A purchase invoice (party credited) or a supplier credit note (party debited).

    With ``tds``, TDS payable is credited and the party is credited that much less.
    """
    amounts = {"Purchases": Decimal(taxable), "Input CGST": Decimal(cgst)}
    amounts |= {"Input SGST": Decimal(sgst), "Input IGST": Decimal(igst)}
    gross = sum(amounts.values(), Decimal(0))
    lines = [Entry(name, amt, is_debit=not credit_note) for name, amt in amounts.items() if amt]
    withheld = [Entry(TDS, Decimal(tds), is_debit=False)] if Decimal(tds) else []
    entries = (Entry(party, gross - Decimal(tds), is_debit=credit_note), *lines, *withheld)
    return Voucher(
        guid=guid,
        date=d(date),
        vtype=vtype or ("Debit Note" if credit_note else "Purchase"),
        number=guid.upper(),
        narration="",
        entries=entries,
        reference=reference,
        reference_date=d(reference_date or date),
        party_ledger=party,
        party_gstin=party_gstin,
        inventory=inventory,
    )


def sale(
    guid: str, date: str, reference: str, amount: str, inventory: tuple[InventoryLine, ...] = ()
) -> Voucher:
    """A sales invoice: the customer is debited. It must never be read as a supplier credit note."""
    gross = Decimal(amount)
    tax = (gross * Decimal("0.025")).quantize(Decimal("0.01"))
    return Voucher(
        guid=guid,
        date=d(date),
        vtype="Sales",
        number=guid.upper(),
        narration="",
        entries=(
            Entry(CUSTOMER, gross + 2 * tax, is_debit=True),
            Entry("Sales", gross, is_debit=False),
            Entry("Output CGST", tax, is_debit=False),
            Entry("Output SGST", tax, is_debit=False),
        ),
        reference=reference,
        party_ledger=CUSTOMER,
        party_gstin=GSTINS[CUSTOMER],
        inventory=inventory,
    )


def payment(guid: str, date: str, party: str, reference: str, amount: str) -> Voucher:
    """A payment to a supplier that carries the bill reference: party debited, bank credited."""
    return Voucher(
        guid=guid,
        date=d(date),
        vtype="Payment",
        number=guid.upper(),
        narration="",
        entries=(Entry(party, Decimal(amount), is_debit=True), Entry(BANK, Decimal(amount), is_debit=False)),
        reference=reference,
        party_ledger=party,
    )


def tds_journal(guid: str, date: str, party: str, reference: str, amount: str) -> Voucher:
    """A journal that books TDS against a bill: party debited, TDS payable credited."""
    return Voucher(
        guid=guid,
        date=d(date),
        vtype="Journal",
        number=guid.upper(),
        narration="",
        entries=(Entry(party, Decimal(amount), is_debit=True), Entry(TDS, Decimal(amount), is_debit=False)),
        reference=reference,
        party_ledger=party,
    )


async def run_tool(name: str, ctx: ToolContext, **args: object) -> Any:
    """Run a tool the way the server does: through ``TOOLS`` and its argument model."""
    (tool,) = [t for t in TOOLS if t.doc.name == name]
    return await tool.run(ctx, tool.args_model.model_validate(args))


def gstr2b_document(name: str = "recon_2b.json") -> Document:
    return Document(kind="gstr2b", name=name, text=(DATA / name).read_text(encoding="utf-8"))


def twelve_case_vouchers() -> tuple[Voucher, ...]:
    """The books side of the 12-document case. See ``tests/gst/test_reconcile.py`` for the sort."""
    return (
        purchase("p01", "2025-10-03", KPS, "KPS/101", "10000", cgst="250", sgst="250"),
        purchase("p02", "2025-10-17", KPS, "KPS/118", "24000", cgst="600", sgst="600"),
        purchase("p03", "2025-10-06", HPT, " hpt-2025-341 ", "15000", cgst="900", sgst="900"),
        purchase("p04", "2025-10-21", HPT, "HPT-2025-362", "8500", cgst="510", sgst="510"),
        purchase("p05", "2025-10-28", HPT, "HPT-CN-07", "1500", cgst="90", sgst="90", credit_note=True),
        purchase(
            "p06", "2025-10-09", DOM, "DOM/0457", "3200", cgst="192", sgst="192", reference_date="2025-10-08"
        ),
        purchase("p07", "2025-10-24", DOM, "DOM/0491", "4750", cgst="118.75", sgst="118.75"),
        purchase("p09", "2025-10-27", TSS, "TSS/25-26/230", "18600", cgst="1116", sgst="1116"),
        purchase("p10", "2025-10-15", NLS, "NLS/OCT/0093", "36000", igst="4320"),
        purchase("p11", "2025-10-20", MCP, "MCP-1182", "6400", cgst="160", sgst="160"),
        purchase("p12", "2025-10-30", MCP, "MCP-CN-3", "200", cgst="5", sgst="5", credit_note=True),
        # Not reconciled: a sale, a payment and a TDS journal carrying a bill reference, a purchase
        # on a customer's ledger, a November purchase, and (listed apart) two creditor purchases
        # without a reference or a GSTIN.
        sale("s01", "2025-10-05", "INV-77", "1000"),
        payment("y01", "2025-10-20", KPS, "KPS/101", "10500"),
        tds_journal("j01", "2025-10-21", HPT, "HPT-2025-341", "150"),
        purchase("x01", "2025-10-22", CUSTOMER, "BRH/9", "100", cgst="2.50", sgst="2.50"),
        purchase("p14", "2025-11-02", KPS, "KPS/140", "700", cgst="17.50", sgst="17.50"),
        purchase("p13", "2025-10-07", KPS, "", "500", cgst="12.50", sgst="12.50"),
        purchase("p15", "2025-10-08", HARDWARE, "LHS/55", "300", cgst="7.50", sgst="7.50"),
    )


def books(vouchers: tuple[Voucher, ...], documents: tuple[Document, ...] = ()) -> Books:
    return Books(
        company="Acme Traders", groups=GROUPS, ledgers=LEDGERS, vouchers=vouchers, documents=documents
    )
