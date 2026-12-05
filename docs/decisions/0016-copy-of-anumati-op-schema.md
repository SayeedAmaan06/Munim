# 0016. Proposals validate against a copy of Anumati's Op schema

- Status: accepted
- Date: 2026-12-01
- Source: `docs/superpowers/plans/2026-12-01-rulings.md`, R11

## Context

`propose_review_note` returns drafts for Anumati (see
[0003](0003-read-only-with-proposals-to-anumati.md)). Anumati is not built yet, so its
schema cannot be imported.

## Decision

The tool validates its output against a copy of Anumati's `Op` model, taken from the
Anumati plan.

## Alternatives

- Wait for Anumati before building the tool.

## Consequences

The copy can drift from Anumati until Anumati exists; it must be compared and updated
then.
