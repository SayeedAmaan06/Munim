"""Build ``evals/cases.jsonl``: 40 audit questions on the ACME books, each answer computed by code.

Run ``uv run python -m evals.build_cases`` to rewrite the file; a test regenerates it and
compares. Every expected answer comes from ``evals.derive`` (the parsed fixture, its GSTR-2B
download, its expected-answer file and the generator's seed text), never from a Munim tool and
never typed.

Tags: ``family:<f>``, ``difficulty:<d>``, and ``tds_engine`` for a case whose TDS answer needs
the optional audit tools (the private engine), else ``core``.
"""

from __future__ import annotations

import json
from pathlib import Path

from evals.specs_base import Facts, Spec, facts
from evals.specs_books import AGGREGATIONS, LOOKUPS, NEGATIVES
from evals.specs_tax import GST, MULTISTEP, TDS

OUT = Path(__file__).with_name("cases.jsonl")
COMPANY = "Acme Traders"
FINANCIAL_YEAR = "2025-26"
FORM_LEAD = "Answer with "
FAMILIES = ("lookup", "aggregation", "gst", "tds", "multistep", "negative")
SPECS: tuple[Spec, ...] = (*LOOKUPS, *AGGREGATIONS, *GST, *TDS, *MULTISTEP, *NEGATIVES)


def case(spec: Spec, f: Facts) -> dict[str, object]:
    question = spec.question(f) if callable(spec.question) else spec.question
    return {
        "id": spec.id,
        "input": {
            "question": f"{question} {FORM_LEAD}{spec.answer_format}.",
            "company": COMPANY,
            "financial_year": FINANCIAL_YEAR,
            # Read by the target to decide whether the case can run; never shown to the model.
            "requires": ["tds_engine"] if spec.engine else [],
        },
        "expected": {"kind": spec.kind, "answer": spec.answer(f)},
        "tags": [
            f"family:{spec.family}",
            f"difficulty:{spec.difficulty}",
            "tds_engine" if spec.engine else "core",
        ],
    }


def render() -> str:
    """The whole case file, one JSON object per line."""
    f = facts()
    return "".join(json.dumps(case(spec, f), ensure_ascii=False) + "\n" for spec in SPECS)


def main() -> None:
    OUT.write_text(render(), encoding="utf-8", newline="\n")


if __name__ == "__main__":
    main()
