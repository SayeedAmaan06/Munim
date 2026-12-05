"""The alias key: 32 random bytes in the state directory, created once and never replaced.

The key makes aliases keyed hashes, so nobody without it can test a guess, and the cursor key is
derived from it. It is created atomically (a private temporary file hard-linked into place), so
two processes starting together agree on one key, and on Windows it is restricted to the current
user and SYSTEM with ``icacls``.
"""

from __future__ import annotations

import hashlib
import hmac
import logging
import os
import secrets
import subprocess
import sys
from pathlib import Path
from typing import Final

from munim.errors import INTERNAL_ERROR, MunimError

logger = logging.getLogger("munim.privacy_key")

KEY_FILE: Final = "alias.key"
KEY_BYTES: Final = 32
PRIVATE_FILE_MODE: Final = 0o600
PRIVATE_DIR_MODE: Final = 0o700
KEY_READ_ATTEMPTS: Final = 50
CURSOR_KEY_LABEL: Final = b"munim/cursor-key/v1"
ICACLS_TIMEOUT_SECONDS: Final = 10
# Everyone, Users, Authenticated Users, Administrators, CREATOR OWNER, OWNER RIGHTS.
_BROAD_SIDS: Final = ("*S-1-1-0", "*S-1-5-32-545", "*S-1-5-11", "*S-1-5-32-544", "*S-1-3-0", "*S-1-3-4")
_SYSTEM_SID: Final = "*S-1-5-18"


def _key_error(message: str) -> MunimError:
    return MunimError(
        INTERNAL_ERROR,
        message,
        "Stop every Munim process, check that the state directory belongs to this user, "
        "and delete alias.key there if it is damaged (aliases will change).",
    )


def _in_profile(path: Path) -> bool:
    """Whether a path is inside the current user's profile, which Windows keeps private."""
    profile = os.environ.get("USERPROFILE", "")
    if not profile:
        return False
    home = Path(profile).resolve()
    target = path.resolve()
    return target == home or home in target.parents


def _unrestricted(path: Path, reason: str) -> None:
    """Carry on with inherited permissions only inside the user's profile; else fail closed."""
    if _in_profile(path):
        logger.warning("could not restrict a state path (%s); it stays private to the profile", reason)
        return
    raise MunimError(
        INTERNAL_ERROR,
        "The permissions of the state directory could not be set.",
        "Choose a state directory under your user profile folder with --state-dir or MUNIM_STATE_DIR.",
    )


def _restrict(path: Path, *, directory: bool) -> None:
    """On Windows, let only the current user (and SYSTEM) open the path. POSIX uses the mode.

    If that fails, the key is created only when the path is inside the user's profile.
    """
    if sys.platform != "win32":
        return
    user = os.environ.get("USERNAME", "")
    if not user:
        _unrestricted(path, "USERNAME is not set")
        return
    grant = f"{user}:(OI)(CI)F" if directory else f"{user}:F"
    icacls = Path(os.environ.get("SYSTEMROOT", r"C:\Windows")) / "System32" / "icacls.exe"
    args = [str(icacls), str(path), "/inheritance:r", "/grant:r", grant, "/grant:r", f"{_SYSTEM_SID}:F"]
    args.extend(("/remove:g", *_BROAD_SIDS))
    try:
        done = subprocess.run(args, capture_output=True, check=False, timeout=ICACLS_TIMEOUT_SECONDS)  # noqa: S603
    except (subprocess.TimeoutExpired, OSError):
        _unrestricted(path, "icacls did not run")
        return
    if done.returncode != 0:
        _unrestricted(path, f"icacls exit code {done.returncode}")


def _read_key(path: Path) -> bytes:
    for _ in range(KEY_READ_ATTEMPTS):
        try:
            key = path.read_bytes()
        except OSError:
            raise _key_error("The alias key in the state directory cannot be read.") from None
        if len(key) == KEY_BYTES:
            return key
        if len(key) > KEY_BYTES:
            break
    raise _key_error("The alias key in the state directory is damaged.")


def load_key(state_dir: Path) -> bytes:
    """The alias key: created once, atomically, with private permissions; else read.

    The key is written to a private temporary file and then hard-linked into place, which fails
    if another process got there first; the loser reads the winner's key. A damaged key is never
    replaced: a new key would change every alias.
    """
    path = state_dir / KEY_FILE
    try:
        fresh = not state_dir.exists()
        state_dir.mkdir(mode=PRIVATE_DIR_MODE, parents=True, exist_ok=True)
        if fresh:
            _restrict(state_dir, directory=True)
        if path.exists():
            return _read_key(path)
        return _create_key(state_dir, path)
    except OSError:
        raise _key_error("The state directory cannot be read or written.") from None


def _create_key(state_dir: Path, path: Path) -> bytes:
    tmp = state_dir / f".{KEY_FILE}.{secrets.token_hex(8)}.tmp"
    key = secrets.token_bytes(KEY_BYTES)
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_BINARY", 0), PRIVATE_FILE_MODE)
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(key)
            handle.flush()
            os.fsync(handle.fileno())
        _restrict(tmp, directory=False)
        try:
            os.link(tmp, path)
        except FileExistsError:
            return _read_key(path)
        return key
    finally:
        try:
            tmp.unlink(missing_ok=True)
        except OSError:
            # A cleanup failure never replaces the result or the first error.
            logger.warning("a temporary key file could not be removed from the state directory")


def cursor_key(key: bytes) -> bytes:
    """The key for cursor hashes, derived from the alias key and never equal to it."""
    return hmac.new(key, CURSOR_KEY_LABEL, hashlib.sha256).digest()
