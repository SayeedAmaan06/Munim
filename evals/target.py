"""Kasauti's ``python`` target for the Munim eval: one function per arm.

Kasauti imports this file from ``evals/`` by name. The code it runs lives in the ``evals``
package, so the repository root goes on ``sys.path`` first; nothing else is changed.

``evals.arms`` is imported inside each call, not at the top. Kasauti records every module this
file's import adds and drops them on close through a weak reference, and the MCP stack pulls in
``_openssl.lib``, a cffi object that cannot be weakly referenced, so a top-level import makes
Kasauti 0.1.0 fail on close with a TypeError (reported upstream).
"""

from __future__ import annotations

import sys
from pathlib import Path
from typing import Any

_REPO = str(Path(__file__).resolve().parent.parent)
if _REPO not in sys.path:
    sys.path.insert(0, _REPO)


async def _run(arm: str, case_input: dict[str, Any]) -> dict[str, Any]:
    from evals.arms import run_case  # noqa: PLC0415 - see the module docstring

    return await run_case(arm, case_input)


async def no_tools(case_input: dict[str, Any]) -> dict[str, Any]:
    return await _run("no_tools", case_input)


async def munim(case_input: dict[str, Any]) -> dict[str, Any]:
    return await _run("munim", case_input)


async def munim_masked(case_input: dict[str, Any]) -> dict[str, Any]:
    return await _run("munim_masked", case_input)


async def munim_empty(case_input: dict[str, Any]) -> dict[str, Any]:
    return await _run("munim_empty", case_input)
