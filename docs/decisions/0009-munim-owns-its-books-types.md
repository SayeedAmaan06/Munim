# 0009. Munim owns its own books types

- Status: accepted
- Date: 2026-12-01
- Source: `docs/superpowers/plans/2026-12-01-rulings.md`, R4

## Context

The GST tools need fields tdscheck does not read: the supplier's invoice reference, the
party and its GSTIN, and inventory lines with HSN codes.

## Decision

Munim defines its own `Books` types as a superset of tdscheck's. `tools/audit.py`
converts to tdscheck's types before calling its engine.

## Alternatives

- Extend tdscheck's types upstream in tdscheck.
- Read the extra fields separately in each GST tool.

## Consequences

One adapter has to be kept in step with tdscheck. The GST tools read everything from the
same snapshot as the other tools. See also
[0002](0002-open-connector-keep-engine-private.md).
