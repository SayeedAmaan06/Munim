"""gstr2b_reconcile on books built in memory, run through ``TOOLS`` as the server runs it."""

from __future__ import annotations

import dataclasses
import json
from decimal import Decimal
from pathlib import Path

import pytest
from pydantic import ValidationError

from munim.books import Document, Entry, InventoryLine, Ledger, Voucher
from munim.errors import BAD_INPUT, NOT_FOUND, UNSUPPORTED_FILE, MunimError
from munim.gst.cache import CACHE, ResultCache
from munim.gst.reconcile_rows import MAX_SIDE_ROWS
from munim.models import Sensitive
from munim.protocols import ToolContext
from munim.tools import gst as gst_tools
from munim.tools.gst import ReconcileResult, ReconcileRow
from tests.gst.builders import (
    DATA,
    DOM,
    HARDWARE,
    HPT,
    KPS,
    LEDGERS,
    NLS,
    TSS,
    books,
    d,
    gstr2b_document,
    purchase,
    run_tool,
    twelve_case_vouchers,
)
from tests.support import context_for


def _ctx(
    tmp_path: Path, vouchers: tuple[Voucher, ...], docs: tuple[Document, ...] | None = None
) -> ToolContext:
    return context_for(books(vouchers, (gstr2b_document(),) if docs is None else docs), tmp_path)


async def _reconcile(
    tmp_path: Path, vouchers: tuple[Voucher, ...], docs: tuple[Document, ...] | None = None, **kw: object
) -> ReconcileResult:
    ctx = _ctx(tmp_path, vouchers, docs)
    kw.setdefault("period", "2025-10")
    kw.setdefault("limit", 200)
    result: ReconcileResult = await run_tool("gstr2b_reconcile", ctx, handle="h", **kw)
    return result


def _by_number(result: ReconcileResult) -> dict[str, ReconcileRow]:
    out = {}
    for row in result.rows:
        doc = row.gstr2b or row.books
        assert doc is not None
        out[doc.number.strip().upper()] = row
    return out


def _file(name: str, mutate: object = None, **data: object) -> Document:
    raw = json.loads((DATA / "recon_2b.json").read_text(encoding="utf-8"))
    raw["data"].update(data)
    if callable(mutate):
        mutate(raw)
    return Document(kind="gstr2b", name=name, text=json.dumps(raw))


# --- the 12-document case ---------------------------------------------------------------------


async def test_the_twelve_document_case_sorts_into_every_category(tmp_path: Path) -> None:
    result = await _reconcile(tmp_path, twelve_case_vouchers())
    rows = _by_number(result)
    assert len(result.rows) == result.page.total == 12
    expected = {
        "matched": {"KPS/101", "KPS/118", "HPT-2025-341", "HPT-CN-07", "NLS/OCT/0093"},
        "mismatched": {"HPT-2025-362", "DOM/0457", "TSS/25-26/230"},
        "missing_in_gstr2b": {"DOM/0491", "MCP-CN-3"},
        "missing_in_books": {"TSS/25-26/212"},
        "rejected": {"MCP-1182"},
    }
    for category, numbers in expected.items():
        assert {n for n, r in rows.items() if r.category == category} == numbers, category
    assert {t.category: t.documents for t in result.totals} == {
        "matched": 5,
        "mismatched": 3,
        "matched_other_period": 0,
        "missing_in_gstr2b": 2,
        "missing_in_books": 1,
        "rejected": 1,
    }
    note = rows["HPT-CN-07"]
    assert note.books and note.books.kind == "credit_note"
    assert note.gstr2b and note.gstr2b.kind == "credit_note"
    assert rows["DOM/0491"].books.evidence.voucher_guid == "p07"  # type: ignore[union-attr]
    assert rows["DOM/0491"].supplier == DOM and rows["DOM/0491"].gstr2b is None
    assert rows["TSS/25-26/212"].books is None and rows["TSS/25-26/212"].supplier == TSS


async def test_mismatches_say_which_field_differs_and_by_how_much(tmp_path: Path) -> None:
    rows = _by_number(await _reconcile(tmp_path, twelve_case_vouchers()))
    diff = {d.field: d for d in rows["HPT-2025-362"].differences}
    assert set(diff) == {"value", "taxable_value", "cgst", "sgst"}
    assert diff["taxable_value"].amount.amount == "500.00"  # type: ignore[union-attr]  # books less 2B
    assert diff["value"].books == "9520.00" and diff["value"].gstr2b == "8960.00"
    (date_diff,) = rows["DOM/0457"].differences
    assert date_diff.field == "date" and date_diff.days == -1 and date_diff.amount is None
    amounts = {d.field: d.amount.amount for d in rows["TSS/25-26/230"].differences if d.amount}
    assert amounts == {"value": "-1.01", "cgst": "-1.01"}


async def test_values_within_one_rupee_match(tmp_path: Path) -> None:
    rows = _by_number(await _reconcile(tmp_path, twelve_case_vouchers()))
    assert rows["KPS/118"].category == "matched"  # 0.80 apart in value, 0.40 in each tax
    assert rows["TSS/25-26/230"].category == "mismatched"  # 1.01 apart
    edge = purchase("e1", "2025-10-03", KPS, "KPS/101", "9999", cgst="250", sgst="250")
    assert _by_number(await _reconcile(tmp_path, (edge,)))["KPS/101"].category == "matched"
    over = purchase("e2", "2025-10-03", KPS, "KPS/101", "9998.99", cgst="250", sgst="250")
    assert _by_number(await _reconcile(tmp_path, (over,)))["KPS/101"].category == "mismatched"


async def test_a_rejected_document_is_reported_as_rejected_not_missing(tmp_path: Path) -> None:
    with_books = _by_number(await _reconcile(tmp_path, twelve_case_vouchers()))
    assert with_books["MCP-1182"].category == "rejected" and with_books["MCP-1182"].books is not None
    assert with_books["MCP-1182"].gstr2b.rejected  # type: ignore[union-attr]
    without_books = _by_number(await _reconcile(tmp_path, ()))
    assert without_books["MCP-1182"].category == "rejected" and without_books["MCP-1182"].books is None
    assert all(r.category == "missing_in_books" for n, r in without_books.items() if n != "MCP-1182")


async def test_matching_ignores_case_and_space_only(tmp_path: Path) -> None:
    vouchers = (
        purchase("a", "2025-10-03", KPS, "  kps/101 ", "10000", cgst="250", sgst="250"),
        purchase("b", "2025-10-17", KPS, "KPS-118", "24000", cgst="600", sgst="600"),
    )
    rows = (await _reconcile(tmp_path, vouchers)).rows
    seen = {(r.category, (r.books or r.gstr2b).number) for r in rows}  # type: ignore[union-attr]
    assert ("matched", "  kps/101 ") in seen  # the books' number is shown as recorded
    assert ("missing_in_gstr2b", "KPS-118") in seen  # "/" and "-" are not the same
    assert ("missing_in_books", "KPS/118") in seen


# --- what counts as a supplier document -------------------------------------------------------


async def test_only_supplier_documents_of_the_month_are_read(tmp_path: Path) -> None:
    result = await _reconcile(tmp_path, twelve_case_vouchers())
    guids = {r.books.evidence.voucher_guid for r in result.rows if r.books}
    assert guids == {"p01", "p02", "p03", "p04", "p05", "p06", "p07", "p09", "p10", "p11", "p12"}
    # Not read: s01 (a sale), y01 (a payment with a bill reference: a bank line), j01 (a TDS journal
    # with a bill reference: no purchase, expense or GST line), x01 (party not under Sundry
    # Creditors), p14 (November).
    listed = {u.evidence.voucher_guid for u in result.unreconcilable_books_documents}
    assert listed == {"p13", "p15"}


async def test_vouchers_without_gstin_or_reference_are_listed_not_dropped(tmp_path: Path) -> None:
    result = await _reconcile(tmp_path, twelve_case_vouchers())
    lacks = {u.evidence.voucher_guid: u.lacks for u in result.unreconcilable_books_documents}
    assert lacks == {"p13": "reference", "p15": "gstin"}
    assert result.unreconcilable_total == 2
    assert result.unreconcilable_books_documents[0].evidence.ledger in {KPS, HARDWARE}
    many = tuple(purchase(f"m{i}", "2025-10-09", HARDWARE, "", "10") for i in range(MAX_SIDE_ROWS + 3))
    capped = await _reconcile(tmp_path, many)
    assert len(capped.unreconcilable_books_documents) == MAX_SIDE_ROWS == 50
    assert capped.unreconcilable_total == MAX_SIDE_ROWS + 3
    assert capped.unreconcilable_books_documents[0].lacks == "reference and gstin"


def _renamed(voucher: Voucher, old: str, new: str) -> Voucher:
    entries = tuple(
        Entry(new if e.ledger == old else e.ledger, e.amount, e.is_debit) for e in voucher.entries
    )
    party = new if voucher.party_ledger == old else voucher.party_ledger
    return dataclasses.replace(voucher, entries=entries, party_ledger=party)


async def test_a_voucher_whose_party_has_no_ledger_master_never_vanishes(tmp_path: Path) -> None:
    def ghost(guid: str, reference: str, gstin: str | None) -> Voucher:
        v = purchase(guid, "2025-10-13", TSS, reference, "42000", cgst="2520", sgst="2520", party_gstin=gstin)
        return _renamed(v, TSS, "Ghost Co")

    with_gstin = ghost("g1", "TSS/25-26/212", "29ZZTSS0005E1ZF")
    without_gstin = ghost("g2", "GH/2", None)
    all_unknown = _renamed(ghost("g3", "GH/3", None), "Purchases", "Ghost Purchases")
    all_unknown = _renamed(_renamed(all_unknown, "Input CGST", "Ghost CGST"), "Input SGST", "Ghost SGST")
    result = await _reconcile(tmp_path, (with_gstin, without_gstin, all_unknown))
    rows = _by_number(result)
    assert rows["TSS/25-26/212"].category == "matched"  # not "missing_in_books"
    assert rows["TSS/25-26/212"].supplier == "Ghost Co"
    lacks = {u.evidence.voucher_guid: u.lacks for u in result.unreconcilable_books_documents}
    assert lacks == {"g2": "ledger master", "g3": "ledger master"}
    assert result.unreconcilable_total == 2


async def test_a_creditor_voucher_on_an_unknown_ledger_is_listed(tmp_path: Path) -> None:
    voucher = _renamed(
        purchase("u", "2025-10-03", KPS, "KPS/101", "10000", cgst="250", sgst="250"), "Purchases", "Nowhere"
    )
    result = await _reconcile(tmp_path, (voucher,))
    assert [(u.evidence.voucher_guid, u.lacks) for u in result.unreconcilable_books_documents] == [
        ("u", "ledger master")
    ]
    assert _by_number(result)["KPS/101"].category == "missing_in_books"


async def test_a_tds_deducted_invoice_still_matches(tmp_path: Path) -> None:
    voucher = purchase("t", "2025-10-03", KPS, "KPS/101", "10000", cgst="250", sgst="250", tds="200")
    row = _by_number(await _reconcile(tmp_path, (voucher,)))["KPS/101"]
    assert row.category == "matched"
    assert row.books and row.books.amounts.value.amount == "10500.00"


async def test_the_vouchers_gstin_wins_over_the_ledgers(tmp_path: Path) -> None:
    voucher = purchase(
        "g", "2025-10-15", NLS, "NLS/OCT/0093", "36000", igst="4320", party_gstin=" 29zzhpt0003c1z2"
    )
    books_rows = [r for r in (await _reconcile(tmp_path, (voucher,))).rows if r.books]
    assert books_rows[0].supplier_gstin == "29ZZHPT0003C1Z2"
    assert books_rows[0].category == "missing_in_gstr2b"


async def test_long_duty_head_names_are_read_in_any_case(tmp_path: Path) -> None:
    renamed = tuple(
        Ledger(
            lg.name,
            lg.parent,
            lg.pan,
            lg.gstin,
            {"CGST": "central tax", "SGST/UTGST": "STATE TAX"}.get(lg.gst_duty_head or "", lg.gst_duty_head),
        )
        for lg in LEDGERS
    )
    voucher = purchase("c", "2025-10-03", KPS, "KPS/101", "10000", cgst="250", sgst="250")
    base = books((voucher,), (gstr2b_document(),))
    ctx = context_for(type(base)(base.company, base.groups, renamed, base.vouchers, base.documents), tmp_path)
    result: ReconcileResult = await run_tool(
        "gstr2b_reconcile", ctx, handle="h", period="2025-10", format="detailed"
    )
    row = next(r for r in result.rows if r.books)
    assert row.category == "matched"
    assert row.books and row.books.amounts.taxes and row.books.amounts.taxes.cgst.amount == "250.00"


# --- other periods and files ------------------------------------------------------------------


async def test_a_twin_in_the_next_month_is_matched_other_period(tmp_path: Path) -> None:
    late = purchase(
        "late",
        "2025-11-02",
        TSS,
        "TSS/25-26/212",
        "42000",
        cgst="2520",
        sgst="2520",
        reference_date="2025-10-13",
    )
    october = _by_number(await _reconcile(tmp_path, (late,)))
    row = october["TSS/25-26/212"]
    assert row.category == "matched_other_period"
    assert row.books and row.books.evidence.voucher_guid == "late" and row.differences == ()
    november_2b = _file("nov.json", rtnprd="112025", docdata={}, docRejdata={})
    november = await _reconcile(tmp_path, (late,), (gstr2b_document(), november_2b), period="2025-11")
    (nov_row,) = november.rows
    assert nov_row.category == "matched_other_period" and nov_row.gstr2b is not None


async def test_the_recipient_gstin_is_not_checked(tmp_path: Path) -> None:
    other = _file("other.json", gstin="29ZZSMP0001A1Z7")
    result = await _reconcile(tmp_path, twelve_case_vouchers(), (other,))
    assert result.page.total == 12


async def test_a_month_without_a_gstr2b_file_is_not_found(tmp_path: Path) -> None:
    with pytest.raises(MunimError) as err:
        await _reconcile(tmp_path, twelve_case_vouchers(), period="2025-12")
    assert err.value.code == NOT_FOUND
    assert "gstr2b" in err.value.fix and "books_open" in err.value.fix


async def test_identical_duplicate_files_count_once(tmp_path: Path) -> None:
    docs = (gstr2b_document(), _file("recon_2b (1).json"))
    result = await _reconcile(tmp_path, twelve_case_vouchers(), docs)
    assert result.page.total == 12
    assert [t.documents for t in result.totals] == [5, 3, 0, 2, 1, 1]


async def test_differing_files_for_one_period_are_refused_naming_both(tmp_path: Path) -> None:
    def drop_one(raw: dict[str, dict[str, dict[str, list[object]]]]) -> None:
        raw["data"]["docdata"]["b2b"].pop()

    docs = (gstr2b_document(), _file("second.json", drop_one))
    with pytest.raises(MunimError) as err:
        await _reconcile(tmp_path, (), docs)
    assert err.value.code == UNSUPPORTED_FILE
    assert "recon_2b.json" in err.value.message and "second.json" in err.value.message
    assert "Keep one" in err.value.fix


async def test_a_bad_file_for_another_month_is_listed_not_fatal(tmp_path: Path) -> None:
    bad_text = Document(kind="gstr2b", name="junk.json", text="[]")
    bad_amount = _file("sept.json", rtnprd="092025", docdata={"b2b": [{"ctin": "x", "inv": [{"val": "1"}]}]})
    result = await _reconcile(tmp_path, (), (gstr2b_document(), bad_text, bad_amount))
    reasons = {f.name: f.reason for f in result.unreadable_files}
    assert set(reasons) == {"junk.json", "sept.json"} and result.unreadable_total == 2
    assert "junk.json" in reasons["junk.json"] and "envelope" in reasons["junk.json"]
    assert "data.docdata.b2b[0].inv[0]" in reasons["sept.json"]


async def test_a_bad_file_for_the_month_is_refused_naming_it(tmp_path: Path) -> None:
    huge = Document(
        kind="gstr2b", name="oct.json", text=_file("x").text.replace('"val": 10500', '"val": 1e999999')
    )
    with pytest.raises(MunimError) as err:
        await _reconcile(tmp_path, (), (huge,))
    assert err.value.code == UNSUPPORTED_FILE
    assert "oct.json" in err.value.message and "data.docdata.b2b[0].inv[0].val" in err.value.message


# --- totals, paging, format -------------------------------------------------------------------


async def test_paging_computes_once_and_warm_equals_cold(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    CACHE.clear()
    calls: list[str] = []
    real = gst_tools.compute_reconcile

    def counted(books: object, period: str) -> object:
        calls.append(period)
        return real(books, period)  # type: ignore[arg-type]

    monkeypatch.setattr(gst_tools, "compute_reconcile", counted)
    cold = await _reconcile(tmp_path, twelve_case_vouchers(), limit=5)
    warm = await _reconcile(tmp_path, twelve_case_vouchers(), limit=5)
    rest = await _reconcile(tmp_path, twelve_case_vouchers(), cursor=cold.page.next_cursor)
    detailed = await _reconcile(tmp_path, twelve_case_vouchers(), format="detailed")
    assert calls == ["2025-10"]
    assert warm == cold and len(rest.rows) == 7 and detailed.page.total == 12
    await _reconcile(tmp_path, (), period="2025-10")  # other books: another content hash
    assert calls == ["2025-10", "2025-10"]
    CACHE.clear()
    assert await _reconcile(tmp_path, twelve_case_vouchers(), limit=5) == cold


async def test_hsn_paging_computes_once(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    CACHE.clear()
    calls: list[str] = []
    real = gst_tools.hsn_groups

    def counted(books: object, start: object, end: object, side: str) -> object:
        calls.append(side)
        return real(books, start, end, side)  # type: ignore[arg-type]

    monkeypatch.setattr(gst_tools, "hsn_groups", counted)
    ctx = _ctx(tmp_path, twelve_case_vouchers())
    first = await run_tool("hsn_summary", ctx, handle="h", period="2025-10")
    again = await run_tool("hsn_summary", ctx, handle="h", period="2025-10", format="detailed")
    await run_tool("hsn_summary", ctx, handle="h", period="2025-10", side="sales")
    assert calls == ["purchases", "sales"] and first.lines == again.lines


def test_the_result_cache_is_bounded() -> None:
    cache = ResultCache(max_entries=2)
    for i in range(5):
        assert cache.get_or_compute(i, lambda i=i: i * 10) == i * 10
    assert len(cache) == 2 and cache.get_or_compute(4, lambda: -1) == 40
    with pytest.raises(ValueError, match="boom"):
        cache.get_or_compute("bad", lambda: (_ for _ in ()).throw(ValueError("boom")))
    assert cache.get_or_compute("bad", lambda: 1) == 1  # a failure is not cached


async def test_credit_notes_count_negative_in_totals(tmp_path: Path) -> None:
    totals = {t.category: t for t in (await _reconcile(tmp_path, twelve_case_vouchers())).totals}
    matched = totals["matched"]
    # KPS/101 10500 + KPS/118 25200 + HPT-2025-341 16800 + NLS 40320 - HPT-CN-07 1680
    assert matched.books.value.amount == "91140.00"
    assert matched.gstr2b.value.amount == "91140.80"
    missing = totals["missing_in_gstr2b"]  # DOM/0491 4987.50 less the MCP-CN-3 credit note 210
    assert missing.books.value.amount == "4777.50"
    assert missing.gstr2b.value.amount == "0.00"
    assert matched.books.taxes is not None and matched.books.taxes.cgst.amount == "1660.00"


async def test_reconcile_pages_with_exact_totals_over_every_row(tmp_path: Path) -> None:
    first = await _reconcile(tmp_path, twelve_case_vouchers(), limit=5)
    assert len(first.rows) == 5 and first.page.truncated and first.page.total == 12
    assert sum(t.documents for t in first.totals) == 12
    second = await _reconcile(tmp_path, twelve_case_vouchers(), cursor=first.page.next_cursor)
    assert len(second.rows) == 7 and not second.page.truncated
    with pytest.raises(MunimError) as err:
        await _reconcile(tmp_path, twelve_case_vouchers(), format="detailed", cursor=first.page.next_cursor)
    assert err.value.code == BAD_INPUT


async def test_detailed_format_adds_the_tax_split_and_inventory_cross_check(tmp_path: Path) -> None:
    line = InventoryLine(item="Cartons", amount=Decimal("10000"), hsn="4819")
    voucher = purchase("i", "2025-10-03", KPS, "KPS/101", "10000", cgst="250", sgst="250", inventory=(line,))
    concise = _by_number(await _reconcile(tmp_path, (voucher,)))["KPS/101"]
    detailed = _by_number(await _reconcile(tmp_path, (voucher,), format="detailed"))["KPS/101"]
    assert concise.books and concise.books.amounts.taxes is None
    assert detailed.books and detailed.books.amounts.taxes is not None
    assert detailed.books.amounts.taxes.cgst.amount == "250.00"
    assert detailed.books.inventory_taxable and detailed.books.inventory_taxable.amount == "10000.00"


@pytest.mark.parametrize("bad", ["2025-13", "2025-1", "Oct 2025", "0000-05", "2025-10\n", "２０２５-10"])
async def test_period_must_be_a_month(bad: str, tmp_path: Path) -> None:
    with pytest.raises(ValidationError):
        await _reconcile(tmp_path, (), period=bad)


def test_supplier_and_gstin_fields_are_typed_sensitive() -> None:
    assert Sensitive("party") in ReconcileRow.model_fields["supplier"].metadata
    assert Sensitive("gstin") in ReconcileRow.model_fields["supplier_gstin"].metadata


def test_builders_balance() -> None:
    for v in twelve_case_vouchers():
        debit = sum((e.amount for e in v.entries if e.is_debit), Decimal(0))
        credit = sum((e.amount for e in v.entries if not e.is_debit), Decimal(0))
        assert debit == credit, v.guid
    assert d("2025-10-01").month == 10
    assert isinstance(Entry(HPT, Decimal(1), is_debit=True), Entry)
