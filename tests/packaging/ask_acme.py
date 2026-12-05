"""Ask the installed munim-mcp one question about the bundled synthetic books, with no AI client.

This is the last step of the README's quickstart, and ``test_quickstart.py`` runs it exactly as
the README says. It starts the ``munim-mcp`` command that sits beside the running Python, over
stdio, opens ``fixtures/acme`` (the synthetic company Acme Traders, financial year 2025-26), asks
which October 2025 purchase invoices differ from GSTR-2B, and prints each answer with the voucher
it rests on. Snapshots go to a temporary folder that is deleted at the end.

Usage::

    python tests/packaging/ask_acme.py [BOOKS_FOLDER]

Exit codes: 0 when an answer with evidence came back, 1 otherwise.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import shutil
import sys
import tempfile
from pathlib import Path
from typing import Any

from mcp import Client
from mcp.client.stdio import StdioServerParameters

FINANCIAL_YEAR = "2025-26"
PERIOD = "2025-10"
COMMAND = "munim-mcp"


def server_command() -> str:
    """The ``munim-mcp`` script installed beside this Python, else the one on PATH."""
    suffix = ".exe" if os.name == "nt" else ""
    beside = Path(sys.executable).parent / f"{COMMAND}{suffix}"
    if beside.is_file():
        return str(beside)
    found = shutil.which(COMMAND)
    if found is None:
        raise SystemExit(f"{COMMAND} is not installed in this Python environment or on PATH")
    return found


def _data(result: Any, tool: str) -> dict[str, Any]:
    if result.is_error:
        text = " ".join(getattr(part, "text", "") for part in result.content)
        raise SystemExit(f"{tool} failed: {text}")
    data = result.structured_content
    if not isinstance(data, dict):
        raise SystemExit(f"{tool} returned no structured result")
    return data


def _evidence_text(row: dict[str, Any]) -> str:
    books = row.get("books")
    if books is None:
        return "no voucher in the books"
    ev = books["evidence"]
    return f"voucher {ev['voucher_number']} of {ev['date']}, ledger {ev['ledger']}"


def answer_lines(reconcile: dict[str, Any]) -> list[str]:
    """One line per document that is not a clean match, naming its evidence."""
    lines = []
    for row in reconcile["rows"]:
        if row["category"] == "matched":
            continue
        doc = row["books"] or row["gstr2b"]
        lines.append(f"{row['category']}: {doc['number']} dated {doc['date']} ({_evidence_text(row)})")
    return lines


async def ask(books: Path, state_dir: Path) -> list[str]:
    params = StdioServerParameters(
        command=server_command(),
        args=["--books-root", str(books.parent), "--state-dir", str(state_dir)],
    )
    async with Client(params) as client:
        opened = _data(
            await client.call_tool(
                "books_open",
                {"source": "files", "path": str(books), "financial_year": FINANCIAL_YEAR},
            ),
            "books_open",
        )
        reconcile = _data(
            await client.call_tool("gstr2b_reconcile", {"handle": opened["handle"], "period": PERIOD}),
            "gstr2b_reconcile",
        )
    print(f"Opened {opened['company']}, {opened['financial_year']}: {json.dumps(opened['counts'])}")
    print(f"Purchase invoices for {PERIOD} that differ from GSTR-2B:")
    return answer_lines(reconcile)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("books", nargs="?", default="fixtures/acme", help="default: fixtures/acme")
    books = Path(parser.parse_args(argv).books).resolve()
    with tempfile.TemporaryDirectory(prefix="munim-quickstart-") as state:
        lines = asyncio.run(ask(books, Path(state)))
    for line in lines:
        print(f"  {line}")
    has_evidence = any("voucher " in line for line in lines)
    return 0 if has_evidence else 1


if __name__ == "__main__":
    sys.exit(main())
