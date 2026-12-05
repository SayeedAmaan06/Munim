# Munim

<!-- mcp-name: io.github.SayeedAmaan06/munim-mcp -->

Munim is a small, read-only MCP server that lets an AI agent run an accountant's checks on a
firm's books in Tally and on GST files downloaded from the portal. Each answer, such as which
vendor payments missed TDS or which purchase invoices are missing from GSTR-2B, names the
vouchers it rests on.

**Status: alpha, version 0.1.0, not yet published.** Nothing is on PyPI or in the MCP Registry
yet, so the commands below install from a copy of this repository.

**Munim is a working name and will change before publication.** An unrelated Indian GST
accounting product already trades under the name Munim.

**Findings are leads for a chartered accountant to check, not professional advice.** Munim does
not give tax, legal or accounting advice, and a person must review every finding before acting
on it.

## What makes it different

Many MCP servers connect an AI model to Tally. Munim is built for one narrower job, an
accountant's review of a client's books, and makes these choices for it:

- **It answers audit questions, not API calls.** A tool returns, for example, the purchase
  invoices that differ from GSTR-2B, with the voucher number, date and ledger behind each one.
- **It cannot change the books.** There is no write path in the code. The only request it ever
  sends to Tally is an export, and a test checks every request.
- **It works from a folder of exports.** Tally does not need to be running, which suits the way a
  CA's office usually holds a client's books.
- **The numbers are exact.** Every amount is a decimal to the paisa and every total is computed
  in code, so the model is never asked to add up the books.
- **Client identities are masked by default.** PAN, GSTIN, party names and the company name are
  replaced by stable aliases, and narrations are withheld, before a result reaches the model.
- **It stays small.** Twelve tools, each with a short description that states its purpose, when
  to use it, its limits and what every parameter means.
- **Its claims are checked.** Each limit a description states names the test that proves it, a
  lock file (`tools.lock`) holds a hash of every description so a changed description is
  visible, and an eval suite measures agents with and without Munim (see
  [Evaluations](#evaluations)).

## The twelve tools

| Tool | Question it answers |
| --- | --- |
| `books_open` | Open these books, from an export folder or live Tally. Returns a snapshot handle, the company and the financial year |
| `ledger_search` | Which ledgers match this name or group? |
| `ledger_statement` | What moved in this ledger in this period? Paged, with totals |
| `voucher_get` | Show me this voucher in full |
| `trial_balance` | What moved in each group and ledger in this period? |
| `vendor_payments` | How much was paid to each vendor, grouped by PAN where one exists? |
| `gstin_validate` | Is this GSTIN well formed, and which state and PAN does it carry? |
| `gstr2b_reconcile` | Which purchase invoices are missing from GSTR-2B, or differ in value or tax? |
| `hsn_summary` | What are the HSN-wise totals, and where do rates look inconsistent? |
| `tds_exceptions` | Where was TDS not deducted, short deducted or deposited late? |
| `tds_disallowance` | What may be disallowed under tax-audit clause 21(b)? |
| `propose_review_note` | Draft a label or a disposition for a finding, as a proposal that writes nothing |

Every tool but `books_open` and `gstin_validate` takes the handle that `books_open` returns, so
every answer comes from the same reading of the books. `trial_balance` reports the movement in
a period, not closing balances, because the snapshot holds no opening balances yet.

`tds_exceptions` and `tds_disallowance` need a separate TDS rule engine that is not public yet.
Without it they are not listed, and the other tools work as usual.

## Quickstart

This takes a few minutes and needs [uv](https://docs.astral.sh/uv/) and git. It uses the
synthetic books in `fixtures/acme/`: a made-up company, Acme Traders, for the financial year
2025-26, with seeded problems. No real taxpayer's data is in this repository.

The sample books are not inside the installed package, so the quickstart starts from a copy of
the repository. The clone needs the repository `SayeedAmaan06/Munim` on GitHub to be published
first. Run these commands in a terminal:

<!-- quickstart:start -->
```sh
git clone https://github.com/SayeedAmaan06/Munim.git munim
cd munim
uv build
uv run --isolated --no-project --with dist/munim_mcp-0.1.0-py3-none-any.whl python tests/packaging/ask_acme.py
```
<!-- quickstart:end -->

`uv build` makes the package file `dist/munim_mcp-0.1.0-py3-none-any.whl`. The last command
installs it into a fresh, temporary environment and runs a short script with no AI client and
no model: the script starts `munim-mcp`, opens the ACME books with `books_open`, asks
`gstr2b_reconcile` which October 2025 purchase invoices differ from GSTR-2B, and prints the
answer with its evidence. You should see:

```text
Opened MNM-C-7455f7307ec2f627, 2025-26: {"groups": 10, "ledgers": 34, "vouchers": 56, "documents": 1}
Purchase invoices for 2025-10 that differ from GSTR-2B:
  mismatched: DOM/0491 dated 2025-10-24 (voucher P-51 of 2025-10-24, ledger MNM-P-82c3b1c33e3e9d73)
  missing_in_gstr2b: KPS/126 dated 2025-10-29 (voucher P-56 of 2025-10-29, ledger MNM-P-7e79d7740bbfd4fd)
  missing_in_books: MCP-1206 dated 2025-10-30 (no voucher in the books)
```

The `MNM-...` values are aliases for the company and the suppliers, because masked mode is the
default. They differ on every run, because the script keeps its state, and so its alias key, in
a temporary folder that it deletes at the end.

Then connect an AI client, as described in the next section, and ask it a question such as:

> Open the books in the folder `fixtures/acme` for the financial year 2025-26, then tell me
> which purchase invoices for October 2025 are missing from GSTR-2B or differ from it, with the
> voucher behind each one.

The client calls `books_open` and `gstr2b_reconcile` and should report the same three
documents.

## Connecting an MCP client

Munim runs as a local program that the client starts and talks to over standard input and
output (the stdio transport). Every client needs the same two things: the command that starts
it, and at least one `--books-root`, the folder whose export folders Munim may read. Munim
refuses any folder outside its books roots.

In the examples below, replace `/path/to/munim` with the full path of your copy of the
repository (on Windows, for example `C:/Users/you/munim`). Clients start programs without
your shell's working directory, so use full paths.

Until the package is on PyPI, the command is
`uvx --from /path/to/munim/dist/munim_mcp-0.1.0-py3-none-any.whl munim-mcp`. Once it is
published, it becomes `uvx munim-mcp`.

### Claude Code

Run this in the folder where you use Claude Code
([Claude Code MCP documentation](https://code.claude.com/docs/en/mcp), read 1 Dec 2026):

```sh
claude mcp add --scope project --transport stdio munim -- uvx --from /path/to/munim/dist/munim_mcp-0.1.0-py3-none-any.whl munim-mcp --books-root /path/to/munim/fixtures
```

This writes the server into `.mcp.json` in that folder. Leave out `--scope project` to keep it
for yourself only. Claude Code asks you to approve a project server the first time it starts;
`claude mcp get munim` shows its status, and `/mcp` inside Claude Code shows whether it
connected.

### Claude Desktop

Open Claude Desktop's **Settings** from the Claude menu, choose **Developer**, then **Edit
Config**. This opens `claude_desktop_config.json` (on Windows `%APPDATA%\Claude\`, on macOS
`~/Library/Application Support/Claude/`). Add Munim under `mcpServers`, save the file, and quit
and restart Claude Desktop
([MCP guide to connecting local servers](https://modelcontextprotocol.io/docs/develop/connect-local-servers),
read 1 Dec 2026):

```json
{
  "mcpServers": {
    "munim": {
      "command": "uvx",
      "args": [
        "--from",
        "/path/to/munim/dist/munim_mcp-0.1.0-py3-none-any.whl",
        "munim-mcp",
        "--books-root",
        "/path/to/munim/fixtures"
      ]
    }
  }
}
```

If the server does not connect, check that the paths are full paths, then read
`mcp-server-munim.log` in Claude Desktop's log folder (`%APPDATA%\Claude\logs` on Windows,
`~/Library/Logs/Claude` on macOS). Munim writes only warnings there.

### Visual Studio Code (GitHub Copilot), and other clients

For a new configuration, VS Code's reference page says to use the Copilot user file
`~/.copilot/mcp-config.json` (or `$COPILOT_HOME/mcp-config.json`), with a top-level
`mcpServers` object and, for a local server, `"type": "stdio"`, a `command` and its `args`
([VS Code MCP configuration reference](https://code.visualstudio.com/docs/copilot/reference/mcp-configuration),
dated 2 Dec 2026, read 5 Dec 2026):

```json
{
  "mcpServers": {
    "munim": {
      "type": "stdio",
      "command": "uvx",
      "args": [
        "--from",
        "/path/to/munim/dist/munim_mcp-0.1.0-py3-none-any.whl",
        "munim-mcp",
        "--books-root",
        "/path/to/munim/fixtures"
      ]
    }
  }
}
```

The same page calls the older `.vscode/mcp.json` file, with its `servers` key, the format of a
deprecated harness that is to be removed in February 2027. This configuration was not tried
in VS Code.

Any other MCP client that can start a stdio server takes the same command and arguments.

Munim can also serve Streamable HTTP: `munim-mcp --transport http --port 8765` listens on
`127.0.0.1:8765` at the path `/mcp`. The HTTP transport has no authentication: it accepts only
connections from this computer and refuses requests that come from a web page, but any program
running on the computer can call it. Use stdio, the default, unless a client can only use HTTP.

## Using your own books

### Export from TallyPrime into a folder

Munim reads a folder laid out like this:

```text
<folder>/groups.xml        required: the account groups
<folder>/ledgers.xml       required: the ledgers
<folder>/vouchers.xml      required: the vouchers for the financial year
<folder>/gstr2b/*.json     optional: GSTR-2B files downloaded from the GST portal
```

Put each client's folder inside one books root, for example `D:/books/acme-2025-26`, and start
Munim with `--books-root D:/books`. The model then opens it with `books_open` and the folder's
path.

To export from TallyPrime, follow Tally's help page
[Export Data in TallyPrime](https://help.tallysolutions.com/export-data-in-tally/) (marked
Release 7.0, last updated 3 Feb 2026; read 5 Dec 2026, when TallyPrime 7.2 was current):

1. Press **Alt+E** (Export) and choose **Configuration**. Set **Location of Import/Export
   Files** to your client's folder.
2. Press **Alt+E** and choose **Masters**. Press **C** (Configure), set **Type of Master** to
   **Accounting Masters**, choose the file format **XML (.xml)**, then press **E** (Export).
3. Press **Alt+E** and choose **Transactions**. Press **C**, set **Type of Voucher entries** to
   **All Vouchers** and the period to the financial year, choose **XML (.xml)**, then press
   **E**.
4. Rename the transactions file to `vouchers.xml`. Munim looks for group records only in
   `groups.xml` and ledger records only in `ledgers.xml`, and finds them anywhere in a file, so
   save one copy of the masters file as `groups.xml` and another as `ledgers.xml`.

What was not verified: these steps were not followed in a real TallyPrime. The help page lists
"XML (.xml)" among the export formats but does not name the field where it is chosen, and
Munim's reader, built from Tally's published XML documentation and recorded export responses,
has not yet read a file saved by TallyPrime's Export screen. If a file is refused, `books_open`
names it; please report it with made-up data
([SECURITY.md](https://github.com/SayeedAmaan06/Munim/blob/main/SECURITY.md) says how). HSN
codes and GST rates on voucher lines are read only from the places TallyPrime Release 3.0 and
later use.

### Add a GSTR-2B file

Download the GSTR-2B JSON file for the month from the GST portal and save it in the folder's
`gstr2b/` subfolder with any name ending in `.json`. Open the books again with `books_open`
(the files are read once, when the books are opened), then ask `gstr2b_reconcile` about that
month. Munim reads the file format GSTN publishes, with `data.version` "1.0", and refuses any
other version with a message rather than guess. Munim never logs in to the GST portal.

### Live Tally

Munim can also read the books straight from a running TallyPrime on the same computer. This is
off unless you start the server with `--allow-tally`:

```sh
munim-mcp --allow-tally --books-root /path/to/books
```

TallyPrime must accept XML requests: in TallyPrime, go to **Exchange > Data Synchronization**,
set **TallyPrime act as** to **Server** or **Both**, and set the port, usually 9000
([Tally's integration prerequisites](https://help.tallysolutions.com/pre-requisites-for-integrations/),
last updated 22 Aug 2025; read 1 Dec 2026). Load the company in TallyPrime. The model then
calls `books_open` with `source` set to `tally` and the company name exactly as Tally shows it.

Munim talks only to `--tally-url`, which defaults to `http://127.0.0.1:9000`, and refuses an
address on another computer unless you also pass `--allow-remote-tally`. It sends only export
requests.

### Command-line flags

`munim-mcp --help` lists them all:

| Flag | Default | Meaning |
| --- | --- | --- |
| `--books-root DIR` | none | A folder whose export folders Munim may read. Repeat for more |
| `--privacy {masked,full}` | `masked` | Whether identities are replaced by aliases (see below) |
| `--masked-text {withhold,scrub}` | `withhold` | In masked mode, withhold narrations, or return them with known identifiers replaced (best effort) |
| `--allow-tally` | off | Allow reading live books from TallyPrime |
| `--tally-url URL` | `http://127.0.0.1:9000` | TallyPrime's XML server, on this computer |
| `--allow-remote-tally` | off | Allow a `--tally-url` on another computer |
| `--state-dir DIR` | `MUNIM_STATE_DIR`, else your user data folder | Where snapshots and the alias key are kept |
| `--transport {stdio,http}` | `stdio` | How the client talks to Munim; stdio is recommended |
| `--host`, `--port` | `127.0.0.1`, `8765` | Address for `--transport http`; only this computer is allowed |
| `--version` | | Print the version |

## Privacy Policy

This is a short summary. The full policy, where every claim names the test that proves it, is
[PRIVACY.md](https://github.com/SayeedAmaan06/Munim/blob/main/PRIVACY.md).

Munim runs on your computer. It sends tool results only to the MCP client you connect it to;
the client passes them to the model it uses, which may run at a cloud provider. Munim makes no
other network call, except to Tally's HTTP server when you choose live Tally, and it collects
no telemetry.

- **In every mode**, amounts, dates, voucher numbers and GUIDs, supplier invoice numbers, item
  names, HSN codes and the names of ledgers that are not a party's account leave as they are.
- **`masked` mode, the default**, replaces every party name, PAN, GSTIN and the company name
  with a stable alias before a result is returned, and withholds free text such as narrations.
  A party can be looked up only by its alias or its exact full name. `gstin_validate` returns
  the GSTIN you passed in, unaliased.
- **`--masked-text scrub`** returns narrations with the identifiers Munim recognises replaced.
  This is best effort: a name spelt differently, a phone number or a bank account number leaves
  as written.
- **`full` mode** (`--privacy full`) sends everything as it is in the books. Use it only when
  you may share the client's books with your model provider.
- **On disk**, the state directory (`--state-dir`, else `MUNIM_STATE_DIR`, else your user data
  folder, `%LOCALAPPDATA%\munim` on Windows) holds snapshots of the books with real names, at
  most 32, and `alias.key`. Deleting the directory deletes the key too, so every alias changes.

## What Munim does not do

- It does not file any return, and it does not log in to the GST portal or any other
  government site.
- It does not write to Tally or change the books in any way. `propose_review_note` returns a
  draft as data for a person to approve elsewhere; it writes nothing.
- It does not give professional advice. Its findings are leads for a chartered accountant.
- It does not need, or send data to, any service of its own. There is no hosted version.

## Evaluations

An eval suite in [`evals/`](https://github.com/SayeedAmaan06/Munim/tree/main/evals) asks agents
40 audit questions about the ACME books, each with an exact answer, once with Munim's tools and
once with no tools, and records task success, tool calls and tokens. Its README gives the
commands. The results page is
[docs/results.md](https://github.com/SayeedAmaan06/Munim/blob/main/docs/results.md). No model
run has been recorded yet, so there are no results to report. Pull requests run the suite's own
checks, and compare a model's results before and after the change once the repository has a
model key (`.github/workflows/gate.yml`).

## Development

```sh
uv sync
uv run ruff check .
uv run ruff format --check .
uv run mypy
uv run pytest
uv run pytest -m "not slow"
uv run python -m munim.lint
uv run python scripts/check_public_api.py --check
```

`pytest -m "not slow"` skips the slow tests, which build the package and follow the
quickstart. Those build the wheel and install it into a fresh environment, so they may fetch its
dependencies from the package index; set `MUNIM_TESTS_OFFLINE=1` to forbid that.
`python -m munim.lint` checks every tool description. See
[CONTRIBUTING.md](https://github.com/SayeedAmaan06/Munim/blob/main/CONTRIBUTING.md) for the
rules a change must follow.

## More

- [SECURITY.md](https://github.com/SayeedAmaan06/Munim/blob/main/SECURITY.md): the security
  model and how to report a vulnerability.
- [PRIVACY.md](https://github.com/SayeedAmaan06/Munim/blob/main/PRIVACY.md): what data leaves
  your computer.
- [CONTRIBUTING.md](https://github.com/SayeedAmaan06/Munim/blob/main/CONTRIBUTING.md): how to
  set up, test and propose a change.
- [CHANGELOG.md](https://github.com/SayeedAmaan06/Munim/blob/main/CHANGELOG.md): what changed in
  each version.
- [docs/decisions/](https://github.com/SayeedAmaan06/Munim/tree/main/docs/decisions): why the
  main choices were made.
- [docs/public-api.md](https://github.com/SayeedAmaan06/Munim/blob/main/docs/public-api.md):
  what other software may depend on.

## Licence

Munim is released under the
[MIT licence](https://github.com/SayeedAmaan06/Munim/blob/main/LICENSE).
