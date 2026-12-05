"""for_approver: Anumati's committer turns a masked-mode proposal back into real names."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from mcp import Client

from munim.bridge_anumati import NOTE_MAX, Op, for_approver
from munim.constants import PROTOCOL_REVISION
from munim.errors import BAD_INPUT, NOT_FOUND, STALE_HANDLE, UNKNOWN_HANDLE, MunimError
from munim.privacy import KEY_FILE
from munim.protocols import Settings
from munim.server import build_server
from tests.support import ACME, ACME_COMPANY, ACME_FY, FIXTURES, acme_books

PARTY = "ABC Contractors"


def fake(alias: str, kind: str) -> str:
    """An alias of the right shape that no value has."""
    return f"MNM-{kind}-" + "0" * len(alias.rsplit("-", maxsplit=1)[-1])


def settings(state: Path, privacy: Any) -> Settings:
    return Settings(state_dir=state, books_roots=(FIXTURES,), privacy=privacy)


async def propose_through_server(state: Path, privacy: str, company: str = ACME_COMPANY) -> dict[str, Any]:
    """books_open then propose_review_note on the real server, as a client sees the result."""
    books = acme_books()
    guids = [v.guid for v in books.vouchers if any(e.ledger == PARTY for e in v.entries)][:2]
    async with Client(build_server(settings(state, privacy)), mode=PROTOCOL_REVISION) as client:
        opened = await client.call_tool(
            "books_open",
            {"source": "files", "path": str(ACME), "company": company, "financial_year": ACME_FY},
        )
        assert not opened.is_error, opened.structured_content
        assert opened.structured_content is not None
        args = {"handle": opened.structured_content["handle"], "source_tool": "tds_exceptions"}
        args |= {"kind": "no_deduction", "rule_id": "C1", "party": PARTY, "financial_year": ACME_FY}
        args |= {"evidence": guids, "action": "raise_with_client", "note": "ignored by the Op"}
        result = await client.call_tool("propose_review_note", args)
    assert not result.is_error, result.structured_content
    assert result.structured_content is not None
    return result.structured_content


@pytest.fixture
async def ops(tmp_path: Path) -> tuple[Settings, Op, Op, str]:
    """(settings, the Op in masked mode, the Op in full mode, the party's alias), one state dir."""
    state = tmp_path / "state"
    masked = await propose_through_server(state, "masked")
    full = await propose_through_server(state, "full")
    alias = masked["proposal"]["party"]
    assert alias.startswith("MNM-P-")
    assert alias in masked["op"]["preview"] and PARTY not in str(masked)
    return settings(state, "masked"), Op.model_validate(masked["op"]), Op.model_validate(full["op"]), alias


async def test_a_masked_proposal_translates_to_exactly_the_full_mode_op(
    ops: tuple[Settings, Op, Op, str],
) -> None:
    config, masked, full, alias = ops
    assert for_approver(masked, config) == full
    assert for_approver(full, config) == full
    approved = for_approver(masked, config, note=f"{alias} agreed to revise the bill")
    assert approved == for_approver(full, config, note=f"{PARTY} agreed to revise the bill")
    assert approved.args["note"] == f"{PARTY} agreed to revise the bill"
    assert approved.args["party"] == PARTY and approved.args["company"] == ACME_COMPANY
    assert approved.preview.endswith(f'Note: "{PARTY} agreed to revise the bill"')
    assert "MNM-" not in approved.model_dump_json()


async def test_an_op_for_other_books_is_refused(ops: tuple[Settings, Op, Op, str]) -> None:
    config, masked, _, _ = ops
    other = masked.model_copy(update={"expects": {"content_hash": "0" * 64}})
    with pytest.raises(MunimError) as caught:
        for_approver(other, config)
    assert caught.value.code == STALE_HANDLE


async def test_an_unknown_alias_is_refused_never_half_translated(ops: tuple[Settings, Op, Op, str]) -> None:
    config, masked, _, alias = ops
    forged = masked.model_copy(update={"args": {**masked.args, "party": fake(alias, "P")}})
    with pytest.raises(MunimError) as caught:
        for_approver(forged, config)
    assert caught.value.code == NOT_FOUND
    with pytest.raises(MunimError):
        for_approver(masked, config, note=f"{alias} and {fake(alias, 'A')}")


async def test_a_gone_snapshot_or_key_is_refused(ops: tuple[Settings, Op, Op, str]) -> None:
    config, masked, full, _ = ops
    (config.state_dir / KEY_FILE).unlink()
    with pytest.raises(MunimError) as caught:
        for_approver(masked, config)
    assert caught.value.code == NOT_FOUND
    assert not (config.state_dir / KEY_FILE).exists()  # never recreated
    assert for_approver(full, config) == full  # no alias, no key needed
    gone = full.model_copy(update={"args": {**full.args, "snapshot_handle": "bk1-2025-26-" + "0" * 40}})
    with pytest.raises(MunimError) as caught:
        for_approver(gone, config)
    assert caught.value.code == UNKNOWN_HANDLE


@pytest.mark.parametrize(
    "change",
    [
        {"tool": "delete_everything"},
        {"expects": {}},
        {"args": {"snapshot_handle": 7}},
    ],
)
async def test_something_that_is_not_a_review_note_proposal_is_refused(
    ops: tuple[Settings, Op, Op, str], change: dict[str, Any]
) -> None:
    config, _, full, _ = ops
    with pytest.raises(MunimError) as caught:
        for_approver(full.model_copy(update=change), config)
    assert caught.value.code in (BAD_INPUT, UNKNOWN_HANDLE)


async def test_a_bad_shape_or_another_company_is_refused(ops: tuple[Settings, Op, Op, str]) -> None:
    config, _, full, _ = ops
    with pytest.raises(MunimError) as caught:
        for_approver(full, config, note="x" * (NOTE_MAX + 1))
    assert caught.value.code == BAD_INPUT
    with pytest.raises(MunimError) as caught:
        for_approver(full.model_copy(update={"args": {**full.args, "action": "approve_all"}}), config)
    assert caught.value.code == BAD_INPUT
    with pytest.raises(MunimError) as caught:
        for_approver(full.model_copy(update={"args": {**full.args, "company": "Other Co"}}), config)
    assert caught.value.code == STALE_HANDLE
    with pytest.raises(MunimError) as caught:
        for_approver(full.model_copy(update={"args": {**full.args, "evidence": ["forged-guid"]}}), config)
    assert caught.value.code == NOT_FOUND


@pytest.mark.parametrize("company", [ACME_COMPANY, "acme"])
async def test_masked_evidence_guids_are_exactly_guids_of_the_snapshot(tmp_path: Path, company: str) -> None:
    """A company named "acme" is a substring of every ACME guid ("acme-guid-0003")."""
    found = await propose_through_server(tmp_path / "state", "masked", company)
    guids = {v.guid for v in acme_books().vouchers}
    for where, evidence in (("proposal", found["proposal"]), ("op.args", found["op"]["args"])):
        assert evidence["evidence"] and all(g in guids for g in evidence["evidence"]), where
    assert found["op"]["args"]["snapshot_handle"] == found["proposal"]["snapshot_handle"]
    assert found["proposal"]["snapshot_handle"].startswith("bk")
