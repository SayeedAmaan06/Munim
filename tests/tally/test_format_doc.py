"""docs/formats/tally.md is the source list for every Tally tag the parser reads or a fixture uses."""

from __future__ import annotations

import re
from pathlib import Path

import pytest
from lxml import etree

from munim.tally import parse
from munim.tally.parse import clean_xml
from tests.support import FIXTURES
from tests.tally.doc_tags import attribute_rows, marked_read, tag_rows


def test_every_tag_the_parser_names_is_in_the_document() -> None:
    assert set(parse.TAGS_READ) <= set(tag_rows())
    assert set(parse.ATTRIBUTES_READ) <= set(attribute_rows())


def test_the_document_marks_exactly_the_parser_tags_as_read() -> None:
    assert marked_read(tag_rows()) == set(parse.TAGS_READ)
    assert marked_read(attribute_rows()) == set(parse.ATTRIBUTES_READ)


def test_every_tag_row_names_a_source() -> None:
    for tag, cells in tag_rows().items():
        source = cells[-2]
        assert re.search(r"\b(T\d|F1|S1)\b", source) or "not found" in source, tag


_FILES = sorted([*(FIXTURES / "tally").glob("*.xml"), *(FIXTURES / "acme").glob("*.xml")])


@pytest.mark.parametrize("path", _FILES, ids=[f"{p.parent.name}/{p.name}" for p in _FILES])
def test_fixture_xml_uses_only_documented_tags(path: Path) -> None:
    root = etree.fromstring(clean_xml(path.read_bytes()))
    elements = {str(el.tag) for el in root.iter()}
    attributes = {str(a) for el in root.iter() for a in el.attrib}
    assert elements - set(tag_rows()) == set()
    assert attributes - set(attribute_rows()) == set()
