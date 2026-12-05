"""Tests for scripts/check_public_api.py, run against fake ``munim`` modules."""

from __future__ import annotations

import argparse
import enum
import importlib.metadata
import importlib.util
import json
import sys
from collections.abc import Callable
from pathlib import Path
from types import ModuleType, SimpleNamespace
from typing import Any, Literal

import pytest

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "scripts" / "check_public_api.py"
LOCK = ROOT / "docs" / "public-api.lock.json"
TWELVE_TOOLS = [
    "books_open",
    "ledger_search",
    "ledger_statement",
    "voucher_get",
    "trial_balance",
    "vendor_payments",
    "gstin_validate",
    "gstr2b_reconcile",
    "hsn_summary",
    "tds_exceptions",
    "tds_disallowance",
    "propose_review_note",
]


def _load_script() -> Any:
    spec = importlib.util.spec_from_file_location("check_public_api", SCRIPT)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules["check_public_api"] = module
    spec.loader.exec_module(module)
    return module


api = _load_script()


class _Field:
    def __init__(self, *, required: bool, default: object = None) -> None:
        self._required = required
        self.default = default

    def is_required(self) -> bool:
        return self._required


def _model(name: str, module: str, **fields: _Field) -> type:
    cls = type(name, (), {"model_fields": fields})
    cls.__module__ = module
    return cls


class _Privacy(enum.Enum):
    MASKED = "masked"
    FULL = "full"


def _fake_modules(*, tools: object = None) -> dict[str, ModuleType]:
    models = ModuleType("munim.models")
    models.Snapshot = _model(  # type: ignore[attr-defined]
        "Snapshot",
        "munim.models",
        handle=_Field(required=True),
        schema_version=_Field(required=False, default=1),
    )
    models.Evidence = _model(  # type: ignore[attr-defined]
        "Evidence", "munim.models", voucher_guid=_Field(required=True)
    )
    models.Literal = Literal  # type: ignore[attr-defined]  # imported, not exported
    models.annotations = __import__("__future__").annotations  # type: ignore[attr-defined]
    models.Path = Path  # type: ignore[attr-defined]  # an imported class
    models.json = json  # type: ignore[attr-defined]  # an imported module
    models.Mode = Literal["masked", "full"]  # type: ignore[attr-defined]
    models._private = 1  # type: ignore[attr-defined]
    constants = ModuleType("munim.constants")
    constants.PRODUCT_NAME = "Munim"  # type: ignore[attr-defined]
    constants.STATE_DIR = Path(".munim")  # type: ignore[attr-defined]
    constants.PAGE_SIZE = 50  # type: ignore[attr-defined]
    constants.TOOL_ORDER = (  # type: ignore[attr-defined]
        tuple(TWELVE_TOOLS) if tools is None else tools
    )
    constants.Privacy = _Privacy  # type: ignore[attr-defined]
    _Privacy.__module__ = "munim.constants"
    return {"munim.models": models, "munim.constants": constants}


def _importer(modules: dict[str, ModuleType]) -> Callable[[str], ModuleType]:
    def import_module(name: str) -> ModuleType:
        if name not in modules:
            raise ModuleNotFoundError(f"No module named {name!r}")
        return modules[name]

    return import_module


def _probe(tmp_path: Path, modules: dict[str, ModuleType] | None = None, **kw: Any) -> Any:
    found = _fake_modules() if modules is None else modules
    # The fake modules have no munim.cli or munim.lint; a test that wants them passes them.
    kw.setdefault("cli_parser_at", None)
    kw.setdefault("export_modules", ("munim.models", "munim.constants"))
    return api.Probe(import_module=_importer(found), root=tmp_path, **kw)


def test_the_cli_parser_is_read_from_munim_cli() -> None:
    assert api.CLI_PARSER_AT == "munim.cli:cli_parser"
    assert api.Probe().cli_parser_at == "munim.cli:cli_parser"


def test_the_real_cli_parser_records_every_public_flag() -> None:
    surface = api.compute_surface(api.Probe())

    flags = set(surface["cli"])
    for flag in ("--transport", "--books-root", "--allow-tally", "--tally-url", "--privacy", "--state-dir"):
        assert flag in flags
    assert surface["cli"]["--privacy"] == {"default": "'masked'", "required": False}


def test_the_lint_module_is_public_surface() -> None:
    assert "munim.lint" in api.EXPORT_MODULES
    surface = api.compute_surface(api.Probe())
    assert {"lint_tools", "write_lock", "check_lock"} <= set(surface["exports"]["munim.lint"])


def test_the_registry_entry_name_and_package_arguments_are_locked(tmp_path: Path) -> None:
    entry = {
        "$schema": "https://example.org/server.schema.json",
        "name": "io.github.Owner/server",
        "packages": [{"packageArguments": [{"name": "--books-root"}, {"name": "--privacy"}]}],
    }
    (tmp_path / "server.json").write_text(json.dumps(entry), encoding="utf-8")

    surface = api.compute_surface(_probe(tmp_path))

    assert surface["formats"]["server.json entry"] == {
        "name": "io.github.Owner/server",
        "packageArguments": ["--books-root", "--privacy"],
    }


def test_the_registry_entry_is_absent_without_server_json(tmp_path: Path) -> None:
    assert api.registry_entry(tmp_path) == api.ABSENT


def test_surface_has_four_parts_read_from_fake_modules(tmp_path: Path) -> None:
    (tmp_path / "tools.lock").write_text('{"schema_version": 1}', encoding="utf-8")

    surface = api.compute_surface(_probe(tmp_path, cli_parser_at=None))

    assert surface["tools"] == TWELVE_TOOLS
    assert surface["cli"] == api.NOT_SET
    assert surface["formats"] == {
        "Snapshot.schema_version": 1,
        "tools.lock": 1,
        "server.json": api.ABSENT,
        "server.json entry": api.ABSENT,
    }
    models = surface["exports"]["munim.models"]
    assert sorted(models) == ["Evidence", "Mode", "Snapshot"]
    assert models["Snapshot"] == {
        "kind": "model",
        "fields": {"handle": "required", "schema_version": "optional"},
    }
    assert models["Mode"] == {"kind": "alias", "text": "Literal['masked', 'full']"}
    constants = surface["exports"]["munim.constants"]
    assert constants["STATE_DIR"] == {"kind": "constant", "value": ".munim"}
    assert constants["TOOL_ORDER"]["value"] == TWELVE_TOOLS
    assert constants["Privacy"] == {
        "kind": "enum",
        "members": {"MASKED": "masked", "FULL": "full"},
    }


def test_dunder_all_decides_the_exported_names() -> None:
    module = ModuleType("munim.constants")
    module.__all__ = ["B", "A"]  # type: ignore[attr-defined]
    module.A = 1  # type: ignore[attr-defined]
    module.B = 2  # type: ignore[attr-defined]
    module.C = 3  # type: ignore[attr-defined]

    assert api.exported_names(module) == ["A", "B"]


def test_functions_and_other_values_are_described() -> None:
    def load(path: str, *, strict: bool = False) -> None:
        del path, strict

    assert api.describe(load) == {
        "kind": "function",
        "parameters": ["positional_or_keyword:path", "keyword_only:strict"],
    }
    assert api.describe(object()) == {"kind": "value", "type": "object"}
    assert api.describe(ValueError) == {"kind": "class"}
    assert api.describe(frozenset({"b", "a"})) == {
        "kind": "constant",
        "value": ["a", "b"],
    }


@pytest.mark.parametrize(
    "tools",
    [
        [SimpleNamespace(name=n) for n in TWELVE_TOOLS],
        [SimpleNamespace(doc=SimpleNamespace(name=n)) for n in TWELVE_TOOLS],
    ],
)
def test_tool_values_give_their_names(tools: object) -> None:
    assert api.tool_names(tools) == TWELVE_TOOLS


@pytest.mark.parametrize(
    ("tools", "message"),
    [
        ("books_open", "must be a sequence"),
        (["books_open", "books_open"], "appear twice: books_open"),
        ([42], "no .name or .doc.name"),
    ],
)
def test_bad_tool_lists_are_refused(tools: object, message: str) -> None:
    with pytest.raises(api.SurfaceError, match=message):
        api.tool_names(tools)


def test_missing_module_names_the_module(tmp_path: Path) -> None:
    modules = _fake_modules()
    del modules["munim.constants"]

    with pytest.raises(api.SurfaceError, match=r"cannot import munim\.constants"):
        api.compute_surface(_probe(tmp_path, modules))


def test_missing_attribute_names_the_attribute(tmp_path: Path) -> None:
    modules = _fake_modules()
    del modules["munim.constants"].TOOL_ORDER

    with pytest.raises(api.SurfaceError, match="has no attribute 'TOOL_ORDER'"):
        api.compute_surface(_probe(tmp_path, modules))


def test_snapshot_must_stay_versioned(tmp_path: Path) -> None:
    modules = _fake_modules()
    modules["munim.models"].Snapshot = _model(  # type: ignore[attr-defined]
        "Snapshot", "munim.models", handle=_Field(required=True)
    )

    with pytest.raises(api.SurfaceError, match="no schema_version field"):
        api.compute_surface(_probe(tmp_path, modules))


@pytest.mark.parametrize(
    ("text", "message"),
    [("not json", "not valid JSON"), ('{"name": "x"}', "no top-level '\\$schema'")],
)
def test_format_files_must_be_versioned_json(tmp_path: Path, text: str, message: str) -> None:
    (tmp_path / "server.json").write_text(text, encoding="utf-8")

    with pytest.raises(api.SurfaceError, match=message):
        api.file_version(tmp_path, "server.json", "$schema")


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="munim-mcp")
    parser.add_argument("--transport", default="stdio")
    parser.add_argument("--state-dir", type=Path, default=Path(".munim"))
    parser.add_argument("--source", required=True)
    sub = parser.add_subparsers(dest="command")
    sub.add_parser("serve").add_argument("--port", type=int, default=0)
    return parser


def test_cli_is_read_once_its_place_is_set(tmp_path: Path) -> None:
    modules = _fake_modules()
    cli_module = ModuleType("munim.cli")
    cli_module.build_parser = _parser  # type: ignore[attr-defined]
    modules["munim.cli"] = cli_module

    probe = _probe(tmp_path, modules, cli_parser_at="munim.cli:build_parser")
    surface = api.compute_surface(probe)

    assert surface["cli"]["--transport"] == {"default": "'stdio'", "required": False}


def test_cli_surface_of_an_argparse_parser() -> None:
    cli = api.cli_surface(_parser())

    assert cli["--state-dir"] == {"default": "'.munim'", "required": False}
    assert cli["--source"] == {"default": "None", "required": True}
    assert cli["command"]["subcommands"]["serve"]["--port"] == {
        "default": "0",
        "required": False,
    }


def test_cli_surface_of_a_click_like_command() -> None:
    param = SimpleNamespace(opts=["--mode"], secondary_opts=[], required=False, default="masked")
    required = SimpleNamespace(opts=["--books"], secondary_opts=[], required=True, default=None)

    cli = api.cli_surface(SimpleNamespace(params=[param, required]))

    assert cli == {
        "--books": {"default": None, "required": True},
        "--mode": {"default": "'masked'", "required": False},
    }


def test_cli_without_a_parser_is_refused() -> None:
    with pytest.raises(api.SurfaceError, match="did not return"):
        api.cli_surface(object())


def test_unstable_cli_default_is_refused() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--x", default=object())

    with pytest.raises(api.SurfaceError, match="no stable text"):
        api.cli_surface(parser)


SURFACE: dict[str, Any] = {
    "exports": {"munim.models": {"Finding": {"kind": "class"}}},
    "tools": TWELVE_TOOLS,
}


def test_unchanged_surface_at_same_version_is_clean() -> None:
    assert api.check_lock({"munim_version": "0.1.0", "surface": SURFACE}, SURFACE, "0.1.0") == []


def test_removed_name_without_a_bump_fails_with_a_clear_message() -> None:
    lock = {"munim_version": "0.1.0", "surface": SURFACE}
    head = {"exports": {"munim.models": {}}, "tools": TWELVE_TOOLS}

    problems = api.check_lock(lock, head, "0.1.0")

    assert "Bump the version" in problems[0]
    assert problems[1:] == ["removed exports.munim.models.Finding"]


def test_reordered_tools_are_a_change() -> None:
    lock = {"munim_version": "0.1.0", "surface": SURFACE}
    head = {**SURFACE, "tools": list(reversed(TWELVE_TOOLS))}

    problems = api.check_lock(lock, head, "0.1.0")

    assert problems[1].startswith('changed tools: was ["books_open"')


def test_change_with_a_bump_asks_to_regenerate() -> None:
    lock = {"munim_version": "0.1.0", "surface": SURFACE}
    head = {**SURFACE, "cli": "set in Wave 1"}

    problems = api.check_lock(lock, head, "0.2.0a1")

    assert "the version is now 0.2.0a1" in problems[0]
    assert problems[1:] == ["added cli"]


def test_version_moved_without_a_change_asks_to_regenerate() -> None:
    problems = api.check_lock({"munim_version": "0.1.0", "surface": SURFACE}, SURFACE, "0.1.1")

    assert problems == [
        "munim-mcp is 0.1.1 but the lock records 0.1.0; "
        "run `uv run python scripts/check_public_api.py --write`."
    ]


def test_lock_never_generated_says_so() -> None:
    assert "has not been generated" in api.check_lock({}, SURFACE, "0.1.0")[0]


def test_versions_order_pre_releases_before_finals() -> None:
    keys = [api.version_key(v) for v in ("0.1.0a1", "0.1.0b2", "0.1.0rc1", "0.1.0", "0.1.1")]

    assert keys == sorted(keys)
    with pytest.raises(api.SurfaceError, match="unsupported version"):
        api.version_key("0.1")


def test_render_lock_is_sorted_json_with_a_final_newline() -> None:
    text = api.render_lock({"tools": ["a"], "cli": "x"}, "0.1.0")

    assert text.endswith("}\n")
    assert text.index('"cli"') < text.index('"tools"')
    assert json.loads(text)["munim_version"] == "0.1.0"


def test_write_then_check_round_trip(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    lock = tmp_path / "lock.json"
    probe = _probe(tmp_path)
    args = ["--lock", str(lock)]

    assert api.main(["--write", *args], probe=probe, version_of=lambda _: "0.1.0") == 0
    assert api.main(["--check", *args], probe=probe, version_of=lambda _: "0.1.0") == 0

    changed = _fake_modules(tools=TWELVE_TOOLS[:-1])
    other = _probe(tmp_path, changed)
    assert api.main(["--check", *args], probe=other, version_of=lambda _: "0.1.0") == 1
    assert "changed tools" in capsys.readouterr().err


def test_unreadable_surface_exits_2(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    probe = _probe(tmp_path, {})
    args = ["--check", "--lock", str(tmp_path / "l.json")]

    code = api.main(args, probe=probe, version_of=lambda _: "0.1.0")

    assert code == 2
    assert "cannot import munim.models" in capsys.readouterr().err


def test_uninstalled_distribution_exits_2(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    def missing(name: str) -> str:
        raise importlib.metadata.PackageNotFoundError(name)

    code = api.main(["--check"], probe=_probe(tmp_path), version_of=missing)

    assert code == 2
    assert "munim-mcp is not installed" in capsys.readouterr().err


def test_lock_file_must_hold_an_object(tmp_path: Path) -> None:
    path = tmp_path / "lock.json"
    path.write_text("[]", encoding="utf-8")

    with pytest.raises(api.SurfaceError, match="JSON object"):
        api.read_lock(path)
    assert api.read_lock(tmp_path / "absent.json") == {}


def test_committed_lock_keeps_the_twelve_tools_in_order() -> None:
    lock = json.loads(LOCK.read_text(encoding="utf-8"))

    assert lock["surface"]["tools"] == TWELVE_TOOLS
