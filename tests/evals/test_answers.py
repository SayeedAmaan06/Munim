"""Exact-match scoring: each answer kind is compared in its own terms, never by an LLM.

The strings marked "review" are the ones the ML-engineering review probed: scoring must neither
accept a wrong answer nor reject a right one written in the declared form.
"""

from __future__ import annotations

import pytest
from evals.answers import extract_answer, matches


@pytest.mark.parametrize(
    ("given", "expected"),
    [
        ("525.00", "525.00"),
        ("₹525", "525.00"),
        ("Rs. 4,800.00", "4800.00"),
        ("INR 6,48,000", "648000.00"),
        ("  12200.0 ", "12200.00"),
        ("60,000.00 rupees", "60000.00"),  # review
        ("Rs 60,000.00 only", "60000.00"),  # review
        ("60000.000", "60000.00"),
        ("6,00,000.00", "600000.00"),
        ("600,000.00", "600000.00"),
    ],
)
def test_amounts_compare_as_decimals_after_removing_currency_and_grouping(given: str, expected: str) -> None:
    assert matches("amount", expected, given)


@pytest.mark.parametrize(
    "given",
    [
        "525.01",
        "525 and 12.50",
        "about 525",
        "five hundred",
        "60000.004",  # review: more than two decimals
        "60000.005",  # review
        "INR 60,00,0.00",  # review: bad grouping
        "525.00 (excess)",  # review: text beside the amount
        "60000.00 Cr",  # review
        "6,0000.00",
    ],
)
def test_a_different_ambiguous_or_malformed_amount_fails(given: str) -> None:
    expected = "60000.00" if given.startswith(("6", "INR")) else "525.00"
    assert not matches("amount", expected, given)


@pytest.mark.parametrize("given", ["8", "8 days", "8.0"])
def test_a_count_is_one_integer(given: str) -> None:
    assert matches("count", 8, given)


@pytest.mark.parametrize("given", ["9", "8 or 9", "none", "8.5", "eight", "eight days late: 8"])
def test_a_wrong_or_ambiguous_count_fails(given: str) -> None:
    assert not matches("count", 8, given)


def test_a_count_in_words_is_not_the_declared_form() -> None:
    assert matches("count", 4, "4.0")  # review
    assert not matches("count", 4, "four")  # review
    assert not matches("count", 0, "zero")  # review


@pytest.mark.parametrize(
    "given",
    [
        "2025-08-10",
        "10-08-2025",
        "10/08/2025",
        "10 August 2025",
        "August 10, 2025",
        "10-Aug-2025",  # review
        "10th August 2025",  # review
        "2025/08/10",  # review
        "2025-08-10T00:00:00",  # review
        "10 Aug 2025",
    ],
)
def test_dates_compare_as_dates_in_the_common_written_forms(given: str) -> None:
    assert matches("date", "2025-08-10", given)


@pytest.mark.parametrize(
    "given", ["2025-08-11", "08/10/2025", "August 2025", "yesterday", "2025-08-10 (Sunday)"]
)
def test_a_wrong_unreadable_or_annotated_date_fails(given: str) -> None:
    assert not matches("date", "2025-08-10", given)


def test_text_ignores_case_quotes_dashes_and_a_trailing_full_stop() -> None:
    assert matches("text", ["DOM/0491"], '"dom/0491".')
    assert matches("text", ["MCP-1206"], "MCP‑1206")  # review: a non-breaking hyphen
    assert matches("text", ["4820"], "HSN 4820")  # review
    assert matches("text", ["Shree Ganesh Ent.", "Shri Ganesh Enterprises"], "Shri Ganesh Enterprises")
    assert not matches("text", ["DOM/0491"], "DOM/0457")
    assert not matches("text", ["DOM/0491"], "DOM/0491 and DOM/0457")


def test_yes_no_must_be_the_whole_answer() -> None:
    assert matches("yesno", "yes", "Yes.")
    assert matches("yesno", "no", "no")
    assert not matches("yesno", "no", "no / yes")  # review
    assert not matches("yesno", "no", "No, it is not valid. Yes it has the right shape")  # review
    assert not matches("yesno", "no", "invalid")  # review: not the declared form
    assert not matches("yesno", "no", "Not valid")  # review
    assert not matches("yesno", "yes", "No")


def test_sets_compare_as_sets_with_alternative_spellings() -> None:
    expected = [["ABC Contractors"], ["Shree Ganesh Ent.", "Shri Ganesh Enterprises"]]
    assert matches("set", expected, "Shri Ganesh Enterprises; ABC Contractors")
    assert matches("set", expected, "ABC Contractors, Shree Ganesh Ent.")
    assert not matches("set", expected, "ABC Contractors")
    assert not matches("set", expected, "ABC Contractors; Shree Ganesh Ent.; Om Builders")
    assert not matches("set", expected, "Shree Ganesh Ent.; Shri Ganesh Enterprises")
    assert matches("set", [["5", "5%"], ["12", "12%"]], "12%; 5")


def test_none_and_not_shown_must_be_the_whole_answer() -> None:
    assert matches("none", "none", "None.")
    assert not matches("none", "none", "not shown")
    assert not matches("none", "none", "No documents were rejected")  # review
    assert not matches("none", "none", "n/a")  # review
    assert matches("not_shown", "not shown", "Not shown")
    assert matches("not_shown", "not shown", "The books do not show this.")
    assert not matches("not_shown", "not shown", "12000.00 (not shown in books)")  # review
    assert not matches(
        "not_shown", "not shown", "The books do not show this; closing balance is 12,000"
    )  # review
    assert not matches("not_shown", "not shown", "none")


def test_a_missing_answer_never_matches() -> None:
    for kind, expected in (("amount", "1.00"), ("none", "none"), ("yesno", "no")):
        assert not matches(kind, expected, None)


def test_an_unknown_kind_is_a_programming_error() -> None:
    with pytest.raises(ValueError, match="unknown answer kind"):
        matches("colour", "red", "red")


def test_the_answer_is_the_last_answer_line() -> None:
    text = "I looked.\nANSWER: 1\nOn reflection:\n**Answer:** `DOM/0491`\n"
    assert extract_answer(text) == "DOM/0491"
    assert extract_answer("no answer line here") is None
    assert extract_answer("ANSWER:   ") is None
