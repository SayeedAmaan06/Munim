"""The ACME books read straight from the Tally XML with the standard library.

The answer key must not share a parser with the tools it grades, so this reads
``fixtures/acme/{groups,ledgers,vouchers}.xml`` with ``xml.etree.ElementTree`` and nothing from
``munim.tally``, ``munim.sources``, ``munim.tools`` or ``munim.gst``. It fills the plain data
classes of ``munim.books`` (the contract types, which hold no parsing logic). Sign rule, as
Tally writes it: a negative ``AMOUNT`` is a debit, a positive one a credit; an invoice's stock
line carries its purchase-ledger amount in ``ACCOUNTINGALLOCATIONS.LIST``.
"""

from __future__ import annotations

import datetime as dt
import xml.etree.ElementTree as ET
from decimal import Decimal
from pathlib import Path

from munim.books import Books, Entry, Group, InventoryLine, Ledger, Voucher

CONTROL_CHAR = b"&#4;"  # Tally's root marker, which XML 1.0 does not allow


def _root(path: Path) -> ET.Element:
    return ET.fromstring(path.read_bytes().replace(CONTROL_CHAR, b""))  # noqa: S314 - see the import


def _text(node: ET.Element, tag: str) -> str:
    found = node.find(tag)
    return (found.text or "").strip() if found is not None else ""


def _date(text: str) -> dt.date:
    return dt.datetime.strptime(text, "%Y%m%d").date()


def groups(folder: Path) -> tuple[Group, ...]:
    return tuple(
        Group(g.get("NAME", "").strip(), _text(g, "PARENT"))
        for g in _root(folder / "groups.xml").iter("GROUP")
    )


def _ledger(node: ET.Element) -> Ledger:
    gstin = _text(node, "PARTYGSTIN") or _text(node, "LEDGSTREGDETAILS.LIST/GSTIN")
    return Ledger(
        name=node.get("NAME", "").strip(),
        parent=_text(node, "PARENT"),
        pan=_text(node, "INCOMETAXNUMBER") or None,
        gstin=gstin or None,
        gst_duty_head=_text(node, "GSTDUTYHEAD") or None,
    )


def ledgers(folder: Path) -> tuple[Ledger, ...]:
    return tuple(_ledger(n) for n in _root(folder / "ledgers.xml").iter("LEDGER"))


def _entry(node: ET.Element) -> Entry:
    amount = Decimal(_text(node, "AMOUNT"))
    return Entry(ledger=_text(node, "LEDGERNAME"), amount=abs(amount), is_debit=amount < 0)


def _stock(node: ET.Element) -> InventoryLine:
    rates = {_text(r, "GSTRATEDUTYHEAD"): _text(r, "GSTRATE") for r in node.iter("RATEDETAILS.LIST")}
    quantity = _text(node, "BILLEDQTY").split()
    return InventoryLine(
        item=_text(node, "STOCKITEMNAME"),
        amount=abs(Decimal(_text(node, "AMOUNT"))),
        hsn=_text(node, "GSTHSNNAME") or None,
        gst_rate=Decimal(rates["IGST"]) if rates.get("IGST") else None,
        quantity=Decimal(quantity[0]) if quantity else None,
        unit=quantity[1] if len(quantity) > 1 else None,
    )


def _voucher(node: ET.Element) -> Voucher:
    entries = [
        _entry(e) for tag in ("ALLLEDGERENTRIES.LIST", "LEDGERENTRIES.LIST") for e in node.findall(tag)
    ]
    stock = node.findall("ALLINVENTORYENTRIES.LIST")
    entries += [_entry(a) for s in stock for a in s.findall("ACCOUNTINGALLOCATIONS.LIST")]
    reference_date = _text(node, "REFERENCEDATE")
    return Voucher(
        guid=_text(node, "GUID"),
        date=_date(_text(node, "DATE")),
        vtype=_text(node, "VOUCHERTYPENAME"),
        number=_text(node, "VOUCHERNUMBER"),
        narration=_text(node, "NARRATION"),
        entries=tuple(entries),
        reference=_text(node, "REFERENCE"),
        reference_date=_date(reference_date) if reference_date else None,
        party_ledger=_text(node, "PARTYLEDGERNAME"),
        party_gstin=_text(node, "PARTYGSTIN") or None,
        place_of_supply=_text(node, "PLACEOFSUPPLY"),
        inventory=tuple(_stock(s) for s in stock),
    )


def vouchers(folder: Path) -> tuple[Voucher, ...]:
    return tuple(_voucher(v) for v in _root(folder / "vouchers.xml").iter("VOUCHER"))


def read(folder: Path, company: str) -> Books:
    return Books(company=company, groups=groups(folder), ledgers=ledgers(folder), vouchers=vouchers(folder))
