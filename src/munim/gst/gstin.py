"""The GSTIN check, as the owner's two implementations code it (``fixtures/gstin/README.md``).

Ruling R15: the input is trimmed and upper-cased first, as FoodBooks' ``validGstin`` does, and then
the strict check runs. The result says whether that changed the input.

No state names are given: no official published list of state codes was reached
(``docs/formats/gst-state-codes.md``), so the result carries the two-digit code alone.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Literal

CHARSET = "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ"
GSTIN_LENGTH = 15
GSTIN_FORMAT = re.compile(r"[0-9]{2}[A-Z]{5}[0-9]{4}[A-Z][1-9A-Z]Z[0-9A-Z]")
_MODULUS = len(CHARSET)

Problem = Literal["length", "format", "check character"]


@dataclass(frozen=True)
class GstinCheck:
    """The verdict on one GSTIN. ``state_code`` and ``pan`` are read only when the format holds."""

    normalised: str
    input_changed: bool
    well_formed: bool
    problem: Problem | None
    state_code: str | None
    pan: str | None


def check_char(first14: str) -> str:
    """The check character over the first 14 characters: weights 1, 2, 1, 2 ...; modulus 36."""
    total = 0
    for index, char in enumerate(first14):
        product = CHARSET.index(char) * (1 if index % 2 == 0 else 2)
        total += product // _MODULUS + product % _MODULUS
    return CHARSET[(_MODULUS - total % _MODULUS) % _MODULUS]


def _problem(gstin: str) -> Problem | None:
    if len(gstin) != GSTIN_LENGTH:
        return "length"
    if not gstin.isascii() or not GSTIN_FORMAT.fullmatch(gstin):
        return "format"
    if check_char(gstin[:14]) != gstin[14]:
        return "check character"
    return None


def validate(text: str) -> GstinCheck:
    """Trim and upper-case ``text``, then apply the strict format and check-character test."""
    # Upper-case ASCII letters only: str.upper would turn a long s (U+017F) into "S".
    stripped = text.strip()
    normalised = stripped.upper() if stripped.isascii() else stripped
    problem = _problem(normalised)
    readable = problem in (None, "check character")
    return GstinCheck(
        normalised=normalised,
        input_changed=normalised != text,
        well_formed=problem is None,
        problem=problem,
        state_code=normalised[:2] if readable else None,
        pan=normalised[2:12] if readable else None,
    )
