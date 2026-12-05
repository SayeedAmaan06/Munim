"""The GSTR-2B files a snapshot carries, read only as far as a call needs.

Each file's envelope is read to learn its period; only files for the periods asked for are parsed
in full. A file that cannot be read is listed by name with the reason, never with its content, and
does not stop the call, unless it is a file for the period the call is about. Two files for one
period are never added together: identical ones count once, differing ones are refused.
"""

from __future__ import annotations

import functools
from collections import defaultdict
from collections.abc import Collection, Mapping
from dataclasses import dataclass
from typing import Final

from munim.books import Books
from munim.errors import UNSUPPORTED_FILE, MunimError
from munim.gst.gstr2b import Gstr2b, Gstr2bDocument, parse, read_period

KIND: Final = "gstr2b"
_CACHE_SIZE: Final = 32

# Parsing is pure, so a parsed file is reused across calls and pages.
_parse = functools.lru_cache(maxsize=_CACHE_SIZE)(parse)
_read_period = functools.lru_cache(maxsize=_CACHE_SIZE)(read_period)


@dataclass(frozen=True)
class Unreadable:
    name: str
    reason: str


@dataclass(frozen=True)
class Gstr2bFiles:
    documents: Mapping[str, tuple[Gstr2bDocument, ...]]  # by period, for the periods found
    unreadable: tuple[Unreadable, ...]


def _one_per_period(period: str, files: list[tuple[str, Gstr2b]]) -> tuple[Gstr2bDocument, ...]:
    first_name, first = files[0]
    for name, other in files[1:]:
        if other != first:
            raise MunimError(
                UNSUPPORTED_FILE,
                f"The GSTR-2B files {first_name!r} and {name!r} are both for period {period} and differ.",
                "Keep one GSTR-2B file for the month in the gstr2b directory and call books_open again.",
            )
    return first.documents


def load(books: Books, periods: Collection[str], required: str) -> Gstr2bFiles:
    """The documents of ``periods``. A bad file for ``required`` raises; others are listed."""
    found: defaultdict[str, list[tuple[str, Gstr2b]]] = defaultdict(list)
    unreadable: list[Unreadable] = []
    for doc in books.documents:
        if doc.kind != KIND:
            continue
        try:
            period = _read_period(doc.text, doc.name)
            if period in periods:
                parsed = _parse(doc.text, doc.name)
                found[period].append((doc.name, parsed))
        except MunimError as err:
            if err.code != UNSUPPORTED_FILE or _read_period_or_none(doc.text) == required:
                raise
            unreadable.append(Unreadable(doc.name, err.message))
    documents = {p: _one_per_period(p, files) for p, files in found.items()}
    return Gstr2bFiles(documents=documents, unreadable=tuple(unreadable))


def _read_period_or_none(text: str) -> str | None:
    try:
        return _read_period(text, None)
    except MunimError:
        return None
