"""Private local cache directories and per-configuration process locks."""

import os
from contextlib import contextmanager
from pathlib import Path

from .errors import CompiledSimulationBuildError


def private(path: Path):
    """Create an owned directory. Never relax permissions on a caller's path."""
    path.mkdir(mode=0o700, parents=True, exist_ok=True)
    info = path.lstat()
    if path.is_symlink() or (os.name != "nt" and (info.st_uid != os.geteuid() or info.st_mode & 0o022)):
        raise CompiledSimulationBuildError("cache", f"Use a private cache directory: {path}")
    return path


def _acquire(fd):
    if os.name == "nt":
        import errno
        import msvcrt
        import time

        while True:
            try:
                msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
                return
            except OSError as error:
                # OSError: another process owns this byte. Propagate all other lock errors.
                if error.errno != errno.EACCES:
                    raise
                time.sleep(0.05)
    else:
        import fcntl
        fcntl.flock(fd, fcntl.LOCK_EX)


@contextmanager
def exclusive(folder):
    """A single lock guards the Ninja workspace and publication in that folder.

    The OS releases both flock and Windows byte-range locks on descriptor
    close. Keep the inode permanently so waiters always lock the same file.
    """
    with (folder / ".lock").open("a+b") as stream:
        stream.seek(0)
        _acquire(stream.fileno())
        yield
