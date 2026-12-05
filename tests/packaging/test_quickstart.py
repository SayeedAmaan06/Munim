"""The README's quickstart, followed exactly, answers a question about ACME with evidence.

The plan's bar: a CA's office is set up in under ten minutes. The test reads the commands from
the README itself, so the README cannot drift from what is tested. The one substitution is the
first step: instead of cloning from GitHub (no network in tests), the test copies this checkout's
files, which is what the clone gives.
"""

from __future__ import annotations

import re
import shlex
import shutil
import subprocess
import sys
import time
from pathlib import Path

import pytest

from tests.packaging.helpers import ROOT, run, venv_bin

pytestmark = pytest.mark.slow

TEN_MINUTES = 600.0
# Far under the plan's ten minutes: an offline install, one build and one question.
BUDGET_SECONDS = 300.0
CLONE = "git clone https://github.com/SayeedAmaan06/Munim.git munim"
EXPECTED = (
    "mismatched: DOM/0491 dated 2025-10-24 (voucher P-51 of 2025-10-24",
    "missing_in_gstr2b: KPS/126 dated 2025-10-29 (voucher P-56 of 2025-10-29",
    "missing_in_books: MCP-1206 dated 2025-10-30 (no voucher in the books)",
)


def quickstart_commands() -> list[str]:
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    block = re.search(r"<!-- quickstart:start -->\s*```sh\n(.*?)```\s*<!-- quickstart:end -->", readme, re.S)
    assert block is not None, "the README has no quickstart block between the markers"
    return [line.strip() for line in block.group(1).splitlines() if line.strip()]


def _copy_checkout(dest: Path) -> None:
    """What `git clone` gives: every tracked (and new, not ignored) file of this checkout."""
    listed = subprocess.run(
        ["git", "ls-files", "-z", "--cached", "--others", "--exclude-standard"],  # noqa: S607
        cwd=ROOT,
        capture_output=True,
        check=True,
    ).stdout.decode("utf-8")
    for name in filter(None, listed.split("\0")):
        source = ROOT / name
        if source.is_file():
            target = dest / name
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(source, target)


def _check_answer(stdout: str) -> None:
    for line in EXPECTED:
        assert line in stdout, f"missing {line!r} in:\n{stdout}"
    # Masked by default: the supplier's ledger comes back as an alias, not its name.
    assert "Kaveri" not in stdout
    assert "ledger MNM-P-" in stdout


def test_the_readme_quickstart_answers_a_question_with_evidence_in_minutes(uv: str, tmp_path: Path) -> None:
    commands = quickstart_commands()
    assert commands[:2] == [CLONE, "cd munim"]

    started = time.monotonic()
    checkout = tmp_path / "munim"
    _copy_checkout(checkout)
    output = ""
    for command in commands[2:]:
        args = shlex.split(command)
        assert args[0] == "uv", f"unexpected quickstart step {command!r}"
        output = run([uv, *args[1:]], cwd=checkout).stdout
    elapsed = time.monotonic() - started

    _check_answer(output)
    assert elapsed < BUDGET_SECONDS < TEN_MINUTES, f"the quickstart took {elapsed:.0f} s"


def test_a_fresh_venv_with_the_wheel_answers_through_its_own_command(venv: Path) -> None:
    """The brief's form: `uv venv`, `uv pip install <wheel>`, the installed entry point on stdio."""
    python = venv_bin(venv, "python")
    started = time.monotonic()

    shown = run(
        [str(python), str(ROOT / "tests" / "packaging" / "ask_acme.py"), str(ROOT / "fixtures" / "acme")],
        cwd=venv,
    )

    assert time.monotonic() - started < BUDGET_SECONDS
    _check_answer(shown.stdout)
    assert sys.executable != str(python)
