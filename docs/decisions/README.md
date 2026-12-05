# Decision records

Each record states one significant choice: its context, the decision, the alternatives
considered and the consequences. To overturn a decision, add a new record that supersedes
it; do not rewrite the old one.

| No. | Decision | Source |
| --- | --- | --- |
| [0001](0001-audit-server-not-general-bridge.md) | An audit server, not a general Tally bridge | Plan, call 1 |
| [0002](0002-open-connector-keep-engine-private.md) | Open tdscheck's connector and parser; keep its rule engine private | Plan, call 2; R2 |
| [0003](0003-read-only-with-proposals-to-anumati.md) | Read-only in v0.1, with proposals routed to Anumati | Plan, call 3 |
| [0004](0004-gst-from-downloaded-files-only.md) | GST from downloaded files only | Plan, call 4 |
| [0005](0005-python-on-the-official-sdk.md) | Python, on the official MCP SDK | Plan, call 5 |
| [0006](0006-working-name.md) | "Munim" is a working name only | Plan, call 6; R3 |
| [0007](0007-owner-opens-upstream-pull-requests.md) | Agents prepare upstream work; the owner opens every pull request | Plan, call 7; R12 |
| [0008](0008-scope-is-the-alpha.md) | Scope is v0.1, the alpha | R1 |
| [0009](0009-munim-owns-its-books-types.md) | Munim owns its own books types | R4 |
| [0010](0010-tools-are-values-and-the-server-masks.md) | A tool is a value, and the server alone masks | R5 |
| [0011](0011-each-limit-names-its-test.md) | Each stated limit names the test that proves it | R6 |
| [0012](0012-snapshots-on-disk-by-content-hash.md) | Snapshots are stored on disk, keyed by content hash | R7 |
| [0013](0013-gstr2b-files-travel-in-the-snapshot.md) | GSTR-2B files travel inside the snapshot | R8 |
| [0014](0014-gstr2b-parser-from-the-published-format.md) | The GSTR-2B parser follows the published format | R9 |
| [0015](0015-eval-run-needs-the-owners-key.md) | The evals are built, and the owner runs the model | R10 |
| [0016](0016-copy-of-anumati-op-schema.md) | Proposals validate against a copy of Anumati's Op schema | R11 |

"Plan" is the build plan (kept outside this repository), section "Decisions and
next steps". R1 to R13 are the kickoff rulings in
`docs/superpowers/plans/2026-12-01-rulings.md`.

Rulings without a record of their own:

- R2, R3 and R12 carry out a plan call, so each is recorded with that call, in 0002, 0006
  and 0007.
- R13 (agents work in parallel on separate worktrees, one writer per file, and the lead
  merges after each wave) is how the build is organised, not a design decision about
  Munim. The plan's "Parallel agent plan" section describes it.
