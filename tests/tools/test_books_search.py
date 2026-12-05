"""ledger_search: which ledgers match this name or group?"""

from __future__ import annotations

from pathlib import Path

import pytest

from munim.errors import NOT_FOUND, MunimError
from tests.support import acme_books, context_for
from tests.tools.test_books_support import assert_limit_refused, big_context, call, every_row


async def test_search_matches_name_substring_ignoring_case(tmp_path: Path) -> None:
    ctx = context_for(acme_books(), tmp_path)
    result = await call("ledger_search", ctx, query="GANESH")
    names = [r.name for r in result.rows]
    assert names == ["Shree Ganesh Ent.", "Shri Ganesh Enterprises"]
    shri = result.rows[1]
    assert shri.parent == "Local Vendors"
    assert shri.primary_group == "Sundry Creditors"
    assert shri.pan == "AAACG1234F"
    assert shri.gstin == "29AAACG1234F1Z9"
    assert result.rows[0].gstin is None


async def test_search_group_filter_matches_any_ancestor(tmp_path: Path) -> None:
    ctx = context_for(acme_books(), tmp_path)
    under_local = await every_row("ledger_search", ctx, 200, group="local vendors")
    assert {r.name for r in under_local} == {
        "ABC Contractors",
        "Shree Ganesh Ent.",
        "Shri Ganesh Enterprises",
    }
    creditors = await every_row("ledger_search", ctx, 200, group="Sundry Creditors")
    names = {r.name for r in creditors}
    assert {"ABC Contractors", "Landlord", "Shri Ganesh Enterprises"} <= names
    assert "HDFC Bank" not in names
    direct = await every_row("ledger_search", ctx, 200, query="labour", group="Direct Expenses")
    assert [r.name for r in direct] == ["Labour Charges"]  # parent is Contract Work, under Direct Expenses


async def test_search_unknown_group_is_refused(tmp_path: Path) -> None:
    ctx = context_for(acme_books(), tmp_path)
    with pytest.raises(MunimError) as err:
        await call("ledger_search", ctx, group="No Such Group")
    assert err.value.code == NOT_FOUND
    assert err.value.fix


@pytest.mark.parametrize("page_size", [1, 3, 7, 200])
async def test_search_paging_returns_every_row_once(tmp_path: Path, page_size: int) -> None:
    ctx = context_for(acme_books(), tmp_path)
    everything = await call("ledger_search", ctx, limit=200)
    rows = await every_row("ledger_search", ctx, page_size)
    assert [r.name for r in rows] == [r.name for r in everything.rows]
    assert len({r.name for r in rows}) == len(rows) == everything.page.total


async def test_search_page_is_bounded(tmp_path: Path) -> None:
    ctx = big_context(tmp_path, count=10)
    result = await call("ledger_search", ctx, limit=2)
    assert len(result.rows) == 2
    assert result.page.truncated
    assert result.page.next_cursor is not None
    await assert_limit_refused("ledger_search", ctx)


async def test_search_cursor_survives_spelling_of_the_same_group(tmp_path: Path) -> None:
    ctx = context_for(acme_books(), tmp_path)
    first = await call("ledger_search", ctx, group="Sundry Creditors", limit=2)
    again = await call(
        "ledger_search", ctx, group=" sundry creditors ", limit=2, cursor=first.page.next_cursor
    )
    assert again.rows and again.rows[0].name not in {r.name for r in first.rows}


PARTY = "Shri Ganesh Enterprises"


async def test_masked_search_never_matches_a_party_by_partial_name(tmp_path: Path) -> None:
    ctx = context_for(acme_books(), tmp_path, privacy="masked")
    parties = {
        r.name for r in await every_row("ledger_search", ctx, 200) if r.primary_group == "Sundry Creditors"
    }
    assert PARTY in parties
    for name in parties:  # the reviewer's attack: grow a prefix one letter at a time
        for end in range(1, len(name)):
            rows = await every_row("ledger_search", ctx, 200, query=name[:end])
            assert not {r.name for r in rows} & parties, name[:end]
    assert [r.name for r in (await call("ledger_search", ctx, query="ganesh")).rows] == []


@pytest.mark.parametrize("query", [PARTY, "  shri   ganesh ENTERPRISES "])
async def test_masked_search_matches_a_party_by_exact_full_name(tmp_path: Path, query: str) -> None:
    ctx = context_for(acme_books(), tmp_path, privacy="masked")
    result = await call("ledger_search", ctx, query=query)
    assert [r.name for r in result.rows] == [PARTY]


async def test_masked_search_keeps_substring_for_other_ledgers_and_group_listing(tmp_path: Path) -> None:
    ctx = context_for(acme_books(), tmp_path, privacy="masked")
    charges = await every_row("ledger_search", ctx, 200, query="charges")
    assert {"Labour Charges", "Job Work Charges", "Freight Charges"} <= {r.name for r in charges}
    local = await every_row("ledger_search", ctx, 200, group="Local Vendors")
    assert {r.name for r in local} == {"ABC Contractors", "Shree Ganesh Ent.", PARTY}


async def test_full_search_still_matches_parties_by_substring(tmp_path: Path) -> None:
    ctx = context_for(acme_books(), tmp_path, privacy="full")
    result = await call("ledger_search", ctx, query="ganesh")
    assert [r.name for r in result.rows] == ["Shree Ganesh Ent.", PARTY]


async def test_search_cursor_is_refused_by_another_query(tmp_path: Path) -> None:
    ctx = context_for(acme_books(), tmp_path)
    first = await call("ledger_search", ctx, query="a", limit=1)
    assert first.page.next_cursor is not None
    with pytest.raises(MunimError, match="cursor"):
        await call("ledger_search", ctx, query="b", limit=1, cursor=first.page.next_cursor)
