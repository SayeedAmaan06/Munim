# 0014. The GSTR-2B parser follows the published format

- Status: accepted
- Date: 2026-12-01
- Source: `docs/superpowers/plans/2026-12-01-rulings.md`, R9

## Context

The plan forbids a parser built from memory and asked for a real portal download. No
portal download was supplied at kickoff.

## Decision

The GSTR-2B parser is built from the format the GST system itself publishes, and the
source is recorded beside the fixture. Every field the parser reads must exist in that
source. A file version the parser does not know is refused with a clear message.

## Alternatives

- Wait for a portal download before building the parser.
- Build from memory or from third-party descriptions of the format.

## Consequences

If no official source is found, `gstr2b_reconcile` refuses every file until one is
supplied. See also [0004](0004-gst-from-downloaded-files-only.md).
