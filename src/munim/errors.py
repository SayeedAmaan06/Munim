"""The one error type a tool raises on purpose. The server turns it into a ``ToolError`` result.

Owned by the lead. Any other exception is a bug: the server reports it as ``internal_error``
without its text, so nothing from the books leaks through an exception message.
"""

from __future__ import annotations

from typing import Final

from munim.models import ToolError

UNKNOWN_HANDLE: Final = "unknown_handle"
STALE_HANDLE: Final = "stale_handle"
SOURCE_UNAVAILABLE: Final = "source_unavailable"
SOURCE_INVALID: Final = "source_invalid"
BAD_INPUT: Final = "bad_input"
NOT_FOUND: Final = "not_found"
UNSUPPORTED_FILE: Final = "unsupported_file"
INTERNAL_ERROR: Final = "internal_error"

CODES: Final[frozenset[str]] = frozenset(
    {
        UNKNOWN_HANDLE,
        STALE_HANDLE,
        SOURCE_UNAVAILABLE,
        SOURCE_INVALID,
        BAD_INPUT,
        NOT_FOUND,
        UNSUPPORTED_FILE,
        INTERNAL_ERROR,
    }
)


class MunimError(Exception):
    """A failure the caller can act on. ``fix`` says what to do, in one sentence."""

    def __init__(self, code: str, message: str, fix: str) -> None:
        if code not in CODES:
            raise ValueError(f"unknown error code {code!r}")
        super().__init__(message)
        self.code = code
        self.message = message
        self.fix = fix

    def to_model(self) -> ToolError:
        return ToolError(code=self.code, message=self.message, fix=self.fix)
