from __future__ import annotations

import shutil
from dataclasses import replace
from datetime import date
from pathlib import Path

import pytest
from pydantic import ValidationError

from munim import docs
from munim.books import Books
from munim.constants import MAX_DESCRIPTION_WORDS
from munim.errors import BAD_INPUT, SOURCE_INVALID, SOURCE_UNAVAILABLE, MunimError
from munim.models import Snapshot
from munim.protocols import Settings, ToolContext
from munim.sources import tool as books_open
from munim.sources.files import MAX_FILE_BYTES
from munim.sources.snapshot import get
from munim.sources.tool import DOC, TOOLS, BooksOpenArgs
from tests.support import ACME, ACME_COMPANY, ACME_FY, FIXTURES, REPO


def _ctx(tmp_path: Path, *, allow_tally: bool = False, roots: tuple[Path, ...] = (FIXTURES,)) -> ToolContext:
    settings = Settings(
        state_dir=tmp_path / "state",
        books_roots=roots,
        allow_tally=allow_tally,
        tally_url="http://127.0.0.1:9123",
    )
    return ToolContext(settings=settings)


async def _call(ctx: ToolContext, **args: object) -> Snapshot:
    (tool,) = TOOLS
    result = await tool.run(ctx, tool.args_model.model_validate(args))
    assert isinstance(result, Snapshot)
    return result


async def _refused(ctx: ToolContext, **args: object) -> MunimError:
    with pytest.raises(MunimError) as info:
        await _call(ctx, **args)
    return info.value


def test_the_tool_is_books_open_without_a_snapshot() -> None:
    (tool,) = TOOLS
    assert tool.doc.name == "books_open" and tool.needs_snapshot is False
    assert tool.result_model is Snapshot
    assert set(DOC.params) == set(BooksOpenArgs.model_fields)
    assert docs.word_count(docs.render(DOC)) <= MAX_DESCRIPTION_WORDS - 10  # a margin for later edits
    for limit in DOC.limits:
        assert (REPO / limit.test.split("::")[0]).is_file()
    assert MAX_FILE_BYTES == 256 * 1024 * 1024  # the figure DOC states


async def test_books_open_on_acme_returns_the_company_year_and_a_handle(tmp_path: Path) -> None:
    ctx = _ctx(tmp_path)
    snap = await _call(ctx, source="files", path=str(ACME), company=ACME_COMPANY, financial_year=ACME_FY)
    assert snap.company == "Acme Traders" and snap.financial_year == "2025-26"
    assert snap.source == "files" and snap.sync_point is None
    assert snap.handle.startswith("bk1-2025-26-")
    stored, books = get(snap.handle, ctx.settings)
    assert stored == snap and books.company == "Acme Traders"


async def test_without_a_company_the_folder_name_is_used(tmp_path: Path) -> None:
    snap = await _call(_ctx(tmp_path), source="files", path=str(ACME), financial_year=ACME_FY)
    assert snap.company == "acme"


async def test_a_folder_outside_the_roots_is_refused(tmp_path: Path) -> None:
    outside = tmp_path / "books"
    shutil.copytree(ACME, outside)
    err = await _refused(_ctx(tmp_path), source="files", path=str(outside), financial_year=ACME_FY)
    assert err.code == SOURCE_INVALID
    err = await _refused(
        _ctx(tmp_path), source="files", path=str(FIXTURES / ".." / "src"), financial_year=ACME_FY
    )
    assert err.code == SOURCE_INVALID
    assert not (tmp_path / "state" / "snapshots").exists()


async def test_tally_is_read_only_when_allowed_and_at_the_configured_url(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    err = await _refused(_ctx(tmp_path), source="tally", company="Acme", financial_year=ACME_FY)
    assert err.code == SOURCE_UNAVAILABLE and "allow_tally" in err.fix

    made: list[tuple[str, str, date, date]] = []

    class FakeTally:
        kind = "tally"

        def __init__(self, url: str, company: str, start: date, end: date) -> None:
            made.append((url, company, start, end))

        def load(self) -> Books:
            return Books(company="Acme", groups=(), ledgers=(), vouchers=())

        def sync_point(self) -> str | None:
            return "AltMstId=1;AltVchId=1"

    monkeypatch.setattr(books_open, "TallySource", FakeTally)
    snap = await _call(
        _ctx(tmp_path, allow_tally=True), source="tally", company=" Acme ", financial_year="2025-26"
    )
    assert made == [("http://127.0.0.1:9123", "Acme", date(2025, 2, 1), date(2027, 3, 31))]
    assert snap.source == "tally" and snap.sync_point == "AltMstId=1;AltVchId=1"
    with pytest.raises(ValidationError):
        BooksOpenArgs.model_validate(
            {"source": "tally", "company": "Acme", "financial_year": ACME_FY, "url": "http://evil:80"}
        )


async def test_a_bad_configured_tally_url_is_a_munim_error(tmp_path: Path) -> None:
    ctx = _ctx(tmp_path, allow_tally=True)
    ctx = ToolContext(settings=replace(ctx.settings, tally_url="ftp://127.0.0.1:9000"))
    err = await _refused(ctx, source="tally", company="Acme", financial_year=ACME_FY)
    assert err.code == SOURCE_UNAVAILABLE and "tally_url" in err.fix


async def test_a_path_with_a_nul_byte_is_a_munim_error(tmp_path: Path) -> None:
    err = await _refused(_ctx(tmp_path), source="files", path="acme\x00", financial_year=ACME_FY)
    assert err.code == SOURCE_INVALID


@pytest.mark.parametrize(
    "args",
    [
        {"source": "tally", "financial_year": ACME_FY},
        {"source": "tally", "company": "  ", "financial_year": ACME_FY},
        {"source": "tally", "company": "Acme", "path": "x", "financial_year": ACME_FY},
        {"source": "files", "financial_year": ACME_FY},
        {"source": "files", "path": str(ACME), "financial_year": "2025-27"},
    ],
)
async def test_missing_or_wrong_arguments_are_bad_input(tmp_path: Path, args: dict[str, object]) -> None:
    err = await _refused(_ctx(tmp_path, allow_tally=True), **args)
    assert err.code == BAD_INPUT


@pytest.mark.parametrize(
    "args",
    [
        {"source": "ftp", "path": "x", "financial_year": ACME_FY},
        {"source": "files", "path": "x", "financial_year": "25-26"},
        {"source": "files", "path": "", "financial_year": ACME_FY},
    ],
)
def test_malformed_arguments_fail_validation(args: dict[str, object]) -> None:
    with pytest.raises(ValidationError):
        BooksOpenArgs.model_validate(args)
