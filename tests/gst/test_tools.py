"""gstin_validate, and the rules every GST tool's documentation and code must keep."""

from __future__ import annotations

import ast
import builtins
import io
import socket
from pathlib import Path
from typing import Any

import pytest

from munim import docs
from munim.constants import MAX_DESCRIPTION_WORDS
from munim.gst.reconcile_rows import MAX_SIDE_ROWS
from munim.models import Sensitive
from munim.protocols import Settings, ToolContext
from munim.tools import gst
from munim.tools.gst import GstinValidateResult
from tests.gst.builders import books, gstr2b_document, run_tool, twelve_case_vouchers
from tests.support import REPO, context_for

# --- gstin_validate ---------------------------------------------------------------------------


def _blocked(*_: object, **__: object) -> None:
    raise AssertionError("a tool touched the disk or the network")


def _block_io(monkeypatch: pytest.MonkeyPatch) -> None:
    """Fail any file open or socket the code under test makes. Called inside the test body, after
    the event loop has made its own sockets."""
    monkeypatch.setattr(builtins, "open", _blocked)
    monkeypatch.setattr(io, "open", _blocked)
    # The event loop wakes from a worker thread through a socket it already holds, so sockets
    # themselves stay; any outgoing connection fails.
    monkeypatch.setattr(socket.socket, "connect", _blocked)
    monkeypatch.setattr(socket.socket, "connect_ex", _blocked)
    monkeypatch.setattr(socket, "create_connection", _blocked)
    monkeypatch.setattr(socket, "getaddrinfo", _blocked)


async def test_gstin_validate_checks_offline_and_only_the_form(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _block_io(monkeypatch)
    (tool,) = [t for t in gst.TOOLS if t.doc.name == "gstin_validate"]
    assert tool.needs_snapshot is False and set(tool.args_model.model_fields) == {"gstin"}
    ctx = ToolContext(settings=Settings(state_dir=tmp_path / "none"))
    # A synthetic PAN (ZZ...) that no register holds: accepted, because only the form is checked.
    made_up: GstinValidateResult = await run_tool("gstin_validate", ctx, gstin="29ZZKPS0002B1Z3")
    assert made_up.well_formed and made_up.pan == "ZZKPS0002B"
    wrong_check: GstinValidateResult = await run_tool("gstin_validate", ctx, gstin="29ZZKPS0002B1Z4")
    assert not wrong_check.well_formed and wrong_check.problem == "check character"
    bad_form: GstinValidateResult = await run_tool("gstin_validate", ctx, gstin="29ZZKPS0002B0Z3")
    assert bad_form.problem == "format"
    assert not (tmp_path / "none").exists()


async def test_gstin_validate_gives_a_code_not_a_name(tmp_path: Path) -> None:
    ctx = ToolContext(settings=Settings(state_dir=tmp_path))
    result: GstinValidateResult = await run_tool("gstin_validate", ctx, gstin=" 06zznls0006f1z4")
    assert result.state_code == "06" and result.input_changed and result.gstin == "06ZZNLS0006F1Z4"
    assert set(GstinValidateResult.model_fields) == {
        "gstin",
        "input_changed",
        "well_formed",
        "problem",
        "state_code",
        "pan",
    }


# --- no disk, no network ----------------------------------------------------------------------


async def test_the_tools_never_touch_disk_or_network(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    ctx = context_for(books(twelve_case_vouchers(), (gstr2b_document(),)), tmp_path)
    _block_io(monkeypatch)
    await run_tool("gstr2b_reconcile", ctx, handle="h", period="2025-10")
    await run_tool("hsn_summary", ctx, handle="h", period="2025-10")
    await run_tool("gstin_validate", ctx, gstin="29ZZKPS0002B1Z3")


# --- the tool docs ----------------------------------------------------------------------------


@pytest.mark.parametrize("tool", gst.TOOLS, ids=lambda t: t.doc.name)
def test_each_description_is_120_words_or_fewer(tool: Any) -> None:
    assert docs.word_count(docs.render(tool.doc)) <= MAX_DESCRIPTION_WORDS


@pytest.mark.parametrize("tool", gst.TOOLS, ids=lambda t: t.doc.name)
def test_every_parameter_has_a_meaning(tool: Any) -> None:
    assert set(tool.doc.params) == set(tool.args_model.model_fields)


def test_gstin_validate_is_not_masked_and_its_result_is_plain() -> None:
    masking = {t.doc.name: t.masks_result for t in gst.TOOLS}
    assert masking == {"gstin_validate": False, "gstr2b_reconcile": True, "hsn_summary": True}
    for field in GstinValidateResult.model_fields.values():
        assert not any(isinstance(m, Sensitive) for m in field.metadata)


def _test_names(path: Path) -> set[str]:
    tree = ast.parse(path.read_text(encoding="utf-8"))
    return {n.name for n in ast.walk(tree) if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))}


@pytest.mark.parametrize("tool", gst.TOOLS, ids=lambda t: t.doc.name)
def test_every_limit_names_a_test_that_exists(tool: Any) -> None:
    for limit in tool.doc.limits:
        file, name = limit.test.split("::")
        path = REPO / file
        assert path.is_file(), limit.test
        assert name.startswith("test_") and name in _test_names(path), limit.test


def test_the_side_list_cap_in_the_doc_is_the_code_constant() -> None:
    assert MAX_SIDE_ROWS == 50
    assert any("at most 50" in limit.text for limit in gst.RECONCILE_DOC.limits)


@pytest.mark.parametrize(
    "path",
    [*sorted((REPO / "src" / "munim" / "gst").glob("*.py")), REPO / "src" / "munim" / "tools" / "gst.py"],
)
def test_every_gst_source_file_is_under_400_lines(path: Path) -> None:
    assert len(path.read_text(encoding="utf-8").splitlines()) < 400
