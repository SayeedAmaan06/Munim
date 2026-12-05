# 0010. A tool is a value, and the server alone masks

- Status: accepted
- Date: 2026-12-01
- Source: `docs/superpowers/plans/2026-12-01-rulings.md`, R5

## Context

The plan's first sketch gave each tool a `privacy` argument, so each tool would mask its
own results. Any tool that forgot would leak client identities.

## Decision

A tool is a `Tool` value with `doc`, `args_model`, `result_model` and `run`. Tools
always work on real values. The server alone masks results before they leave and
unmasks the aliases in arguments the model sends back. Models mark sensitive fields
with `Sensitive` so the server knows what to mask.

## Alternatives

- A tool class that receives the privacy mode and masks its own output.

## Consequences

Privacy is enforced in one place. The server must know every sensitive field, so a
sensitive field that is not marked is a privacy bug; the masked-mode tests check that no
PAN or GSTIN appears in any result.
