"""
Replace a file atomically, with a destination check that names the path asked for.

A write that is interrupted, runs out of space or loses its destination must
leave the earlier file whole and no staging file behind. This module is the one
implementation of that for every command and API that writes a document:

* :func:`atomic_write_text` - replace a UTF-8 text file
* :func:`atomic_write_bytes` - replace a binary file
* :func:`remove_quietly` - remove a staging file without hiding an error that is
  already travelling

The document is staged in a hidden sibling of the target, flushed to disk and
renamed over the target, so a reader sees the old file or the new one. The
destination is checked first, so a missing directory, a directory where a file
was asked for or a file that belongs to another user is reported with the path
the caller passed instead of the name of a hidden temporary file. A new file gets
the mode any other new file in that directory would get under the caller's
umask; an existing target keeps its own mode.

Example::

    >>> import os
    >>> from pyfcstm.utils.atomic import atomic_write_text
    >>> _ = atomic_write_text('report.txt', 'ok\\n')
    >>> with open('report.txt', encoding='utf-8') as handle:
    ...     handle.read()
    'ok\\n'
    >>> sorted(os.listdir('.'))
    ['report.txt']
"""

import contextlib
import os
import uuid
from pathlib import Path
from typing import Any, Iterator, Optional, Tuple, Union

from .logging import get_logger, report_degradation

_logger = get_logger(__name__)


# A collision needs a neighbour guessing 64 bits; a few tries turn that into a
# clear error rather than an unbounded loop.
_TEMPORARY_NAME_ATTEMPTS = 8


@contextlib.contextmanager
def _staging_file(target: Path, binary: bool) -> Iterator[Tuple[Any, Path, int]]:
    """
    Own the file a write is staged in, for as long as it exists.

    A context manager rather than a factory, because the descriptor and the path
    have to be owned from the instant they exist.  Handing them back left a
    window between the return and the caller's own ``try`` in which a Ctrl-C
    unwound the stack with nobody holding either -- one leaked descriptor and one
    leaked file, measured through :meth:`pyfcstm.diagram.api.Diagram.save`.  Keeping one ``try`` for
    the set-up and a second one around the body left the same window between
    them.  So the single ``try`` below is entered before either resource exists:
    that is what makes every line from the creation to the removal owned, rather
    than moving the unowned line further along.

    A nested ``try`` while a resource is held brings the gap straight back.  From
    Python 3.11 the statement compiles to no instruction of its own and the line
    event lands before the exception table covers the block, so the ``try:`` line
    itself is unowned -- an inner one around the ``yield`` leaked the staging file
    on 3.11 and 3.14 while passing on 3.10.  Anything needing a handler while the
    descriptor or the file exists therefore belongs in a function of its own.

    Two nested ones remain, each exempt for its own reason and neither of them
    "nothing is held".  The one in the loop runs before the file exists, so an
    interrupt on its ``try:`` line has nothing to leave behind.  The one in the
    ``finally`` does hold a descriptor, and is exempt only because it is past the
    ``yield``: an interrupt delivered into cleanup is the single case no Python
    program survives, which is where the probe stops for the same reason.  A third
    one, anywhere between the creation and the ``yield``, would be a defect --
    which is why the handler that names the failed path does nothing else, and a
    removal that fails is recorded by remove_quietly rather than folded into the
    exception.  Folding it in cost the caller the exception's class, which is what
    they catch on.

    The file is opened with 0666 so the operating system applies the umask,
    exactly as it would for any other new file, and the mode that survives is
    read back from the descriptor.  That makes the file being written its own
    answer to "what mode should this end up with", so no second file has to be
    created and measured.  Where the platform has ``os.fchmod`` it is then
    tightened to 0600 for the duration of the write, because the document carries
    the model's source and the destination directory may be shared.  Windows has
    neither ``os.fchmod`` nor a mode beyond the read-only bit, so there the
    staging file keeps whatever the directory's own permissions gave it.

    On exit the stream is closed and the file removed, unless the body renamed it
    onto the target -- in which case there is nothing left at the staging path
    and the removal finds nothing to do.

    :param target: Destination the caller asked for.
    :type target: pathlib.Path
    :param binary: Whether the stream should accept bytes rather than text.
    :type binary: bool
    :return: Context manager yielding the open stream, the staging path, and the
        mode a new file receives in that directory.
    :rtype: contextlib.AbstractContextManager
    :raises OSError: If the directory will not accept a new file.
    """
    # `O_NOFOLLOW` and `O_BINARY` are what `tempfile` adds to its own open, kept
    # here for the same reasons: the first refuses to follow a symlink sitting at
    # the name, the second states binary intent at the point of creation. Both
    # are defensive rather than relied upon -- the name is freshly generated, so
    # nothing normal puts a symlink there -- and neither has a test, because what
    # they guard against is not a path a caller can reach.
    #
    # `O_BINARY` is belt and braces rather than load-bearing. `_io.FileIO` calls
    # `_setmode(self->fd, O_BINARY)` unconditionally on Windows, including when it
    # wraps a descriptor it was handed, so `os.fdopen` clears text translation
    # regardless -- checked against CPython 3.7 (Modules/_io/fileio.c:362,469)
    # and 3.14 (:397,508), where the `fd >= 0` branch only assigns and falls
    # through to that call.
    flags = os.O_CREAT | os.O_EXCL | os.O_WRONLY
    flags |= getattr(os, "O_NOFOLLOW", 0)
    flags |= getattr(os, "O_BINARY", 0)
    # One `try` for the whole life of both resources, entered before either of
    # them exists. Two blocks in sequence -- one to set up, one around the body --
    # leave every line between them owned by nobody, which is how the same leak
    # came back three times, a line further along each time.
    staging = None
    handle = -1
    stream = None
    try:
        for _ in range(_TEMPORARY_NAME_ATTEMPTS):
            # Named before it is created, so no line boundary can leave a file
            # behind with nothing that will remove it. Eight characters, matching
            # `NamedTemporaryFile`: a longer suffix eats into the NAME_MAX
            # headroom the target's own name leaves, and turned legal
            # 238-to-245-character names into ENAMETOOLONG. `O_EXCL` plus a retry
            # is what makes a collision harmless, not the width.
            staging = target.parent / (".%s.%s" % (target.name, uuid.uuid4().hex[:8]))
            try:
                handle = os.open(str(staging), flags, 0o666)
            except FileExistsError:
                # `O_EXCL` refused a name something else already holds, which is
                # the point of using it. That file is not ours to remove, so the
                # name goes back to being nothing before another is tried.
                staging = None
                continue
            except OSError:
                # `O_EXCL` means the open either created the file or created
                # nothing, and this is the second case: ENOSPC, EACCES, EROFS, or
                # ELOOP where `O_NOFOLLOW` refused a symlink already sitting at
                # the name. Nothing of ours is there to clean up either way.
                staging = None
                raise
            break
        else:
            raise OSError(
                "could not create a staging file beside %s after %d attempts"
                % (target, _TEMPORARY_NAME_ATTEMPTS)
            )
        default = os.fstat(handle).st_mode & 0o7777
        if hasattr(os, "fchmod"):
            # Restrictive while the document is being written, because it carries
            # the model's source and the directory may be shared. Windows has no
            # `fchmod` and no mode beyond the read-only bit.
            os.fchmod(handle, 0o600)
        stream = os.fdopen(
            handle,
            "wb" if binary else "w",
            **({} if binary else {"encoding": "utf-8", "newline": "\n"}),
        )
        yield stream, staging, default
    except OSError as error:
        # The path the caller asked for, whatever the operation names. A full disk
        # surfaced as a bare `[Errno 28] No space left on device` with no clue
        # which save it was, because the failure was on a descriptor rather than a
        # path; where the operation does name something -- `os.open`, `os.replace`
        # -- it names the staging file nobody asked about. This is the same reason
        # `_validate_write_target` exists, applied to the write itself. The class
        # and `errno` are left alone: callers catch `PermissionError` and read
        # `errno`, and `OSError.__str__` appends `filename` for us.
        #
        # Only where the OS raised it. An `OSError` built from a single message --
        # this module raises one when no staging name is free -- has no `errno`,
        # and setting `filename` switches `__str__` to the three-part form, which
        # would print `[Errno None] None: '<path>'` over the message. Those name
        # the target themselves.
        if error.errno is not None:
            error.filename = str(target)
            if error.filename2 is not None:
                # `os.replace` names both of its paths, and the first is the
                # staging file. Deleting the attribute rather than assigning
                # ``None`` is what gets `OSError.__str__` back to its one-path
                # form: the member is a pointer, so ``None`` still reads as set
                # and renders `-> None`.
                del error.filename2
        raise
    finally:
        # However this ends -- an interrupt at any line above included -- exactly
        # one thing owns the descriptor, and the file exists only if we made it.
        if stream is not None:
            _close_quietly(stream, staging)
        elif handle >= 0:
            try:
                os.close(handle)
            except OSError as close_error:
                # EBADF, where `os.fdopen` failed part-way and closed the
                # descriptor it had already wrapped. Nothing is leaking; there is
                # just nothing left to close.
                report_degradation(
                    _logger,
                    "could not close the staging descriptor for %s: %s",
                    staging,
                    close_error,
                )
        if staging is not None:
            remove_quietly(staging)


def _close_quietly(stream: Any, staging: Optional[Path]) -> None:
    """
    Close a staging stream, reporting rather than raising if it will not.

    :param stream: Stream opened on the staging file.
    :type stream: io.IOBase
    :param staging: Path the stream was opened on, for the message, or ``None``
        once ownership of the path has been handed on and the stream is already
        closed -- where there is nothing left to report.
    :type staging: pathlib.Path or None
    :return: ``None``.
    :rtype: None
    """
    try:
        stream.close()
    except OSError as close_error:
        # EIO or ENOSPC surfacing from buffered data that never reached the disk.
        # Whatever brought us here is the outcome the caller needs.
        report_degradation(
            _logger, "could not close the staging file %s: %s", staging, close_error
        )


def remove_quietly(path: Path) -> None:
    """
    Remove a temporary file, reporting rather than raising if it cannot be.

    :param path: Path that may or may not still exist.
    :type path: pathlib.Path
    :return: ``None``.
    :rtype: None
    """
    try:
        path.unlink()
    except FileNotFoundError:
        # A staging file renamed onto its target, or a viewer the user removed
        # while the window was open. Both are ordinary.
        pass
    except OSError as removal_error:
        # PermissionError from an indexer or a browser holding the handle, EROFS
        # or ENOSPC from a read-only or exhausted filesystem. Whatever brought us
        # here is what the caller needs to see, so this only gets recorded.
        report_degradation(
            _logger, "could not remove the temporary file %s: %s", path, removal_error
        )


def _final_mode(target: Path, requested: Optional[int], default: int) -> int:
    """
    Decide the mode the target should end up with.

    An explicit request wins, because callers use it for paths whose name is
    predictable and where an existing file may not be theirs.  Otherwise an
    existing target keeps its own mode -- re-saving must not silently downgrade
    a file someone made world-readable -- and a new one gets what any other new
    file in that directory would.

    :param target: Destination the caller asked for.
    :type target: pathlib.Path
    :param requested: Mode to force, or ``None``.
    :type requested: int, optional
    :param default: Mode a new file receives in the destination directory.
    :type default: int
    :return: Permission bits to apply before the replace.
    :rtype: int
    """
    if requested is not None:
        return requested
    try:
        return target.stat().st_mode & 0o7777
    except FileNotFoundError:
        # The usual case: the target does not exist yet, so there is no mode to
        # preserve. Other stat failures surface from _validate_write_target,
        # which runs first and re-raises them from its own is_dir() call.
        return default


def _write_protection_reason(target: Path) -> Optional[str]:
    """
    Say why an existing target must not be replaced, or ``None`` if it may be.

    The reason rather than a bare ``True``, because the two platforms refuse for
    different reasons: a single hardcoded message sent Windows users to look at
    file ownership, which is not the question there.

    On POSIX the question is ownership rather than writability.  ``os.replace``
    only needs write permission on the *directory*, so a file made read-only by
    somebody else would be swapped out silently -- and because an existing target
    keeps its own mode, nothing about the result would show it.  Our own
    read-only file is a different matter: the owner can put the write bit back at
    any time, so replacing it overrides nobody, and refusing on that basis made
    :meth:`pyfcstm.diagram.api.Diagram.save` a one-shot operation under a umask that clears the bit.

    :param target: Destination the caller asked for.
    :type target: pathlib.Path
    :return: Sentence completing "cannot write <path>: ...", or ``None``.
    :rtype: str or None
    """
    try:
        info = target.stat()
    except OSError:
        # FileNotFoundError when there is nothing to protect; any other stat
        # failure is raised by `_validate_write_target`'s own checks.
        return None
    if os.access(str(target), os.W_OK):
        return None
    if not hasattr(os, "geteuid"):
        # Windows. `os.replace` maps to `MoveFileEx(MOVEFILE_REPLACE_EXISTING)`,
        # which refuses a read-only target however it came to be read-only and
        # whoever owns it, so there is no ownership question to ask here and no
        # exemption to grant for a file of our own -- the platform withholds the
        # permission that POSIX takes from the directory. Saying so here keeps
        # the `MoveFileEx` failure, which names the staging file, out of the way.
        return "it is marked read-only; clear the read-only attribute and retry"
    if info.st_uid != os.geteuid():
        return "the file belongs to another user and is not writable"
    return None


def _validate_write_target(target: Path) -> None:
    """
    Reject a destination before a temporary sibling is created for it.

    Without this the failure surfaces from the sibling file instead: writing to
    a directory reported a permission error on a hidden dotfile in its parent,
    naming neither the path the caller passed nor the actual problem.

    :param target: Requested destination path.
    :type target: pathlib.Path
    :return: ``None``.
    :rtype: None
    :raises IsADirectoryError: If the destination is an existing directory.
    :raises FileNotFoundError: If the parent directory does not exist.
    :raises NotADirectoryError: If the parent exists but is not a directory.
    :raises PermissionError: If the target is an existing file that must not be
        replaced -- unwritable and owned by another user on POSIX, marked
        read-only on Windows -- or the parent directory will not accept a new
        file.
    """
    if target.is_dir():
        raise IsADirectoryError("cannot write %s: it is a directory" % target)
    parent = target.parent
    if not parent.exists():
        raise FileNotFoundError(
            "cannot write %s: the directory %s does not exist" % (target, parent)
        )
    if not parent.is_dir():
        raise NotADirectoryError(
            "cannot write %s: %s is not a directory" % (target, parent)
        )
    protection = _write_protection_reason(target)
    if protection is not None:
        raise PermissionError("cannot write %s: %s" % (target, protection))
    if not os.access(str(parent), os.W_OK):
        # Checked here for the same reason as the cases above: the write itself
        # fails on the staging sibling, so the caller is told about a hidden
        # `.doc.html.<random>` they never asked for. A read-only output
        # directory is an ordinary mistake and deserves an ordinary message.
        raise PermissionError(
            "cannot write %s: the directory %s is not writable" % (target, parent)
        )


def atomic_write_text(
    path: Union[str, os.PathLike], content: str, mode: Optional[int] = None
) -> Path:
    """
    Replace a text file atomically using a staging sibling.

    :param path: Destination path.
    :type path: str or os.PathLike
    :param content: Content to write.
    :type content: str
    :param mode: Force this mode on the result instead of deriving one.
    :type mode: int, optional
    :return: The destination path.
    :rtype: pathlib.Path
    :raises FileNotFoundError: If the parent directory does not exist.
    :raises IsADirectoryError: If ``path`` is an existing directory.
    :raises NotADirectoryError: If the parent path is not a directory.
    :raises PermissionError: If the target is an existing file that must not
        be replaced -- unwritable and owned by another user on POSIX, marked
        read-only on Windows -- or its directory will not accept a new file.
    :raises OSError: If the write itself fails, for example on a full or
        read-only filesystem.
    """
    target = Path(path)
    _validate_write_target(target)
    # The staging file has an owner for its whole life, so no unwinding -- an
    # interrupt included -- can leave the descriptor or the file behind.
    with _staging_file(target, binary=False) as (stream, staging, default):
        stream.write(content)
        stream.flush()
        os.fsync(stream.fileno())
        stream.close()
        os.chmod(str(staging), _final_mode(target, mode, default))
        os.replace(str(staging), str(target))
    return target


def atomic_write_bytes(
    path: Union[str, os.PathLike], content: bytes, mode: Optional[int] = None
) -> Path:
    """
    Replace a binary file atomically using a staging sibling.

    :param path: Destination path.
    :type path: str or os.PathLike
    :param content: Content to write.
    :type content: bytes
    :param mode: Force this mode on the result instead of deriving one.
    :type mode: int, optional
    :return: The destination path.
    :rtype: pathlib.Path
    :raises FileNotFoundError: If the parent directory does not exist.
    :raises IsADirectoryError: If ``path`` is an existing directory.
    :raises NotADirectoryError: If the parent path is not a directory.
    :raises PermissionError: If the target is an existing file that must not
        be replaced -- unwritable and owned by another user on POSIX, marked
        read-only on Windows -- or its directory will not accept a new file.
    :raises OSError: If the write itself fails, for example on a full or
        read-only filesystem.
    """
    target = Path(path)
    _validate_write_target(target)
    # The staging file has an owner for its whole life, so no unwinding -- an
    # interrupt included -- can leave the descriptor or the file behind.
    with _staging_file(target, binary=True) as (stream, staging, default):
        stream.write(content)
        stream.flush()
        os.fsync(stream.fileno())
        stream.close()
        os.chmod(str(staging), _final_mode(target, mode, default))
        os.replace(str(staging), str(target))
    return target
