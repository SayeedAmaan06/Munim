# Rules for agents building Munim

Read this file, then your brief (the lead gives it to you), then `src/munim/models.py`,
`src/munim/protocols.py`, `src/munim/books.py`, `src/munim/util.py` and `tests/support.py`.
The build plan is kept outside this repository; its decisions are recorded in
`docs/decisions/` and in the rulings, `docs/superpowers/plans/2026-12-01-rulings.md`. Where they disagree, the rulings win over the
plan, and this file wins over both.

## What Munim is

A small, read-only MCP server. An AI agent uses it to run an accountant's checks on a firm's
books. It reads Tally (live, or a folder of exports) and GST files once into an immutable
snapshot, and twelve tools answer from that snapshot. It can never change the books.

## Working rules

- **One writer per file.** You write only the paths listed for your id below, plus your own
  tests folder. Never edit `pyproject.toml`, `AGENTS.md`, `models.py`, `protocols.py`,
  `books.py`, `util.py`, `errors.py`, `constants.py`, `docs.py`, `registry.py`,
  `tests/support.py`, `tests/conftest.py`, any `__init__.py`, or anything in `fixtures/` that
  is not yours. Every `__init__.py` stays empty: import from the module that defines the name.
- **Contract changes go through the lead.** If you need a new field, dependency, error code or
  shared helper, carry on with a private shim in your own files and put a line starting
  `CONTRACT-REQUEST:` in your final report.
- **Test first.** Write the failing test, watch it fail, then write the code.
- **Your own worktree.** From the repository root, `git worktree add .worktrees/<id> -b agent/<id>`,
  then work only inside `.worktrees/<id>`. Run `uv sync` there first.
  Do not push, do not merge, do not switch branches, do not touch `main` or another worktree.
  Never use `git stash`: every worktree shares one stash list.
  Do not dispatch subagents.
- **Done means all of this passes in your worktree:** `uv sync`, `uv run ruff check .`,
  `uv run ruff format --check .`, `uv run mypy`, `uv run pytest`. Coverage of your own modules
  is 80% or higher (`uv run pytest --cov=munim.<module> tests/<your area>`).
- **Commit on your branch**, one conventional commit (`feat: ...`). Add no attribution or co-author line to any commit message.
- **Final report:** write it to `.superpowers/reports/<id>.md` under the repository root: branch,
  commit sha, files written, number of tests, each test your brief names and where it lives,
  every `CONTRACT-REQUEST`, every `UPSTREAM-NOTE:` (a bug or doc gap you met in a dependency,
  with a reproduction), and anything you could not finish or verify. Say plainly what failed.
  Then reply in at most ten lines: status (DONE, DONE_WITH_CONCERNS, BLOCKED), branch, commit,
  a one-line test summary, concerns.

## Code rules

- Python 3.11+, fully typed, `mypy --strict` clean. No `Any` where a real type is known.
- Runtime dependencies are exactly: mcp, pydantic, lxml, httpx, platformdirs, anyio, uvicorn. Ask before adding.
- Data is immutable: frozen dataclasses and frozen pydantic models. Build a copy, never mutate.
- Functions under 50 lines, files under 400 lines (800 is the ceiling), nesting under 4.
- **Money is `Decimal`, quantised to 0.01.** Never a float, anywhere. Every reported total is
  computed in code with `munim.util.total` and rendered with `munim.util.money`.
- **No write path to any books, anywhere.** The only request ever sent to Tally is an Export.
- **No tax rate, limit, due date or file field without a source.** Rates and limits come only
  from tdscheck's sourced rule tables. File fields come only from `docs/formats/` and the
  official samples in `fixtures/`. Where a source is missing, stop and say so in your report.
- **A tool returns data, never instructions.** No result text addresses the model. Text copied
  from the books (a narration, a name) is returned inside a typed field, never interpreted.
- **A tool never masks.** It works on real values. Mark each identifying string field with the
  types in `models.py` (`Party`, `LedgerName`, `Pan`, `Gstin`, `Company`, `BookText`). The
  server alone applies privacy.
- **A tool never touches the disk or the network.** Only `books_open` does, through a `Source`.
- Raise `MunimError(code, message, fix)` for anything the caller can act on. `fix` is one
  sentence that names the remedy. Any other exception is a bug.
- No client data in logs or exception text. Use `logging.getLogger("munim.<module>")`; never
  `print` outside the CLI.
- No network in tests: use `httpx.MockTransport`. The one exception is `tests/packaging/`,
  which installs the built wheel and so may fetch its dependencies from the package index. No real taxpayer's data in any fixture.
- The dev machine is Windows and CI runs Windows, macOS and Linux. Open every file with
  `encoding="utf-8"`, write with `newline="\n"`, build paths with `pathlib`, and start child
  processes with `sys.executable` in tests. Never write files with PowerShell's `Set-Content`
  or `Out-File`: they add a byte-order mark.
- Handle errors explicitly. Never swallow one silently.

## How a tool is built

```python
DOC = ToolDoc(
    name="ledger_search",
    title="Search ledgers",
    tier="read",
    purpose="...",
    use_when="...",
    limits=(
        Limit(
            text="Returns at most 200 rows a call.",
            test="tests/tools/test_books.py::test_search_page_is_bounded",
        ),
    ),
    params={"handle": "...", "query": "..."},
)


class LedgerSearchArgs(PagedArgs):
    query: str


class LedgerSearchResult(Model):
    rows: tuple[LedgerRow, ...]
    page: Page


async def _run(ctx: ToolContext, args: LedgerSearchArgs) -> LedgerSearchResult:
    snapshot, books = ctx.require()
    ...


TOOLS: tuple[Tool[Any, Any], ...] = (
    Tool(doc=DOC, args_model=LedgerSearchArgs, result_model=LedgerSearchResult, run=_run),
)
```

- Every tool but `books_open` takes `handle` (derive from `SnapshotArgs` or `PagedArgs`).
- Every list result carries a `Page`, built with `util.paginate`. The cursor scope must name
  the tool, the handle and every filter. Default 50 rows, at most 200. Totals cover every row
  of the query, not the page. `format` is `concise` (the default) or `detailed`.
- Every figure carries `Evidence`: the voucher guid, number, date and ledger it rests on.
- `ToolDoc`: `purpose`, `use_when`, at least one `Limit`, and a meaning for every parameter in
  the args model. `docs.render(doc)` must be 120 words or fewer. Each `Limit.test` is the
  pytest node id of a test that exists, passes and proves the code enforces that limit.
  State only limits the code enforces.
- Write the `ToolDoc` before the code. It is the specification.

## Export folder layout (the "files" source)

```
<folder>/groups.xml  ledgers.xml  vouchers.xml     required: Tally XML exports
<folder>/gstr2b/*.json                             optional: GSTR-2B downloads
```

`fixtures/acme/` is such a folder: the synthetic company "Acme Traders", financial year
2025-26, with seeded TDS problems (listed at the top of `fixtures/acme/generate.py`). In
Wave 1 agent A6 adds GST purchase vouchers for October 2025 (the documents listed in
`fixtures/gstr2b/acme_2025_10.md`) and new ledgers for them. So never assert a whole-book
count or a whole-book total on ACME: assert on named ledgers and dated ranges.

## Module map: who owns what, and the import path others use

| Id | Owns | Public names |
| --- | --- | --- |
| lead | `models.py` `protocols.py` `books.py` `util.py` `errors.py` `constants.py` `docs.py` `registry.py` `pyproject.toml` `tests/support.py` `tests/contracts/` | the contracts |
| A1 | `sources/` `tests/sources/` | `munim.sources.snapshot.{open_books, get}`, `munim.sources.tally.TallySource`, `munim.sources.files.FolderSource`, `munim.sources.tool.TOOLS` (`books_open`) |
| A2 | `tools/books.py` (and `tools/_books_*.py` helpers) `tests/tools/test_books*.py` | `munim.tools.books.TOOLS` |
| A3 | `tools/audit.py` (and `tools/_audit_*.py` helpers) `tests/tools/test_audit*.py` | `munim.tools.audit.TOOLS` |
| A4 | `tools/gst.py` `gst/` `tests/gst/` | `munim.tools.gst.TOOLS`, `munim.gst.gstin.validate`, `munim.gst.gstr2b.parse` |
| A5 | `server.py` `privacy.py` `cli.py` `tests/server/` | `munim.server.build_server`, `munim.privacy.Masker`, `munim.cli.main` |
| A6 | `tally/` `fixtures/acme/` `fixtures/tally/` `tests/tally/` `docs/formats/tally.md` | `munim.tally.parse.{parse_groups, parse_ledgers, parse_vouchers, TallyError}`, `munim.tally.requests.*` |
| B1 | `lint.py` `tools.lock` `tests/lint/` | `munim.lint.{lint_tools, write_lock, check_lock}` |
| B2 | `evals/` `docs/results.md` `tests/evals/` | the eval suite |
| B3 | `.github/workflows/release.yml` and `gate.yml`, `server.json`, `README.md`, `tests/packaging/` | the release |
| B4 | `bridge_anumati.py` `tests/bridge/` | `munim.bridge_anumati.TOOLS` (`propose_review_note`) |
