"""Fixtures for the eval tests: no network, and scripted runs of an arm through Kasauti."""

from __future__ import annotations

import importlib.util
import json
import socket
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from evals.clients import Script
from evals.config import ENV_API_KEY, ENV_CLIENT, ENV_CONFIRMED, ENV_EFFORT, ENV_MODEL
from evals.summary import CASES, CONFIG
from kasauti.models import RunResult
from kasauti.pipeline import run_once

from evals import arms, provenance, scripts, toolhost
from munim.tools import audit as audit_tools

LOCAL = frozenset({"127.0.0.1", "::1", "localhost"})


def cases() -> list[dict[str, Any]]:
    return [json.loads(line) for line in CASES.read_text(encoding="utf-8").splitlines() if line]


def block_network(mp: pytest.MonkeyPatch) -> None:
    """Refuse every connection and name lookup that is not this machine (asyncio needs loopback)."""
    real_connect = socket.socket.connect

    def connect(self: socket.socket, address: Any) -> None:
        if isinstance(address, tuple) and address[0] not in LOCAL:
            raise AssertionError("the network was used")
        real_connect(self, address)

    def lookup(host: Any, *args: Any, **kwargs: Any) -> Any:
        raise AssertionError("a name lookup was made")

    mp.setattr(socket.socket, "connect", connect)
    mp.setattr(socket, "getaddrinfo", lookup)
    mp.setattr(socket, "create_connection", lookup)


def engine_absent(mp: pytest.MonkeyPatch) -> None:
    """Simulate a machine without the private TDS engine, whether or not it is installed here.

    The audit module then offers no tools (as it does when tdscheck cannot be imported), so both
    the server's tool list and the eval's engine check see the engine as absent.
    """
    mp.setattr(audit_tools, "TOOLS", ())  # the server lists no audit tools
    for module in (toolhost, arms, provenance):
        mp.setattr(module, "engine_available", lambda: False)


@pytest.fixture(autouse=True)
def fresh_tool_names() -> Iterator[None]:
    """The tool list is cached per process; a test that simulates a missing engine must not
    hand its answer to the next test."""
    toolhost.tool_names.cache_clear()
    yield
    toolhost.tool_names.cache_clear()


def engine_installed() -> bool:
    """Whether the private engine is importable here, for counts that depend on it."""
    return importlib.util.find_spec("tdscheck") is not None


def clean_env(mp: pytest.MonkeyPatch) -> None:
    for name in (ENV_CLIENT, ENV_MODEL, ENV_EFFORT, ENV_CONFIRMED, ENV_API_KEY):
        mp.delenv(name, raising=False)


@pytest.fixture
def offline(monkeypatch: pytest.MonkeyPatch) -> None:
    clean_env(monkeypatch)
    block_network(monkeypatch)


def run_arm(
    mp: pytest.MonkeyPatch, folder: Path, arm: str, script: Script, *, engine: bool | None = None
) -> RunResult:
    """One arm through Kasauti's own run pipeline, with a scripted client and a fresh cache."""
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"script-{arm}.json"
    script.dump(path)
    mp.setenv(ENV_CLIENT, f"scripted:{path}")
    if engine is not None:
        mp.setattr(arms, "engine_available", lambda: engine)
    return run_once(CONFIG, arm, cache_dir=folder / "cache")


def perfect() -> Script:
    return scripts.build(cases(), perfect=True)


def wrong() -> Script:
    return scripts.build(cases(), perfect=False)
