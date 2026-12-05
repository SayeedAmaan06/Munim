"""The only Munim module that imports tdscheck. Importing it fails where tdscheck is not installed."""

from __future__ import annotations

from tdscheck import domain
from tdscheck.classify.keywords import KeywordClassifier
from tdscheck.classify.store import LabelStore
from tdscheck.pipeline import run_check
from tdscheck.rules.schema import RulesNotFound, rules_for

from munim.tools._audit_engine import Engine


def load() -> Engine:
    """tdscheck's pipeline, label store, keyword classifier, rule lookup by date, and book types."""
    return Engine(
        run_check=run_check,
        label_store=LabelStore,
        keyword_classifier=KeywordClassifier,
        rules_for=rules_for,
        domain=domain,
        rules_not_found=RulesNotFound,
    )
