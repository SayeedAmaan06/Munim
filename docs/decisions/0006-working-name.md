# 0006. "Munim" is a working name only

- Status: accepted; the final name is still open
- Date: 2026-12-01
- Source: the build plan (kept outside this repository), "Decisions and next steps", call 6; `docs/superpowers/plans/2026-12-01-rulings.md`, R3

## Context

`munim-mcp` was free on PyPI and npm on 30 Nov 2026, but an Indian GST accounting and
billing product already trades as Munim. The name has to change before anything is
published, and the choice and the trademark search are the owner's.

## Decision

Work continues under the working name. To keep the rename cheap, the name appears in
code only in the package directory, `pyproject.toml` and `constants.py` (ruling R3).
Documents and the repository name also carry it.

## Alternatives

- Karanika or Lekka, both free on PyPI and npm on 30 Nov 2026.

## Consequences

The rename is one mechanical change in code, followed by a pass over the documents.
Nothing may be published to PyPI or the MCP registry under the working name.
