"""The static rules of the description lint, each on a fake tool."""

from __future__ import annotations

from pathlib import Path

import pytest

from munim import lint
from munim.models import Limit
from tests.lint.fakes import LIMIT_FILE, fake_root, make_tool


def _rules(tmp_path: Path, **changes: object) -> list[str]:
    problems = lint.lint_tools((make_tool(**changes),), root=fake_root(tmp_path))
    return [p.rule for p in problems]


def test_a_complete_tool_has_no_problems(tmp_path: Path) -> None:
    assert _rules(tmp_path) == []


def test_missing_purpose_fails(tmp_path: Path) -> None:
    assert _rules(tmp_path, purpose="  ") == ["purpose"]


def test_missing_usage_fails(tmp_path: Path) -> None:
    assert _rules(tmp_path, use_when="") == ["use_when"]


def test_missing_limits_fails(tmp_path: Path) -> None:
    assert _rules(tmp_path, limits=()) == ["limits"]


def test_missing_parameter_meaning_fails(tmp_path: Path) -> None:
    problems = lint.lint_tools((make_tool(params={"handle": "From books_open"}),), root=fake_root(tmp_path))
    assert [(p.tool, p.rule) for p in problems] == [("ledger_search", "param_missing")]
    assert "query" in problems[0].message
    assert problems[0].fix


def test_blank_parameter_meaning_fails(tmp_path: Path) -> None:
    assert _rules(tmp_path, params={"handle": "From books_open", "query": " "}) == ["param_missing"]


def test_documented_parameter_that_does_not_exist_fails(tmp_path: Path) -> None:
    params = {"handle": "From books_open", "query": "Text", "page_size": "Rows"}
    problems = lint.lint_tools((make_tool(params=params),), root=fake_root(tmp_path))
    assert [p.rule for p in problems] == ["param_unknown"]
    assert "page_size" in problems[0].message


def test_description_over_120_words_fails(tmp_path: Path) -> None:
    assert _rules(tmp_path, purpose=" ".join(["word"] * 120)) == ["length"]


def test_description_of_exactly_the_limit_passes(tmp_path: Path) -> None:
    from munim import docs
    from tests.lint.fakes import make_doc

    others = docs.word_count(docs.render(make_doc(purpose="x")))
    assert _rules(tmp_path, purpose=" ".join(["word"] * (120 - others + 1))) == []


def test_missing_title_fails(tmp_path: Path) -> None:
    assert _rules(tmp_path, title=" ") == ["title"]


def test_name_outside_tool_order_fails(tmp_path: Path) -> None:
    assert _rules(tmp_path, name="ledger_find") == ["name"]


def test_tools_out_of_order_fail(tmp_path: Path) -> None:
    root = fake_root(tmp_path)
    tools = (make_tool(name="voucher_get"), make_tool(name="ledger_search"))
    assert [p.rule for p in lint.lint_tools(tools, root=root)] == ["order"]


def test_a_tool_listed_twice_fails(tmp_path: Path) -> None:
    root = fake_root(tmp_path)
    tools = (make_tool(), make_tool())
    assert [p.rule for p in lint.lint_tools(tools, root=root)] == ["order"]


# --- limit test ids -------------------------------------------------------------------------


def _limit(test: str) -> tuple[Limit, ...]:
    return (Limit.model_construct(text="Returns at most 200 rows a call", test=test),)


@pytest.mark.parametrize(
    "test_id",
    [
        f"{LIMIT_FILE}::test_bounded",
        f"{LIMIT_FILE}::test_param",
        f"{LIMIT_FILE}::test_param[1]",
        f"{LIMIT_FILE}::TestGroup::test_inside",
        f"{LIMIT_FILE}::TestGroup::TestInner::test_deep",
    ],
)
def test_a_limit_naming_an_existing_test_passes(tmp_path: Path, test_id: str) -> None:
    assert _rules(tmp_path, limits=_limit(test_id)) == []


@pytest.mark.parametrize(
    "test_id",
    [
        "tests/test_missing.py::test_bounded",
        f"{LIMIT_FILE}::test_nowhere",
        f"{LIMIT_FILE}::TestGroup::test_bounded",
        f"{LIMIT_FILE}::TestNoSuchClass::test_inside",
        f"{LIMIT_FILE}::test_inside",
        "tests/../../outside.py::test_bounded",
        "tests/test_fake_limits.py",
        f"{LIMIT_FILE}::",
        f"{LIMIT_FILE}::helper_not_test",
        f"{LIMIT_FILE}::Helper::test_in_helper",
        f"{LIMIT_FILE}::test_param[zzz]",
        f"{LIMIT_FILE}::test_bounded[1]",
    ],
)
def test_a_limit_naming_a_missing_test_fails(tmp_path: Path, test_id: str) -> None:
    assert _rules(tmp_path, limits=_limit(test_id)) == ["limit_test"]


def test_a_limit_with_blank_text_fails(tmp_path: Path) -> None:
    limits = (Limit.model_construct(text=" ", test=f"{LIMIT_FILE}::test_bounded"),)
    assert _rules(tmp_path, limits=limits) == ["limits"]


def test_a_test_file_that_does_not_parse_fails(tmp_path: Path) -> None:
    root = fake_root(tmp_path)
    (root / "tests" / "test_broken.py").write_text("def (:\n", encoding="utf-8")
    problems = lint.lint_tools((make_tool(limits=_limit("tests/test_broken.py::test_x")),), root=root)
    assert [p.rule for p in problems] == ["limit_test"]
    assert "parse" in problems[0].message


def test_every_problem_names_the_tool_the_rule_and_a_fix(tmp_path: Path) -> None:
    problems = lint.lint_tools(
        (make_tool(purpose="", use_when="", limits=(), params={}),), root=fake_root(tmp_path)
    )
    assert {p.rule for p in problems} == {"purpose", "use_when", "limits", "param_missing"}
    for p in problems:
        assert p.tool == "ledger_search" and p.message and p.fix.endswith(".")
        assert str(p).startswith("ledger_search: ")


def test_a_parametrised_id_that_cannot_be_collected_fails(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(lint, "COLLECT_TIMEOUT_SECONDS", 0.001)
    problems = lint.lint_tools(
        (make_tool(limits=_limit(f"{LIMIT_FILE}::test_param[1]")),), root=fake_root(tmp_path)
    )
    assert [p.rule for p in problems] == ["limit_test"]
    assert "could not be collected" in problems[0].message
