"""Where a files source may read: the books roots, checked lexically first, then after resolving.

A path from a caller is refused on its raw text, before any filesystem call, when it is a UNC
share, an extended-length or device path (``\\\\?\\``, ``\\\\.\\``), drive-relative (``C:books``),
rooted without a drive on Windows, or holds a NUL. Resolving a UNC path makes Windows open an SMB
connection to the named host, which can send the user's NTLM credentials there.
"""

from __future__ import annotations

import os
from collections.abc import Sequence
from pathlib import Path, PurePosixPath, PureWindowsPath
from typing import BinaryIO, Final

from munim.errors import SOURCE_INVALID, MunimError

FIX_ROOT: Final = "Pass a folder inside a books root, or restart the server with that folder as a books root."


def invalid(message: str, fix: str) -> MunimError:
    return MunimError(SOURCE_INVALID, message, fix)


def _refused_form(raw: str) -> bool:
    if "\x00" in raw:
        return True
    if raw.startswith(("\\\\", "//", "\\/", "/\\")):
        return True  # UNC, \\?\ extended-length, \\.\ device
    windows = PureWindowsPath(raw)
    if windows.drive and not windows.root:
        return True  # "C:books" is relative to the drive's current directory
    return os.name == "nt" and bool(windows.root) and not windows.drive


def _lexically_inside(raw: str, roots: Sequence[Path]) -> bool:
    """Containment on the text alone: ``..`` folded, no symlink followed, no filesystem call."""
    text = os.path.normcase(os.path.normpath(raw))
    for root in roots:
        base = os.path.normcase(os.path.normpath(str(root)))
        if text == base or text.startswith(base.rstrip("\\/") + os.sep):
            return True
    return False


def read_capped(handle: BinaryIO, cap: int) -> bytes:
    """At most ``cap + 1`` bytes of an open file, so a caller can tell when it is over ``cap``.

    The read is sized from the file's own length: ``read(cap + 1)`` would first allocate the whole
    cap (2 GiB for a snapshot) even for a small file.
    """
    size = os.fstat(handle.fileno()).st_size
    return handle.read(min(size, cap) + 1)


def inside(path: Path, roots: Sequence[Path]) -> bool:
    return any(path.is_relative_to(root) for root in roots)


def checked_folder(raw: str, roots: Sequence[Path]) -> tuple[Path, tuple[Path, ...]]:
    """The resolved folder and the resolved roots. Raises ``MunimError`` (source_invalid).

    A relative ``raw`` is taken inside the first root, never the server's working directory.
    """
    outside = invalid("The folder is outside every books root the server was started with.", FIX_ROOT)
    if not raw or _refused_form(raw) or not roots:
        raise outside
    is_absolute = PureWindowsPath(raw).is_absolute() if os.name == "nt" else PurePosixPath(raw).is_absolute()
    text = raw if is_absolute else os.path.join(str(roots[0]), raw)
    try:
        real_roots = tuple(root.resolve() for root in roots)
        if not (_lexically_inside(text, roots) or _lexically_inside(text, real_roots)):
            raise outside
        folder = Path(text).resolve()
        is_dir = folder.is_dir()
    except (OSError, ValueError):
        raise outside from None
    if not inside(folder, real_roots):
        raise outside
    if not is_dir:
        raise invalid(
            "The folder does not exist or is not a folder.",
            "Pass the path of a folder that holds groups.xml, ledgers.xml and vouchers.xml.",
        )
    return folder, real_roots
