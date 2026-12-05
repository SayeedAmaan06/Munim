"""Read a GSTR-2B JSON file into typed documents.

Every key read here is named in the constants below, and each is a field that
``docs/formats/gstr2b.md`` marks as found in a primary source. ``tests/gst/test_gstr2b.py`` checks
that each exists in one of the official samples in ``fixtures/gstr2b/`` and that the parser
touches no other key.

Ruling R16: both published shapes are read, item lines (API v1.0 to v3.0) and document totals
(v4.0 on), told apart by structure; any ``data.version`` other than "1.0" is refused, and so is a
document carrying both shapes or neither. Documents in ``docRejdata`` are marked rejected.

Amounts are ``Decimal`` straight from the JSON text (``parse_float=Decimal``); a float never
exists. Each must be finite, a multiple of 0.01 and within the documented ``Decimal(13,2)``
maximum. Dates are ``DD-MM-YYYY`` and periods ``MMYYYY``. An absent optional tax amount
(``igst``, ``cgst``, ``sgst``, ``cess``) is zero. Every refusal names the file and the JSON path.
"""

from __future__ import annotations

import datetime as dt
import json
import re
from collections.abc import Iterator, Mapping
from dataclasses import dataclass
from decimal import Decimal
from typing import Final, Literal, NoReturn

from munim.books import CENT, ZERO
from munim.errors import UNSUPPORTED_FILE, MunimError
from munim.gst.values import Values
from munim.util import total

# --- The keys read, in one place --------------------------------------------------------------
K_CHKSUM: Final = "chksum"
K_DATA: Final = "data"
K_VERSION: Final = "version"
K_GSTIN: Final = "gstin"
K_RTNPRD: Final = "rtnprd"
K_DOCDATA: Final = "docdata"
K_DOCREJDATA: Final = "docRejdata"
K_CTIN: Final = "ctin"
K_TRDNM: Final = "trdnm"
K_INV: Final = "inv"
K_NT: Final = "nt"
K_INUM: Final = "inum"
K_NTNUM: Final = "ntnum"
K_TYP: Final = "typ"
K_DT: Final = "dt"
K_VAL: Final = "val"
K_TXVAL: Final = "txval"
K_IGST: Final = "igst"
K_CGST: Final = "cgst"
K_SGST: Final = "sgst"
K_CESS: Final = "cess"
K_ITEMS: Final = "items"
K_OINUM: Final = "oinum"
K_OIDT: Final = "oidt"
K_ONTNUM: Final = "ontnum"
K_ONTDT: Final = "ontdt"

# Section -> (document list key, number key, original number key, original date key).
SECTIONS: Final[Mapping[str, tuple[str, str, str | None, str | None]]] = {
    "b2b": (K_INV, K_INUM, None, None),
    "b2ba": (K_INV, K_INUM, K_OINUM, K_OIDT),
    "cdnr": (K_NT, K_NTNUM, None, None),
    "cdnra": (K_NT, K_NTNUM, K_ONTNUM, K_ONTDT),
}
TAX_KEYS: Final = (K_IGST, K_CGST, K_SGST, K_CESS)
FIELDS_READ: Final[frozenset[str]] = frozenset(
    {
        K_CHKSUM, K_DATA, K_VERSION, K_GSTIN, K_RTNPRD, K_DOCDATA, K_DOCREJDATA, K_CTIN, K_TRDNM,
        K_INV, K_NT, K_INUM, K_NTNUM, K_TYP, K_DT, K_VAL, K_TXVAL, K_IGST, K_CGST, K_SGST, K_CESS,
        K_ITEMS, K_OINUM, K_OIDT, K_ONTNUM, K_ONTDT, *SECTIONS,
    }
)  # fmt: skip

SUPPORTED_VERSION: Final = "1.0"
# "Decimal(13,2)", schema maximum 9999999999999.99, multipleOf 0.01 (docs/formats/gstr2b.md, section 3).
MAX_AMOUNT: Final = Decimal("9999999999999.99")
NOTE_KINDS: Final[Mapping[str, Literal["credit_note", "debit_note"]]] = {
    "C": "credit_note",
    "D": "debit_note",
}
_DATE_RE = re.compile(r"([0-9]{2})-([0-9]{2})-([0-9]{4})")
_PERIOD_RE = re.compile(r"(0[1-9]|1[012])((19|20)[0-9][0-9])")
_FIX = "Download the GSTR-2B JSON again from the GST portal and put the unchanged file in the books folder."

DocKind = Literal["invoice", "credit_note", "debit_note"]
Node = dict[str, object]


@dataclass(frozen=True)
class Gstr2bDocument:
    """One supplier document in GSTR-2B. Amounts are as the file gives them, credit notes positive."""

    section: str
    kind: DocKind
    supplier_gstin: str
    supplier_name: str
    number: str
    date: dt.date
    value: Decimal
    taxable_value: Decimal
    igst: Decimal
    cgst: Decimal
    sgst: Decimal
    cess: Decimal
    rejected: bool
    original_number: str | None = None
    original_date: dt.date | None = None

    @property
    def values(self) -> Values:
        return Values(self.value, self.taxable_value, self.igst, self.cgst, self.sgst, self.cess)


@dataclass(frozen=True)
class Gstr2b:
    recipient_gstin: str
    period: str  # "YYYY-MM"
    documents: tuple[Gstr2bDocument, ...]


class _MalformedError(Exception):
    """A fault in the file, with its JSON path. ``parse`` turns it into a ``MunimError``."""


def _fail(detail: str) -> NoReturn:
    raise _MalformedError(detail)


def _reject_constant(name: str) -> NoReturn:
    raise ValueError(f"{name} is not allowed")


def _decode(text: str) -> object:
    """JSON with every number as ``Decimal`` or ``int``; NaN and Infinity are refused."""
    return json.loads(text, parse_float=Decimal, parse_constant=_reject_constant)


def _object(node: object, path: str) -> Node:
    if not isinstance(node, dict):
        _fail(f"is not the documented envelope: {path} is not an object.")
    return node


def _list(node: object, path: str) -> list[object]:
    if not isinstance(node, list):
        _fail(f"is malformed: {path} is not a list.")
    return node


def _string(node: Node, key: str, path: str) -> str:
    value = node.get(key)
    if not isinstance(value, str):
        _fail(f"is malformed: {path}.{key} is missing or not a string.")
    return value


def _amount(node: Node, key: str, path: str, *, required: bool) -> Decimal:
    value = node.get(key)
    if value is None and not required:
        return ZERO
    where = f"{path}.{key}"
    if isinstance(value, bool) or not isinstance(value, (Decimal, int)):
        _fail(f"is malformed: amount {where} is missing or not a number.")
    amount = Decimal(value)
    if not amount.is_finite() or abs(amount) > MAX_AMOUNT or amount % CENT != ZERO:
        _fail(f"is malformed: amount {where} is outside Decimal(13,2).")
    return amount


def _date(node: Node, key: str, path: str) -> dt.date:
    match = _DATE_RE.fullmatch(_string(node, key, path))
    if match is None:
        _fail(f"is malformed: date {path}.{key} is not DD-MM-YYYY.")
    try:
        return dt.date(int(match[3]), int(match[2]), int(match[1]))
    except ValueError:
        _fail(f"is malformed: date {path}.{key} is not a calendar date.")


def _amounts(doc: Node, path: str) -> tuple[Decimal, Decimal, Decimal, Decimal, Decimal]:
    """Taxable value then the four taxes, from document totals or from item lines."""
    has_items, has_totals = K_ITEMS in doc, K_TXVAL in doc
    if has_items == has_totals:
        _fail(f"has a document shape this reader does not know at {path}: it needs item lines or totals.")
    if has_totals:
        rows = [doc]
        paths = [path]
    else:
        items = _list(doc[K_ITEMS], f"{path}.{K_ITEMS}")
        paths = [f"{path}.{K_ITEMS}[{i}]" for i in range(len(items))]
        rows = [_object(item, p) for item, p in zip(items, paths, strict=True)]
    taxable = total(_amount(r, K_TXVAL, p, required=True) for r, p in zip(rows, paths, strict=True))
    igst, cgst, sgst, cess = (
        total(_amount(r, k, p, required=False) for r, p in zip(rows, paths, strict=True)) for k in TAX_KEYS
    )
    return taxable, igst, cgst, sgst, cess


def _kind(section: str, doc: Node, path: str) -> DocKind:
    if section in ("b2b", "b2ba"):
        return "invoice"
    kind = NOTE_KINDS.get(_string(doc, K_TYP, path))
    if kind is None:
        _fail(f"is malformed: {path}.typ is neither C nor D.")
    return kind


def _document(section: str, supplier: Node, doc: Node, path: str, rejected: bool) -> Gstr2bDocument:
    _, number_key, original_key, original_date_key = SECTIONS[section]
    taxable, igst, cgst, sgst, cess = _amounts(doc, path)
    name = supplier.get(K_TRDNM)
    return Gstr2bDocument(
        section=section,
        kind=_kind(section, doc, path),
        supplier_gstin=_string(supplier, K_CTIN, path),
        supplier_name=name if isinstance(name, str) else "",
        number=_string(doc, number_key, path),
        date=_date(doc, K_DT, path),
        value=_amount(doc, K_VAL, path, required=True),
        taxable_value=taxable,
        igst=igst,
        cgst=cgst,
        sgst=sgst,
        cess=cess,
        rejected=rejected,
        original_number=_string(doc, original_key, path) if original_key else None,
        original_date=_date(doc, original_date_key, path) if original_date_key else None,
    )


def _documents(block: Node, block_path: str, rejected: bool) -> Iterator[Gstr2bDocument]:
    for section, (list_key, *_) in SECTIONS.items():
        suppliers = block.get(section)
        if suppliers is None:
            continue
        for i, supplier in enumerate(_list(suppliers, f"{block_path}.{section}")):
            s_path = f"{block_path}.{section}[{i}]"
            supplier_obj = _object(supplier, s_path)
            for j, doc in enumerate(_list(supplier_obj.get(list_key), f"{s_path}.{list_key}")):
                d_path = f"{s_path}.{list_key}[{j}]"
                yield _document(section, supplier_obj, _object(doc, d_path), d_path, rejected)


def _envelope(text: str) -> tuple[Node, str, str]:
    """The ``data`` object, the period as YYYY-MM and the recipient GSTIN."""
    try:
        root = _decode(text)
    except (ValueError, RecursionError):
        _fail("is not JSON.")
    root_obj = _object(root, "the file")
    if K_CHKSUM not in root_obj or K_DATA not in root_obj:
        _fail("is not the documented envelope with chksum and data.")
    data = _object(root_obj[K_DATA], K_DATA)
    version = data.get(K_VERSION)
    if not isinstance(version, str) or version != SUPPORTED_VERSION:
        _fail(f"has a version that is not supported: only data.version {SUPPORTED_VERSION} is read.")
    match = _PERIOD_RE.fullmatch(_string(data, K_RTNPRD, K_DATA))
    if match is None:
        _fail("is malformed: data.rtnprd is not a return period MMYYYY.")
    return data, f"{match[2]}-{match[1]}", _string(data, K_GSTIN, K_DATA)


def _error(name: str | None, err: _MalformedError) -> MunimError:
    label = f"The GSTR-2B file {name!r}" if name else "The GSTR-2B file"
    return MunimError(UNSUPPORTED_FILE, f"{label} {err}", _FIX)


def read_period(text: str, name: str | None = None) -> str:
    """The return period of a file as YYYY-MM, reading only its envelope."""
    try:
        return _envelope(text)[1]
    except _MalformedError as err:
        raise _error(name, err) from None


def parse(text: str, name: str | None = None) -> Gstr2b:
    """The documents of one GSTR-2B file, or ``MunimError(UNSUPPORTED_FILE)`` naming what is wrong."""
    try:
        data, period, recipient = _envelope(text)
        if K_DOCDATA not in data:
            _fail("is not the documented envelope: data.docdata is missing.")
        path = f"{K_DATA}.{K_DOCDATA}"
        documents = [*_documents(_object(data[K_DOCDATA], path), path, rejected=False)]
        rejected = data.get(K_DOCREJDATA)
        if rejected is not None:
            path = f"{K_DATA}.{K_DOCREJDATA}"
            documents.extend(_documents(_object(rejected, path), path, rejected=True))
    except _MalformedError as err:
        raise _error(name, err) from None
    return Gstr2b(recipient_gstin=recipient, period=period, documents=tuple(documents))
