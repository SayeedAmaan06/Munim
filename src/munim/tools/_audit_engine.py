"""The bridge to the private tdscheck engine, written without importing it.

Munim is public and tdscheck is private, so this module never imports tdscheck: it receives the
engine's functions and types as an ``Engine`` value (built in ``_audit_tdscheck``) and reads the
engine's results by attribute. That keeps the mapping testable with small fakes.

What touches the disk (ruling R23, the one exception to "a tool never touches the disk"):
tdscheck's ``run_check`` needs a label store (an SQLite file, ``labels.db``) and a run folder,
where it writes ``run/snapshot.json`` (a copy of the books it loaded). Both live in one folder made
by ``tempfile.mkdtemp`` with the prefix ``munim-tds-``, one folder a call. ``run_engine`` removes
it before it returns, on success and on error, retrying briefly when Windows still holds a file;
if it cannot, it logs the folder's path and raises a ``MunimError``. Nothing else is written, and
no network call is made: the classifier is tdscheck's keyword classifier, and no LLM is passed.
"""

from __future__ import annotations

import dataclasses
import datetime as dt
import gc
import logging
import shutil
import tempfile
import threading
import time
from collections import OrderedDict
from collections.abc import Callable
from dataclasses import dataclass
from decimal import Decimal
from pathlib import Path
from typing import Any

from munim.books import ZERO, Books, fy_bounds, q2, valid_pan
from munim.errors import INTERNAL_ERROR, NOT_FOUND, MunimError

log = logging.getLogger("munim.tools._audit_engine")

TEMP_PREFIX = "munim-tds-"
CLEANUP_TRIES = 5
CLEANUP_PAUSE_SECONDS = 0.2  # times the attempt number: 0.2, 0.4, 0.6, 0.8 seconds
CACHE_SIZE = 8
LEFTOVER_SECONDS = 3600  # a folder of ours older than this was left by a killed process

# Where tdscheck reads its rule set's settings row ("settings-<fy>" in its unverified list), traced
# in tdscheck's engine: due dates and interest (engine/timing.py), the no-PAN rate
# (RuleSet.pan_missing_rate, used for PAN_MISSING and for every liability of a payee without a
# valid PAN), the set of known rates behind WRONG_RATE (RuleSet.known_rates), the interest-exempt
# payees (engine/expected.py, interest_payee), the rent period words (expected.py, _periods), and
# the disallowance reference, share and return due date (engine/disallow.py).
SETTINGS_KINDS: frozenset[str] = frozenset(
    {"PAN_MISSING", "WRONG_RATE", "LATE_DEDUCTION", "LATE_DEPOSIT", "NOT_DEPOSITED"}
)
SETTINGS_PAYMENT_TYPES: frozenset[str] = frozenset({"INTEREST", "RENT_LAND_BUILDING", "RENT_PLANT_MACHINERY"})


@dataclass(frozen=True)
class Engine:
    """What Munim uses from tdscheck. Its types are the engine's, unknown where it is absent."""

    run_check: Callable[..., Any]
    label_store: Callable[[Path], Any]
    keyword_classifier: Callable[[], Any]
    rules_for: Callable[[dt.date], Any]
    domain: Any  # has the classes Group, Ledger, Entry, Voucher, Books
    rules_not_found: type[Exception]


@dataclass(frozen=True)
class EngineItem:
    """One engine finding or disallowance, in Munim's terms. Every value is the engine's."""

    kind: str
    party_key: str
    party_name: str
    rule_id: str | None
    fy: str
    amount: Decimal
    evidence: tuple[str, ...]
    note: str
    figures: tuple[tuple[str, str], ...]  # (engine field name, value)
    unverified_rule: bool


@dataclass(frozen=True)
class EngineRun:
    as_of: dt.date
    findings: tuple[EngineItem, ...]
    disallowances: tuple[EngineItem, ...]
    awaiting_review: int
    warnings: tuple[str, ...]
    unverified_rules: tuple[str, ...]


def to_engine_books(books: Books, domain: Any) -> Any:
    """tdscheck's books from Munim's: the same leading fields by name, the Munim-only ones dropped."""
    d = domain
    return d.Books(
        company=books.company,
        groups=tuple(d.Group(name=g.name, parent=g.parent) for g in books.groups),
        ledgers=tuple(
            d.Ledger(name=lg.name, parent=lg.parent, pan=lg.pan, gstin=lg.gstin) for lg in books.ledgers
        ),
        vouchers=tuple(
            d.Voucher(
                guid=v.guid,
                date=v.date,
                vtype=v.vtype,
                number=v.number,
                narration=v.narration,
                entries=tuple(
                    d.Entry(ledger=e.ledger, amount=e.amount, is_debit=e.is_debit) for e in v.entries
                ),
            )
            for v in books.vouchers
        ),
    )


class MemorySource:
    """tdscheck's ``BooksSource`` over books already in memory. Reads nothing from anywhere."""

    def __init__(self, books: Any) -> None:
        self._books = books

    def load(self, company: str, start: dt.date, end: dt.date) -> Any:
        """Vouchers in [start, end], first of each GUID kept, sorted by date, as tdscheck's file
        source returns them."""
        seen: set[str] = set()
        kept = []
        for v in self._books.vouchers:
            key = v.guid or f"{v.date}|{v.vtype}|{v.number}"
            if start <= v.date <= end and key not in seen:
                seen.add(key)
                kept.append(v)
        return dataclasses.replace(self._books, vouchers=tuple(sorted(kept, key=lambda v: v.date)))


def remove_folder(folder: Path) -> None:
    """Remove the engine's folder. Retries while Windows holds a file; raises if it cannot."""
    for attempt in range(1, CLEANUP_TRIES + 1):
        try:
            shutil.rmtree(folder)
        except FileNotFoundError:
            return
        except OSError:
            gc.collect()  # drop any engine object that still holds a file
            if attempt < CLEANUP_TRIES:
                time.sleep(CLEANUP_PAUSE_SECONDS * attempt)
            continue
        return
    log.error("could not remove the TDS engine's temporary folder %s", folder)
    raise MunimError(
        INTERNAL_ERROR,
        "A temporary copy of the books made by the TDS engine could not be removed; "
        "the server log names its folder.",
        "Delete the folder the server log names: it holds a copy of the books.",
    )


def _check(engine: Engine, books: Books, fy: str, as_of: dt.date, folder: Path) -> EngineRun:
    source = MemorySource(to_engine_books(books, engine.domain))
    store = engine.label_store(folder / "labels.db")
    try:
        result = engine.run_check(
            source, books.company, fy, store, engine.keyword_classifier(), None, folder / "run", as_of
        )
    except engine.rules_not_found:
        log.info("no TDS rules for financial year %s", fy)
        raise MunimError(
            NOT_FOUND,
            f"The TDS engine has no rules for financial year {fy}.",
            "Open books for a financial year the TDS engine has rules for.",
        ) from None
    finally:
        del store  # the label store closes each connection itself; nothing else may hold the file
    return EngineRun(
        as_of=as_of,
        findings=tuple(item_from_finding(f, engine.rules_for) for f in result.findings),
        disallowances=tuple(item_from_disallowance(d, engine.rules_for) for d in result.disallowances),
        awaiting_review=int(result.awaiting_review),
        warnings=tuple(str(w) for w in result.warnings),
        unverified_rules=tuple(str(r) for r in result.unverified_rules),
    )


def sweep_leftovers() -> None:
    """Remove this module's folders older than LEFTOVER_SECONDS: a run takes seconds, so such a
    folder is left by a killed process, and it holds a copy of client books. A folder that cannot
    be removed is logged and left; it never fails the call."""
    cutoff = time.time() - LEFTOVER_SECONDS
    for folder in Path(tempfile.gettempdir()).glob(f"{TEMP_PREFIX}*"):
        try:
            if not folder.is_dir() or folder.stat().st_mtime >= cutoff:
                continue
            shutil.rmtree(folder)
        except OSError:
            log.warning("could not remove a leftover TDS engine folder %s", folder)
            continue
        log.info("removed a leftover TDS engine folder %s", folder)


def run_engine(engine: Engine, books: Books, fy: str, as_of: dt.date) -> EngineRun:
    """Run tdscheck's whole check on ``books`` for ``fy`` as at ``as_of``, in its own folder."""
    sweep_leftovers()
    folder = Path(tempfile.mkdtemp(prefix=TEMP_PREFIX))
    try:
        run = _check(engine, books, fy, as_of, folder)
    except BaseException as first:
        # The engine's own error is the one raised; a cleanup failure is attached to it, never
        # put in its place. remove_folder has already logged the folder's path.
        try:
            remove_folder(folder)
        except MunimError:
            first.add_note("The TDS engine's temporary folder could not be removed; see the server log.")
        raise
    remove_folder(folder)  # the engine succeeded: a cleanup failure is the error
    return run


class RunCache:
    """The last few engine runs, keyed by (content hash, financial year, as_of). Thread-safe.

    A run is a pure function of its key, so a page call reuses it instead of rerunning the engine.
    """

    def __init__(self, size: int = CACHE_SIZE) -> None:
        self._size = size
        self._runs: OrderedDict[tuple[str, str, dt.date], EngineRun] = OrderedDict()
        self._lock = threading.Lock()

    def get_or_run(self, key: tuple[str, str, dt.date], run: Callable[[], EngineRun]) -> EngineRun:
        with self._lock:
            if key in self._runs:
                self._runs.move_to_end(key)
                return self._runs[key]
        result = run()
        with self._lock:
            self._runs[key] = result
            self._runs.move_to_end(key)
            while len(self._runs) > self._size:
                self._runs.popitem(last=False)
        return result


def _row_id(rule_set: Any, rule_id: str) -> str:
    """The id of the rule row that names ``rule_id``, directly or as a deductee code."""
    for row in rule_set.rules:
        if row.id == rule_id or rule_id in row.ids_by_deductee.values():
            return str(row.id)
    return rule_id


def _unverified(rule_set: Any, rows: tuple[str, ...]) -> bool:
    """True when a row is on the engine's unverified list, or is not a row of the set at all."""
    known = {str(r.id) for r in rule_set.rules} | {f"settings-{rule_set.fy}"}
    return any(r in rule_set.unverified or r not in known for r in rows)


def _rests_on(rule_set: Any, f: Any, kind: str) -> tuple[str, ...]:
    """The rule-set rows a finding's figures were read from (see SETTINGS_KINDS)."""
    rows: tuple[str, ...] = () if f.rule_id is None else (_row_id(rule_set, str(f.rule_id)),)
    payment_type = None if f.payment_type is None else str(f.payment_type.value)
    no_pan = f.rule_id is not None and valid_pan(str(f.party_key)) is None
    if kind in SETTINGS_KINDS or payment_type in SETTINGS_PAYMENT_TYPES or no_pan:
        rows = (*rows, f"settings-{rule_set.fy}")
    return rows


def _money(x: Decimal) -> str:
    return f"{q2(x):.2f}"


def item_from_finding(f: Any, rules_for: Callable[[dt.date], Any]) -> EngineItem:
    rule_set = rules_for(fy_bounds(f.fy)[0])  # the finding's own year, never as_of or today
    kind = str(f.kind.value)
    return EngineItem(
        kind=kind,
        party_key=str(f.party_key),
        party_name=str(f.party_name),
        rule_id=None if f.rule_id is None else str(f.rule_id),
        fy=str(f.fy),
        amount=f.shortfall if f.shortfall > ZERO else f.actual,
        evidence=tuple(f.evidence),
        note=str(f.note),
        figures=tuple(
            (name, _money(getattr(f, name)))
            for name in ("base", "expected", "actual", "shortfall", "interest")
        ),
        unverified_rule=_unverified(rule_set, _rests_on(rule_set, f, kind)),
    )


def item_from_disallowance(d: Any, rules_for: Callable[[dt.date], Any]) -> EngineItem:
    rule_set = rules_for(fy_bounds(d.fy)[0])
    rows = (
        *(str(r.id) for r in rule_set.rules if r.payment_type == d.payment_type),
        f"settings-{rule_set.fy}",
    )
    return EngineItem(
        kind=str(d.reason).replace(" ", "_"),
        party_key=str(d.party_key),
        party_name=str(d.party_name),
        rule_id=str(d.ref),
        fy=str(d.fy),
        amount=d.amount,
        evidence=tuple(d.evidence),
        note=str(d.reason),
        figures=(("base", _money(d.base)), ("pct", f"{d.pct:f}"), ("amount", _money(d.amount))),
        unverified_rule=_unverified(rule_set, rows),
    )
