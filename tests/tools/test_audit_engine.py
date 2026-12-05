"""Audit tools on the real tdscheck engine. Skipped where tdscheck is not installed (as on CI).

The comparisons run tdscheck's own ``run_check`` on the ACME exports, as tdscheck's tests do, and
check Munim's rows against the engine's objects field by field.
"""

from __future__ import annotations

import dataclasses
import datetime as dt
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest

pytest.importorskip("tdscheck")

from tdscheck import domain
from tdscheck.classify.keywords import KeywordClassifier
from tdscheck.classify.store import LabelStore
from tdscheck.pipeline import RunResult, run_check
from tdscheck.rules.schema import rules_for
from tdscheck.tally.source import TallyFileSource

from munim.books import Books, Entry, Group, Ledger, Voucher
from munim.protocols import Tool
from munim.tools import audit
from munim.tools._audit_map import AuditFinding
from tests.support import ACME, ACME_COMPANY, ACME_FY, acme_books, context_for
from tests.tools.test_audit_fakes import DOMAIN

pytestmark = pytest.mark.tdscheck

AS_OF_DATES = (dt.date(2026, 9, 30), dt.date(2026, 12, 31))  # the two dates the ACME header describes

# Which of the engine's own figures is the amount of a row of each kind: the TDS missing for the
# kinds that report a shortfall, the TDS the books hold for the others.
SHORTFALL_KINDS = {"NO_DEDUCTION", "SHORT_DEDUCTION", "WRONG_RATE", "NOT_DEPOSITED"}


def _tool(name: str) -> Tool[Any, Any]:
    return next(t for t in audit.TOOLS if t.doc.name == name)


def _engine(tmp_path: Path, as_of: dt.date) -> RunResult:
    """The engine run exactly as tdscheck's own tests/acme.py runs it, on Munim's ACME exports."""
    source = TallyFileSource(ACME / "groups.xml", ACME / "ledgers.xml", ACME / "vouchers.xml")
    return run_check(
        source,
        ACME_COMPANY,
        ACME_FY,
        LabelStore(tmp_path / "labels.db"),
        KeywordClassifier(),
        None,
        tmp_path / "run",
        as_of,
    )


async def _all(name: str, books: Books, tmp_path: Path, **args: Any) -> tuple[list[AuditFinding], Any]:
    """Every row of every page (detailed, so all of ACME's evidence shows), and the last result."""
    tool = _tool(name)
    ctx = context_for(books, tmp_path, financial_year=args.pop("fy", ACME_FY))
    rows: list[AuditFinding] = []
    cursor = None
    while True:
        result = await tool.run(
            ctx, tool.args_model(handle="h", limit=2, cursor=cursor, format="detailed", **args)
        )
        rows.extend(result.findings)
        cursor = result.page.next_cursor
        if cursor is None:
            return rows, result


def _money(x: Decimal) -> str:
    return f"{x.quantize(Decimal('0.01')):.2f}"


def test_engine_is_installed_and_tools_are_present() -> None:
    assert [t.doc.name for t in audit.TOOLS] == ["tds_exceptions", "tds_disallowance"]


def test_fake_book_types_match_the_engine_types() -> None:
    for name in ("Group", "Ledger", "Entry", "Voucher", "Books"):
        real = [f.name for f in dataclasses.fields(getattr(domain, name))]
        fake = [f.name for f in dataclasses.fields(getattr(DOMAIN, name))]
        assert real == fake, name


@pytest.mark.parametrize("as_of", AS_OF_DATES)
async def test_exceptions_equal_the_engine_output(as_of: dt.date, tmp_path: Path) -> None:
    engine = _engine(tmp_path / "engine", as_of)
    rows, last = await _all("tds_exceptions", acme_books(), tmp_path, as_of=as_of)
    assert engine.findings and len(rows) == len(engine.findings)
    for mine, f in zip(rows, engine.findings, strict=True):
        assert (mine.party, mine.kind.upper(), mine.rule_id, mine.financial_year) == (
            f.party_name,
            f.kind.value,
            f.rule_id,
            f.fy,
        )
        figure = f.shortfall if f.kind.value in SHORTFALL_KINDS else f.actual
        assert mine.amount.amount == _money(figure)
        assert [e.voucher_guid for e in mine.evidence] == list(f.evidence)
        assert mine.evidence_total == len(f.evidence)
        assert mine.explanation.startswith(f.note)
        for value in (f.base, f.expected, f.actual, f.shortfall, f.interest):
            assert _money(value) in mine.explanation
    assert (last.as_of, last.awaiting_review) == (as_of, engine.awaiting_review)
    assert last.warnings == engine.warnings and last.unverified_rules == engine.unverified_rules


@pytest.mark.parametrize("as_of", AS_OF_DATES)
async def test_disallowances_equal_the_engine_output(as_of: dt.date, tmp_path: Path) -> None:
    engine = _engine(tmp_path / "engine", as_of)
    rows, last = await _all("tds_disallowance", acme_books(), tmp_path, as_of=as_of)
    assert engine.disallowances and len(rows) == len(engine.disallowances)
    for mine, d in zip(rows, engine.disallowances, strict=True):
        assert (mine.party, mine.rule_id, mine.financial_year) == (d.party_name, d.ref, d.fy)
        assert mine.explanation.startswith(d.reason)
        assert mine.amount.amount == _money(d.amount)
        assert [e.voucher_guid for e in mine.evidence] == list(d.evidence)
    expected_total = sum((d.amount for d in engine.disallowances), Decimal(0))
    assert last.total_disallowed.amount == _money(expected_total)


async def test_om_builders_is_disallowed_only_after_the_return_due_date(tmp_path: Path) -> None:
    early, _ = await _all("tds_disallowance", acme_books(), tmp_path, as_of=AS_OF_DATES[0])
    late, _ = await _all("tds_disallowance", acme_books(), tmp_path, as_of=AS_OF_DATES[1])
    assert "Om Builders" not in {f.party for f in early}
    assert "Om Builders" in {f.party for f in late}


@pytest.mark.parametrize("name", ["tds_exceptions", "tds_disallowance"])
@pytest.mark.parametrize("as_of", AS_OF_DATES)
async def test_every_finding_has_evidence_that_exists_in_the_books(
    name: str, as_of: dt.date, tmp_path: Path
) -> None:
    books = acme_books()
    vouchers = {v.guid: v for v in books.vouchers}
    rows, _ = await _all(name, books, tmp_path, as_of=as_of)
    assert rows
    for f in rows:
        assert f.evidence
        for e in f.evidence:
            v = vouchers[e.voucher_guid]
            assert (e.voucher_number, e.date) == (v.number, v.date)
            assert e.ledger in {x.ledger for x in v.entries}


async def test_vendor_spellings_combine_by_pan_as_the_engine_reports(tmp_path: Path) -> None:
    engine = _engine(tmp_path / "engine", AS_OF_DATES[0])
    (ganesh,) = [f for f in engine.findings if f.party_key == "AAACG1234F"]
    rows, _ = await _all("tds_exceptions", acme_books(), tmp_path, as_of=AS_OF_DATES[0])
    (mine,) = [f for f in rows if f.party == ganesh.party_name]
    assert (mine.kind.upper(), mine.amount.amount) == (ganesh.kind.value, _money(ganesh.shortfall))
    assert [e.voucher_guid for e in mine.evidence] == list(ganesh.evidence)
    assert len(mine.evidence) == 4  # four bills, one limit, one PAN
    assert {e.ledger for e in mine.evidence} == {"Shree Ganesh Ent.", "Shri Ganesh Enterprises"}


async def test_unverified_rule_rows_are_flagged_from_the_engine_list(tmp_path: Path) -> None:
    rows, last = await _all("tds_exceptions", acme_books(), tmp_path, as_of=AS_OF_DATES[0])
    rule_set = rules_for(dt.date(2025, 4, 1))
    assert all(r.verified_on is None for r in rule_set.rules)  # the shipped tables, today
    assert set(last.unverified_rules) == set(rule_set.unverified)
    assert all(f.unverified_rule for f in rows if f.rule_id is not None)


def _one_bill(day: dt.date) -> Books:
    """A single 40,000 contractor bill with no TDS, dated ``day``."""
    return Books(
        company="Date Test",
        groups=(Group("Local Vendors", "Sundry Creditors"),),
        ledgers=(
            Ledger("Build Co", "Local Vendors", "AAACB1234C", None),
            Ledger("Labour Charges", "Direct Expenses", None, None),
        ),
        vouchers=(
            Voucher(
                "d1",
                day,
                "Purchase",
                "P-1",
                "Labour Charges bill",
                (
                    Entry("Labour Charges", Decimal("40000.00"), True),
                    Entry("Build Co", Decimal("40000.00"), False),
                ),
            ),
        ),
    )


async def test_rule_set_follows_voucher_date_not_today(tmp_path: Path) -> None:
    # The run date (1 Dec 2026) and as_of fall in FY 2026-27 in both runs; only the voucher date differs.
    as_of = dt.date(2027, 1, 31)
    old, _ = await _all(
        "tds_exceptions", _one_bill(dt.date(2025, 5, 10)), tmp_path, as_of=as_of, fy="2025-26"
    )
    new, _ = await _all(
        "tds_exceptions", _one_bill(dt.date(2026, 5, 10)), tmp_path, as_of=as_of, fy="2026-27"
    )
    old_rules, new_rules = rules_for(dt.date(2025, 5, 10)), rules_for(dt.date(2026, 5, 10))
    assert (old_rules.fy, new_rules.fy) == ("2025-26", "2026-27")
    assert old_rules.act != new_rules.act
    assert [f.rule_id for f in old] == [old_rules.rule_for(old_rules.rules[0].payment_type).id]
    assert new[0].rule_id in new_rules.rule_for(new_rules.rules[0].payment_type).ids_by_deductee.values()
    assert old[0].rule_id != new[0].rule_id
    # ACME's 2025-26 rows keep their year's reference even when checked in the next year.
    dis, _ = await _all("tds_disallowance", acme_books(), tmp_path, as_of=AS_OF_DATES[1])
    assert {f.rule_id for f in dis} == {rules_for(dt.date(2025, 4, 1)).disallowance_ref}


async def test_default_as_of_comes_from_the_snapshot(tmp_path: Path) -> None:
    books = acme_books()
    _, last = await _all("tds_exceptions", books, tmp_path)
    assert last.as_of == max(*(v.date for v in books.vouchers), dt.date(2026, 3, 31))
