"""What a case specification is, and the facts every answer is computed from."""

from __future__ import annotations

import datetime as dt
from collections.abc import Callable
from dataclasses import dataclass
from decimal import Decimal
from functools import cache

from evals import derive as d
from munim.books import Books

# The form of the answer, appended to every question as "Answer with <form>."
AMOUNT = "the amount in rupees to two decimals"
COUNT = "a whole number"
DATE = "the date as YYYY-MM-DD"
DOC = "the document number exactly as written"
NAME = "the ledger name exactly as in the books"
NAMES = "the ledger names separated by semicolons"
DOCS = "the document numbers separated by semicolons"
RATES = "the GST rates in percent separated by semicolons"
HSN = "the HSN code"
YESNO = "yes or no"
VOUCHERS = "the voucher numbers separated by semicolons"
FORMS = (AMOUNT, COUNT, DATE, DOC, NAME, NAMES, DOCS, RATES, HSN, YESNO, VOUCHERS)


@dataclass(frozen=True)
class Facts:
    books: Books
    seeds: d.Seeds
    filed: dict[str, d.Return2B]
    booked: dict[str, d.Booked]
    limit: Decimal


@cache
def facts() -> Facts:
    books = d.acme()
    return Facts(
        books=books,
        seeds=d.seeds(),
        filed={doc.number: doc for doc in d.gstr2b_documents()},
        booked=d.booked_october(books),
        limit=d.tolerance(),
    )


Answer = Callable[[Facts], object]
Question = str | Callable[[Facts], str]


@dataclass(frozen=True)
class Spec:
    id: str
    family: str
    difficulty: str
    kind: str
    answer_format: str
    question: Question
    answer: Answer
    engine: bool = False


def october(day: dt.date) -> bool:
    return d.in_month(day, 2025, 10)


def check(condition: bool, what: str) -> None:
    if not condition:
        raise d.FixtureMismatchError(what)


def net_debit(f: Facts, name: str, keep: d.DateFilter) -> Decimal:
    return d.debits(f.books, name, keep) - d.credits(f.books, name, keep)


def vouchers_debiting(f: Facts, name: str, keep: d.DateFilter) -> int:
    return len({v.guid for v, _, debit in d.lines(f.books, name) if debit and keep(v.date)})


def both(f: Facts) -> list[str]:
    """Document numbers in the books and in GSTR-2B, in GSTR-2B order."""
    return [n for n in f.filed if n in f.booked]


def differing(f: Facts) -> str:
    found = d.one((n for n in both(f) if d.differs(f.booked[n], f.filed[n], f.limit)), "differing document")
    return str(found)


def only_filed(f: Facts) -> str:
    return str(d.one((n for n in f.filed if n not in f.booked), "document only in GSTR-2B"))


def only_booked(f: Facts) -> str:
    return str(d.one((n for n in f.booked if n not in f.filed), "document only in the books"))


def mixed_hsn(f: Facts) -> str:
    rates = d.hsn_rates(f.books)
    return str(d.one((h for h, r in rates.items() if len(r) > 1), "HSN with two rates"))
