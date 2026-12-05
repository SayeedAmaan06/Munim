"""Scripts for the scripted client: a perfect agent, a wrong agent, for pipeline self-tests.

Both call one tool of the case's family (with the handle the harness gives) before answering, so the server,
the agent loop and the trace are exercised for real. The perfect agent answers the expected
answer; with ``grounded`` set it answers ``not shown`` when a tool call failed, so on an empty
server it has nothing to stand on. The wrong agent answers a value of the right kind that is
never the expected one. These measure the pipeline, never a model.
"""

from __future__ import annotations

import datetime as dt
from collections.abc import Mapping, Sequence
from decimal import Decimal
from typing import Any

from evals.clients import HANDLE, Script

SEARCH = {"call": "ledger_search", "args": {"handle": HANDLE, "query": ""}}
RECONCILE = {"call": "gstr2b_reconcile", "args": {"handle": HANDLE, "period": "2025-10"}}
FAMILY_TOOL = {"gst": RECONCILE, "multistep": RECONCILE}


def _family(case: Mapping[str, Any]) -> str:
    return next(str(t)[7:] for t in case["tags"] if str(t).startswith("family:"))


def _first(answer: object) -> str:
    """One written form of an expected answer: the first spelling of each item."""
    if isinstance(answer, list):
        items = [_first(item) for item in answer]
        return items[0] if items and not isinstance(answer[0], list) else "; ".join(items)
    return str(answer)


def right_answer(case: Mapping[str, Any]) -> str:
    return _first(case["expected"]["answer"])


def wrong_answer(case: Mapping[str, Any]) -> str:
    kind, answer = case["expected"]["kind"], case["expected"]["answer"]
    fixed = {"none": "0.00", "not_shown": "0.00", "text": "no such entry in these books"}
    if kind in fixed:
        return fixed[kind]
    if kind == "amount":
        return str(Decimal(str(answer)) + Decimal("1.00"))
    if kind == "count":
        return str(int(answer) + 1)
    if kind == "date":
        return (dt.date.fromisoformat(str(answer)) + dt.timedelta(days=1)).isoformat()
    if kind == "yesno":
        return "no" if answer == "yes" else "yes"
    return _first(answer[:-1]) if len(answer) > 1 else "nothing here"


def _steps(case: Mapping[str, Any], answer: str) -> list[dict[str, Any]]:
    return [FAMILY_TOOL.get(_family(case), SEARCH), {"answer": answer}]


def build(cases: Sequence[Mapping[str, Any]], *, perfect: bool, grounded: bool = True) -> Script:
    pick = right_answer if perfect else wrong_answer
    return Script(
        steps={str(c["input"]["question"]): _steps(c, pick(c)) for c in cases},
        grounded=grounded,
    )
