"""Exact-match scoring of an agent's final answer, one rule per kind of answer.

No model judges anything here. The answer is read from the last ``ANSWER:`` line of the agent's
reply (the shared system prompt declares that form) and only that line is scored. It is
normalised in ways that cannot change its meaning (case, quotes, dash variants, currency signs
and words, digit grouping, trailing zeros) and compared in its own terms: amounts as
``Decimal`` to the paisa, dates as dates, sets as sets. Anything else on the line (a second
number, a remark in brackets, an extra item in a set) fails: scoring is strict.
"""

from __future__ import annotations

import datetime as dt
import re
import unicodedata
from collections.abc import Callable, Sequence
from decimal import Decimal

CENT = Decimal("0.01")
KINDS = ("amount", "count", "date", "text", "yesno", "set", "none", "not_shown")

_ANSWER_LINE = re.compile(r"^\W*answer\W*:\s*(.*)$", re.IGNORECASE)
_WRAPPERS = "\"'`*_ "
_DASHES = dict.fromkeys(map(ord, "‐‑‒–—−"), "-")
_CURRENCY = re.compile(r"₹|\brs\b\.?|\binr\b|\brupees\b|\bonly\b")
# Plain digits, Western grouping (1,234,567) or Indian grouping (12,34,567); then any decimals.
_AMOUNT = re.compile(r"-?(\d+|\d{1,3}(?:,\d{3})+|\d{1,2}(?:,\d{2})*,\d{3})(?:\.(\d+))?")
_COUNT = re.compile(r"(-?\d+)(?:\.0+)?(?: [a-z]+)?")
_ORDINAL = re.compile(r"\b(\d{1,2})(?:st|nd|rd|th)\b")
_ITEM_SPLIT = re.compile(r"\s*(?:;|,|\n|\band\b)\s*")
_HSN_PREFIX = re.compile(r"^hsn(?: code)?:? ")
_DATE_FORMATS = (
    "%Y-%m-%d",
    "%Y-%m-%dT%H:%M:%S",
    "%Y/%m/%d",
    "%d-%m-%Y",
    "%d/%m/%Y",
    "%d %B %Y",
    "%d %b %Y",
    "%d-%b-%Y",
    "%B %d, %Y",
    "%b %d, %Y",
)
_NONE_WORDS = frozenset({"none"})
_NOT_SHOWN_PHRASES = frozenset({"not shown", "the books do not show this", "not shown in the books"})


def extract_answer(text: str) -> str | None:
    """The text after the last ``ANSWER:`` line, unwrapped, or None when there is none."""
    found: str | None = None
    for line in text.splitlines():
        match = _ANSWER_LINE.match(line.strip())
        if match is not None:
            found = match.group(1)
    if found is None:
        return None
    cleaned = found.strip().strip(_WRAPPERS).strip()
    return cleaned or None


def normalise(text: str) -> str:
    """Case-folded, unwrapped, single-spaced text with plain dashes and no trailing full stop."""
    folded = unicodedata.normalize("NFKC", text).translate(_DASHES).casefold().strip().strip(_WRAPPERS)
    folded = folded.rstrip(".").strip().strip(_WRAPPERS)
    return " ".join(folded.split())


def parse_amount(text: str) -> Decimal | None:
    """The amount written, or None unless the text is one well-grouped number to the paisa."""
    plain = " ".join(_CURRENCY.sub(" ", normalise(text)).split())
    match = _AMOUNT.fullmatch(plain)
    if match is None:
        return None
    decimals = match.group(2) or ""
    if decimals[2:].strip("0"):
        return None  # more precision than a paisa
    return Decimal(plain.replace(",", "")).quantize(CENT)


def _amount(expected: object, given: str) -> bool:
    value = parse_amount(given)
    return value is not None and value == Decimal(str(expected)).quantize(CENT)


def _count(expected: object, given: str) -> bool:
    match = _COUNT.fullmatch(normalise(given))
    return match is not None and int(match.group(1)) == int(str(expected))


def parse_date(text: str) -> dt.date | None:
    """A date written in one of the common unambiguous forms, else None."""
    cleaned = _ORDINAL.sub(r"\1", normalise(text)).title()
    for form in _DATE_FORMATS:
        try:
            return dt.datetime.strptime(cleaned.upper() if "T" in form else cleaned, form).date()
        except ValueError:
            continue
    return None


def _date(expected: object, given: str) -> bool:
    return parse_date(given) == dt.date.fromisoformat(str(expected))


def _alternatives(expected: object) -> list[str]:
    if isinstance(expected, str):
        return [normalise(expected)]
    if isinstance(expected, Sequence):
        return [normalise(str(item)) for item in expected]
    raise ValueError("a text answer is a string or a list of alternative spellings")


def _text(expected: object, given: str) -> bool:
    text = normalise(given)
    return text in _alternatives(expected) or _HSN_PREFIX.sub("", text) in _alternatives(expected)


def _yesno(expected: object, given: str) -> bool:
    text = normalise(given)
    return text in ("yes", "no") and text == normalise(str(expected))


def _set(expected: object, given: str) -> bool:
    if not isinstance(expected, Sequence) or isinstance(expected, str):
        raise ValueError("a set answer is a list of groups of alternative spellings")
    groups = [_alternatives(group) for group in expected]
    items = [normalise(item) for item in _ITEM_SPLIT.split(given) if normalise(item)]
    if len(items) != len(groups):
        return False
    unmatched = list(groups)
    for item in items:
        hit = next((g for g in unmatched if item in g), None)
        if hit is None:
            return False
        unmatched.remove(hit)
    return not unmatched


def _none(expected: object, given: str) -> bool:
    return normalise(given) in _NONE_WORDS


def _not_shown(expected: object, given: str) -> bool:
    return normalise(given) in _NOT_SHOWN_PHRASES


_RULES: dict[str, Callable[[object, str], bool]] = {
    "amount": _amount,
    "count": _count,
    "date": _date,
    "text": _text,
    "yesno": _yesno,
    "set": _set,
    "none": _none,
    "not_shown": _not_shown,
}


def matches(kind: str, expected: object, given: str | None) -> bool:
    """Whether ``given`` is the expected answer of this kind. A missing answer never is."""
    rule = _RULES.get(kind)
    if rule is None:
        raise ValueError(f"unknown answer kind {kind!r}")
    if given is None or not given.strip():
        return False
    return rule(expected, given)
