"""The two TDS audit tools, on the private tdscheck engine.

tdscheck is imported lazily. Where it is not installed, ``TOOLS`` is empty and the other tools
still load. The engine runs in a worker thread, in a temporary folder of its own that is removed
before a tool returns (see ``_audit_engine``). Its result is cached in process by the snapshot's
content hash, the financial year and ``as_of``, so paging does not rerun it.
"""

from __future__ import annotations

import asyncio
import datetime as dt
import importlib
import logging
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any

from munim.books import fy_bounds
from munim.errors import BAD_INPUT, NOT_FOUND, MunimError
from munim.models import BookText, Limit, Model, Money, Page, PagedArgs, Snapshot, ToolDoc
from munim.protocols import Tool, ToolContext
from munim.tools._audit_engine import Engine, EngineItem, EngineRun, RunCache, run_engine
from munim.tools._audit_map import AuditFinding, BooksIndex, KindTotal, kind_totals, to_finding
from munim.util import money, paginate, total

log = logging.getLogger("munim.tools.audit")

MAX_WARNINGS = 20  # ruling R20: no list in a result is unbounded
MAX_UNVERIFIED_RULES = 20

_T = "tests/tools/test_audit.py::"

_LEADS = Limit(
    text="Findings are leads for a chartered accountant to check, not advice",
    test=_T + "test_explanation_is_the_engine_note_only",
)
_KEYWORDS = Limit(
    text="Keyword classification only, no network call; items awaiting review are counted",
    test=_T + "test_run_uses_keyword_classifier_no_llm_and_removes_its_temp_folder",
)
_UNVERIFIED = Limit(
    text="unverified_rule marks rows resting on an unverified rule",
    test=_T + "test_unverified_rule_row_sets_the_flag",
)
_BY_DATE = Limit(
    text="Rules follow voucher dates, not today",
    test=_T + "test_rules_follow_the_finding_year_not_as_of",
)
_PAGE = Limit(
    text="At most 200 rows a call, 3 evidence vouchers each (20 detailed)",
    test=_T + "test_no_list_in_a_result_exceeds_its_cap",
)

_PARAMS = {
    "handle": "From books_open",
    "as_of": "Check date; default: the last voucher date or the year end, whichever is later",
    "limit": "Rows a page, default 50",
    "cursor": "From the previous page",
    "format": "concise, or detailed with the engine's figures",
}

EXCEPTIONS_DOC = ToolDoc(
    name="tds_exceptions",
    title="TDS exceptions",
    tier="read",
    purpose="TDS not deducted, short deducted, or deducted or deposited late: tax-audit clause 34 "
    "leads from the tdscheck engine, with vouchers",
    use_when="Checking TDS for the snapshot's financial year",
    limits=(_LEADS, _KEYWORDS, _UNVERIFIED, _BY_DATE, _PAGE),
    params=_PARAMS,
)

DISALLOWANCE_DOC = ToolDoc(
    name="tds_disallowance",
    title="TDS disallowance",
    tier="read",
    purpose="Expenses that may be disallowed under clause 21(b): TDS not deducted, or not deposited "
    "by the return due date, from the tdscheck engine",
    use_when="Preparing clause 21(b) of the tax audit report",
    limits=(_LEADS, _KEYWORDS, _UNVERIFIED, _BY_DATE, _PAGE),
    params=_PARAMS,
)


class TdsArgs(PagedArgs):
    as_of: dt.date | None = None


class TdsExceptionsResult(Model):
    findings: tuple[AuditFinding, ...]
    page: Page
    totals: tuple[KindTotal, ...]
    as_of: dt.date
    awaiting_review: int
    warnings: tuple[BookText, ...]  # the first MAX_WARNINGS of the engine's warnings
    warnings_total: int
    unverified_rules: tuple[str, ...]  # the first MAX_UNVERIFIED_RULES
    unverified_rules_total: int


class TdsDisallowanceResult(TdsExceptionsResult):
    total_disallowed: Money


def resolve_as_of(snapshot: Snapshot, as_of: dt.date | None) -> dt.date:
    """The given date, or the snapshot's last voucher date, or the year end if that is later."""
    start, end = fy_bounds(snapshot.financial_year)
    if as_of is None:
        return max(snapshot.loaded_to, end)
    if as_of < start:
        raise MunimError(
            BAD_INPUT,
            "as_of is before the financial year of the snapshot.",
            f"Pass an as_of on or after {start.isoformat()}, or leave it out.",
        )
    return as_of


async def _in_thread(work: Callable[[], EngineRun]) -> EngineRun:
    """Run ``work`` in a worker thread. If the call is cancelled, wait for the thread to finish
    (and remove its folder) before the cancellation goes on."""
    task = asyncio.ensure_future(asyncio.to_thread(work))
    try:
        return await asyncio.shield(task)
    except asyncio.CancelledError:
        await asyncio.wait({task})
        if not task.cancelled() and task.exception() is not None:
            log.warning("the TDS engine failed after its call was cancelled")
        raise


@dataclass(frozen=True)
class _Page:
    run: EngineRun
    items: tuple[EngineItem, ...]
    rows: tuple[AuditFinding, ...]
    page: Page
    as_of: dt.date


class _Runner:
    """Runs the engine once per (content hash, year, as_of) and serves pages from that run."""

    def __init__(self, engine: Engine) -> None:
        self._engine = engine
        self._cache = RunCache()

    async def page(self, ctx: ToolContext, args: TdsArgs, name: str, disallowances: bool) -> _Page:
        snapshot, books = ctx.require()
        as_of = resolve_as_of(snapshot, args.as_of)
        fy = snapshot.financial_year
        key = (snapshot.content_hash, fy, as_of)
        run = await _in_thread(
            lambda: self._cache.get_or_run(key, lambda: run_engine(self._engine, books, fy, as_of))
        )
        items = run.disallowances if disallowances else run.findings
        page_items, page = paginate(items, args.limit, args.cursor, f"{name}|{snapshot.handle}|{as_of}")
        index = BooksIndex.of(books)
        rows = tuple(to_finding(i, index, args.format == "detailed") for i in page_items)
        return _Page(run, items, rows, page, as_of)

    async def exceptions(self, ctx: ToolContext, args: TdsArgs) -> TdsExceptionsResult:
        p = await self.page(ctx, args, EXCEPTIONS_DOC.name, disallowances=False)
        return TdsExceptionsResult(
            findings=p.rows,
            page=p.page,
            totals=kind_totals(p.items),
            as_of=p.as_of,
            awaiting_review=p.run.awaiting_review,
            warnings=p.run.warnings[:MAX_WARNINGS],
            warnings_total=len(p.run.warnings),
            unverified_rules=p.run.unverified_rules[:MAX_UNVERIFIED_RULES],
            unverified_rules_total=len(p.run.unverified_rules),
        )

    async def disallowance(self, ctx: ToolContext, args: TdsArgs) -> TdsDisallowanceResult:
        p = await self.page(ctx, args, DISALLOWANCE_DOC.name, disallowances=True)
        return TdsDisallowanceResult(
            findings=p.rows,
            page=p.page,
            totals=kind_totals(p.items),
            as_of=p.as_of,
            awaiting_review=p.run.awaiting_review,
            warnings=p.run.warnings[:MAX_WARNINGS],
            warnings_total=len(p.run.warnings),
            unverified_rules=p.run.unverified_rules[:MAX_UNVERIFIED_RULES],
            unverified_rules_total=len(p.run.unverified_rules),
            total_disallowed=money(total(i.amount for i in p.items)),
        )


def make_tools(engine: Engine) -> tuple[Tool[Any, Any], ...]:
    runner = _Runner(engine)
    exceptions: Callable[[ToolContext, TdsArgs], Awaitable[TdsExceptionsResult]] = runner.exceptions
    disallowance: Callable[[ToolContext, TdsArgs], Awaitable[TdsDisallowanceResult]] = runner.disallowance
    return (
        Tool(doc=EXCEPTIONS_DOC, args_model=TdsArgs, result_model=TdsExceptionsResult, run=exceptions),
        Tool(doc=DISALLOWANCE_DOC, args_model=TdsArgs, result_model=TdsDisallowanceResult, run=disallowance),
    )


def load_engine() -> Engine | None:
    """tdscheck's engine, or None when tdscheck is not installed. Any other import error is raised."""
    try:
        module = importlib.import_module("munim.tools._audit_tdscheck")
    except ModuleNotFoundError as exc:
        if (exc.name or "").split(".")[0] != "tdscheck":
            raise
        log.debug("tdscheck is not installed: the TDS audit tools are absent")
        return None
    engine: Engine = module.load()
    return engine


def tools_for(engine: Engine | None) -> tuple[Tool[Any, Any], ...]:
    return () if engine is None else make_tools(engine)


async def _engine_absent(ctx: ToolContext, args: TdsArgs) -> TdsDisallowanceResult:
    raise MunimError(
        NOT_FOUND,
        "The TDS audit tools are not available on this server.",
        "Install the tdscheck engine in the server's Python environment, then restart the server.",
    )


def offline_tools_for(engine: Engine | None) -> tuple[Tool[Any, Any], ...]:
    """The two tools with their real docs and models; without an engine, running one fails."""
    if engine is not None:
        return make_tools(engine)
    return (
        Tool(doc=EXCEPTIONS_DOC, args_model=TdsArgs, result_model=TdsExceptionsResult, run=_engine_absent),
        Tool(
            doc=DISALLOWANCE_DOC, args_model=TdsArgs, result_model=TdsDisallowanceResult, run=_engine_absent
        ),
    )


_ENGINE = load_engine()
TOOLS: tuple[Tool[Any, Any], ...] = tools_for(_ENGINE)


def offline_tools() -> tuple[Tool[Any, Any], ...]:
    """The audit tools' docs, argument and result models, the same whether or not tdscheck is
    installed, for the description lint and lock. ``TOOLS`` stays empty without the engine."""
    return TOOLS or offline_tools_for(None)
