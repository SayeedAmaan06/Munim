"""Reading text from lxml elements: whole text, and an element's children by tag in one pass."""

from __future__ import annotations

from lxml import etree


def _text(el: etree._Element | None) -> str:
    if el is None:
        return ""
    if len(el) == 0:  # no child nodes at all: the text is the whole of itertext()
        return (el.text or "").strip()
    return "".join(str(t) for t in el.itertext()).strip()


def _child_text(el: etree._Element, tag: str) -> str:
    return _text(el.find(tag))


# An element's children by tag, in document order, read in one pass. kids[tag][0] is what
# el.find(tag) returns, and kids.get(tag, []) is el.findall(tag); comments are left out, as find does.
Kids = dict[str, list[etree._Element]]


def _kids(el: etree._Element) -> Kids:
    out: Kids = {}
    for child in el:
        if isinstance(child.tag, str):
            out.setdefault(child.tag, []).append(child)
    return out


def _get(kids: Kids, tag: str) -> str:
    found = kids.get(tag)
    return _text(found[0]) if found else ""
