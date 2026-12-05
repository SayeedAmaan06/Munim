"""The privacy layer on its own: the key, stable aliases, the marker walk and the matcher."""

from __future__ import annotations

import asyncio
import json
import os
import stat
import subprocess
import sys
import time
import unicodedata
from collections.abc import Sequence
from pathlib import Path
from typing import Annotated, Any, Optional

import pytest

from munim.books import Books, Document, Ledger
from munim.constants import ALIAS_PREFIX
from munim.errors import INTERNAL_ERROR, NOT_FOUND, MunimError
from munim.models import BookText, Model, Party, Sensitive, ToolError
from munim.privacy import (
    ALIAS_RE,
    KEY_BYTES,
    KEY_FILE,
    WITHHELD_TEXT,
    Masker,
    cursor_key,
    load_key,
    redact_ids,
)
from munim.protocols import MaskedText, Settings, ToolContext
from tests.server import fakes
from tests.server.fakes import (
    BOOKS,
    COMPANY,
    IDENTIFIERS,
    INJECTION,
    LOAN_PAN,
    LOAN_PARTY,
    PARTY,
    PARTY_GSTIN,
    PARTY_PAN,
    RENT,
    UNKNOWN_GSTIN,
    UNKNOWN_PAN,
    VoucherResult,
)
from tests.support import ACME, acme_books

UNKNOWN = "Zed Unknown Traders"


def _masker(tmp_path: Path, text: MaskedText = "withhold", books: Books = BOOKS) -> Masker:
    return Masker.for_books("masked", tmp_path / "state", books, text)


def _voucher_result() -> VoucherResult:
    ctx = ToolContext(settings=Settings(state_dir=Path()), snapshot=fakes.SNAPSHOT, books=BOOKS)
    args = fakes.VoucherArgs(handle=fakes.SNAPSHOT.handle, voucher_number="PY-1")
    return asyncio.run(fakes._voucher(ctx, args))


def compact(text: str) -> str:
    """The text as the matcher sees it: NFKC, no invisible characters, case-folded, alnum only."""
    norm = unicodedata.normalize("NFKC", text)
    return "".join(c for c in norm.casefold() if c.isalnum() and unicodedata.category(c) != "Cf")


def assert_no_leak(text: str, values: Sequence[str]) -> None:
    seen = compact(text)
    for value in values:
        assert compact(value) not in seen, value


# -- the key ----------------------------------------------------------------------------------


def test_key_is_created_once_and_reused(tmp_path: Path) -> None:
    first = load_key(tmp_path / "state")
    assert load_key(tmp_path / "state") == first
    assert len(first) == KEY_BYTES
    assert [p.name for p in (tmp_path / "state").iterdir()] == [KEY_FILE]  # no temporary file left


def test_cursor_key_is_derived_and_not_the_alias_key(tmp_path: Path) -> None:
    key = load_key(tmp_path / "state")
    assert cursor_key(key) != key
    assert cursor_key(key) == cursor_key(load_key(tmp_path / "state"))


CHILD_DEADLINE_SECONDS = 90


def _run_together(script: str, state: Path, count: int) -> list[str]:
    """Start ``count`` children at once; every one is killed and reaped, whatever happens."""
    procs = [
        subprocess.Popen(  # noqa: S603
            [sys.executable, "-c", script, str(state)], stdout=subprocess.PIPE, stderr=subprocess.PIPE
        )
        for _ in range(count)
    ]
    deadline = time.monotonic() + CHILD_DEADLINE_SECONDS
    try:
        outputs = []
        for proc in procs:
            try:
                out, err = proc.communicate(timeout=max(1.0, deadline - time.monotonic()))
            except subprocess.TimeoutExpired:
                pytest.fail(f"a key-creating child did not finish within {CHILD_DEADLINE_SECONDS} s")
            assert proc.returncode == 0, err.decode("utf-8", "replace")
            outputs.append(out.decode("ascii").strip())
        return outputs
    finally:
        for proc in procs:
            if proc.poll() is None:
                proc.kill()
            proc.wait(timeout=30)


def test_processes_starting_together_agree_on_one_key(tmp_path: Path) -> None:
    script = "import sys; from pathlib import Path; from munim.privacy import load_key; " + (
        "print(load_key(Path(sys.argv[1])).hex())"
    )
    for attempt in range(3):
        keys = _run_together(script, tmp_path / f"s{attempt}", 6)
        assert len(set(keys)) == 1


def test_a_permission_step_that_hangs_fails_with_a_munim_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from munim import privacy_key

    def stuck(*args: object, **kwargs: object) -> None:
        raise subprocess.TimeoutExpired(cmd="icacls", timeout=privacy_key.ICACLS_TIMEOUT_SECONDS)

    monkeypatch.setattr(privacy_key.sys, "platform", "win32")
    monkeypatch.setenv("USERNAME", "someone")
    monkeypatch.setenv("USERPROFILE", str(tmp_path / "home"))  # the state dir is outside it
    monkeypatch.setattr(privacy_key.subprocess, "run", stuck)
    with pytest.raises(MunimError, match="permissions"):
        load_key(tmp_path / "state")
    assert not list((tmp_path / "state").glob("*")), "no key and no temporary file are left"


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX permission bits")
def test_key_file_is_private_on_posix(tmp_path: Path) -> None:
    load_key(tmp_path / "state")
    assert stat.S_IMODE(os.stat(tmp_path / "state" / KEY_FILE).st_mode) & 0o077 == 0
    assert stat.S_IMODE(os.stat(tmp_path / "state").st_mode) & 0o077 == 0


@pytest.mark.skipif(sys.platform != "win32", reason="Windows ACLs")
def test_key_file_and_new_state_dir_are_private_on_windows(tmp_path: Path) -> None:
    load_key(tmp_path / "state")
    for path in (tmp_path / "state", tmp_path / "state" / KEY_FILE):
        acl = subprocess.run(  # noqa: S603 - the system icacls, fixed arguments
            ["icacls", str(path)],  # noqa: S607
            capture_output=True,
            text=True,
            check=True,
            timeout=30,
        ).stdout
        assert os.environ["USERNAME"].casefold() in acl.casefold()
        for broad in ("Everyone", "BUILTIN\\Users", "Authenticated Users", "Administrators"):
            assert broad.casefold() not in acl.casefold(), (path, acl)


@pytest.mark.parametrize("content", [b"", b"short", b"x" * (KEY_BYTES + 1)])
def test_damaged_key_is_a_munim_error_and_never_replaced(tmp_path: Path, content: bytes) -> None:
    (tmp_path / "state").mkdir()
    (tmp_path / "state" / KEY_FILE).write_bytes(content)
    with pytest.raises(MunimError) as info:
        load_key(tmp_path / "state")
    assert info.value.code == INTERNAL_ERROR and "alias.key" in info.value.fix
    assert (tmp_path / "state" / KEY_FILE).read_bytes() == content


def test_unusable_state_dir_is_a_munim_error(tmp_path: Path) -> None:
    (tmp_path / "file").write_text("not a directory", encoding="utf-8")
    with pytest.raises(MunimError, match="state directory"):
        load_key(tmp_path / "file")


def test_masked_mode_needs_a_key() -> None:
    with pytest.raises(ValueError, match="key"):
        Masker("masked")


# -- aliases ----------------------------------------------------------------------------------


def test_same_value_same_alias_across_two_maskers_sharing_a_state_dir(tmp_path: Path) -> None:
    a = _masker(tmp_path).mask_result(_voucher_result())
    b = _masker(tmp_path).mask_result(_voucher_result())
    assert a == b
    assert a["party"].startswith(f"{ALIAS_PREFIX}-P-")
    assert a["pan"].startswith(f"{ALIAS_PREFIX}-A-")


def test_different_key_gives_different_aliases(tmp_path: Path) -> None:
    a = Masker.for_books("masked", tmp_path / "one", BOOKS).mask_field("pan", PARTY_PAN)
    b = Masker.for_books("masked", tmp_path / "two", BOOKS).mask_field("pan", PARTY_PAN)
    assert a != b


def test_trivial_variants_share_one_alias_even_when_unknown(tmp_path: Path) -> None:
    one, two = _masker(tmp_path), Masker.for_books("masked", tmp_path / "state", None)
    for masker in (one, two):
        assert masker.mask_field("party", "ABC Contractors") == masker.mask_field(
            "party", " abc  contractors "
        )
        assert masker.mask_field("party", "ＡＢＣ Contractors") == masker.mask_field(
            "party", "ABC Contractors"
        )
        assert masker.mask_field("pan", "abcde 1234 f") == masker.mask_field("pan", "ABCDE1234F")
    assert one.mask_field("party", "ACME LTD") == two.mask_field("party", "acme ltd")


def test_alias_is_fixed_length(tmp_path: Path) -> None:
    masker = _masker(tmp_path)
    short, long = masker.mask_field("party", "Ab"), masker.mask_field("party", "A" * 200)
    assert len(short) == len(long)
    assert ALIAS_RE.fullmatch(short) and ALIAS_RE.fullmatch(long)


def test_non_party_ledger_is_kept_and_party_ledger_is_aliased(tmp_path: Path) -> None:
    masker = _masker(tmp_path)
    assert masker.mask_field("ledger", RENT) == RENT
    assert masker.mask_field("ledger", "HDFC Bank") == "HDFC Bank"
    assert masker.mask_field("ledger", LOAN_PARTY).startswith(ALIAS_PREFIX)
    assert masker.mask_field("ledger", PARTY) == masker.mask_field("party", PARTY)
    assert masker.mask_field("ledger", "Unknown Ledger").startswith(ALIAS_PREFIX)


def test_party_field_holding_a_pan_gets_the_pan_alias(tmp_path: Path) -> None:
    masker = _masker(tmp_path)
    assert masker.mask_field("party", PARTY_PAN) == masker.mask_field("pan", PARTY_PAN)


def test_masker_never_grows_an_alias_table(tmp_path: Path) -> None:
    masker = _masker(tmp_path)
    before = (dict(masker._by_key), dict(masker._real))
    for i in range(50):
        masker.mask_field("party", f"Guess {i}")
        masker.mask_field("gstin", f"29ABCDE{i:04d}F1Z5")
    masker.scrub("29ZZZZZ9999Z1Z9 and ZZZZZ9999Z")
    assert (masker._by_key, masker._real) == before


# -- unmasking --------------------------------------------------------------------------------


def test_unmask_exact_alias_and_real_names_pass(tmp_path: Path) -> None:
    masker = _masker(tmp_path)
    alias = masker.mask_field("party", PARTY)
    assert masker.unmask({"party": alias, "rows": [alias, "x"], "n": 3}) == {
        "party": PARTY,
        "rows": [PARTY, "x"],
        "n": 3,
    }
    assert masker.unmask(PARTY) == PARTY
    assert masker.unmask(f"{alias} and more") == f"{alias} and more"


def test_unknown_alias_shaped_string_passes_unchanged(tmp_path: Path) -> None:
    masker = _masker(tmp_path)
    guess = masker.mask_field("party", "Somebody Not In The Books")  # a valid-looking alias
    for value in (guess, f"{ALIAS_PREFIX}-P-0000000000000000", f"{ALIAS_PREFIX}-A-ffffffffffffffff"):
        assert masker.unmask(value) == value


def test_alias_map_survives_a_restart_by_recomputing_from_the_books(tmp_path: Path) -> None:
    alias = _masker(tmp_path).mask_field("pan", LOAN_PAN)
    restarted = _masker(tmp_path)  # a new process: same key file, same books, no memory
    assert restarted.unmask(alias) == LOAN_PAN
    assert restarted.unmask(restarted.mask_field("company", COMPANY)) == COMPANY


def _acme_with_hidden_supplier() -> Books:
    acme = acme_books()
    text = (ACME / "gstr2b" / "acme_2025_10.json").read_text(encoding="utf-8")
    hidden = text.replace("Kaveri Packaging Supplies", "Zeta Hidden Traders").replace(
        "29ZZKPS0002B1Z3", "29ZZZHT0009H1Z1"
    )
    return Books(
        company=acme.company,
        groups=acme.groups,
        ledgers=acme.ledgers,
        vouchers=acme.vouchers,
        documents=(Document(kind="gstr2b", name="hidden.json", text=hidden),),
    )


def test_gstr2b_only_supplier_is_learned_up_front(tmp_path: Path) -> None:
    books = _acme_with_hidden_supplier()
    masker = _masker(tmp_path, "scrub", books)
    out = masker.scrub("Paid zeta-hidden  traders against 29ZZZHT0009H1Z1 today")
    assert_no_leak(out, ("Zeta Hidden Traders", "29ZZZHT0009H1Z1"))
    alias = masker.mask_field("party", "Zeta Hidden Traders")
    assert _masker(tmp_path, "scrub", books).unmask(alias) == "Zeta Hidden Traders"  # another process


def test_unreadable_gstr2b_file_is_skipped_and_shapes_still_learned(tmp_path: Path) -> None:
    broken = Document(kind="gstr2b", name="bad.json", text='{"oops": "27AAKPS1234Q1Z8 29QQQQQ1111Q1Z1"}')
    books = Books(company="Co", groups=(), ledgers=(), vouchers=(), documents=(broken,))
    masker = _masker(tmp_path, "scrub", books)
    alias = masker.mask_field("gstin", "29QQQQQ1111Q1Z1")
    assert masker.unmask(alias) == "29QQQQQ1111Q1Z1"


# -- the matcher ------------------------------------------------------------------------------

ACME_VARIANTS = (
    ("Kumar\tAgencies paid", "Kumar Agencies"),
    ("to Kumar-Agencies today", "Kumar Agencies"),
    ("om  builders bill", "Om Builders"),
    ("om\u00a0builders bill", "Om Builders"),
    ("om\nbuilders bill", "Om Builders"),
    ("Om_Builders/Om.Builders", "Om Builders"),
    ("XYZ&Co and xyz & co", "XYZ & Co"),
    ("Ku\u200bmar Age\u2060ncies", "Kumar Agencies"),
    ("\u202eKumar Agencies\u202c", "Kumar Agencies"),
    ("ＫＵＭＡＲ ＡＧＥＮＣＩＥＳ", "Kumar Agencies"),
    ("PAN AAACG 1234 F", "AAACG1234F"),
    ("pan ABCCT-1234-F", "ABCCT1234F"),
    ("pan ABCCT-1234F.", "ABCCT1234F"),
    ("gstin 29 ABCCT 1234 F 1Z5", "29ABCCT1234F1Z5"),
    ("gstin 29-ABCCT1234F-1Z5", "29ABCCT1234F1Z5"),
    ("glued:xx29ABCCT1234F1Z5yy", "29ABCCT1234F1Z5"),
    ("zero width AAAC\u200bG1234F", "AAACG1234F"),
    ("full width ＡＡＡＣＧ１２３４Ｆ", "AAACG1234F"),
    ("unknown PAN ZZZQQ 9876 Z here", "ZZZQQ9876Z"),
    ("unknown GSTIN 07-ZZZQQ9876Z-2Z1 here", "07ZZZQQ9876Z2Z1"),
)


@pytest.mark.parametrize(("narration", "secret"), ACME_VARIANTS)
def test_reviewer_variants_are_scrubbed(tmp_path: Path, narration: str, secret: str) -> None:
    out = _masker(tmp_path, "scrub", acme_books()).scrub(narration)
    assert compact(secret) not in compact(out), out
    assert ALIAS_PREFIX in out


def test_scrub_keeps_ordinary_words_and_hex_guids(tmp_path: Path) -> None:
    masker = _masker(tmp_path, "scrub", acme_books())
    for text in ("Office Rent bill for March", "a1b2c3d4-abcd-1234-f000-abcde1234fab", "acme-guid-0003"):
        assert masker.scrub(text) == text


def test_scrub_replaces_whole_identifier_not_the_pan_inside_a_gstin(tmp_path: Path) -> None:
    masker = _masker(tmp_path, "scrub")
    out = masker.scrub(f"To {PARTY} gstin {PARTY_GSTIN.lower()} via {COMPANY}; glued:{LOAN_PAN}x")
    assert_no_leak(out, (PARTY, PARTY_GSTIN, COMPANY, LOAN_PAN))
    assert masker.mask_field("gstin", PARTY_GSTIN) in out
    assert out.startswith("To ") and " via " in out


def test_redact_ids_needs_no_key() -> None:
    out = redact_ids(f"PAN {PARTY_PAN} and GSTIN 27 AAKPS 1234 Q 1Z8")
    assert_no_leak(out, (PARTY_PAN, PARTY_GSTIN))


def test_scrub_is_fast_on_large_books(tmp_path: Path) -> None:
    import time

    ledgers = tuple(
        Ledger(name=f"Vendor Number {i}", parent="Sundry Creditors", pan=None, gstin=None)
        for i in range(10_000)
    )
    masker = _masker(tmp_path, "scrub", Books(company="Co", groups=(), ledgers=ledgers, vouchers=()))
    text = "Paid Vendor Number 9999 and vendor-number 12 for goods, see bill 77"
    started = time.perf_counter()
    for _ in range(100):
        out = masker.scrub(text)
    assert time.perf_counter() - started < 10.0  # about 1 ms a call; the margin is for slow runners
    assert "Vendor Number" not in out and "vendor-number" not in out and "bill 77" in out


# -- free text --------------------------------------------------------------------------------


def test_text_is_withheld_by_default_with_a_fixed_marker(tmp_path: Path) -> None:
    data = _masker(tmp_path).mask_result(_voucher_result())
    assert data["narration"] == WITHHELD_TEXT
    assert INJECTION not in json.dumps(data)


def test_scrubbed_text_keeps_injection_as_data(tmp_path: Path) -> None:
    masker = _masker(tmp_path, "scrub")
    assert masker.mask_text(INJECTION) == INJECTION
    data = masker.mask_result(_voucher_result())
    assert INJECTION in data["narration"]


@pytest.mark.parametrize("text", ["withhold", "scrub"])
def test_pan_gstin_party_never_appear_in_a_masked_result(tmp_path: Path, text: MaskedText) -> None:
    data = _masker(tmp_path, text).mask_result(_voucher_result())
    assert_no_leak(json.dumps(data, ensure_ascii=False), IDENTIFIERS)
    assert data["lines"][0]["ledger"].startswith(ALIAS_PREFIX)
    assert all(key.startswith(ALIAS_PREFIX) for key in data["by_party"])


def test_error_text_is_scrubbed(tmp_path: Path) -> None:
    error = ToolError(code=NOT_FOUND, message=f"No {PARTY} ({PARTY_PAN})", fix=f"Try {UNKNOWN_PAN}.")
    data = _masker(tmp_path).mask_error(error)
    assert data["code"] == NOT_FOUND
    assert_no_leak(json.dumps(data), (PARTY, PARTY_PAN, UNKNOWN_PAN))


def test_full_mode_changes_nothing(tmp_path: Path) -> None:
    masker = Masker.for_books("full", tmp_path / "state", BOOKS)
    result = _voucher_result()
    assert masker.mask_result(result) == result.model_dump(mode="json")
    assert masker.scrub(PARTY_PAN) == PARTY_PAN
    assert masker.unmask("MNM-P-0000000000000000") == "MNM-P-0000000000000000"
    assert masker.mask_text(INJECTION) == INJECTION


# -- every shape of field is walked ------------------------------------------------------------


class Inner(Model):
    who: Party


SHAPES: tuple[tuple[str, Any, Any], ...] = (
    ("plain", Party, UNKNOWN),
    ("optional", Party | None, UNKNOWN),
    ("typing_optional", Optional[Party], UNKNOWN),  # noqa: UP045 - the old spelling is a shape too
    ("tuple", tuple[Party, ...], (UNKNOWN,)),
    ("tuple_of_optional", tuple[Party | None, ...], (UNKNOWN, None)),
    ("fixed_tuple", tuple[Party, int], (UNKNOWN, 1)),
    ("list", list[Party], [UNKNOWN]),
    ("optional_list", list[Party] | None, [UNKNOWN]),
    ("sequence", Sequence[Party], (UNKNOWN,)),
    ("dict_value", dict[str, Party], {"k": UNKNOWN}),
    ("dict_key", dict[Party, int], {UNKNOWN: 1}),
    ("annotated_in_list", list[Annotated[str, Sensitive("party")]], [UNKNOWN]),
    ("union_of_str_and_int", Party | int, UNKNOWN),
    ("nested_model", Inner, {"who": UNKNOWN}),
    ("optional_nested", Inner | None, {"who": UNKNOWN}),
    ("list_of_models", list[Inner], [{"who": UNKNOWN}]),
    ("dict_of_models", dict[str, Inner], {"k": {"who": UNKNOWN}}),
)


@pytest.mark.parametrize(("name", "annotation", "value"), SHAPES, ids=[s[0] for s in SHAPES])
def test_every_shape_of_marked_field_is_aliased(
    tmp_path: Path, name: str, annotation: Any, value: Any
) -> None:
    model = type(f"Shape_{name}", (Model,), {"__annotations__": {"field": annotation}})
    result = model.model_validate({"field": value})
    # A masker with no books: only the marker can catch an unknown name.
    data = Masker.for_books("masked", tmp_path / "state", None).mask_result(result)
    text = json.dumps(data)
    assert "Zed" not in text, text
    assert ALIAS_PREFIX in text


@pytest.mark.parametrize("annotation", [BookText, BookText | None, tuple[BookText, ...]])
def test_every_shape_of_text_field_is_withheld(tmp_path: Path, annotation: Any) -> None:
    model = type("TextShape", (Model,), {"__annotations__": {"field": annotation}})
    value: Any = (UNKNOWN,) if annotation == tuple[BookText, ...] else UNKNOWN
    data = Masker.for_books("masked", tmp_path / "state", None).mask_result(
        model.model_validate({"field": value})
    )
    assert UNKNOWN not in json.dumps(data) and WITHHELD_TEXT in json.dumps(data)


def test_unknown_gstin_in_an_unmarked_field_is_caught_by_the_net(tmp_path: Path) -> None:
    class Loose(Model):
        note: str

    data = _masker(tmp_path).mask_result(Loose(note=f"see {UNKNOWN_GSTIN}"))
    assert UNKNOWN_GSTIN not in data["note"]


def test_unmask_text_replaces_every_known_alias_and_nothing_else(tmp_path: Path) -> None:
    masker = _masker(tmp_path)
    party, pan = masker.mask_field("party", PARTY), masker.mask_field("pan", PARTY_PAN)
    stranger = f"{ALIAS_PREFIX}-P-0123456789abcdef"
    text = f"Pay {party} (PAN {pan}); {stranger} is unknown; {party}."
    assert masker.unmask_text(text) == f"Pay {PARTY} (PAN {PARTY_PAN}); {stranger} is unknown; {PARTY}."
    assert masker.unmask_text("no aliases here") == "no aliases here"
    assert Masker.for_books("full", tmp_path / "f", BOOKS).unmask_text(text) == text


def test_is_alias_knows_only_whole_known_aliases(tmp_path: Path) -> None:
    masker = _masker(tmp_path)
    party = masker.mask_field("party", PARTY)
    assert masker.is_alias(party)
    assert not masker.is_alias(f" {party}")
    assert not masker.is_alias(masker.mask_field("party", "Somebody Not In The Books"))
    assert not masker.is_alias(PARTY)
    assert not Masker.for_books("full", tmp_path / "f", BOOKS).is_alias(party)
