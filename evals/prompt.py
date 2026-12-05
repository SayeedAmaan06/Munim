"""The prompt every arm gets. The system prompt is word for word the same in every arm.

The user prompt differs in one line: an arm with Munim's tools is told the handle of the books,
which the target opened before the model's first turn (``books_open`` is called by the harness,
so no local path ever goes to the API). An arm without tools is not told of any books it cannot
read. Nothing in either prompt identifies the machine or its user.
"""

from __future__ import annotations

import hashlib
from collections.abc import Mapping

SYSTEM = (
    "You answer audit questions about one Indian company's books for a chartered accountant.\n"
    "Be exact: give amounts in rupees to the paisa, and dates as YYYY-MM-DD.\n"
    "If nothing in the books matches what the question asks for, the answer is: none\n"
    "End your reply with exactly one line of the form\n"
    "ANSWER: <the answer>\n"
    "and put nothing but the answer on that line, in the form the question asks for. "
    "Separate several items with semicolons."
)
HANDLE_LINE = "Books: already opened; pass this snapshot handle to the tools: "
TEMPLATE = "Company: {company}\nFinancial year: {financial_year}\n{books}\nQuestion: {question}"


def user_prompt(case_input: Mapping[str, object], handle: str | None) -> str:
    """The case as the model sees it. ``requires`` and anything else in the input stay out."""
    books = f"{HANDLE_LINE}{handle}\n" if handle else ""
    return TEMPLATE.format(
        company=case_input["company"],
        financial_year=case_input["financial_year"],
        books=books,
        question=case_input["question"],
    )


def prompt_hash() -> str:
    """A hash of the system prompt and the user-prompt template, recorded with every run."""
    return hashlib.sha256(f"{SYSTEM}\x00{HANDLE_LINE}\x00{TEMPLATE}".encode()).hexdigest()
