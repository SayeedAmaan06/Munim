# 0003. Read-only in v0.1, with proposals routed to Anumati

- Status: accepted
- Date: 2026-12-01
- Source: the build plan (kept outside this repository), "Decisions and next steps", call 3

## Context

Some existing Tally servers let a model post or change vouchers. An agent that can
change a client's books is the risk those servers accept and an accounting firm is most
likely to refuse.

## Decision

Munim has no write path. The Tally connector can send only Export requests, and a test
checks every request. The one tool that suggests an action, `propose_review_note`,
returns a draft for Anumati, the owner's separate approval system, and writes nothing.

## Alternatives

- A dry-run write mode that shows what would change.

## Consequences

Munim cannot correct an error it finds; a person does that in Tally. Proposals need
Anumati to be acted on. Until Anumati exists, proposals are validated against a copy of
its schema; see [0016](0016-copy-of-anumati-op-schema.md).
