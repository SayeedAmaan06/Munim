"""A large Tally voucher export built from the recorded and ACME fixtures, for scale tests."""

from __future__ import annotations

import hashlib
import re

from munim.books import Voucher
from tests.support import ACME, FIXTURES

_VOUCHER = re.compile(rb"<VOUCHER .*?</VOUCHER>", re.DOTALL)
_GUID = re.compile(rb"<GUID>([^<]*)</GUID>")
_ENVELOPE = (
    b"<ENVELOPE><HEADER><VERSION>1</VERSION><STATUS>1</STATUS></HEADER><BODY><DESC></DESC>"
    b"<DATA><COLLECTION>\n%s</COLLECTION></DATA></BODY></ENVELOPE>\n"
)


def template_vouchers() -> list[bytes]:
    """Every VOUCHER element of the ACME export and the hand-built GST export, as bytes."""
    sources = (ACME / "vouchers.xml", FIXTURES / "tally" / "vouchers_gst.xml")
    return [m.group(0) for path in sources for m in _VOUCHER.finditer(path.read_bytes())]


def large_export(count: int) -> bytes:
    """An export of ``count`` vouchers: the templates repeated, each copy with its own GUID."""
    templates = template_vouchers()
    parts = []
    for n in range(count):
        body = templates[n % len(templates)]
        parts.append(_GUID.sub(lambda m, n=n: b"<GUID>" + m.group(1) + b"-%d</GUID>" % n, body, count=1))
    return _ENVELOPE % b"\n".join(parts)


def digest(vouchers: tuple[Voucher, ...]) -> str:
    """A stable fingerprint of parsed vouchers: SHA-256 of their repr."""
    return hashlib.sha256(repr(vouchers).encode("utf-8")).hexdigest()
