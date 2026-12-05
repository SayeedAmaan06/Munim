"""``tools.lock``: hashes of everything a model is told, per tool and per part. Owned by agent B1.

The point: a client or a reviewer can detect any change to what a model is told. ``check_lock``
names the tool and the part that changed (title, tier, purpose, usage, which limit, which
parameter meaning, the input or output schema) and also requires the file to be byte for byte
what ``write_lock`` writes, so a hand edit is caught. The lock stores hashes, not prose, except
each tool's name, title and tier.
"""

from __future__ import annotations

import hashlib
import importlib.metadata
import json
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Final

from munim import docs
from munim.constants import DISTRIBUTION, PROTOCOL_REVISION, SCHEMA_VERSION, TOOL_ORDER
from munim.protocols import Tool
from munim.server import input_schema, output_schema

AnyTool = Tool[Any, Any]
Entry = dict[str, Any]
LOCK_FIX: Final = "run: uv run python -m munim.lint --write-lock"
LOCK_ABOUT: Final = (
    "SHA-256 of everything a model is told about each tool: its description (docs.doc_hash), its "
    "input and output JSON schemas, and each part of its ToolDoc. A client or a reviewer can detect "
    "any change to what a model is told. See docs/description-quality.md."
)
_TOP_KEYS: Final = frozenset(
    {"schema_version", "distribution", "version", "protocol_revision", "about", "tools"}
)
_ENTRY_KEYS: Final = frozenset(
    {"name", "title", "tier", "description_sha256", "input_schema_sha256", "output_schema_sha256", "parts"}
)
_PART_KEYS: Final = frozenset({"purpose", "use_when", "limits", "params"})


class LockFormatError(ValueError):
    """``tools.lock`` cannot be read as a lock."""


@dataclass(frozen=True)
class LockCheck:
    """What ``check_lock`` found: each problem, and the locked tools that are not installed."""

    problems: tuple[str, ...]
    unchecked: tuple[str, ...]


def _sha256(value: object) -> str:
    data = json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(data.encode("utf-8")).hexdigest()


def _text_sha256(text: str) -> str:
    """Hash of the text as a model reads it: whitespace runs collapse, as ``docs.render`` does."""
    return _sha256(" ".join(text.split()))


def lock_entry(tool: AnyTool) -> Entry:
    doc = tool.doc
    return {
        "name": doc.name,
        "title": doc.title,
        "tier": doc.tier,
        "description_sha256": docs.doc_hash(doc),
        "input_schema_sha256": _sha256(input_schema(tool)),
        "output_schema_sha256": _sha256(output_schema(tool)),
        "parts": {
            "purpose": _text_sha256(doc.purpose),
            "use_when": _text_sha256(doc.use_when),
            "limits": [_text_sha256(limit.text) for limit in doc.limits],
            "params": {key: _text_sha256(meaning) for key, meaning in doc.params.items()},
        },
    }


def lock_entries(tools: Sequence[AnyTool]) -> tuple[Entry, ...]:
    return tuple(lock_entry(tool) for tool in tools)


def product_version() -> str:
    """The installed version of the distribution; the lock is meaningless without it."""
    return importlib.metadata.version(DISTRIBUTION)


def _header() -> dict[str, object]:
    return {
        "schema_version": SCHEMA_VERSION,
        "distribution": DISTRIBUTION,
        "version": product_version(),
        "protocol_revision": PROTOCOL_REVISION,
    }


def render_lock(entries: Sequence[Entry]) -> str:
    """The exact text of a lock holding ``entries``: canonical key order, two-space indent, LF."""
    document = {**_header(), "about": LOCK_ABOUT, "tools": list(entries)}
    return json.dumps(document, indent=2, ensure_ascii=False, sort_keys=True) + "\n"


def _is_hash(value: object) -> bool:
    return isinstance(value, str) and len(value) == 64


def _valid_entry(entry: object) -> bool:
    if not isinstance(entry, dict) or set(entry) != _ENTRY_KEYS:
        return False
    parts = entry["parts"]
    if not isinstance(parts, dict) or set(parts) != _PART_KEYS:
        return False
    limits, params = parts["limits"], parts["params"]
    return (
        all(isinstance(entry[k], str) for k in ("name", "title", "tier"))
        and all(
            _is_hash(entry[k]) for k in ("description_sha256", "input_schema_sha256", "output_schema_sha256")
        )
        and _is_hash(parts["purpose"])
        and _is_hash(parts["use_when"])
        and isinstance(limits, list)
        and all(map(_is_hash, limits))
        and isinstance(params, dict)
        and all(map(_is_hash, params.values()))
    )


def read_lock(path: Path) -> tuple[bytes, dict[str, object], tuple[Entry, ...]]:
    """The raw bytes, the header and the entries; ``LockFormatError`` when it is not a lock."""
    raw = path.read_bytes()
    try:
        data = json.loads(raw.decode("utf-8"))
    except UnicodeDecodeError as exc:
        raise LockFormatError("not UTF-8") from exc
    except json.JSONDecodeError as exc:
        raise LockFormatError(f"not JSON ({exc.msg})") from exc
    if not isinstance(data, dict) or set(data) != _TOP_KEYS or not isinstance(data["tools"], list):
        raise LockFormatError("not a lock document")
    if not all(_valid_entry(e) for e in data["tools"]):
        raise LockFormatError("a tool entry is damaged")
    return raw, data, tuple(data["tools"])


def _merged(fresh: Sequence[Entry], old: Sequence[Entry], prune: bool = False) -> list[Entry]:
    """Fresh entries in ``TOOL_ORDER``; unless ``prune``, also every old entry of a tool not in ``fresh``.

    Old entries of tools outside ``TOOL_ORDER`` follow, in their old order, until pruned.
    """
    kept = () if prune else old
    by_name = {e["name"]: e for e in kept} | {e["name"]: e for e in fresh}
    ordered = [by_name[name] for name in TOOL_ORDER if name in by_name]
    return ordered + [e for e in kept if e["name"] not in TOOL_ORDER]


def write_lock(path: Path, tools: Sequence[AnyTool], prune: bool = False) -> int:
    """Write the lock for ``tools``; return the number of entries.

    A tool not in ``tools`` keeps the entry it had in the old lock unless ``prune`` is set: an
    entry is dropped only on that explicit request, never silently. A damaged old lock raises
    ``LockFormatError`` rather than losing those entries.
    """
    old = read_lock(path)[2] if path.is_file() else ()
    entries = _merged(lock_entries(tools), old, prune)
    path.write_text(render_lock(entries), encoding="utf-8", newline="\n")
    return len(entries)


def _header_problems(data: dict[str, object]) -> list[str]:
    return [
        f"{key} changed: the lock has {data.get(key)!r}, the code has {want!r}; {LOCK_FIX}"
        for key, want in _header().items()
        if data.get(key) != want
    ]


def _order_problems(locked: Sequence[str], present: Sequence[str]) -> list[str]:
    out = [f"{name}: not in TOOL_ORDER; {LOCK_FIX} --prune" for name in locked if name not in TOOL_ORDER]
    known = [TOOL_ORDER.index(n) for n in locked if n in TOOL_ORDER]
    if known != sorted(set(known)):
        out.append(f"the lock's tools are not in TOOL_ORDER order; {LOCK_FIX}")
    if [n for n in locked if n in present] != [n for n in present if n in locked]:
        out.append(f"the tools are not in the lock's order; {LOCK_FIX}")
    return out


def _list_changes(label: str, now: Sequence[str], was: Sequence[str]) -> list[str]:
    out = []
    for i in range(max(len(now), len(was))):
        if i >= len(was):
            out.append(f"{label} {i + 1} added")
        elif i >= len(now):
            out.append(f"{label} {i + 1} removed")
        elif now[i] != was[i]:
            out.append(f"{label} {i + 1} changed")
    return out


def _param_changes(now: dict[str, str], was: dict[str, str]) -> list[str]:
    out = []
    for key in sorted(set(now) | set(was)):
        if key not in was:
            out.append(f"parameter {key} added")
        elif key not in now:
            out.append(f"parameter {key} removed")
        elif now[key] != was[key]:
            out.append(f"meaning of {key} changed")
    return out


def entry_changes(now: Entry, was: Entry) -> list[str]:
    """Each part that differs between a fresh entry and a locked one, in reading order."""
    out = [f"{key} changed" for key in ("title", "tier") if now[key] != was[key]]
    out += [f"{key} changed" for key in ("purpose", "use_when") if now["parts"][key] != was["parts"][key]]
    out += _list_changes("limit", now["parts"]["limits"], was["parts"]["limits"])
    out += _param_changes(now["parts"]["params"], was["parts"]["params"])
    if not out and now["description_sha256"] != was["description_sha256"]:
        out.append("description changed (its rendering)")
    for key, label in (("input_schema_sha256", "input schema"), ("output_schema_sha256", "output schema")):
        if now[key] != was[key]:
            out.append(f"{label} changed")
    return out


def check_lock(path: Path, tools: Sequence[AnyTool]) -> LockCheck:
    """Compare the lock with ``tools``, naming each tool and each part changed.

    A locked tool that is not in ``tools`` is not installed here: it is listed in ``unchecked``.
    """
    if not path.is_file():
        return LockCheck((f"{path.name} is missing; {LOCK_FIX}",), ())
    try:
        raw, data, entries = read_lock(path)
    except (LockFormatError, OSError) as exc:
        return LockCheck((f"{path.name} is not a valid lock: {exc}; {LOCK_FIX}",), ())
    fresh = lock_entries(tools)
    names = [e["name"] for e in fresh]
    locked = {e["name"]: e for e in entries}
    problems = _header_problems(data) + _order_problems([e["name"] for e in entries], names)
    for entry in fresh:
        was = locked.get(entry["name"])
        if was is None:
            problems.append(f"{entry['name']}: not in the lock; {LOCK_FIX}")
        else:
            problems += [f"{entry['name']}: {change}; {LOCK_FIX}" for change in entry_changes(entry, was)]
    if not problems and raw != render_lock(_merged(fresh, entries)).encode("utf-8"):
        problems.append(
            f"{path.name} is not byte for byte what --write-lock writes (a hand edit?); {LOCK_FIX}"
        )
    return LockCheck(tuple(problems), tuple(n for n in locked if n not in names))
