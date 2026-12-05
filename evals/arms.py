"""The arms of the comparison, as functions Kasauti's ``python`` target calls with a case input.

- ``no_tools``: the model gets the company, the year and the question, and no tools.
- ``munim``: the same plus Munim's tools, from the real server in full privacy mode, and the
  handle of the books, which the harness opens itself (no local path reaches the model).
- ``munim_masked``: as ``munim`` in masked mode. A name the model gives as an alias is mapped
  back to the party it stands for by the server's own Masker for that snapshot before scoring.
- ``munim_empty``: as ``munim`` with a server that lists no tools: the benchmark audit's
  do-nothing arm, which must fail the suite. With no books to open it sends what ``no_tools`` sends.

A case that needs the private TDS engine is not run in any arm when the engine is absent, so
the arms stay paired; its output says ``not_run`` and the check reports it as not run.
"""

from __future__ import annotations

import json
import re
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal

from evals.agent import Outcome, run_agent
from evals.clients import make_client
from evals.config import ACME, COMPANY, FINANCIAL_YEAR, settings_from
from evals.prompt import SYSTEM, user_prompt
from evals.toolhost import ToolHost, ToolSet, engine_available, open_host, server_settings
from munim.constants import ALIAS_PREFIX
from munim.privacy import Masker
from munim.protocols import Privacy
from munim.sources.files import FolderSource

ENGINE = "tds_engine"


class BooksNotOpenedError(RuntimeError):
    """books_open failed in an arm that has it; Kasauti records the case as an errored output."""


NOT_RUN = "not_run"


@dataclass(frozen=True)
class Arm:
    name: str
    tools: ToolSet | Literal["none"]
    privacy: Privacy = "full"


ARMS = {
    arm.name: arm
    for arm in (
        Arm("no_tools", "none"),
        Arm("munim", "all"),
        Arm("munim_masked", "all", "masked"),
        Arm("munim_empty", "empty"),
    )
}


_ALIAS = re.compile(rf"{re.escape(ALIAS_PREFIX)}-[A-Z]-[0-9a-f]+")


def _unmask(answer: str | None, state_dir: Path) -> str | None:
    """Each alias in the answer replaced by the real value it stands for in this snapshot.

    The server's own Masker for the snapshot does the lookup, so only an alias the server issued
    for these books maps back; any other text is left as it is.
    """
    if answer is None:
        return None
    books = FolderSource(ACME, COMPANY, roots=(ACME.parent,)).load()
    masker = Masker.for_books("masked", state_dir, books)
    return _ALIAS.sub(lambda m: str(masker.unmask(m.group(0))), answer)


async def open_books(host: ToolHost) -> str | None:
    """The harness opens the books, so the export folder's local path never reaches the model."""
    if "books_open" not in host.names:
        return None
    args = {"source": "files", "path": str(ACME), "company": COMPANY, "financial_year": FINANCIAL_YEAR}
    opened = await host.call("books_open", args)
    handle = None if opened.is_error else json.loads(opened.text).get("handle")
    if not isinstance(handle, str) or not handle:
        # The server could not open the books: an infrastructure error, never a wrong answer.
        raise BooksNotOpenedError("the server could not open the eval books")
    return handle


async def _outcome(arm: Arm, case_input: dict[str, Any], state_dir: Path) -> Outcome:
    client = make_client(settings_from(), str(case_input["question"]))
    try:
        if arm.tools == "none":
            return await run_agent(client, None, SYSTEM, user_prompt(case_input, None))
        settings = server_settings(state_dir, arm.privacy, ACME.parent)
        failed: BooksNotOpenedError | None = None
        async with open_host(settings, arm.tools) as host:
            try:
                handle = await open_books(host)
            except BooksNotOpenedError as error:
                failed = error  # raised below, outside the MCP client's task group
            else:
                return await run_agent(client, host, SYSTEM, user_prompt(case_input, handle))
        raise failed
    finally:
        await client.aclose()


async def run_case(arm_name: str, case_input: dict[str, Any]) -> dict[str, Any]:
    arm = ARMS[arm_name]
    requires = case_input.get("requires") or []
    if ENGINE in requires and not engine_available():
        return {"answer": None, "status": NOT_RUN, "_kasauti": {"trace": []}}
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
        state_dir = Path(tmp)
        outcome = await _outcome(arm, case_input, state_dir)
        answer = _unmask(outcome.answer, state_dir) if arm.privacy == "masked" else outcome.answer
    result: dict[str, Any] = {
        "answer": answer,
        "status": outcome.status,
        "_kasauti": {"trace": outcome.trace},
    }
    if arm.privacy == "masked":
        result["answer_as_given"] = outcome.answer
    return result
