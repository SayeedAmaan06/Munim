# 0015. The evals are built, and the owner runs the model

- Status: accepted
- Date: 2026-12-01
- Source: `docs/superpowers/plans/2026-12-01-rulings.md`, R10

## Context

The plan publishes agent success with and without Munim. A model run needs an API key,
and the build machine has none.

## Decision

The eval suite, its audit (an empty server must fail it) and its report generator are
built and tested. `docs/results.md` holds no model numbers until the owner runs one
command with a key.

## Alternatives

- Hold the eval work until a key is available.

## Consequences

The results page is empty at first. Every number on it will come from a run file, never
typed by hand.
