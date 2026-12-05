from __future__ import annotations

import datetime as dt
import json
import typing
from dataclasses import fields, is_dataclass
from decimal import Decimal

import pytest

from munim.books import Books
from munim.sources._codec import canonical_bytes, from_plain, to_plain
from tests.sources.test_snapshot import rich_books
from tests.support import acme_books

_RUNTIME = {"str": str, "bool": bool, "Decimal": Decimal, "dt.date": dt.date}


def _check(value: object, annotation: str, where: str) -> None:
    """The value has the runtime type its dataclass annotation names (annotations are strings)."""
    parts = [p.strip() for p in annotation.split("|")]
    if value is None:
        assert "None" in parts, where
        return
    if is_dataclass(value):
        assert type(value).__name__ in annotation, where
        _check_all(value, where)
        return
    if isinstance(value, tuple):
        assert annotation.startswith("tuple["), where
        inner = annotation[len("tuple[") : annotation.rindex(", ...]")]
        for n, item in enumerate(value):
            _check(item, inner, f"{where}[{n}]")
        return
    expected = [_RUNTIME[p] for p in parts if p != "None"]
    assert any(type(value) is t for t in expected), f"{where}: {type(value).__name__} is not {annotation}"


def _check_all(obj: object, where: str) -> None:
    for f in fields(obj):  # type: ignore[arg-type]
        _check(getattr(obj, f.name), str(f.type), f"{where}.{f.name}")


def test_every_converter_gives_the_type_its_field_is_annotated_with() -> None:
    books = rich_books()
    rebuilt = from_plain(to_plain(books))
    assert rebuilt == books
    _check_all(rebuilt, "books")
    # rich_books sets every optional field somewhere, so every converter has been exercised.
    voucher = rebuilt.vouchers[0]
    assert voucher.reference_date is not None and voucher.party_gstin is not None
    line = voucher.inventory[0]
    assert None not in (line.hsn, line.gst_rate, line.quantity, line.unit)
    assert rebuilt.ledgers[1].gst_duty_head is not None
    assert typing.get_type_hints(Books)  # the annotations resolve


def test_the_round_trip_is_exact_on_acme_and_rich_books() -> None:
    # The read path no longer re-serialises to prove this (the content hash covers the bytes),
    # so it is proved here instead.
    for books in (rich_books(), acme_books()):
        plain = to_plain(books)
        rebuilt = from_plain(plain)
        assert rebuilt == books
        assert canonical_bytes(to_plain(rebuilt)) == canonical_bytes(plain)


@pytest.mark.parametrize(
    ("old", "new"),
    [
        ('"amount": "10.50"', '"amount": " 10.50"'),
        ('"amount": "10.50"', '"amount": "1_0.50"'),
        ('"date": "2025-04-01"', '"date": "20250401"'),
    ],
)
def test_decoding_is_strict_about_decimal_and_date_text(old: str, new: str) -> None:
    text = json.dumps(to_plain(rich_books()))
    assert old in text
    with pytest.raises(ValueError, match=r"decimal|date|Invalid isoformat"):
        from_plain(json.loads(text.replace(old, new, 1)))


def test_a_dataclass_field_without_a_converter_fails_at_import_time() -> None:
    from munim.books import Group
    from munim.sources._codec import _record

    with pytest.raises(TypeError, match="Group"):
        _record(Group, {"name": str})
