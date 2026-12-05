"""Session fixtures for the packaging tests: uv, one build, one fresh virtual environment."""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest

from tests.packaging.helpers import ROOT, run, wheel_name


@pytest.fixture(scope="session")
def uv() -> str:
    found = shutil.which("uv")
    if found is None:
        pytest.fail("uv is not on PATH; the packaging tests need it (https://docs.astral.sh/uv/)")
    return found


@pytest.fixture(scope="session")
def dist(uv: str, tmp_path_factory: pytest.TempPathFactory) -> Path:
    """The sdist, and the wheel built from it, made from this checkout as the release makes them."""
    out = tmp_path_factory.mktemp("dist")
    run([uv, "build", "--out-dir", str(out), str(ROOT)], cwd=out)
    return out


@pytest.fixture(scope="session")
def wheel(dist: Path) -> Path:
    path = dist / wheel_name()
    assert path.is_file(), f"uv build made no {path.name}: {sorted(p.name for p in dist.iterdir())}"
    return path


@pytest.fixture(scope="session")
def venv(uv: str, wheel: Path, tmp_path_factory: pytest.TempPathFactory) -> Path:
    """A fresh virtual environment, outside any project, with only the wheel installed."""
    home = tmp_path_factory.mktemp("venv-home")
    target = home / "env"
    run([uv, "venv", "--no-project", str(target)], cwd=home)
    run([uv, "pip", "install", "--python", str(target), str(wheel)], cwd=home)
    return target
