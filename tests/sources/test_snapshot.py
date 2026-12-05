from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import Literal

import pytest

from munim.books import Books, Document, Entry, Group, InventoryLine, Ledger, Voucher
from munim.errors import (
    BAD_INPUT,
    SOURCE_INVALID,
    SOURCE_UNAVAILABLE,
    STALE_HANDLE,
    UNKNOWN_HANDLE,
    MunimError,
)
from munim.models import Snapshot
from munim.protocols import Settings
from munim.sources import _store
from munim.sources import snapshot as store
from munim.sources.files import FolderSource
from munim.sources.snapshot import books_window, get, open_books
from tests.support import ACME, ACME_COMPANY, ACME_FY, REPO

FY = "2025-26"


@dataclass(frozen=True)
class FixedSource:
    books: Books
    point: str | None = None

    @property
    def kind(self) -> Literal["tally", "files"]:
        return "tally"

    def load(self) -> Books:
        return self.books

    def sync_point(self) -> str | None:
        return self.point


ENTRIES = (Entry("Rent", Decimal("10.50"), True), Entry("Landlord", Decimal("10.50"), False))


def _voucher(guid: str, day: date, number: str = "1", entries: tuple[Entry, ...] = ENTRIES) -> Voucher:
    return Voucher(guid, day, "Journal", number, "n", entries)


def rich_books() -> Books:
    invoice = Voucher(
        "g-inv",
        date(2025, 10, 3),
        "Purchase",
        "P-9",
        "n",
        ENTRIES,
        reference="INV/77",
        reference_date=date(2025, 10, 1),
        party_ledger="Supplier",
        party_gstin="29ABCCT1234F1Z5",
        place_of_supply="Karnataka",
        inventory=(
            InventoryLine("Widget", Decimal("1000.00"), "8471", Decimal("18"), Decimal("2.500"), "Nos"),
            InventoryLine("Service", Decimal("5.10")),
        ),
    )
    return Books(
        company="Acme ₹ Traders",
        groups=(Group("Sundry Creditors", "Primary"), Group("Local", "Sundry Creditors")),
        ledgers=(
            Ledger("Supplier", "Local", "ABCCT1234F", "29ABCCT1234F1Z5"),
            Ledger("CGST", "Duties & Taxes", None, None, "CGST"),
        ),
        vouchers=(invoice, _voucher("g-1", date(2025, 4, 1))),
        documents=(Document("gstr2b", "a.json", '{"x": "ü\\n"}\n'),),
    )


def settings(tmp_path: Path, roots: tuple[Path, ...] = ()) -> Settings:
    return Settings(state_dir=tmp_path / "state", books_roots=roots)


def _stored(tmp_path: Path, handle: str) -> Path:
    return tmp_path / "state" / "snapshots" / f"{handle}.json"


def _open_acme(folder: Path, s: Settings, company: str = ACME_COMPANY) -> str:
    return open_books(
        FolderSource(folder, company, roots=s.books_roots), financial_year=FY, settings=s
    ).handle


def test_the_snapshot_round_trips_to_equal_books(tmp_path: Path) -> None:
    books = rich_books()
    s = settings(tmp_path)
    snap = open_books(FixedSource(books, "AltMstId=1;AltVchId=2"), financial_year=FY, settings=s)
    got_snap, got_books = get(snap.handle, s)
    expected = replace(books, vouchers=(books.vouchers[1], books.vouchers[0]))  # sorted by date
    assert got_books == expected
    assert got_snap == snap
    assert got_books.vouchers[1].inventory[0].quantity == Decimal("2.500")
    assert snap.sync_point == "AltMstId=1;AltVchId=2" and snap.source == "tally"


def test_counts_window_and_company_are_right(tmp_path: Path) -> None:
    snap = open_books(FixedSource(rich_books()), financial_year=FY, settings=settings(tmp_path))
    assert snap.counts == {
        "groups": 2,
        "ledgers": 2,
        "vouchers": 2,
        "documents": 1,
        "vouchers_cancelled": 0,
        "vouchers_optional": 0,
        "vouchers_deleted": 0,
        "vouchers_outside_window": 0,
        "vouchers_duplicate_guid": 0,
        "vouchers_conflicting_guid": 0,
    }
    assert (snap.loaded_from, snap.loaded_to) == (date(2025, 2, 1), date(2027, 3, 31))
    assert snap.company == "Acme ₹ Traders" and snap.financial_year == FY
    assert snap.handle.startswith("bk1-2025-26-") and len(snap.content_hash) == 64


def test_the_stored_file_is_the_canonical_form_of_its_record(tmp_path: Path) -> None:
    from munim.sources._codec import canonical_bytes

    _, _, path = _opened(tmp_path)
    raw = path.read_bytes()
    assert canonical_bytes(json.loads(raw)) == raw  # the spliced bytes equal a full dump


@dataclass(frozen=True)
class SkippingSource(FixedSource):
    skipped: dict[str, int] = field(default_factory=dict)


def test_every_dropped_voucher_is_counted_by_reason(tmp_path: Path) -> None:
    first = _voucher("g-1", date(2025, 6, 1))
    vouchers = (
        first,
        _voucher("g-1", date(2025, 6, 1)),  # an exact copy
        _voucher("g-1", date(2025, 6, 1), "other"),  # the same guid, different content
        _voucher("old", date(2024, 4, 1)),
        _voucher("new", date(2027, 4, 1)),
        _voucher("", date(2025, 7, 1)),
        _voucher("", date(2025, 7, 1)),  # an exact copy without a guid
    )
    skipped = {"cancelled": 3, "optional": 1, "deleted": 2}
    source = SkippingSource(replace(rich_books(), vouchers=vouchers), skipped=skipped)
    s = settings(tmp_path)
    snap = open_books(source, financial_year=FY, settings=s)
    counts = snap.counts
    assert counts["vouchers"] == 2 and get(snap.handle, s)[1].vouchers[0] == first
    assert (counts["vouchers_cancelled"], counts["vouchers_optional"], counts["vouchers_deleted"]) == (
        3,
        1,
        2,
    )
    assert counts["vouchers_outside_window"] == 2
    assert counts["vouchers_duplicate_guid"] == 2
    assert counts["vouchers_conflicting_guid"] == 1


@pytest.mark.parametrize("skipped", [{"cancelled": -1}, {"cancelled": "2"}, {"other": 1}, "not a dict"])
def test_a_source_reporting_nonsense_counts_is_a_bug_not_a_snapshot(tmp_path: Path, skipped: object) -> None:
    source = SkippingSource(rich_books(), skipped=skipped)  # type: ignore[arg-type]
    with pytest.raises(TypeError):
        open_books(source, financial_year=FY, settings=settings(tmp_path))


async def test_books_open_does_not_block_the_event_loop(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import asyncio
    import time

    from munim.protocols import ToolContext
    from munim.sources import tool

    def slow_open(*args: object, **kwargs: object) -> object:
        time.sleep(0.3)
        return open_books(FixedSource(rich_books()), financial_year=FY, settings=settings(tmp_path))

    monkeypatch.setattr(tool, "open_books", slow_open)
    ticks = 0

    async def ticker() -> None:
        nonlocal ticks
        while True:
            await asyncio.sleep(0.01)
            ticks += 1

    task = asyncio.create_task(ticker())
    args = tool.BooksOpenArgs(source="files", path=str(ACME), financial_year=FY)
    await tool.TOOLS[0].run(ToolContext(settings=settings(tmp_path, (ACME.parent,))), args)
    task.cancel()
    assert ticks >= 10  # the loop kept running while the books loaded


def test_only_vouchers_in_the_window_are_kept_deduplicated_and_sorted(tmp_path: Path) -> None:
    vouchers = (
        _voucher("late", date(2027, 4, 1)),
        _voucher("b", date(2025, 3, 1), "2"),
        _voucher("a", date(2025, 3, 1), "1"),
        _voucher("early", date(2025, 1, 31)),
        _voucher("first-day", date(2025, 2, 1)),
        _voucher("last-day", date(2027, 3, 31)),
        _voucher("b", date(2025, 3, 1), "dup"),
        _voucher("", date(2025, 5, 1), "7"),
        _voucher("", date(2025, 5, 1), "7"),
        _voucher("", date(2025, 5, 1), "", (Entry("Rent", Decimal("5.00"), True),)),
        _voucher("", date(2025, 5, 1), "", (Entry("Rent", Decimal("6.00"), True),)),
    )
    books = replace(rich_books(), vouchers=vouchers)
    s = settings(tmp_path)
    _, got = get(open_books(FixedSource(books), financial_year=FY, settings=s).handle, s)
    assert [(v.guid, v.number) for v in got.vouchers] == [
        ("first-day", "1"),
        ("b", "2"),
        ("a", "1"),
        ("", "7"),
        ("", ""),
        ("", ""),
        ("last-day", "1"),
    ]
    # Two real vouchers sharing a date, type and blank number are both kept; an exact copy is not.
    assert [v.entries[0].amount for v in got.vouchers if v.number == ""] == [Decimal("5.00"), Decimal("6.00")]


def test_the_same_files_give_the_same_handle(tmp_path: Path) -> None:
    one, two = tmp_path / "one" / "acme", tmp_path / "two" / "acme"
    shutil.copytree(ACME, one)
    shutil.copytree(ACME, two)
    first = _open_acme(one, settings(tmp_path / "s1", (tmp_path,)))
    second = _open_acme(two, settings(tmp_path / "s2", (tmp_path,)))
    again = _open_acme(one, settings(tmp_path / "s1", (tmp_path,)))
    assert first == second == again


def test_one_changed_byte_in_a_voucher_gives_a_different_handle(tmp_path: Path) -> None:
    one, two = tmp_path / "one" / "acme", tmp_path / "two" / "acme"
    shutil.copytree(ACME, one)
    shutil.copytree(ACME, two)
    raw = (two / "vouchers.xml").read_bytes()
    changed = raw.replace(b"<AMOUNT>-40000.00</AMOUNT>", b"<AMOUNT>-40000.01</AMOUNT>", 1)
    assert len(changed) == len(raw) and changed != raw
    (two / "vouchers.xml").write_bytes(changed)
    s = settings(tmp_path, (tmp_path,))
    assert _open_acme(one, s) != _open_acme(two, s)


def test_the_financial_year_is_part_of_the_handle(tmp_path: Path) -> None:
    s = settings(tmp_path)
    a = open_books(FixedSource(rich_books()), financial_year="2025-26", settings=s).handle
    b = open_books(FixedSource(rich_books()), financial_year="2024-25", settings=s).handle
    assert a != b


def test_a_bad_financial_year_is_bad_input(tmp_path: Path) -> None:
    with pytest.raises(MunimError) as info:
        open_books(FixedSource(rich_books()), financial_year="2025-2026", settings=settings(tmp_path))
    assert info.value.code == BAD_INPUT
    assert books_window("2025-26") == (date(2025, 2, 1), date(2027, 3, 31))


def test_an_unknown_handle_tells_the_caller_to_call_books_open(tmp_path: Path) -> None:
    with pytest.raises(MunimError) as info:
        get("bk1-2025-26-" + "0" * 40, settings(tmp_path))
    assert info.value.code == UNKNOWN_HANDLE
    assert "books_open" in info.value.fix


BAD_SHAPES = [
    "",
    "../../etc/passwd",
    "..\\..\\windows\\win.ini",
    "bk1-2025-26-" + "a" * 39 + "/",
    "bk1-2025-26-" + "a" * 40 + "/..",
    "bk1-2025-26-" + "a" * 40 + "\n",
    "bk1-2025-26-" + "A" * 40,
    "bk1-2025-26-" + "a" * 41,
    "bk1-2025-26-" + "a" * 40 + ".json",
    "bk1-2025-26-" + "a" * 39 + "١",  # an Arabic-Indic digit, a \d in Unicode mode
    "bk01-2025-26-" + "a" * 40,
    "C:" + "a" * 40,
    "x" * 10_000,
]


@pytest.mark.parametrize("handle", BAD_SHAPES)
def test_a_handle_with_path_characters_is_refused_before_any_file_is_opened(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, handle: str
) -> None:
    def boom(*args: object, **kwargs: object) -> None:
        raise AssertionError("the disk was touched")

    for name in ("open", "exists", "is_file", "is_dir", "stat", "read_bytes", "mkdir", "resolve"):
        monkeypatch.setattr(Path, name, boom)
    with pytest.raises(MunimError) as info:
        get(handle, settings(tmp_path))
    assert info.value.code == UNKNOWN_HANDLE and "books_open" in info.value.fix


def _stale(handle: str, s: Settings) -> MunimError:
    with pytest.raises(MunimError) as info:
        get(handle, s)
    assert info.value.code == STALE_HANDLE and "books_open" in info.value.fix
    return info.value


def _opened(tmp_path: Path) -> tuple[str, Settings, Path]:
    s = settings(tmp_path)
    handle = open_books(FixedSource(rich_books()), financial_year=FY, settings=s).handle
    return handle, s, _stored(tmp_path, handle)


@pytest.mark.parametrize(
    "damage",
    [
        lambda b: b[: len(b) // 2],
        lambda b: b"",
        lambda b: b"\xff\xfe" + b,
        lambda b: b"[]",
        lambda b: b.replace(b'"format":"munim-snapshot"', b'"format":"other"'),
        lambda b: b.replace(b'"amount":"10.50"', b'"amount":10.5', 1),
        lambda b: b.replace(b'"amount":"10.50"', b'"amount":"NaN"', 1),
        lambda b: b.replace(b'"amount":"10.50"', b'"amount":" 10.50"', 1),
        lambda b: b.replace(b'"is_debit":true', b'"is_debit":1', 1),
        lambda b: b.replace(b'"date":"2025-04-01"', b'"date":"2025-13-01"', 1),
        lambda b: b.replace(b'"guid":"g-1"', b'"guid":"g-1","extra":1', 1),
        lambda b: b.replace(b'"content_hash":"', b'"content_hash":"0', 1),
    ],
)
def test_a_damaged_stored_file_is_a_stale_handle(tmp_path: Path, damage: Callable[[bytes], bytes]) -> None:
    handle, s, path = _opened(tmp_path)
    raw = path.read_bytes()
    changed = damage(raw)
    assert changed != raw
    path.write_bytes(changed)
    _stale(handle, s)


def test_a_file_from_another_schema_version_is_a_stale_handle(tmp_path: Path) -> None:
    handle, s, path = _opened(tmp_path)
    record = json.loads(path.read_bytes())
    record["schema_version"] = 2
    path.write_text(json.dumps(record), encoding="utf-8", newline="\n")
    _stale(handle, s)
    record["schema_version"] = 1
    record["snapshot"]["schema_version"] = 2
    path.write_text(json.dumps(record), encoding="utf-8", newline="\n")
    _stale(handle, s)


def test_a_handle_from_another_schema_version_is_a_stale_handle(tmp_path: Path) -> None:
    handle, s, _ = _opened(tmp_path)
    _stale("bk2" + handle[3:], s)


def test_a_hash_mismatch_is_a_stale_handle_never_an_answer(tmp_path: Path) -> None:
    handle, s, path = _opened(tmp_path)
    record = json.loads(path.read_bytes())
    record["books"]["vouchers"][0]["narration"] = "changed after the snapshot"
    path.write_text(json.dumps(record), encoding="utf-8", newline="\n")
    _stale(handle, s)


def test_books_stored_under_another_handle_are_a_stale_handle(tmp_path: Path) -> None:
    handle, s, path = _opened(tmp_path)
    other = open_books(FixedSource(replace(rich_books(), company="Other")), financial_year=FY, settings=s)
    shutil.copyfile(_stored(tmp_path, other.handle), path)
    _stale(handle, s)


def test_a_directory_in_place_of_the_stored_file_is_a_stale_handle(tmp_path: Path) -> None:
    handle, s, path = _opened(tmp_path)
    path.unlink()
    path.mkdir()
    _stale(handle, s)


def test_an_oversized_stored_file_is_a_stale_handle(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    handle, s, _ = _opened(tmp_path)
    monkeypatch.setattr(_store, "MAX_SNAPSHOT_BYTES", 10)
    _stale(handle, s)


def test_books_too_large_to_store_are_refused_at_write(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(_store, "MAX_SNAPSHOT_BYTES", 10)
    with pytest.raises(MunimError) as info:
        open_books(FixedSource(rich_books()), financial_year=FY, settings=settings(tmp_path))
    assert info.value.code == SOURCE_INVALID
    assert list((tmp_path / "state" / "snapshots").iterdir()) == []


def test_writes_leave_no_temporary_file_and_rewrite_is_skipped(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _, s, path = _opened(tmp_path)

    def no_write(*args: object, **kwargs: object) -> None:
        raise AssertionError("an identical snapshot was written again")

    monkeypatch.setattr(_store.tempfile, "mkstemp", no_write)
    open_books(FixedSource(rich_books()), financial_year=FY, settings=s)
    assert [p.name for p in path.parent.iterdir()] == [path.name]
    assert path.read_bytes().decode("utf-8").startswith('{"books":')


def _no_path_in(err: MunimError, tmp_path: Path) -> None:
    assert str(tmp_path) not in err.message and str(tmp_path) not in err.fix
    assert "state_dir" in err.fix


def test_a_failed_write_is_a_munim_error_and_leaves_no_temporary_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def fail(src: object, dst: object) -> None:
        raise PermissionError(13, "denied", str(dst))

    monkeypatch.setattr(_store.os, "replace", fail)
    monkeypatch.setattr(_store, "_REPLACE_PAUSE_SECONDS", 0)
    with pytest.raises(MunimError) as info:
        open_books(FixedSource(rich_books()), financial_year=FY, settings=settings(tmp_path))
    assert info.value.code == SOURCE_UNAVAILABLE
    _no_path_in(info.value, tmp_path)
    assert list((tmp_path / "state" / "snapshots").iterdir()) == []


def test_replace_is_retried_while_another_process_holds_the_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    real = os.replace
    calls: list[int] = []

    def busy_twice(src: str, dst: str) -> None:
        calls.append(1)
        if len(calls) <= 2:
            raise PermissionError(13, "in use", dst)
        real(src, dst)

    monkeypatch.setattr(_store.os, "replace", busy_twice)
    monkeypatch.setattr(_store, "_REPLACE_PAUSE_SECONDS", 0)
    handle, s, _ = _opened(tmp_path)
    assert len(calls) == 3 and get(handle, s)


def test_an_unwritable_state_directory_is_a_munim_error(tmp_path: Path) -> None:
    (tmp_path / "state").write_text("a file, not a folder", encoding="utf-8", newline="\n")
    with pytest.raises(MunimError) as info:
        open_books(FixedSource(rich_books()), financial_year=FY, settings=settings(tmp_path))
    assert info.value.code == SOURCE_UNAVAILABLE
    _no_path_in(info.value, tmp_path)


def test_an_unreadable_stored_file_is_a_munim_error(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    handle, s, _ = _opened(tmp_path)

    def locked(self: Path, *args: object, **kwargs: object) -> object:
        raise PermissionError(13, "locked", str(self))

    monkeypatch.setattr(Path, "open", locked)
    with pytest.raises(MunimError) as info:
        get(handle, s)
    assert info.value.code == SOURCE_UNAVAILABLE
    _no_path_in(info.value, tmp_path)


def _set_used(path: Path, seconds: int) -> None:
    os.utime(path, ns=(seconds * 10**9, path.stat().st_mtime_ns))


def test_the_least_recently_used_snapshot_is_removed_past_the_limit(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(_store, "MAX_SNAPSHOTS", 2)
    s = settings(tmp_path)
    a, b = (
        open_books(FixedSource(replace(rich_books(), company=c)), financial_year=FY, settings=s).handle
        for c in ("A", "B")
    )
    _set_used(_stored(tmp_path, a), 1_000)
    _set_used(_stored(tmp_path, b), 2_000)
    get(a, s)  # using A makes B the least recently used
    c = open_books(FixedSource(replace(rich_books(), company="C")), financial_year=FY, settings=s).handle
    assert get(a, s)[0].company == "A" and get(c, s)[0].company == "C"
    with pytest.raises(MunimError) as info:
        get(b, s)
    assert info.value.code == UNKNOWN_HANDLE and "books_open" in info.value.fix
    assert _store.MAX_SNAPSHOTS == 2 and store.MAX_CACHED >= 1


def test_the_retention_limit_is_named() -> None:
    assert _store.MAX_SNAPSHOTS == 32


def test_a_repeated_get_is_answered_from_memory_until_the_file_changes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    handle, s, path = _opened(tmp_path)
    verified: list[str] = []
    real = store._verified

    def counting(h: str, raw: bytes) -> tuple[Snapshot, Books]:
        verified.append(h)
        return real(h, raw)

    monkeypatch.setattr(store, "_verified", counting)
    first = get(handle, s)
    assert get(handle, s) == first and len(verified) == 1
    record = json.loads(path.read_bytes())
    record["books"]["vouchers"][0]["narration"] = "changed"
    path.write_text(json.dumps(record), encoding="utf-8", newline="\n")
    _stale(handle, s)
    assert len(verified) == 2


def test_the_memory_cache_is_bounded(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(store, "MAX_CACHED", 2)
    s = settings(tmp_path)
    for c in ("A", "B", "C"):
        get(
            open_books(FixedSource(replace(rich_books(), company=c)), financial_year=FY, settings=s).handle, s
        )
    assert len(store._cache) <= 2


def _cached_handles() -> set[str]:
    return {Path(key[0]).stem for key in store._cache}


def test_the_memory_cache_is_bounded_by_size_too(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    s = settings(tmp_path)
    handles = [
        open_books(FixedSource(replace(rich_books(), company=c)), financial_year=FY, settings=s).handle
        for c in ("A", "B", "C")
    ]
    size = _stored(tmp_path, handles[0]).stat().st_size
    monkeypatch.setattr(store, "MAX_CACHE_BYTES", 2 * size + 1)
    store._cache.clear()
    for h in handles:
        get(h, s)
    assert _cached_handles() == set(handles[1:])  # the least recently used went first
    assert sum(key[1] for key in store._cache) <= store.MAX_CACHE_BYTES


def test_a_book_larger_than_the_cache_budget_is_not_cached(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    handle, s, _ = _opened(tmp_path)
    monkeypatch.setattr(store, "MAX_CACHE_BYTES", 10)
    store._cache.clear()
    assert get(handle, s)[0].handle == handle
    assert len(store._cache) == 0


def test_the_cache_and_store_limits_are_named() -> None:
    assert store.MAX_CACHE_BYTES == 256 * 1024 * 1024
    assert _store.MAX_SNAPSHOT_BYTES == 400 * 1024 * 1024


@pytest.mark.skipif(os.name != "posix", reason="POSIX permission bits")
def test_the_store_is_private_to_the_user(tmp_path: Path) -> None:
    _, _, path = _opened(tmp_path)
    assert path.parent.stat().st_mode & 0o777 == 0o700
    assert path.stat().st_mode & 0o777 == 0o600


def test_a_fresh_process_answers_from_the_state_directory(tmp_path: Path) -> None:
    s = settings(tmp_path, (ACME.parent,))
    handle = _open_acme(ACME, s)
    script = (
        "import sys; from pathlib import Path\n"
        "from munim.protocols import Settings\n"
        "from munim.sources.snapshot import get\n"
        "snap, books = get(sys.argv[1], Settings(state_dir=Path(sys.argv[2])))\n"
        "print(snap.company, snap.financial_year, snap.counts['vouchers'], len(books.vouchers))\n"
    )
    out = subprocess.run(  # noqa: S603  (sys.executable and this tests own values)
        [sys.executable, "-c", script, handle, str(s.state_dir)],
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=True,
        cwd=REPO,
    )
    snap, books = get(handle, Settings(state_dir=s.state_dir))
    assert out.stdout.split() == [
        *ACME_COMPANY.split(),
        ACME_FY,
        str(snap.counts["vouchers"]),
        str(len(books.vouchers)),
    ]
    assert snap.counts["vouchers"] == len(books.vouchers) > 0
