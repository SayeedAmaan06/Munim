"""Reduce a folder of Kasauti run files to the summary the results page is built from.

A run folder holds ``meta.json`` (written by ``evals.run``) and one Kasauti run file per arm
(``<arm>.json``). The summary keeps, per arm and case and trial, the outcome (correct, wrong,
no answer line, step limit, token budget, refusal, max tokens, error, or not run), the answer
line the agent gave, the tools it ran, its tokens and its wall time; Kasauti's benchmark audit;
and whether the run is complete (no infrastructure error in any arm). It holds no prompt and no
tool result. It refuses arms that ran different case files or different cases, or that were
answered by different models.
"""

from __future__ import annotations

import asyncio
import json
from collections import Counter
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from kasauti.audit.runner import audit
from kasauti.checks.registry import build_check
from kasauti.compare import compare
from kasauti.config import load_config
from kasauti.gate import decide
from kasauti.loader import cases_hash, load_cases
from kasauti.models import Case, CaseOutput, CaseScore, GateSpec, RunResult, SuiteConfig

from evals.scoring import NOT_RUN_PREFIX

EVALS = Path(__file__).resolve().parent
CONFIG = EVALS / "kasauti.yaml"
CASES = EVALS / "cases.jsonl"
METRIC = "correct"
ARM_ORDER = ("no_tools", "munim", "munim_masked", "munim_empty")
COMPARISONS = (("no_tools", "munim"), ("no_tools", "munim_masked"), ("munim", "munim_masked"))
SUMMARY_SCHEMA = 2
# Agent statuses that are their own outcome; an answered case is correct or wrong.
LIMIT_STATUSES = frozenset({"no_answer_line", "step_limit", "budget", "refusal", "max_tokens"})


class IncomparableRunsError(ValueError):
    """The arms of a run differ in something that would make comparing them meaningless."""


def suite(name: str) -> SuiteConfig:
    return load_config(CONFIG).suite(name)


def read_run(path: Path) -> RunResult:
    return RunResult.model_validate_json(path.read_text(encoding="utf-8"))


def write_run(run: RunResult, path: Path) -> None:
    path.write_text(run.model_dump_json(), encoding="utf-8", newline="\n")


def current_cases_hash() -> str:
    return cases_hash(load_cases(CASES, None))


def _tag(case: Case, prefix: str) -> str:
    return next((t[len(prefix) :] for t in case.tags if t.startswith(prefix)), "")


def outcome(out: CaseOutput, score: CaseScore | None) -> str:
    result = next((r for r in (score.results if score else []) if r.metric == METRIC), None)
    if out.error is not None or result is None:
        return "error"
    if result.error is not None:
        return "not_run" if result.error.startswith(NOT_RUN_PREFIX) else "error"
    if result.passed:
        return "correct"
    status = out.output.get("status") if isinstance(out.output, dict) else None
    return str(status) if status in LIMIT_STATUSES else "wrong"


def _trial(out: CaseOutput, score: CaseScore | None) -> dict[str, Any]:
    llm = [e for e in out.trace if e.kind == "llm_call"]
    calls = [e for e in out.trace if e.kind == "tool_call"]
    run = [e for e in calls if e.attrs.get("executed", True)]
    answer = out.output.get("answer") if isinstance(out.output, dict) else None

    def tokens(key: str) -> int:
        return sum(int(e.attrs.get(key, 0) or 0) for e in llm)

    return {
        "outcome": outcome(out, score),
        "answer": answer if isinstance(answer, str) else None,
        "tool_calls": len(run),
        "tool_calls_refused": len(calls) - len(run),
        "tool_result_chars": sum(int(e.attrs.get("result_chars", 0) or 0) for e in run),
        "tools": [e.name for e in run],
        "steps": len(llm),
        "input_tokens": tokens("input_tokens"),
        "output_tokens": tokens("output_tokens"),
        "cache_read_tokens": tokens("cache_read_tokens"),
        "cache_write_tokens": tokens("gen_ai.usage.cache_write.input_tokens"),
        "wall_ms": round(out.latency_ms),
    }


def arm_rows(run: RunResult, cases: Mapping[str, Case]) -> list[dict[str, Any]]:
    scores = {(s.case_id, s.trial): s for s in run.scores}
    rows: dict[str, dict[str, Any]] = {}
    for out in sorted(run.outputs, key=lambda o: (o.case_id, o.trial)):
        case = cases[out.case_id]
        row = rows.setdefault(
            out.case_id,
            {
                "id": out.case_id,
                "family": _tag(case, "family:"),
                "difficulty": _tag(case, "difficulty:"),
                "kind": case.expected.get("kind"),
                "engine": "tds_engine" in case.tags,
                "trials": [],
            },
        )
        row["trials"].append(_trial(out, scores.get((out.case_id, out.trial))))
    order = list(cases)
    return sorted(rows.values(), key=lambda r: order.index(r["id"]))


def response_models(run: RunResult) -> list[str]:
    found = {str(e.attrs.get("response_model")) for o in run.outputs for e in o.trace if e.kind == "llm_call"}
    return sorted(found)


def _ran(rows: list[dict[str, Any]]) -> list[str]:
    return [r["id"] for r in rows if any(t["outcome"] != "not_run" for t in r["trials"])]


def _unexplained_not_run(arms: Mapping[str, list[dict[str, Any]]], engine_available: bool) -> list[str]:
    """Cases not run for any reason but the documented one: the private engine is not installed."""
    found = {
        r["id"]
        for rows in arms.values()
        for r in rows
        if any(t["outcome"] == "not_run" for t in r["trials"]) and (engine_available or not r["engine"])
    }
    return sorted(found)


def check_comparable(runs: Mapping[str, RunResult], arms: Mapping[str, list[dict[str, Any]]]) -> None:
    """Refuse arms that ran different case files, different cases or different models."""
    if len({r.manifest.cases_hash for r in runs.values()}) > 1:
        raise IncomparableRunsError("the arms ran different case files")
    if len({tuple(_ran(rows)) for rows in arms.values()}) > 1:
        raise IncomparableRunsError("the arms ran different cases")
    if len({tuple(m) for m in (response_models(r) for r in runs.values()) if m}) > 1:
        raise IncomparableRunsError("the arms were answered by different models")


def _audit(run: RunResult, cases: list[Case], spec: SuiteConfig) -> dict[str, Any]:
    checks = [build_check(c, root=EVALS) for c in spec.checks]
    report = asyncio.run(audit(cases, list(run.outputs), checks, gate=spec.gate, seed=spec.gate.seed))
    return {
        "audited_arm": run.manifest.suite,
        "broken": report.broken,
        "reasons": list(report.reasons),
        "kill_rate": report.kill_rate,
        "killed": report.killed,
        "survived": len(report.survived),
        "survivors_by_field": dict(sorted(Counter(s.path for s in report.survived).items())),
        "null_targets": [
            {"name": n.name, "let_pass": n.let_pass, "level": n.pass_rates.get(METRIC)}
            for n in report.null_targets
        ],
    }


def empty_server_verdict(run: RunResult, gate: GateSpec) -> dict[str, Any]:
    cmp = compare(None, run, gate)
    verdict = decide(cmp, gate)
    level = next((d.head for d in cmp.deltas if d.metric == METRIC), None)
    return {"verdict": verdict.status, "level": level, "reasons": list(verdict.reasons)}


def summarise(folder: Path) -> dict[str, Any]:
    """The summary of one run folder. Makes no target call and no network call."""
    meta = json.loads((folder / "meta.json").read_text(encoding="utf-8"))
    loaded = load_cases(CASES, None)
    cases = {c.id: c for c in loaded}
    runs = {arm: read_run(folder / f"{arm}.json") for arm in ARM_ORDER if (folder / f"{arm}.json").exists()}
    arms = {arm: arm_rows(r, cases) for arm, r in runs.items()}
    check_comparable(runs, arms)
    errors = sum(1 for rows in arms.values() for r in rows for t in r["trials"] if t["outcome"] == "error")
    missing = sorted(
        {c for arm in arms.values() for c in set(cases) - {r["id"] for r in arm}}, key=list(cases).index
    )
    unexplained = _unexplained_not_run(arms, bool(meta.get("engine_available")))
    audited = runs.get("munim") or next(iter(runs.values()))
    gate = suite(audited.manifest.suite).gate
    return {
        "schema": SUMMARY_SCHEMA,
        "meta": meta,
        "complete": errors == 0 and not missing and not unexplained,
        "errors": errors,
        "missing": missing,
        "unexplained_not_run": unexplained,
        "manifest": {
            arm: {"started_at": r.manifest.started_at.isoformat(), "git_sha": r.manifest.git_sha,
                  "cases_hash": r.manifest.cases_hash, "kasauti_version": r.manifest.kasauti_version,
                  "trials": r.manifest.trials, "response_models": response_models(r)}
            for arm, r in runs.items()
        },
        "arms": arms,
        "audit": _audit(audited, loaded, suite(audited.manifest.suite)),
        "empty_server": empty_server_verdict(runs["munim_empty"], gate) if "munim_empty" in runs else None,
    }  # fmt: skip
