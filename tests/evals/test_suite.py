"""The suite end to end, through Kasauti, with a scripted client and no network.

The runs here measure the pipeline and the suite (can it pass, can it fail, does a do-nothing
agent get through), never a model.
"""

from __future__ import annotations

import asyncio
import copy
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest
from evals.clients import Script
from kasauti.audit.runner import audit
from kasauti.checks.registry import build_check
from kasauti.compare import compare
from kasauti.gate import decide
from kasauti.loader import load_cases
from kasauti.models import RunResult

from evals import report, run, summary
from tests.evals.conftest import (
    block_network,
    clean_env,
    engine_absent,
    engine_installed,
    perfect,
    run_arm,
    wrong,
)

ARMS = ("no_tools", "munim", "munim_empty")


def _correct(result: RunResult) -> tuple[int, int, int]:
    """(passed, failed, not run) over the ``correct`` results."""
    results = [r for s in result.scores for r in s.results if r.metric == "correct"]
    not_run = sum(1 for r in results if r.error is not None and r.error.startswith("not run:"))
    passed = sum(1 for r in results if r.error is None and r.passed)
    return passed, len(results) - passed - not_run, not_run


def _verdict(result: RunResult) -> str:
    gate = summary.suite(result.manifest.suite).gate
    return decide(compare(None, result, gate), gate).status


@pytest.fixture(scope="module")
def recorded(tmp_path_factory: pytest.TempPathFactory) -> dict[str, Any]:
    """One full scripted run of the default arms by the one command, with sockets blocked."""
    out = tmp_path_factory.mktemp("recorded")
    with pytest.MonkeyPatch.context() as mp:
        clean_env(mp)
        block_network(mp)
        mp.setattr(run, "RESULTS", out / "results")
        mp.setattr(run, "RUNS", out / "runs")
        engine_absent(mp)  # the tests below are about a machine without the private engine
        code = run.main(
            ["--client", "scripted:perfect", "--arms", ",".join(ARMS), "--out", str(out / "run")],
            stamp="test",
        )
        result = {"code": code, "folder": out / "run", "summary": summary.summarise(out / "run")}
    # Return outside the patch: the simulated missing engine must not outlive this run.
    return result


def test_the_suite_reruns_from_one_command_with_no_network(recorded: dict[str, Any]) -> None:
    assert recorded["code"] == 0
    for arm in ARMS:
        assert (recorded["folder"] / f"{arm}.json").exists()
    assert not (recorded["folder"].parent / "results").exists()  # a scripted run publishes nothing
    audit_run = summary.read_run(recorded["folder"].parent / "runs" / run.AUDIT_RUN)
    assert audit_run.manifest.suite == "munim"  # what the eval-gate workflow audits


def test_a_real_run_without_yes_runs_nothing(
    tmp_path: Path, offline: None, capsys: pytest.CaptureFixture[str]
) -> None:
    code = run.main(["--out", str(tmp_path / "never")])
    printed = capsys.readouterr().out
    assert code == 2
    assert "cases: 40" in printed and "upper bound for the run" in printed and "--yes" in printed
    assert not (tmp_path / "never").exists()


def test_a_null_target_fails_the_suite(recorded: dict[str, Any]) -> None:
    audit_summary = recorded["summary"]["audit"]
    assert not audit_summary["broken"]
    assert {n["name"] for n in audit_summary["null_targets"]} == {"empty", "echo", "constant"}
    assert all(not n["let_pass"] for n in audit_summary["null_targets"])


def test_the_audit_is_kasautis_own_on_the_recorded_munim_run(recorded: dict[str, Any]) -> None:
    spec = summary.suite("munim")
    result = summary.read_run(recorded["folder"] / "munim.json")
    checks = [build_check(c, root=summary.EVALS) for c in spec.checks]
    report = asyncio.run(audit(load_cases(summary.CASES, None), list(result.outputs), checks, gate=spec.gate))
    assert not report.broken
    assert report.by_check[0].killed > 0  # planted faults in the answer are caught


def test_an_empty_server_fails_the_suite(recorded: dict[str, Any]) -> None:
    empty = summary.read_run(recorded["folder"] / "munim_empty.json")
    assert _verdict(empty) == "fail"
    assert recorded["summary"]["empty_server"]["verdict"] == "fail"
    # The same scripted agent with the real server passes, so the failure is the server's emptiness.
    assert _verdict(summary.read_run(recorded["folder"] / "munim.json")) in ("pass", "warn")


def test_engine_cases_are_not_run_rather_than_failed_without_the_engine(recorded: dict[str, Any]) -> None:
    for arm in ARMS:
        result = summary.read_run(recorded["folder"] / f"{arm}.json")
        _, _, not_run = _correct(result)
        assert not_run == 5
        engine_ids = {c.id for c in load_cases(summary.CASES, None) if "tds_engine" in c.tags}
        outputs = {o.case_id: o.output for o in result.outputs}
        assert all(outputs[i]["status"] == "not_run" for i in engine_ids)
    assert _verdict(summary.read_run(recorded["folder"] / "munim.json")) != "error"


def test_results_report_success_tool_calls_and_tokens_per_task_with_intervals(
    recorded: dict[str, Any],
) -> None:
    from evals import figures

    for arm, rows in recorded["summary"]["arms"].items():
        for estimate in (
            figures.success(rows),
            figures.mean_interval(
                list(figures.per_unit(rows, figures.QUANTITIES["tool calls run"]).values())
            ),
            figures.mean_interval(list(figures.per_unit(rows, figures.QUANTITIES["input tokens"]).values())),
            figures.mean_interval(list(figures.per_unit(rows, figures.QUANTITIES["output tokens"]).values())),
        ):
            assert estimate is not None and estimate.low is not None and estimate.high is not None, arm
            assert estimate.low <= estimate.mean <= estimate.high
    arms = recorded["summary"]["arms"]
    delta = figures.paired_success(arms["no_tools"], arms["munim"])
    assert delta is not None and delta.low is not None and delta.high is not None and delta.n == 35
    assert figures.detectable(delta.n, delta.discordant).assumed[0.3] is not None


def test_an_error_or_a_limit_stop_stays_in_the_denominator_as_a_failure(recorded: dict[str, Any]) -> None:
    from evals import figures

    rows = copy.deepcopy(recorded["summary"]["arms"]["munim"])
    before = figures.success(rows)
    rows[0]["trials"][0]["outcome"] = "error"
    rows[1]["trials"][0]["outcome"] = "step_limit"
    after = figures.success(rows)
    assert before is not None and after is not None
    assert after.n == before.n == 35 and after.mean == pytest.approx(before.mean - 2 / 35)
    counts = figures.outcome_counts(rows)
    assert (counts["error"], counts["step_limit"], counts["not_run"]) == (1, 1, 5)


def test_arms_that_ran_different_cases_or_models_are_refused(recorded: dict[str, Any]) -> None:
    folder = recorded["folder"]
    runs = {a: summary.read_run(folder / f"{a}.json") for a in ("no_tools", "munim")}
    arms = copy.deepcopy({a: recorded["summary"]["arms"][a] for a in runs})
    summary.check_comparable(runs, arms)
    arms["munim"][0]["trials"][0]["outcome"] = "not_run"
    with pytest.raises(summary.IncomparableRunsError, match="different cases"):
        summary.check_comparable(runs, arms)


def test_an_incomplete_run_is_not_published_unless_allowed(
    recorded: dict[str, Any],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    built: list[bool] = []
    monkeypatch.setattr(run, "RESULTS", tmp_path / "results")

    def fake_main(argv: list[str]) -> int:
        built.append(True)
        return 0

    monkeypatch.setattr(report, "main", fake_main)
    broken = {**recorded["summary"], "complete": False, "errors": 2}
    assert not run._publish(broken, "s1", allow_incomplete=False)
    assert "incomplete" in capsys.readouterr().out and not (tmp_path / "results").exists() and not built
    assert run._publish(broken, "s2", allow_incomplete=True)
    assert (tmp_path / "results" / "s2.json").exists() and built == [True]


def test_a_real_run_from_an_uncommitted_checkout_is_refused(
    tmp_path: Path, offline: None, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(run, "munim_commit", lambda: "abc+dirty")
    assert run.main(["--yes", "--out", str(tmp_path / "never")]) == 2
    assert "uncommitted" in capsys.readouterr().out and not (tmp_path / "never").exists()


def _ungrounded(script: Script) -> Script:
    return Script(steps=script.steps, grounded=False)


def test_a_perfect_agent_scores_40_of_40(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, offline: None
) -> None:
    # The no-tools arm is the quickest path through Kasauti; ungrounded, the script answers anyway.
    result = run_arm(monkeypatch, tmp_path, "no_tools", _ungrounded(perfect()), engine=True)
    assert _correct(result) == (40, 0, 0)


def test_a_wrong_agent_scores_0(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, offline: None) -> None:
    result = run_arm(monkeypatch, tmp_path, "no_tools", _ungrounded(wrong()), engine=True)
    assert _correct(result) == (0, 40, 0)


def test_the_gate_audit_command_passes_on_the_committed_self_test_run() -> None:
    """What the eval-gate workflow runs, with no recorded file outside git and no network."""
    selftest = summary.EVALS.parent / "tests" / "evals" / "data" / "selftest" / "munim.json"
    command = [sys.executable, "-m", "kasauti", "audit", "--config", str(summary.CONFIG), "--suite", "munim"]
    done = subprocess.run([*command, "--run", str(selftest)], capture_output=True, text=True, check=False)  # noqa: S603
    assert done.returncode == 0, done.stdout + done.stderr
    assert "SUITE: SOUND" in done.stdout


def test_the_number_of_cases_run_follows_whether_the_engine_is_installed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, offline: None
) -> None:
    result = run_arm(monkeypatch, tmp_path, "no_tools", _ungrounded(perfect()))
    expected = (40, 0, 0) if engine_installed() else (35, 0, 5)
    assert _correct(result) == expected


def test_the_engine_absence_simulation_hides_the_audit_tools(monkeypatch: pytest.MonkeyPatch) -> None:
    from evals import arms, toolhost
    from munim import registry

    engine_absent(monkeypatch)
    assert not toolhost.engine_available() and not arms.engine_available()  # type: ignore[attr-defined]
    assert {"tds_exceptions", "tds_disallowance"}.isdisjoint(t.doc.name for t in registry.load_tools())
