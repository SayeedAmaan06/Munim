"""Parsing a large export gives exactly what the parser gave before it was made faster.

The digests were taken with the parser at commit 78db36a (before the single-pass field lookup,
the sliced dates and iterparse), on the exports ``tests.tally.scale.large_export`` builds.
"""

from __future__ import annotations

import pytest

from munim.tally.parse import parse_vouchers, parse_vouchers_counted
from tests.tally.scale import digest, large_export

DIGEST_300 = "8e97311d647dfb906de938b3dcf08d9268677630bd2393dbb9bb8d730c8144a7"
DIGEST_20000 = "f41b1b419c8790c51ba8c4e35c5bbda63080fc9a739626b4c724cdf33cee651b"


def test_a_sample_export_parses_as_before() -> None:
    assert digest(parse_vouchers(large_export(300))) == DIGEST_300


@pytest.mark.slow
def test_a_20000_voucher_export_parses_as_before() -> None:
    vouchers, skipped = parse_vouchers_counted(large_export(20_000))
    assert len(vouchers) == 20_000
    assert skipped == {"cancelled": 0, "optional": 0, "deleted": 0}
    assert digest(vouchers) == DIGEST_20000
