"""Render a ``ToolDoc`` into the description a model reads, and hash it for the lock file.

Owned by the lead. The server uses ``render`` for every tool, so a description can only say
what its ``ToolDoc`` says.
"""

from __future__ import annotations

import hashlib
import json

from munim.models import ToolDoc


def _sentence(text: str) -> str:
    """The text with surrounding space removed and exactly one closing full stop."""
    t = " ".join(text.split())
    return t if t.endswith((".", "?", "!")) else f"{t}."


def render(doc: ToolDoc) -> str:
    """The description: purpose, when to use it, its limits, and what each parameter means."""
    parts = [_sentence(doc.purpose), f"Use when: {_sentence(doc.use_when)}"]
    parts.append("Limits: " + " ".join(_sentence(limit.text) for limit in doc.limits))
    if doc.params:
        params = " ".join(f"{name}: {_sentence(meaning)}" for name, meaning in doc.params.items())
        parts.append(f"Parameters: {params}")
    return " ".join(parts)


def word_count(text: str) -> int:
    return len(text.split())


def doc_hash(doc: ToolDoc) -> str:
    """SHA-256 of everything a client sees for this tool: its name, title, tier and description."""
    seen = {"name": doc.name, "title": doc.title, "tier": doc.tier, "description": render(doc)}
    data = json.dumps(seen, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(data.encode("utf-8")).hexdigest()
