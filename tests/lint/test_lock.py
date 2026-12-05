"""tools.lock: any change to what a model is told fails the check, naming the tool and the part."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from munim import lint, registry
from munim.constants import DISTRIBUTION, PROTOCOL_REVISION, SCHEMA_VERSION, TOOL_ORDER
from munim.lint_lock import LOCK_FIX
from munim.models import Limit
from munim.protocols import Tool
from munim.tools import audit
from tests.lint.fakes import LIMIT_TEST, FakeArgs, FakeResult, make_tool
from tests.support import REPO
from tests.tools.test_audit_fakes import Recorder, fake_engine

AnyTool = Tool[Any, Any]


def _tools() -> tuple[AnyTool, ...]:
    return (make_tool(), make_tool(name="voucher_get", title="Get a voucher"))


def _lock(tmp_path: Path, tools: tuple[AnyTool, ...] | None = None) -> Path:
    path = tmp_path / "tools.lock"
    lint.write_lock(path, _tools() if tools is None else tools)
    return path


def _check(path: Path, first: AnyTool) -> tuple[str, ...]:
    return lint.check_lock(path, (first, _tools()[1])).problems


def _edit(path: Path, change: Any) -> None:
    data = json.loads(path.read_text(encoding="utf-8"))
    change(data)
    path.write_text(json.dumps(data), encoding="utf-8")


def test_a_fresh_lock_checks_clean(tmp_path: Path) -> None:
    result = lint.check_lock(_lock(tmp_path), _tools())
    assert result.problems == () and result.unchecked == ()


def test_the_lock_records_the_product_the_protocol_and_each_tool(tmp_path: Path) -> None:
    data = json.loads(_lock(tmp_path).read_text(encoding="utf-8"))
    assert data["schema_version"] == SCHEMA_VERSION
    assert data["distribution"] == DISTRIBUTION
    assert data["version"] == lint.product_version()
    assert data["protocol_revision"] == PROTOCOL_REVISION
    assert [t["name"] for t in data["tools"]] == ["ledger_search", "voucher_get"]
    entry = data["tools"][0]
    hashes = ("description_sha256", "input_schema_sha256", "output_schema_sha256")
    assert set(entry) == {"name", "title", "tier", "parts", *hashes}
    assert all(len(entry[k]) == 64 for k in hashes)
    assert set(entry["parts"]) == {"purpose", "use_when", "limits", "params"}
    assert len(entry["parts"]["limits"]) == 1 and set(entry["parts"]["params"]) == {"handle", "query"}


def test_the_lock_holds_no_prose_beyond_name_title_and_tier(tmp_path: Path) -> None:
    text = _lock(tmp_path).read_text(encoding="utf-8")
    assert "ledgers whose name" not in text and "200 rows" not in text


def test_the_lock_is_plain_utf8_json_with_lf_line_ends(tmp_path: Path) -> None:
    raw = _lock(tmp_path).read_bytes()
    assert not raw.startswith(b"\xef\xbb\xbf") and b"\r\n" not in raw and raw.endswith(b"}\n")


@pytest.mark.parametrize(
    ("changes", "expected"),
    [
        ({"purpose": "Finds ledgers by name"}, ["purpose changed"]),
        ({"use_when": "Any time"}, ["use_when changed"]),
        ({"title": "Find ledgers"}, ["title changed"]),
        ({"tier": "propose"}, ["tier changed"]),
        ({"limits": (Limit(text="Returns at most 100 rows a call", test=LIMIT_TEST),)}, ["limit 1 changed"]),
        (
            {
                "limits": (
                    Limit(text="Returns at most 200 rows a call", test=LIMIT_TEST),
                    Limit(text="More", test=LIMIT_TEST),
                )
            },
            ["limit 2 added"],
        ),
        (
            {"params": {"handle": "From books_open", "query": "Any text"}},
            ["meaning of query changed", "input schema changed"],
        ),
    ],
)
def test_the_check_names_the_part_that_changed(
    tmp_path: Path, changes: dict[str, Any], expected: list[str]
) -> None:
    problems = _check(_lock(tmp_path), make_tool(**changes))
    assert problems == tuple(f"ledger_search: {e}; {LOCK_FIX}" for e in expected)


def test_changing_a_description_without_the_lock_fails(tmp_path: Path) -> None:
    assert _check(_lock(tmp_path), make_tool(purpose="Finds ledgers by name")) != ()


def test_a_removed_limit_is_named(tmp_path: Path) -> None:
    two = (
        Limit(text="Returns at most 200 rows a call", test=LIMIT_TEST),
        Limit(text="More", test=LIMIT_TEST),
    )
    path = _lock(tmp_path, (make_tool(limits=two), _tools()[1]))
    assert _check(path, make_tool()) == (f"ledger_search: limit 2 removed; {LOCK_FIX}",)


def test_whitespace_a_model_never_sees_does_not_change_the_lock(tmp_path: Path) -> None:
    path = _lock(tmp_path)
    purpose = "Finds  ledgers whose name contains the query, with their group and closing balance "
    assert _check(path, make_tool(purpose=purpose)) == ()


def test_changing_only_a_limit_test_id_keeps_the_hashes(tmp_path: Path) -> None:
    moved = (Limit(text="Returns at most 200 rows a call", test=LIMIT_TEST + "_elsewhere"),)
    assert _check(_lock(tmp_path), make_tool(limits=moved)) == ()


def test_changing_the_output_model_fails(tmp_path: Path) -> None:
    class OtherResult(FakeResult):
        extra: int

    other = Tool(doc=_tools()[0].doc, args_model=FakeArgs, result_model=OtherResult, run=_tools()[0].run)
    assert _check(_lock(tmp_path), other) == (f"ledger_search: output schema changed; {LOCK_FIX}",)


def test_reordering_the_lock_entries_fails(tmp_path: Path) -> None:
    path = _lock(tmp_path)
    _edit(path, lambda d: d["tools"].reverse())
    assert any("order" in p for p in lint.check_lock(path, _tools()).problems)


def test_reordering_the_tools_fails(tmp_path: Path) -> None:
    assert any("order" in p for p in lint.check_lock(_lock(tmp_path), _tools()[::-1]).problems)


def test_a_tool_missing_from_the_lock_fails(tmp_path: Path) -> None:
    path = _lock(tmp_path, _tools()[:1])
    assert lint.check_lock(path, _tools()).problems == (f"voucher_get: not in the lock; {LOCK_FIX}",)


def test_a_changed_version_or_protocol_fails(tmp_path: Path) -> None:
    path = _lock(tmp_path)
    _edit(path, lambda d: d.update(version="9.9.9", protocol_revision="2025-01-01"))
    problems = lint.check_lock(path, _tools()).problems
    assert any(p.startswith("version changed") for p in problems)
    assert any(p.startswith("protocol_revision changed") for p in problems)


def test_a_hand_edit_that_keeps_every_hash_still_fails(tmp_path: Path) -> None:
    path = _lock(tmp_path)
    data = json.loads(path.read_text(encoding="utf-8"))
    path.write_text(json.dumps(data, indent=4), encoding="utf-8", newline="\n")
    [problem] = lint.check_lock(path, _tools()).problems
    assert "byte for byte" in problem and problem.endswith(LOCK_FIX)


def test_crlf_line_ends_fail(tmp_path: Path) -> None:
    path = _lock(tmp_path)
    path.write_bytes(path.read_bytes().replace(b"\n", b"\r\n"))
    assert "byte for byte" in lint.check_lock(path, _tools()).problems[0]


@pytest.mark.parametrize(
    "content",
    [b"", b"{", b"[]", b'{"schema_version": 1, "tools": "x"}', b"\xff\xfe{}", b"\xef\xbb\xbf{}"],
)
def test_an_unreadable_lock_fails_plainly(tmp_path: Path, content: bytes) -> None:
    path = tmp_path / "tools.lock"
    path.write_bytes(content)
    [problem] = lint.check_lock(path, _tools()).problems
    assert problem.startswith("tools.lock is not a valid lock") and problem.endswith(LOCK_FIX)


def test_a_damaged_entry_fails_plainly(tmp_path: Path) -> None:
    path = _lock(tmp_path)
    _edit(path, lambda d: d["tools"][0]["parts"].update(limits=["short"]))
    [problem] = lint.check_lock(path, _tools()).problems
    assert "a tool entry is damaged" in problem


def test_writing_over_a_damaged_lock_refuses(tmp_path: Path) -> None:
    path = tmp_path / "tools.lock"
    path.write_bytes(b"{")
    with pytest.raises(lint.LockFormatError):
        lint.write_lock(path, _tools())


def test_a_missing_lock_fails_plainly(tmp_path: Path) -> None:
    [problem] = lint.check_lock(tmp_path / "tools.lock", _tools()).problems
    assert problem.startswith("tools.lock is missing")


# --- optional tools ----------------------------------------------------------------------------


def test_an_absent_tool_keeps_its_entry_and_is_not_checked(tmp_path: Path) -> None:
    result = lint.check_lock(_lock(tmp_path), _tools()[:1])
    assert result.problems == ()
    assert result.unchecked == ("voucher_get",)


def test_writing_the_lock_without_a_tool_keeps_its_old_entry(tmp_path: Path) -> None:
    path = _lock(tmp_path)
    before = json.loads(path.read_text(encoding="utf-8"))["tools"][1]
    lint.write_lock(path, _tools()[:1])
    after = json.loads(path.read_text(encoding="utf-8"))["tools"]
    assert [t["name"] for t in after] == ["ledger_search", "voucher_get"]
    assert after[1] == before


def test_a_lock_entry_for_a_tool_outside_tool_order_fails(tmp_path: Path) -> None:
    path = _lock(tmp_path)
    _edit(path, lambda d: d["tools"].append({**d["tools"][0], "name": "ledger_find"}))
    assert f"ledger_find: not in TOOL_ORDER; {LOCK_FIX} --prune" in lint.check_lock(path, _tools()).problems


def test_the_catalogue_is_the_same_with_and_without_the_engine(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(audit, "TOOLS", ())
    without = lint.catalogue()
    monkeypatch.setattr(audit, "TOOLS", audit.make_tools(fake_engine(Recorder())))
    with_engine = lint.catalogue()
    audit_names = {"tds_exceptions", "tds_disallowance"}
    assert {t.doc.name for t in registry.load_tools()} >= audit_names
    assert [t.doc.name for t in with_engine] == [t.doc.name for t in without]
    assert lint.lock_entries(with_engine) == lint.lock_entries(without)
    assert lint.render_report(with_engine) == lint.render_report(without)


def test_the_catalogue_holds_the_registry_tools_in_tool_order() -> None:
    names = [t.doc.name for t in lint.catalogue()]
    assert names == [n for n in TOOL_ORDER if n in names]
    assert {t.doc.name for t in registry.load_tools()} <= set(names)


# --- the committed lock ------------------------------------------------------------------------


def test_the_committed_lock_matches_the_tools() -> None:
    result = lint.check_lock(REPO / "tools.lock")
    assert result.problems == (), "\n".join(result.problems)


def test_prune_drops_the_entry_of_an_absent_tool(tmp_path: Path) -> None:
    path = _lock(tmp_path)
    assert lint.write_lock(path, _tools()[:1], prune=True) == 1
    assert [t["name"] for t in json.loads(path.read_text(encoding="utf-8"))["tools"]] == ["ledger_search"]


def test_an_entry_outside_tool_order_is_kept_until_pruned(tmp_path: Path) -> None:
    path = _lock(tmp_path)
    _edit(path, lambda d: d["tools"].append({**d["tools"][0], "name": "ledger_find"}))
    lint.write_lock(path, _tools())
    assert "ledger_find" in path.read_text(encoding="utf-8")
    assert f"ledger_find: not in TOOL_ORDER; {LOCK_FIX} --prune" in lint.check_lock(path, _tools()).problems
    lint.write_lock(path, _tools(), prune=True)
    assert "ledger_find" not in path.read_text(encoding="utf-8")
    assert lint.check_lock(path, _tools()).problems == ()
