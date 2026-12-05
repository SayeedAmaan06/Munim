"""The strings that would give an expected answer away, and a word-bounded search for them."""

from __future__ import annotations

import datetime as dt
import re
from collections.abc import Iterable, Mapping
from decimal import Decimal

# Answers that carry no information on their own: a description or prompt that contains one
# says nothing about any case.
TRIVIAL_WORDS = frozenset({"yes", "no", "none", "not shown"})
TRIVIAL_INTEGER_BELOW = 100


def _indian_grouping(whole: int) -> str:
    text = str(whole)
    if len(text) <= 3:
        return text
    head, tail = text[:-3], text[-3:]
    pairs = [head[max(0, i - 2) : i] for i in range(len(head), 0, -2)][::-1]
    return ",".join([*pairs, tail])


def _amount_forms(value: str) -> set[str]:
    amount = Decimal(value)
    whole = int(amount)
    forms = {f"{amount:.2f}", f"{amount:,.2f}"}
    if amount == whole:
        forms |= {str(whole), f"{whole:,}", _indian_grouping(whole), f"{_indian_grouping(whole)}.00"}
    return forms


def _date_forms(value: str) -> set[str]:
    day = dt.date.fromisoformat(value)
    return {
        day.isoformat(),
        day.strftime("%d-%m-%Y"),
        day.strftime("%d/%m/%Y"),
        f"{day.day} {day:%B %Y}",
        f"{day:%B} {day.day}",
    }


def _flatten(answer: object) -> Iterable[str]:
    if isinstance(answer, list | tuple):
        for item in answer:
            yield from _flatten(item)
    else:
        yield str(answer)


def answer_strings(expected: Mapping[str, object], *, include_trivial: bool = True) -> set[str]:
    """Every written form of the expected answer that would give it away."""
    kind, answer = str(expected["kind"]), expected["answer"]
    if kind == "amount":
        forms = _amount_forms(str(answer))
    elif kind == "date":
        forms = _date_forms(str(answer))
    else:
        forms = set(_flatten(answer))
    if include_trivial:
        return forms
    return {f for f in forms if not _trivial(f)}


def _trivial(form: str) -> bool:
    if form.casefold() in TRIVIAL_WORDS:
        return True
    return form.isdigit() and int(form) < TRIVIAL_INTEGER_BELOW


def leaks_into(strings: Iterable[str], text: str) -> list[str]:
    """The strings that occur in ``text`` as whole words, ignoring case."""
    found = []
    for item in strings:
        pattern = rf"(?<![\w/.,-]){re.escape(item)}(?![\w/]|[.,]\d)"
        if re.search(pattern, text, flags=re.IGNORECASE):
            found.append(item)
    return sorted(found)
