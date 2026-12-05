"""The ``books_open`` tool: read a company's books once into a snapshot and return its handle."""

from __future__ import annotations

import asyncio
from typing import Any, Literal

from pydantic import Field

from munim.errors import BAD_INPUT, SOURCE_UNAVAILABLE, MunimError
from munim.models import Company, Limit, Model, Snapshot, ToolDoc
from munim.protocols import Settings, Source, Tool, ToolContext
from munim.sources.files import FolderSource
from munim.sources.snapshot import books_window, open_books
from munim.sources.tally import TallySource

DOC = ToolDoc(
    name="books_open",
    title="Open books",
    tier="read",
    purpose=(
        "Reads one company's books for a financial year, from an export folder or live TallyPrime, "
        "into a fixed snapshot; returns its handle, company, year and counts"
    ),
    use_when="you need a handle for any other tool, or the books may have changed",
    limits=(
        Limit(
            text="Reads only folders inside the server's books roots",
            test="tests/sources/test_tool.py::test_a_folder_outside_the_roots_is_refused",
        ),
        Limit(
            text="Reads live Tally only when the server allows it, at the server's own address",
            test="tests/sources/test_tool.py::test_tally_is_read_only_when_allowed_and_at_the_configured_url",
        ),
        Limit(
            text="Sends Tally export requests only",
            test="tests/sources/test_tally.py::test_every_request_sent_to_tally_is_an_export_and_nothing_else",
        ),
        Limit(
            text="Refuses any export file over 256 MiB",
            test="tests/sources/test_files.py::test_an_oversized_file_is_refused_by_name",
        ),
    ),
    params={
        "source": "files for an export folder, tally for live TallyPrime",
        "path": "the export folder, for files",
        "company": "the company name; required for tally, else the folder name",
        "financial_year": "the year like 2025-26",
    },
)

_MAX_PATH = 4096
_MAX_COMPANY = 200


class BooksOpenArgs(Model):
    source: Literal["files", "tally"]
    path: str | None = Field(default=None, min_length=1, max_length=_MAX_PATH)
    company: Company | None = Field(default=None, min_length=1, max_length=_MAX_COMPANY)
    financial_year: str = Field(pattern=r"^[0-9]{4}-[0-9]{2}$")


def _bad(message: str, fix: str) -> MunimError:
    return MunimError(BAD_INPUT, message, fix)


def _tally(settings: Settings, args: BooksOpenArgs) -> Source:
    if not settings.allow_tally:
        raise MunimError(
            SOURCE_UNAVAILABLE,
            "Reading live Tally is turned off on this server.",
            "Restart the server with the allow_tally setting turned on, or open an export folder "
            'with source "files".',
        )
    if args.path is not None:
        raise _bad("A path applies only to the files source.", "Leave path out when source is tally.")
    if args.company is None or not args.company.strip():
        raise _bad(
            "The tally source needs a company name.", "Pass the company name exactly as Tally shows it."
        )
    start, end = books_window(args.financial_year)
    # Always the server's own URL: a caller cannot point the server at another address.
    try:
        return TallySource(settings.tally_url, args.company.strip(), start, end)
    except ValueError:
        raise MunimError(
            SOURCE_UNAVAILABLE,
            "The server's Tally address is not an http or https URL with a host.",
            "Restart the server with tally_url set to Tally's address, such as http://127.0.0.1:9000.",
        ) from None


def _source(settings: Settings, args: BooksOpenArgs) -> Source:
    if args.source == "tally":
        return _tally(settings, args)
    if args.path is None:
        raise _bad("The files source needs a path.", "Pass the export folder as path.")
    return FolderSource(args.path, args.company, roots=settings.books_roots)


async def _run(ctx: ToolContext, args: BooksOpenArgs) -> Snapshot:
    books_window(args.financial_year)  # refuse a bad year before any disk or network work
    source = _source(ctx.settings, args)
    return await asyncio.to_thread(
        open_books, source, financial_year=args.financial_year, settings=ctx.settings
    )


TOOLS: tuple[Tool[Any, Any], ...] = (
    Tool(doc=DOC, args_model=BooksOpenArgs, result_model=Snapshot, run=_run, needs_snapshot=False),
)
