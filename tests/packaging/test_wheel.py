"""The built distributions: what the wheel holds, and that its command runs on a clean machine."""

from __future__ import annotations

import tarfile
import zipfile
from pathlib import Path

import pytest

from tests.packaging.helpers import SERVER_NAME, project_version, run, venv_bin, wheel_name

pytestmark = pytest.mark.slow


def _names(wheel: Path) -> list[str]:
    with zipfile.ZipFile(wheel) as zf:
        return zf.namelist()


def test_the_sdist_builds_and_holds_the_sources(dist: Path) -> None:
    sdist = dist / f"munim_mcp-{project_version()}.tar.gz"
    assert sdist.is_file()
    with tarfile.open(sdist) as tf:
        names = tf.getnames()
    top = f"munim_mcp-{project_version()}"
    assert f"{top}/pyproject.toml" in names
    assert f"{top}/src/munim/cli.py" in names
    assert f"{top}/LICENSE" in names


def test_the_wheel_holds_py_typed_and_no_fixtures_or_tests(wheel: Path) -> None:
    names = _names(wheel)

    assert "munim/py.typed" in names
    assert not [n for n in names if n.startswith(("fixtures/", "tests/", "evals/", "scripts/"))]
    assert not [n for n in names if "/fixtures/" in n or "/tests/" in n]
    tops = {n.split("/", 1)[0] for n in names}
    assert tops == {"munim", f"munim_mcp-{project_version()}.dist-info"}


def test_the_wheel_declares_the_command_and_the_licence(wheel: Path) -> None:
    info = f"munim_mcp-{project_version()}.dist-info"
    with zipfile.ZipFile(wheel) as zf:
        entry_points = zf.read(f"{info}/entry_points.txt").decode("utf-8")
        names = zf.namelist()
    assert "munim-mcp = munim.cli:main" in entry_points
    assert f"{info}/licenses/LICENSE" in names


def test_the_wheel_metadata_carries_the_registry_ownership_marker(wheel: Path) -> None:
    """The MCP Registry looks for `mcp-name: <server name>` in the PyPI description (the README)."""
    with zipfile.ZipFile(wheel) as zf:
        metadata = zf.read(f"munim_mcp-{project_version()}.dist-info/METADATA").decode("utf-8")
    assert f"<!-- mcp-name: {SERVER_NAME} -->" in metadata


def test_the_installed_command_prints_help_and_version(venv: Path) -> None:
    command = venv_bin(venv, "munim-mcp")
    assert command.is_file()

    shown = run([str(command), "--help"], cwd=venv.parent)
    assert "usage: munim-mcp" in shown.stdout
    assert "--books-root" in shown.stdout

    version = run([str(command), "--version"], cwd=venv.parent)
    assert version.stdout.strip() == f"munim-mcp {project_version()}"


def test_uvx_from_the_wheel_runs_help_in_a_clean_directory(
    uv: str, wheel: Path, tmp_path_factory: pytest.TempPathFactory
) -> None:
    """The stand-in for `uvx munim-mcp --help` until the package is on PyPI."""
    clean = tmp_path_factory.mktemp("clean")
    assert not list(clean.iterdir())

    shown = run([uv, "tool", "run", "--isolated", "--from", str(wheel), "munim-mcp", "--help"], cwd=clean)

    assert "usage: munim-mcp" in shown.stdout
    assert wheel.name == wheel_name()
