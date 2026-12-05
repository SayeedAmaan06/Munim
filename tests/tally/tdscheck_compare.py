"""Runs the private tdscheck engine on ACME with and without the GST purchases. Needs tdscheck.

Only the tests marked ``tdscheck`` import this module, after ``pytest.importorskip("tdscheck")``.
"""

from __future__ import annotations

import re
from datetime import date
from pathlib import Path

from tdscheck.classify.keywords import KeywordClassifier
from tdscheck.classify.store import LabelStore
from tdscheck.engine.disallow import Disallowance
from tdscheck.engine.match import Finding
from tdscheck.pipeline import run_check
from tdscheck.tally.source import TallyFileSource

from tests.support import ACME_COMPANY, ACME_FY

_GST_VOUCHER = re.compile(rb"<VOUCHER [^>]*>(?:(?!</VOUCHER>).)*<REFERENCE>.*?</VOUCHER>\r?\n", re.DOTALL)
_GST_LINE = (b"<LEDGSTREGDETAILS.LIST>", b"<GSTDUTYHEAD>", b"Purchase Accounts")

Result = tuple[tuple[Finding, ...], tuple[Disallowance, ...]]


def _drop_lines(raw: bytes) -> bytes:
    return b"".join(line for line in raw.splitlines(keepends=True) if not any(t in line for t in _GST_LINE))


def without_gst(acme: Path, out: Path) -> Path:
    """A copy of the ACME folder with the GST vouchers, ledgers and group taken out."""
    out.mkdir(parents=True, exist_ok=True)
    (out / "vouchers.xml").write_bytes(_GST_VOUCHER.sub(b"", (acme / "vouchers.xml").read_bytes()))
    for name in ("ledgers.xml", "groups.xml"):
        (out / name).write_bytes(_drop_lines((acme / name).read_bytes()))
    return out


def check(folder: Path, work: Path, as_of: date) -> Result:
    """Findings and disallowances as tdscheck's own tests/acme.py runs them."""
    work.mkdir(parents=True, exist_ok=True)
    source = TallyFileSource(folder / "groups.xml", folder / "ledgers.xml", folder / "vouchers.xml")
    result = run_check(
        source,
        ACME_COMPANY,
        ACME_FY,
        LabelStore(work / "labels.db"),
        KeywordClassifier(),
        None,
        work / "run",
        as_of,
    )
    return result.findings, result.disallowances


def compare_findings(acme: Path, work: Path, as_of: date) -> tuple[Result, Result]:
    """(without GST, with GST) results at ``as_of``."""
    old = without_gst(acme, work / "old")
    return check(old, work / "old_run", as_of), check(acme, work / "new_run", as_of)
