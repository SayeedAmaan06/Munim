"""hsn_summary on books built in memory, run through ``TOOLS``."""

from __future__ import annotations

import dataclasses
from decimal import Decimal
from pathlib import Path

from munim.books import Entry, InventoryLine, Voucher
from munim.gst.hsn_rows import MAX_EVIDENCE_PER_RATE
from munim.tools.gst import HsnResult
from tests.gst.builders import KPS, books, payment, purchase, run_tool, sale
from tests.support import context_for


def _line(
    amount: str, hsn: str | None, rate: str | None, qty: str | None = None, unit: str | None = None
) -> InventoryLine:
    return InventoryLine(
        item="Item",
        amount=Decimal(amount),
        hsn=hsn,
        gst_rate=Decimal(rate) if rate is not None else None,
        quantity=Decimal(qty) if qty is not None else None,
        unit=unit,
    )


def _bought(guid: str, lines: tuple[InventoryLine, ...], date: str = "2025-10-05") -> Voucher:
    taxable = sum((x.amount for x in lines), Decimal(0))
    return purchase(guid, date, KPS, f"K/{guid}", str(taxable), inventory=lines)


async def _hsn(tmp_path: Path, vouchers: tuple[Voucher, ...], **kw: object) -> HsnResult:
    ctx = context_for(books(vouchers), tmp_path)
    kw.setdefault("limit", 200)
    result: HsnResult = await run_tool("hsn_summary", ctx, handle="h", period="2025-10", **kw)
    return result


async def test_hsn_flags_a_code_with_two_rates(tmp_path: Path) -> None:
    lines = (_line("100", "4819", "12"), _line("200", "4819", "18.00"), _line("50", "4819", "18"))
    (row,) = (await _hsn(tmp_path, (_bought("a", lines),))).rows
    assert row.rates_differ and row.hsn == "4819"
    assert [(r.rate, r.lines, r.taxable_value.amount) for r in row.rates] == [
        ("12", 1, "100.00"),
        ("18", 2, "250.00"),
    ]
    single = await _hsn(tmp_path, (_bought("b", (_line("1", "1", "5"),)),))
    assert not single.rows[0].rates_differ


async def test_hsn_reads_one_side_only(tmp_path: Path) -> None:
    vouchers = (
        _bought("p", (_line("100", "4819", "12"),)),
        sale("s", "2025-10-06", "S/1", "70", (_line("70", "4819", "12"),)),
        payment("y", "2025-10-07", KPS, "K/p", "100"),
    )
    purchases = await _hsn(tmp_path, vouchers)
    assert purchases.side == "purchases" and purchases.rows[0].taxable_value.amount == "100.00"
    sales = await _hsn(tmp_path, vouchers, side="sales")
    assert sales.side == "sales" and sales.rows[0].taxable_value.amount == "70.00"


async def test_hsn_subtracts_credit_note_lines(tmp_path: Path) -> None:
    bought = _bought("p", (_line("100", "4819", "12", "10", "Nos"),))
    returned = purchase(
        "r",
        "2025-10-04",
        KPS,
        "K/2",
        "40",
        credit_note=True,
        inventory=(_line("40", "4819", "12", "4", "Nos"),),
    )
    (row,) = (await _hsn(tmp_path, (bought, returned))).rows
    assert row.taxable_value.amount == "60.00" and row.quantity == "6"


async def test_hsn_quantity_needs_one_unit(tmp_path: Path) -> None:
    same = (_line("1", "1", "5", "2", "Nos"), _line("1", "1", "5", "3.5", " nos"))
    mixed = (_line("1", "2", "5", "2", "Nos"), _line("1", "2", "5", "3", "Kg"))
    missing = (_line("1", "3", "5", "2", "Nos"), _line("1", "3", "5"))
    rows = {r.hsn: r for r in (await _hsn(tmp_path, (_bought("a", same + mixed + missing),))).rows}
    assert (rows["1"].quantity, rows["1"].unit) == ("5.5", "Nos")
    assert rows["2"].quantity is None and rows["3"].quantity is None


async def test_hsn_lines_without_a_code_get_their_own_row(tmp_path: Path) -> None:
    lines = (_line("10", None, None), _line("5", "  ", "5"), _line("7", "9999", "5"))
    result = await _hsn(tmp_path, (_bought("a", lines),))
    assert [r.hsn for r in result.rows] == ["9999", None]
    assert result.rows[1].taxable_value.amount == "15.00" and result.rows[1].lines == 2
    assert result.taxable_value.amount == "22.00" and result.lines == 3


async def test_hsn_reads_only_the_month_and_bounds_evidence(tmp_path: Path) -> None:
    many = tuple(_line("1", "1", "5") for _ in range(MAX_EVIDENCE_PER_RATE + 5))
    vouchers = (_bought("a", many), _bought("n", (_line("9", "1", "5"),), date="2025-11-01"))
    concise = await _hsn(tmp_path, vouchers)
    rate = concise.rows[0].rates[0]
    assert concise.lines == MAX_EVIDENCE_PER_RATE + 5 and len(rate.evidence) == 3
    assert rate.evidence_total == MAX_EVIDENCE_PER_RATE + 5
    detailed = await _hsn(tmp_path, vouchers, format="detailed")
    evidence = detailed.rows[0].rates[0].evidence
    assert len(evidence) == MAX_EVIDENCE_PER_RATE == 20
    assert evidence[0].voucher_guid == "a" and evidence[0].ledger == KPS


async def test_hsn_counts_documents_without_stock_lines(tmp_path: Path) -> None:
    service = purchase("svc", "2025-10-06", KPS, "K/svc", "500", cgst="12.50", sgst="12.50")
    returned = purchase("ret", "2025-10-07", KPS, "K/ret", "100", credit_note=True)
    result = await _hsn(tmp_path, (_bought("a", (_line("10", "1", "5"),)), service, returned))
    assert result.documents_without_stock_lines == 2
    assert result.taxable_value_without_stock_lines.amount == "400.00"  # 500 less a 100 credit note
    assert result.taxable_value.amount == "10.00"


async def test_hsn_counts_stock_vouchers_it_cannot_read_and_keeps_unmastered_parties(tmp_path: Path) -> None:
    ghost = _bought("g", (_line("30", "7", "5"),))
    ghost = dataclasses.replace(
        ghost,
        party_ledger="Ghost Co",
        entries=tuple(
            Entry("Ghost Co" if e.ledger == KPS else e.ledger, e.amount, e.is_debit) for e in ghost.entries
        ),
    )
    unreadable = dataclasses.replace(
        ghost,
        guid="u",
        entries=tuple(Entry(f"Nowhere {i}", e.amount, e.is_debit) for i, e in enumerate(ghost.entries)),
    )
    result = await _hsn(tmp_path, (ghost, unreadable))
    assert [(r.hsn, r.taxable_value.amount) for r in result.rows] == [("7", "30.00")]
    assert result.stock_vouchers_not_read == 1


async def test_hsn_concise_rows_carry_up_to_three_evidence_lines(tmp_path: Path) -> None:
    lines = tuple(_line("1", "1", "5") for _ in range(5))
    rate = (await _hsn(tmp_path, (_bought("a", lines),))).rows[0].rates[0]
    assert len(rate.evidence) == 3 and rate.evidence_total == 5
    one = (await _hsn(tmp_path, (_bought("b", (_line("1", "2", "5"),)),))).rows[0].rates[0]
    assert len(one.evidence) == 1 and one.evidence[0].voucher_guid == "b"


async def test_hsn_pages(tmp_path: Path) -> None:
    lines = tuple(_line("1", str(1000 + i), "5") for i in range(7))
    first = await _hsn(tmp_path, (_bought("a", lines),), limit=5)
    assert len(first.rows) == 5 and first.page.total == 7 and first.lines == 7
    second = await _hsn(tmp_path, (_bought("a", lines),), limit=5, cursor=first.page.next_cursor)
    assert len(second.rows) == 2
