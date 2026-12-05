# Changelog

All notable changes to this project are recorded here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and the project uses
[Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

### Added

- Twelve tools that answer from one immutable snapshot of the books: `books_open`,
  `ledger_search`, `ledger_statement`, `voucher_get`, `trial_balance`, `vendor_payments`,
  `gstin_validate`, `gstr2b_reconcile`, `hsn_summary`, `tds_exceptions`, `tds_disallowance`
  and `propose_review_note`. Every figure names the vouchers it rests on, every list is
  paged and bounded, and every amount is an exact decimal.
- Two sources of books: a folder of Tally XML exports (with GSTR-2B downloads beside them)
  and a live TallyPrime, which is only ever sent Export requests. Snapshots are stored by
  content hash, so the same files always give the same handle.
- The server, on the official MCP SDK and the 2026-07-28 revision, over stdio and Streamable
  HTTP (loopback only), with a typed output schema and a read-only hint on every read tool.
- Masked mode, the default: PAN, GSTIN, party names and the company name are replaced by
  stable aliases, and free text from the books is withheld, before a result leaves the
  process. `PRIVACY.md` says exactly what leaves in each mode, and each claim names its test.
- The two TDS tools run on the separate tdscheck engine and load only where it is installed.
- `propose_review_note` returns a proposal for the Anumati runtime and writes nothing.
- The description lint and `tools.lock`: every tool states its purpose, when to use it, its
  limits and each parameter; each limit names the test that proves it; and any change to
  what a model is told changes the lock.
- The eval suite: 40 audit questions on the synthetic ACME books with answers computed from
  the fixture, a no-tools arm and a Munim arm, and an audit that an empty server fails. No
  model run is recorded yet; `docs/results.md` says so.
- Repository template: MIT licence, LF line endings, CI on Windows, macOS and Linux with
  Python 3.11 and 3.13, CodeQL, dependency review, a secret scan and Dependabot, with
  every action pinned by commit SHA.
- `SECURITY.md`, `PRIVACY.md`, `CONTRIBUTING.md`, pull-request and issue templates.
- Decision records for the build plan's seven calls and the kickoff rulings, in
  `docs/decisions/`.
- `docs/public-api.md` and `scripts/check_public_api.py`, which compares the public
  surface with `docs/public-api.lock.json`.
- The README: what Munim is, the twelve tools, a quickstart on the synthetic ACME books that
  a test follows exactly, client configuration for Claude Code, Claude Desktop and VS Code,
  exporting from TallyPrime, GSTR-2B files, live Tally, and the privacy policy.
- `server.json` for the MCP Registry (`io.github.SayeedAmaan06/munim-mcp`, PyPI, stdio),
  validated against the registry's published schema.
- `release.yml`: on a version tag, builds and checks the sdist and wheel, writes a CycloneDX
  bill of materials, attests build provenance, publishes to PyPI by trusted publishing and
  creates the GitHub release.
- `gate.yml`: the Kasauti eval gate on pull requests; the model comparison runs only with a
  model key and never for a fork.
- CI runs the description lint, the limit tests, the `tools.lock` and lint-report checks, the
  public-API check and a package build. The public-API lock now covers `munim.lint` and the
  `server.json` server name and package arguments.
