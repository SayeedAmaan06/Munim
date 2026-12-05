"""No expected answer reaches the agent through the prompt, the tool descriptions or the case ids."""

from __future__ import annotations

from pathlib import Path

from evals.config import ACME
from evals.leaks import answer_strings, leaks_into
from evals.prompt import SYSTEM, user_prompt
from evals.toolhost import open_host, server_settings

from tests.evals.conftest import cases
from tests.evals.test_cases import question_and_form

HANDLE = "files_0123456789abcdef"


def test_no_expected_answer_appears_in_the_prompt_the_agent_is_given() -> None:
    # The system prompt is one constant for every case, and each question ends with one of a few
    # fixed answer forms ("yes or no" names both answers), so the check runs on the rest.
    for case in cases():
        body, _ = question_and_form(case)
        given = {**case["input"], "question": body}
        for handle in (None, HANDLE):
            prompt = user_prompt(given, handle)
            assert not leaks_into(answer_strings(case["expected"]), prompt), case["id"]
            assert "tds_engine" not in prompt


def test_no_local_path_or_user_goes_into_a_request() -> None:
    home = str(Path.home())
    for case in cases():
        for handle in (None, HANDLE):
            text = SYSTEM + user_prompt(case["input"], handle)
            assert str(ACME) not in text and home not in text and "fixtures" not in text
    assert "acme" not in user_prompt(cases()[0]["input"], None).casefold().replace("acme traders", "")


async def test_no_expected_answer_appears_in_the_tool_descriptions(tmp_path: Path) -> None:
    async with open_host(server_settings(tmp_path, "full", ACME.parent), "all") as host:
        listing = str(host.specs)
    for case in cases():
        assert not leaks_into(answer_strings(case["expected"], include_trivial=False), listing), case["id"]


def test_the_leak_search_finds_every_written_form_of_an_answer() -> None:
    amount = answer_strings({"kind": "amount", "answer": "648000.00"})
    assert {"648000.00", "648,000.00", "6,48,000", "648000"} <= amount
    assert leaks_into(amount, "The rent was 6,48,000 in all.")
    assert not leaks_into(amount, "The rent was 1648000.00.")
    date = answer_strings({"kind": "date", "answer": "2025-06-15"})
    assert leaks_into(date, "paid on 15 June 2025") and leaks_into(date, "paid 15/06/2025")
    assert not leaks_into({"DOM/0491"}, "DOM/04910")
    assert answer_strings({"kind": "count", "answer": 8}, include_trivial=False) == set()
    assert answer_strings({"kind": "set", "answer": [["5", "5%"]]}) == {"5", "5%"}
