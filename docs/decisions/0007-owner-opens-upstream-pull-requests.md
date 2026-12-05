# 0007. Agents prepare upstream work; the owner opens every pull request

- Status: accepted
- Date: 2026-12-01
- Source: the build plan (kept outside this repository), "Decisions and next steps", call 7; `docs/superpowers/plans/2026-12-01-rulings.md`, R12

## Context

The plan includes contributions to projects Munim and its siblings depend on.
Maintainers judge the person who opens a pull request, and some projects refuse work
written by AI.

## Decision

Agents prepare each contribution in a fresh clone under `upstream/`, outside this
repository, and stop at a ready branch and a drafted description. They never push, never
open a pull request or an issue, and never touch the owner's working copies (ruling R12).
The owner reads every line, opens the pull request under their own name and answers the
review.

## Alternatives

- Agents open pull requests directly.

## Consequences

Upstream work moves at the owner's pace. Each pull request is one the owner can defend.
