"""The ACME fixture: generated, balanced, and its GST answer agrees with the books and GSTR-2B."""

from __future__ import annotations

import json
import subprocess
import sys
from collections.abc import Iterator
from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest

from munim.books import Voucher
from tests.support import ACME, acme_books

GENERATED = ("groups.xml", "ledgers.xml", "vouchers.xml", "gst_expected.json")
TDS_VOUCHERS = 44
AMOUNT_KEYS = ("taxable_value", "igst", "cgst", "sgst", "cess", "total")


def _expected() -> dict[str, Any]:
    data: dict[str, Any] = json.loads((ACME / "gst_expected.json").read_text(encoding="utf-8"))
    return data


def _gstr2b_documents() -> Iterator[tuple[str, str, dict[str, Any]]]:
    """(supplier GSTIN, document number, document) for every b2b invoice and cdnr note."""
    raw = json.loads((ACME / "gstr2b" / "acme_2025_10.json").read_text(encoding="utf-8"))
    for supplier in raw["data"]["docdata"].get("b2b", []):
        for inv in supplier["inv"]:
            yield supplier["ctin"], inv["inum"], inv
    for supplier in raw["data"]["docdata"].get("cdnr", []):
        for note in supplier["nt"]:
            yield supplier["ctin"], note["ntnum"], note


def _gst_vouchers() -> dict[str, Voucher]:
    return {v.reference: v for v in acme_books().vouchers if v.reference}


def test_generator_output_equals_the_committed_files(tmp_path: Path) -> None:
    subprocess.run(  # noqa: S603
        [sys.executable, str(ACME / "generate.py"), str(tmp_path)], check=True, timeout=60
    )
    for name in GENERATED:
        assert (tmp_path / name).read_bytes() == (ACME / name).read_bytes(), name


def test_every_acme_voucher_balances_to_the_paisa() -> None:
    for v in acme_books().vouchers:
        debit = sum((e.amount for e in v.entries if e.is_debit), Decimal("0"))
        credit = sum((e.amount for e in v.entries if not e.is_debit), Decimal("0"))
        assert debit == credit, v.guid


def test_tds_vouchers_come_first_and_carry_no_gst_fields() -> None:
    vouchers = acme_books().vouchers
    assert [v.guid for v in vouchers[:TDS_VOUCHERS]] == [f"acme-guid-{n:04d}" for n in range(1, 45)]
    assert all(not v.reference and not v.inventory for v in vouchers[:TDS_VOUCHERS])
    assert all(v.reference for v in vouchers[TDS_VOUCHERS:])


def test_gst_vouchers_carry_the_invoice_fields() -> None:
    v = _gst_vouchers()["NLS/OCT/0093"]
    assert (v.vtype, v.date, v.reference_date) == ("Purchase", date(2025, 10, 15), date(2025, 10, 15))
    assert (v.party_ledger, v.party_gstin) == ("Northline Logistics Supplies", "06ZZNLS0006F1Z4")
    assert v.place_of_supply == "Karnataka"
    (line,) = v.inventory
    assert (line.hsn, line.gst_rate, line.quantity, line.unit) == (
        "3920",
        Decimal("12"),
        Decimal("120"),
        "Rolls",
    )


def test_credit_note_is_a_debit_note_that_debits_the_supplier() -> None:
    v = _gst_vouchers()["HPT-CN-07"]
    assert v.vtype == "Debit Note"
    party = [e for e in v.entries if e.ledger == "Hebbal Paper Traders"]
    assert [(e.amount, e.is_debit) for e in party] == [(Decimal("1680.00"), True)]


def test_supplier_and_tax_ledgers() -> None:
    ledgers = {ledger.name: ledger for ledger in acme_books().ledgers}
    kaveri = ledgers["Kaveri Packaging Supplies"]
    assert (kaveri.parent, kaveri.pan, kaveri.gstin) == ("Sundry Creditors", "ZZKPS0002B", "29ZZKPS0002B1Z3")
    assert ledgers["Input IGST"].gst_duty_head == "IGST"
    assert ledgers["Input CGST"].parent == "Duties & Taxes"
    assert ledgers["Purchase - Local GST"].parent == "Purchase Accounts"
    assert ledgers["ABC Contractors"].gst_duty_head is None


def test_expected_gstr2b_side_equals_the_gstr2b_file() -> None:
    in_file = {(gstin, number): doc for gstin, number, doc in _gstr2b_documents()}
    expected = [d for d in _expected()["documents"] if d["gstr2b"] is not None]
    assert {(d["supplier_gstin"], d["document_number"]) for d in expected} == set(in_file)
    names = {"taxable_value": "txval", "igst": "igst", "cgst": "cgst", "sgst": "sgst", "cess": "cess"}
    for d in expected:
        doc = in_file[(d["supplier_gstin"], d["document_number"])]
        for ours, theirs in names.items():
            assert Decimal(d["gstr2b"][ours]) == Decimal(str(doc[theirs])), (d["document_number"], ours)
        assert Decimal(d["gstr2b"]["total"]) == Decimal(str(doc["val"]))


def _voucher_amounts(v: Voucher) -> dict[str, Decimal]:
    def ledger(name: str) -> Decimal:
        return sum((e.amount for e in v.entries if e.ledger == name), Decimal("0"))

    taxable = sum((line.amount for line in v.inventory), Decimal("0"))
    out = {
        "taxable_value": taxable,
        "igst": ledger("Input IGST"),
        "cgst": ledger("Input CGST"),
        "sgst": ledger("Input SGST"),
        "cess": Decimal("0"),
    }
    return {**out, "total": ledger(v.party_ledger)}


def test_expected_books_side_equals_the_parsed_books() -> None:
    vouchers = _gst_vouchers()
    expected = [d for d in _expected()["documents"] if d["books"] is not None]
    assert {d["document_number"] for d in expected} == set(vouchers)
    for d in expected:
        v = vouchers[d["document_number"]]
        assert v.guid == d["books"]["voucher_guid"] and v.party_gstin == d["supplier_gstin"]
        amounts = _voucher_amounts(v)
        for key in AMOUNT_KEYS:
            assert amounts[key] == Decimal(d["books"][key]), (d["document_number"], key)


def test_expected_categories_follow_from_the_amounts() -> None:
    data = _expected()
    tolerance = Decimal(data["tolerance"])
    for d in data["documents"]:
        if d["books"] is None:
            assert d["category"] == "missing_in_books"
        elif d["gstr2b"] is None:
            assert d["category"] == "missing_in_gstr2b"
        else:
            worst = max(abs(Decimal(d["books"][k]) - Decimal(d["gstr2b"][k])) for k in AMOUNT_KEYS)
            assert d["category"] == ("matched" if worst <= tolerance else "mismatched"), d["document_number"]
    assert data["counts"] == {"matched": 10, "mismatched": 1, "missing_in_books": 1, "missing_in_gstr2b": 1}


def test_the_seeded_differences() -> None:
    by_number = {d["document_number"]: d for d in _expected()["documents"]}
    assert by_number["TSS/25-26/230"]["differences"]["taxable_value"] == "0.60"
    assert by_number["TSS/25-26/230"]["category"] == "matched"
    assert by_number["DOM/0491"]["differences"]["taxable_value"] == "500.00"
    assert by_number["DOM/0491"]["category"] == "mismatched"
    assert by_number["HPT-CN-07"]["document_type"] == "credit_note"
    assert by_number["MCP-1206"]["category"] == "missing_in_books"
    assert by_number["KPS/126"]["supplier"] == "Kaveri Packaging Supplies"


def test_one_hsn_has_two_rates_in_the_books() -> None:
    rates: dict[str, set[Decimal]] = {}
    for v in acme_books().vouchers:
        for line in v.inventory:
            assert line.hsn is not None and line.gst_rate is not None
            rates.setdefault(line.hsn, set()).add(line.gst_rate)
    inconsistent = {hsn: sorted(r) for hsn, r in rates.items() if len(r) > 1}
    assert inconsistent == {"4820": [Decimal("5"), Decimal("12")]}
    (listed,) = _expected()["hsn_inconsistencies"]
    assert (listed["hsn"], listed["rates"]) == ("4820", ["5", "12"])


@pytest.mark.tdscheck
def test_gst_vouchers_do_not_change_the_tds_findings(tmp_path: Path) -> None:
    pytest.importorskip("tdscheck")
    from tests.tally.tdscheck_compare import compare_findings, without_gst

    # Taking the GST vouchers, ledgers and group out gives back the files as they were before them.
    old = without_gst(ACME, tmp_path / "old")
    assert len((old / "vouchers.xml").read_bytes().split(b"<VOUCHER ")) - 1 == TDS_VOUCHERS
    for as_of in (date(2026, 9, 30), date(2026, 12, 31)):
        before, after = compare_findings(ACME, tmp_path / as_of.isoformat(), as_of)
        assert before == after
