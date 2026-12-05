# Munim public API

This page lists everything an MCP client, a user's configuration or another program may
depend on. Anything not listed here is internal and may change in any release.

A change to anything on this page is a public-surface change. It needs a higher `version`
in `pyproject.toml` in the same pull request. `docs/public-api.lock.json` holds the
machine-readable surface, and `scripts/check_public_api.py` compares it with the
installed code:

```sh
uv run python scripts/check_public_api.py --check   # exit 0 clean, 1 changed, 2 unreadable
uv run python scripts/check_public_api.py --write   # after bumping the version
```

Before 1.0, a minor version (`0.x`) may break the surface; the changelog says how.

Until the first release, the lock is regenerated with `--write` when a wave is merged; from
the first release on, a surface change needs a version bump, which the script enforces.

## 1. Tools, in fixed order

The server lists exactly these tools, in this order, every time. A fixed order keeps the
tool list identical between calls, which keeps clients' prompt caches stable. Adding,
removing, renaming or reordering a tool is a surface change.

| No. | Tool | Question it answers |
| --- | --- | --- |
| 1 | `books_open` | Open these books, from live Tally or an export folder. Returns a snapshot handle, the company and the financial year |
| 2 | `ledger_search` | Which ledgers match this name or group? |
| 3 | `ledger_statement` | What moved in this ledger in this period? |
| 4 | `voucher_get` | Show me this voucher in full |
| 5 | `trial_balance` | What are the group and ledger balances on this date? |
| 6 | `vendor_payments` | How much was paid to each vendor, grouped by PAN where one exists? |
| 7 | `gstin_validate` | Is this GSTIN well formed, and which state and PAN does it carry? |
| 8 | `gstr2b_reconcile` | Which purchase invoices are missing from GSTR-2B, or differ in value or tax? |
| 9 | `hsn_summary` | What are the HSN-wise totals, and where do rates look inconsistent? |
| 10 | `tds_exceptions` | Where was TDS not deducted, short deducted or deposited late? |
| 11 | `tds_disallowance` | What may be disallowed under tax-audit clause 21(b)? |
| 12 | `propose_review_note` | Draft a label or a disposition for a finding, as a proposal that writes nothing |

`tds_exceptions` and `tds_disallowance` load only where tdscheck's rule engine is
installed (decision [0002](decisions/0002-open-connector-keep-engine-private.md)); when
they are absent the other ten keep their relative order.

Each tool's description, parameters and output schema are locked separately, by hash, in
`tools.lock` (built in Wave 2).

The script reads the order from `munim.constants.TOOL_NAMES`, a sequence of names or of
tool values with a `name` or `doc.name`. It must be the declared order of all twelve, not
the list a particular install loads, or the lock would differ between machines with and
without tdscheck's engine. Where the server keeps its order is set in Wave 1; if it is
elsewhere, the lead changes `TOOL_ORDER_AT` in the script.

## 2. Exported names

| Module | Names |
| --- | --- |
| `munim.models` | Set in Wave 1. The plan names `Evidence`, `Money`, `Page`, `Finding`, `Snapshot` and `ToolDoc` |
| `munim.constants` | Set in Wave 1 |
| `munim.lint` | Its `__all__`, among them `lint_tools`, `write_lock`, `check_lock` and `main`. The command `python -m munim.lint` with `--run-limit-tests`, `--write-lock`, `--check-lock`, `--report` and `--check-report` is public too |

Import each name from the module that defines it. When a module defines `__all__`, the
lock records exactly those names; otherwise it records every public name the module
defines (names imported from elsewhere are left out). For each name the lock records its
kind and, for a model, its field names and whether each is required; for an enum, its
members; for a function, its parameter names and kinds; for a constant, its value.

## 3. Versioned formats

| Format | Version field | Where |
| --- | --- | --- |
| Snapshot | `Snapshot.schema_version`, `1` in v0.1 | `munim.models` |
| Tool description lock | top-level `schema_version`, `1` in v0.1 | `tools.lock`. A client compares the description hashes it receives with this file, so its format and its place at the repository root are public |
| MCP registry entry | top-level `$schema`, the registry schema of 2025-12-11 | `server.json`. The lock also records its server name and the names of its `packageArguments` |

A file that does not yet exist is recorded as `absent`. If `tools.lock` turns out not to
be JSON, or its version key has another name, its owner changes `FORMAT_FILES` in the
script in the same pull request.

## 4. Command line

The flags of `munim-mcp`, read from `munim.cli:cli_parser` (`CLI_PARSER_AT` in the
script). The lock records every flag with its default and whether it is required:
`--transport`, `--host`, `--port`, `--books-root`, `--allow-tally`, `--tally-url`,
`--allow-remote-tally`, `--privacy`, `--masked-text`, `--state-dir`, `--version` and
`--help`. The server name in `server.json` (`io.github.SayeedAmaan06/munim-mcp`) and its
`packageArguments` are public too, since MCP clients that install from the registry pass
those flags; the script locks the name and the argument names (section 3).

## Wiring into CI

`.github/workflows/ci.yml` runs `uv run python scripts/check_public_api.py --check` after
the type check, and `python -m munim.lint` with `--run-limit-tests` and `--check-lock
--check-report`, on every push to `main` and every pull request.
