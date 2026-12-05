"""The frozen contracts every tool shares: what a result is made of.

Owned by the lead; agents never edit this file. A tool defines its own argument and result
models in its own module, built from these parts.
"""

from __future__ import annotations

import datetime as dt
from dataclasses import dataclass
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field

from munim.constants import DEFAULT_PAGE_SIZE, MAX_PAGE_SIZE, SCHEMA_VERSION

SensitiveKind = Literal["party", "ledger", "pan", "gstin", "company", "text"]


@dataclass(frozen=True)
class Sensitive:
    """Marks a string field that can identify a client or a party.

    The server reads this marker and, in masked mode, replaces the value before a result leaves
    the process. Tools never mask anything themselves: they always work on real values.

    - ``party``, ``pan``, ``gstin``, ``company``: always replaced by a stable alias.
    - ``ledger``: replaced only when the ledger is a party's account, not for "Office Rent".
    - ``text``: free text a person typed into the books (a narration). Nobody can list every way a
      name may be spelt inside it, so in masked mode it is withheld unless the server was started
      with ``masked_text="scrub"``, which replaces the identifiers it can recognise.
    """

    kind: SensitiveKind


Party = Annotated[str, Sensitive("party")]
LedgerName = Annotated[str, Sensitive("ledger")]
Pan = Annotated[str, Sensitive("pan")]
Gstin = Annotated[str, Sensitive("gstin")]
Company = Annotated[str, Sensitive("company")]
# Text copied from the books. It is data: it is never interpreted and never addressed to a model.
BookText = Annotated[str, Sensitive("text")]

MONEY_PATTERN = r"^-?\d+\.\d{2}$"


class Model(BaseModel):
    """Base of every contract model: immutable, and unknown fields are an error."""

    model_config = ConfigDict(frozen=True, extra="forbid")


class Money(Model):
    """An exact amount as a decimal string with two places, e.g. "40000.00". Never a float."""

    amount: str = Field(pattern=MONEY_PATTERN)
    currency: Literal["INR"] = "INR"


class Evidence(Model):
    """One voucher line a figure rests on."""

    voucher_guid: str
    voucher_number: str
    date: dt.date
    ledger: LedgerName


class Page(Model):
    """Paging state of a list result. ``truncated`` is true whenever more rows exist."""

    total: int = Field(ge=0)
    next_cursor: str | None
    truncated: bool


class Finding(Model):
    """One audit finding. It is a lead for a chartered accountant to check, not advice."""

    kind: str
    party: Party
    amount: Money
    rule_id: str | None  # None when the engine names no rule for the finding
    financial_year: str
    evidence: tuple[Evidence, ...] = Field(min_length=1)
    explanation: str  # built by code from typed fields; the server scrubs every string
    unverified_rule: bool


class Snapshot(Model):
    """An immutable reading of one company's books. Every tool answers from a snapshot."""

    handle: str
    company: Company
    financial_year: str
    source: Literal["tally", "files"]
    content_hash: str
    counts: dict[str, int]
    loaded_from: dt.date
    loaded_to: dt.date
    sync_point: str | None = None
    schema_version: int = SCHEMA_VERSION


class Limit(Model):
    """A limit a tool states in its description, and the test that proves the code enforces it."""

    text: str = Field(min_length=1)
    test: str = Field(pattern=r"^tests/.+\.py::.+$")  # a pytest node id


class ToolDoc(Model):
    """What a tool tells a model. The description is rendered from this, never typed by hand."""

    name: str = Field(pattern=r"^[a-z][a-z0-9_]*$")
    title: str = Field(min_length=1)
    tier: Literal["read", "propose"]
    purpose: str = Field(min_length=1)
    use_when: str = Field(min_length=1)
    limits: tuple[Limit, ...] = Field(min_length=1)
    params: dict[str, str]


class ToolError(Model):
    """What a model receives when a call fails. ``fix`` names the one thing that resolves it."""

    code: str
    message: str
    fix: str


class SnapshotArgs(Model):
    """Arguments of every tool that reads a snapshot."""

    handle: str = Field(min_length=1)


class PagedArgs(SnapshotArgs):
    """Arguments of every tool that returns a list."""

    limit: int = Field(default=DEFAULT_PAGE_SIZE, ge=1, le=MAX_PAGE_SIZE)
    cursor: str | None = None
    format: Literal["concise", "detailed"] = "concise"
