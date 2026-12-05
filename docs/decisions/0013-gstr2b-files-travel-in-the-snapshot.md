# 0013. GSTR-2B files travel inside the snapshot

- Status: accepted
- Date: 2026-12-01
- Source: `docs/superpowers/plans/2026-12-01-rulings.md`, R8

## Context

Two tool calls must never see different books. If a GST tool read GSTR-2B files from disk
on each call, a file changed between calls would give inconsistent answers.

## Decision

GSTR-2B files are read once, by `books_open`, and stored inside the snapshot as
documents. No tool except `books_open` reads the disk or the network.

## Alternatives

- Each GST tool reads the files it needs when called.

## Consequences

Snapshots are larger. A new GSTR-2B download means opening the books again and getting a
new handle.
