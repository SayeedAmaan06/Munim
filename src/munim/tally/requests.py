"""XML export request builders. Every request is a read-only ``Export``."""

from __future__ import annotations

import re
from collections.abc import Sequence
from datetime import date, timedelta
from xml.sax.saxutils import escape as _escape

GROUP_FETCH = ("NAME", "PARENT")
# Every name here is in docs/formats/tally.md's tag table, which gives its source.
LEDGER_FETCH = (
    "NAME",
    "PARENT",
    "INCOMETAXNUMBER",
    "PARTYGSTIN",
    "LEDGSTREGDETAILS.LIST",
    "GSTDUTYHEAD",
)
VOUCHER_FETCH = (
    "DATE",
    "GUID",
    "VOUCHERTYPENAME",
    "VOUCHERNUMBER",
    "NARRATION",
    "ISCANCELLED",
    "ISOPTIONAL",
    "REFERENCE",
    "REFERENCEDATE",
    "PARTYLEDGERNAME",
    "PARTYGSTIN",
    "PLACEOFSUPPLY",
    "ALLLEDGERENTRIES.LIST",
    "LEDGERENTRIES.LIST",
    "ALLINVENTORYENTRIES.LIST",
    "INVENTORYENTRIES.LIST",
)


# Characters XML 1.0 does not allow; a company name carrying one would make a malformed request.
_ILLEGAL = re.compile("[\x00-\x08\x0b\x0c\x0e-\x1f\ufffe\uffff]")


def escape(text: str, entities: dict[str, str] | None = None) -> str:
    """XML-escape ``text`` after dropping characters illegal in XML 1.0."""
    return _escape(_ILLEGAL.sub("", text), entities or {})


def _ymd(d: date) -> str:
    return d.strftime("%Y%m%d")


def collection_request(
    company: str,
    name: str,
    tally_type: str,
    fetch: Sequence[str],
    start: date | None = None,
    end: date | None = None,
) -> bytes:
    """Build a TDL collection export request. All values are XML-escaped."""
    dates = ""
    if start is not None:
        dates += f'<SVFROMDATE TYPE="Date">{_ymd(start)}</SVFROMDATE>'
    if end is not None:
        dates += f'<SVTODATE TYPE="Date">{_ymd(end)}</SVTODATE>'
    n = escape(name, {'"': "&quot;"})
    xml = (
        "<ENVELOPE><HEADER><VERSION>1</VERSION><TALLYREQUEST>Export</TALLYREQUEST>"
        f"<TYPE>Collection</TYPE><ID>{escape(name)}</ID></HEADER>"
        "<BODY><DESC><STATICVARIABLES><SVEXPORTFORMAT>$$SysName:XML</SVEXPORTFORMAT>"
        f"<SVCURRENTCOMPANY>{escape(company)}</SVCURRENTCOMPANY>{dates}</STATICVARIABLES>"
        f'<TDL><TDLMESSAGE><COLLECTION NAME="{n}" ISMODIFY="No"><TYPE>{escape(tally_type)}</TYPE>'
        f"<FETCH>{escape(','.join(fetch))}</FETCH></COLLECTION></TDLMESSAGE></TDL></DESC></BODY></ENVELOPE>"
    )
    return xml.encode("utf-8")


def month_ranges(start: date, end: date) -> list[tuple[date, date]]:
    """Split [start, end] into calendar-month pieces."""
    out: list[tuple[date, date]] = []
    cur = start
    while cur <= end:
        nxt = date(cur.year + (1 if cur.month == 12 else 0), cur.month % 12 + 1, 1)
        out.append((cur, min(end, nxt - timedelta(days=1))))
        cur = nxt
    return out
