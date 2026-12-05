"""The snapshot store: books read once, kept on disk under the state directory, found by handle.

These two functions, ``open_books`` and ``get``, are the whole surface other modules use.

A handle is ``bk<schema>-<financial year>-<first 40 hex of the content hash>``. It is derived only
from the books' content, the financial year and the schema version, so the same files always
give the same handle and any server process that shares the state directory can answer it.

The store keeps at most ``_store.MAX_SNAPSHOTS`` snapshots; writing one more removes the least
recently used, whose handle then gives ``unknown_handle``. ``get`` keeps a few verified snapshots
in memory, keyed by handle and the stored file's size, modification time and inode, so a
repeated call does not re-read and re-hash; a cold process still answers from the disk alone.
"""

from __future__ import annotations

import datetime as dt
import hashlib
import json
import logging
import re
import threading
from collections import OrderedDict
from dataclasses import replace
from pathlib import Path
from typing import Final

from pydantic import ValidationError

from munim.books import Books, Voucher, fy_bounds
from munim.constants import SCHEMA_VERSION
from munim.errors import BAD_INPUT, UNKNOWN_HANDLE, MunimError
from munim.models import Snapshot
from munim.protocols import Settings, Source
from munim.sources import _store
from munim.sources._codec import JSON, books_bytes, canonical_bytes, from_plain
from munim.sources._skipped import checked, no_skips

log = logging.getLogger("munim.sources.snapshot")

FORMAT: Final = "munim-snapshot"
HASH_CHARS: Final = 40
# Strict: ASCII only, no separator, no dot, nothing after the hash (\Z, not $).
HANDLE_RE: Final = re.compile(r"\Abk([1-9][0-9]{0,3})-([0-9]{4}-[0-9]{2})-([0-9a-f]{40})\Z", re.ASCII)
_MAX_HANDLE_LENGTH: Final = 64
# Verified snapshots kept in memory by ``get``.
MAX_CACHED: Final = 4
# ...and at most this many bytes of stored snapshot files among them. In memory a book takes
# about three times its file size, so this keeps the cache near 0.75 GiB at most.
MAX_CACHE_BYTES: Final = 256 * 1024 * 1024
_FIX = "Call books_open again and use the handle it returns."

_CacheKey = tuple[str, int, int, int]
_cache: OrderedDict[_CacheKey, tuple[Snapshot, Books]] = OrderedDict()
_cache_lock = threading.Lock()


def books_window(financial_year: str) -> tuple[dt.date, dt.date]:
    """The dates a snapshot keeps: 1 February before the year starts to 31 March a year after it ends.

    The start follows tdscheck's ``run_check``: last February's and March's TDS is paid by challans
    in this year, so those vouchers must be seen for this year's challans to be allocated right.
    The end is fixed by the year alone (never today's date), so the same files give the same
    snapshot; it covers the whole following year, in which late deposits for this year fall.
    Raises ``MunimError`` (bad_input) for a label that is not like "2025-26".
    """
    try:
        start, end = fy_bounds(financial_year)
    except ValueError:
        raise MunimError(
            BAD_INPUT,
            "The financial year is not a label like 2025-26.",
            "Pass the financial year as four digits, a hyphen and the next year's last two digits.",
        ) from None
    return dt.date(start.year, 2, 1), dt.date(end.year + 1, 3, 31)


def _within(
    vouchers: tuple[Voucher, ...], start: dt.date, end: dt.date
) -> tuple[tuple[Voucher, ...], dict[str, int]]:
    """Deduplicate, keep [start, end], sort by date (stable), and count what was dropped.

    Ported from tdscheck's ``_within``. A voucher with a GUID repeats an earlier one with the same
    GUID (first wins): an identical copy counts as ``vouchers_duplicate_guid``, a different one as
    ``vouchers_conflicting_guid``, which the user should look at. One without a GUID is dropped
    only when identical in every field to an earlier one (a duplicate), so two real vouchers that
    share a date, type and blank number are both kept.
    """
    kept: dict[str | Voucher, Voucher] = {}
    counts = {"vouchers_outside_window": 0, "vouchers_duplicate_guid": 0, "vouchers_conflicting_guid": 0}
    for v in vouchers:
        if not start <= v.date <= end:
            counts["vouchers_outside_window"] += 1
            continue
        key: str | Voucher = v.guid or v
        first = kept.get(key)
        if first is None:
            kept[key] = v
        elif first == v:
            counts["vouchers_duplicate_guid"] += 1
        else:
            counts["vouchers_conflicting_guid"] += 1
    return tuple(sorted(kept.values(), key=lambda v: v.date)), counts


def _source_skips(source: Source) -> dict[str, int]:
    """The source's own skipped counts after ``load`` (see ``_skipped``), as Snapshot.counts keys."""
    reported = getattr(source, "skipped", None)
    skips = no_skips() if reported is None else checked(reported)
    return {f"vouchers_{reason}": count for reason, count in skips.items()}


def _handle(content_hash: str, financial_year: str) -> str:
    return f"bk{SCHEMA_VERSION}-{financial_year}-{content_hash[:HASH_CHARS]}"


def _counts(books: Books) -> dict[str, int]:
    return {
        "groups": len(books.groups),
        "ledgers": len(books.ledgers),
        "vouchers": len(books.vouchers),
        "documents": len(books.documents),
    }


def _record_bytes(stored_books: bytes, snapshot: Snapshot) -> bytes:
    """The canonical bytes of the stored record, with the books spliced in rather than re-dumped.

    "books" sorts first among the record's keys, so this equals ``canonical_bytes`` of the record.
    """
    rest: JSON = {
        "format": FORMAT,
        "schema_version": SCHEMA_VERSION,
        "snapshot": snapshot.model_dump(mode="json"),
    }
    return b'{"books":' + stored_books + b"," + canonical_bytes(rest)[1:]


def _path(settings: Settings, handle: str, *, create: bool) -> Path:
    return _store.directory(settings.state_dir, create=create) / f"{handle}{_store.SUFFIX}"


def open_books(source: Source, *, financial_year: str, settings: Settings) -> Snapshot:
    """Load the books once, store them under the state directory, and return their snapshot.

    The same content always gives the same handle.
    """
    start, end = books_window(financial_year)
    # Read the change counter first: anything Tally changes during the load is newer than it.
    sync_point = source.sync_point()
    loaded = source.load()
    dropped = _source_skips(source)
    vouchers, filtered = _within(loaded.vouchers, start, end)
    books = replace(loaded, vouchers=vouchers)
    stored_books = books_bytes(books)  # serialised once: hashed and stored as these exact bytes
    content_hash = hashlib.sha256(stored_books).hexdigest()
    snapshot = Snapshot(
        handle=_handle(content_hash, financial_year),
        company=books.company,
        financial_year=financial_year,
        source=source.kind,
        content_hash=content_hash,
        counts={**_counts(books), **dropped, **filtered},
        loaded_from=start,
        loaded_to=end,
        sync_point=sync_point,
    )
    _store.write(_path(settings, snapshot.handle, create=True), _record_bytes(stored_books, snapshot))
    log.info("stored a snapshot with %d vouchers", len(books.vouchers))
    return snapshot


def get(handle: str, settings: Settings) -> tuple[Snapshot, Books]:
    """The snapshot and books behind a handle.

    Raises ``MunimError`` with ``unknown_handle`` or ``stale_handle``; both name the fix.
    """
    # The shape is checked before anything touches the disk: a handle never reaches a path unchecked.
    match = HANDLE_RE.fullmatch(handle) if len(handle) <= _MAX_HANDLE_LENGTH else None
    if match is None:
        raise MunimError(UNKNOWN_HANDLE, "That is not a handle books_open returned.", _FIX)
    if int(match.group(1)) != SCHEMA_VERSION:
        raise _store.stale("The handle was made by another version of the snapshot format.")
    path = _path(settings, handle, create=False)
    stat = _store.stat_key(path)
    if stat is None:
        raise MunimError(UNKNOWN_HANDLE, "No snapshot is stored under that handle.", _FIX)
    key: _CacheKey = (str(path), *stat)
    with _cache_lock:
        hit = _cache.get(key)
        if hit is not None:
            _cache.move_to_end(key)
    if hit is None:
        raw = _store.read(path)
        if raw is None:
            raise MunimError(UNKNOWN_HANDLE, "No snapshot is stored under that handle.", _FIX)
        hit = _verified(handle, raw)
        _remember(key, hit)
    _store.touch(path)
    return hit


def _remember(key: _CacheKey, value: tuple[Snapshot, Books]) -> None:
    """Cache a verified snapshot, least recently used out first, within the count and byte budgets.

    The stored file's size (``key[1]``) stands in for the memory the books take; a single book
    larger than ``MAX_CACHE_BYTES`` is not cached at all.
    """
    if key[1] > MAX_CACHE_BYTES:
        return
    with _cache_lock:
        _cache[key] = value
        _cache.move_to_end(key)
        while len(_cache) > MAX_CACHED or sum(k[1] for k in _cache) > MAX_CACHE_BYTES:
            _cache.popitem(last=False)


def _verified(handle: str, raw: bytes) -> tuple[Snapshot, Books]:
    """The stored record, checked against its format, schema version, handle and content hash."""
    damaged = _store.stale("The stored snapshot is damaged.")
    try:
        record: JSON = json.loads(raw.decode("utf-8"))
    except ValueError:  # UnicodeDecodeError and JSONDecodeError are both ValueErrors
        raise damaged from None
    if not isinstance(record, dict) or set(record) != {"format", "schema_version", "snapshot", "books"}:
        raise damaged
    if record["format"] != FORMAT or record["schema_version"] != SCHEMA_VERSION:
        raise _store.stale("The stored snapshot was written by another version of the snapshot format.")
    try:
        snapshot = Snapshot.model_validate(record["snapshot"])
    except ValidationError:
        raise damaged from None
    # The hash is checked before the books are rebuilt: it proves every byte is what was written.
    content_hash = hashlib.sha256(canonical_bytes(record["books"])).hexdigest()
    if (
        snapshot.schema_version != SCHEMA_VERSION
        or snapshot.content_hash != content_hash
        or snapshot.handle != handle
        or _handle(content_hash, snapshot.financial_year) != handle
    ):
        raise _store.stale("The stored books no longer match the handle.")
    try:
        books = from_plain(record["books"])
    except ValueError:
        raise damaged from None
    return snapshot, books
