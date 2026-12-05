# 0012. Snapshots are stored on disk, keyed by content hash

- Status: accepted
- Date: 2026-12-01
- Source: `docs/superpowers/plans/2026-12-01-rulings.md`, R7

## Context

The 2026-07-28 MCP revision is stateless: no sessions, and state travels as a handle the
model passes back. The same files must always give the same handle, and any server
process must be able to answer.

## Decision

A snapshot of the books is stored under the state directory, keyed by its content hash.
The handle is derived from that hash. Any Munim process that shares the state directory
can answer for that handle.

## Alternatives

- Keep snapshots in memory only, which ties a handle to one process.

## Consequences

Copies of client books sit in a local cache, in either privacy mode. `PRIVACY.md` says
so and says how to delete them. An unknown handle gives an error that tells the model to
call `books_open`.
