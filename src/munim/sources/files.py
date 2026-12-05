"""A folder of Tally XML exports, with optional GSTR-2B downloads, as a source of books.

Layout (see AGENTS.md): ``groups.xml``, ``ledgers.xml`` and ``vouchers.xml`` are required;
``gstr2b/*.json`` is optional (the suffix is matched without regard to case; other files there
are skipped). The path is checked on its text first (see ``_paths``), and the folder and every
file read must then resolve, after symlinks and ``..``, inside one of the books roots.
"""

from __future__ import annotations

import logging
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Final, Literal, TypeVar

from munim.books import Books, Document
from munim.sources._paths import FIX_ROOT, checked_folder, inside, invalid, read_capped
from munim.sources._skipped import checked, no_skips
from munim.sources._xml import declares_entities
from munim.tally.parse import TallyError, parse_groups, parse_ledgers, parse_vouchers_counted

log = logging.getLogger("munim.sources.files")
T = TypeVar("T")

# The most one export file may hold. A full year of vouchers for a large firm runs to a few
# hundred MB at most; 256 MiB is generous for real exports and stops a caller from making the
# server read an arbitrary huge file.
MAX_FILE_BYTES: Final = 256 * 1024 * 1024
# The most one GSTR-2B JSON may hold: a month's download for a large buyer is a few MB.
MAX_GSTR2B_FILE_BYTES: Final = 16 * 1024 * 1024
# The most read from one folder in all, so one call cannot hold many capped files at once.
MAX_FOLDER_BYTES: Final = 512 * 1024 * 1024
# The most GSTR-2B files read from one folder: ten years of monthly downloads.
MAX_DOCUMENTS: Final = 120

GSTR2B_DIR: Final = "gstr2b"


class _Reader:
    """Reads files inside the roots, keeping count of the bytes read for the folder cap."""

    def __init__(self, roots: Sequence[Path]) -> None:
        self._roots = tuple(roots)
        self._used = 0

    def read(self, path: Path, label: str, cap: int) -> bytes:
        try:
            real = path.resolve()
            if not inside(real, self._roots) or not real.is_file():
                raise invalid(f"{label} is not a regular file inside a books root.", FIX_ROOT)
            with real.open("rb") as handle:
                data = read_capped(handle, cap)
        except (OSError, ValueError):
            raise invalid(
                f"{label} could not be read.",
                f"Close any program that holds {label} open, check it can be read, and try again.",
            ) from None
        if len(data) > cap:
            raise invalid(
                f"{label} is larger than {cap} bytes.",
                "Export a shorter period into a separate folder and open that folder.",
            )
        self._used += len(data)
        if self._used > MAX_FOLDER_BYTES:
            raise invalid(
                f"The folder holds more than {MAX_FOLDER_BYTES} bytes of exports in all.",
                "Export a shorter period into a separate folder and open that folder.",
            )
        return data


class FolderSource:
    """Reads one export folder. ``company`` names the books; by default the folder's name.

    Tally's export envelope carries no company name: its documented response template has only
    VERSION and STATUS in the header (https://help.tallysolutions.com/xml-message-formats), and
    no recorded fixture shows one, so none is read from the files.
    """

    def __init__(self, folder: Path | str, company: str | None = None, *, roots: Sequence[Path]) -> None:
        self._folder = str(folder)
        self._company = (company or "").strip()
        self._roots = tuple(roots)
        self._skipped = no_skips()

    @property
    def kind(self) -> Literal["files"]:
        return "files"

    @property
    def skipped(self) -> dict[str, int]:
        """Vouchers the last ``load`` left out, by reason (see ``_skipped``)."""
        return dict(self._skipped)

    def sync_point(self) -> str | None:
        return None

    def load(self) -> Books:
        folder, roots = checked_folder(self._folder, self._roots)
        reader = _Reader(roots)
        xml = {name: _xml(reader, folder, name) for name in ("groups.xml", "ledgers.xml", "vouchers.xml")}
        vouchers, skipped = _parse_xml(xml["vouchers.xml"], "vouchers.xml", parse_vouchers_counted)
        books = Books(
            company=self._company or folder.name,
            groups=_parse_xml(xml["groups.xml"], "groups.xml", parse_groups),
            ledgers=_parse_xml(xml["ledgers.xml"], "ledgers.xml", parse_ledgers),
            vouchers=vouchers,
            documents=_documents(reader, folder, roots),
        )
        self._skipped = checked(skipped)
        return books


def _xml(reader: _Reader, folder: Path, name: str) -> bytes:
    path = folder / name
    try:
        present = path.exists()
    except (OSError, ValueError):
        present = False
    if not present:
        raise invalid(
            f"The folder has no {name}.",
            f"Export {name} from TallyPrime into the folder and open it again.",
        )
    return reader.read(path, name, MAX_FILE_BYTES)


def _parse_xml(raw: bytes, name: str, parse: Callable[[bytes], T]) -> T:
    fix = f"Export {name} again from TallyPrime as XML and open the folder again."
    if declares_entities(raw):
        raise invalid(f"{name} declares a DOCTYPE or entities, which a Tally export never does.", fix)
    try:
        return parse(raw)
    except TallyError:
        # The parser's message can quote the books; it is not passed on.
        raise invalid(f"{name} is not a readable Tally XML export.", fix) from None


def _json_files(directory: Path, roots: Sequence[Path]) -> list[Path]:
    """The ``*.json`` regular files of the GSTR-2B folder, in name order; [] when it is absent."""
    try:
        if not directory.exists():
            return []
        real = directory.resolve()
        if not inside(real, roots) or not real.is_dir():
            raise invalid(f"{GSTR2B_DIR} is not a folder inside a books root.", FIX_ROOT)
        found = [p for p in real.iterdir() if p.suffix.lower() == ".json" and p.is_file()]
    except (OSError, ValueError):
        raise invalid(
            f"The {GSTR2B_DIR} folder could not be listed.", "Check the folder can be read, and try again."
        ) from None
    return sorted(found, key=lambda p: p.name)


def _documents(reader: _Reader, folder: Path, roots: Sequence[Path]) -> tuple[Document, ...]:
    paths = _json_files(folder / GSTR2B_DIR, roots)
    if len(paths) > MAX_DOCUMENTS:
        raise invalid(
            f"{GSTR2B_DIR} holds more than {MAX_DOCUMENTS} JSON files.",
            "Keep only the GSTR-2B files of the year being checked in the folder.",
        )
    return tuple(_document(reader, path, n) for n, path in enumerate(paths, start=1))


def _document(reader: _Reader, path: Path, position: int) -> Document:
    # A file name is chosen by whoever made the folder, so errors name the file by position only.
    label = f"GSTR-2B file {position} (in name order)"
    raw = reader.read(path, label, MAX_GSTR2B_FILE_BYTES)
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError:
        raise invalid(
            f"{label} is not UTF-8 text.",
            "Save each GSTR-2B download as the JSON file the GST portal gives, unchanged.",
        ) from None
    return Document(kind="gstr2b", name=path.name, text=text)
