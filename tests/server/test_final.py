"""Pre-release review findings: parties with no master, protected identifiers, the key's ACL step."""

from __future__ import annotations

import datetime as dt
import subprocess
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest
from mcp import Client

from munim import privacy_key
from munim.books import Books, Entry, Ledger, Voucher
from munim.bridge_anumati import Op, for_approver
from munim.constants import ALIAS_PREFIX, PROTOCOL_REVISION
from munim.errors import MunimError
from munim.models import Model
from munim.privacy import KEY_FILE, Masker, load_key
from munim.protocols import Settings
from munim.server import build_server
from tests.server.test_privacy import compact
from tests.support import ACME, ACME_FY, FIXTURES, acme_books

GHOST = "Ghost Traders Pvt Ltd"
PHANTOM = "Phantom Supplies Co"


def _ghost_books() -> Books:
    """A party used in vouchers that has no ledger master record at all."""
    amount = Decimal("1000.00")
    voucher = Voucher(
        guid="acme-guid-0003",
        date=dt.date(2025, 5, 1),
        vtype="Purchase",
        number="acme-7",
        narration=f"paid {GHOST}",
        entries=(
            Entry(ledger=GHOST, amount=amount, is_debit=False),
            Entry(ledger="Rent", amount=amount, is_debit=True),
        ),
        reference="ACME/REF/1",
        party_ledger=PHANTOM,
    )
    ledgers = (Ledger(name="Rent", parent="Indirect Expenses", pan=None, gstin=None),)
    return Books(company="acme", groups=(), ledgers=ledgers, vouchers=(voucher,))


def test_parties_without_a_ledger_master_are_learned(tmp_path: Path) -> None:
    masker = Masker.for_books("masked", tmp_path / "s", _ghost_books(), "scrub")
    out = masker.mask_text(f"paid {GHOST} and {PHANTOM.lower()} today")
    assert compact(GHOST) not in compact(out) and compact(PHANTOM) not in compact(out), out
    assert masker.unmask(masker.mask_field("party", GHOST)) == GHOST
    assert masker.mask_field("ledger", PHANTOM).startswith(ALIAS_PREFIX)
    assert masker.mask_field("ledger", "Rent") == "Rent"


class Draft(Model):
    evidence: tuple[str, ...]
    voucher: str
    args: dict[str, Any]
    note: str


def test_snapshot_identifiers_are_never_rewritten_wherever_they_appear(tmp_path: Path) -> None:
    masker = Masker.for_books("masked", tmp_path / "s", _ghost_books(), "scrub")
    draft = Draft(
        evidence=("acme-guid-0003",),
        voucher="acme-7",
        args={"evidence": ["acme-guid-0003"], "reference": "ACME/REF/1", "company": "acme"},
        note="the acme books",
    )
    data = masker.mask_result(draft)
    assert data["evidence"] == ["acme-guid-0003"]
    assert data["voucher"] == "acme-7"
    assert data["args"]["evidence"] == ["acme-guid-0003"]
    assert data["args"]["reference"] == "ACME/REF/1"
    assert data["args"]["company"].startswith(f"{ALIAS_PREFIX}-C-")  # not an identifier: masked
    assert "acme" not in data["note"]


async def _propose(state: Path, privacy: Any) -> dict[str, Any]:
    """propose_review_note on ACME opened with no company, so the company is named "acme"."""
    settings = Settings(state_dir=state, books_roots=(FIXTURES,), privacy=privacy)
    guids = [v.guid for v in acme_books().vouchers if v.guid.startswith("acme")][:2]
    async with Client(build_server(settings), mode=PROTOCOL_REVISION) as client:
        opened = await client.call_tool(
            "books_open", {"source": "files", "path": str(ACME), "financial_year": ACME_FY}
        )
        assert not opened.is_error, opened.structured_content
        args = {"handle": opened.structured_content["handle"], "source_tool": "gstr2b_reconcile"}
        args |= {"kind": "missing_in_books", "financial_year": ACME_FY, "evidence": guids}
        args |= {"action": "needs_ca_review", "note": "check", "party": "Kumar Agencies"}
        result = await client.call_tool("propose_review_note", args)
    assert not result.is_error, result.structured_content
    assert result.structured_content["proposal"]["evidence"] == guids, result.structured_content
    assert result.structured_content["op"]["args"]["evidence"] == guids
    return dict(result.structured_content)


async def test_masked_proposal_keeps_acme_guids_and_translates_to_the_full_op(tmp_path: Path) -> None:
    state = tmp_path / "state"
    masked, full = await _propose(state, "masked"), await _propose(state, "full")
    assert masked["proposal"]["company"].startswith(f"{ALIAS_PREFIX}-C-")
    settings = Settings(state_dir=state, books_roots=(FIXTURES,), privacy="masked")
    full_op = Op.model_validate(full["op"])
    assert for_approver(Op.model_validate(masked["op"]), settings) == full_op


# -- the key's ACL step on Windows ----------------------------------------------------------------


def _icacls_fails(monkeypatch: pytest.MonkeyPatch, home: Path) -> None:
    def failed(args: list[str], **kwargs: object) -> subprocess.CompletedProcess[bytes]:
        return subprocess.CompletedProcess(args, 5, b"", b"")

    monkeypatch.setattr(privacy_key.sys, "platform", "win32")
    monkeypatch.setenv("USERNAME", "someone")
    monkeypatch.setenv("USERPROFILE", str(home))
    monkeypatch.setattr(privacy_key.subprocess, "run", failed)


def test_failed_icacls_outside_the_profile_fails_closed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _icacls_fails(monkeypatch, tmp_path / "home")
    with pytest.raises(MunimError) as info:
        load_key(tmp_path / "shared" / "state")
    assert "profile" in info.value.fix
    assert not (tmp_path / "shared" / "state" / KEY_FILE).exists()


def test_failed_icacls_inside_the_profile_carries_on(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    home = tmp_path / "home"
    _icacls_fails(monkeypatch, home)
    assert len(load_key(home / "AppData" / "munim")) == privacy_key.KEY_BYTES


def test_missing_username_outside_the_profile_fails_closed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _icacls_fails(monkeypatch, tmp_path / "home")
    monkeypatch.delenv("USERNAME")
    with pytest.raises(MunimError, match="permissions"):
        load_key(tmp_path / "shared")


def test_a_failing_cleanup_never_replaces_the_result(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    original = Path.unlink

    def stuck(self: Path, missing_ok: bool = False) -> None:
        if self.name.endswith(".tmp"):
            raise PermissionError("held open")
        original(self, missing_ok=missing_ok)

    monkeypatch.setattr(Path, "unlink", stuck)
    key = load_key(tmp_path / "state")  # the key was created; the stuck temp file only logs
    assert (tmp_path / "state" / KEY_FILE).read_bytes() == key


def test_a_value_with_no_letters_or_digits_still_gets_an_alias(tmp_path: Path) -> None:
    masker = Masker.for_books("masked", tmp_path / "s", None)
    assert masker.mask_field("party", "&&").startswith(ALIAS_PREFIX)


def test_a_party_name_or_pan_inside_a_protected_identifier_is_still_replaced(tmp_path: Path) -> None:
    books = _ghost_books()
    hostile = Voucher(
        guid="v-9",
        date=dt.date(2025, 5, 2),
        vtype="Journal",
        number=f"pay {GHOST} PAN AAACG1234F",
        narration="",
        entries=books.vouchers[0].entries,
    )
    books = Books(
        company=books.company, groups=(), ledgers=books.ledgers, vouchers=(*books.vouchers, hostile)
    )
    masker = Masker.for_books("masked", tmp_path / "s", books)
    out = masker.mask_result(Draft(evidence=(), voucher=hostile.number, args={}, note=""))["voucher"]
    assert "ghost" not in out.casefold() and "AAACG1234F" not in out
