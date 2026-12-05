"""Rewrite the committed pipeline self-test sample: ``python -m tests.evals.make_sample``.

It records a scripted-client run of the default arms (no network, no key) and copies the
Kasauti run files into ``tests/evals/data/selftest/``, with this checkout's path replaced by
``<repo>`` so no machine path is committed. Then it rebuilds ``docs/results.md``.
"""

from __future__ import annotations

import json
import shutil
import tempfile
from pathlib import Path

import pytest

from evals import report, run
from tests.evals.conftest import engine_absent

SAMPLE = report.SELFTEST
STAMP = "selftest"
ARMS = "no_tools,munim,munim_empty"


def scrub(text: str) -> str:
    for path, mark in ((str(report.REPO), "<repo>"), (str(Path.home()), "<home>")):
        text = text.replace(json.dumps(path)[1:-1], mark).replace(path, mark)
    return text


def make(dest: Path = SAMPLE) -> int:
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
        out = Path(tmp) / "run"
        with pytest.MonkeyPatch.context() as mp:
            engine_absent(mp)  # the committed self-test is the same on every machine
            code = run.main(["--client", "scripted:perfect", "--arms", ARMS, "--out", str(out)], stamp=STAMP)
        if code != 0:
            return code
        if dest.exists():
            shutil.rmtree(dest)
        dest.mkdir(parents=True)
        for path in sorted(out.glob("*.json")):
            if path.name.startswith("script-"):
                continue
            (dest / path.name).write_text(
                scrub(path.read_text(encoding="utf-8")), encoding="utf-8", newline="\n"
            )
    return report.main([])


if __name__ == "__main__":
    raise SystemExit(make())
