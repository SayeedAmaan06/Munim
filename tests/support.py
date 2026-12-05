"""Test helpers every agent may use. Owned by the lead.

They build books and a tool context straight from fixtures, without the snapshot store, so a
tool's tests do not depend on another agent's code.
"""

from __future__ import annotations

import datetime as dt
import hashlib
from pathlib import Path

from munim.books import Books, Document, fy_bounds
from munim.models import Snapshot
from munim.protocols import Privacy, Settings, ToolContext
from munim.tally.parse import parse_groups, parse_ledgers, parse_vouchers

REPO = Path(__file__).resolve().parent.parent
FIXTURES = REPO / "fixtures"
ACME = FIXTURES / "acme"
ACME_COMPANY = "Acme Traders"
ACME_FY = "2025-26"


def books_from_folder(folder: Path, company: str) -> Books:
    """Books from a folder of Tally exports: groups.xml, ledgers.xml, vouchers.xml, gstr2b/*.json."""
    documents = tuple(
        Document(kind="gstr2b", name=p.name, text=p.read_text(encoding="utf-8"))
        for p in sorted((folder / "gstr2b").glob("*.json"))
    )
    return Books(
        company=company,
        groups=parse_groups((folder / "groups.xml").read_bytes()),
        ledgers=parse_ledgers((folder / "ledgers.xml").read_bytes()),
        vouchers=parse_vouchers((folder / "vouchers.xml").read_bytes()),
        documents=documents,
    )


def acme_books() -> Books:
    return books_from_folder(ACME, ACME_COMPANY)


def snapshot_for(books: Books, financial_year: str = ACME_FY) -> Snapshot:
    """A snapshot record for books built in a test. The hash is of the test's own repr."""
    start, end = fy_bounds(financial_year)
    dates = [v.date for v in books.vouchers]
    digest = hashlib.sha256(repr(books).encode("utf-8")).hexdigest()
    return Snapshot(
        handle=f"test_{digest[:16]}",
        company=books.company,
        financial_year=financial_year,
        source="files",
        content_hash=digest,
        counts={
            "groups": len(books.groups),
            "ledgers": len(books.ledgers),
            "vouchers": len(books.vouchers),
            "documents": len(books.documents),
        },
        loaded_from=min(dates, default=start),
        loaded_to=max(dates, default=end),
    )


def context_for(
    books: Books,
    tmp_path: Path,
    *,
    financial_year: str = ACME_FY,
    privacy: Privacy = "full",
) -> ToolContext:
    """A tool context over the given books, with the state directory inside ``tmp_path``."""
    settings = Settings(state_dir=tmp_path / "state", books_roots=(FIXTURES,), privacy=privacy)
    return ToolContext(settings=settings, snapshot=snapshot_for(books, financial_year), books=books)


def day(text: str) -> dt.date:
    return dt.date.fromisoformat(text)
