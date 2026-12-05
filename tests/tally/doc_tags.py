"""Reads the tag tables of docs/formats/tally.md for the tests."""

from __future__ import annotations

import re

from tests.support import REPO

DOC = REPO / "docs" / "formats" / "tally.md"
_ROW = re.compile(r"^\|\s*`([^`]+)`\s*\|(.*)\|\s*$")


def _table(heading: str) -> dict[str, list[str]]:
    """Rows of the first table under ``heading``: first-column code -> the other cells."""
    text = DOC.read_text(encoding="utf-8")
    start = text.index(heading)
    rows: dict[str, list[str]] = {}
    for line in text[start:].splitlines()[1:]:
        if line.startswith("#"):
            break
        m = _ROW.match(line)
        if m:
            cells = [c.strip() for c in m.group(2).split("|")]
            if len(cells) < 2:
                raise AssertionError(f"row {m.group(1)!r} under {heading!r} has too few cells")
            rows[m.group(1)] = cells
    return rows


def tag_rows() -> dict[str, list[str]]:
    return _table("## 2. Tag table")


def attribute_rows() -> dict[str, list[str]]:
    return _table("### Attributes")


def marked_read(rows: dict[str, list[str]]) -> set[str]:
    return {tag for tag, cells in rows.items() if cells[-1].startswith("read")}
