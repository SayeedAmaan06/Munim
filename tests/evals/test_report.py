"""The results page is generated from run files, says plainly what it is, and invents nothing."""

from __future__ import annotations

import json
import shutil
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from evals.provenance import TOOLS_LOCK, file_hash
from evals.scoring import NOT_RUN_DETAIL
from evals.summary import IncomparableRunsError, current_cases_hash, read_run, summarise
from kasauti.models import RunResult

from evals import report

PAGE = report.PAGE


@pytest.fixture(scope="module")
def selftest() -> dict[str, Any]:
    return summarise(report.SELFTEST)


def _as_model(selftest: dict[str, Any], **changes: Any) -> dict[str, Any]:
    fake: dict[str, Any] = json.loads(json.dumps(selftest))
    fake["meta"] = {**fake["meta"], "client": "anthropic", "model": "model-under-test", "effort": "high"}
    fake.update(changes)
    return fake


def test_the_results_page_is_generated_from_run_files_not_typed(selftest: dict[str, Any]) -> None:
    assert PAGE.read_text(encoding="utf-8") == report.render(report.model_summaries(), selftest)
    assert "generated from run files" in PAGE.read_text(encoding="utf-8")


def test_the_committed_self_test_was_recorded_on_the_current_cases(selftest: dict[str, Any]) -> None:
    now = current_cases_hash()
    assert selftest["meta"]["cases_hash"] == now
    for path in report.SELFTEST.glob("*.json"):
        if path.name != "meta.json":
            assert read_run(path).manifest.cases_hash == now, path.name


def test_a_run_on_another_case_file_is_refused(selftest: dict[str, Any]) -> None:
    stale = _as_model(selftest)
    stale["meta"]["cases_hash"] = "0" * 64
    with pytest.raises(IncomparableRunsError, match="another case file"):
        report.render([stale], selftest)


def test_with_no_model_run_the_page_says_so_and_gives_the_commands(selftest: dict[str, Any]) -> None:
    page = report.render([], selftest)
    assert "No model run has been recorded yet" in page
    assert "python -m evals.run --yes" in page and "ANTHROPIC_API_KEY" in page
    model_part = page.split("## Method")[0]
    assert "|" not in model_part  # no table of numbers outside the labelled self-test


def test_scripted_numbers_are_labelled_as_a_pipeline_self_test(selftest: dict[str, Any]) -> None:
    page = report.render([], selftest)
    section = page.split("## Pipeline self-test (scripted client, not a model result)")[1]
    assert "These numbers measure the pipeline, not a model." in section
    assert "client `scripted`" in section


def test_a_recorded_model_run_gets_its_own_section_with_every_figure(
    selftest: dict[str, Any], tmp_path: Path
) -> None:
    (tmp_path / "a.json").write_text(json.dumps(_as_model(selftest)), encoding="utf-8")
    (tmp_path / "b.json").write_text(json.dumps(selftest), encoding="utf-8")  # scripted: skipped
    runs = report.model_summaries(tmp_path)
    assert len(runs) == 1
    page = report.render(runs, selftest)
    section = page.split("### model-under-test")[1].split("## Method")[0]
    for needle in (
        "Success [95% interval]",
        "Success among answered trials",
        "step limit",
        "token budget",
        "refusal",
        "max tokens",
        "tool calls run",
        "input tokens",
        "output tokens",
        "minus No tools",
        "smallest true difference in success",
        "35 of 40 cases ran",
        "a full 40-case result needs it installed",
        "no correction for multiple comparisons",
        "Benchmark audit",
        "model configured `model-under-test`",
    ):
        assert needle in section, needle
    assert report.model_summaries(tmp_path / "missing") == []


def test_an_incomplete_run_is_flagged_at_the_top_of_the_page(selftest: dict[str, Any]) -> None:
    page = report.render([_as_model(selftest, complete=False, errors=3)], selftest)
    top = page.split("## Model runs")[0]
    assert "3 case-trials with an infrastructure error" in top


def test_the_page_shows_method_model_and_audit(selftest: dict[str, Any]) -> None:
    page = report.render([], selftest)
    for needle in (
        "## Method",
        "claude-sonnet-5-5",
        "paired Bayesian",
        "Wilson",
        "scoring is\n  strict",
        "Do-nothing targets",
        "gate verdict **fail**",
        "The 5 cases that need the private TDS engine were excluded from both arms",
    ):
        assert needle in page, needle


def test_the_self_test_sample_holds_no_machine_path() -> None:
    for path in report.SELFTEST.glob("*.json"):
        text = path.read_text(encoding="utf-8")
        assert str(report.REPO) not in text and json.dumps(str(report.REPO))[1:-1] not in text
        assert str(Path.home()) not in text and json.dumps(str(Path.home()))[1:-1] not in text


def _copy_selftest(tmp_path: Path) -> Path:
    folder = tmp_path / "run"
    shutil.copytree(report.SELFTEST, folder)
    return folder


def _edit_run(folder: Path, arm: str, edit: Callable[[RunResult], RunResult]) -> None:
    path = folder / f"{arm}.json"
    path.write_text(edit(read_run(path)).model_dump_json(), encoding="utf-8")


def test_a_case_missing_from_a_run_file_makes_the_run_incomplete(tmp_path: Path) -> None:
    folder = _copy_selftest(tmp_path)

    def drop(run: RunResult) -> RunResult:
        keep = [o for o in run.outputs if o.case_id != "lookup-01"]
        scores = [s for s in run.scores if s.case_id != "lookup-01"]
        return run.model_copy(update={"outputs": keep, "scores": scores})

    for arm in ("no_tools", "munim", "munim_empty"):
        _edit_run(folder, arm, drop)
    result = summarise(folder)
    assert not result["complete"]
    assert result["missing"] == ["lookup-01"]


def test_a_core_case_not_run_makes_the_run_incomplete(tmp_path: Path) -> None:
    folder = _copy_selftest(tmp_path)

    def skip(run: RunResult) -> RunResult:
        outputs = [
            o.model_copy(update={"output": {"answer": None, "status": "not_run"}})
            if o.case_id == "lookup-01"
            else o
            for o in run.outputs
        ]
        scores = [
            s.model_copy(
                update={"results": [r.model_copy(update={"error": NOT_RUN_DETAIL}) for r in s.results]}
            )
            if s.case_id == "lookup-01"
            else s
            for s in run.scores
        ]
        return run.model_copy(update={"outputs": outputs, "scores": scores})

    for arm in ("no_tools", "munim", "munim_empty"):
        _edit_run(folder, arm, skip)
    result = summarise(folder)
    assert not result["complete"]
    assert result["unexplained_not_run"] == ["lookup-01"]


def test_engine_cases_not_run_while_the_engine_is_installed_make_the_run_incomplete(tmp_path: Path) -> None:
    folder = _copy_selftest(tmp_path)
    meta = json.loads((folder / "meta.json").read_text(encoding="utf-8"))
    (folder / "meta.json").write_text(json.dumps({**meta, "engine_available": True}), encoding="utf-8")
    result = summarise(folder)
    assert not result["complete"]
    assert "tds-02" in result["unexplained_not_run"]


def test_the_committed_self_test_matches_the_current_tools_lock_and_a_clean_commit(
    selftest: dict[str, Any],
) -> None:
    meta = selftest["meta"]
    assert meta["tools_lock_hash"] == file_hash(TOOLS_LOCK), (
        "regenerate: uv run python -m tests.evals.make_sample"
    )
    assert not meta["munim_commit"].endswith("+dirty"), "record the self-test on a committed tree"
    page = PAGE.read_text(encoding="utf-8")
    assert f"tools.lock `{file_hash(TOOLS_LOCK)}`" in page.split("## Model runs")[0]
    assert f"commit `{meta['munim_commit']}`" in page.split("## Model runs")[0]
