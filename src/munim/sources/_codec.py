"""Canonical JSON for ``Books``: sorted keys, ``Decimal`` and dates as strings, UTF-8.

``to_plain`` and ``from_plain`` are exact inverses for every ``Books``; ``from_plain`` raises
``ValueError`` on anything that is not exactly what ``to_plain`` writes.
"""

from __future__ import annotations

import datetime as dt
import json
from collections.abc import Callable
from dataclasses import fields, is_dataclass
from decimal import Decimal, InvalidOperation
from typing import Any, TypeAlias, TypeVar, cast

from munim.books import Books, Document, Entry, Group, InventoryLine, Ledger, Voucher

T = TypeVar("T")
# A JSON value, as json.loads returns it for an untrusted file.
JSON: TypeAlias = "bool | int | float | str | list[JSON] | dict[str, JSON] | None"


def _jsonable(obj: object) -> str:
    if isinstance(obj, Decimal):
        return str(obj)
    if isinstance(obj, dt.date):
        return obj.isoformat()
    raise TypeError(f"cannot serialise {type(obj).__name__}")


def canonical_bytes(value: object) -> bytes:
    """One byte string per value: sorted keys, no spaces, UTF-8, no NaN."""
    text = json.dumps(
        value, default=_jsonable, sort_keys=True, ensure_ascii=False, separators=(",", ":"), allow_nan=False
    )
    return text.encode("utf-8")


def _jsonable_tree(value: object) -> object:
    """Dataclasses as dicts and tuples as lists, without ``asdict``'s deep copy of every leaf."""
    if isinstance(value, tuple):
        return [_jsonable_tree(item) for item in value]
    if is_dataclass(value) and not isinstance(value, type):
        return {f.name: _jsonable_tree(getattr(value, f.name)) for f in fields(value)}
    return value  # str, bool, None, Decimal and date; canonical_bytes writes the last two as text


def books_bytes(books: Books) -> bytes:
    """The canonical bytes of the books: what is hashed and what is stored, written once."""
    return canonical_bytes(_jsonable_tree(books))


def to_plain(books: Books) -> JSON:
    """The books as JSON values: dicts, lists, strings, booleans and None."""
    plain: JSON = json.loads(books_bytes(books))
    return plain


def _str(value: JSON) -> str:
    if not isinstance(value, str):
        raise ValueError("expected a string")
    return value


def _bool(value: JSON) -> bool:
    if not isinstance(value, bool):
        raise ValueError("expected a boolean")
    return value


def _decimal(value: JSON) -> Decimal:
    try:
        out = Decimal(_str(value))
    except InvalidOperation:
        raise ValueError("expected a decimal string") from None
    if not out.is_finite() or str(out) != value:
        raise ValueError("expected a finite decimal written exactly as Decimal writes it")
    return out


def _date(value: JSON) -> dt.date:
    text = _str(value)
    out = dt.date.fromisoformat(text)
    if out.isoformat() != text:
        raise ValueError("expected a date written as YYYY-MM-DD")
    return out


def _opt(convert: Callable[[JSON], T]) -> Callable[[JSON], T | None]:
    return lambda value: None if value is None else convert(value)


def _many(convert: Callable[[JSON], T]) -> Callable[[JSON], tuple[T, ...]]:
    def run(value: JSON) -> tuple[T, ...]:
        if not isinstance(value, list):
            raise ValueError("expected a list")
        return tuple(convert(item) for item in value)

    return run


def _record(cls: type[T], converters: dict[str, Callable[[JSON], object]]) -> Callable[[JSON], T]:
    """A reader for one frozen dataclass whose JSON object must have exactly its fields.

    The one typing hole: ``cls`` is a dataclass, which ``type[T]`` cannot say. Each converter's
    result type is checked against the field's annotation by tests/sources/test_codec.py.
    """
    names = {f.name for f in fields(cast(Any, cls))}
    if names != set(converters):
        raise TypeError(f"converters do not match the fields of {cls.__name__}")

    def run(value: JSON) -> T:
        if not isinstance(value, dict) or set(value) != names:
            raise ValueError(f"expected exactly the fields of {cls.__name__}")
        return cls(**{name: convert(value[name]) for name, convert in converters.items()})

    return run


_group = _record(Group, {"name": _str, "parent": _str})
_ledger = _record(
    Ledger,
    {"name": _str, "parent": _str, "pan": _opt(_str), "gstin": _opt(_str), "gst_duty_head": _opt(_str)},
)
_entry = _record(Entry, {"ledger": _str, "amount": _decimal, "is_debit": _bool})
_line = _record(
    InventoryLine,
    {
        "item": _str,
        "amount": _decimal,
        "hsn": _opt(_str),
        "gst_rate": _opt(_decimal),
        "quantity": _opt(_decimal),
        "unit": _opt(_str),
    },
)
_voucher = _record(
    Voucher,
    {
        "guid": _str,
        "date": _date,
        "vtype": _str,
        "number": _str,
        "narration": _str,
        "entries": _many(_entry),
        "reference": _str,
        "reference_date": _opt(_date),
        "party_ledger": _str,
        "party_gstin": _opt(_str),
        "place_of_supply": _str,
        "inventory": _many(_line),
    },
)
_document = _record(Document, {"kind": _str, "name": _str, "text": _str})
_books = _record(
    Books,
    {
        "company": _str,
        "groups": _many(_group),
        "ledgers": _many(_ledger),
        "vouchers": _many(_voucher),
        "documents": _many(_document),
    },
)


def from_plain(value: JSON) -> Books:
    """Rebuild books from ``to_plain``'s output. Raises ValueError when it is anything else.

    Decoding is strict (exact field sets, exact types, decimals and dates in their one written
    form), but the books are not re-serialised to prove the round trip: the caller's content
    hash already covers every byte, and tests/sources/test_codec.py proves the round trip.
    """
    return _books(value)
