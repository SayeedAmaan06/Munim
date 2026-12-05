"""Fake tools and a fake repository for the lint's tests. Nothing here touches the real tools."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from munim.models import Limit, Model, SnapshotArgs, ToolDoc
from munim.protocols import Tool, ToolContext

LIMIT_FILE = "tests/test_fake_limits.py"
LIMIT_TEST = f"{LIMIT_FILE}::test_bounded"

FAKE_TESTS = """
import pytest


def test_bounded():
    assert True


def test_fails():
    assert False


def test_skipped():
    pytest.skip("not here")


@pytest.mark.parametrize("n", [1, 2])
def test_param(n):
    assert n > 0


def helper_not_test():
    return 1


class Helper:
    def test_in_helper(self):
        assert True


class TestGroup:
    def test_inside(self):
        assert True

    class TestInner:
        def test_deep(self):
            assert True
"""


class FakeArgs(SnapshotArgs):
    query: str


class FakeResult(Model):
    count: int


async def _run(ctx: ToolContext, args: FakeArgs) -> FakeResult:
    return FakeResult(count=0)


def make_doc(**changes: Any) -> ToolDoc:
    """A complete doc for a fake ``ledger_search``; ``changes`` replace fields without validation."""
    fields: dict[str, Any] = {
        "name": "ledger_search",
        "title": "Search ledgers",
        "tier": "read",
        "purpose": "Finds ledgers whose name contains the query, with their group and closing balance",
        "use_when": "Looking up a ledger before asking for its statement",
        "limits": (Limit(text="Returns at most 200 rows a call", test=LIMIT_TEST),),
        "params": {"handle": "From books_open", "query": "Text to find in ledger names"},
    }
    fields.update(changes)
    return ToolDoc.model_construct(**fields)


def make_tool(**changes: Any) -> Tool[Any, Any]:
    return Tool(doc=make_doc(**changes), args_model=FakeArgs, result_model=FakeResult, run=_run)


def fake_root(tmp_path: Path) -> Path:
    """A repository holding one test file with passing, failing and skipped tests."""
    (tmp_path / "tests").mkdir(exist_ok=True)
    (tmp_path / LIMIT_FILE).write_text(FAKE_TESTS, encoding="utf-8", newline="\n")
    return tmp_path
