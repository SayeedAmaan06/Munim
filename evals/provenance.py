"""What a run was made from: hashes of the inputs, Munim's version and commit, the settings.

Written into every run folder's ``meta.json`` and carried into the summary, so the report can
refuse to compare runs that differ in their cases, prompt, limits or model.
"""

from __future__ import annotations

import datetime as dt
import hashlib
import importlib.metadata
import shutil
import subprocess
from dataclasses import asdict
from pathlib import Path
from typing import Any

from evals.config import LIMITS, RunSettings
from evals.prompt import prompt_hash
from evals.summary import CONFIG, EVALS, current_cases_hash, suite
from evals.toolhost import engine_available

REPO = EVALS.parent
TOOLS_LOCK = REPO / "tools.lock"
GIT_TIMEOUT_S = 30


def file_hash(path: Path) -> str | None:
    """sha256 of a text file with line ends read as LF, or None when it does not exist."""
    if not path.exists():
        return None
    return hashlib.sha256(path.read_text(encoding="utf-8").replace("\r\n", "\n").encode()).hexdigest()


def _git(*args: str) -> str | None:
    git = shutil.which("git")
    if git is None:
        return None
    done = subprocess.run(  # noqa: S603 - fixed arguments, git from PATH
        [git, *args],
        cwd=REPO,
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=GIT_TIMEOUT_S,
        check=False,
    )
    return done.stdout.strip() if done.returncode == 0 else None


def munim_commit() -> str:
    """The checkout's commit, with ``+dirty`` when tracked files differ from it."""
    sha = _git("rev-parse", "HEAD") or "unknown"
    status = _git("status", "--porcelain", "--untracked-files=no")
    return f"{sha}+dirty" if status else sha


def meta(settings: RunSettings, arms: list[str], trials: int) -> dict[str, Any]:
    client = "anthropic" if settings.scripted_path is None else "scripted"
    return {
        "client": client,
        "model": settings.model if client == "anthropic" else "scripted",
        "effort": settings.effort if client == "anthropic" else None,
        "arms": arms,
        "trials": trials,
        "date": dt.datetime.now(dt.UTC).isoformat(timespec="seconds"),
        "engine_available": engine_available(),
        "limits": asdict(LIMITS),
        "seed": suite("munim").gate.seed,
        "config_hash": file_hash(CONFIG),
        "cases_hash": current_cases_hash(),
        "prompt_hash": prompt_hash(),
        "tools_lock_hash": file_hash(TOOLS_LOCK),
        "munim_version": importlib.metadata.version("munim-mcp"),
        "munim_commit": munim_commit(),
    }
