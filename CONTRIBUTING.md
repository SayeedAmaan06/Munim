# Contributing to Munim

Thank you for helping. Munim is small on purpose: twelve tools, read-only, each with a
short and complete description. Changes that keep it small, correct and honest about
what it checks are the most welcome.

## Set up

```sh
uv sync
uv run pytest
```

Python 3.11 or newer. CI runs Windows, macOS and Linux on Python 3.11 and 3.13.

## Before you open a pull request

All of these must pass:

```sh
uv run ruff check .
uv run ruff format --check .
uv run mypy
uv run pytest --cov --cov-fail-under=80
```

- **Tests first.** Write the failing test, then the code. Coverage stays at 80% or higher.
- **Types.** `mypy --strict` clean.
- **Read-only.** No write path to any books, anywhere. Every request to Tally is an export
  request, and a test checks it.
- **No invented tax facts.** A tax rate, limit or file field needs a recorded source: a
  sourced rule table or an official sample file. If there is no source, stop and say so.
- **Money.** Amounts are `decimal.Decimal`, quantised to 0.01. Every total is computed in
  code.
- **Descriptions before code.** A tool's description is written and reviewed first. Each
  stated limit names the test that proves the code enforces it.
- **Privacy.** No real client data in code, fixtures, tests, logs or exception text. Use
  the ACME fixture books.
- **No network in unit tests.** Use fixtures and fakes.
- **Cross-platform.** Open files with `encoding="utf-8"`, write with `newline="\n"`, build
  paths with `pathlib`.

## Changing a tool description

Tool descriptions are hashed into `tools.lock`. If you change one, update the lock in the
same pull request; CI fails otherwise.

## Changing the public surface

Tool names and their order, the names exported from `munim.models` and `munim.constants`,
the versioned file formats and the CLI flags are listed in `docs/public-api.md`. If your
change touches one:

1. Bump `version` in `pyproject.toml`.
2. Regenerate the lock: `uv run python scripts/check_public_api.py --write`.
3. Update `docs/public-api.md` and say what changed in the pull request.

## Decisions

Significant choices are recorded in `docs/decisions/` (context, decision, alternatives,
consequences). To overturn one, add a new record that supersedes it.

## Workflows

Pin every third-party action by full commit SHA with the tag in a comment, for example
`uses: actions/checkout@<40-hex sha> # v7.0.1`. Resolve the SHA with
`gh api repos/OWNER/REPO/git/ref/tags/TAG`; when the result's `object.type` is `tag`, the
tag is annotated, so dereference it with `gh api repos/OWNER/REPO/git/tags/<sha>` and use
the commit it points to. Give every workflow and job explicit least-privilege
`permissions:`, use `persist-credentials: false`, and never use `pull_request_target`.

## Commits

Conventional commits: `feat:`, `fix:`, `docs:`, `test:`, `refactor:`, `chore:`, `ci:`,
`perf:`.

## Security

Report vulnerabilities privately; see `SECURITY.md`.
