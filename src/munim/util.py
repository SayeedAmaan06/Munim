"""Shared helpers for exact money and paging. Owned by the lead.

Every total a tool reports goes through ``total``; every list result goes through ``paginate``.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
from collections.abc import Iterable, Sequence
from contextvars import ContextVar
from decimal import Decimal
from typing import TypeVar

from munim.books import ZERO, q2
from munim.errors import BAD_INPUT, MunimError
from munim.models import Money, Page

T = TypeVar("T")


def money(value: Decimal) -> Money:
    """An exact amount, quantised to paise, as the contract's decimal string."""
    return Money(amount=f"{q2(value):.2f}")


def total(values: Iterable[Decimal]) -> Decimal:
    """The exact decimal sum. Floats never enter: a float raises TypeError."""
    out = ZERO
    for v in values:
        if not isinstance(v, Decimal):
            raise TypeError(f"money must be Decimal, not {type(v).__name__}")
        out += v
    return out


# The server sets this for the length of one call. With a key, nobody holding a cursor can test a
# guessed ledger name against it offline. Tools never touch it.
CURSOR_KEY: ContextVar[bytes] = ContextVar("munim_cursor_key", default=b"")


def _scope_tag(scope: str) -> str:
    """A short keyed hash of the scope. The scope holds real filter values (a ledger name), and a
    cursor leaves the process, so the cursor carries the hash and never the scope itself."""
    digest = hmac.new(CURSOR_KEY.get(), scope.encode("utf-8"), hashlib.sha256).hexdigest()
    return digest[:16]


def encode_cursor(offset: int, scope: str) -> str:
    """An opaque cursor. ``scope`` ties it to one query, so it cannot page a different one."""
    raw = json.dumps({"o": offset, "s": _scope_tag(scope)}, separators=(",", ":")).encode("utf-8")
    return base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")


def decode_cursor(cursor: str | None, scope: str) -> int:
    """The row offset a cursor points at, or 0 for None. A foreign or damaged cursor is refused."""
    if cursor is None:
        return 0
    bad = MunimError(
        BAD_INPUT,
        "The cursor does not belong to this query.",
        "Repeat the call without a cursor, then pass the next_cursor it returns unchanged.",
    )
    try:
        raw = base64.urlsafe_b64decode(cursor + "=" * (-len(cursor) % 4))
        data = json.loads(raw)
    except (ValueError, UnicodeDecodeError):
        raise bad from None
    if not isinstance(data, dict) or data.get("s") != _scope_tag(scope):
        raise bad
    offset = data.get("o")
    if not isinstance(offset, int) or isinstance(offset, bool) or offset < 0:
        raise bad
    return offset


def paginate(rows: Sequence[T], limit: int, cursor: str | None, scope: str) -> tuple[tuple[T, ...], Page]:
    """One page of ``rows`` in their given order, and its paging state.

    ``scope`` must name the query (tool, handle and filters) so a cursor from one query is
    refused by another. Totals are the caller's job and must cover every row, not the page.
    """
    start = decode_cursor(cursor, scope)
    end = start + limit
    more = end < len(rows)
    page = Page(total=len(rows), next_cursor=encode_cursor(end, scope) if more else None, truncated=more)
    return tuple(rows[start:end]), page
