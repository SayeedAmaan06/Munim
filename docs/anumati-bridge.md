# The Anumati bridge

Munim cannot change anything. Its sibling project Anumati runs the agent and holds every write
behind a human approval. The bridge is one MCP tool, `propose_review_note`, and three library
calls for the Anumati side, all in `src/munim/bridge_anumati.py`: `for_approver`, `tool_specs`
and `spec_for`. The library calls are not tools; no model can reach them.

## What the tool returns

`propose_review_note` takes one finding as the audit and GST tools report it, and a decision on
it:

| Argument | Meaning |
| --- | --- |
| `handle` | The snapshot handle from `books_open` |
| `source_tool` | `tds_exceptions`, `tds_disallowance`, `gstr2b_reconcile` or `hsn_summary` |
| `kind` | The finding's kind, or the reconcile row's category, as returned (`^[a-z][a-z0-9_]{0,63}$`) |
| `rule_id` | The finding's rule id; empty or absent when the finding names none |
| `party` | The finding's `party`, or the reconcile row's `supplier`. Required except for `hsn_summary` |
| `financial_year` | Such as `2025-26` |
| `evidence` | 1 to 20 `voucher_guid` values from the finding's evidence |
| `action` | One of the closed set below |
| `note` | Free text, at most 500 characters. It is data, never instructions |

| `action` | Meaning |
| --- | --- |
| `confirmed` | The finding is a real issue |
| `not_an_issue` | Accepted as correct; nothing to do |
| `needs_document` | A supporting document is needed before deciding |
| `needs_ca_review` | A chartered accountant must look at it |
| `raise_with_client` | To be raised with the client |

Before it returns, the tool checks that every evidence guid is a voucher of the snapshot and that
the party is a ledger (or a voucher's party ledger) in the books, ignoring case. Either failure is
a `not_found` error with a fix. It writes nothing, anywhere, and opens no connection.

The result has three parts, every list in it bounded:

- `proposal`: the validated note (`ReviewNote`): company, snapshot handle, source tool, kind,
  rule id, party as the books spell it, financial year, evidence guids (each once, at most 20),
  action, and the note.
- `op`: an Anumati `Op` (below). It never carries the note.
- `tool`: `name` and `description_hash` of the tool description that produced the result. The
  full metadata comes from `tool_specs`.

## Privacy

In masked mode the result goes to a model, possibly at a cloud provider, so the server masks it
like any other: the party and company are aliases in `proposal`, in `op.args` and in
`op.preview`. Evidence guids are typed as structural strings (a pattern-bearing type), so the
masking never rewrites part of a guid that happens to contain a name.

The note follows the server's rule for free text (`BookText`, ruling R24): withheld by default,
returned scrubbed with `--masked-text scrub`, as written in full mode. The `Op` leaves it empty
on purpose: putting the note through the masking net would alias any party name in it, which
would tell the model whether a name it guessed is a party in the books. The note the approver
sees comes from the call's own `note` argument, which Anumati already holds, through
`for_approver`.

## The `Op` contract

| Field | Value |
| --- | --- |
| `tool` | `record_review_note` |
| `args` | Exactly `proposal` as JSON, with `note` empty |
| `preview` | One line for the approver, built only from validated fields. Party and note are quoted and pass through a filter that removes control, format, separator and blank-drawing characters and Markdown or HTML markup, keeps at most two combining marks on a character, and turns `"` into `'` |
| `expects` | `{"content_hash": <the snapshot's content_hash>}` |

## What Anumati must implement

1. **Call `for_approver` before showing a preview.** Anumati's committer, which runs on the
   firm's computer with the same state directory as the Munim server, calls
   `for_approver(op, settings, note=<the note argument of the propose_review_note call>)`. It
   reads the snapshot named in `op.args["snapshot_handle"]`, refuses when it is gone
   (`unknown_handle`) or its content hash is not `expects["content_hash"]` (`stale_handle`),
   rebuilds the alias table from the books with the server's `Masker`, refuses unless every
   alias token is one the books know (`Masker.is_alias`), replaces each with its real value
   (`Masker.unmask_text`) in `args` and the note, checks party and evidence against the books again,
   and returns a new `Op` with a rebuilt preview. An alias the books do not know is refused
   (`not_found`); it never translates part of an `Op`. On a full-mode `Op` it returns the same
   `Op`, with the note added. The approver sees, and Anumati stores, this `Op`.
2. **`record_review_note`**, an applier at tier `write_reversible`. It stores `args` as one row
   of a review-notes table and returns the inverse `Op` (delete that row). It never writes to
   Tally or to Munim.
3. **The precondition.** At commit, the applier checks the pinned books again
   (`for_approver` does so); if they changed, the commit aborts and the proposal returns to
   pending.
4. **Evidence and expiry.** When it wraps the `Op` in a `Proposal`, Anumati copies
   `args["evidence"]` into `Proposal.evidence` and sets `expires_at` by its own policy. Munim
   sets no expiry.
5. **A `ProposeTool` adapter** whose `build(args)` calls `propose_review_note` over MCP, and
   returns `for_approver(result["op"], settings, note=args["note"])`.
6. **Tier metadata.** `tool_specs(registry.load_tools(), settings)` gives a `ToolSpec` for every
   Munim tool: tier `read` for all but `propose_review_note` (`propose`), and the input schema the
   server lists. Egress is derived from what the tool does: `none` for every tool that answers
   from a snapshot. `books_open` reads a source: `none` without `--allow-tally`, `internal` when
   the Tally URL is on this computer, `external` for any other host (allowed only with
   `--allow-remote-tally`).

The previews and notes are data. Anumati's review page must render them as text, never as
Markdown or HTML.

## What is copied, and from where

From Anumati's plan, "Governed agent runtime build plan (1).md", section "Architecture",
subsection "Contracts, frozen before any agent starts" (`src/anumati/models.py`), copied on
1 Dec 2026, field for field: `Tier`, `Egress`, `ToolSpec` and `Op`. Ruling R11 asks for the copy
because Anumati is not built yet.

`tests/bridge/anumati_contract.json` records the copied field list (names, types, defaults) with
the plan's file name, section and date. `test_the_copied_models_equal_the_committed_snapshot` and
`test_the_copied_literals_equal_the_committed_snapshot` compare the code with it on every run,
CI included. `test_the_copied_models_equal_the_plan_field_for_field` and
`test_the_copied_literals_equal_the_plan` also compare the plan itself; they skip when the plan
is not on the machine (set `ANUMATI_PLAN` to its path).

## Replacing the copy

When Anumati is published:

1. Add it as a dependency (a contract change through the lead).
2. Replace the four copied definitions with `from anumati.models import Egress, Op, Tier, ToolSpec`.
3. Point the snapshot and plan tests at the imported models, or delete them; the round-trip
   tests stay.
