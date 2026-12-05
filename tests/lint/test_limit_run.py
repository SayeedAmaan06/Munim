"""Running each limit's test: it must exist, run and pass."""

from __future__ import annotations

from pathlib import Path

import pytest

from munim import lint, registry
from munim.models import Limit
from tests.lint.fakes import LIMIT_FILE, fake_root, make_tool


def _run(tmp_path: Path, *names: str, timeout: float = 120) -> lint.LimitRun:
    limits = tuple(Limit(text=f"Limit {n}", test=f"{LIMIT_FILE}::{n}") for n in names)
    return lint.run_limit_tests((make_tool(limits=limits),), root=fake_root(tmp_path), timeout=timeout)


def _messages(run: lint.LimitRun) -> list[str]:
    return [p.message for p in run.problems]


def test_limit_tests_that_pass_give_no_problems(tmp_path: Path) -> None:
    names = (
        "test_bounded",
        "test_param",
        "test_param[2]",
        "TestGroup::test_inside",
        "TestGroup::TestInner::test_deep",
    )
    run = _run(tmp_path, *names)
    assert run == lint.LimitRun(())


def test_a_failing_limit_test_fails_and_keeps_the_output_tail(tmp_path: Path) -> None:
    run = _run(tmp_path, "test_bounded", "test_fails")
    assert _messages(run) == [f"{LIMIT_FILE}::test_fails failed"]
    assert any("test_fails" in line for line in run.output_tail)
    assert len(run.output_tail) <= lint.OUTPUT_TAIL_LINES


def test_a_skipped_limit_test_fails(tmp_path: Path) -> None:
    assert _messages(_run(tmp_path, "test_skipped")) == [f"{LIMIT_FILE}::test_skipped was skipped"]


def test_a_missing_limit_test_is_reported_and_the_rest_still_run(tmp_path: Path) -> None:
    messages = _messages(_run(tmp_path, "test_nowhere", "test_fails"))
    assert messages == [f"{LIMIT_FILE}::test_fails failed", f"{LIMIT_FILE}::test_nowhere did not run"]


def test_a_run_that_overruns_its_timeout_fails(tmp_path: Path) -> None:
    run = _run(tmp_path, "test_bounded", timeout=0.001)
    assert _messages(run) == [f"{LIMIT_FILE}::test_bounded timed out"]
    assert run.output_tail == ("pytest did not finish within 0.001 seconds",)


def test_no_limits_means_no_run(tmp_path: Path) -> None:
    assert lint.run_limit_tests((), root=fake_root(tmp_path)) == lint.LimitRun(())


@pytest.mark.slow
def test_the_real_tools_limit_tests_pass() -> None:
    run = lint.run_limit_tests(registry.load_tools())
    assert run.problems == (), "\n".join([*map(str, run.problems), *run.output_tail])
