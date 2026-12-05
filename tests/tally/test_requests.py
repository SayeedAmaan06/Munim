from datetime import date

from lxml import etree

from munim.tally.requests import (
    GROUP_FETCH,
    LEDGER_FETCH,
    VOUCHER_FETCH,
    collection_request,
    month_ranges,
)
from tests.tally.doc_tags import tag_rows


def test_live_export_asks_for_the_invoice_fields() -> None:
    assert "GSTDUTYHEAD" in LEDGER_FETCH
    for tag in ("REFERENCE", "REFERENCEDATE", "PARTYLEDGERNAME", "PARTYGSTIN", "PLACEOFSUPPLY"):
        assert tag in VOUCHER_FETCH
    assert {"ALLINVENTORYENTRIES.LIST", "INVENTORYENTRIES.LIST"} <= set(VOUCHER_FETCH)


def test_every_fetched_tag_is_documented() -> None:
    assert {*GROUP_FETCH, *LEDGER_FETCH, *VOUCHER_FETCH} <= set(tag_rows())


def test_collection_request_is_an_escaped_export() -> None:
    raw = collection_request(
        "A & B <Co>", "Vch", "Voucher", VOUCHER_FETCH, date(2025, 10, 1), date(2025, 10, 31)
    )
    root = etree.fromstring(raw)
    assert root.findtext("HEADER/TALLYREQUEST") == "Export"
    assert root.findtext("BODY/DESC/STATICVARIABLES/SVCURRENTCOMPANY") == "A & B <Co>"
    assert root.findtext("BODY/DESC/STATICVARIABLES/SVFROMDATE") == "20251001"
    fetch = root.findtext("BODY/DESC/TDL/TDLMESSAGE/COLLECTION/FETCH") or ""
    assert "REFERENCEDATE" in fetch.split(",")


def test_month_ranges_split_at_month_ends() -> None:
    assert month_ranges(date(2025, 11, 15), date(2026, 1, 10)) == [
        (date(2025, 11, 15), date(2025, 11, 30)),
        (date(2025, 12, 1), date(2025, 12, 31)),
        (date(2026, 1, 1), date(2026, 1, 10)),
    ]


def test_illegal_characters_in_a_company_name_are_dropped_from_the_request() -> None:
    raw = collection_request("Acme\x04 Traders", "Vch", "Voucher", VOUCHER_FETCH)
    root = etree.fromstring(raw)
    assert root.findtext("BODY/DESC/STATICVARIABLES/SVCURRENTCOMPANY") == "Acme Traders"


def test_month_ranges_cross_the_year_end() -> None:
    assert month_ranges(date(2025, 12, 20), date(2026, 1, 5))[-1] == (date(2026, 1, 1), date(2026, 1, 5))
