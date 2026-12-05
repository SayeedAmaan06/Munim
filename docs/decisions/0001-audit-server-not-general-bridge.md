# 0001. An audit server, not a general Tally bridge

- Status: accepted
- Date: 2026-12-01
- Source: the build plan (kept outside this repository), "Decisions and next steps", call 1

## Context

The original idea was a general bridge between an AI model and Tally. On 30 Nov 2026 a
GitHub search for "tally mcp" returned 98 repositories, and the leading TallyPrime server
was mature and actively maintained. None of the server listings reviewed mentioned evals
or answered audit questions with evidence.

## Decision

Munim is a small server of twelve task-level tools. Each answers a question an
accountant asks (for example, which purchase invoices are missing from GSTR-2B) and names
the vouchers behind every figure.

## Alternatives

- A general Tally bridge: one more among many, behind an established leader.
- No server of its own, only contributions to the existing ones: cheapest, but leaves no
  published server.

## Consequences

The tool list stays short, which keeps the model's context small. Munim does not expose
every Tally module, and questions outside the twelve tools are out of scope. Contributing
to the leading Tally server still happens, as upstream work (see
[0007](0007-owner-opens-upstream-pull-requests.md)).
