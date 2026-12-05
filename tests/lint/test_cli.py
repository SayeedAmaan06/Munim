"""``python -m munim.lint``: plain, stable output and an exit code of 0 or 1."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest

from munim import lint
from munim.models import Limit
from tests.lint.fakes import LIMIT_FILE, fake_root, make_tool
from tests.support import REPO


def test_the_real_tools_pass_the_lint() -> None:
    problems = lint.lint_tools()
    assert problems == (), "\n".join(str(p) for p in problems)


def test_the_module_runs_as_a_program() -> None:
    done = subprocess.run(
        [sys.executable, "-m", "munim.lint", "--check-lock", "--check-report"],
        cwd=REPO,
        capture_output=True,
        text=True,
        check=False,
    )
    assert done.returncode == 0, done.stdout + done.stderr
    assert done.stdout.splitlines() == ["lock: ok", "report: ok"]


def _main(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, tools: tuple[object, ...], *argv: str) -> int:
    root = fake_root(tmp_path)
    (root / "docs").mkdir(exist_ok=True)
    monkeypatch.setattr(lint, "catalogue", lambda: tools)
    monkeypatch.setattr(lint, "REPO_ROOT", root)
    return lint.main(list(argv))


def test_lint_prints_ok_and_exits_zero(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    assert _main(tmp_path, monkeypatch, (make_tool(),)) == 0
    assert capsys.readouterr().out == "lint: ok, 1 tools\n"


def test_lint_prints_each_problem_and_exits_one(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    assert _main(tmp_path, monkeypatch, (make_tool(purpose=""),)) == 1
    lines = capsys.readouterr().out.splitlines()
    assert lines[0].startswith("ledger_search: purpose: ")
    assert lines[-1] == "lint: 1 problems"


def test_write_then_check_the_lock_and_report(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    tools = (make_tool(),)
    assert _main(tmp_path, monkeypatch, tools, "--write-lock", "--report") == 0
    assert (tmp_path / "tools.lock").is_file() and (tmp_path / "docs" / "description-quality.md").is_file()
    assert _main(tmp_path, monkeypatch, tools, "--check-lock", "--check-report") == 0
    changed = (make_tool(purpose="Finds ledgers by name"),)
    assert _main(tmp_path, monkeypatch, changed, "--check-lock", "--check-report") == 1
    out = capsys.readouterr().out.splitlines()
    assert out[:2] == ["lock: written, 1 tools", "report: written"]
    assert "ledger_search: purpose changed; run: uv run python -m munim.lint --write-lock" in out
    assert "report: stale; run: uv run python -m munim.lint --report" in out


def test_check_lock_names_unchecked_tools(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    both = (make_tool(), make_tool(name="voucher_get"))
    _main(tmp_path, monkeypatch, both, "--write-lock")
    assert _main(tmp_path, monkeypatch, both[:1], "--check-lock") == 0
    assert capsys.readouterr().out.splitlines()[-2:] == [
        "lock: voucher_get not installed, not checked",
        "lock: ok",
    ]


def test_run_limit_tests_flag(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(lint.registry, "load_tools", lambda: (make_tool(),))
    assert _main(tmp_path, monkeypatch, (make_tool(),), "--run-limit-tests") == 0
    assert capsys.readouterr().out == "limit tests: ok, 1 tests\n"


def test_write_lock_over_a_damaged_lock_prints_the_fix(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    (tmp_path / "tools.lock").write_bytes(bytes([0xFF]))
    assert _main(tmp_path, monkeypatch, (make_tool(),), "--write-lock") == 1
    expected = "lock: tools.lock is not a valid lock (not UTF-8); delete it, then run --write-lock"
    assert capsys.readouterr().out.splitlines() == [expected]


def test_a_failing_limit_test_prints_its_id_and_the_output_tail(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    failing = make_tool(limits=(Limit(text="Fails", test=f"{LIMIT_FILE}::test_fails"),))
    monkeypatch.setattr(lint.registry, "load_tools", lambda: (failing,))
    assert _main(tmp_path, monkeypatch, (failing,), "--run-limit-tests") == 1
    out = capsys.readouterr().out.splitlines()
    assert out[0].startswith("pytest output, last ")
    assert f"ledger_search: limit_run: {LIMIT_FILE}::test_fails failed Fix: " in "\n".join(out)
    assert out[-1] == "limit tests: 1 problems"


def test_write_lock_prune_drops_an_absent_tool(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    both = (make_tool(), make_tool(name="voucher_get"))
    _main(tmp_path, monkeypatch, both, "--write-lock")
    assert _main(tmp_path, monkeypatch, both[:1], "--write-lock", "--prune") == 0
    assert capsys.readouterr().out.splitlines()[-1] == "lock: written, 1 tools"


def test_prune_without_write_lock_is_refused(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    assert _main(tmp_path, monkeypatch, (make_tool(),), "--prune") == 1
    assert capsys.readouterr().out == "--prune needs --write-lock\n"
