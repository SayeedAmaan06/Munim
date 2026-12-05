"""Every test that PRIVACY.md and SECURITY.md cite as proof exists."""

from __future__ import annotations

import re

import pytest

from tests.support import REPO

CITED = re.compile(r"(tests/[a-z_/]+\.py)::([a-z0-9_]+)")


@pytest.mark.parametrize("page", ["PRIVACY.md", "SECURITY.md"])
def test_every_cited_test_exists(page: str) -> None:
    text = (REPO / page).read_text(encoding="utf-8")
    cited = CITED.findall(text)
    assert cited, page
    for path, name in cited:
        source = (REPO / path).read_text(encoding="utf-8")
        assert re.search(rf"def {name}\b", source), f"{page} cites {path}::{name}, which does not exist"
