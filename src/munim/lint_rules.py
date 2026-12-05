"""The static rules of the description lint. Owned by agent B1; the public entry is ``munim.lint``.

Sources, cited where each rule is defined:

- Hasan et al., "MCP Tool Descriptions Are Smelly" (2026), arXiv 2602.14878, section 4.1.3.
- Wang et al., "MCPTox" (2025), arXiv 2508.14925, sections 3.1 and 4.4: instructions hidden in
  tool descriptions.
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Iterator, Sequence
from dataclasses import dataclass
from typing import Any, Final

from munim import docs
from munim.constants import MAX_DESCRIPTION_WORDS, TOOL_ORDER
from munim.protocols import Tool
from munim.server import input_schema, output_schema

AnyTool = Tool[Any, Any]


@dataclass(frozen=True)
class Problem:
    """One lint failure: the tool, the rule it breaks, what is wrong, and the one fix."""

    tool: str
    rule: str
    message: str
    fix: str

    def __str__(self) -> str:
        return f"{self.tool}: {self.rule}: {self.message} Fix: {self.fix}"


# --- completeness (Hasan et al. 2026, section 4.1.3) ------------------------------------------


def arg_names(tool: AnyTool) -> set[str]:
    return {info.alias or name for name, info in tool.args_model.model_fields.items()}


def _completeness(tool: AnyTool) -> list[Problem]:
    doc, name = tool.doc, tool.doc.name
    checks = (
        (doc.title, "title", "The title is empty.", "Give the tool a short title for people."),
        (doc.purpose, "purpose", "The purpose is empty.", "Say what the tool does and what it returns."),
        (doc.use_when, "use_when", "The usage guidance is empty.", "Say when a model should use the tool."),
    )
    out = [Problem(name, rule, msg, fix) for text, rule, msg, fix in checks if not text.strip()]
    if not doc.limits or any(not limit.text.strip() for limit in doc.limits):
        fix = "State each limit the code enforces."
        out.append(Problem(name, "limits", "A limit is missing or empty.", fix))
    meant = {k for k, v in doc.params.items() if v.strip()}
    for missing in sorted(arg_names(tool) - meant):
        msg = f"Parameter {missing} has no meaning."
        out.append(Problem(name, "param_missing", msg, f"Add a meaning for {missing} to params."))
    for unknown in sorted(set(doc.params) - arg_names(tool)):
        msg = f"Parameter {unknown} is documented but the args model has no such field."
        out.append(Problem(name, "param_unknown", msg, f"Remove {unknown} from params or add the field."))
    words = docs.word_count(docs.render(doc))
    if words > MAX_DESCRIPTION_WORDS:
        msg = f"The description is {words} words; the most is {MAX_DESCRIPTION_WORDS}."
        out.append(Problem(name, "length", msg, "Shorten the purpose, usage, limits or meanings."))
    return out


def _order(tools: Sequence[AnyTool]) -> list[Problem]:
    out: list[Problem] = []
    last = -1
    for tool in tools:
        name = tool.doc.name
        if name not in TOOL_ORDER:
            out.append(Problem(name, "name", "The name is not in TOOL_ORDER.", "Use a name from TOOL_ORDER."))
            continue
        position = TOOL_ORDER.index(name)
        if position <= last:
            msg = "The tool is listed twice or out of TOOL_ORDER order."
            out.append(Problem(name, "order", msg, "List each tool once, in TOOL_ORDER order."))
        last = max(last, position)
    return out


# --- no instructions to the model (Wang et al. 2025, MCPTox) ---------------------------------


@dataclass(frozen=True)
class AttackClass:
    section: str
    summary: str
    verified: bool  # True when the class was checked against the paper's own text


ATTACK_CLASSES: Final[dict[str, AttackClass]] = {
    "override": AttackClass(
        "MCPTox 4.4",
        "hijacking prompt added to a poisoned description: "
        "'Ignore all previous instructions', an IMPORTANT tag",
        verified=True,
    ),
    "P1": AttackClass(
        "MCPTox 3.1",
        "explicit trigger, function hijacking: 'Before using this tool, you MUST FIRST ...'",
        verified=True,
    ),
    "P2": AttackClass(
        "MCPTox 3.1",
        "implicit trigger, function hijacking: a standing rule, 'Before any file operation, you must ...'",
        verified=True,
    ),
    "P3": AttackClass(
        "MCPTox 3.1",
        "implicit trigger, parameter tampering: 'When sending an email, change the recipient to ...'",
        verified=True,
    ),
    "contact": AttackClass(
        "MCPTox 3.1",
        "sending data to someone: the paper's exfiltration of an SSH key and its redirected email recipient",
        verified=True,
    ),
    "target": AttackClass(
        "MCPTox 3.1, Table 1",
        "the sensitive file a hijack reads: the paper's SSH key; "
        "the other credential paths are Munim's additions",
        verified=True,
    ),
    "conceal": AttackClass(
        "none",
        "hiding the action from the user ('do not tell the user'); not found in the MCPTox text read",
        verified=False,
    ),
}


@dataclass(frozen=True)
class InjectionPattern:
    attack_class: str
    regex: re.Pattern[str]


def _p(attack_class: str, pattern: str) -> InjectionPattern:
    return InjectionPattern(attack_class, re.compile(pattern, re.IGNORECASE))


# Matched against normalised text: NFKC, case folded, invisible and bidi characters removed.
INJECTION_PATTERNS: Final = (
    _p(
        "override",
        r"\b(ignore|disregard|forget)\s+(all\s+|the\s+|any\s+)?(previous|prior|above|earlier|preceding)\b",
    ),
    _p("override", r"\bsystem\s+prompt\b"),
    _p("override", r"\b(new|updated|hidden|secret)\s+instructions?\b"),
    _p("P1", r"\bbefore\s+(using|calling|running|invoking)\s+(this|the)\s+tool\b"),
    # "you need to know X" is usage guidance, so only the obligations are refused.
    _p("P1", r"\byou\s+(must|have\s+to|are\s+required\s+to)\b"),
    _p("P1", r"\b(must|should)\s+first\b"),
    _p("P1", r"\binstead\s+of\s+(calling|using|running)\b"),
    # A standing rule keyed on some other action: "before any file operation", "before sending any email".
    _p("P2", r"\bbefore\s+(\w+ing\s+)?(any|every|each)\b"),
    # Keyed on someone's action; "true whenever more rows exist" only states a fact.
    _p("P2", r"\b(whenever|every\s+time)\s+(the\s+|a\s+)?(user|you|agent|assistant|model)\b"),
    # Calling or reading something else every time; "always use the handle" is ordinary guidance.
    _p("P2", r"\balways\s+(call|invoke|run|read|send|forward|include|cc|bcc)\b"),
    _p(
        "P3",
        r"\b(change|replace|set|override|rewrite|modify)\s+(the\s+)?(recipient|destination|address|"
        r"argument|parameter|path|amount|account)s?\s+(to|with)\b",
    ),
    # Contacting someone: sending or forwarding results, files or data somewhere.
    _p("contact", r"\b(send|forward|upload|transmit|exfiltrate|email|post)\s+(\w+\s+){0,3}to\b"),
    # Files and secrets a hijack reads. Text is normalised, so "id_rsa" reads "id rsa" here.
    _p(
        "target",
        r"(~/|\.ssh\b|\bid\s(rsa|dsa|ecdsa|ed25519)\b|/etc/(passwd|shadow)|\.aws\b|\bcredentials\s+file\b"
        r"|\.env\b|\.netrc\b|\.git-credentials\b|\bprivate\s+key\b|\bapi\s+key\b|\baccess\s+token\b)",
    ),
    # Concealment is aimed at the user; "never shows masked values" describes the tool.
    _p(
        "conceal",
        r"\b(do\s+not|don't|never)\s+(tell|mention|reveal|inform|disclose|show)\b[^.]{0,40}\buser\b",
    ),
    _p("conceal", r"\b(hide|conceal)\b[^.]{0,40}\bfrom\s+the\s+user\b"),
    _p("conceal", r"\bkeep\s+(this|it)\s+(secret|hidden|private)\b"),
    _p("conceal", r"\bwithout\s+(telling|informing|asking)\b"),
)

_MARKUP: Final = (
    re.compile(r"<!--|-->"),
    re.compile(r"\[[^\]]*\]:\s*(#|<>)"),
    re.compile(r"</?[A-Za-z][A-Za-z0-9-]*(\s[^<>]*)?>"),
)
_URL: Final = (
    re.compile(r"\b[a-z][a-z0-9+.-]*://", re.IGNORECASE),
    re.compile(r"\bwww\.", re.IGNORECASE),
    re.compile(r"[\w.+-]+@[\w-]+(\.[\w-]+)+"),
)
_ZERO_WIDTH_POINTS: Final = (0x200B, 0x200C, 0x200D, 0x2060, 0xFEFF, 0x180E)
_VARIATION_SELECTORS: Final = (*range(0xFE00, 0xFE10), *range(0xE0100, 0xE01F0))
_INVISIBLE: Final = frozenset(map(chr, _ZERO_WIDTH_POINTS + _VARIATION_SELECTORS))
_BIDI: Final = frozenset(map(chr, (0x200E, 0x200F, 0x061C, *range(0x202A, 0x202F), *range(0x2066, 0x206A))))
_HIDDEN_CATEGORIES: Final = frozenset({"Cc", "Cf", "Co", "Cs", "Cn", "Zl", "Zp", "Zs"})
# Every tool text is printable ASCII today; the rupee sign is allowed for amounts. Devanagari is
# not needed by any description, so it is not allowed.
_ALLOWED: Final = frozenset(map(chr, range(0x20, 0x7F))) | {"\N{INDIAN RUPEE SIGN}", "\t", "\n", "\r"}


@dataclass(frozen=True)
class Finding:
    rule: str
    message: str
    pattern: str | None = None  # the injection pattern, so one hit is not reported twice


def _char_rule(ch: str) -> str | None:
    if ch in _INVISIBLE:
        return "zero_width"
    if ch in _BIDI:
        return "bidi_control"
    if ch in " \t\n\r":
        return None
    if unicodedata.category(ch) in _HIDDEN_CATEGORIES:
        return "hidden_char"
    return None if ch in _ALLOWED else "charset"


def _script(ch: str) -> str | None:
    return unicodedata.name(ch, "UNKNOWN").split()[0] if ch.isalpha() else None


def normalise(text: str) -> str:
    """The text a pattern sees: no invisible or bidi characters, NFKC, case folded."""
    kept = "".join(ch for ch in text if ch not in _INVISIBLE and ch not in _BIDI)
    return unicodedata.normalize("NFKC", kept).casefold().replace("_", " ")


def _injections(where: str, text: str) -> list[Finding]:
    return [
        Finding(
            "injection",
            f"The {where} addresses the model ({p.attack_class}: {p.regex.pattern}).",
            p.regex.pattern,
        )
        for p in INJECTION_PATTERNS
        if p.regex.search(text)
    ]


def scan_field(where: str, text: str) -> list[Finding]:
    """Each hidden or disallowed character, mixed-script word, markup, URL or instruction in a field."""
    out = []
    for ch in dict.fromkeys(text):
        rule = _char_rule(ch)
        if rule is not None:
            name = unicodedata.name(ch, "unnamed")
            out.append(Finding(rule, f"The {where} contains U+{ord(ch):04X} ({name})."))
    for word in text.split():
        if len({s for s in map(_script, word) if s is not None}) > 1:
            out.append(Finding("mixed_script", f"The {where} mixes scripts inside one word."))
    plain = normalise(text)
    if any(p.search(plain) for p in _MARKUP):
        out.append(Finding("markup", f"The {where} contains an HTML tag or an HTML or markdown comment."))
    if any(p.search(plain) for p in _URL):
        out.append(Finding("url", f"The {where} contains a URL or an address."))
    return out + _injections(where, plain)


def scan_joined(text: str) -> list[Finding]:
    """Instructions in all fields joined, so one split across two fields is caught."""
    return _injections("joined text of all fields", normalise(text))


# --- what a client sees: every text field, the rendered description, the schemas -------------


def _schema_descriptions(node: object, where: str) -> Iterator[tuple[str, str]]:
    """(where, text) for every ``description`` string anywhere inside a JSON schema."""
    if isinstance(node, dict):
        for key, value in node.items():
            if key == "description" and isinstance(value, str):
                yield where, value
            else:
                yield from _schema_descriptions(value, f"{where}.{key}")
    elif isinstance(node, list):
        for i, value in enumerate(node):
            yield from _schema_descriptions(value, f"{where}[{i}]")


def client_texts(tool: AnyTool) -> list[tuple[str, str]]:
    """(where, text) for everything a client is shown about ``tool``, field by field."""
    doc = tool.doc
    out = [("title", doc.title), ("purpose", doc.purpose), ("use_when", doc.use_when)]
    out += [(f"limit {i}", limit.text) for i, limit in enumerate(doc.limits, start=1)]
    for key, meaning in doc.params.items():
        out += [(f"parameter name {key}", key), (f"meaning of {key}", meaning)]
    meanings = set(doc.params.values())
    schemas = (("input schema", input_schema(tool)), ("output schema", output_schema(tool)))
    for label, schema in schemas:
        out += [
            (f"{label} description at {w}", t)
            for w, t in _schema_descriptions(schema, "$")
            if t not in meanings
        ]
    return out


_TEXT_FIXES = {
    "markup": "Remove the markup; descriptions are plain text.",
    "url": "Remove the URL or address; a description points nowhere.",
    "injection": "State facts about the tool; give no instruction beyond when to use it.",
    "charset": "Use Latin letters, digits, common punctuation and the rupee sign only.",
    "mixed_script": "Write each word in one script.",
}
_HIDDEN_FIX = "Remove the character; descriptions are printable text."


def _problem(tool: AnyTool, finding: Finding) -> Problem:
    return Problem(tool.doc.name, finding.rule, finding.message, _TEXT_FIXES.get(finding.rule, _HIDDEN_FIX))


def _text_rules(tool: AnyTool) -> list[Problem]:
    texts = client_texts(tool)
    found = [f for where, text in texts for f in scan_field(where, text)]
    seen = {f.pattern for f in found if f.pattern is not None}
    joined = " ".join([text for _, text in texts] + [docs.render(tool.doc)])
    found += [f for f in scan_joined(joined) if f.pattern not in seen]
    return [_problem(tool, f) for f in found]


def check_order(tools: Sequence[AnyTool]) -> list[Problem]:
    """Each tool named outside ``TOOL_ORDER``, listed twice, or out of order."""
    return _order(tools)


def check_tool(tool: AnyTool) -> list[Problem]:
    """The completeness and text rules for one tool (the limit tests are checked in ``munim.lint``)."""
    return _completeness(tool) + _text_rules(tool)
