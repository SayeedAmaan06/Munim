"""Turn the engine's items into Munim findings, with evidence from the snapshot's books.

Munim adds no tax wording of its own: an explanation is the engine's note (or its reason), and in
detailed format the engine's figures under the engine's own field names.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

from munim.books import Books, Voucher, valid_pan
from munim.models import Evidence, Finding, Model, Money
from munim.tools._audit_engine import EngineItem
from munim.util import money, total

EVIDENCE_CONCISE = 3  # ruling R20
EVIDENCE_DETAILED = 20


class EngineOutputError(RuntimeError):
    """The engine cited no voucher, or one that is not in the books. A bug, never a finding."""


class AuditFinding(Finding):
    """A finding with its first evidence vouchers, and how many the engine cites in all."""

    evidence_total: int


class KindTotal(Model):
    """Count and exact total of every row of one kind, across all pages."""

    kind: str
    count: int
    amount: Money


@dataclass(frozen=True)
class BooksIndex:
    vouchers: dict[str, Voucher]
    pans: dict[str, str | None]

    @classmethod
    def of(cls, books: Books) -> BooksIndex:
        vouchers: dict[str, Voucher] = {}
        for v in books.vouchers:
            vouchers.setdefault(v.guid, v)  # the first of a repeated GUID, as the engine keeps it
        return cls(vouchers, {lg.name: valid_pan(lg.pan) for lg in books.ledgers})


def _ledger(v: Voucher, item: EngineItem, index: BooksIndex) -> str:
    """The party's own line, else a line of a ledger with the party's PAN, else the first debit line."""
    names = [e.ledger for e in v.entries]
    if not names:
        raise EngineOutputError("the engine cited a voucher with no ledger lines")
    if item.party_name in names:
        return item.party_name
    same_pan = [n for n in names if index.pans.get(n) is not None and index.pans.get(n) == item.party_key]
    debits = [e.ledger for e in v.entries if e.is_debit]
    return (same_pan or debits or names)[0]


def evidence_for(item: EngineItem, index: BooksIndex, cap: int) -> tuple[Evidence, ...]:
    """The first ``cap`` vouchers the engine cites. Every cited voucher must be in the books."""
    if not item.evidence:
        raise EngineOutputError("the engine cited no voucher for a finding")
    if any(guid not in index.vouchers for guid in item.evidence):
        raise EngineOutputError("the engine cited a voucher that is not in the books")
    out = []
    for guid in item.evidence[:cap]:
        v = index.vouchers[guid]
        out.append(
            Evidence(
                voucher_guid=v.guid, voucher_number=v.number, date=v.date, ledger=_ledger(v, item, index)
            )
        )
    return tuple(out)


def explanation(item: EngineItem, detailed: bool) -> str:
    """The engine's note; in detail, followed by the engine's figures under its field names."""
    if not detailed:
        return item.note
    return item.note + "; " + ", ".join(f"{name} {value}" for name, value in item.figures)


def to_finding(item: EngineItem, index: BooksIndex, detailed: bool) -> AuditFinding:
    return AuditFinding(
        kind=item.kind.lower(),
        party=item.party_name,
        amount=money(item.amount),
        rule_id=item.rule_id,
        financial_year=item.fy,
        evidence=evidence_for(item, index, EVIDENCE_DETAILED if detailed else EVIDENCE_CONCISE),
        evidence_total=len(item.evidence),
        explanation=explanation(item, detailed),
        unverified_rule=item.unverified_rule,
    )


def kind_totals(items: Sequence[EngineItem]) -> tuple[KindTotal, ...]:
    kinds = sorted({i.kind.lower() for i in items})
    return tuple(
        KindTotal(
            kind=k,
            count=sum(1 for i in items if i.kind.lower() == k),
            amount=money(total(i.amount for i in items if i.kind.lower() == k)),
        )
        for k in kinds
    )
