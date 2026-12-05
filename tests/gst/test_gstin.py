"""GSTIN check: verdicts on the shared vector file, with FoodBooks' normalisation (ruling R15)."""

from __future__ import annotations

import json
from typing import Any

import pytest

from munim.gst.gstin import validate
from tests.support import FIXTURES

VECTORS: list[dict[str, Any]] = json.loads((FIXTURES / "gstin" / "vectors.json").read_text(encoding="utf-8"))[
    "vectors"
]

# Ruling R15: on these two vectors FoodBooks' verdict (valid, after trim and upper-case) is expected.
FOODBOOKS_OVERRIDES = {"29zzzzz0000z1zm": True, " 29ZZZZZ0000Z1ZM": True}


@pytest.mark.parametrize("vector", VECTORS, ids=lambda v: v["why"])
def test_verdicts_match_the_shared_vectors_with_foodbooks_overrides(vector: dict[str, Any]) -> None:
    expected = FOODBOOKS_OVERRIDES.get(vector["gstin"], vector["valid"])
    assert validate(vector["gstin"]).well_formed is expected


def test_exactly_two_vectors_are_overridden() -> None:
    disagreements = [v["gstin"] for v in VECTORS if v["gstin"] in FOODBOOKS_OVERRIDES]
    assert sorted(disagreements) == sorted(FOODBOOKS_OVERRIDES)
    assert all(not v["valid"] for v in VECTORS if v["gstin"] in FOODBOOKS_OVERRIDES)


def test_state_code_and_pan_are_read() -> None:
    result = validate("07QWERT1234Y1Z2")
    assert result.well_formed
    assert result.state_code == "07"
    assert result.pan == "QWERT1234Y"
    assert result.normalised == "07QWERT1234Y1Z2"
    assert not result.input_changed
    assert result.problem is None


def test_trimming_and_upper_casing_is_reported() -> None:
    result = validate("  29zzzzz0000z1zm ")
    assert result.input_changed
    assert result.normalised == "29ZZZZZ0000Z1ZM"
    assert result.well_formed
    assert result.state_code == "29"
    assert result.pan == "ZZZZZ0000Z"


def test_non_ascii_look_alikes_are_not_normalised_into_a_valid_gstin() -> None:
    # U+017F (long s) upper-cases to "S" in Unicode; it must not become a valid GSTIN.
    result = validate("29zzkpſ0002b1z3")
    assert not result.well_formed and result.problem == "format"
    assert validate("２９ZZKPS0002B1Z3").problem == "format"


def test_a_wrong_check_character_keeps_state_and_pan_but_names_the_problem() -> None:
    result = validate("29ZZZZZ0000Z1ZN")
    assert not result.well_formed
    assert result.problem == "check character"
    assert result.state_code == "29"
    assert result.pan == "ZZZZZ0000Z"


@pytest.mark.parametrize(
    ("text", "problem"),
    [("", "length"), ("29ZZZZZ0000Z1Z", "length"), ("29ZZZZZ0000Z0ZM", "format")],
)
def test_malformed_input_names_the_problem_and_reads_nothing(text: str, problem: str) -> None:
    result = validate(text)
    assert not result.well_formed
    assert result.problem == problem
    assert result.state_code is None
    assert result.pan is None


@pytest.mark.parametrize(
    "gstin",
    [
        "29ZZSMP0001A1Z7",
        "29ZZACM0001A1ZD",
        "29ZZKPS0002B1Z3",
        "29ZZHPT0003C1Z2",
        "29ZZDOM0004D1ZC",
        "29ZZTSS0005E1ZF",
        "06ZZNLS0006F1Z4",
        "29ZZMCP0007G1ZG",
    ],
)
def test_the_fixture_gstins_are_valid(gstin: str) -> None:
    assert validate(gstin).well_formed
