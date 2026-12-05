"""Tally XML export bytes -> domain objects.

Tally's XML is often dirty: control characters (``&#4;`` before "Primary"), UTF-16 bodies,
and voucher entries under either ``ALLLEDGERENTRIES.LIST`` or ``LEDGERENTRIES.LIST``.
"""

from __future__ import annotations

import io
import re
from datetime import date

from lxml import etree

from munim.books import Group, Ledger, Voucher
from munim.tally._lines import _entries, _inventory, _inventory_kids
from munim.tally._tree import Kids, _child_text, _get, _kids, _text


class TallyError(Exception):
    """Tally answered with an error (``<LINEERROR>``) or an unusable body."""


# Every tag and attribute this module reads. docs/formats/tally.md gives the source of each, and
# tests/tally/test_format_doc.py holds this list and that document to each other.
TAGS_READ: tuple[str, ...] = (
    "LINEERROR",
    "GROUP",
    "LEDGER",
    "NAME.LIST",
    "NAME",
    "PARENT",
    "INCOMETAXNUMBER",
    "PARTYGSTIN",
    "LEDGSTREGDETAILS.LIST",
    "GSTIN",
    "GSTDUTYHEAD",
    "VOUCHER",
    "DATE",
    "GUID",
    "VOUCHERTYPENAME",
    "VOUCHERNUMBER",
    "NARRATION",
    "ISCANCELLED",
    "ISOPTIONAL",
    "ISDELETED",
    "REFERENCE",
    "REFERENCEDATE",
    "PARTYLEDGERNAME",
    "PLACEOFSUPPLY",
    "ALLLEDGERENTRIES.LIST",
    "LEDGERENTRIES.LIST",
    "LEDGERNAME",
    "AMOUNT",
    "ALLINVENTORYENTRIES.LIST",
    "INVENTORYENTRIES.LIST",
    "STOCKITEMNAME",
    "ACTUALQTY",
    "BILLEDQTY",
    "GSTHSNNAME",
    "RATEDETAILS.LIST",
    "GSTRATEDUTYHEAD",
    "GSTRATE",
    "ACCOUNTINGALLOCATIONS.LIST",
)
ATTRIBUTES_READ: tuple[str, ...] = ("NAME", "REMOTEID", "VCHTYPE")

_CHAR_REF = re.compile(r"&#(x[0-9a-fA-F]+|[0-9]+);")
_MAX_REF_DIGITS = 8  # a longer numeric reference cannot name a legal character
_ILLEGAL = re.compile("[\x00-\x08\x0b\x0c\x0e-\x1f￾￿]")
_XML_DECL = re.compile(r"^\s*<\?xml[^>]*\?>")
_DECLARATION = re.compile(rb"<!\s*(?:DOCTYPE|ENTITY)", re.IGNORECASE)


def _legal(cp: int) -> bool:
    return (
        cp in (0x9, 0xA, 0xD) or 0x20 <= cp <= 0xD7FF or 0xE000 <= cp <= 0xFFFD or 0x10000 <= cp <= 0x10FFFF
    )


def _encoding(raw: bytes) -> tuple[str, bytes]:
    """The one encoding to try, by BOM, then by the zero-byte pattern of UTF-16, else UTF-8."""
    if raw.startswith(b"\xef\xbb\xbf"):
        return "utf-8", raw[3:]
    if raw.startswith((b"\xff\xfe", b"\xfe\xff")):
        return "utf-16", raw
    if len(raw) >= 2 and raw[0] != 0 and raw[1] == 0:
        return "utf-16-le", raw
    if len(raw) >= 2 and raw[0] == 0 and raw[1] != 0:
        return "utf-16-be", raw
    return "utf-8", raw


def _decode(raw: bytes) -> str:
    """Strict decoding: a damaged byte would silently change a name or an amount, so it is refused."""
    encoding, body = _encoding(raw)
    try:
        return body.decode(encoding)
    except UnicodeDecodeError:
        raise TallyError("Tally returned a body that is not valid UTF-8 or UTF-16.") from None


def clean_xml(raw: bytes) -> bytes:
    """Decode UTF-8 or UTF-16 (by BOM or byte pattern) strictly, drop characters illegal in XML 1.0
    and numeric references to them, and return UTF-8 bytes without an XML declaration. Raises
    TallyError when the body is not valid UTF-8 or UTF-16."""
    text = _decode(raw)

    def fix_ref(m: re.Match[str]) -> str:
        body = m.group(1)
        digits = body[1:] if body[0] in "xX" else body
        if len(digits.lstrip("0")) > _MAX_REF_DIGITS:
            return ""
        cp = int(digits, 16) if body[0] in "xX" else int(digits)
        return m.group(0) if _legal(cp) else ""

    text = _CHAR_REF.sub(fix_ref, text)
    text = _ILLEGAL.sub("", text)
    text = _XML_DECL.sub("", text, count=1)
    return text.encode("utf-8")


def _checked(raw: bytes) -> bytes:
    """The cleaned body, refused when empty or when it declares a DOCTYPE or ENTITY."""
    cleaned = clean_xml(raw)
    if not cleaned.strip():
        raise TallyError("Tally returned an empty response.")
    # libxml2 expands internal entities in attribute values even with resolve_entities=False, so
    # any declaration is refused here, for every caller. Tally's exports declare none.
    if _DECLARATION.search(cleaned):
        raise TallyError("Tally returned XML with a DOCTYPE or ENTITY declaration, which is refused.")
    return cleaned


def _malformed(exc: etree.XMLSyntaxError) -> TallyError:
    return TallyError(f"Tally returned malformed or truncated XML: {exc}")


def _line_errors(errors: list[str]) -> TallyError:
    return TallyError("; ".join(e for e in errors if e) or "Tally reported an error.")


def _root(raw: bytes) -> etree._Element:
    cleaned = _checked(raw)
    # clean_xml has already removed the characters Tally gets wrong, so anything the parser still
    # rejects (a truncated body, an unclosed ENVELOPE) would lose data: fail instead of recovering.
    parser = etree.XMLParser(
        recover=False, resolve_entities=False, load_dtd=False, no_network=True, huge_tree=False
    )
    try:
        root = etree.fromstring(cleaned, parser)
    except etree.XMLSyntaxError as exc:
        raise _malformed(exc) from exc
    errors = [_text(e) for e in root.iter("LINEERROR")]
    if errors:
        raise _line_errors(errors)
    return root


def _name(el: etree._Element) -> str:
    name = (el.get("NAME") or "").strip()
    if name:
        return name
    nested = el.find("NAME.LIST/NAME")
    if nested is not None:
        return _text(nested)
    return _child_text(el, "NAME")


def _parent(el: etree._Element) -> str:
    parent = _child_text(el, "PARENT")
    return "Primary" if parent in ("", "Primary") else parent


def parse_groups(raw: bytes) -> tuple[Group, ...]:
    root = _root(raw)
    out = [Group(_name(g), _parent(g)) for g in root.iter("GROUP")]
    return tuple(g for g in out if g.name)


def parse_ledgers(raw: bytes) -> tuple[Ledger, ...]:
    root = _root(raw)
    out: list[Ledger] = []
    for el in root.iter("LEDGER"):
        name = _name(el)
        if not name:
            continue
        pan = _child_text(el, "INCOMETAXNUMBER").upper() or None
        gstin = _child_text(el, "PARTYGSTIN").upper() or None
        if gstin is None:
            regs = [_child_text(r, "GSTIN").upper() for r in el.findall("LEDGSTREGDETAILS.LIST")]
            regs = [g for g in regs if g]
            gstin = regs[-1] if regs else None
        duty_head = _child_text(el, "GSTDUTYHEAD") or None
        out.append(Ledger(name, _parent(el), pan, gstin, duty_head))
    return tuple(out)


def _date(text: str) -> date:
    """YYYYMMDD, eight ASCII digits, as a date. Raises ValueError otherwise."""
    t = text.strip()
    try:
        if len(t) != 8 or not t.isascii() or not t.isdigit():
            raise ValueError
        return date(int(t[:4]), int(t[4:6]), int(t[6:]))
    except ValueError:
        raise ValueError(f"date {text!r} is not YYYYMMDD") from None


def _optional_date(text: str) -> date | None:
    return _date(text) if text.strip() else None


def _voucher(kids: Kids, attrib: dict[str, str], n: int) -> Voucher:
    """One voucher. Raises TallyError naming it when a date, amount, quantity or rate is unreadable."""
    guid = _get(kids, "GUID") or attrib.get("REMOTEID", "").strip()
    vtype = _get(kids, "VOUCHERTYPENAME") or attrib.get("VCHTYPE", "").strip()
    number = _get(kids, "VOUCHERNUMBER")
    try:
        d = _date(_get(kids, "DATE"))
        inventory_kids = _inventory_kids(kids)
        entries = _entries(kids, inventory_kids)
        reference_date = _optional_date(_get(kids, "REFERENCEDATE"))
        inventory = _inventory(inventory_kids)
    except ValueError as exc:
        raise TallyError(f"Voucher {guid or '(no GUID)'} ({vtype} {number}): {exc}.") from None
    return Voucher(
        # A voucher without GUID or REMOTEID gets an id that cannot collide with another's.
        guid=guid or f"{d:%Y%m%d}-{vtype}-{number}-{n}",
        date=d,
        vtype=vtype,
        number=number,
        narration=_get(kids, "NARRATION"),
        entries=entries,
        reference=_get(kids, "REFERENCE"),
        reference_date=reference_date,
        party_ledger=_get(kids, "PARTYLEDGERNAME"),
        party_gstin=_get(kids, "PARTYGSTIN").upper() or None,
        place_of_supply=_get(kids, "PLACEOFSUPPLY"),
        inventory=inventory,
    )


def _release(el: etree._Element) -> None:
    """Free a read VOUCHER and the siblings before it, so memory stays near the size of the result."""
    el.clear()
    parent = el.getparent()
    if parent is not None:
        while el.getprevious() is not None:
            del parent[0]


# Why a voucher is left out on purpose, and the flag that says so.
SKIP_REASONS: tuple[tuple[str, str], ...] = (
    ("cancelled", "ISCANCELLED"),
    ("optional", "ISOPTIONAL"),
    ("deleted", "ISDELETED"),
)


def parse_vouchers_counted(raw: bytes) -> tuple[tuple[Voucher, ...], dict[str, int]]:
    """Vouchers, and how many were left out on purpose, by reason: ``cancelled``, ``optional`` and
    ``deleted`` (every key is present). A voucher with an unreadable date, amount, quantity or rate,
    or a line with an amount but no name, raises TallyError naming it, rather than being dropped.

    The body is streamed, one VOUCHER at a time. As with a whole-tree parse, malformed XML wins over
    a LINEERROR, which wins over the first bad voucher."""
    events = etree.iterparse(
        io.BytesIO(_checked(raw)),
        events=("end",),
        tag=("VOUCHER", "LINEERROR"),
        recover=False,
        resolve_entities=False,
        load_dtd=False,
        no_network=True,
        huge_tree=False,
    )
    out: list[Voucher] = []
    skipped = dict.fromkeys((reason for reason, _ in SKIP_REASONS), 0)
    errors: list[str] = []
    first_bad: TallyError | None = None
    n = 0
    try:
        for _, el in events:
            if el.tag == "LINEERROR":
                errors.append(_text(el))
                continue
            n += 1
            kids = _kids(el)
            reason = next((r for r, flag in SKIP_REASONS if _get(kids, flag).lower() == "yes"), None)
            if reason is not None:
                skipped[reason] += 1
            elif first_bad is None:
                try:
                    out.append(_voucher(kids, dict(el.attrib), n))
                except TallyError as exc:
                    first_bad = exc
            _release(el)
    except etree.XMLSyntaxError as exc:
        raise _malformed(exc) from exc
    if errors:
        raise _line_errors(errors)
    if first_bad is not None:
        raise first_bad
    return tuple(out), skipped


def parse_vouchers(raw: bytes) -> tuple[Voucher, ...]:
    """Vouchers, skipping cancelled, optional and deleted ones (``parse_vouchers_counted`` counts
    them). Raises TallyError as ``parse_vouchers_counted`` does."""
    return parse_vouchers_counted(raw)[0]
