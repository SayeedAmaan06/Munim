"""The name matcher: the reviewer's crash, generated name sets, glued words and bounded cost."""

from __future__ import annotations

import random
from pathlib import Path

import pytest

from munim.books import Books, Ledger
from munim.constants import ALIAS_PREFIX
from munim.privacy import WITHHELD_TEXT, Masker
from munim.privacy_match import MAX_SCRUB_CHARS, Matcher
from munim.protocols import MaskedText
from tests.server.test_privacy import compact


def _books(*names: str) -> Books:
    ledgers = tuple(Ledger(name=n, parent="Sundry Creditors", pan=None, gstin=None) for n in names)
    return Books(company="Zephyr Fabricators Pvt Ltd", groups=(), ledgers=ledgers, vouchers=())


def _masker(tmp_path: Path, *names: str, text: MaskedText = "scrub") -> Masker:
    return Masker.for_books("masked", tmp_path / "state", _books(*names), text)


# -- N1: a name that is a token prefix of a longer name, at the end of the text ------------------


@pytest.mark.parametrize(
    "text", ["bill for Shree Ganesh", "Shree Ganesh", "paid Shree Ganesh bill", "Shree Ganesh Enterprises"]
)
def test_name_that_prefixes_a_longer_name_at_the_end_of_text(tmp_path: Path, text: str) -> None:
    masker = _masker(tmp_path, "Shree Ganesh", "Shree Ganesh Enterprises")
    out = masker.scrub(text)
    assert "ganesh" not in out.casefold()
    assert ALIAS_PREFIX in out


def naive(tokens: list[str], names: dict[tuple[str, ...], str]) -> list[tuple[int, int, str]]:
    """The reference: at each position take the longest name starting there, else move on."""
    by_length = sorted(names, key=len, reverse=True)
    taken: list[tuple[int, int, str]] = []
    index = 0
    while index < len(tokens):
        hit = next((n for n in by_length if tuple(tokens[index : index + len(n)]) == n), None)
        if hit is None:
            index += 1
            continue
        taken.append((index, index + len(hit), names[hit]))
        index += len(hit)
    return taken


def _name_set(rng: random.Random) -> dict[tuple[str, ...], str]:
    """Names over a tiny vocabulary, so prefixes, suffixes and repeated tokens are common."""
    vocabulary = ("shree", "ganesh", "traders", "and", "sons", "shree")
    names: dict[tuple[str, ...], str] = {}
    for index in range(rng.randint(1, 8)):
        tokens = tuple(rng.choice(vocabulary) for _ in range(rng.randint(1, 4)))
        names.setdefault(tokens, f"N{index}")
    return names


def test_matcher_equals_the_naive_reference_on_generated_name_sets() -> None:
    rng = random.Random(20261205)  # noqa: S311 - a fixed seed for a reproducible test
    filler = ("paid", "bill", "for", "shree", "ganesh", "sons")
    for _ in range(3000):
        names = _name_set(rng)
        placed = list(rng.choice(list(names)))
        before = [rng.choice(filler) for _ in range(rng.randint(0, 4))]
        after = [rng.choice(filler) for _ in range(rng.randint(0, 4))]
        for tokens in (placed + after, before + placed + after, before + placed, placed):
            assert Matcher(names).find(tokens) == naive(tokens, names), (names, tokens)


def test_every_generated_name_is_masked_at_start_middle_and_end(tmp_path: Path) -> None:
    rng = random.Random(7)  # noqa: S311 - a fixed seed for a reproducible test
    words = ("Shree", "Ganesh", "Traders", "Enterprises", "Sons", "Shree")
    for round_ in range(60):
        names = sorted({" ".join(rng.choice(words) for _ in range(rng.randint(2, 4))) for _ in range(5)})
        masker = _masker(tmp_path / str(round_), *names)
        for name in names:
            for text in (f"{name} paid", f"paid {name} today", f"paid to {name}", name):
                out = masker.scrub(text)
                assert compact(name) not in compact(out), (names, text, out)


# -- N4: glued words and invisible separators in scrub mode -------------------------------------


@pytest.mark.parametrize(
    "text",
    [
        "KumarAgencies",
        "PayKumar Agencies",
        "Kumar Agenciesx",
        "Kumar\u200bAgencies",
        "paid KUMARAGENCIES today",
        "Kumar\u200b\u200bAgencies and Om Builders",
    ],
)
def test_glued_names_are_masked_in_scrub_mode(tmp_path: Path, text: str) -> None:
    out = _masker(tmp_path, "Kumar Agencies", "Om Builders").scrub(text, glued=True)
    assert "kumaragencies" not in compact(out), out
    assert ALIAS_PREFIX in out


def test_scrubbed_book_text_uses_the_glued_search(tmp_path: Path) -> None:
    masker = _masker(tmp_path, "Kumar Agencies")
    assert "kumar" not in masker.mask_text("paid KumarAgencies").casefold()


def test_short_names_are_never_searched_for_glued(tmp_path: Path) -> None:
    masker = _masker(tmp_path, "Om Bk")  # five letters: under the glued minimum
    assert masker.scrub("Ombkx stays", glued=True) == "Ombkx stays"


# -- N6: bounded cost ----------------------------------------------------------------------------


def test_matcher_work_is_linear_on_the_reviewers_crafted_set() -> None:
    """150 names "aaaa bbbb", "aaaa aaaa bbbb", ... over a long run of "aaaa": a per-length or
    per-name search does work proportional to names times text; the automaton stays linear."""
    names = {("aaaa",) * count + ("bbbb",): f"N{count}" for count in range(1, 151)}
    tokens = ["aaaa"] * 20_000 + ["bbbb"]
    steps: list[int] = []
    found = Matcher(names).find(tokens, steps)
    assert steps[0] <= 2 * len(tokens)
    assert found == [(len(tokens) - 151, len(tokens), "N150")]
    small = tokens[-400:]
    assert Matcher(names).find(small) == naive(small, names)


def test_text_longer_than_the_cap_is_withheld_even_in_scrub_mode(tmp_path: Path) -> None:
    masker = _masker(tmp_path, "Kumar Agencies")
    assert masker.mask_text("x" * (MAX_SCRUB_CHARS + 1)) == WITHHELD_TEXT
    assert masker.mask_text("x" * MAX_SCRUB_CHARS) == "x" * MAX_SCRUB_CHARS


# -- N2: short and numeric names never rewrite free text ------------------------------------------


@pytest.mark.parametrize("name", ["2025", "00", "INR", "A", "12 34"])
def test_short_or_numeric_party_names_are_not_searched_in_text(tmp_path: Path, name: str) -> None:
    masker = _masker(tmp_path, name, text="scrub")
    text = "Paid INR 54000.00 on 2025-04-01, ref A-12 34"
    assert masker.scrub(text, glued=True) == text
    assert masker.mask_field("party", name).startswith(ALIAS_PREFIX)  # still aliased when marked
