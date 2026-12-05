"""Masked mode: replace PAN, GSTIN, party names and the company name before a result leaves.

The server alone applies privacy (ruling R5). Tools work on real values and mark identifying
fields with the ``Sensitive`` types in ``munim.models``; this module reads those markers.

An alias is a keyed hash (``munim.privacy_key``) of the value's normalised form, so the same
value always gets the same alias and nobody without the key can test a guess. Aliases have a
fixed length, so they do not reveal how long a name is.

A ``Masker`` learns every identifier in one snapshot when it is built (party ledgers, every PAN
and GSTIN on ledgers and vouchers, the company, and the suppliers inside GSTR-2B files) and never
changes afterwards. The alias table is never stored: it is rebuilt from the books on disk under
the same key, so any process sharing the state directory translates the same aliases.

Masking a result walks it by type. A marked field is aliased (or, for free text, withheld or
scrubbed). Every other plain string is searched for known identifiers, but never a structural one:
a field with a pattern or format, a literal or enum, money, a date, or a handle, hash, cursor,
guid or period, so a party named "2025" cannot rewrite a date.
"""

from __future__ import annotations

import enum
import hashlib
import hmac
import logging
import re
import types
from collections.abc import Mapping
from pathlib import Path
from typing import Annotated, Any, Final, Literal, Union, get_args, get_origin

from pydantic import BaseModel

from munim.books import PARTY_GROUPS, Books, primary_group
from munim.constants import ALIAS_PREFIX
from munim.errors import MunimError
from munim.gst.gstr2b import parse as parse_gstr2b
from munim.models import Money, Sensitive, SensitiveKind, ToolError
from munim.privacy_key import KEY_BYTES, KEY_FILE, cursor_key, load_key
from munim.privacy_match import (
    GSTIN_RE,
    MAX_SCRUB_CHARS,
    SKELETON_MIN_CHARS,
    AliasKind,
    Matcher,
    Skeleton,
    Span,
    Text,
    apply_spans,
    fits,
    has_format,
    id_key,
    id_kind,
    id_spans,
    name_key,
    name_tokens,
    redact_ids,
    structured,
    usable_in_text,
)
from munim.protocols import MaskedText, Privacy

__all__ = [
    "ALIAS_RE",
    "KEY_BYTES",
    "KEY_FILE",
    "STRUCTURAL_FIELDS",
    "WITHHELD_TEXT",
    "Masker",
    "cursor_key",
    "load_key",
    "redact_ids",
]

logger = logging.getLogger("munim.privacy")

ALIAS_HEX_DIGITS: Final = 16
ALIAS_RE: Final = re.compile(re.escape(ALIAS_PREFIX) + rf"-[PCAG]-[0-9a-f]{{{ALIAS_HEX_DIGITS}}}")
_COMPANY_ALIAS: Final = f"{ALIAS_PREFIX}-C-"
# Replaces free text from the books in masked mode when text is withheld, and any string too long
# to scrub. A constant: it never depends on the text it replaces.
WITHHELD_TEXT: Final = "[text withheld in masked mode]"
# Fields that hold an identifier made by code or a fixed vocabulary: never searched for names.
STRUCTURAL_FIELDS: Final = frozenset(
    {
        "handle",
        "snapshot_handle",
        "content_hash",
        "cursor",
        "next_cursor",
        "voucher_guid",
        "guid",
        "sync_point",
        "financial_year",
        "period",
        "source",
        "code",
        "kind",
        "rule_id",
    }
)
_KIND_LETTER: Final[Mapping[SensitiveKind, AliasKind]] = {
    "party": "P",
    "ledger": "P",
    "company": "C",
    "pan": "A",
    "gstin": "G",
    "text": "P",
}


class Masker:
    """Applies the privacy mode to one snapshot's results and arguments.

    In ``full`` mode every method returns its input unchanged. In ``masked`` mode the known
    identifiers are learned from the books when the masker is built; it never changes afterwards,
    so masking does not depend on the order of calls and one masker is safe to share.
    """

    def __init__(
        self,
        privacy: Privacy,
        key: bytes | None = None,
        books: Books | None = None,
        masked_text: MaskedText = "withhold",
    ) -> None:
        if privacy == "masked" and (key is None or len(key) != KEY_BYTES):
            raise ValueError("masked mode needs the alias key")
        self.privacy: Privacy = privacy
        self.masked_text: MaskedText = masked_text
        self._key = key or b""
        self._by_key: dict[str, str] = {}  # normalised value -> alias
        self._real: dict[str, str] = {}  # alias -> the value as first spelt in the books
        self._names: dict[tuple[str, ...], str] = {}  # name tokens -> alias
        self._public: frozenset[str] = frozenset()
        # Voucher guids, numbers and supplier references: identifiers the net never rewrites.
        self._protected: frozenset[str] = frozenset()
        if privacy == "masked" and books is not None:
            self._learn(books)
        usable = {tokens: alias for tokens, alias in self._names.items() if usable_in_text(tokens)}
        self._tokens = Matcher(usable)
        glued = {tuple("".join(t)): a for t, a in usable.items() if len("".join(t)) >= SKELETON_MIN_CHARS}
        self._glued = Matcher(glued if masked_text == "scrub" else {})

    @classmethod
    def for_books(
        cls, privacy: Privacy, state_dir: Path, books: Books | None, masked_text: MaskedText = "withhold"
    ) -> Masker:
        """A masker for these books; the key is read from the state directory in masked mode."""
        if privacy == "full":
            return cls("full")
        return cls("masked", load_key(state_dir), books, masked_text)

    @property
    def active(self) -> bool:
        return self.privacy == "masked"

    # -- the alias table (built once) ------------------------------------------------------------

    def _hash(self, kind: AliasKind, normal: str) -> str:
        mac = hmac.new(self._key, f"{kind}\x00{normal}".encode(), hashlib.sha256).hexdigest()
        return f"{ALIAS_PREFIX}-{kind}-{mac[:ALIAS_HEX_DIGITS]}"

    @staticmethod
    def _normal(kind: AliasKind, value: str) -> str:
        return id_key(value) if kind in ("A", "G") else name_key(value)

    def alias(self, kind: AliasKind, value: str) -> str:
        """The stable alias of a value. Pure: it stores nothing."""
        known = self._known(value)
        if known is not None:
            return known
        normal = self._normal(kind, value)
        if normal:
            return self._hash(kind, normal)
        return self._hash(kind, value) if value.strip() else value

    def _known(self, value: str) -> str | None:
        if id_kind(value):
            hit = self._by_key.get(id_key(value))
            if hit is not None:
                return hit
        return self._by_key.get(name_key(value))

    def _remember(self, kind: AliasKind, value: str) -> None:
        normal = self._normal(kind, value)
        if not normal or normal in self._by_key:
            return
        alias = self._hash(kind, normal)
        if alias in self._real:
            raise RuntimeError("two values share an alias")
        self._by_key[normal] = alias
        self._real[alias] = value.strip()
        tokens = name_tokens(value)
        if kind in ("P", "C") and tokens:
            self._names.setdefault(tokens, alias)

    def _remember_id(self, value: str | None) -> None:
        if value and value.strip():
            kind = id_kind(value) or ("G" if len(id_key(value)) == 15 else "A")
            self._remember(kind, value)

    def _learn(self, books: Books) -> None:
        public: set[str] = set()
        masters = {name_key(ledger.name) for ledger in books.ledgers}
        for ledger in books.ledgers:
            if primary_group(ledger, books.groups) in PARTY_GROUPS:
                self._remember("P", ledger.name)
            else:
                public.add(name_key(ledger.name))
            self._remember_id(ledger.pan)
            self._remember_id(ledger.gstin)
        for voucher in books.vouchers:
            self._remember_id(voucher.party_gstin)
            # A ledger the books name with no master record is treated as a party: over-masking
            # is the safe side.
            for name in (voucher.party_ledger, *(entry.ledger for entry in voucher.entries)):
                if name.strip() and name_key(name) not in masters:
                    self._remember("P", name)
        self._learn_documents(books)
        self._remember("C", books.company)
        self._public = frozenset(public - set(self._by_key))
        self._protected = frozenset(
            value.strip()
            for voucher in books.vouchers
            for value in (voucher.guid, voucher.number, voucher.reference)
            if value.strip()
        )

    def _learn_documents(self, books: Books) -> None:
        for document in books.documents:
            for match in GSTIN_RE.finditer(document.text.casefold()):
                self._remember_id(match.group(0).upper())
            if document.kind != "gstr2b":
                continue
            try:
                parsed = parse_gstr2b(document.text, document.name)
            except MunimError:
                logger.warning("a GSTR-2B file could not be read for masking; its names are not learned")
                continue
            self._remember_id(parsed.recipient_gstin)
            for doc in parsed.documents:
                self._remember("P", doc.supplier_name)
                self._remember_id(doc.supplier_gstin)

    # -- text ------------------------------------------------------------------------------------

    def scrub(self, text: str, *, glued: bool = False) -> str:
        """Text with every known identifier and anything shaped like a PAN or GSTIN aliased.

        Matching ignores case, Unicode width, invisible characters, and any separators between
        the words of a name or inside a PAN or GSTIN. With ``glued`` (scrub mode) a name of six or
        more letters is also found with no separators at all. It is best effort, and text longer
        than ``MAX_SCRUB_CHARS`` is withheld instead.
        """
        if not self.active or not text:
            return text
        if len(text) > MAX_SCRUB_CHARS:
            return WITHHELD_TEXT
        found = Text.of(text)
        spans = [
            Span(start, end, self._by_key.get(ident) or self._hash(kind, ident))
            for start, end, kind, ident in id_spans(found, self._by_key.__contains__)
        ]
        for first, end, alias in self._tokens.find(found.words()):
            spans.append(Span(*found.span(first, end - 1), alias))
        if glued:
            skeleton = Skeleton.of(found)
            for first, end, alias in self._glued.find(skeleton.text):
                spans.append(
                    Span(skeleton.original(found, first), skeleton.original(found, end - 1) + 1, alias)
                )
        if text.strip() in self._protected and all(s.alias.startswith(_COMPANY_ALIAS) for s in spans):
            # A voucher guid, number or reference of these books is kept as it is, so a model can
            # pass it back; only a party's name, a PAN or a GSTIN inside it is still replaced.
            return text
        return apply_spans(text, spans)

    def mask_text(self, value: str) -> str:
        """Free text from the books: withheld, or scrubbed, as the server was started."""
        if not self.active:
            return value
        return WITHHELD_TEXT if self.masked_text == "withhold" else self.scrub(value, glued=True)

    def mask_field(self, kind: SensitiveKind, value: str) -> str:
        """A marked value as its kind says. A ledger that is not a party's account is kept."""
        if not self.active:
            return value
        if kind == "text":
            return self.mask_text(value)
        if ALIAS_RE.fullmatch(value.strip()):
            return value  # already an alias (perhaps a guess passed in): never echoed differently
        if kind == "ledger" and name_key(value) in self._public:
            return value
        return self.alias(id_kind(value) or _KIND_LETTER[kind], value)

    # -- results ---------------------------------------------------------------------------------

    def mask_result(self, result: BaseModel) -> dict[str, Any]:
        """The result as JSON data, masked as the module docstring says."""
        if not self.active:
            return result.model_dump(mode="json", by_alias=True)
        marked = self._walk(result, type(result), None, free=False)
        if not isinstance(marked, BaseModel):  # pragma: no cover - _walk keeps the model type
            raise TypeError("masking changed the result type")
        return marked.model_dump(mode="json", by_alias=True)

    def mask_error(self, error: ToolError) -> dict[str, Any]:
        """An error as JSON data, with its message and fix searched for known identifiers."""
        data = error.model_dump(mode="json")
        return {**data, "message": self.scrub(error.message), "fix": self.scrub(error.fix)}

    def _walk(self, value: object, annotation: object, marker: Sensitive | None, *, free: bool) -> object:
        """``value`` with marked strings masked and free strings searched, following its type.

        Unions are resolved before the value's own type is looked at: pydantic keeps the marker of
        ``Party | None`` inside the union, not on the field.
        """
        if value is None or isinstance(value, enum.Enum):
            return value
        origin = get_origin(annotation)
        if origin is Annotated:
            base, *extra = get_args(annotation)
            found = next((m for m in extra if isinstance(m, Sensitive)), marker)
            return self._walk(value, base, found, free=free and not structured(extra))
        if origin in (Union, types.UnionType):
            option = next((o for o in get_args(annotation) if fits(value, o)), None)
            return value if option is None else self._walk(value, option, marker, free=free)
        if isinstance(value, BaseModel):
            return self._walk_model(value)
        if isinstance(value, str):
            return self._leaf(value, marker, free=free and origin is not Literal)
        return self._walk_container(value, origin, get_args(annotation), marker, free)

    def _leaf(self, value: str, marker: Sensitive | None, *, free: bool) -> str:
        if marker is not None:
            return self.mask_field(marker.kind, value)
        return self.scrub(value) if free else value

    def _walk_container(
        self, value: object, origin: object, args: tuple[object, ...], marker: Sensitive | None, free: bool
    ) -> object:
        if isinstance(value, dict):
            key_t, val_t = args if len(args) == 2 else (object, object)
            return {
                self._walk(k, key_t, marker, free=False): self._walk(v, val_t, marker, free=free)
                for k, v in value.items()
            }
        if not isinstance(value, tuple | list | set | frozenset):
            return value
        if origin is tuple and len(args) == len(value) and Ellipsis not in args:
            return tuple(self._walk(v, a, marker, free=free) for v, a in zip(value, args, strict=True))
        item = args[0] if args else object
        return type(value)(self._walk(v, item, marker, free=free) for v in value)

    def _walk_model(self, model: BaseModel) -> BaseModel:
        if isinstance(model, Money):
            return model
        updates: dict[str, object] = {}
        for name, info in type(model).model_fields.items():
            marker = next((m for m in info.metadata if isinstance(m, Sensitive)), None)
            free = name not in STRUCTURAL_FIELDS and not structured(info.metadata) and not has_format(info)
            updates[name] = self._walk(getattr(model, name), info.annotation, marker, free=free)
        return model.model_copy(update=updates)

    # -- unmasking -------------------------------------------------------------------------------

    def unmask(self, value: object) -> object:
        """Arguments with each exact known alias replaced by its real value.

        Anything else, including an alias-shaped string that is not a known alias, passes through
        unchanged, so unmasking cannot be used to test a guess.
        """
        if not self.active:
            return value
        if isinstance(value, str):
            return self._real.get(value.strip(), value)
        if isinstance(value, list):
            return [self.unmask(v) for v in value]
        if isinstance(value, dict):
            return {k: self.unmask(v) for k, v in value.items()}
        return value

    # -- for trusted local callers only ------------------------------------------------------------

    def is_alias(self, token: str) -> bool:
        """Whether ``token`` is exactly an alias these books know.

        For trusted local code that shows results to the accountant (the approver side of the
        Anumati bridge, the eval scoring). No tool argument reaches it: arguments are translated
        only by ``unmask``, which accepts a whole argument that is exactly an alias.
        """
        return self.active and token in self._real

    def unmask_text(self, text: str) -> str:
        """``text`` with every known alias in it replaced by its real value; all else unchanged.

        An alias-shaped token that is not a known alias is left as it is (use ``is_alias`` to
        refuse it instead). For trusted local callers only, as ``is_alias`` says: a model's
        argument is never translated inside longer text.
        """
        if not self.active:
            return text
        return ALIAS_RE.sub(lambda match: self._real.get(match.group(0), match.group(0)), text)
