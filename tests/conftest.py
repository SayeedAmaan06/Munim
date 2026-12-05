"""Shared test helpers. Owned by the lead."""

from __future__ import annotations

from pathlib import Path

FIXTURES = Path(__file__).resolve().parent.parent / "fixtures"


def fixture(name: str) -> bytes:
    """The bytes of a recorded Tally export under ``fixtures/tally``."""
    return (FIXTURES / "tally" / name).read_bytes()
