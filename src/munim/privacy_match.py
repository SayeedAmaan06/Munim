"""Finding identifiers inside text: normalising, PAN and GSTIN shapes, and a name automaton.

Text is normalised for matching (NFKC, format characters dropped, case folded) with a map back to
the original characters. Tokens are runs of letters and digits; any run of other characters
separates them, so a name matches across spaces, tabs, hyphens, dots, slashes and the like.

Names are found with an Aho-Corasick automaton over tokens, so the work is linear in the text for
any set of names. In scrub mode a second automaton runs over characters on the text's skeleton
(every separator removed), so glued words such as "KumarAgencies" are found too.
"""

from __future__ import annotations

import collections.abc as cabc
import re
import unicodedata
from collections import deque
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass
from typing import Annotated, Any, Final, Literal, get_args, get_origin

from pydantic.fields import FieldInfo

AliasKind = Literal["P", "C", "A", "G"]  # party (or party ledger), company, PAN, GSTIN

# A name shorter than this (letters and digits only), or made of digits only, is never searched
# for inside free text: "00" or "2025" would rewrite amounts and dates. It is still aliased in a
# field marked sensitive.
MIN_TEXT_NAME_CHARS: Final = 4
# In scrub mode a name this long or longer is also searched for with every separator removed.
SKELETON_MIN_CHARS: Final = 6
# A string longer than this is not scrubbed: it is withheld, so the cost of masking stays bounded.
MAX_SCRUB_CHARS: Final = 20_000
# Replaces a PAN or GSTIN shape when no key is available (an error raised before the key loads).
REDACTED_ID: Final = "[identifier]"

_PAN_SHAPE: Final = r"[a-z]{5}[0-9]{4}[a-z]"
_GSTIN_SHAPE: Final = r"[0-9]{2}[a-z]{4}[a-z0-9][0-9]{4}[a-z][a-z0-9]{3}"
PAN_RE: Final = re.compile(_PAN_SHAPE)
GSTIN_RE: Final = re.compile(_GSTIN_SHAPE)
# Every place where a PAN or GSTIN shape starts, overlapping, in separator-free text.
_ID_STARTS: Final = re.compile(f"(?=(?P<g>{_GSTIN_SHAPE})|(?P<a>{_PAN_SHAPE}))")
_ID_LENGTHS: Final[tuple[tuple[int, AliasKind, re.Pattern[str]], ...]] = (
    (15, "G", GSTIN_RE),
    (10, "A", PAN_RE),
)
_ALNUM_RUN: Final = re.compile(r"[^\W_]+")


def drop(char: str) -> bool:
    """Zero-width, bidirectional and other format characters are invisible: ignore them."""
    return unicodedata.category(char) == "Cf"


def name_key(value: str) -> str:
    """The form a name is aliased by: NFKC, no format characters, case-folded, spaces collapsed."""
    text = "".join(c for c in unicodedata.normalize("NFKC", value) if not drop(c))
    return " ".join(text.casefold().split())


def id_key(value: str) -> str:
    """The form a PAN or GSTIN is aliased by: NFKC, letters and digits only, upper case."""
    text = unicodedata.normalize("NFKC", value).casefold()
    return "".join(c for c in text if c.isalnum()).upper()


def id_kind(value: str) -> AliasKind | None:
    compact = id_key(value).lower()
    if GSTIN_RE.fullmatch(compact):
        return "G"
    if PAN_RE.fullmatch(compact):
        return "A"
    return None


@dataclass(frozen=True)
class Text:
    """A text normalised for matching, with a map from each normalised character to the original."""

    original: str
    origin: tuple[int, ...]
    tokens: tuple[tuple[int, int, str], ...]  # (start, end) in the normalised text, and the token

    @classmethod
    def of(cls, original: str) -> Text:
        chars: list[str] = []
        origin: list[int] = []
        for index, char in enumerate(original):
            if drop(char):
                continue
            for out in unicodedata.normalize("NFKC", char).casefold():
                chars.append(out)
                origin.append(index)
        norm = "".join(chars)
        tokens = tuple((m.start(), m.end(), m.group(0)) for m in _ALNUM_RUN.finditer(norm))
        return cls(original, tuple(origin), tokens)

    def span(self, first: int, last: int) -> tuple[int, int]:
        """The original character range covering tokens ``first`` to ``last``."""
        return self.origin[self.tokens[first][0]], self.origin[self.tokens[last][1] - 1] + 1

    def words(self) -> list[str]:
        return [token for _, _, token in self.tokens]


@dataclass(frozen=True)
class Skeleton:
    """The tokens of a text joined with nothing between them, mapped back to the original."""

    text: str
    owner: tuple[int, ...]  # skeleton offset -> token index
    first: tuple[int, ...]  # token index -> skeleton offset of its first character

    @classmethod
    def of(cls, found: Text) -> Skeleton:
        owner: list[int] = []
        first: list[int] = []
        for index, (_, _, token) in enumerate(found.tokens):
            first.append(len(owner))
            owner.extend([index] * len(token))
        return cls("".join(found.words()), tuple(owner), tuple(first))

    def original(self, found: Text, at: int) -> int:
        """The original index of the character at skeleton offset ``at``."""
        token = self.owner[at]
        return found.origin[found.tokens[token][0] + at - self.first[token]]


def name_tokens(value: str) -> tuple[str, ...]:
    """The runs of letters and digits of a name, normalised. Everything else separates them."""
    return tuple(Text.of(value).words())


def usable_in_text(tokens: Sequence[str]) -> bool:
    """Whether a name is distinctive enough to search for inside free text."""
    joined = "".join(tokens)
    return len(joined) >= MIN_TEXT_NAME_CHARS and not joined.isdigit()


@dataclass(frozen=True)
class Span:
    start: int
    end: int
    alias: str


def apply_spans(text: str, spans: Iterable[Span]) -> str:
    """The text with the longest, earliest non-overlapping spans replaced."""
    out: list[str] = []
    done = 0
    for span in sorted(spans, key=lambda s: (s.start, -(s.end - s.start))):
        if span.start < done:
            continue
        out.extend((text[done : span.start], span.alias))
        done = span.end
    out.append(text[done:])
    return "".join(out)


def id_spans(found: Text, is_known: Callable[[str], bool]) -> list[tuple[int, int, AliasKind, str]]:
    """(start, end, kind, identifier) for each PAN or GSTIN shape in the text.

    Separators inside an identifier are ignored. A known identifier is found anywhere, even glued
    to other letters; an unknown one only when it covers whole tokens, so a hex voucher GUID is
    left alone.
    """
    skeleton = Skeleton.of(found)
    bounds = set(skeleton.first) | {len(skeleton.owner)}
    spans: list[tuple[int, int, AliasKind, str]] = []
    for match in _ID_STARTS.finditer(skeleton.text):
        at = match.start()
        for length, kind, shape in _ID_LENGTHS:
            piece = skeleton.text[at : at + length]
            if len(piece) != length or not shape.fullmatch(piece):
                continue
            ident = piece.upper()
            if not is_known(ident) and not (at in bounds and at + length in bounds):
                continue
            end = skeleton.original(found, at + length - 1) + 1
            spans.append((skeleton.original(found, at), end, kind, ident))
    return spans


def redact_ids(text: str) -> str:
    """Every PAN or GSTIN shape replaced by a fixed marker. Needs no key."""
    found = Text.of(text)
    return apply_spans(text, (Span(a, b, REDACTED_ID) for a, b, _, _ in id_spans(found, _never)))


def _never(ident: str) -> bool:
    return False


class Automaton:
    """Aho-Corasick over symbols (tokens or characters): every pattern, in one linear pass.

    ``scan`` reports, for each position, the longest pattern ending there. The number of goto and
    failure transitions is at most twice the number of symbols, whatever the patterns are.
    """

    def __init__(self, patterns: Mapping[tuple[str, ...], str]) -> None:
        self._goto: list[dict[str, int]] = [{}]
        self._fail: list[int] = [0]
        self._best: list[tuple[int, str] | None] = [None]  # longest pattern ending at a state
        for pattern, alias in patterns.items():
            self._add(pattern, alias)
        self._link()

    def _add(self, pattern: tuple[str, ...], alias: str) -> None:
        state = 0
        for symbol in pattern:
            nxt = self._goto[state].get(symbol)
            if nxt is None:
                nxt = len(self._goto)
                self._goto[state][symbol] = nxt
                self._goto.append({})
                self._fail.append(0)
                self._best.append(None)
            state = nxt
        if self._best[state] is None:
            self._best[state] = (len(pattern), alias)

    def _link(self) -> None:
        queue = deque(self._goto[0].values())
        while queue:
            state = queue.popleft()
            for symbol, nxt in self._goto[state].items():
                queue.append(nxt)
                fallback = self._fail[state]
                while fallback and symbol not in self._goto[fallback]:
                    fallback = self._fail[fallback]
                target = self._goto[fallback].get(symbol, 0)
                self._fail[nxt] = target if target != nxt else 0
                # A pattern ending here is longer than any ending at the (shallower) fail state.
                if self._best[nxt] is None:
                    self._best[nxt] = self._best[self._fail[nxt]]

    def scan(self, symbols: Sequence[str], steps: list[int] | None = None) -> list[tuple[int, int, str]]:
        """(start, end) in symbols, end exclusive, and the alias of each longest match."""
        found: list[tuple[int, int, str]] = []
        state = moves = 0
        for index, symbol in enumerate(symbols):
            while state and symbol not in self._goto[state]:
                state = self._fail[state]
                moves += 1
            state = self._goto[state].get(symbol, 0)
            moves += 1
            best = self._best[state]
            if best is not None:
                found.append((index + 1 - best[0], index + 1, best[1]))
        if steps is not None:
            steps.append(moves)
        return found


class Matcher:
    """Leftmost-longest, non-overlapping matches of many patterns, in linear time.

    The automaton runs over the reversed symbols with reversed patterns, so the longest match
    ending at a reversed position is the longest match starting at the forward one. A left-to-right
    pass then takes, at each position, the longest match starting there, as a naive search would.
    """

    def __init__(self, patterns: Mapping[tuple[str, ...], str]) -> None:
        self._reversed = Automaton({tuple(reversed(p)): alias for p, alias in patterns.items() if p})

    def find(self, symbols: Sequence[str], steps: list[int] | None = None) -> list[tuple[int, int, str]]:
        """(start, end) in symbols, end exclusive, and the alias of each match taken."""
        size = len(symbols)
        longest: dict[int, tuple[int, str]] = {}
        for start, end, alias in self._reversed.scan(symbols[::-1], steps):
            longest[size - end] = (end - start, alias)
        taken: list[tuple[int, int, str]] = []
        index = 0
        while index < size:
            hit = longest.get(index)
            if hit is None:
                index += 1
                continue
            taken.append((index, index + hit[0], hit[1]))
            index += hit[0]
        return taken


# -- type helpers for the masker's walk ----------------------------------------------------


def structured(metadata: cabc.Iterable[object]) -> bool:
    """Whether field or ``Annotated`` metadata gives the string a pattern or a format."""
    for item in metadata:
        if getattr(item, "pattern", None) is not None:
            return True
        if isinstance(item, FieldInfo) and (structured(item.metadata) or has_format(item)):
            return True
    return False


def has_format(info: FieldInfo) -> bool:
    extra = info.json_schema_extra
    return isinstance(extra, dict) and "format" in extra


def fits(value: object, option: object) -> bool:
    """Whether a value can be of one arm of a union."""
    while get_origin(option) is Annotated:
        option = get_args(option)[0]
    if option is type(None):
        return value is None
    if get_origin(option) is Literal:
        return value in get_args(option)
    if option is Any or option is object:
        return True
    target = get_origin(option) or option
    if target in (cabc.Sequence, cabc.Iterable, cabc.Collection):
        return isinstance(value, tuple | list)
    if target is cabc.Mapping:
        return isinstance(value, dict)
    return isinstance(target, type) and isinstance(value, target)
