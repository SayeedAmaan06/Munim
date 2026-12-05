"""The GSTR-2B reader: both shapes, exact amounts, refusals, and only sourced fields."""

from __future__ import annotations

import datetime as dt
import json
import re
from collections.abc import Iterator
from decimal import Decimal
from pathlib import Path
from typing import Any, ClassVar

import pytest

from munim.errors import UNSUPPORTED_FILE, MunimError
from munim.gst import gstr2b
from munim.gst.gstr2b import FIELDS_READ, Gstr2bDocument, parse, read_period
from munim.util import total
from tests.support import FIXTURES, REPO

DATA = Path(__file__).resolve().parent / "data"
FORMAT_DOC = REPO / "docs" / "formats" / "gstr2b.md"


def _text(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def _keys(node: Any) -> Iterator[str]:
    if isinstance(node, dict):
        for key, value in node.items():
            yield key
            yield from _keys(value)
    elif isinstance(node, list):
        for item in node:
            yield from _keys(item)


# --- Only sourced fields ----------------------------------------------------------------------


OFFICIAL_SAMPLES = ("official_sample.json", "official_sample_items.json", "official_sample_rejected.json")


def test_every_field_read_exists_in_the_official_sample() -> None:
    sample: set[str] = set()
    for name in OFFICIAL_SAMPLES:
        sample |= set(_keys(json.loads(_text(FIXTURES / "gstr2b" / name))))
    missing = FIELDS_READ - sample
    assert not missing, f"read but in no official sample: {sorted(missing)}"


@pytest.mark.parametrize("name", OFFICIAL_SAMPLES)
def test_every_official_sample_parses(name: str) -> None:
    parsed = parse(_text(FIXTURES / "gstr2b" / name))
    assert parsed.documents and all(d.value == d.taxable_value + d.values.tax for d in parsed.documents)
    if name == "official_sample_rejected.json":
        assert [d.rejected for d in parsed.documents] == [False, True, True]


def test_every_field_read_is_marked_primary_in_the_format_document() -> None:
    lines = _text(FORMAT_DOC).splitlines()
    for key in FIELDS_READ:
        token = re.compile(rf"(?<![A-Za-z]){re.escape(key)}(?![A-Za-z])")
        rows = [ln for ln in lines if ln.startswith("|") and token.search(ln) and "primary" in ln]
        assert rows, f"{key} is not in a primary row of {FORMAT_DOC.name}"


class _RecordingDict(dict[str, Any]):
    seen: ClassVar[set[str]] = set()

    def __getitem__(self, key: str) -> Any:
        self.seen.add(key)
        return super().__getitem__(key)

    def get(self, key: str, default: Any = None) -> Any:
        self.seen.add(key)
        return super().get(key, default)

    def __contains__(self, key: object) -> bool:
        if isinstance(key, str):
            self.seen.add(key)
        return super().__contains__(key)


@pytest.mark.parametrize("name", ["shape_totals.json", "shape_items.json", "recon_2b.json"])
def test_the_parser_touches_no_key_outside_its_constants(name: str, monkeypatch: pytest.MonkeyPatch) -> None:
    _RecordingDict.seen = set()

    def decode(text: str) -> object:
        return json.loads(text, parse_float=Decimal, object_pairs_hook=_RecordingDict)

    monkeypatch.setattr(gstr2b, "_decode", decode)
    parse(_text(DATA / name))
    assert _RecordingDict.seen
    assert _RecordingDict.seen <= FIELDS_READ


# --- Both shapes, exact amounts ---------------------------------------------------------------


def test_both_shapes_parse_to_the_same_documents() -> None:
    totals = parse(_text(DATA / "shape_totals.json"))
    items = parse(_text(DATA / "shape_items.json"))
    assert totals.documents == items.documents
    assert len(totals.documents) == 5
    assert totals.period == items.period == "2025-10"
    assert totals.recipient_gstin == "29ZZACM0001A1ZD"


def test_document_fields_are_read_as_the_format_document_says() -> None:
    docs = {d.number: d for d in parse(_text(DATA / "shape_totals.json")).documents}
    invoice = docs["KPS/101"]
    assert invoice == Gstr2bDocument(
        section="b2b",
        kind="invoice",
        supplier_gstin="29ZZKPS0002B1Z3",
        supplier_name="Kaveri Packaging Supplies",
        number="KPS/101",
        date=dt.date(2025, 10, 3),
        value=Decimal("15100"),
        taxable_value=Decimal("14000"),
        igst=Decimal("0"),
        cgst=Decimal("550"),
        sgst=Decimal("550"),
        cess=Decimal("0"),
        rejected=False,
    )
    assert docs["HPT-CN-07"].kind == "credit_note"
    assert docs["HPT-CN-05A"].kind == "debit_note"
    assert docs["HPT-CN-05A"].original_number == "HPT-CN-05"
    assert docs["HPT-CN-05A"].original_date == dt.date(2025, 9, 25)
    assert docs["HPT-2025-300A"].section == "b2ba"
    assert docs["HPT-2025-300A"].original_number == "HPT-2025-300"
    assert docs["NLS/OCT/0099"].rejected
    assert sum(d.rejected for d in docs.values()) == 1


def test_no_float_anywhere_point_one_plus_point_two_stays_exact() -> None:
    raw = json.loads(_text(DATA / "shape_items.json"))
    inv = raw["data"]["docdata"]["b2b"][0]["inv"][0]
    inv["items"] = [
        {"num": 1, "rt": 5, "txval": 0.1, "igst": 0, "cgst": 0.1, "sgst": 0, "cess": 0},
        {"num": 2, "rt": 5, "txval": 0.2, "igst": 0, "cgst": 0.2, "sgst": 0, "cess": 0},
    ]
    inv["val"] = 0.6
    text = json.dumps(raw).replace('"val": 0.6', '"val": 0.60')
    doc = next(d for d in parse(text).documents if d.number == "KPS/101")
    assert doc.taxable_value == Decimal("0.3")
    assert doc.cgst == Decimal("0.3")
    assert str(doc.value) == "0.60"
    assert all(
        isinstance(v, Decimal) for d in parse(text).documents for v in (d.value, d.taxable_value, d.igst)
    )


def _acme_table() -> list[list[str]]:
    rows = []
    for line in _text(FIXTURES / "gstr2b" / "acme_2025_10.md").splitlines():
        cells = [c.strip() for c in line.strip().strip("|").split("|")]
        if line.startswith("| ") and cells[0].isdigit():
            rows.append(cells)
    return rows


def _rupees(cell: str) -> Decimal:
    return Decimal(cell.replace(",", ""))


def test_the_acme_file_parses_to_its_table_to_the_paisa() -> None:
    parsed = parse(_text(FIXTURES / "gstr2b" / "acme_2025_10.json"))
    table = _acme_table()
    assert len(parsed.documents) == len(table) == 12
    by_number = {d.number: d for d in parsed.documents}
    for row in table:
        doc = by_number[row[3]]
        assert doc.supplier_name == row[1] and doc.supplier_gstin == row[2]
        assert doc.date == dt.datetime.strptime(row[4], "%d-%m-%Y").date()
        assert doc.kind == ("credit_note" if row[5] == "Credit note" else "invoice")
        amounts = (doc.taxable_value, doc.igst, doc.cgst, doc.sgst, doc.cess, doc.value)
        assert amounts == tuple(_rupees(c) for c in row[7:13])
    invoices = [d for d in parsed.documents if d.kind == "invoice"]
    notes = [d for d in parsed.documents if d.kind == "credit_note"]
    assert total(d.taxable_value for d in invoices) == Decimal("171350.00")
    assert total(d.igst for d in invoices) == Decimal("4320.00")
    assert total(d.cgst for d in invoices) == Decimal("6540.75")
    assert total(d.sgst for d in invoices) == Decimal("6540.75")
    assert total(d.value for d in invoices) == Decimal("188751.50")
    assert total(d.value for d in notes) == Decimal("1680.00")
    net = total(d.value for d in invoices) - total(d.value for d in notes)
    assert net == Decimal("187071.50")


def test_the_official_sample_parses() -> None:
    parsed = parse(_text(FIXTURES / "gstr2b" / "official_sample.json"))
    assert [d.section for d in parsed.documents] == ["b2b", "b2ba", "cdnr", "cdnra"]
    assert parsed.documents[3].cgst == Decimal("12.5")


# --- Refusals ---------------------------------------------------------------------------------


def _envelope(**data: Any) -> str:
    body = {"gstin": "29ZZACM0001A1ZD", "rtnprd": "102025", "version": "1.0", "docdata": {}}
    body.update(data)
    return json.dumps({"chksum": "abc", "data": body})


def _refused(text: str) -> str:
    with pytest.raises(MunimError) as err:
        parse(text)
    assert err.value.code == UNSUPPORTED_FILE
    assert err.value.fix
    return err.value.message


def test_an_unknown_version_is_refused_with_a_clear_message() -> None:
    message = _refused(_envelope(version="2.0"))
    assert "version" in message and "1.0" in message


@pytest.mark.parametrize(
    ("text", "words"),
    [
        ("this is not json", "not JSON"),
        ("[1, 2, 3]", "envelope"),
        ('{"data": {}}', "envelope"),
        (
            json.dumps({"chksum": "a", "data": {"version": "1.0", "rtnprd": "102025", "gstin": "x"}}),
            "docdata",
        ),
        ('{"chksum": "a", "data": {"version": "1.0", "docdata": NaN}}', "not JSON"),
    ],
    ids=["not-json", "array", "no-chksum", "no-docdata", "nan"],
)
def test_files_that_are_not_the_documented_envelope_are_refused(text: str, words: str) -> None:
    assert words in _refused(text)


def test_a_version_given_as_a_number_is_refused() -> None:
    assert "version" in _refused(_envelope(version=1.0))


def _with_doc(section: str, doc: dict[str, Any], key: str = "inv") -> str:
    supplier = {"ctin": "29ZZKPS0002B1Z3", "trdnm": "K", key: [doc]}
    return _envelope(docdata={section: [supplier]})


GOOD_INV: dict[str, Any] = {"inum": "A1", "dt": "03-10-2025", "val": 10, "txval": 10}


@pytest.mark.parametrize(
    ("doc", "words"),
    [
        ({**GOOD_INV, "items": []}, "shape"),
        ({"inum": "A1", "dt": "03-10-2025", "val": 10}, "shape"),
        ({**GOOD_INV, "dt": "2025-10-03"}, "date"),
        ({**GOOD_INV, "dt": "31-02-2025"}, "date"),
        ({**GOOD_INV, "val": "10"}, "amount"),
        ({**GOOD_INV, "val": True}, "amount"),
        ({**GOOD_INV, "inum": 7}, "inum"),
        ({"inum": "A1", "dt": "03-10-2025", "val": 10, "items": [{"igst": 1}]}, "inv[0].items[0].txval"),
        ({**GOOD_INV, "dt": "03-10-2025\n"}, "date"),
        ({**GOOD_INV, "dt": "０３-10-2025"}, "date"),
        ({**GOOD_INV, "val": 10000000000000}, "Decimal(13,2)"),
        ({**GOOD_INV, "val": 0.001}, "Decimal(13,2)"),
    ],
    ids=[
        "both-shapes",
        "no-shape",
        "iso-date",
        "bad-day",
        "string-amount",
        "bool-amount",
        "number-id",
        "item-no-txval",
        "date-newline",
        "date-wide-digits",
        "amount-over-maximum",
        "amount-below-paisa",
    ],
)
def test_malformed_documents_are_refused(doc: dict[str, Any], words: str) -> None:
    assert words in _refused(_with_doc("b2b", doc))


def test_an_unknown_note_type_is_refused() -> None:
    note = {"ntnum": "N1", "typ": "X", "dt": "03-10-2025", "val": 1, "txval": 1}
    assert "typ" in _refused(_with_doc("cdnr", note, key="nt"))


@pytest.mark.parametrize("period", ["132025", "10-2025", "2025"])
def test_a_bad_return_period_is_refused(period: str) -> None:
    assert "rtnprd" in _refused(_envelope(rtnprd=period))


def test_a_section_that_is_not_a_list_is_refused() -> None:
    assert "b2b" in _refused(_envelope(docdata={"b2b": {}}))


@pytest.mark.parametrize("amount", ["1e999999", "-1E+999999", "1e-999999"])
def test_extreme_amounts_are_refused_naming_file_and_path(amount: str) -> None:
    text = _with_doc("b2b", GOOD_INV).replace('"val": 10', f'"val": {amount}')
    with pytest.raises(MunimError) as err:
        parse(text, "oct.json")
    assert err.value.code == UNSUPPORTED_FILE
    assert "'oct.json'" in err.value.message and "data.docdata.b2b[0].inv[0].val" in err.value.message


def test_deeply_nested_json_is_refused() -> None:
    assert "not JSON" in _refused("[" * 100_000 + "]" * 100_000)


def test_read_period_reads_only_the_envelope() -> None:
    assert read_period(_with_doc("b2b", {"broken": True}), "x.json") == "2025-10"
    with pytest.raises(MunimError) as err:
        read_period("[]", "x.json")
    assert "'x.json'" in err.value.message


def test_sections_the_reader_does_not_cover_are_ignored() -> None:
    sample = json.loads(_text(FIXTURES / "gstr2b" / "official_sample.json"))["data"]["docdata"]
    others = {k: sample[k] for k in ("isd", "impg", "impgsez")}
    others["ecom"] = sample["b2b"]  # same shape as b2b, a section this reader does not cover
    assert parse(_envelope(docdata=others)).documents == ()
