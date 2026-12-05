"""The check Kasauti runs on every output: is the final answer exactly the expected one?

An output marked ``not_run`` (a case that needs the private TDS engine, on a machine without
it) is reported as a check error naming why, never as a failure: Kasauti then leaves it out of
the metric and the pairing, and the report lists it as not run.
"""

from __future__ import annotations

from typing import Any

from kasauti.models import Case, CaseOutput, CheckResult

from evals.answers import matches

NOT_RUN_PREFIX = "not run:"
NOT_RUN_DETAIL = f"{NOT_RUN_PREFIX} the case needs the TDS audit tools, which are not installed"


def score(case: Case, out: CaseOutput) -> bool | CheckResult:
    output: Any = out.output
    if not isinstance(output, dict):
        return False
    if output.get("status") == "not_run":
        return CheckResult(check="custom", metric="correct", score=0.0, passed=False, error=NOT_RUN_DETAIL)
    answer = output.get("answer")
    return matches(
        str(case.expected["kind"]), case.expected["answer"], answer if isinstance(answer, str) else None
    )
