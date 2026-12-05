## What this changes

<!-- One or two sentences. Link the issue if there is one. -->

## Checklist

- [ ] Tests were written first and pass: `uv run pytest --cov --cov-fail-under=80`.
- [ ] `uv run ruff check .`, `uv run ruff format --check .` and `uv run mypy` pass.
- [ ] No write path to any books. Every request to Tally is still an export request.
- [ ] No tax rate, limit or file field without a recorded source.
- [ ] Money stays `Decimal`, quantised to 0.01.
- [ ] No real client data (PAN, GSTIN, party names, books) in code, fixtures, logs or this description.
- [ ] If a tool description changed, `tools.lock` is updated in this pull request.
- [ ] If the public surface changed (`docs/public-api.md`), the version is bumped and the lock regenerated.
- [ ] If this makes or reverses a significant choice, a record is added in `docs/decisions/`.
- [ ] `CHANGELOG.md` has a line under Unreleased.
