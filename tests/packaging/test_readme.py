"""Claims the README makes that code can check."""

from __future__ import annotations

import re

from munim.cli import cli_parser
from munim.constants import TOOL_ORDER
from munim.tally.parse import parse_groups, parse_ledgers
from tests.packaging.helpers import ROOT, wheel_name

README = (ROOT / "README.md").read_text(encoding="utf-8")
ACME = ROOT / "fixtures" / "acme"
COLLECTION = re.compile(rb"<COLLECTION>(.*)</COLLECTION>", re.S)


def test_the_tool_table_lists_the_twelve_tools_in_the_servers_order() -> None:
    listed = re.findall(r"^\| `(\w+)` \|", README, re.M)
    assert listed == list(TOOL_ORDER)


def test_every_flag_in_the_readme_is_a_real_flag() -> None:
    flags = {opt for action in cli_parser()._actions for opt in action.option_strings}
    mentioned = set(re.findall(r"`(--[a-z-]+)", README))
    commands = {"--from", "--scope", "--transport", "--isolated", "--no-project", "--with", "--check"}
    assert mentioned - flags - commands == set()


def test_the_wheel_name_in_the_readme_is_the_one_uv_builds() -> None:
    assert wheel_name() in README


def test_one_masters_file_serves_as_both_groups_and_ledgers() -> None:
    """The README tells a user to save TallyPrime's one masters file under both names."""
    groups = (ACME / "groups.xml").read_bytes()
    ledgers = (ACME / "ledgers.xml").read_bytes()
    group_body = COLLECTION.search(groups)
    ledger_body = COLLECTION.search(ledgers)
    assert group_body is not None and ledger_body is not None
    combined = groups.replace(group_body.group(1), group_body.group(1) + ledger_body.group(1))

    assert parse_groups(combined) == parse_groups(groups)
    assert parse_ledgers(combined) == parse_ledgers(ledgers)


def test_the_privacy_section_is_present_and_points_to_the_policy() -> None:
    assert "## Privacy Policy" in README
    assert "[PRIVACY.md](https://github.com/SayeedAmaan06/Munim/blob/main/PRIVACY.md)" in README
    assert "`masked` mode, the default" in README
    assert "withholds free text" in README


def test_links_are_absolute_so_they_work_on_pypi() -> None:
    """The README is the PyPI description, where a relative link points nowhere."""
    relative = [
        target for target in re.findall(r"\]\(([^)]+)\)", README) if not target.startswith(("https://", "#"))
    ]
    assert relative == []


def test_the_masked_text_flag_matches_the_server() -> None:
    action = next(a for a in cli_parser()._actions if "--masked-text" in a.option_strings)
    assert action.default == "withhold"
    assert "`--masked-text {withhold,scrub}` | `withhold`" in README
