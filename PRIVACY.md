# Privacy

> This page describes Munim v0.1, which is not yet released. Each claim names the test that
> proves it; a test path is relative to the repository root.

Munim is a program you run on your own computer. It reads a firm's books from Tally or from a
folder of exports, and answers questions an AI model asks about them. This page says what leaves
your computer, where it goes, and what stays on disk.

## Who sees what

Munim talks to one party: the **MCP client** you connect it to, such as a desktop AI app. The
client sends tool results to the **model** it uses; if that model runs at a cloud provider, the
results go to that provider. Munim does not choose the model and cannot see or control what the
client or the provider does with a result.

## What leaves the machine

You choose the privacy mode with `--privacy` (`masked`, the default, or `full`) and, in masked
mode, what happens to free text with `--masked-text` (`withhold`, the default, or `scrub`).
Defaults: `tests/server/test_cli.py::test_defaults_are_safe`,
`tests/server/test_cli.py::test_masked_text_flag`.

### In every mode

These leave the machine, because the checks need them. Any of them may identify a person or a
business to someone who knows the books:

- amounts, totals, dates, voucher GUIDs and HSN codes, exactly as in the books;
- voucher numbers, voucher types, supplier invoice numbers as a GSTR-2B file gives them, item
  names, and names of ledgers that are not a party's account, such as "Office Rent", "Bank
  Charges", or a ledger named after a person that sits outside the party groups (Sundry
  Creditors, Sundry Debtors, Secured Loans, Unsecured Loans, Loans (Liability)).
  `tests/server/test_privacy.py::test_non_party_ledger_is_kept_and_party_ledger_is_aliased`

The fields in the second item can hold anything a person typed into Tally or a supplier typed
into a GST return, including text written to manipulate an AI model. They are returned as data,
each in its own typed field. In masked mode the identifiers Munim knows are replaced inside them
(see "Every other plain string" below), and nothing more is promised: a name spelt in a way the
matcher does not recognise, and any other text, leave as written.
`tests/server/test_integration.py::test_hostile_text_in_typed_fields_is_data_with_known_identifiers_replaced`

### `masked` mode, text withheld (the default)

Before a result is returned, Munim replaces with stable aliases (such as `MNM-P-…`):

- every party name: each ledger in a party group, each supplier named in a GSTR-2B file, and
  every ledger a voucher names that has no ledger master record (treated as a party, so it is
  masked rather than leaked); `tests/server/test_final.py::test_parties_without_a_ledger_master_are_learned`
- every PAN and GSTIN on a ledger, on a voucher, or in a GSTR-2B file;
- the company name.

`tests/server/test_integration.py::test_every_real_tool_on_acme` runs every tool on the ACME books
and finds none of these in any byte the client receives, errors and the text copy included.

Free text typed into the books, such as a voucher narration or a note, is **withheld**: the
field holds the fixed text `[text withheld in masked mode]`.
`tests/server/test_privacy.py::test_text_is_withheld_by_default_with_a_fixed_marker`,
`tests/server/test_server.py::test_narration_is_withheld_by_default_in_masked_mode`.

Every other plain string in a result is also searched for known names and for anything shaped
like a PAN or GSTIN, which are replaced the same way.
`tests/server/test_privacy.py::test_unknown_gstin_in_an_unmarked_field_is_caught_by_the_net`.
A string that is exactly a voucher GUID, voucher number or supplier reference of the books is kept
as it is, wherever it appears, so a model can pass it back to a tool; only a party's name, a PAN
or a GSTIN inside it is still replaced (the company's name inside one is not).
`tests/server/test_final.py::test_a_party_name_or_pan_inside_a_protected_identifier_is_still_replaced`,
`tests/server/test_final.py::test_snapshot_identifiers_are_never_rewritten_wherever_they_appear`,
`tests/server/test_final.py::test_masked_proposal_keeps_acme_guids_and_translates_to_the_full_op`.
Strings with a fixed structure are never searched: handles, hashes, cursors, voucher GUIDs,
financial years, periods, codes, money, dates and any field with a pattern. A party name shorter
than four letters and digits, or made only of digits (such as "A", "INR", "00" or "2025"), is not
searched for inside text at all, so it cannot rewrite an amount or a date; it is still replaced
wherever a field holds a party name.
`tests/server/test_integration.py::test_short_party_names_never_break_structure_and_every_result_validates`,
`tests/server/test_matcher.py::test_short_or_numeric_party_names_are_not_searched_in_text`.

### `masked` mode, text scrubbed (`--masked-text scrub`)

As above, but free text is returned with every identifier Munim recognises replaced. Matching
ignores case, Unicode width, invisible and direction-control characters, and any spaces,
hyphens, dots, slashes or other punctuation between the words of a name or inside a PAN or
GSTIN. A name of six or more letters and digits is also found with its words glued together or
split by invisible characters ("KumarAgencies"), even inside a longer word, so some ordinary words
may be masked too. `tests/server/test_privacy.py::test_reviewer_variants_are_scrubbed`,
`tests/server/test_matcher.py::test_glued_names_are_masked_in_scrub_mode`,
`tests/server/test_integration.py::test_hostile_narrations_leak_nothing`. A text longer than
20,000 characters is withheld even in this mode.
`tests/server/test_matcher.py::test_text_longer_than_the_cap_is_withheld_even_in_scrub_mode`

**This is best effort.** These are not recognised: an abbreviation, "and" written for "&", a
look-alike letter from another alphabet, part of a name ("Zeta Hidden" for "Zeta Hidden
Traders"), a name shorter than four letters and digits, or the name of a person who is not a
party in the books. Phone numbers, bank account numbers and addresses are not recognised at all
and leave as written. The glued search runs only on free text in this mode, not on the fields
listed under "In every mode". Choose `scrub` only if that is acceptable.

### `full` mode

Everything in a result leaves as it is in the books, including PAN, GSTIN, party names, the
company name and narrations. `tests/server/test_server.py::test_full_mode_returns_real_values`.
Choose `full` only when you may share the client's books with the model provider you use.

## How aliases work

- **Stable.** The same value always gets the same alias, in every call and after a restart,
  for every Munim process that uses the same state directory.
  `tests/server/test_privacy.py::test_same_value_same_alias_across_two_maskers_sharing_a_state_dir`,
  `tests/server/test_server.py::test_same_alias_across_two_server_processes`. Values that differ
  only in case, spacing or character width share one alias.
  `tests/server/test_privacy.py::test_trivial_variants_share_one_alias_even_when_unknown`
- **Keyed.** An alias is an HMAC-SHA-256 of the value under a random 32-byte key kept in the
  state directory, so nobody without the key can test a guessed PAN or name against an alias.
  `tests/server/test_privacy.py::test_different_key_gives_different_aliases`
- **Translated back on your computer.** When the model passes an alias back as an argument,
  Munim gives the tool the real value. `tests/server/test_server.py::test_alias_passed_back_reaches_the_tool_as_the_real_value`.
  Only a whole argument that is exactly an alias is translated, not an alias inside longer text.
  A string shaped like an alias that is not one passes through unchanged.
  `tests/server/test_server.py::test_unknown_alias_argument_passes_through_unchanged`
- **Exact names only.** In masked mode a party can be looked up by its alias or by its exact
  full name, never by part of its name.
  `tests/tools/test_books_search.py::test_masked_search_never_matches_a_party_by_partial_name`,
  `tests/tools/test_books_search.py::test_masked_search_matches_a_party_by_exact_full_name`
- **Not stored.** Only the key is stored. The alias table is rebuilt from the snapshot's books
  when needed. `tests/server/test_privacy.py::test_alias_map_survives_a_restart_by_recomputing_from_the_books`
- **`gstin_validate` is not aliased.** Its result holds only the GSTIN you passed in; aliasing it
  would tell the model whether a guessed GSTIN is in the books.
  `tests/server/test_server.py::test_echo_only_tool_is_not_aliased_and_not_an_oracle`

## Known limitation of masked mode: row order

Lists such as `ledger_search`, `trial_balance` and `vendor_payments` are sorted by the real names.
An alias's place among the non-party ledgers, which keep their names, hints at the first letters
of the party's name, and the relative order of the parties is the order of their real names.
Munim does not reorder rows in masked mode.

## No other network calls, no telemetry

- Munim makes no network call except to the Tally HTTP server, and only when you choose the live
  Tally source with `--allow-tally`. `tests/sources/test_tally.py::test_every_request_sent_to_tally_is_an_export_and_nothing_else`.
  The server starts and answers with every outgoing socket blocked.
  `tests/server/test_server.py::test_server_starts_and_lists_tools_with_no_network`
- `--tally-url` must be on this computer unless you also pass `--allow-remote-tally`.
  `tests/server/test_cli.py::test_tally_url_must_be_loopback_http`
- Munim collects no usage data, crash reports or analytics and does not check for updates. The
  MCP library's built-in tracing hook is removed.
  `tests/server/test_server.py::test_build_server_defaults_to_the_registry`
- Munim does not log in to the GST portal.

## What stays on disk

Everything below is in the **state directory**: `--state-dir`, else the `MUNIM_STATE_DIR`
environment variable, else your user data folder (`%LOCALAPPDATA%\munim` on Windows,
`~/.local/share/munim` on Linux, `~/Library/Application Support/munim` on macOS). A relative
path is resolved once at start. `tests/server/test_cli.py::test_state_dir_flag_wins_then_env_then_platform`,
`tests/server/test_cli.py::test_relative_state_dir_is_resolved`.

- **Snapshots of the books**, with real names and identifiers, in either mode. At most 32 are
  kept; opening one more removes the least recently used.
  `tests/sources/test_snapshot.py::test_the_least_recently_used_snapshot_is_removed_past_the_limit`.
  They stay until you delete them.
- **The alias key**, `alias.key`. `tests/server/test_privacy.py::test_key_is_created_once_and_reused`
- **The two TDS tools** (when the private engine is installed) copy the books into a private
  temporary folder for the length of one call and remove it before they return.
  `tests/tools/test_audit.py::test_run_uses_keyword_classifier_no_llm_and_removes_its_temp_folder`

Logs go to the standard error stream at warning level and are not written to disk by Munim. A
failed tool logs its name and the type of the error, never its text.
`tests/server/test_server.py::test_unexpected_exception_text_never_reaches_the_client`. The MCP
library logs a refused HTTP Host or Origin header as sent.

## Deleting what is stored

Close the MCP client, so no Munim process is running, then delete the state directory.

Deleting it also deletes the alias key, so **every alias changes**: an alias the model saw before
means nothing afterwards. To keep aliases, delete only the snapshot files and keep `alias.key`.
The next time the model opens the books, Munim reads them again; an old handle returns an error
that tells the model to call `books_open`.
`tests/sources/test_snapshot.py::test_an_unknown_handle_tells_the_caller_to_call_books_open`
