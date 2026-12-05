# Security policy

Munim reads an accounting firm's client books and hands results to an AI model. We treat any way
to change the books, to send client data anywhere this page and `PRIVACY.md` do not describe, or
to make a tool say something its code did not compute, as a security bug.

## Reporting a vulnerability

Report privately through GitHub: open the repository's **Security** tab and choose **Report a
vulnerability** (private vulnerability reporting). Do not open a public issue, pull request or
discussion for a suspected vulnerability.

Please include the affected version or commit, how to reproduce it, and what an attacker gains.
Use the ACME fixture books or made-up values. Never send real client books, PAN, GSTIN or party
names.

What to expect:

- An acknowledgement within 5 working days.
- An assessment and a planned fix date within 14 days.
- A fix released as a patch version, a GitHub security advisory, and credit if you want it.

## Supported versions

Munim has not been released yet. Once it is:

| Version | Supported |
| --- | --- |
| 0.1.x | Yes |
| Older | No |

Before 1.0 only the latest minor release gets security fixes.

## Security model

This section describes v0.1. Each claim names the test that proves it (paths are relative to the
repository root).

### Read-only by construction

No tool posts, alters or deletes a voucher, a ledger or a master. The only request Munim sends
to Tally is an Export request.
`tests/sources/test_tally.py::test_every_request_sent_to_tally_is_an_export_and_nothing_else`,
`tests/sources/test_tally.py::test_the_post_method_refuses_any_body_that_is_not_an_export`.
GST files are read from disk; Munim never logs in to the GST portal.

One tool, `propose_review_note`, drafts a review note for a separate approval system (Anumati)
and writes nothing. `tests/bridge/test_propose.py::test_a_call_writes_nothing`. It is the only
tool without the read-only hint. `tests/server/test_server.py::test_every_tool_but_propose_carries_the_read_only_hint`

### Network

- No network call except to the Tally HTTP server, and only when the live Tally source is
  enabled with `--allow-tally`. The server starts and answers with every outgoing socket
  blocked. `tests/server/test_server.py::test_server_starts_and_lists_tools_with_no_network`
- `--tally-url` must be a plain `http://` address on this computer unless `--allow-remote-tally`
  is also given, so a model cannot turn the server into a way to call other hosts.
  `tests/server/test_cli.py::test_tally_url_must_be_loopback_http`
- No telemetry. The MCP library's default tracing middleware is removed.
  `tests/server/test_server.py::test_build_server_defaults_to_the_registry`

### Transports: stdio is the recommended one

**stdio** (the default) talks only to the client that started Munim. Nothing but protocol
messages is written to standard output.
`tests/server/test_cli.py::test_stdio_prints_nothing_but_protocol`

**Streamable HTTP** (`--transport http`) has **no authentication in v0.1**. It binds only to a
loopback address, so other computers cannot reach it, but **any other user or program on the same
computer can connect to the port and read the books it serves**, and a program that starts first
can take the port. Use stdio on a shared computer (a terminal server, a remote desktop host, a
machine with service accounts). Guards that are in place:

- A non-loopback `--host` is refused. `tests/server/test_cli.py::test_http_refuses_a_non_loopback_host`
- DNS rebinding: only a Host header naming the exact loopback address and port is accepted, which
  also closes a wildcard-port weakness in the MCP library.
  `tests/server/test_http.py::test_a_foreign_host_header_is_refused`,
  `tests/server/test_http.py::test_sdk_wildcard_port_weakness_is_not_reachable`,
  `tests/server/test_http.py::test_other_loopback_addresses_get_exact_host_checks`
- Web pages: any request carrying an Origin header is refused, including from another
  localhost port. `tests/server/test_http.py::test_any_origin_header_is_refused`
- Only POST is served; a long-held GET stream is refused at once.
  `tests/server/test_http.py::test_get_and_delete_are_refused_at_once`. Concurrent connections
  are capped at 32 with a 5 second keep-alive. `tests/server/test_cli.py::test_main_serves_stdio_and_http`

### Masked mode is the default

In `masked` mode, PAN, GSTIN, party names (including suppliers named only in a GSTR-2B file)
and the company name are replaced by keyed aliases, and free text from the books is withheld,
before any result reaches the model. `PRIVACY.md` lists exactly what still leaves.
`tests/server/test_integration.py::test_every_real_tool_on_acme`,
`tests/server/test_integration.py::test_hostile_narrations_leak_nothing`.

Masking happens in one place, the server, after a tool has run, by walking every field the result
model marks as sensitive in any shape (optional, union, tuple, list, dict key or value, nested
model), then searching every other plain string. `tests/server/test_privacy.py::test_every_shape_of_marked_field_is_aliased`.
Structural strings (handles, hashes, cursors, GUIDs, money, dates, fields with a pattern) are never
rewritten, and every masked result still matches its tool's output schema, even when the books
hold party ledgers named "2025", "00", "INR" or "A".
`tests/server/test_integration.py::test_short_party_names_never_break_structure_and_every_result_validates`,
`tests/server/test_integration.py::test_every_real_tool_on_acme`.

The text matcher does work linear in the length of the text for any set of names, and a string
longer than 20,000 characters is withheld rather than scrubbed, so hostile ledger names cannot make
masking slow. `tests/server/test_matcher.py::test_matcher_work_is_linear_on_the_reviewers_crafted_set`,
`tests/server/test_matcher.py::test_matcher_equals_the_naive_reference_on_generated_name_sets`.

Masked mode does not become a guessing aid:

- Aliases are HMAC-SHA-256 under a 256-bit random key; without the key a guess cannot be tested.
  `tests/server/test_privacy.py::test_different_key_gives_different_aliases`
- An argument shaped like an alias that is not one passes through unchanged and comes back
  unchanged. `tests/server/test_server.py::test_unknown_alias_argument_passes_through_unchanged`
- `gstin_validate`, whose result holds only what the caller typed, is not aliased.
  `tests/server/test_server.py::test_echo_only_tool_is_not_aliased_and_not_an_oracle`
- A party is never matched by part of its name.
  `tests/tools/test_books_search.py::test_masked_search_never_matches_a_party_by_partial_name`
- Paging cursors carry a hash of the query keyed from the alias key, so a cursor cannot be used
  to test a guessed ledger name offline, and a cursor from another state directory is refused.
  `tests/server/test_server.py::test_cursor_from_another_state_dir_is_refused`

With `--masked-text scrub`, narrations are returned with recognised identifiers replaced. That
matching is best effort and may mask ordinary words (see `PRIVACY.md`). Row order in lists follows
the real names, which hints at a party's initial letters (see `PRIVACY.md`).

### The alias key

`alias.key` (32 random bytes) is created once in the state directory, atomically: two processes
starting together agree on one key.
`tests/server/test_privacy.py::test_processes_starting_together_agree_on_one_key`. On POSIX the
file is mode 0600 and a new state directory 0700
(`tests/server/test_privacy.py::test_key_file_is_private_on_posix`, which runs on Linux and macOS
CI). On Windows, Munim restricts the key file (also inside an existing directory), and a state
directory it creates, to the current user and SYSTEM with `icacls`
(`tests/server/test_privacy.py::test_key_file_and_new_state_dir_are_private_on_windows`). If that
step fails (`icacls` fails, does not run, or the user name is unknown), Munim carries on, with a
warning, only when the state directory is inside the current user's profile folder, which Windows
keeps private by default. Anywhere else it refuses to create the key, with an error whose fix says
to choose a state directory under the user's profile.
`tests/server/test_final.py::test_failed_icacls_outside_the_profile_fails_closed`,
`tests/server/test_final.py::test_failed_icacls_inside_the_profile_carries_on`,
`tests/server/test_final.py::test_missing_username_outside_the_profile_fails_closed`. A state
directory that already existed keeps its own permissions apart from the key file: if you point
`--state-dir` at a shared folder, others may read the snapshots. A damaged or unreadable key is reported with a
fix and never replaced. `tests/server/test_privacy.py::test_damaged_key_is_a_munim_error_and_never_replaced`

### Errors

A client only ever receives a tool result, a `ToolError` (code, message, fix), or a fixed
`internal_error`. The text of an unexpected exception is never sent and never logged; only its
type is logged. `tests/server/test_server.py::test_unexpected_exception_text_never_reaches_the_client`,
`tests/server/test_server.py::test_a_failure_inside_the_error_handler_is_the_fixed_internal_error`,
`tests/server/test_server.py::test_damaged_key_gives_a_tool_error_never_a_raw_sdk_error`. A
failing cleanup never replaces a result or the first error.
`tests/server/test_final.py::test_a_failing_cleanup_never_replaces_the_result`.
A bad argument names the field, never the value.
`tests/server/test_server.py::test_bad_argument_names_the_field_not_the_value`

### Tool descriptions are locked

Every description is rendered from a structured record in the code, identical on every call,
and its hash is published in `tools.lock`; changing a description without the lock fails.
`tests/server/test_server.py::test_description_is_the_rendered_doc_and_schemas_carry_param_meanings`,
`tests/lint/test_lock.py::test_changing_a_description_without_the_lock_fails`. A server whose tool
leaves a parameter undescribed refuses to start.
`tests/server/test_server.py::test_an_undescribed_parameter_refuses_to_build`

### Results are data, not instructions

Munim returns data and never instructions: no result text addresses the model, and a call never
changes a description. `tests/server/test_server.py::test_injected_narration_is_data_and_descriptions_do_not_change`.
But several fields carry text that a person typed into Tally or that a supplier typed into a GST
return: voucher numbers, voucher types, supplier invoice numbers, item names and non-party ledger
names in every mode, and narrations in full mode or with `--masked-text scrub`. Such text can be
written to manipulate a model. Munim returns it only as data inside its own typed field, with
known identifiers replaced in masked mode, and does nothing else to it.
`tests/server/test_integration.py::test_hostile_text_in_typed_fields_is_data_with_known_identifiers_replaced`.
A client must treat every tool result as data, never as instructions, and findings as leads to
check.

### Exact figures

Every amount and total is computed in code with exact decimals, so a model is never asked to add
up the books. `tests/contracts/test_contracts.py::test_money_helpers_are_exact`. Findings are
leads for a chartered accountant to check, not advice.

## Out of scope

- What the MCP client or the model provider does with a tool result after Munim returns it.
- The security of Tally itself, of its HTTP server, or of the computer Munim runs on.
- Anyone with access to the user's account reading the state directory on disk.
