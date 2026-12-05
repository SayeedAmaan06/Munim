from datetime import date
from decimal import Decimal

import pytest

from munim.books import Entry, Group
from munim.tally.parse import (
    TallyError,
    clean_xml,
    parse_groups,
    parse_ledgers,
    parse_vouchers,
)
from tests.conftest import fixture


def test_debit_entry_is_positive_amount_with_debit_flag() -> None:
    v = parse_vouchers(fixture("vouchers.xml"))[0]
    assert v.date == date(2025, 4, 10) and v.vtype == "Journal"
    assert v.guid == "guid-0001" and v.number == "J-1"
    assert Entry("Labour Charges", Decimal("40000.00"), True) in v.entries
    assert Entry("ABC Contractors", Decimal("39200.00"), False) in v.entries


def test_amounts_with_thousand_separators_are_read() -> None:
    v = {v.guid: v for v in parse_vouchers(fixture("vouchers.xml"))}["guid-0004"]
    assert Entry("ABC Contractors", Decimal("39200.00"), True) in v.entries


def test_control_characters_do_not_break_parsing() -> None:
    raw = fixture("ledgers.xml").replace(b"ABC Contractors", b"ABC&#4; Contractors")
    assert any(ledger.name == "ABC Contractors" for ledger in parse_ledgers(raw))


def test_raw_control_bytes_are_dropped() -> None:
    raw = fixture("ledgers.xml").replace(b"ABC Contractors", b"ABC\x04 Contractors")
    assert any(ledger.name == "ABC Contractors" for ledger in parse_ledgers(raw))


def test_utf16_response_is_decoded() -> None:
    raw = fixture("ledgers.xml").decode("utf-8").encode("utf-16")
    assert len(parse_ledgers(raw)) == len(parse_ledgers(fixture("ledgers.xml")))


def test_utf16_without_bom_is_decoded() -> None:
    raw = fixture("ledgers.xml").decode("utf-8").encode("utf-16-le")
    assert len(parse_ledgers(raw)) == len(parse_ledgers(fixture("ledgers.xml")))


def test_clean_xml_keeps_legal_references_and_drops_illegal_ones() -> None:
    out = clean_xml(b"<a>x&#x1F;y&#65;&amp;</a>")
    assert out == b"<a>xy&#65;&amp;</a>"


def test_invoice_mode_entries_are_read() -> None:
    v = parse_vouchers(fixture("vouchers_invoice_mode.xml"))[0]  # uses LEDGERENTRIES.LIST
    assert len(v.entries) == 3


def test_invoice_mode_inventory_allocations_are_read() -> None:
    v = parse_vouchers(fixture("vouchers_invoice_mode.xml"))[1]
    assert Entry("Purchase of Goods", Decimal("10000.00"), True) in v.entries
    assert Entry("ABC Contractors", Decimal("10000.00"), False) in v.entries
    assert len(v.entries) == 2


def test_ledger_pan_and_both_gstin_locations() -> None:
    by_name = {ledger.name: ledger for ledger in parse_ledgers(fixture("ledgers.xml"))}
    assert by_name["ABC Contractors"].pan == "ABCCT1234F"
    assert by_name["ABC Contractors"].gstin == "29ABCCT1234F1Z5"
    assert by_name["New Format Vendor"].gstin == "29AAACN1234F1Z2"
    assert by_name["New Format Vendor"].pan == "AAACN1234F"
    assert by_name["Courier"].pan is None and by_name["Courier"].gstin is None


def test_groups_strip_primary_marker() -> None:
    groups = parse_groups(fixture("groups.xml"))
    assert Group("Indirect Expenses", "Primary") in groups
    assert Group("Local Vendors", "Sundry Creditors") in groups
    assert Group("Duties & Taxes", "Current Liabilities") in groups


def test_cancelled_voucher_is_skipped() -> None:
    guids = [v.guid for v in parse_vouchers(fixture("vouchers.xml"))]
    assert "guid-0002" not in guids
    assert "guid-0003" not in guids  # optional voucher
    assert guids == ["guid-0001", "guid-0004"]


def test_lineerror_raises_tally_error() -> None:
    body = b"<ENVELOPE><LINEERROR>Could not set 'SVCurrentCompany' to 'X'</LINEERROR></ENVELOPE>"
    with pytest.raises(TallyError, match="SVCurrentCompany"):
        parse_vouchers(body)


def test_empty_response_raises_tally_error() -> None:
    with pytest.raises(TallyError):
        parse_ledgers(b"   ")


def test_truncated_body_raises() -> None:
    raw = fixture("vouchers.xml")
    with pytest.raises(TallyError, match="malformed or truncated"):
        parse_vouchers(raw[: len(raw) // 2])
    with pytest.raises(TallyError):
        parse_vouchers(raw.replace(b"</ENVELOPE>", b""))


def test_bad_amount_raises_naming_the_voucher() -> None:
    raw = fixture("vouchers.xml").replace(b"<AMOUNT>-40000.00</AMOUNT>", b"<AMOUNT>-40O00.00</AMOUNT>")
    with pytest.raises(TallyError, match=r"guid-0001.*J-1|J-1.*guid-0001"):
        parse_vouchers(raw)


def test_bad_date_raises_naming_the_voucher() -> None:
    raw = fixture("vouchers.xml").replace(b"<DATE>20250410</DATE>", b"<DATE>2025-04-10</DATE>")
    with pytest.raises(TallyError, match="guid-0001"):
        parse_vouchers(raw)


def test_voucher_without_guid_gets_a_unique_synthetic_id() -> None:
    raw = fixture("vouchers.xml")
    for g, r in ((b"guid-0001", b"r-1"), (b"guid-0004", b"r-4")):
        raw = raw.replace(b"<GUID>" + g + b"</GUID>", b"").replace(b'REMOTEID="' + r + b'"', b"")
    a, b = parse_vouchers(raw)
    assert a.guid and b.guid and a.guid != b.guid
    assert a.guid.startswith("20250410-Journal-J-1")


@pytest.mark.parametrize(
    ("amount", "expected"),
    [
        ("-$1,000.00 @ ₹83.10/$ = -₹83,100.00", Entry("Labour Charges", Decimal("83100.00"), True)),
        ("$1,000.00 @ ₹83.10/$ = ₹83,100.00", Entry("Labour Charges", Decimal("83100.00"), False)),
        ("-USD 1000", Entry("Labour Charges", Decimal("1000"), True)),
        ("USD 1,000.50", Entry("Labour Charges", Decimal("1000.50"), False)),
        ("-₹40,000.00", Entry("Labour Charges", Decimal("40000.00"), True)),
    ],
)
def test_foreign_currency_amounts_are_read(amount: str, expected: Entry) -> None:
    raw = fixture("vouchers.xml").replace(
        b"<AMOUNT>-40000.00</AMOUNT>", f"<AMOUNT>{amount}</AMOUNT>".encode()
    )
    assert expected in parse_vouchers(raw)[0].entries
