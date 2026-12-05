"""The five books tools: their docs are complete, short, and name tests that exist."""

from __future__ import annotations

import ast
from pathlib import Path
from typing import Any

import pytest

from munim import docs
from munim.constants import MAX_DESCRIPTION_WORDS
from munim.protocols import Tool
from munim.tools.books import TOOLS
from tests.support import REPO

NAMES = ("ledger_search", "ledger_statement", "voucher_get", "trial_balance", "vendor_payments")


def test_books_exports_exactly_the_five_tools() -> None:
    assert tuple(t.doc.name for t in TOOLS) == NAMES


@pytest.mark.parametrize("tool", TOOLS, ids=lambda t: t.doc.name)
def test_doc_is_short_and_covers_every_parameter(tool: Tool[Any, Any]) -> None:
    assert docs.word_count(docs.render(tool.doc)) <= MAX_DESCRIPTION_WORDS
    assert set(tool.doc.params) == set(tool.args_model.model_fields)


def _test_names(path: Path) -> set[str]:
    tree = ast.parse(path.read_text(encoding="utf-8"))
    return {n.name for n in tree.body if isinstance(n, ast.FunctionDef | ast.AsyncFunctionDef)}


@pytest.mark.parametrize("tool", TOOLS, ids=lambda t: t.doc.name)
def test_every_limit_names_a_test_that_exists(tool: Tool[Any, Any]) -> None:
    for limit in tool.doc.limits:
        file, _, name = limit.test.partition("::")
        assert file.startswith("tests/tools/test_books")
        assert name.split("[")[0] in _test_names(REPO / file), limit.test
