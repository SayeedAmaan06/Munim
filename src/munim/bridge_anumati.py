"""The bridge to Anumati: ``propose_review_note``, the tier metadata Anumati reads, and the
approver-side translation of a proposal made in masked mode.

Munim cannot change anything. Anumati, its sibling project, runs the agent and holds every write
behind a human approval. This module drafts one review note (a label or a disposition for one
finding) as an Anumati ``Op`` and writes nothing. The ``Op`` names ``APPLY_TOOL``, which Anumati
implements and Munim does not. See ``docs/anumati-bridge.md``.
"""

from __future__ import annotations

import ipaddress
import unicodedata
from collections.abc import Callable
from typing import Annotated, Any, Final, Literal
from urllib.parse import urlsplit

from pydantic import BaseModel, Field, StringConstraints, ValidationError, field_validator, model_validator

from munim import docs
from munim.books import Books, fy_bounds
from munim.errors import BAD_INPUT, NOT_FOUND, STALE_HANDLE, MunimError
from munim.models import BookText, Company, Limit, Model, Party, Snapshot, SnapshotArgs, ToolDoc
from munim.privacy import ALIAS_RE, KEY_FILE, Masker, load_key
from munim.protocols import Settings, Tool, ToolContext
from munim.sources import snapshot as snapshot_store

# -- copied from Anumati -----------------------------------------------------------------------
# Source: "Governed agent runtime build plan" (Anumati's plan), section "Architecture",
# subsection "Contracts, frozen before any agent starts", file src/anumati/models.py.
# Copied 2026-12-01, field for field. Anumati is not published yet; when it is, replace these
# four definitions with ``from anumati.models import Egress, Op, Tier, ToolSpec``.

Tier = Literal["read", "propose", "write_reversible", "write_irreversible"]
"""Copy of ``anumati.models.Tier`` (Anumati plan, Contracts; copied 2026-12-01)."""

Egress = Literal["none", "internal", "external"]
"""Copy of ``anumati.models.Egress`` (Anumati plan, Contracts; copied 2026-12-01)."""


class ToolSpec(BaseModel):
    """Copy of ``anumati.models.ToolSpec`` from Anumati's plan, section Contracts, copied 2026-12-01.

    It is a copy to be replaced by an import when Anumati is published.
    """

    name: str
    tier: Tier
    egress: Egress = "none"
    input_schema: dict[str, Any]
    description: str
    description_hash: str


class Op(BaseModel):
    """Copy of ``anumati.models.Op`` from Anumati's plan, section Contracts, copied 2026-12-01.

    It is a copy to be replaced by an import when Anumati is published.
    """

    tool: str
    args: dict[str, Any]
    preview: str
    expects: dict[str, Any] = {}


# -- the contract Munim defines -----------------------------------------------------------------

APPLY_TOOL: Final = "record_review_note"
"""The Anumati-side tool that stores an approved review note. Anumati implements it; Munim never does."""

NOTE_MAX: Final = 500
MAX_EVIDENCE: Final = 20
MAX_PARTY: Final = 200
MAX_GUID: Final = 128
PREVIEW_PARTY_MAX: Final = 80
MAX_COMBINING: Final = 2  # combining marks kept after one base character in the preview
KIND_PATTERN: Final = r"^[a-z][a-z0-9_]{0,63}$"
RULE_PATTERN: Final = r"^([A-Za-z0-9][A-Za-z0-9 ._()/:-]{0,63})?$"
FY_PATTERN: Final = r"^[0-9]{4}-[0-9]{2}$"
# A voucher guid as Tally or the parser writes it. The pattern also marks it structural, so the
# server's masking never searches it for names (a company called "acme" inside "acme-guid-3").
VoucherGuid = Annotated[
    str, StringConstraints(min_length=1, max_length=MAX_GUID, pattern=r"^[^\x00-\x1f\x7f]+$")
]

SourceTool = Literal["tds_exceptions", "tds_disallowance", "gstr2b_reconcile", "hsn_summary"]
Action = Literal["confirmed", "not_an_issue", "needs_document", "needs_ca_review", "raise_with_client"]

ACTION_WORDS: Final[dict[str, str]] = {
    "confirmed": "confirmed as a real issue",
    "not_an_issue": "accepted as correct, not an issue",
    "needs_document": "needs a supporting document",
    "needs_ca_review": "needs CA review",
    "raise_with_client": "raise with the client",
}
_PARTY_TOOLS: Final = frozenset({"tds_exceptions", "tds_disallowance", "gstr2b_reconcile"})
# Rendered by common Markdown or HTML viewers; never let them reach an approver's preview.
_MARKUP: Final = frozenset("<>[]{}`*_#|~\\")
# Letters and symbols that draw as blank space (Hangul fillers, the braille blank).
_BLANKS: Final = frozenset("ᅟᅠㅤﾠ⠀")

_P = "tests/bridge/test_propose.py::"

DOC = ToolDoc(
    name="propose_review_note",
    title="Propose a review note",
    tier="propose",
    purpose="Drafts a label or disposition for one audit or GST finding, for a person to approve in Anumati",
    use_when="A finding needs a review decision",
    limits=(
        Limit(text="Writes nothing anywhere", test=_P + "test_a_call_writes_nothing"),
        Limit(
            text="Returns a proposal and never applies it",
            test=_P + "test_the_result_is_a_proposal_for_anumati",
        ),
        Limit(text=f"Note at most {NOTE_MAX} characters", test=_P + "test_a_note_over_the_cap_is_refused"),
        Limit(
            text="Refuses evidence not in the snapshot",
            test=_P + "test_evidence_not_in_the_snapshot_is_refused",
        ),
        Limit(text="Refuses a party not in the books", test=_P + "test_an_unknown_party_is_refused"),
    ),
    params={
        "handle": "From books_open",
        "source_tool": "The tool that reported the finding",
        "kind": "The finding's kind or category",
        "rule_id": "The finding's rule_id, if any",
        "party": "The finding's party or supplier; omit for hsn_summary",
        "financial_year": "Such as 2025-26",
        "evidence": f"The finding's evidence voucher_guid values, 1 to {MAX_EVIDENCE}",
        "action": ", ".join(ACTION_WORDS),
        "note": "Short reason",
    },
)


class ProposeReviewNoteArgs(SnapshotArgs):
    source_tool: SourceTool
    kind: str = Field(pattern=KIND_PATTERN)
    rule_id: str | None = Field(default=None, pattern=RULE_PATTERN)
    party: Party | None = Field(default=None, min_length=1, max_length=MAX_PARTY)
    financial_year: str = Field(pattern=FY_PATTERN)
    evidence: tuple[VoucherGuid, ...] = Field(min_length=1, max_length=MAX_EVIDENCE)
    action: Action
    note: BookText = Field(default="", max_length=NOTE_MAX)

    @field_validator("financial_year")
    @classmethod
    def _real_year(cls, value: str) -> str:
        fy_bounds(value)  # raises ValueError when the two years are not consecutive
        return value

    @model_validator(mode="after")
    def _party_where_needed(self) -> ProposeReviewNoteArgs:
        if self.party is None and self.source_tool in _PARTY_TOOLS:
            raise ValueError(f"party is required for a {self.source_tool} finding")
        return self


class ReviewNote(Model):
    """The validated proposal. ``Op.args`` is exactly its JSON form."""

    company: Company
    snapshot_handle: str
    source_tool: SourceTool
    kind: str = Field(pattern=KIND_PATTERN)
    rule_id: str | None = Field(pattern=RULE_PATTERN)
    party: Party | None = Field(max_length=MAX_PARTY)
    financial_year: str = Field(pattern=FY_PATTERN)
    evidence: tuple[VoucherGuid, ...] = Field(min_length=1, max_length=MAX_EVIDENCE)
    action: Action
    note: BookText = Field(max_length=NOTE_MAX)


class ToolRef(Model):
    """Which tool description produced a result; ``tool_specs`` gives the full metadata."""

    name: str
    description_hash: str


class ProposeReviewNoteResult(Model):
    proposal: ReviewNote
    op: Op
    tool: ToolRef


# -- checks against the snapshot ---------------------------------------------------------------


def _known_evidence(books: Books, evidence: tuple[str, ...]) -> tuple[str, ...]:
    """The guids once each, in order, when every one is a voucher of the snapshot."""
    known = {v.guid for v in books.vouchers}
    unique = tuple(dict.fromkeys(evidence))
    missing = sum(1 for g in unique if g not in known)
    if missing:
        raise MunimError(
            NOT_FOUND,
            f"Evidence vouchers not in this snapshot: {missing}.",
            "Pass the voucher_guid values exactly as the finding's evidence lists them.",
        )
    return unique


def _known_party(books: Books, party: str | None) -> str | None:
    """The party as the books spell it: a ledger, or the party ledger of a voucher."""
    if party is None:
        return None
    names = [lg.name for lg in books.ledgers] + [v.party_ledger for v in books.vouchers if v.party_ledger]
    wanted = party.strip().casefold()
    found = next((n for n in names if n.strip().casefold() == wanted), None)
    if found is None:
        raise MunimError(
            NOT_FOUND,
            "The party is not a ledger in these books.",
            "Pass the party exactly as the finding gives it, or find it with ledger_search.",
        )
    return found


# -- the preview ---------------------------------------------------------------------------------


def plain(text: str, cap: int) -> str:
    """Text as one plain line: no control, format, separator or blank-drawing characters, no
    markup, no double quotes, and at most ``MAX_COMBINING`` combining marks on one character."""
    out: list[str] = []
    marks = 0
    for char in unicodedata.normalize("NFKC", text):
        category = unicodedata.category(char)
        if category in ("Mn", "Me"):
            marks += 1
            if marks <= MAX_COMBINING:
                out.append(char)
            continue
        marks = 0
        blank = category[0] in "CZ" or char in _MARKUP or char in _BLANKS
        out.append(" " if blank else "'" if char == '"' else char)
    line = " ".join("".join(out).split())
    return line if len(line) <= cap else line[: cap - 3].rstrip() + "..."


def preview(note: ReviewNote) -> str:
    """A one-line summary for the approver, built from validated fields only.

    Text from the books or the model (party, note) is cleaned and quoted, so it cannot read as
    the summary's own words.
    """
    parts = [f"Review note on a {note.source_tool.replace('_', ' ')} finding: {note.kind.replace('_', ' ')}"]
    if note.rule_id:
        parts.append(f"rule {plain(note.rule_id, 64)}")
    if note.party is not None:
        parts.append(f'party "{plain(note.party, PREVIEW_PARTY_MAX)}"')
    count = len(note.evidence)
    parts.append(f"FY {note.financial_year}, {count} voucher{'s' if count != 1 else ''}")
    line = ", ".join(parts) + f". Decision: {ACTION_WORDS[note.action]}."
    reason = plain(note.note, NOTE_MAX)
    return f'{line} Note: "{reason}"' if reason else line


def _op(note: ReviewNote, content_hash: str) -> Op:
    return Op(
        tool=APPLY_TOOL,
        args=note.model_dump(mode="json"),
        preview=preview(note),
        expects={"content_hash": content_hash},
    )


# -- the tool ------------------------------------------------------------------------------------


async def _run(ctx: ToolContext, args: ProposeReviewNoteArgs) -> ProposeReviewNoteResult:
    snapshot, books = ctx.require()
    fields: dict[str, Any] = {
        "company": books.company,
        "snapshot_handle": snapshot.handle,
        "source_tool": args.source_tool,
        "kind": args.kind,
        "rule_id": args.rule_id or None,
        "party": _known_party(books, args.party),
        "financial_year": args.financial_year,
        "evidence": _known_evidence(books, args.evidence),
        "action": args.action,
    }
    # The note travels in ``proposal`` only, where the server applies its rule for free text. The
    # Op leaves it empty; Anumati adds it from the call's own arguments with ``for_approver``.
    op = _op(ReviewNote(**fields, note=""), snapshot.content_hash)
    reference = ToolRef(name=DOC.name, description_hash=docs.doc_hash(DOC))
    return ProposeReviewNoteResult(proposal=ReviewNote(**fields, note=args.note), op=op, tool=reference)


TOOL: Final[Tool[ProposeReviewNoteArgs, ProposeReviewNoteResult]] = Tool(
    doc=DOC, args_model=ProposeReviewNoteArgs, result_model=ProposeReviewNoteResult, run=_run
)

TOOLS: tuple[Tool[Any, Any], ...] = (TOOL,)


# -- for the Anumati side only: library calls, never a tool, never reachable by a model ----------


def input_schema(tool: Tool[Any, Any]) -> dict[str, Any]:
    """The args model's JSON schema with each parameter's meaning, as the server lists it."""
    schema: dict[str, Any] = tool.args_model.model_json_schema()
    props = schema.get("properties", {})
    for name in props:
        if name in tool.doc.params:
            props[name] = {**props[name], "description": tool.doc.params[name]}
    return schema


def egress(tool: Tool[Any, Any], settings: Settings) -> Egress:
    """Where a tool can send data. Only a tool whose result is a new snapshot (``books_open``)
    reads a source; every other tool answers from memory and reaches nothing. The source is Tally
    over HTTP only when the live source is allowed: on this computer ("internal") or on another
    host ("external"), which the command line permits only with ``--allow-remote-tally``."""
    reads_source = isinstance(tool.result_model, type) and issubclass(tool.result_model, Snapshot)
    if not reads_source or not settings.allow_tally:
        return "none"
    host = (urlsplit(settings.tally_url).hostname or "").casefold()
    if host == "localhost":
        return "internal"
    try:
        return "internal" if ipaddress.ip_address(host).is_loopback else "external"
    except ValueError:
        return "external"


def spec_for(tool: Tool[Any, Any], settings: Settings) -> ToolSpec:
    """What Anumati reads about one tool: its tier, egress, input schema and description hash."""
    doc = tool.doc
    return ToolSpec(
        name=doc.name,
        tier=doc.tier,
        egress=egress(tool, settings),
        input_schema=input_schema(tool),
        description=docs.render(doc),
        description_hash=docs.doc_hash(doc),
    )


def tool_specs(tools: tuple[Tool[Any, Any], ...], settings: Settings) -> tuple[ToolSpec, ...]:
    """The tier metadata of every tool, in the order given (pass ``registry.load_tools()``)."""
    return tuple(spec_for(tool, settings) for tool in tools)


def _refused(code: str, message: str) -> MunimError:
    return MunimError(code, message, "Ask the agent to propose the review note again.")


def _alias_masker(settings: Settings, books: Books) -> Masker:
    if not (settings.state_dir / KEY_FILE).is_file():  # never create a key here
        raise _refused(NOT_FOUND, "The proposal holds aliases, and this state directory has no alias key.")
    return Masker("masked", load_key(settings.state_dir), books)


def _real(value: object, masker: Callable[[], Masker]) -> object:
    """``value`` with every alias inside every string replaced; an unknown alias is refused."""
    if isinstance(value, list):
        return [_real(v, masker) for v in value]
    if isinstance(value, dict):
        return {k: _real(v, masker) for k, v in value.items()}
    if not isinstance(value, str) or not ALIAS_RE.search(value):
        return value
    table = masker()
    if not all(table.is_alias(token) for token in ALIAS_RE.findall(value)):
        raise _refused(NOT_FOUND, "The proposal holds an alias these books do not know.")
    return table.unmask_text(value)


def for_approver(op: Op, settings: Settings, *, note: str = "") -> Op:
    """The ``Op`` as the approver must see it: real names, and the note the agent wrote.

    Anumati's committer calls this before it shows a preview, with the ``note`` argument of the
    ``propose_review_note`` call. It reads the snapshot named in ``op`` from the state directory,
    checks that it holds the books ``op.expects`` pins, replaces every alias with its real value,
    checks the result against the books again and rebuilds the preview. It refuses rather than
    translate part of an ``Op``. Munim never calls it, and no model can reach it.
    """
    handle, pinned = op.args.get("snapshot_handle"), op.expects.get("content_hash")
    if op.tool != APPLY_TOOL or not isinstance(handle, str) or not isinstance(pinned, str):
        raise _refused(BAD_INPUT, "This is not a review note proposal.")
    snapshot, books = snapshot_store.get(handle, settings)
    if snapshot.content_hash != pinned:
        raise _refused(STALE_HANDLE, "The proposal was drafted on other books.")
    cache: list[Masker] = []

    def masker() -> Masker:
        if not cache:
            cache.append(_alias_masker(settings, books))
        return cache[0]

    try:
        draft = ReviewNote.model_validate(_real({**op.args, "note": note}, masker))
    except ValidationError:
        raise _refused(BAD_INPUT, "The proposal or its note does not have the expected shape.") from None
    if draft.company != books.company:
        raise _refused(STALE_HANDLE, "The proposal names another company.")
    party, evidence = _known_party(books, draft.party), _known_evidence(books, draft.evidence)
    return _op(draft.model_copy(update={"party": party, "evidence": evidence}), snapshot.content_hash)
