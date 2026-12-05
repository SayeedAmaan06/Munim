"""The GitHub workflows: every action pinned by commit SHA, valid YAML, least privilege."""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

import pytest
import yaml

from tests.packaging.helpers import ROOT

WORKFLOWS = sorted((ROOT / ".github" / "workflows").glob("*.yml"))
USES = re.compile(r"^\s*(?:-\s+)?uses:\s*(\S+)(.*)$")
PINNED = re.compile(r"^[\w.-]+/[\w./-]+@[0-9a-f]{40}$")
VERSION_COMMENT = re.compile(r"^\s+# v\d+(\.\d+)*\b")


def _uses_lines() -> list[tuple[str, int, str, str]]:
    found = []
    for path in WORKFLOWS:
        for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1):
            match = USES.match(line)
            if match:
                found.append((path.name, number, match.group(1), match.group(2)))
    return found


def _yaml(path: Path) -> dict[Any, Any]:
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    assert isinstance(data, dict), f"{path.name} is not a YAML mapping"
    return data


def _on(data: dict[Any, Any]) -> Any:
    # YAML 1.1 reads a bare `on` key as the boolean True.
    return data.get("on", data.get(True))


def test_the_workflows_include_release_and_gate() -> None:
    names = {p.name for p in WORKFLOWS}
    assert {"ci.yml", "release.yml", "gate.yml"} <= names


def test_every_action_is_pinned_to_a_full_commit_sha_with_its_version() -> None:
    lines = _uses_lines()
    assert lines, "no uses: lines found"
    for name, number, target, rest in lines:
        assert PINNED.match(target), f"{name}:{number}: {target} is not pinned to a 40-hex commit SHA"
        assert VERSION_COMMENT.match(rest) or "# main" in rest, (
            f"{name}:{number}: say which version the SHA is, as `# vX.Y.Z`"
        )


def test_the_same_action_has_the_same_pin_everywhere() -> None:
    pins: dict[str, set[str]] = {}
    for _, _, target, _ in _uses_lines():
        action, _, sha = target.partition("@")
        repo = "/".join(action.split("/")[:2])
        pins.setdefault(repo, set()).add(sha)
    assert {repo: shas for repo, shas in pins.items() if len(shas) > 1} == {}


@pytest.mark.parametrize("path", WORKFLOWS, ids=lambda p: p.name)
def test_every_workflow_parses_and_starts_read_only(path: Path) -> None:
    data = _yaml(path)
    assert _on(data) is not None, f"{path.name} has no trigger"
    assert data.get("permissions") == {"contents": "read"}, f"{path.name} must start read-only"
    for job_name, job in data["jobs"].items():
        assert "permissions" in job, f"{path.name}: job {job_name} must state its permissions"
    assert "pull_request_target" not in str(_on(data))


def test_release_runs_on_version_tags_only() -> None:
    data = _yaml(ROOT / ".github" / "workflows" / "release.yml")
    assert _on(data) == {"push": {"tags": ["v*"]}}


def test_only_the_publish_job_holds_an_oidc_token() -> None:
    jobs = _yaml(ROOT / ".github" / "workflows" / "release.yml")["jobs"]
    holders = sorted(name for name, job in jobs.items() if job["permissions"].get("id-token") == "write")
    assert holders == ["publish"]
    assert jobs["publish"]["environment"]["name"] == "pypi"


def test_publishing_uses_trusted_publishing_and_no_token() -> None:
    text = (ROOT / ".github" / "workflows" / "release.yml").read_text(encoding="utf-8")
    assert "pypa/gh-action-pypi-publish@" in text
    assert "password:" not in text
    assert "PYPI_API_TOKEN" not in text
    assert "twine upload" not in text


def test_the_gate_uses_the_eval_suites_real_names_and_committed_files() -> None:
    jobs = _yaml(ROOT / ".github" / "workflows" / "gate.yml")["jobs"]
    commands = " ".join(step.get("run", "") for step in jobs["suite-checks"]["steps"])
    audit_run = "tests/evals/data/selftest/munim.json"

    assert "kasauti validate --config evals/kasauti.yaml" in commands
    assert f"--suite munim --run {audit_run}" in " ".join(commands.split())
    assert "evals/runs/" not in commands  # git-ignored: never present in CI
    assert (ROOT / audit_run).is_file()
    assert (ROOT / "evals" / "kasauti.yaml").is_file()
    model = jobs["model-gate"]["with"]
    assert (model["suite"], model["config"]) == ("munim", "evals/kasauti.yaml")
    assert "MUNIM_EVAL_CONFIRMED=1" in model["setup-command"]


def test_ci_runs_every_lint_and_lock_check() -> None:
    steps = _yaml(ROOT / ".github" / "workflows" / "ci.yml")["jobs"]["test"]["steps"]
    commands = [step.get("run", "") for step in steps]
    for expected in (
        "uv run python -m munim.lint",
        "uv run python -m munim.lint --run-limit-tests",
        "uv run python -m munim.lint --check-lock --check-report",
        "uv run python scripts/check_public_api.py --check",
        "uv build",
    ):
        assert expected in commands


def test_the_gate_never_gives_a_secret_to_a_fork() -> None:
    data = _yaml(ROOT / ".github" / "workflows" / "gate.yml")
    assert set(_on(data)) == {"pull_request"}
    jobs = data["jobs"]
    model_job = jobs["model-gate"]
    assert "head.repo.full_name == github.repository" in jobs["secret-check"]["steps"][0]["env"]["SAME_REPO"]
    assert "needs.secret-check.outputs.run-model == 'true'" in model_job["if"]
    assert "inherit" not in str(model_job.get("secrets"))
    for name, job in jobs.items():
        if name != "model-gate":
            assert "secrets.ANTHROPIC_API_KEY" not in str(job).replace(
                "secrets.ANTHROPIC_API_KEY != ''", ""
            ), f"job {name} must not hold the model key"
