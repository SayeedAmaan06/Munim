"""Compute Munim's machine-readable public surface and compare it with the lock file.

Usage::

    uv run python scripts/check_public_api.py --check  # exit 1 when the surface changed
    uv run python scripts/check_public_api.py --write  # regenerate the lock file

The surface, described in ``docs/public-api.md``, has four parts:

- ``tools``: the tool names, in the order the server lists them;
- ``exports``: the names exported from ``munim.models``, ``munim.constants`` and ``munim.lint``;
- ``formats``: ``Snapshot.schema_version``, the versions of ``tools.lock`` and
  ``server.json``, and ``server.json``'s server name and package arguments;
- ``cli``: the command-line flags of ``munim-mcp``.

A change to the surface must come with a higher version of the ``munim-mcp``
distribution. The script imports ``munim`` only when it runs, and every lookup goes
through a ``Probe``, so the tests can hand it fake modules.

Exit codes: 0 when the lock matches, 1 when the surface or version differs from the
lock, 2 when a part of the surface cannot be read at all.
"""

from __future__ import annotations

import argparse
import enum
import importlib
import importlib.metadata
import inspect
import json
import re
import sys
import typing
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, field
from pathlib import Path, PurePath
from types import ModuleType
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
LOCK_PATH = ROOT / "docs" / "public-api.lock.json"
DISTRIBUTION = "munim-mcp"
REGENERATE = "`uv run python scripts/check_public_api.py --write`"

# Where the code keeps each part of the surface, as "module:attribute".
TOOL_ORDER_AT = "munim.constants:TOOL_ORDER"  # the server's fixed tool order
CLI_PARSER_AT: str | None = "munim.cli:cli_parser"  # a zero-argument function returning the parser
SNAPSHOT_AT = "munim.models:Snapshot"
EXPORT_MODULES = ("munim.models", "munim.constants", "munim.lint")
# Versioned files at the repository root: (file name, top-level JSON key of its version).
FORMAT_FILES = (("tools.lock", "schema_version"), ("server.json", "$schema"))
# The MCP Registry entry: its server name and package arguments are locked as well.
REGISTRY_FILE = "server.json"

NOT_SET = "set in Wave 1"
ABSENT = "absent"
_TYPING_PREFIX = re.compile(r"\b(?:typing|typing_extensions|collections\.abc)\.")
_SIMPLE = (str, int, float, bool, type(None))


class SurfaceError(Exception):
    """A part of the public surface could not be read."""


@dataclass(frozen=True)
class Probe:
    """How the script reaches the code and files it describes."""

    import_module: Callable[[str], ModuleType] = importlib.import_module
    root: Path = ROOT
    tool_order_at: str = TOOL_ORDER_AT
    cli_parser_at: str | None = CLI_PARSER_AT
    snapshot_at: str = SNAPSHOT_AT
    export_modules: tuple[str, ...] = EXPORT_MODULES
    format_files: tuple[tuple[str, str], ...] = field(default=FORMAT_FILES)

    def module(self, name: str) -> ModuleType:
        try:
            return self.import_module(name)
        except ImportError as exc:
            raise SurfaceError(
                f"cannot import {name} ({type(exc).__name__}: {exc}). It is part of the "
                "public surface in docs/public-api.md."
            ) from exc

    def resolve(self, target: str) -> Any:
        module_name, _, attr = target.partition(":")
        module = self.module(module_name)
        if not hasattr(module, attr):
            raise SurfaceError(
                f"{module_name} has no attribute {attr!r}, which the public surface "
                "needs. Restore it, or point the script at its new place and change "
                f"the surface with a version bump and {REGENERATE}."
            )
        return getattr(module, attr)


def plain(value: object) -> object:
    """A value as JSON data that is the same on every OS and Python version."""
    if isinstance(value, enum.Enum):
        value = value.value
    if isinstance(value, PurePath):
        return value.as_posix()
    if isinstance(value, set | frozenset):
        return sorted((plain(item) for item in value), key=repr)
    if isinstance(value, list | tuple):
        return [plain(item) for item in value]
    if isinstance(value, Mapping):
        return {str(key): plain(item) for key, item in value.items()}
    return value if isinstance(value, _SIMPLE) else f"<{type(value).__name__}>"


def _is_imported(name: str, value: object, module_name: str) -> bool:
    """True when ``value`` was imported into the module rather than defined there."""
    if inspect.ismodule(value):
        return True
    home = getattr(value, "__module__", None)
    if not isinstance(home, str) or home == module_name:
        return False
    if inspect.isclass(value) or inspect.isfunction(value) or inspect.isbuiltin(value):
        return True
    home_module = sys.modules.get(home)
    return home_module is not None and getattr(home_module, name, None) is value


def exported_names(module: ModuleType) -> list[str]:
    """``__all__`` when the module defines it, else its public names defined there."""
    declared = getattr(module, "__all__", None)
    if declared is not None:
        return sorted(str(name) for name in declared)
    return sorted(
        name
        for name, value in vars(module).items()
        if not name.startswith("_") and not _is_imported(name, value, module.__name__)
    )


def _parameters(func: Callable[..., object]) -> list[str]:
    return [
        f"{param.kind.name.lower()}:{param.name}" for param in inspect.signature(func).parameters.values()
    ]


def _describe_class(value: type) -> dict[str, object]:
    fields = getattr(value, "model_fields", None)
    if isinstance(fields, Mapping):
        return {
            "kind": "model",
            "fields": {
                name: "required" if info.is_required() else "optional" for name, info in fields.items()
            },
        }
    if issubclass(value, enum.Enum):
        return {"kind": "enum", "members": {m.name: plain(m.value) for m in value}}
    return {"kind": "class"}


def describe(value: object) -> dict[str, object]:
    """What a user may depend on for one exported name."""
    if inspect.isclass(value):
        return _describe_class(value)
    if inspect.isfunction(value) or inspect.isbuiltin(value):
        return {"kind": "function", "parameters": _parameters(value)}
    if typing.get_origin(value) is not None:
        return {"kind": "alias", "text": _TYPING_PREFIX.sub("", str(value))}
    if isinstance(value, (*_SIMPLE, PurePath, set, frozenset, list, tuple, Mapping)):
        return {"kind": "constant", "value": plain(value)}
    return {"kind": "value", "type": type(value).__name__}


def _tool_name(item: object) -> str:
    if isinstance(item, str):
        return item
    doc = getattr(item, "doc", None)
    for candidate in (getattr(item, "name", None), getattr(doc, "name", None)):
        if isinstance(candidate, str):
            return candidate
    raise SurfaceError(f"tool entry {item!r} is not a name and has no .name or .doc.name")


def tool_names(value: object) -> list[str]:
    """The tool names in listed order, from names or from tool values."""
    if isinstance(value, str | bytes | Mapping) or not isinstance(value, Iterable):
        raise SurfaceError(f"{TOOL_ORDER_AT} must be a sequence of tools, not {value!r}")
    names = [_tool_name(item) for item in value]
    duplicates = sorted({name for name in names if names.count(name) > 1})
    if duplicates:
        raise SurfaceError(f"tool names appear twice: {', '.join(duplicates)}")
    return names


def snapshot_schema_version(snapshot: object) -> object:
    """The default ``schema_version`` of the ``Snapshot`` model."""
    fields = getattr(snapshot, "model_fields", None)
    if not isinstance(fields, Mapping) or "schema_version" not in fields:
        raise SurfaceError(f"{SNAPSHOT_AT} has no schema_version field; snapshots must stay versioned")
    return plain(fields["schema_version"].default)


def file_version(root: Path, name: str, key: str) -> object:
    """The version a JSON file at the repository root declares, or ``ABSENT``."""
    path = root / name
    if not path.is_file():
        return ABSENT
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise SurfaceError(f"{name} is not valid JSON ({exc})") from exc
    if not isinstance(data, dict) or key not in data:
        raise SurfaceError(f"{name} has no top-level {key!r}; its format must be versioned")
    return plain(data[key])


def registry_entry(root: Path) -> object:
    """What MCP clients installing from the registry rely on: the server name and its flags."""
    path = root / REGISTRY_FILE
    if not path.is_file():
        return ABSENT
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise SurfaceError(f"{REGISTRY_FILE} is not valid JSON ({exc})") from exc
    if not isinstance(data, dict) or not isinstance(data.get("name"), str):
        raise SurfaceError(f"{REGISTRY_FILE} has no server name")
    arguments = [
        str(argument.get("name"))
        for package in data.get("packages", [])
        for argument in package.get("packageArguments", [])
    ]
    return {"name": data["name"], "packageArguments": arguments}


def _default_text(value: object) -> str:
    if isinstance(value, PurePath):
        return repr(value.as_posix())
    if isinstance(value, set | frozenset):
        return repr(sorted(value, key=repr))
    text = repr(value)
    if " at 0x" in text:
        raise SurfaceError(f"CLI default {text} has no stable text; give it a __repr__")
    return text


def _argparse_surface(actions: list[Any]) -> dict[str, object]:
    out: dict[str, object] = {}
    for action in actions:
        key = "/".join(action.option_strings) or str(action.dest)
        entry: dict[str, object] = {
            "default": _default_text(action.default),
            "required": bool(action.required),
        }
        choices = action.choices
        if isinstance(choices, Mapping) and all(hasattr(p, "_actions") for p in choices.values()):
            entry["subcommands"] = {name: cli_surface(sub) for name, sub in choices.items()}
        out[key] = entry
    return out


def cli_surface(parser: object) -> dict[str, object]:
    """Every flag of an argparse parser or a click command, with its default."""
    actions = getattr(parser, "_actions", None)
    if isinstance(actions, list):
        return dict(sorted(_argparse_surface(actions).items()))
    params = getattr(parser, "params", None)
    if isinstance(params, list):
        return {
            "/".join([*p.opts, *p.secondary_opts]): {
                "default": None if p.required else _default_text(p.default),
                "required": bool(p.required),
            }
            for p in sorted(params, key=lambda p: list(p.opts))
        }
    raise SurfaceError(f"{CLI_PARSER_AT} did not return an argparse parser or click command")


def compute_surface(probe: Probe) -> dict[str, object]:
    """The public surface of the installed ``munim``, as plain JSON data."""
    exports = {}
    for module_name in probe.export_modules:
        module = probe.module(module_name)
        exports[module_name] = {name: describe(getattr(module, name)) for name in exported_names(module)}
    formats: dict[str, object] = {
        "Snapshot.schema_version": snapshot_schema_version(probe.resolve(probe.snapshot_at)),
    }
    for name, key in probe.format_files:
        formats[name] = file_version(probe.root, name, key)
    formats[f"{REGISTRY_FILE} entry"] = registry_entry(probe.root)
    cli: object = NOT_SET
    if probe.cli_parser_at is not None:
        cli = cli_surface(probe.resolve(probe.cli_parser_at)())
    return {
        "cli": cli,
        "exports": exports,
        "formats": formats,
        "tools": tool_names(probe.resolve(probe.tool_order_at)),
    }


def render_lock(surface: Mapping[str, object], version: str) -> str:
    """The exact text of the lock file."""
    data = {"munim_version": version, "surface": surface}
    return json.dumps(data, indent=2, sort_keys=True, ensure_ascii=False) + "\n"


_VERSION = re.compile(r"(\d+)\.(\d+)\.(\d+)(?:(a|b|rc)(\d+))?")
_PHASE = {"a": 0, "b": 1, "rc": 2, None: 3}


def version_key(version: str) -> tuple[int, ...]:
    """Order ``X.Y.Z`` and ``X.Y.Z{a,b,rc}N`` versions; a final release sorts last."""
    match = _VERSION.fullmatch(version.strip())
    if match is None:
        raise SurfaceError(f"unsupported version {version!r}; use X.Y.Z or X.Y.Z(a|b|rc)N")
    major, minor, patch, phase, number = match.groups()
    return (int(major), int(minor), int(patch), _PHASE[phase], int(number or 0))


def _short(value: object) -> str:
    text = json.dumps(value, sort_keys=True, ensure_ascii=False)
    return text if len(text) <= 120 else text[:117] + "..."


def diff_surface(old: object, new: object, prefix: str = "") -> list[str]:
    """One line per name added, removed or changed between two surfaces."""
    if not (isinstance(old, dict) and isinstance(new, dict)):
        if old == new:
            return []
        return [f"changed {prefix or '<root>'}: was {_short(old)}, now {_short(new)}"]
    lines: list[str] = []
    for key in sorted(set(old) | set(new)):
        path = f"{prefix}.{key}" if prefix else str(key)
        if key not in new:
            lines.append(f"removed {path}")
        elif key not in old:
            lines.append(f"added {path}")
        else:
            lines.extend(diff_surface(old[key], new[key], path))
    return lines


def check_lock(lock: Mapping[str, object], surface: object, version: str) -> list[str]:
    """Problems with the lock file, as messages for the developer. Empty means clean."""
    locked_version = lock.get("munim_version")
    if not isinstance(locked_version, str) or not locked_version:
        return [
            "docs/public-api.lock.json has not been generated from the code yet. "
            f"Run {REGENERATE} and commit the result."
        ]
    changes = diff_surface(lock.get("surface", {}), surface)
    if changes and version_key(version) <= version_key(locked_version):
        return [
            f"The public surface changed but {DISTRIBUTION} is still at {version} "
            f"(lock: {locked_version}). Bump the version in pyproject.toml, then run "
            f"{REGENERATE}.",
            *changes,
        ]
    if changes:
        return [
            f"The public surface changed and the version is now {version}; "
            f"run {REGENERATE} and commit the lock.",
            *changes,
        ]
    if locked_version != version:
        return [
            f"{DISTRIBUTION} is {version} but the lock records {locked_version}; run {REGENERATE}.",
        ]
    return []


def read_lock(path: Path) -> dict[str, object]:
    """The lock file's data, or an empty mapping when the file does not exist."""
    if not path.is_file():
        return {}
    with path.open(encoding="utf-8") as fh:
        data = json.load(fh)
    if not isinstance(data, dict):
        raise SurfaceError(f"{path.name} must hold a JSON object")
    return data


def _run(args: argparse.Namespace, probe: Probe, version_of: Callable[[str], str]) -> int:
    lock_path: Path = args.lock
    try:
        version = version_of(DISTRIBUTION)
    except importlib.metadata.PackageNotFoundError:
        raise SurfaceError(f"{DISTRIBUTION} is not installed; run `uv sync` first") from None
    surface = compute_surface(probe)
    if args.write:
        lock_path.write_text(render_lock(surface, version), encoding="utf-8", newline="\n")
        return 0
    problems = check_lock(read_lock(lock_path), surface, version)
    for problem in problems:
        sys.stderr.write(problem + "\n")
    return 1 if problems else 0


def main(
    argv: list[str] | None = None,
    *,
    probe: Probe | None = None,
    version_of: Callable[[str], str] = importlib.metadata.version,
) -> int:
    parser = argparse.ArgumentParser(description="Check or write the public-API lock file.")
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--check", action="store_true")
    mode.add_argument("--write", action="store_true")
    parser.add_argument("--lock", type=Path, default=LOCK_PATH)
    args = parser.parse_args(argv)
    try:
        return _run(args, probe or Probe(), version_of)
    except SurfaceError as exc:
        sys.stderr.write(f"check_public_api: error: {exc}\n")
        return 2


if __name__ == "__main__":
    sys.exit(main())
