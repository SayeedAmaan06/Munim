"""The one module that spells the product's name, so a rename is one mechanical change.

Owned by the lead. Agents import from here and never repeat these values.
"""

from __future__ import annotations

from typing import Final

PRODUCT: Final = "Munim"
DISTRIBUTION: Final = "munim-mcp"
SERVER_NAME: Final = "munim"
STATE_DIR_NAME: Final = "munim"
STATE_DIR_ENV: Final = "MUNIM_STATE_DIR"
ALIAS_PREFIX: Final = "MNM"

# The MCP revision this server is built to. See the plan, "What the research says".
PROTOCOL_REVISION: Final = "2026-07-28"

SCHEMA_VERSION: Final = 1

DEFAULT_PAGE_SIZE: Final = 50
MAX_PAGE_SIZE: Final = 200
MAX_DESCRIPTION_WORDS: Final = 120

# The tool list is returned in exactly this order, every time, so prompt caches stay stable.
TOOL_ORDER: Final[tuple[str, ...]] = (
    "books_open",
    "ledger_search",
    "ledger_statement",
    "voucher_get",
    "trial_balance",
    "vendor_payments",
    "gstin_validate",
    "gstr2b_reconcile",
    "hsn_summary",
    "tds_exceptions",
    "tds_disallowance",
    "propose_review_note",
)

# Each module exposes ``TOOLS: tuple[Tool[Any, Any], ...]``. A module may expose an empty tuple
# (``munim.tools.audit`` does when the tdscheck engine is not installed).
TOOL_MODULES: Final[tuple[str, ...]] = (
    "munim.sources.tool",
    "munim.tools.books",
    "munim.tools.gst",
    "munim.tools.audit",
    "munim.bridge_anumati",
)

DEFAULT_TALLY_URL: Final = "http://127.0.0.1:9000"
