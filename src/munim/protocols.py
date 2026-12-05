"""How the parts meet: a source of books, the settings, and what a tool is.

Owned by the lead; agents never edit this file.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Generic, Literal, Protocol, TypeVar

from pydantic import BaseModel

from munim.books import Books
from munim.constants import DEFAULT_TALLY_URL
from munim.errors import UNKNOWN_HANDLE, MunimError
from munim.models import Snapshot, ToolDoc

Privacy = Literal["masked", "full"]
MaskedText = Literal["withhold", "scrub"]


class Source(Protocol):
    """Where books come from. ``load`` is the only place that reads Tally or the disk."""

    @property
    def kind(self) -> Literal["tally", "files"]: ...

    def load(self) -> Books: ...

    def sync_point(self) -> str | None:
        """Tally's change counter for the company, or None for a file source."""
        ...


@dataclass(frozen=True)
class Settings:
    """What the server was started with. Immutable for the life of the process."""

    state_dir: Path
    # Folders a file source may read. A path outside every root is refused.
    books_roots: tuple[Path, ...] = ()
    tally_url: str = DEFAULT_TALLY_URL
    allow_tally: bool = False
    privacy: Privacy = "masked"
    # What masked mode does with free text from the books (``BookText`` fields): withhold it, or
    # return it with every identifier the server can recognise replaced. Ignored in full mode.
    masked_text: MaskedText = "withhold"


@dataclass(frozen=True)
class ToolContext:
    """What a tool receives besides its arguments. ``books_open`` gets no snapshot; all others do."""

    settings: Settings
    snapshot: Snapshot | None = None
    books: Books | None = None

    def require(self) -> tuple[Snapshot, Books]:
        """The snapshot and its books, or a ``MunimError`` that names the fix."""
        if self.snapshot is None or self.books is None:
            raise MunimError(
                UNKNOWN_HANDLE,
                "This tool needs a snapshot of the books.",
                "Call books_open and pass the handle it returns.",
            )
        return self.snapshot, self.books


ArgsT = TypeVar("ArgsT", bound=BaseModel)
ResultT = TypeVar("ResultT", bound=BaseModel)


@dataclass(frozen=True)
class Tool(Generic[ArgsT, ResultT]):
    """One tool: its documentation, its typed arguments and result, and the function that runs it.

    ``run`` works on real values and returns data only: no result text addresses the model.
    The server validates arguments against ``args_model``, resolves the handle into the context,
    and applies privacy to the result. A tool that reads a snapshot has ``args_model`` derived
    from ``SnapshotArgs``.
    """

    doc: ToolDoc
    args_model: type[ArgsT]
    result_model: type[ResultT]
    run: Callable[[ToolContext, ArgsT], Awaitable[ResultT]] = field(repr=False)
    needs_snapshot: bool = True
    # False only for a tool whose result holds nothing but what the caller passed in (a GSTIN the
    # caller typed). Aliasing such a result would tell the caller whether its guess is in the books.
    masks_result: bool = True
