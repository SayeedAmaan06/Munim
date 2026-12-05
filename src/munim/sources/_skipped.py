"""Vouchers a source left out on purpose, counted by reason, so nothing is dropped unseen.

``Source.load()`` returns only ``Books`` (the protocol is fixed), so each source keeps the counts
of its last load in a ``skipped`` attribute, which ``open_books`` reads after the load and
records in ``Snapshot.counts`` as ``vouchers_cancelled``, ``vouchers_optional`` and
``vouchers_deleted``. A source without the attribute (a test double) counts as skipping none.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Final

SKIP_REASONS: Final = ("cancelled", "optional", "deleted")


def no_skips() -> dict[str, int]:
    return dict.fromkeys(SKIP_REASONS, 0)


def added(total: Mapping[str, int], more: Mapping[str, int]) -> dict[str, int]:
    """The sum by reason of two counts, each with exactly the keys of ``SKIP_REASONS``."""
    return {reason: total[reason] + checked(more)[reason] for reason in SKIP_REASONS}


def checked(value: object) -> dict[str, int]:
    """The counts, or TypeError (a bug in the source) unless they are exactly the reasons, as ints >= 0."""
    if not isinstance(value, Mapping) or set(value) != set(SKIP_REASONS):
        raise TypeError("skipped counts must have exactly the keys cancelled, optional and deleted")
    out: dict[str, int] = {}
    for reason in SKIP_REASONS:
        count = value[reason]
        if not isinstance(count, int) or isinstance(count, bool) or count < 0:
            raise TypeError("a skipped count must be an int of at least 0")
        out[reason] = count
    return out
