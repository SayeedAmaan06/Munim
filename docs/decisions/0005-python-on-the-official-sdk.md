# 0005. Python, on the official MCP SDK

- Status: accepted
- Date: 2026-12-01
- Source: the build plan (kept outside this repository), "Decisions and next steps", call 5

## Context

The leading Tally MCP server is written in TypeScript. tdscheck, whose connector and
parser Munim reuses, is Python, and so are the sibling projects Kasauti and Anumati.

## Decision

Munim is written in Python 3.11 or newer, fully typed, on the official `mcp` Python SDK,
and targets the 2026-07-28 revision of the protocol.

## Alternatives

- TypeScript, like the leading server.

## Consequences

tdscheck's code is reused directly and the three projects share one toolchain. Munim is
installed and run through Python tooling (`uvx` or pip), not npm.
