"""voucher_get: show me this voucher in full."""

from __future__ import annotations

import datetime as dt
from decimal import Decimal
from pathlib import Path

import pytest
from pydantic import ValidationError

from munim.books import Books, Entry, InventoryLine, Voucher
from munim.errors import NOT_FOUND, MunimError
from tests.support import acme_books, context_for
from tests.tools.test_books_support import (
    BIG_LEDGER,
    EXPENSE,
    GROUPS,
    INJECTION,
    call,
    injection_books,
    ledgers,
    strings_with,
)


async def test_voucher_get_returns_every_entry(tmp_path: Path) -> None:
    ctx = context_for(acme_books(), tmp_path)
    statement = await call("ledger_statement", ctx, ledger="XYZ & Co")
    guid = statement.rows[0].evidence.voucher_guid
    result = await call("voucher_get", ctx, guid=guid)
    assert result.guid == guid
    assert result.voucher_type == "Purchase"
    assert result.date == dt.date(2025, 6, 1)
    assert result.narration == "Professional Fees bill"
    lines = [(e.ledger, e.side, e.amount.amount) for e in result.entries]
    assert lines == [
        ("Professional Fees", "debit", "60000.00"),
        ("XYZ & Co", "credit", "58800.00"),
        ("TDS on Professional 194J", "credit", "1200.00"),
    ]
    assert all(e.evidence.voucher_guid == guid and e.evidence.ledger == e.ledger for e in result.entries)
    assert result.debit.amount == result.credit.amount == "60000.00"


async def test_voucher_get_returns_reference_party_and_inventory(tmp_path: Path) -> None:
    voucher = Voucher(
        guid="g-1",
        date=dt.date(2025, 10, 4),
        vtype="Purchase",
        number="P-1",
        narration="goods",
        entries=(Entry(EXPENSE, Decimal("1180.00"), True), Entry(BIG_LEDGER, Decimal("1180.00"), False)),
        reference="INV/77",
        reference_date=dt.date(2025, 10, 2),
        party_ledger=BIG_LEDGER,
        party_gstin="29AAACB1234F1Z5",
        place_of_supply="Karnataka",
        inventory=(
            InventoryLine("Steel rod", Decimal("1000.00"), "7214", Decimal("18"), Decimal("2.5"), "kg"),
            InventoryLine("Washer", Decimal("0.50")),
        ),
    )
    books = Books(company="C", groups=GROUPS, ledgers=ledgers(), vouchers=(voucher,))
    result = await call("voucher_get", context_for(books, tmp_path), guid="g-1")
    assert result.reference == "INV/77"
    assert result.reference_date == dt.date(2025, 10, 2)
    assert result.party == BIG_LEDGER
    assert result.party_gstin == "29AAACB1234F1Z5"
    assert result.place_of_supply == "Karnataka"
    rod, washer = result.inventory
    assert (rod.item, rod.hsn, rod.gst_rate, rod.quantity, rod.unit) == (
        "Steel rod",
        "7214",
        "18",
        "2.5",
        "kg",
    )
    assert rod.amount.amount == "1000.00"
    assert (washer.hsn, washer.gst_rate, washer.quantity, washer.unit) == (None, None, None, None)


async def test_voucher_decimals_never_use_exponent_form(tmp_path: Path) -> None:
    line = InventoryLine("Bolt", Decimal("10.00"), None, Decimal("1E+1"), Decimal("2E+2"), "nos")
    v = Voucher("g-1", dt.date(2025, 5, 1), "Purchase", "P-1", "", (), inventory=(line,))
    books = Books(company="C", groups=GROUPS, ledgers=ledgers(), vouchers=(v,))
    result = await call("voucher_get", context_for(books, tmp_path), guid="g-1")
    assert (result.inventory[0].gst_rate, result.inventory[0].quantity) == ("10", "200")


async def test_voucher_entries_are_capped_and_counted(tmp_path: Path) -> None:
    lines = tuple(Entry(EXPENSE, Decimal("1.00"), True) for _ in range(250))
    stock = tuple(InventoryLine(f"Item {i}", Decimal("1.00")) for i in range(250))
    v = Voucher("g-1", dt.date(2025, 5, 1), "Journal", "J-1", "", lines, inventory=stock)
    books = Books(company="C", groups=GROUPS, ledgers=ledgers(), vouchers=(v,))
    result = await call("voucher_get", context_for(books, tmp_path), guid="g-1")
    assert (len(result.entries), result.entries_total) == (200, 250)
    assert (len(result.inventory), result.inventory_total) == (200, 250)
    assert result.debit.amount == "250.00"  # totals cover every entry


async def test_voucher_get_empty_guid_is_refused(tmp_path: Path) -> None:
    ctx = context_for(acme_books(), tmp_path)
    with pytest.raises(ValidationError) as err:
        await call("voucher_get", ctx, guid="")
    assert err.value.errors()[0]["loc"] == ("guid",)


async def test_voucher_get_unknown_guid_is_not_found(tmp_path: Path) -> None:
    ctx = context_for(acme_books(), tmp_path)
    with pytest.raises(MunimError) as err:
        await call("voucher_get", ctx, guid="no-such-guid")
    assert err.value.code == NOT_FOUND
    assert "ledger_statement" in err.value.fix


async def test_voucher_narration_stays_inside_its_book_text_field(tmp_path: Path) -> None:
    ctx = context_for(injection_books(), tmp_path)
    result = await call("voucher_get", ctx, guid="big-00001")
    assert result.narration == INJECTION
    assert strings_with(result, INJECTION) == [".narration"]
