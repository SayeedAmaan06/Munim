"""The GST tools: ``gstin_validate``, ``gstr2b_reconcile`` and ``hsn_summary``.

The documents, arguments and run functions live here; the logic and the row models live in
``munim.gst``. ``gstr2b_reconcile`` and ``hsn_summary`` compute in a worker thread and keep the
computed result in ``munim.gst.cache.CACHE``, keyed by the snapshot's content hash and the
arguments that change the result, so later pages of one query do not compute again.

``gstr2b_reconcile`` does not check the recipient GSTIN in a GSTR-2B file (``data.gstin``)
against the books: v0.1's ``Books`` carries no company GSTIN. A file for another recipient is
reconciled like any other (``tests/gst/test_reconcile.py::test_the_recipient_gstin_is_not_checked``).
"""

from __future__ import annotations

import calendar
import datetime as dt
import json
from dataclasses import dataclass
from typing import Any, Final, Literal

import anyio.to_thread
from pydantic import Field

from munim.books import Books
from munim.errors import NOT_FOUND, MunimError
from munim.gst import files, reconcile_rows
from munim.gst.cache import CACHE
from munim.gst.documents import LedgerIndex
from munim.gst.files import Unreadable
from munim.gst.gstin import validate
from munim.gst.hsn import hsn_groups
from munim.gst.hsn_rows import HsnRow, hsn_row
from munim.gst.purchases import PurchaseDoc, Unreconcilable, purchase_documents
from munim.gst.reconcile import Pair, reconcile
from munim.gst.reconcile_rows import (
    CategoryTotal,
    ReconcileRow,
    UnreadableFile,
    UnreconcilableRow,
)
from munim.models import Limit, Model, Money, Page, PagedArgs, ToolDoc
from munim.protocols import Tool, ToolContext
from munim.util import money, paginate, total

T_GST = "tests/gst/test_tools.py"
T_RECON = "tests/gst/test_reconcile.py"
T_HSN = "tests/gst/test_hsn.py"
PERIOD_PATTERN: Final = r"^(19|20)[0-9]{2}-(0[1-9]|1[0-2])$"
PERIOD_MEANING: Final = "the month as YYYY-MM"
PAGE_PARAMS: Final = {
    "limit": "rows a page, 1 to 200",
    "cursor": "the previous page's next_cursor",
}


def _scope(*parts: str | None) -> str:
    return json.dumps(parts, ensure_ascii=False)


# --- gstin_validate ---------------------------------------------------------------------------

GSTIN_DOC = ToolDoc(
    name="gstin_validate",
    title="Validate a GSTIN",
    tier="read",
    purpose="Says whether a GSTIN is well formed and gives the state code and PAN it carries",
    use_when="you need to know if a supplier's or customer's GSTIN can be right",
    limits=(
        Limit(
            text="Checks the format and check character only, not whether the registration exists",
            test=f"{T_GST}::test_gstin_validate_checks_offline_and_only_the_form",
        ),
        Limit(
            text="Trims and upper-cases the input first and says whether that changed it",
            test="tests/gst/test_gstin.py::test_trimming_and_upper_casing_is_reported",
        ),
        Limit(
            text="Gives the two-digit state code, never a state name",
            test=f"{T_GST}::test_gstin_validate_gives_a_code_not_a_name",
        ),
    ),
    params={"gstin": "the GSTIN to check"},
)


class GstinValidateArgs(Model):
    gstin: str = Field(max_length=64)


class GstinValidateResult(Model):
    """Plain strings on purpose (ruling R26): the result holds only what the caller passed in, and
    aliasing it in masked mode would tell the caller whether a guessed GSTIN is in the books."""

    gstin: str
    input_changed: bool
    well_formed: bool
    problem: Literal["length", "format", "check character"] | None
    state_code: str | None
    pan: str | None


async def _gstin_validate(ctx: ToolContext, args: GstinValidateArgs) -> GstinValidateResult:
    check = validate(args.gstin)
    return GstinValidateResult(
        gstin=check.normalised,
        input_changed=check.input_changed,
        well_formed=check.well_formed,
        problem=check.problem,
        state_code=check.state_code,
        pan=check.pan,
    )


# --- periods ----------------------------------------------------------------------------------


def month_bounds(period: str) -> tuple[dt.date, dt.date]:
    year, month = int(period[:4]), int(period[5:])
    return dt.date(year, month, 1), dt.date(year, month, calendar.monthrange(year, month)[1])


def shift(period: str, months: int) -> str:
    index = int(period[:4]) * 12 + int(period[5:]) - 1 + months
    return f"{index // 12:04d}-{index % 12 + 1:02d}"


# --- gstr2b_reconcile -------------------------------------------------------------------------

RECONCILE_DOC = ToolDoc(
    name="gstr2b_reconcile",
    title="Reconcile purchases with GSTR-2B",
    tier="read",
    purpose="Sorts one month's supplier invoices and credit notes against GSTR-2B, with totals",
    use_when="you need purchases missing from GSTR-2B or differing from it",
    limits=(
        Limit(
            text=(
                "Reads Sundry Creditors vouchers with a purchase, expense or GST line "
                "and no bank or cash line"
            ),
            test=f"{T_RECON}::test_only_supplier_documents_of_the_month_are_read",
        ),
        Limit(
            text="Those lacking a GSTIN, reference or ledger master are listed apart, at most 50",
            test=f"{T_RECON}::test_vouchers_without_gstin_or_reference_are_listed_not_dropped",
        ),
        Limit(
            text="Matches GSTIN and number ignoring case and surrounding space only",
            test=f"{T_RECON}::test_matching_ignores_case_and_space_only",
        ),
        Limit(text="Amounts within Rs 1 agree", test=f"{T_RECON}::test_values_within_one_rupee_match"),
        Limit(
            text="A twin in an adjacent month is matched_other_period",
            test=f"{T_RECON}::test_a_twin_in_the_next_month_is_matched_other_period",
        ),
        Limit(
            text="Rejected documents stay rejected",
            test=f"{T_RECON}::test_a_rejected_document_is_reported_as_rejected_not_missing",
        ),
        Limit(
            text="Credit notes count negative in totals",
            test=f"{T_RECON}::test_credit_notes_count_negative_in_totals",
        ),
    ),
    params={
        "handle": "the snapshot handle",
        "period": PERIOD_MEANING,
        **PAGE_PARAMS,
        "format": "concise, or detailed with the tax split",
    },
)


class ReconcileArgs(PagedArgs):
    period: str = Field(pattern=PERIOD_PATTERN)


class ReconcileResult(Model):
    period: str
    rows: tuple[ReconcileRow, ...]
    totals: tuple[CategoryTotal, ...]
    page: Page
    unreconcilable_books_documents: tuple[UnreconcilableRow, ...]  # at most MAX_SIDE_ROWS
    unreconcilable_total: int
    unreadable_files: tuple[UnreadableFile, ...]  # at most MAX_SIDE_ROWS
    unreadable_total: int


@dataclass(frozen=True)
class Reconciled:
    """Everything a reconcile computes, before paging. Immutable, so it is cached and shared."""

    pairs: tuple[Pair, ...]
    totals: tuple[CategoryTotal, ...]
    unreconcilable: tuple[Unreconcilable, ...]
    unreadable: tuple[Unreadable, ...]


def _adjacent_books(books: Books, period: str, index: LedgerIndex) -> tuple[PurchaseDoc, ...]:
    before = purchase_documents(books, *month_bounds(shift(period, -1)), index).documents
    after = purchase_documents(books, *month_bounds(shift(period, 1)), index).documents
    return before + after


def compute_reconcile(books: Books, period: str) -> Reconciled:
    """The whole reconciliation of one month. CPU-bound: run it in a worker thread."""
    adjacent = (shift(period, -1), shift(period, 1))
    loaded = files.load(books, {period, *adjacent}, required=period)
    if period not in loaded.documents:
        raise MunimError(
            NOT_FOUND,
            f"The snapshot holds no readable GSTR-2B file for return period {period}.",
            "Put that month's GSTR-2B JSON file in the export folder's gstr2b directory "
            "and call books_open again.",
        )
    index = LedgerIndex.of(books)
    month = purchase_documents(books, *month_bounds(period), index)
    pairs = reconcile(
        month.documents,
        loaded.documents[period],
        other_books=_adjacent_books(books, period, index),
        other_gstr2b=[d for p in adjacent for d in loaded.documents.get(p, ())],
    )
    return Reconciled(pairs, reconcile_rows.totals(pairs), month.unreconcilable, loaded.unreadable)


async def _gstr2b_reconcile(ctx: ToolContext, args: ReconcileArgs) -> ReconcileResult:
    snapshot, books = ctx.require()
    key = (snapshot.content_hash, "gstr2b_reconcile", args.period)
    done = await anyio.to_thread.run_sync(
        lambda: CACHE.get_or_compute(key, lambda: compute_reconcile(books, args.period))
    )
    detailed = args.format == "detailed"
    scope = _scope("gstr2b_reconcile", snapshot.handle, args.period, args.format)
    page_pairs, page = paginate(done.pairs, args.limit, args.cursor, scope)
    return ReconcileResult(
        period=args.period,
        rows=tuple(reconcile_rows.row(p, detailed) for p in page_pairs),
        totals=done.totals,
        page=page,
        unreconcilable_books_documents=reconcile_rows.unreconcilable_rows(done.unreconcilable),
        unreconcilable_total=len(done.unreconcilable),
        unreadable_files=reconcile_rows.unreadable_rows(done.unreadable),
        unreadable_total=len(done.unreadable),
    )


# --- hsn_summary ------------------------------------------------------------------------------

HSN_DOC = ToolDoc(
    name="hsn_summary",
    title="HSN summary",
    tier="read",
    purpose="Totals one month's inventory lines by HSN code and flags codes with several GST rates",
    use_when="you need HSN-wise totals or inconsistent rates",
    limits=(
        Limit(
            text="Reads purchases by the reconcile rule unless side is sales",
            test=f"{T_HSN}::test_hsn_reads_one_side_only",
        ),
        Limit(text="Credit note lines are subtracted", test=f"{T_HSN}::test_hsn_subtracts_credit_note_lines"),
        Limit(
            text="Documents without stock lines count apart",
            test=f"{T_HSN}::test_hsn_counts_documents_without_stock_lines",
        ),
        Limit(
            text="Several rates under one code is a book pattern, not a ruling on the lawful rate",
            test=f"{T_HSN}::test_hsn_flags_a_code_with_two_rates",
        ),
        Limit(
            text="Quantity totals only when all lines share one unit",
            test=f"{T_HSN}::test_hsn_quantity_needs_one_unit",
        ),
        Limit(
            text="Lines without HSN share one row, hsn null",
            test=f"{T_HSN}::test_hsn_lines_without_a_code_get_their_own_row",
        ),
        Limit(
            text="Evidence: at most 3 lines per rate, 20 when detailed",
            test=f"{T_HSN}::test_hsn_reads_only_the_month_and_bounds_evidence",
        ),
    ),
    params={
        "handle": "the snapshot handle",
        "period": PERIOD_MEANING,
        "side": "purchases (default) or sales",
        **PAGE_PARAMS,
        "format": "concise or detailed",
    },
)


class HsnArgs(PagedArgs):
    period: str = Field(pattern=PERIOD_PATTERN)
    side: Literal["purchases", "sales"] = "purchases"


class HsnResult(Model):
    period: str
    side: Literal["purchases", "sales"]
    rows: tuple[HsnRow, ...]
    lines: int
    taxable_value: Money
    documents_without_stock_lines: int
    taxable_value_without_stock_lines: Money  # in no HSN row; credit notes negative
    stock_vouchers_not_read: int  # stock-line vouchers that are a GST document of neither side
    page: Page


async def _hsn_summary(ctx: ToolContext, args: HsnArgs) -> HsnResult:
    snapshot, books = ctx.require()
    key = (snapshot.content_hash, "hsn_summary", args.period, args.side)
    summary = await anyio.to_thread.run_sync(
        lambda: CACHE.get_or_compute(key, lambda: hsn_groups(books, *month_bounds(args.period), args.side))
    )
    groups = summary.groups
    scope = _scope("hsn_summary", snapshot.handle, args.period, args.side, args.format)
    page_groups, page = paginate(groups, args.limit, args.cursor, scope)
    return HsnResult(
        period=args.period,
        side=args.side,
        rows=tuple(hsn_row(g, args.format == "detailed") for g in page_groups),
        lines=sum(len(g.lines) for g in groups),
        taxable_value=money(total(g.taxable_value for g in groups)),
        documents_without_stock_lines=summary.without_stock_lines,
        taxable_value_without_stock_lines=money(summary.taxable_without_stock_lines),
        stock_vouchers_not_read=summary.stock_vouchers_not_read,
        page=page,
    )


TOOLS: tuple[Tool[Any, Any], ...] = (
    Tool(
        doc=GSTIN_DOC,
        args_model=GstinValidateArgs,
        result_model=GstinValidateResult,
        run=_gstin_validate,
        needs_snapshot=False,
        # Ruling R26: the result echoes only the caller's own input. Masking it would alias a GSTIN
        # the books know and pass through one they do not, telling the caller which is which.
        masks_result=False,
    ),
    Tool(doc=RECONCILE_DOC, args_model=ReconcileArgs, result_model=ReconcileResult, run=_gstr2b_reconcile),
    Tool(doc=HSN_DOC, args_model=HsnArgs, result_model=HsnResult, run=_hsn_summary),
)
