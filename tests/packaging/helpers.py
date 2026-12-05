"""Helpers for the packaging tests: the repository root, versions, and offline uv commands.

Every uv command runs with ``UV_OFFLINE=1``: the tests never touch the network. They read the
packages uv already holds in its cache, which ``uv sync`` (runtime packages) and one ``uv build``
(the build backend) fill. CI runs ``uv build`` before the tests for that reason. A cold cache
fails loudly with uv's own message, never silently.
"""

from __future__ import annotations

import os
import subprocess
import tomllib
from collections.abc import Mapping, Sequence
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
TIMEOUT_SECONDS = 600
SERVER_NAME = "io.github.SayeedAmaan06/munim-mcp"


def project_version() -> str:
    with (ROOT / "pyproject.toml").open("rb") as fh:
        version = tomllib.load(fh)["project"]["version"]
    assert isinstance(version, str)
    return version


def wheel_name() -> str:
    return f"munim_mcp-{project_version()}-py3-none-any.whl"


def uv_env(extra: Mapping[str, str] | None = None) -> dict[str, str]:
    """This process's environment without the test run's own virtual environment, and offline."""
    env = {k: v for k, v in os.environ.items() if k not in ("VIRTUAL_ENV", "UV_PROJECT_ENVIRONMENT")}
    env["UV_OFFLINE"] = "1"
    env["UV_NO_PROGRESS"] = "1"
    env.update(extra or {})
    return env


def run(args: Sequence[str], cwd: Path, timeout: float = TIMEOUT_SECONDS) -> subprocess.CompletedProcess[str]:
    """Run a command; fail the test with its output when it exits non-zero."""
    result = subprocess.run(  # noqa: S603 - fixed commands built by the tests
        list(args),
        cwd=cwd,
        env=uv_env(),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=timeout,
        check=False,
    )
    if result.returncode != 0:
        pytest.fail(
            f"{' '.join(args)} exited {result.returncode} in {cwd}\n"
            f"stdout:\n{result.stdout}\nstderr:\n{result.stderr}\n"
            "If uv says it is offline and a package is missing, run `uv build` once to fill its cache."
        )
    return result


def venv_bin(venv: Path, name: str) -> Path:
    """An executable in a virtual environment, on Windows or POSIX."""
    if os.name == "nt":
        return venv / "Scripts" / f"{name}.exe"
    return venv / "bin" / name
