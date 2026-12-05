"""The five books tools: ledger_search, ledger_statement, voucher_get, trial_balance, vendor_payments.

Each tool lives in its own ``_books_*`` module; this module only lists them in their fixed order.
"""

from __future__ import annotations

from typing import Any

from munim.protocols import Tool
from munim.tools import _books_search, _books_statement, _books_trial, _books_vendors, _books_voucher

TOOLS: tuple[Tool[Any, Any], ...] = (
    _books_search.TOOL,
    _books_statement.TOOL,
    _books_voucher.TOOL,
    _books_trial.TOOL,
    _books_vendors.TOOL,
)
