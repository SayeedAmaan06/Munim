# Munim evals

Does an agent with Munim's tools answer audit questions about a firm's books better than the
same model with no tools, and at what cost in tool calls and tokens? Results: [`docs/results.md`](../docs/results.md).

## Run it

One command records a run of both arms, the comparison, the benchmark audit and the results page:

```sh
uv sync --group evals
uv run --group evals python -m evals.run           # prints cases, arms and the token bound; runs nothing
uv run --group evals python -m evals.run --yes     # runs it with the real model (needs ANTHROPIC_API_KEY)
```

Options: `--trials 3` (repetitions per case, default 1; use 3 or more for a headline result),
`--model claude-opus-5-5` (default `claude-sonnet-5-5`), `--effort medium` (default `high`),
`--arms no_tools,munim,munim_masked,munim_empty` (default `no_tools,munim`), `--cache-dir DIR`
(resume a run from Kasauti's output cache). A real run needs `--yes`, because it spends money: the
plan printed first gives the number of cases, arms and trials and an upper bound on tokens from the
configured limits. A real run is refused from an uncommitted checkout (`--allow-dirty` overrides),
and a run with any infrastructure error (an API error, a crash) is not published unless
`--allow-incomplete` is passed, in which case the page says so at the top.

With no key, `--client scripted:perfect` (or `scripted:wrong`) runs the whole pipeline with a scripted
client and no network. Its numbers measure the pipeline, never a model.

The same arms through Kasauti's own command line (each suite is one arm):

```sh
export MUNIM_EVAL_CONFIRMED=1                      # the target refuses a real model call without it
uv run --group evals kasauti run --config evals/kasauti.yaml --suite no_tools --out no_tools.json
uv run --group evals kasauti run --config evals/kasauti.yaml --suite munim --out munim.json
uv run --group evals kasauti compare --config evals/kasauti.yaml --base no_tools.json --head munim.json --out cmp.json
uv run --group evals kasauti audit --config evals/kasauti.yaml --suite munim --run munim.json
```

Kasauti's own `compare` drops errored cases from the pairing; the results page does not (see below).

## In CI (the eval-gate workflow)

No key and no network is needed for these, and every file they read is committed:

```sh
uv sync --locked --dev --group evals
uv run pytest tests/evals
uv run kasauti validate --config evals/kasauti.yaml
uv run kasauti audit --config evals/kasauti.yaml --suite munim --run tests/evals/data/selftest/munim.json
```

`tests/evals` holds the no-network audit itself: a null target and the empty server must fail the
suite (`test_a_null_target_fails_the_suite`, `test_an_empty_server_fails_the_suite`,
`test_the_gate_audit_command_passes_on_the_committed_self_test_run`).

## Regenerating the self-test and the page

The committed self-test (`tests/evals/data/selftest/`) and `docs/results.md` record the commit and
the `tools.lock` hash they were built from, and a test fails when they no longer match. On a
committed, clean tree:

```sh
uv run python -m tests.evals.make_sample     # records the scripted run and rebuilds docs/results.md
git add tests/evals/data/selftest docs/results.md && git commit -m "chore: regenerate the eval self-test"
```

A run is incomplete (and is not published without `--allow-incomplete`) when any case hit an
infrastructure error (an API error, a crash, books the server could not open), when a case of the
cases file is missing from a run file, or when a case was not run for any reason other than the
private TDS engine being absent.

## What is in here

| File | What it does |
| --- | --- |
| `cases.jsonl` | 40 cases, written by `build_cases.py`; never edit by hand |
| `build_cases.py`, `specs_*.py`, `derive.py`, `rawbooks.py` | The questions, and each answer computed from the raw fixture (`fixtures/acme`, read with the standard library, never with Munim's parser), its GSTR-2B file, its expected-answer file and the generator's seed text. No answer comes from a Munim tool, and no tax rate or due date is typed: TDS answers come from the seed text |
| `kasauti.yaml` | One suite per arm: same cases, same check, same gate |
| `target.py`, `arms.py`, `agent.py`, `toolhost.py`, `prompt.py` | Kasauti's `python` target: the agent loop, the arms, and Munim's real server in process through the MCP SDK's client |
| `clients.py`, `config.py` | The Anthropic client (Messages API, tool use, prompt caching) and the scripted client; limits and settings |
| `checks.py`, `scoring.py`, `answers.py` | Kasauti's `custom` check: strict exact match by kind, no LLM judge |
| `run.py`, `provenance.py`, `summary.py`, `figures.py`, `report.py` | The runner, what a run was made from, the run summary, the statistics (Kasauti's) and the results page |
| `leaks.py`, `scripts.py` | The leak search used by the tests, and the scripted agents |

## The arms

All arms get the same system prompt, the same model and the same limits: 10 model calls, 8000
output tokens a call, 250,000 input tokens in all, 16 tool calls, tool results cut at 24,000
characters. The user prompt gives the company, the year and the question; each question ends by
stating the form of the answer it wants.

- `no_tools`: no tools, and no mention of books it cannot read.
- `munim`: Munim's tools, served by the real server in process, full privacy mode. The harness calls
  `books_open` itself and gives the model only the snapshot handle, so no local path goes to the API.
- `munim_masked`: the same in masked mode. A name given as an alias is mapped back to the party it
  stands for by the server's own Masker for that snapshot before scoring.
- `munim_empty`: a server that lists no tools; with no books to open it sends what `no_tools` sends.
  It must fail the suite (Zhu et al., 2025). The tests and the self-test run it; a real run does not.

## Choices worth knowing

- **Scoring is strict.** The shared system prompt asks for a last line `ANSWER: ...`; only that line
  is scored. Amounts lose currency signs and words and either digit grouping, dates are read in the
  common written forms, yes or no must be exactly that, sets are order-free, "none" is exact. A remark
  on the line fails it. Review the first real run's wrong answers (kept in the summary) by hand.
- **Denominators.** Every case an arm ran stays in its denominator: an error, a refusal or a stop at a
  limit counts as a failed case, and the page breaks the outcomes down by status. Both arms always
  share the same case ids; the summary refuses arms that ran different cases or models.
- **TDS engine.** Five cases need the private audit engine. Without it they are not run in any arm,
  the page says how many ran, and a full 40-case result needs the engine installed.
- **Prompt caching and tokens.** A cache breakpoint sits on the system prompt (which, in the API's
  order, follows the tool list, so both are cached) and the request-level automatic breakpoint covers
  the growing conversation. Input tokens are `input_tokens + cache_read_input_tokens +
  cache_creation_input_tokens`, as the prompt-caching documentation defines the total; all are
  recorded on each model-call trace event.
- **No temperature.** The request sets none; repetitions (`--trials`) measure run-to-run spread.
  Kasauti's statistics and its audit use seed 0. The SDK retries 2 times with a 600 s timeout per
  request; both are in `config.Limits` and recorded with each run.
- **No server-side refusal fallback.** A refusal is recorded as a failed case with status `refusal`,
  because a silent switch to another model would change the model under test.
- **Provenance.** Each run's `meta.json` records the config, cases, prompt and `tools.lock` hashes,
  Munim's version and commit, the model as configured (and the summary the model the API returned),
  the date, the limits and the seed. The page refuses a recorded run made on another case file.
- **Output cache.** `kasauti.yaml` has no `fingerprint` globs, because the server's source lies
  outside this folder; `evals.run` gives each run a fresh cache folder unless `--cache-dir` resumes one.
