"""server.json, the MCP Registry entry, against the registry's published schema and its rules."""

from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path
from typing import Any

import jsonschema

from munim.constants import DISTRIBUTION
from tests.packaging.helpers import ROOT, SERVER_NAME, project_version

DATA = Path(__file__).parent / "data"


def _load(path: Path) -> Any:
    with path.open(encoding="utf-8") as fh:
        return json.load(fh)


def _server() -> dict[str, Any]:
    data = _load(ROOT / "server.json")
    assert isinstance(data, dict)
    return data


def test_server_json_validates_against_the_registry_schema() -> None:
    schema = _load(DATA / "server.schema.json")
    jsonschema.Draft7Validator.check_schema(schema)

    errors = sorted(jsonschema.Draft7Validator(schema).iter_errors(_server()), key=str)

    assert not errors, "\n".join(f"{list(e.absolute_path)}: {e.message}" for e in errors)


def test_the_vendored_schema_is_the_one_server_json_names_and_is_unchanged() -> None:
    schema_path = DATA / "server.schema.json"
    source = (DATA / "SOURCE.txt").read_text(encoding="utf-8")
    recorded = re.search(r"SHA-256:\s+([0-9a-f]{64})", source)

    assert recorded is not None
    assert hashlib.sha256(schema_path.read_bytes()).hexdigest() == recorded.group(1)
    assert _server()["$schema"] == _load(schema_path)["$id"]
    assert _server()["$schema"] in source


def test_name_is_in_the_owners_github_namespace_with_the_logins_exact_case() -> None:
    """The registry grants GitHub publishers `io.github.<login>/*` and compares case-sensitively."""
    assert _server()["name"] == SERVER_NAME
    assert SERVER_NAME.startswith("io.github.SayeedAmaan06/")


def test_the_readme_carries_the_ownership_marker_for_pypi() -> None:
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    assert f"<!-- mcp-name: {SERVER_NAME} -->" in readme


def test_versions_and_package_match_the_distribution() -> None:
    server = _server()
    (package,) = server["packages"]

    assert server["version"] == package["version"] == project_version()
    assert package["registryType"] == "pypi"
    assert package["registryBaseUrl"] == "https://pypi.org"
    assert package["identifier"] == DISTRIBUTION
    assert package["transport"] == {"type": "stdio"}


def test_package_arguments_are_real_flags_of_the_command() -> None:
    from munim.cli import cli_parser

    flags = {opt for action in cli_parser()._actions for opt in action.option_strings}
    (package,) = _server()["packages"]

    for argument in package["packageArguments"]:
        assert argument["name"] in flags
