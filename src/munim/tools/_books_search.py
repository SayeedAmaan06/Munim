"""ledger_search: which ledgers match this name or group?"""

from __future__ import annotations

import asyncio
from collections.abc import Sequence

from pydantic import Field

from munim.books import PARTY_GROUPS, PREDEFINED_GROUPS, Books, Group, Ledger
from munim.errors import NOT_FOUND, MunimError
from munim.models import Gstin, LedgerName, Limit, Model, Page, PagedArgs, Pan, Snapshot, ToolDoc
from munim.protocols import Tool, ToolContext
from munim.tools._books_common import (
    CURSOR_DOC,
    HANDLE_DOC,
    LIMIT_DOC,
    normalise_name,
    primary_groups,
    scope,
)
from munim.util import paginate

_TESTS = "tests/tools/test_books_search.py::"

DOC = ToolDoc(
    name="ledger_search",
    title="Search ledgers",
    tier="read",
    purpose="Finds ledgers by name or group, with each one's parent, primary group, PAN and GSTIN.",
    use_when="You need a ledger's exact name, or the ledgers under a group.",
    limits=(
        Limit(
            text="At most 200 rows a call; follow next_cursor for more",
            test=_TESTS + "test_search_page_is_bounded",
        ),
        Limit(text="An unknown group is refused", test=_TESTS + "test_search_unknown_group_is_refused"),
        Limit(
            text="In masked mode a party ledger matches only its exact full name",
            test=_TESTS + "test_masked_search_never_matches_a_party_by_partial_name",
        ),
    ),
    params={
        "handle": HANDLE_DOC,
        "query": "Text the ledger name contains, ignoring case; empty matches all",
        "group": "A group name; matches ledgers under it at any depth",
        "limit": LIMIT_DOC,
        "cursor": CURSOR_DOC,
        "format": "concise or detailed; both give the same fields here",
    },
)


class LedgerSearchArgs(PagedArgs):
    query: str = Field(default="", max_length=200)
    group: str | None = Field(default=None, min_length=1, max_length=200)


class LedgerRow(Model):
    name: LedgerName
    parent: str
    primary_group: str
    pan: Pan | None
    gstin: Gstin | None


class LedgerSearchResult(Model):
    rows: tuple[LedgerRow, ...]
    page: Page


def _ancestors(ledger: Ledger, parents: dict[str, str]) -> set[str]:
    """The case-folded names of every group above the ledger."""
    out: set[str] = set()
    name = ledger.parent.strip()
    while name and name.casefold() not in out:
        out.add(name.casefold())
        name = parents.get(name.casefold(), "").strip()
    return out


def _check_group(group: str, groups: Sequence[Group]) -> None:
    known = {g.name.casefold() for g in groups} | {g.casefold() for g in PREDEFINED_GROUPS}
    if group.strip().casefold() not in known:
        raise MunimError(
            NOT_FOUND,
            "No group has this name.",
            "Pass a group name from the books, such as Sundry Creditors, or leave group empty.",
        )


def _row(ledger: Ledger, group: str) -> LedgerRow:
    return LedgerRow(
        name=ledger.name, parent=ledger.parent, primary_group=group, pan=ledger.pan, gstin=ledger.gstin
    )


def _name_matches(name: str, query: str, exact_only: bool) -> bool:
    """Substring match ignoring case; a hidden party matches only its whole name (ruling R25)."""
    needle = normalise_name(query)
    if not needle:
        return True
    if exact_only:
        return normalise_name(name) == needle
    return query.casefold() in name.casefold()


def _matches(books: Books, query: str, wanted: str | None, masked: bool) -> list[LedgerRow]:
    parents = {g.name.casefold(): g.parent for g in books.groups}
    groups = primary_groups(books)
    rows = []
    for ledger in sorted(books.ledgers, key=lambda x: (x.name.casefold(), x.name)):
        group = groups[ledger.name]
        if not _name_matches(ledger.name, query, masked and group in PARTY_GROUPS):
            continue
        if wanted is None or wanted in _ancestors(ledger, parents) | {group.casefold()}:
            rows.append(_row(ledger, group))
    return rows


def _answer(snapshot: Snapshot, books: Books, args: LedgerSearchArgs, masked: bool) -> LedgerSearchResult:
    if args.group is not None:
        _check_group(args.group, books.groups)
    wanted = args.group.strip().casefold() if args.group else None
    rows = _matches(books, args.query, wanted, masked)
    key = scope(DOC.name, snapshot.handle, args.query.casefold(), wanted, "masked" if masked else "full")
    page_rows, page = paginate(rows, args.limit, args.cursor, key)
    return LedgerSearchResult(rows=page_rows, page=page)


async def _run(ctx: ToolContext, args: LedgerSearchArgs) -> LedgerSearchResult:
    snapshot, books = ctx.require()
    # The one place a books tool reads the privacy setting: it narrows matching, never masks.
    masked = ctx.settings.privacy == "masked"
    return await asyncio.to_thread(_answer, snapshot, books, args, masked)


TOOL: Tool[LedgerSearchArgs, LedgerSearchResult] = Tool(
    doc=DOC, args_model=LedgerSearchArgs, result_model=LedgerSearchResult, run=_run
)
