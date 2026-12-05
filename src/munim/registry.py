"""Collect the tools from their modules, in the fixed order. Owned by the lead."""

from __future__ import annotations

import importlib
from typing import Any

from munim.constants import TOOL_MODULES, TOOL_ORDER
from munim.protocols import Tool

AnyTool = Tool[Any, Any]


def _module_tools(module_name: str) -> tuple[AnyTool, ...]:
    module = importlib.import_module(module_name)
    tools = getattr(module, "TOOLS", None)
    if not isinstance(tools, tuple) or not all(isinstance(t, Tool) for t in tools):
        raise TypeError(f"{module_name}.TOOLS must be a tuple of Tool values")
    return tools


def load_tools(modules: tuple[str, ...] = TOOL_MODULES) -> tuple[AnyTool, ...]:
    """Every available tool, sorted by ``TOOL_ORDER``.

    A module may contribute nothing (the audit tools need an engine that may not be installed).
    A name outside ``TOOL_ORDER``, or defined twice, is a programming error and raises.
    """
    found: dict[str, AnyTool] = {}
    for module_name in modules:
        for tool in _module_tools(module_name):
            name = tool.doc.name
            if name not in TOOL_ORDER:
                raise ValueError(f"{module_name} defines {name!r}, which is not in TOOL_ORDER")
            if name in found:
                raise ValueError(f"tool {name!r} is defined twice")
            found[name] = tool
    return tuple(found[name] for name in TOOL_ORDER if name in found)
