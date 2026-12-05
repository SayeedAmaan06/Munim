"""Disk access for the snapshot store: one directory, private files, atomic writes, LRU retention.

Every OSError becomes a ``MunimError`` that names the state directory setting, never a path.
On POSIX the directory is 0o700 and files 0o600. On Windows those modes do nothing: the files
inherit the ACL of the state directory, which should sit inside the user's profile.
"""

from __future__ import annotations

import contextlib
import logging
import os
import re
import tempfile
import time
from collections.abc import Iterator
from pathlib import Path
from typing import Final

from munim.errors import SOURCE_INVALID, SOURCE_UNAVAILABLE, STALE_HANDLE, MunimError
from munim.sources._paths import read_capped

log = logging.getLogger("munim.sources.snapshot")

SNAPSHOT_DIR: Final = "snapshots"
SUFFIX: Final = ".json"
# The most snapshots kept; writing one more removes the least recently used.
MAX_SNAPSHOTS: Final = 32
# The most one stored snapshot may hold, enforced on write and on read. Parsing JSON takes several
# times the file size in memory, so this is set to what a laptop can load (200,000 vouchers is
# about 96 MiB), not to what a disk can hold.
MAX_SNAPSHOT_BYTES: Final = 400 * 1024 * 1024
_REPLACE_TRIES: Final = 5
_REPLACE_PAUSE_SECONDS: Final = 0.05
_FIX = "Check that the server's state directory (the state_dir setting) exists and this user can write it."
_STALE_FIX = "Call books_open again and use the handle it returns."


def unavailable(message: str) -> MunimError:
    return MunimError(SOURCE_UNAVAILABLE, message, _FIX)


def stale(message: str) -> MunimError:
    return MunimError(STALE_HANDLE, message, _STALE_FIX)


def directory(state_dir: Path, *, create: bool) -> Path:
    """The snapshot directory, created private to the user where the OS allows."""
    path = state_dir / SNAPSHOT_DIR
    if create:
        try:
            path.mkdir(mode=0o700, parents=True, exist_ok=True)
            if os.name == "posix":
                path.chmod(0o700)  # mkdir's mode is masked by umask, and an old dir may be wider
        except OSError:
            raise unavailable("The snapshot store could not be created.") from None
    return path


def stat_key(path: Path) -> tuple[int, int, int] | None:
    """(size, mtime_ns, inode) of a stored file, or None when none is stored there."""
    try:
        st = path.stat()
    except (FileNotFoundError, NotADirectoryError):
        return None
    except OSError:
        raise unavailable("The snapshot store could not be read.") from None
    return st.st_size, st.st_mtime_ns, st.st_ino


def read(path: Path) -> bytes | None:
    """The stored bytes, or None when no snapshot is stored there."""
    try:
        if path.is_dir():
            raise stale("The stored snapshot is damaged.")
        with path.open("rb") as handle:
            data = read_capped(handle, MAX_SNAPSHOT_BYTES)
    except (FileNotFoundError, NotADirectoryError):
        return None
    except OSError:
        raise unavailable("The snapshot store could not be read.") from None
    if len(data) > MAX_SNAPSHOT_BYTES:
        raise stale("The stored snapshot is larger than any snapshot this server writes.")
    return data


def touch(path: Path) -> None:
    """Mark a snapshot as just used (its access time), keeping its modification time."""
    try:
        os.utime(path, ns=(time.time_ns(), path.stat().st_mtime_ns))
    except OSError as exc:
        log.warning("could not mark a snapshot as used (%s)", type(exc).__name__)


def write(path: Path, data: bytes) -> None:
    """Store ``data`` at ``path`` atomically, then keep at most ``MAX_SNAPSHOTS``."""
    if len(data) > MAX_SNAPSHOT_BYTES:
        raise MunimError(
            SOURCE_INVALID,
            f"These books need more than {MAX_SNAPSHOT_BYTES} bytes as a snapshot.",
            "Open a smaller set of books, such as one company's export for one year.",
        )
    try:
        if not _same(path, data):
            _replace(path, data)
        touch(path)
    except OSError:
        raise unavailable("The snapshot could not be stored.") from None
    _prune(path.parent, keep=path)


def _same(path: Path, data: bytes) -> bool:
    try:
        with path.open("rb") as existing:
            return existing.read(len(data) + 1) == data
    except FileNotFoundError:
        return False


def _replace(path: Path, data: bytes) -> None:
    fd, tmp = tempfile.mkstemp(prefix=".tmp-", suffix=".part", dir=path.parent)  # mode 0o600
    try:
        with os.fdopen(fd, "wb") as out:
            out.write(data)
            out.flush()
            os.fsync(out.fileno())
        for attempt in range(_REPLACE_TRIES):
            try:
                os.replace(tmp, path)
                return
            except PermissionError:
                # Windows refuses to replace a file another process has open; it is brief.
                if attempt == _REPLACE_TRIES - 1:
                    raise
                time.sleep(_REPLACE_PAUSE_SECONDS)
    finally:
        with contextlib.suppress(FileNotFoundError):
            os.unlink(tmp)


def _stored(folder: Path, shape: re.Pattern[str]) -> Iterator[tuple[int, str, Path]]:
    for entry in os.scandir(folder):
        name = entry.name
        if name.endswith(SUFFIX) and shape.fullmatch(name[: -len(SUFFIX)]) and entry.is_file():
            yield entry.stat().st_atime_ns, name, Path(entry.path)


HANDLE_SHAPE: Final = re.compile(r"bk[1-9][0-9]{0,3}-[0-9]{4}-[0-9]{2}-[0-9a-f]{40}", re.ASCII)


def _prune(folder: Path, *, keep: Path) -> None:
    """Remove the least recently used snapshots beyond ``MAX_SNAPSHOTS``; never ``keep``."""
    try:
        stored = sorted(_stored(folder, HANDLE_SHAPE))
    except OSError as exc:
        log.warning("could not list the snapshot store to prune it (%s)", type(exc).__name__)
        return
    excess = len(stored) - MAX_SNAPSHOTS
    for _, _, path in stored:
        if excess <= 0:
            break
        if path.name == keep.name:
            continue
        try:
            path.unlink(missing_ok=True)
            excess -= 1
        except OSError as exc:
            log.warning("could not remove an old snapshot (%s)", type(exc).__name__)
