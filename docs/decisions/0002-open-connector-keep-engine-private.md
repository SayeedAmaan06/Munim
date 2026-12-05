# 0002. Open tdscheck's connector and parser; keep its rule engine private

- Status: accepted
- Date: 2026-12-01
- Source: the build plan (kept outside this repository), "Decisions and next steps", call 2; `docs/superpowers/plans/2026-12-01-rulings.md`, R2

## Context

Munim is public. It needs a public way to read Tally, and tdscheck, the owner's private
project, already has a tested Tally connector and parser. tdscheck's TDS rule engine is
the owner's product, and its rules have not yet been checked by a chartered accountant.

## Decision

The Tally request builder and parser from tdscheck's branch `feat/tds-checker-v1` are
copied into `src/munim/tally/`, and its book types into `src/munim/books.py` (ruling R2).
The rule engine stays private. The two TDS tools, `tds_exceptions` and
`tds_disallowance`, import it only when it is installed; without it they are absent and
the other ten tools still load.

## Alternatives

- Open all of tdscheck.
- Keep Munim private.

## Consequences

The copied connector and parser become public once the repository is pushed. A public
install of Munim offers ten tools, not twelve, until the engine is opened. The copied
code can drift from tdscheck and has to be kept in step by hand. Munim's own book types
extend the copied ones; see [0009](0009-munim-owns-its-books-types.md).
