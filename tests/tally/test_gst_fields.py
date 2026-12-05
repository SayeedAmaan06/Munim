"""The invoice fields: reference, party, place of supply, inventory lines and duty heads."""

from datetime import date
from decimal import Decimal

import pytest

from munim.books import Entry, InventoryLine
from munim.tally.parse import (
    TallyError,
    clean_xml,
    parse_groups,
    parse_ledgers,
    parse_vouchers,
    parse_vouchers_counted,
)
from tests.conftest import fixture


def _gst() -> bytes:
    return fixture("vouchers_gst.xml")


def test_invoice_mode_voucher_fields_are_read() -> None:
    v = parse_vouchers(_gst())[0]
    assert v.reference == "HPT-2025-341"
    assert v.reference_date == date(2025, 10, 4)
    assert v.party_ledger == "Hebbal Paper Traders"
    assert v.party_gstin == "29ZZHPT0003C1Z2"
    assert v.place_of_supply == "Karnataka"


def test_invoice_mode_inventory_lines_are_read() -> None:
    v = parse_vouchers(_gst())[0]
    assert v.inventory == (
        InventoryLine(
            item="Kraft Paper Rolls",
            amount=Decimal("12000.00"),
            hsn="4804",
            gst_rate=Decimal("12"),
            quantity=Decimal("10"),
            unit="Nos",
        ),
        InventoryLine(
            item="Gum Tape",
            amount=Decimal("3000.00"),
            hsn="3919",
            gst_rate=Decimal("12"),
            quantity=Decimal("2.5"),
            unit="Kgs",
        ),
    )


def test_invoice_mode_entries_are_unchanged_by_the_new_fields() -> None:
    v = parse_vouchers(_gst())[0]
    assert Entry("Purchase - Local GST", Decimal("12000.00"), True) in v.entries
    assert Entry("Hebbal Paper Traders", Decimal("16800.00"), False) in v.entries
    assert len(v.entries) == 5


def test_accounting_mode_voucher_fields_are_read() -> None:
    v = parse_vouchers(_gst())[1]
    assert v.reference == "NLS/OCT/0093"
    assert v.reference_date == date(2025, 10, 15)
    assert v.party_ledger == "Northline Logistics Supplies"
    assert v.party_gstin == "06ZZNLS0006F1Z4"
    assert v.place_of_supply == "Karnataka"
    assert v.inventory == ()  # an accounting-mode voucher has no stock lines
    assert Entry("Input IGST", Decimal("4320.00"), True) in v.entries


def test_voucher_without_the_tags_keeps_the_defaults() -> None:
    v = parse_vouchers(_gst())[2]
    assert (v.reference, v.reference_date, v.party_ledger) == ("", None, "")
    assert (v.party_gstin, v.place_of_supply) == (None, "")
    assert v.inventory == (InventoryLine(item="Floor Cleaner", amount=Decimal("6400.00")),)


def test_old_fixtures_keep_the_defaults() -> None:
    v = parse_vouchers(fixture("vouchers.xml"))[0]
    assert (v.reference, v.reference_date, v.party_ledger, v.party_gstin) == ("", None, "", None)
    assert v.inventory == ()
    line = parse_vouchers(fixture("vouchers_invoice_mode.xml"))[1].inventory
    assert line == (InventoryLine(item="Cement", amount=Decimal("10000.00")),)


def test_malformed_reference_date_raises_naming_the_voucher() -> None:
    raw = _gst().replace(b"<REFERENCEDATE>20251004", b"<REFERENCEDATE>2025-10-04")
    with pytest.raises(TallyError, match=r"guid-0020.*PUR-20"):
        parse_vouchers(raw)


def test_impossible_reference_date_raises() -> None:
    raw = _gst().replace(b"<REFERENCEDATE>20251015", b"<REFERENCEDATE>20251315")
    with pytest.raises(TallyError, match="guid-0021"):
        parse_vouchers(raw)


def test_empty_reference_date_is_none() -> None:
    raw = _gst().replace(b"<REFERENCEDATE>20251004</REFERENCEDATE>", b"<REFERENCEDATE> </REFERENCEDATE>")
    assert parse_vouchers(raw)[0].reference_date is None


def test_malformed_inventory_amount_raises_naming_the_voucher() -> None:
    raw = _gst().replace(b"<AMOUNT>-12,000.00</AMOUNT>", b"<AMOUNT>-12,OOO.00</AMOUNT>")
    with pytest.raises(TallyError, match="guid-0020"):
        parse_vouchers(raw)


def test_unreadable_quantity_leaves_quantity_and_unit_none() -> None:
    raw = _gst().replace(b"<BILLEDQTY> 10 Nos", b"<BILLEDQTY> ten Nos")
    line = parse_vouchers(raw)[0].inventory[0]
    assert (line.item, line.amount, line.quantity, line.unit) == (
        "Kraft Paper Rolls",
        Decimal("12000.00"),
        None,
        None,
    )


@pytest.mark.parametrize(
    "text", [" 1e999999 Nos", " 1E3 Nos", " Infinity Nos", " NaN Nos", " 2000000000000 Nos"]
)
def test_exponent_non_finite_or_huge_quantity_raises_naming_the_voucher(text: str) -> None:
    raw = _gst().replace(b"<BILLEDQTY> 10 Nos", f"<BILLEDQTY>{text}".encode())
    with pytest.raises(TallyError, match=r"guid-0020.*quantity"):
        parse_vouchers(raw)


@pytest.mark.parametrize("text", ["-1e400", "1E3", "-Infinity", "NaN", "-1000000000000000.00"])
def test_exponent_non_finite_or_huge_amount_raises_naming_the_voucher(text: str) -> None:
    raw = _gst().replace(b"<AMOUNT>-12,000.00</AMOUNT>", f"<AMOUNT>{text}</AMOUNT>".encode())
    with pytest.raises(TallyError, match=r"guid-0020.*amount"):
        parse_vouchers(raw)


def test_huge_ledger_amount_raises_naming_the_voucher() -> None:
    raw = fixture("vouchers.xml").replace(b"<AMOUNT>-40000.00</AMOUNT>", b"<AMOUNT>-4e4</AMOUNT>")
    with pytest.raises(TallyError, match="guid-0001"):
        parse_vouchers(raw)


def test_amounts_are_quantised_to_paise() -> None:
    raw = _gst().replace(b"<AMOUNT>-12,000.00</AMOUNT>", b"<AMOUNT>-12000.005</AMOUNT>")
    raw = raw.replace(b"<AMOUNT>16800.00</AMOUNT>", b"<AMOUNT>16800.4</AMOUNT>")
    v = parse_vouchers(raw)[0]
    assert str(v.inventory[0].amount) == "12000.01"
    assert any(str(e.amount) == "16800.40" for e in v.entries)


def test_named_stock_line_with_empty_amount_raises_naming_the_voucher() -> None:
    raw = _gst().replace(b"<AMOUNT>-12,000.00</AMOUNT>", b"<AMOUNT></AMOUNT>")
    with pytest.raises(TallyError, match=r"guid-0020.*stock line 1 has no amount"):
        parse_vouchers(raw)


def test_named_stock_line_with_zero_amount_is_kept() -> None:
    raw = _gst().replace(b"<AMOUNT>-12,000.00</AMOUNT>", b"<AMOUNT>0.00</AMOUNT>")
    assert parse_vouchers(raw)[0].inventory[0].amount == Decimal("0.00")


def test_stock_line_amount_is_positive_whatever_the_voucher_type_is_called() -> None:
    raw = _gst().replace(
        b"<VOUCHERTYPENAME>Purchase</VOUCHERTYPENAME>", b"<VOUCHERTYPENAME>Supplier Bill</VOUCHERTYPENAME>"
    )
    raw = raw.replace(b"<AMOUNT>-12,000.00</AMOUNT>", b"<AMOUNT>12,000.00</AMOUNT>")  # an outward line
    v = parse_vouchers(raw)[0]
    assert v.vtype == "Supplier Bill"
    assert [line.amount for line in v.inventory] == [Decimal("12000.00"), Decimal("3000.00")]


def _rates(rows: bytes) -> bytes:
    start = _gst().index(b"<RATEDETAILS.LIST>")
    end = _gst().index(b"<ISDEEMEDPOSITIVE>", start)
    return _gst()[:start] + rows + _gst()[end:]


def _row(head: str, rate: str) -> bytes:
    return f"<RATEDETAILS.LIST><GSTRATEDUTYHEAD>{head}</GSTRATEDUTYHEAD><GSTRATE>{rate}</GSTRATE></RATEDETAILS.LIST>".encode()


def test_empty_first_integrated_row_does_not_hide_a_later_one() -> None:
    raw = _rates(_row("IGST", "") + _row("Integrated Tax", "18"))
    assert parse_vouchers(raw)[0].inventory[0].gst_rate == Decimal("18")


def test_repeated_integrated_rows_that_agree_are_read() -> None:
    raw = _rates(_row("IGST", "18") + _row("igst", " 18.00"))
    assert parse_vouchers(raw)[0].inventory[0].gst_rate == Decimal("18")


def test_integrated_rows_that_disagree_raise_naming_the_voucher() -> None:
    raw = _rates(_row("IGST", "18") + _row("Integrated Tax", "12"))
    with pytest.raises(TallyError, match=r"guid-0020.*rate"):
        parse_vouchers(raw)


@pytest.mark.parametrize("rate", ["-18", "1e2", "101"])
def test_negative_exponent_or_huge_rate_raises(rate: str) -> None:
    with pytest.raises(TallyError, match=r"guid-0020.*rate"):
        parse_vouchers(_rates(_row("IGST", rate)))


def test_malformed_gst_rate_raises_naming_the_voucher() -> None:
    raw = _gst().replace(b"<GSTRATE> 12</GSTRATE>", b"<GSTRATE>twelve</GSTRATE>")
    with pytest.raises(TallyError, match=r"guid-0020.*rate"):
        parse_vouchers(raw)


@pytest.mark.parametrize(
    ("text", "quantity", "unit"),
    [
        (" 10 Nos", Decimal("10"), "Nos"),
        ("10 Nos", Decimal("10"), "Nos"),
        (" 2.5 Kgs", Decimal("2.5"), "Kgs"),
        (" -4 Nos", Decimal("4"), "Nos"),  # direction comes from ISDEEMEDPOSITIVE, not the sign
        (" 7", Decimal("7"), None),
        ("", None, None),
        (" 1,200 Nos", Decimal("1200"), "Nos"),
        (" 1,00,000.5 Kgs", Decimal("100000.5"), "Kgs"),
        (" 10 Nos = 2 Box", Decimal("10"), "Nos"),
        (" 4 Nos=1 Box", Decimal("4"), "Nos"),
        ("Nos", None, None),
    ],
)
def test_quantity_splits_into_number_and_unit(text: str, quantity: Decimal | None, unit: str | None) -> None:
    raw = _gst().replace(b"<BILLEDQTY> 10 Nos</BILLEDQTY>", f"<BILLEDQTY>{text}</BILLEDQTY>".encode())
    raw = raw.replace(b"<ACTUALQTY> 12 Nos</ACTUALQTY>", b"")
    line = parse_vouchers(raw)[0].inventory[0]
    assert (line.quantity, line.unit) == (quantity, unit)


def test_billed_quantity_wins_over_actual() -> None:
    assert parse_vouchers(_gst())[0].inventory[0].quantity == Decimal("10")  # actual is 12


def test_rate_without_an_integrated_row_is_none() -> None:
    raw = _gst().replace(
        b"<GSTRATEDUTYHEAD>IGST</GSTRATEDUTYHEAD>", b"<GSTRATEDUTYHEAD>Cess</GSTRATEDUTYHEAD>"
    )
    assert parse_vouchers(raw)[0].inventory[0].gst_rate is None


def test_inventory_entries_list_is_read_when_all_is_absent() -> None:
    raw = _gst().replace(b"ALLINVENTORYENTRIES.LIST", b"INVENTORYENTRIES.LIST")
    assert len(parse_vouchers(raw)[0].inventory) == 2


def test_stock_line_without_item_or_amount_is_skipped() -> None:
    raw = _gst().replace(b"<STOCKITEMNAME>Gum Tape</STOCKITEMNAME>", b"")
    raw = raw.replace(b"<AMOUNT>-3000.00</AMOUNT>", b"", 1)  # the stock line's own amount
    assert [line.item for line in parse_vouchers(raw)[0].inventory] == ["Kraft Paper Rolls"]


def test_cancelled_voucher_with_bad_reference_date_is_still_skipped() -> None:
    raw = _gst().replace(b"<REFERENCEDATE>20251004", b"<ISCANCELLED>Yes</ISCANCELLED><REFERENCEDATE>x")
    assert [v.guid for v in parse_vouchers(raw)] == ["guid-0021", "guid-0022"]


def test_ledger_duty_head_is_read() -> None:
    by_name = {ledger.name: ledger for ledger in parse_ledgers(fixture("ledgers_gst.xml"))}
    assert by_name["Input IGST"].gst_duty_head == "IGST"
    assert by_name["Input SGST"].gst_duty_head == "SGST/UTGST"
    assert by_name["TDS on Contractors 194C"].gst_duty_head is None
    assert by_name["Hebbal Paper Traders"].gstin == "29ZZHPT0003C1Z2"


def test_old_ledgers_have_no_duty_head() -> None:
    assert all(ledger.gst_duty_head is None for ledger in parse_ledgers(fixture("ledgers.xml")))


# Python review, fix round 1: decoding, references, declarations and amount edge cases.


def test_amount_with_huge_exponent_raises_tally_error_not_overflow() -> None:
    raw = fixture("vouchers.xml").replace(b"<AMOUNT>-40000.00</AMOUNT>", b"<AMOUNT>1E999999999</AMOUNT>")
    with pytest.raises(TallyError, match="guid-0001"):
        parse_vouchers(raw)


@pytest.mark.parametrize("text", ["1_000", "١٠٠٠", "9" * 40])
def test_amount_must_be_plain_ascii_digits_of_bounded_length(text: str) -> None:
    raw = fixture("vouchers.xml").replace(b"<AMOUNT>-40000.00</AMOUNT>", f"<AMOUNT>{text}</AMOUNT>".encode())
    with pytest.raises(TallyError, match="guid-0001"):
        parse_vouchers(raw)


@pytest.mark.parametrize("text", ["₹-40,000.00", "Rs. -40000", "USD -40000.00"])
def test_sign_after_a_currency_prefix_is_kept(text: str) -> None:
    raw = fixture("vouchers.xml").replace(b"<AMOUNT>-40000.00</AMOUNT>", f"<AMOUNT>{text}</AMOUNT>".encode())
    assert Entry("Labour Charges", Decimal("40000.00"), True) in parse_vouchers(raw)[0].entries


def test_over_long_character_reference_is_dropped_not_a_raw_error() -> None:
    assert clean_xml(b"<a>x&#" + b"1" * 5000 + b";y</a>") == b"<a>xy</a>"
    assert clean_xml(b"<a>x&#x" + b"4" * 20 + b";y&#x41;</a>") == b"<a>xy&#x41;</a>"


@pytest.mark.parametrize(
    "raw",
    [
        b"\xef\xbb\xbf<a>caf\xe9</a>",  # UTF-8 BOM, then a byte that is not UTF-8
        b"\xff\xfe<\x00a\x00>\x00\x00\xd8>\x00",  # UTF-16 BOM, then a lone surrogate
        b"<a>caf\xe9</a>",  # neither UTF-8 nor UTF-16
    ],
)
def test_undecodable_bytes_raise_instead_of_being_replaced(raw: bytes) -> None:
    with pytest.raises(TallyError, match="UTF-8 or UTF-16"):
        clean_xml(raw)


BOMB = (
    b'<!DOCTYPE l [<!ENTITY a "aaaaaaaaaa"><!ENTITY b "&a;&a;&a;&a;&a;&a;&a;&a;&a;&a;">'
    b'<!ENTITY c "&b;&b;&b;&b;&b;&b;&b;&b;&b;&b;">]>'
    b'<ENVELOPE><GROUP NAME="&c;"><PARENT>Primary</PARENT></GROUP></ENVELOPE>'
)


@pytest.mark.parametrize(
    "raw",
    [BOMB, b"<!DOCTYPE ENVELOPE><ENVELOPE/>", b'<ENVELOPE><!ENTITY a "b"></ENVELOPE>'],
)
def test_doctype_or_entity_declaration_is_refused(raw: bytes) -> None:
    with pytest.raises(TallyError, match="DOCTYPE or ENTITY"):
        parse_groups(raw)


# Final fix round: lines with an amount but no name, and counted skips.


def test_ledger_line_with_amount_but_no_name_raises_naming_the_voucher() -> None:
    raw = fixture("vouchers.xml").replace(
        b"<LEDGERNAME>ABC Contractors</LEDGERNAME>", b"<LEDGERNAME></LEDGERNAME>", 1
    )
    with pytest.raises(TallyError, match=r"guid-0001.*ledger line 2 has an amount but no ledger"):
        parse_vouchers(raw)


def test_allocation_with_amount_but_no_name_raises_naming_the_voucher() -> None:
    raw = _gst().replace(b"<LEDGERNAME>Purchase - Local GST</LEDGERNAME>", b"", 1)
    with pytest.raises(TallyError, match=r"guid-0020.*no ledger"):
        parse_vouchers(raw)


def test_stock_line_with_amount_but_no_item_raises_naming_the_voucher() -> None:
    raw = _gst().replace(b"<STOCKITEMNAME>Gum Tape</STOCKITEMNAME>", b"")
    with pytest.raises(TallyError, match=r"guid-0020.*stock line 2 has an amount but no item"):
        parse_vouchers(raw)


def test_line_with_neither_name_nor_amount_is_skipped() -> None:
    raw = fixture("vouchers.xml").replace(
        b"<ALLLEDGERENTRIES.LIST>\n    <LEDGERNAME>Labour Charges</LEDGERNAME>",
        b"<ALLLEDGERENTRIES.LIST><LEDGERNAME></LEDGERNAME><AMOUNT></AMOUNT></ALLLEDGERENTRIES.LIST>"
        b"<ALLLEDGERENTRIES.LIST><AMOUNT>0.00</AMOUNT></ALLLEDGERENTRIES.LIST>"
        b"<ALLLEDGERENTRIES.LIST>\n    <LEDGERNAME>Labour Charges</LEDGERNAME>",
    )
    assert len(parse_vouchers(raw)[0].entries) == 3


def test_skipped_vouchers_are_counted_by_reason() -> None:
    raw = fixture("vouchers.xml").replace(
        b"<NARRATION>Paid contractor</NARRATION>",
        b"<NARRATION>Paid contractor</NARRATION><ISDELETED>Yes</ISDELETED>",
    )
    vouchers, skipped = parse_vouchers_counted(raw)
    assert [v.guid for v in vouchers] == ["guid-0001"]
    assert skipped == {"cancelled": 1, "optional": 1, "deleted": 1}
    assert parse_vouchers(raw) == vouchers


def test_counts_are_zero_when_nothing_is_skipped() -> None:
    vouchers, skipped = parse_vouchers_counted(_gst())
    assert len(vouchers) == 3
    assert skipped == {"cancelled": 0, "optional": 0, "deleted": 0}
