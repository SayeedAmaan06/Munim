"""The GST tools on the ACME books, against the answer A6 recorded in fixtures/acme/gst_expected.json."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from munim.tools.gst import HsnResult, ReconcileResult
from tests.gst.builders import run_tool
from tests.support import ACME, acme_books, context_for

EXPECTED: dict[str, Any] = json.loads((ACME / "gst_expected.json").read_text(encoding="utf-8"))
AMOUNTS = {"taxable_value": "taxable_value", "igst": "igst", "cgst": "cgst", "sgst": "sgst", "cess": "cess"}


async def _reconcile(tmp_path: Path) -> ReconcileResult:
    ctx = context_for(acme_books(), tmp_path)
    result: ReconcileResult = await run_tool(
        "gstr2b_reconcile", ctx, handle="h", period="2025-10", limit=200, format="detailed"
    )
    return result


async def test_acme_reconcile_equals_the_expected_answer_document_by_document(tmp_path: Path) -> None:
    result = await _reconcile(tmp_path)
    rows = {(r.gstr2b or r.books).number: r for r in result.rows}  # type: ignore[union-attr]
    expected = {e["document_number"]: e for e in EXPECTED["documents"]}
    assert set(rows) == set(expected)
    for number, want in expected.items():
        row = rows[number]
        assert row.category == want["category"], number
        assert row.supplier == want["supplier"] and row.supplier_gstin == want["supplier_gstin"]
        if want["books"] is not None:
            books = row.books
            assert books is not None and books.evidence.voucher_guid == want["books"]["voucher_guid"]
            assert books.amounts.value.amount == want["books"]["total"], number
            assert books.amounts.taxable_value.amount == want["books"]["taxable_value"], number
        if want["category"] == "mismatched":
            got = {d.field: d.amount.amount for d in row.differences if d.amount}  # type: ignore[union-attr]
            wanted = {AMOUNTS.get(k, "value"): v for k, v in want["differences"].items() if v != "0.00"}
            assert got == wanted, number
    counts = {t.category: t.documents for t in result.totals}
    assert {k: counts[k] for k in EXPECTED["counts"]} == EXPECTED["counts"]
    assert result.unreadable_files == ()


async def test_acme_hsn_inconsistency_is_found(tmp_path: Path) -> None:
    ctx = context_for(acme_books(), tmp_path)
    result: HsnResult = await run_tool("hsn_summary", ctx, handle="h", period="2025-10", limit=200)
    flagged = {
        r.hsn: sorted(rate.rate for rate in r.rates if rate.rate) for r in result.rows if r.rates_differ
    }
    want = {e["hsn"]: sorted(e["rates"]) for e in EXPECTED["hsn_inconsistencies"]}
    assert flagged == want
