"""One safe XML parser for the sources: no entities, no DTD, no network."""

from __future__ import annotations

import re

from lxml import etree

from munim.tally.parse import clean_xml

# Tally never writes a DOCTYPE. libxml2 expands internal entities inside attribute values even
# with resolve_entities=False, and munim.tally.parse parses with huge_tree=True, so a declared
# entity could amplify ("billion laughs") through a NAME attribute. Refuse any declaration first.
_DECLARATION = re.compile(rb"<!\s*(?:DOCTYPE|ENTITY)", re.IGNORECASE)


def declares_entities(raw: bytes) -> bool:
    """True when the XML, decoded exactly as the Tally parser decodes it, holds a DOCTYPE or ENTITY."""
    return _DECLARATION.search(clean_xml(raw)) is not None


def safe_parser() -> etree.XMLParser:
    """A parser that never expands an entity, never loads a DTD and never reaches the network."""
    return etree.XMLParser(
        resolve_entities=False,
        load_dtd=False,
        no_network=True,
        dtd_validation=False,
        huge_tree=False,
        recover=False,
    )


def parse_strict(raw: bytes) -> etree._Element | None:
    """The root element, or None when the bytes are not well-formed XML or declare a DOCTYPE/ENTITY."""
    if declares_entities(raw):
        return None
    try:
        return etree.fromstring(raw, safe_parser())
    except etree.XMLSyntaxError:
        return None
