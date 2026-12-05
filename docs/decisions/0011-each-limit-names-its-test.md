# 0011. Each stated limit names the test that proves it

- Status: accepted
- Date: 2026-12-01
- Source: `docs/superpowers/plans/2026-12-01-rulings.md`, R6

## Context

Studies of real MCP servers found descriptions that disagree with what the code does.
The plan's rule 2 says each limit in a tool's description names a test that proves the
code enforces it.

## Decision

`ToolDoc.limits` is a list of `Limit(text, test)`, where `test` is a pytest node id.

## Alternatives

- Limits as plain text, checked by review.

## Consequences

The description lint can check that every named test exists and passes. Renaming a test
means updating the limit that points to it.
