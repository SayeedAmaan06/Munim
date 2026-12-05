"""Record an eval run: every arm through Kasauti, then the summary and the results page.

    uv run --group evals python -m evals.run            # prints the plan and stops
    uv run --group evals python -m evals.run --yes      # runs it with the real model

Before anything runs it prints the number of cases, arms and trials and an upper bound on the
tokens the configured limits allow, and a real run needs ``--yes``: it spends the owner's money.
The scripted client (``--client scripted:perfect``, ``scripted:wrong`` or ``scripted:<file>``)
needs no key and no network; its results are a pipeline self-test, never a model result.

Raw Kasauti run files go to ``evals/runs/<stamp>/`` (git-ignored). A real run's summary goes to
``evals/results/<stamp>.json`` (committed) and ``docs/results.md`` is rebuilt from the summaries.
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import shutil
import sys
from collections.abc import Sequence
from pathlib import Path
from typing import Any

from kasauti.pipeline import run_once

from evals import report, scripts
from evals.config import (
    ENV_CLIENT,
    ENV_CONFIRMED,
    ENV_EFFORT,
    ENV_MODEL,
    LIMITS,
    SCRIPTED_PREFIX,
    RunSettings,
    settings_from,
    token_bound,
)
from evals.provenance import meta, munim_commit
from evals.summary import CASES, CONFIG, EVALS, summarise, write_run

RUNS = EVALS / "runs"
RESULTS = EVALS / "results"
# The empty-server arm sends the same requests as no_tools once the harness cannot open books
# for it, so a real run leaves it out; the self-test and the tests run it.
DEFAULT_ARMS = ("no_tools", "munim")
AUDIT_RUN = "audit.json"


def _cases() -> list[dict[str, object]]:
    return [json.loads(line) for line in CASES.read_text(encoding="utf-8").splitlines() if line]


def plan_text(arms: Sequence[str], trials: int, settings: RunSettings) -> str:
    cases = _cases()
    bound = token_bound()
    runs = len(cases) * len(arms) * trials
    return "\n".join(
        [
            f"cases: {len(cases)}   arms: {', '.join(arms)}   trials: {trials}   case runs: {runs}",
            (
                f"client: {settings.client}   model: {settings.model}   effort: {settings.effort}"
                if settings.scripted_path is None
                else "client: scripted (no model is called, no key is read; a pipeline self-test)"
            ),
            f"limits per case: {LIMITS.max_turns} model calls of at most {LIMITS.max_output_tokens} output "
            f"tokens, {LIMITS.max_input_tokens_per_case:,} input tokens in all, {LIMITS.max_tool_calls} tool "
            f"calls, tool results cut at {LIMITS.max_tool_result_chars:,} characters",
            f"upper bound per case: {bound.input_tokens:,} input + {bound.output_tokens:,} output tokens",
            f"upper bound for the run: {bound.input_tokens * runs:,} input + "
            f"{bound.output_tokens * runs:,} output tokens",
        ]
    )


def _client_value(choice: str, out: Path) -> str:
    """The value of MUNIM_EVAL_CLIENT; the scripted presets are written into the run folder."""
    if choice in ("scripted:perfect", "scripted:wrong"):
        path = out / f"script-{choice.split(':')[1]}.json"
        scripts.build(_cases(), perfect=choice.endswith("perfect")).dump(path)
        return f"{SCRIPTED_PREFIX}{path}"
    return choice


def record(out: Path, arms: Sequence[str], trials: int, cache: Path) -> None:
    for arm in arms:
        run = run_once(CONFIG, arm, trials=trials, cache_dir=cache)
        write_run(run, out / f"{arm}.json")


def _parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="python -m evals.run", description=__doc__.split("\n\n")[0])
    p.add_argument("--yes", action="store_true", help="run with the real model; it spends money")
    p.add_argument("--arms", default=",".join(DEFAULT_ARMS), help="comma-separated suites of kasauti.yaml")
    p.add_argument("--trials", type=int, default=1, help="repetitions per case (default 1)")
    p.add_argument(
        "--client", default="anthropic", help="anthropic, scripted:perfect, scripted:wrong or scripted:<file>"
    )
    p.add_argument("--model", default=None, help="model id (default claude-sonnet-5-5)")
    p.add_argument("--effort", default=None, help="low, medium, high (default), xhigh or max")
    p.add_argument("--out", type=Path, default=None, help="run folder (default evals/runs/<stamp>)")
    p.add_argument(
        "--cache-dir", type=Path, default=None, help="reuse a Kasauti output cache to resume a run"
    )
    p.add_argument("--allow-incomplete", action="store_true", help="publish a run with infrastructure errors")
    p.add_argument(
        "--allow-dirty", action="store_true", help="record a real run from an uncommitted checkout"
    )
    return p


def _set_env(args: argparse.Namespace, client: str) -> RunSettings:
    os.environ[ENV_CLIENT] = client
    for name, value in ((ENV_MODEL, args.model), (ENV_EFFORT, args.effort)):
        if value:
            os.environ[name] = value
    return settings_from()


def _publish(summary: dict[str, Any], stamp: str, allow_incomplete: bool) -> bool:
    """Write the summary and rebuild the page; refuse an incomplete run unless allowed."""
    if not summary["complete"] and not allow_incomplete:
        sys.stdout.write(
            f"The run is incomplete: {summary['errors']} case-trials hit an infrastructure error. "
            "Nothing was published; re-run (use --cache-dir to resume) or pass --allow-incomplete.\n"
        )
        return False
    RESULTS.mkdir(exist_ok=True)
    body = json.dumps(summary, indent=1) + "\n"
    (RESULTS / f"{stamp}.json").write_text(body, encoding="utf-8", newline="\n")
    report.main([])
    return True


def main(argv: Sequence[str] | None = None, *, stamp: str | None = None) -> int:
    args = _parser().parse_args(argv)
    arms = [a.strip() for a in args.arms.split(",") if a.strip()]
    stamp = stamp or dt.datetime.now(dt.UTC).strftime("%Y%m%dT%H%M%SZ")
    out = args.out or RUNS / stamp
    real = not args.client.startswith(SCRIPTED_PREFIX)
    settings = _set_env(args, args.client if real else "scripted:planned")
    sys.stdout.write(plan_text(arms, args.trials, settings) + "\n")
    if real and not args.yes:
        sys.stdout.write("A real run spends money. Nothing ran. Re-run with --yes to start it.\n")
        return 2
    if real and munim_commit().endswith("+dirty") and not args.allow_dirty:
        sys.stdout.write(
            "The checkout has uncommitted changes, so the run could not be traced. Commit first.\n"
        )
        return 2
    out.mkdir(parents=True, exist_ok=True)
    settings = _set_env(args, _client_value(args.client, out))
    os.environ[ENV_CONFIRMED] = "1" if real else "0"
    body = json.dumps(meta(settings, arms, args.trials), indent=1) + "\n"
    (out / "meta.json").write_text(body, encoding="utf-8", newline="\n")
    record(out, arms, args.trials, args.cache_dir or out / "cache")
    if "munim" in arms:
        # The latest recorded Munim run, kept for a local `kasauti audit --run`.
        RUNS.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(out / "munim.json", RUNS / AUDIT_RUN)
    summary = summarise(out)
    sys.stdout.write(report.arm_lines(summary) + "\n")
    if real and not _publish(summary, stamp, args.allow_incomplete):
        return 1
    return 0 if summary["complete"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
