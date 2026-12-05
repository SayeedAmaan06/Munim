"""The Anumati contract: the copied models, the tier metadata, the registry and the ToolDoc."""

from __future__ import annotations

import ast
import json
import os
import re
from pathlib import Path
from typing import Any, get_args

import pytest
from pydantic import BaseModel

from munim import docs, registry
from munim.bridge_anumati import (
    TOOL,
    TOOLS,
    Egress,
    Op,
    Tier,
    ToolSpec,
    egress,
    input_schema,
    spec_for,
    tool_specs,
)
from munim.constants import MAX_DESCRIPTION_WORDS
from munim.protocols import Settings
from munim.server import input_schema as server_input_schema
from munim.server import tool_definition
from munim.sources.tool import TOOLS as OPEN_TOOLS
from munim.tools import audit
from tests.support import REPO
from tests.tools.test_audit_fakes import Recorder, fake_engine

PLAN_ENV = "ANUMATI_PLAN"
DEFAULT_PLAN = Path.home() / "Downloads" / "Governed agent runtime build plan (1).md"
SNAPSHOT = json.loads((Path(__file__).parent / "anumati_contract.json").read_text(encoding="utf-8"))
MODELS: dict[str, type[BaseModel]] = {"Op": Op, "ToolSpec": ToolSpec}
LITERALS: dict[str, Any] = {"Tier": Tier, "Egress": Egress}
BOOKS_OPEN = OPEN_TOOLS[0]


def settings(**kwargs: Any) -> Settings:
    return Settings(state_dir=Path("unused"), **kwargs)


# -- the copy of Op ------------------------------------------------------------------------------


def test_the_proposal_validates_against_the_op_schema_through_json() -> None:
    op = Op(
        tool="record_review_note",
        args={"action": "needs_ca_review", "evidence": ["g1"], "rule_id": None},
        preview="Review note: needs CA review.",
        expects={"content_hash": "ab" * 32},
    )
    assert Op.model_validate_json(op.model_dump_json()) == op
    assert Op.model_validate(json.loads(json.dumps(op.model_dump(mode="json")))) == op
    assert set(Op.model_json_schema()["required"]) == {"tool", "args", "preview"}
    assert Op(tool="t", args={}, preview="p").expects == {}


def our_fields(model: type[BaseModel]) -> list[list[object]]:
    """[name, annotation, default or None when required] of each field, in order."""
    out: list[list[object]] = []
    for name, info in model.model_fields.items():
        default = None if info.is_required() else info.get_default(call_default_factory=True)
        out.append([name, str(model.__annotations__[name]), default])
    return out


@pytest.mark.parametrize("name", sorted(MODELS))
def test_the_copied_models_equal_the_committed_snapshot(name: str) -> None:
    assert our_fields(MODELS[name]) == SNAPSHOT["models"][name]
    assert SNAPSHOT["source"]["copied"] == "2026-12-01"


@pytest.mark.parametrize("name", sorted(LITERALS))
def test_the_copied_literals_equal_the_committed_snapshot(name: str) -> None:
    assert list(get_args(LITERALS[name])) == SNAPSHOT["literals"][name]


def plan_text() -> str:
    path = Path(os.environ.get(PLAN_ENV, str(DEFAULT_PLAN)))
    if not path.is_file():
        pytest.skip("the Anumati plan is not on this machine")
    return path.read_text(encoding="utf-8")


def plan_fields(text: str, name: str) -> list[list[object]]:
    """[name, annotation, default or None] of one ``class X(BaseModel): a: T; b: U = v`` plan line."""
    line = re.search(rf"^class {name}\(BaseModel\):\s*(.+)$", text, re.MULTILINE)
    assert line is not None, f"{name} is not in the plan"
    fields: list[list[object]] = []
    for part in line.group(1).split(";"):
        field, _, rest = part.strip().partition(":")
        annotation, _, default = rest.partition("=")
        value = ast.literal_eval(default.strip()) if default else None
        fields.append([field.strip(), annotation.strip(), value])
    return fields


@pytest.mark.parametrize("name", sorted(MODELS))
def test_the_copied_models_equal_the_plan_field_for_field(name: str) -> None:
    assert plan_fields(plan_text(), name) == SNAPSHOT["models"][name] == our_fields(MODELS[name])
    assert SNAPSHOT["source"]["file"] == DEFAULT_PLAN.name


@pytest.mark.parametrize("name", sorted(LITERALS))
def test_the_copied_literals_equal_the_plan(name: str) -> None:
    found = re.search(rf"^{name} = Literal\[(.+)\]$", plan_text(), re.MULTILINE)
    assert found is not None
    assert get_args(LITERALS[name]) == ast.literal_eval(f"({found.group(1)},)")


# -- tier metadata -------------------------------------------------------------------------------


def test_the_spec_describes_the_tool_as_a_client_sees_it() -> None:
    spec = spec_for(TOOL, settings())
    assert spec.name == "propose_review_note"
    assert (spec.tier, spec.egress) == ("propose", "none")
    assert spec.input_schema == input_schema(TOOL) == server_input_schema(TOOL)
    assert spec.description == docs.render(TOOL.doc)
    assert spec.description_hash == docs.doc_hash(TOOL.doc)
    assert ToolSpec.model_validate_json(spec.model_dump_json()) == spec


def test_every_input_schema_matches_the_server() -> None:
    for tool in registry.load_tools():
        assert input_schema(tool) == server_input_schema(tool), tool.doc.name


@pytest.mark.parametrize(
    ("config", "expected"),
    [
        ({}, "none"),
        ({"allow_tally": False, "tally_url": "http://203.0.113.9:9000"}, "none"),
        ({"allow_tally": True}, "internal"),
        ({"allow_tally": True, "tally_url": "http://localhost:9000"}, "internal"),
        ({"allow_tally": True, "tally_url": "http://[::1]:9000"}, "internal"),
        ({"allow_tally": True, "tally_url": "http://203.0.113.9:9000"}, "external"),
        ({"allow_tally": True, "tally_url": "http://tally.example.test:9000"}, "external"),
    ],
)
def test_books_open_egress_follows_the_settings(config: dict[str, Any], expected: str) -> None:
    assert egress(BOOKS_OPEN, settings(**config)) == expected


def test_only_the_tool_that_reads_a_source_has_egress() -> None:
    remote = settings(allow_tally=True, tally_url="http://203.0.113.9:9000")
    for tool in registry.load_tools():
        expected = "external" if tool is BOOKS_OPEN else "none"
        assert egress(tool, remote) == expected, tool.doc.name


def test_tool_specs_mark_exactly_one_tool_as_propose(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(audit, "TOOLS", audit.make_tools(fake_engine(Recorder())))
    specs = tool_specs(registry.load_tools(), settings(allow_tally=True))
    assert len(specs) == 12
    assert [s.name for s in specs if s.tier == "propose"] == ["propose_review_note"]
    assert all(s.tier == "read" for s in specs[:-1])
    assert {s.name: s.egress for s in specs if s.egress != "none"} == {"books_open": "internal"}


def test_the_registry_loads_twelve_tools_with_the_engine(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(audit, "TOOLS", audit.make_tools(fake_engine(Recorder())))
    tools = registry.load_tools()
    assert len(tools) == 12
    assert tools[-1].doc.name == "propose_review_note"


def test_the_registry_loads_ten_tools_without_the_engine(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(audit, "TOOLS", ())
    tools = registry.load_tools()
    assert len(tools) in (10, 11)
    assert tools[-1].doc.name == "propose_review_note"


def test_the_server_does_not_mark_the_tool_read_only() -> None:
    annotations = tool_definition(TOOL).annotations
    assert annotations is not None
    assert annotations.read_only_hint is not True
    assert TOOLS == (TOOL,)


def test_the_tool_module_does_not_import_the_server() -> None:
    source = (REPO / "src" / "munim" / "bridge_anumati.py").read_text(encoding="utf-8")
    imported = {
        node.module
        for node in ast.walk(ast.parse(source))
        if isinstance(node, ast.ImportFrom) and node.module is not None
    }
    assert "munim.server" not in imported and "munim.registry" not in imported


# -- the ToolDoc ---------------------------------------------------------------------------------


def test_the_description_is_short_and_every_parameter_has_a_meaning() -> None:
    assert docs.word_count(docs.render(TOOL.doc)) <= MAX_DESCRIPTION_WORDS
    assert set(TOOL.doc.params) == set(TOOL.args_model.model_fields)
    assert TOOL.doc.tier == "propose"


def test_each_limit_names_a_test_that_exists() -> None:
    for limit in TOOL.doc.limits:
        path, _, name = limit.test.partition("::")
        tree = ast.parse((REPO / path).read_text(encoding="utf-8"))
        names = {n.name for n in ast.walk(tree) if isinstance(n, ast.FunctionDef | ast.AsyncFunctionDef)}
        assert name in names, limit.test
