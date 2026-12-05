"""Description quality: which tools are covered, the limit-test runner and ``python -m munim.lint``.

Owned by agent B1. The rules are in ``munim.lint_rules``, the rubric score and the report in
``munim.lint_score``, and the lock in ``munim.lint_lock``. This module keeps the public names
``lint_tools``, ``write_lock`` and ``check_lock``, which default to every tool and this repository.
"""

from __future__ import annotations

import argparse
import ast
import functools
import logging
import re
import subprocess
import sys
import tempfile
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Final

from lxml import etree

from munim import lint_lock, lint_rules, registry
from munim.constants import TOOL_ORDER
from munim.lint_lock import LockCheck, LockFormatError, lock_entries, product_version
from munim.lint_rules import ATTACK_CLASSES, INJECTION_PATTERNS, Problem
from munim.lint_score import RUBRIC, render_report, score_tool
from munim.protocols import Tool
from munim.tools import audit

__all__ = [
    "ATTACK_CLASSES",
    "INJECTION_PATTERNS",
    "RUBRIC",
    "LimitRun",
    "LockCheck",
    "LockFormatError",
    "Problem",
    "catalogue",
    "check_lock",
    "lint_tools",
    "lock_entries",
    "main",
    "product_version",
    "render_report",
    "run_limit_tests",
    "score_tool",
    "write_lock",
]

log = logging.getLogger("munim.lint")

AnyTool = Tool[Any, Any]
REPO_ROOT = Path(__file__).resolve().parents[2]
LOCK_NAME: Final = "tools.lock"
REPORT_PARTS: Final = ("docs", "description-quality.md")
LIMIT_TIMEOUT_SECONDS: Final = 900
OUTPUT_TAIL_LINES: Final = 40
COLLECT_TIMEOUT_SECONDS: Final = 120


# --- which tools ------------------------------------------------------------------------------


def catalogue() -> tuple[AnyTool, ...]:
    """Every tool the lint and the lock cover, in ``TOOL_ORDER``.

    The installed tools, plus the audit tools from ``audit.offline_tools()`` where tdscheck is
    absent, so the lock and the report are the same with the engine and on CI without it.
    """
    found = {t.doc.name: t for t in registry.load_tools()}
    for tool in audit.offline_tools():
        found.setdefault(tool.doc.name, tool)
    return tuple(found[name] for name in TOOL_ORDER if name in found)


# --- limits name real tests (Shi et al. 2026, arXiv 2606.04769, section VI-A) -------------

_NODE_ID = re.compile(r"^(?P<path>tests/[^:]+\.py)::(?P<rest>.+)$")


def _find_test(body: list[ast.stmt], parts: list[str]) -> str | None:
    """None when ``parts`` (classes, then a function) is a test pytest collects from ``body``.

    pytest's defaults, which this project keeps: classes named ``Test*``, functions ``test*``.
    """
    *classes, func = parts
    for cls in classes:
        if not cls.startswith("Test"):
            return f"names class {cls}, which pytest does not collect (not Test*)"
        found = next((n for n in body if isinstance(n, ast.ClassDef) and n.name == cls), None)
        if found is None:
            return f"names class {cls}, which the file does not define"
        body = found.body
    base = func.split("[", 1)[0]
    if not base.startswith("test"):
        return f"names {base or 'no test'}, which pytest does not collect (not test*)"
    if any(isinstance(n, ast.FunctionDef | ast.AsyncFunctionDef) and n.name == base for n in body):
        return None
    return f"names {base}, which the file does not define there"


Collected = dict[Path, "frozenset[str] | str"]


def _collect(root: Path, relative: str, cache: Collected) -> frozenset[str] | str:
    """The node ids pytest collects from one file (run once per file), or why it could not."""
    key = (root / relative).resolve()
    if key not in cache:
        command = [sys.executable, "-m", "pytest", "--collect-only", "-q", "-p", "no:cacheprovider"]
        command += [f"--rootdir={root}", relative]
        try:
            done = subprocess.run(  # noqa: S603 - our own interpreter, our own arguments
                command,
                cwd=root,
                capture_output=True,
                text=True,
                check=False,
                timeout=COLLECT_TIMEOUT_SECONDS,
            )
        except subprocess.TimeoutExpired:
            cache[key] = f"could not be collected within {COLLECT_TIMEOUT_SECONDS:g} seconds"
        else:
            cache[key] = frozenset(line.strip() for line in done.stdout.splitlines() if "::" in line)
    return cache[key]


def _parse_test_file(test_id: str, root: Path) -> tuple[re.Match[str], ast.Module] | str:
    """The node id's parts and its file's syntax tree, or why the id names no readable file."""
    match = _NODE_ID.match(test_id)
    if match is None:
        return "is not a pytest node id"
    path = (root / match["path"]).resolve()
    if not path.is_relative_to((root / "tests").resolve()):
        return "points outside tests/"
    if not path.is_file():
        return "names a file that does not exist"
    try:
        return match, ast.parse(path.read_text(encoding="utf-8"))
    except (SyntaxError, UnicodeDecodeError):
        return "names a file that does not parse"


def limit_test_error(test_id: str, root: Path, cache: Collected | None = None) -> str | None:
    """None when ``test_id`` is a node id pytest collects from its file, else the reason.

    The file is parsed with ``ast``; a parametrised id is checked against ``pytest --collect-only``.
    """
    parsed = _parse_test_file(test_id, root)
    if isinstance(parsed, str):
        return parsed
    match, tree = parsed
    error = _find_test(tree.body, match["rest"].split("::"))
    if error is not None or "[" not in test_id:
        return error
    collected = _collect(root, match["path"], {} if cache is None else cache)
    if isinstance(collected, str):
        return collected
    return None if test_id in collected else "is a parametrised id that pytest does not collect"


def _limit_tests(tool: AnyTool, root: Path, cache: Collected) -> list[Problem]:
    out = []
    for limit in tool.doc.limits:
        error = limit_test_error(limit.test, root, cache)
        if error is not None:
            fix = "Name the pytest node id of a test that proves the code enforces the limit."
            out.append(Problem(tool.doc.name, "limit_test", f"Limit test {limit.test} {error}.", fix))
    return out


def lint_tools(tools: Sequence[AnyTool] | None = None, root: Path | None = None) -> tuple[Problem, ...]:
    """Every problem in ``tools`` (by default ``catalogue()``), tool by tool."""
    chosen = catalogue() if tools is None else tuple(tools)
    base = REPO_ROOT if root is None else root
    cache: Collected = {}
    out = lint_rules.check_order(chosen)
    for tool in chosen:
        out += lint_rules.check_tool(tool) + _limit_tests(tool, base, cache)
    return tuple(out)


def write_lock(path: Path | None = None, tools: Sequence[AnyTool] | None = None, prune: bool = False) -> int:
    """Write ``tools.lock`` (by default for ``catalogue()``); return the number of entries.

    ``prune`` drops the entries of tools that are not in ``tools``; without it they are kept.
    """
    target = REPO_ROOT / LOCK_NAME if path is None else path
    return lint_lock.write_lock(target, catalogue() if tools is None else tuple(tools), prune)


def check_lock(path: Path | None = None, tools: Sequence[AnyTool] | None = None) -> LockCheck:
    """Check ``tools.lock`` (by default against ``catalogue()``), naming each tool and part changed."""
    target = REPO_ROOT / LOCK_NAME if path is None else path
    return lint_lock.check_lock(target, catalogue() if tools is None else tuple(tools))


# --- running the limit tests ------------------------------------------------------------------


@dataclass(frozen=True)
class _Case:
    file: str
    classname: str
    name: str
    outcome: str


@dataclass(frozen=True)
class LimitRun:
    """The problems of a limit-test run, and the tail of pytest's output when there are any."""

    problems: tuple[Problem, ...]
    output_tail: tuple[str, ...] = ()


def _junit_cases(path: Path) -> list[_Case]:
    parser = etree.XMLParser(resolve_entities=False, no_network=True)
    try:
        tree = etree.parse(str(path), parser)  # pytest's own report; no entities, no network
    except etree.XMLSyntaxError:
        log.warning("pytest's junit report could not be parsed; every limit test counts as not run")
        return []
    cases = []
    for node in tree.iter("testcase"):
        tags = {child.tag for child in node}
        outcome = "failed" if tags & {"failure", "error"} else "skipped" if "skipped" in tags else "passed"
        cases.append(_Case(node.get("file", ""), node.get("classname", ""), node.get("name", ""), outcome))
    return cases


def _outcome(test_id: str, cases: Iterable[_Case]) -> str | None:
    path, *classes, func = test_id.split("::")
    owner = ".".join([Path(path).stem, *classes])
    base = func.split("[", 1)[0]
    found = {
        c.outcome
        for c in cases
        if c.file.replace("\\", "/") == path
        and (c.classname == owner or c.classname.endswith("." + owner))
        and (c.name == func if "[" in func else c.name.split("[", 1)[0] == base)
    }
    for outcome in ("failed", "skipped", "passed"):
        if outcome in found:
            return outcome
    return None


def _pytest(ids: Sequence[str], root: Path, timeout: float) -> tuple[dict[str, str | None], tuple[str, ...]]:
    """Each id's outcome, and the tail of pytest's output."""
    with tempfile.TemporaryDirectory(prefix="munim-lint-") as tmp:
        report = Path(tmp) / "limits.xml"
        command = [sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", f"--rootdir={root}"]
        command += ["-o", "junit_family=xunit1", f"--junitxml={report}", *ids]
        try:
            done = subprocess.run(  # noqa: S603 - our own interpreter, our own arguments
                command, cwd=root, capture_output=True, text=True, check=False, timeout=timeout
            )
        except subprocess.TimeoutExpired:
            return dict.fromkeys(ids, "timeout"), (f"pytest did not finish within {timeout:g} seconds",)
        cases = _junit_cases(report) if report.is_file() else []
    tail = tuple((done.stdout + done.stderr).splitlines()[-OUTPUT_TAIL_LINES:])
    return {test_id: _outcome(test_id, cases) for test_id in ids}, tail


_RUN_MESSAGES: Final = {
    "failed": "failed",
    "skipped": "was skipped",
    "timeout": "timed out",
    None: "did not run",
}


def run_limit_tests(
    tools: Sequence[AnyTool], root: Path | None = None, timeout: float = LIMIT_TIMEOUT_SECONDS
) -> LimitRun:
    """Run exactly the tests the limits of ``tools`` name; each must exist, run and pass."""
    base = REPO_ROOT if root is None else root
    owners: dict[str, str] = {}
    for tool in tools:
        for limit in tool.doc.limits:
            owners.setdefault(limit.test, tool.doc.name)
    ids = sorted(owners)
    runnable = [i for i in ids if limit_test_error(i, base) is None]
    outcomes, tail = _pytest(runnable, base, timeout) if runnable else ({}, ())
    fix = "Make the test pass, or state only limits the code enforces."
    problems = tuple(
        Problem(owners[i], "limit_run", f"{i} {_RUN_MESSAGES[outcomes.get(i)]}", fix)
        for i in ids
        if outcomes.get(i) != "passed"
    )
    return LimitRun(problems, tail if problems else ())


# --- the command line -------------------------------------------------------------------------


def _report_path() -> Path:
    return REPO_ROOT.joinpath(*REPORT_PARTS)


def _print_problems(label: str, problems: Sequence[object], ok: str) -> bool:
    for problem in problems:
        print(problem)
    print(f"{label}: {len(problems)} problems" if problems else f"{label}: {ok}")
    return not problems


def _cmd_lint() -> bool:
    tools = catalogue()
    return _print_problems("lint", lint_tools(tools), f"ok, {len(tools)} tools")


def _cmd_run_limit_tests() -> bool:
    tools = registry.load_tools()
    count = len({limit.test for tool in tools for limit in tool.doc.limits})
    run = run_limit_tests(tools)
    if run.output_tail:
        print(f"pytest output, last {len(run.output_tail)} lines:")
        for line in run.output_tail:
            print(f"  {line}")
    return _print_problems("limit tests", run.problems, f"ok, {count} tests")


def _cmd_write_lock(prune: bool = False) -> bool:
    try:
        count = write_lock(prune=prune)
    except LockFormatError as exc:
        print(f"lock: {LOCK_NAME} is not a valid lock ({exc}); delete it, then run --write-lock")
        return False
    print(f"lock: written, {count} tools")
    return True


def _cmd_check_lock() -> bool:
    result = check_lock()
    for line in result.problems:
        print(line)
    for name in result.unchecked:
        print(f"lock: {name} not installed, not checked")
    print(f"lock: {len(result.problems)} problems" if result.problems else "lock: ok")
    return not result.problems


def _cmd_report() -> bool:
    _report_path().write_text(render_report(catalogue()), encoding="utf-8", newline="\n")
    print("report: written")
    return True


def _cmd_check_report() -> bool:
    path = _report_path()
    current = path.is_file() and path.read_bytes() == render_report(catalogue()).encode("utf-8")
    print("report: ok" if current else "report: stale; run: uv run python -m munim.lint --report")
    return current


_COMMANDS: Final[tuple[tuple[str, str, Callable[[], bool]], ...]] = (
    ("--run-limit-tests", "run each installed tool's limit tests; each must pass", _cmd_run_limit_tests),
    ("--write-lock", f"write {LOCK_NAME}", _cmd_write_lock),
    ("--check-lock", f"check {LOCK_NAME} against the tools", _cmd_check_lock),
    ("--report", "write docs/description-quality.md", _cmd_report),
    ("--check-report", "check docs/description-quality.md is current", _cmd_check_report),
)


def main(argv: Sequence[str] | None = None) -> int:
    """``python -m munim.lint [flags]``: with no flag, lint every tool. Exit 0 when all is well, else 1."""
    parser = argparse.ArgumentParser(
        prog="python -m munim.lint", description="Lint Munim's tool descriptions."
    )
    for flag, help_text, _ in _COMMANDS:
        parser.add_argument(flag, action="store_true", help=help_text)
    parser.add_argument(
        "--prune", action="store_true", help="with --write-lock: drop entries of absent tools"
    )
    args = vars(parser.parse_args(argv))
    if args["prune"] and not args["write_lock"]:
        print("--prune needs --write-lock")
        return 1
    chosen = [run for flag, _, run in _COMMANDS if args[flag.lstrip("-").replace("-", "_")]]
    if args["prune"]:
        chosen = [
            functools.partial(_cmd_write_lock, prune=True) if r is _cmd_write_lock else r for r in chosen
        ]
    results = [run() for run in chosen or [_cmd_lint]]
    return 0 if all(results) else 1


if __name__ == "__main__":
    sys.exit(main())
