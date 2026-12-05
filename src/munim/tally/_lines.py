"""A voucher's ledger lines and stock lines. Errors are ValueError; parse.py names the voucher."""

from __future__ import annotations

from decimal import Decimal

from lxml import etree

from munim.books import Entry, InventoryLine
from munim.tally._numbers import _amount, _quantity, _rate
from munim.tally._tree import Kids, _get, _kids

# The duty heads whose GSTRATE is the integrated rate. No source shows the text Tally writes: the
# first is the books.py spelling, the second Tally Help's Tax type name (docs/formats/tally.md, 4).
_INTEGRATED_HEADS = frozenset({"igst", "integrated tax"})


def _entry(el: etree._Element, n: int) -> Entry | None:
    """Ledger line ``n`` (from 1). A line with neither a ledger nor a non-zero amount is skipped;
    a non-zero amount with no ledger raises ValueError, since dropping it unbalances the voucher."""
    kids = _kids(el)
    ledger = _get(kids, "LEDGERNAME")
    amount = _amount(_get(kids, "AMOUNT"))
    if amount is None or amount == 0:
        return None
    if not ledger:
        raise ValueError(f"ledger line {n} has an amount but no ledger name")
    # Tally: a debit has a negative AMOUNT (and ISDEEMEDPOSITIVE Yes).
    return Entry(ledger, abs(amount), amount < 0)


def _inventory_kids(v: Kids) -> list[Kids]:
    lists = v.get("ALLINVENTORYENTRIES.LIST") or v.get("INVENTORYENTRIES.LIST") or []
    return [_kids(inv) for inv in lists]


def _entries(v: Kids, inventory: list[Kids]) -> tuple[Entry, ...]:
    # ALLLEDGERENTRIES.LIST is the full list when present; LEDGERENTRIES.LIST is used by
    # invoice-mode vouchers. Reading both would double count, so take one.
    ledger_lists = v.get("ALLLEDGERENTRIES.LIST") or v.get("LEDGERENTRIES.LIST") or []
    allocations = [a for inv in inventory for a in inv.get("ACCOUNTINGALLOCATIONS.LIST", [])]
    out = [_entry(el, n) for n, el in enumerate((*ledger_lists, *allocations), start=1)]
    return tuple(e for e in out if e is not None)


def _gst_rate(inv: Kids) -> Decimal | None:
    """GSTRATE of the integrated duty-head rows, or None. Every such row is read; an empty one is
    passed over. Raises ValueError on a malformed or negative rate, or when two rows disagree."""
    rates: list[Decimal] = []
    for row in inv.get("RATEDETAILS.LIST", []):
        kids = _kids(row)
        text = _get(kids, "GSTRATE")
        if text and _get(kids, "GSTRATEDUTYHEAD").casefold() in _INTEGRATED_HEADS:
            rates.append(_rate(text))
    if len(set(rates)) > 1:
        raise ValueError(f"GST rates {', '.join(str(r) for r in rates)} on one line disagree")
    return rates[0] if rates else None


def _inventory_line(inv: Kids, n: int) -> InventoryLine | None:
    """Stock line ``n`` (from 1). A line with neither item nor amount is skipped. A named line with
    no amount, or a non-zero amount with no item, raises ValueError. The amount is always positive
    (books.py): the side is on the ledger lines, so a renamed voucher type changes nothing here."""
    item = _get(inv, "STOCKITEMNAME")
    amount = _amount(_get(inv, "AMOUNT"))
    if not item:
        if amount is None or amount == 0:
            return None
        raise ValueError(f"stock line {n} has an amount but no item name")
    if amount is None:
        raise ValueError(f"stock line {n} has no amount")
    quantity, unit = _quantity(_get(inv, "BILLEDQTY") or _get(inv, "ACTUALQTY"))
    return InventoryLine(
        item=item,
        amount=abs(amount),
        hsn=_get(inv, "GSTHSNNAME") or None,
        gst_rate=_gst_rate(inv),
        quantity=quantity,
        unit=unit,
    )


def _inventory(inventory: list[Kids]) -> tuple[InventoryLine, ...]:
    out = [_inventory_line(inv, n) for n, inv in enumerate(inventory, start=1)]
    return tuple(line for line in out if line is not None)
