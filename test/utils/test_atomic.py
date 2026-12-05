"""Atomic file replacement: modes, destination checks and interrupt safety."""

import ast
import dis
import errno
import inspect
import logging
import os
from pathlib import Path
import stat
import sys
from unittest import mock

import pytest

from pyfcstm.utils import atomic

pytestmark = pytest.mark.unittest


def test_atomic_writes_remove_their_temporary_when_interrupted(tmp_path, monkeypatch):
    # Only OSError was cleaned up, so Ctrl-C part-way through a ~30 MB document
    # left the temporary sibling behind at full size. SIGKILL cannot be covered
    # from inside the process; an interrupt can.

    def interrupt(*_args, **_kwargs):
        raise KeyboardInterrupt

    monkeypatch.setattr(atomic, "_final_mode", interrupt)
    for writer, payload, name in (
        (atomic.atomic_write_text, "x" * 4096, "page.html"),
        (atomic.atomic_write_bytes, b"x" * 4096, "image.png"),
    ):
        with pytest.raises(KeyboardInterrupt):
            writer(tmp_path / name, payload)
    assert sorted(item.name for item in tmp_path.iterdir()) == [], (
        "an interrupted atomic write must not leave its temporary sibling"
    )


@pytest.mark.skipif(os.name == "nt", reason="RLIMIT_FSIZE is a POSIX rule")
def test_a_write_failure_names_the_file_the_caller_asked_for(tmp_path):
    # A real out-of-space failure rather than an injected one: `RLIMIT_FSIZE` is
    # the controllable stand-in for a full disk, and it arrives on a descriptor,
    # so the OS names nothing. Callers saw a bare `[Errno 27] File too large` and
    # could not tell which save it was. The class and errno are what they branch
    # on, so those are left alone, and the staging file they never asked about
    # stays out of the message.

    import resource

    target = tmp_path / "page.html"
    soft, hard = resource.getrlimit(resource.RLIMIT_FSIZE)
    resource.setrlimit(resource.RLIMIT_FSIZE, (1 << 20, hard))
    try:
        with pytest.raises(OSError) as caught:
            atomic.atomic_write_text(target, "x" * (4 << 20))
    finally:
        resource.setrlimit(resource.RLIMIT_FSIZE, (soft, hard))
    assert caught.value.errno in (27, 28), "EFBIG or ENOSPC, not a bug in the test"
    assert str(target) in str(caught.value)
    assert ".page.html." not in str(caught.value), (
        "the staging name is not the caller's"
    )
    assert not target.exists(), "and a failed write leaves no half-written target"


def test_a_cleanup_that_fails_is_recorded_rather_than_replacing_the_error(
    tmp_path, monkeypatch, caplog
):
    # Removing the staging file can fail after a failed write. Folding that into
    # the exception cost the caller its class -- `except PermissionError` stopped
    # matching -- so it is recorded instead, where it can still be found.

    def denied(*_args, **_kwargs):
        raise PermissionError(13, "Permission denied")

    def fail_unlink(self, *_args, **_kwargs):
        raise PermissionError("cannot unlink")

    monkeypatch.setattr(atomic, "_final_mode", denied)
    monkeypatch.setattr(Path, "unlink", fail_unlink)
    with caplog.at_level(logging.WARNING):
        with pytest.raises(PermissionError) as caught:
            atomic.atomic_write_text(tmp_path / "page.html", "x")
    assert caught.value.errno == 13, "the class and errno reach the caller intact"
    assert "cannot unlink" in caplog.text, "and the removal failure is still findable"


@pytest.mark.skipif(os.name == "nt", reason="POSIX file modes")
def test_a_write_denying_mask_is_honoured_like_a_plain_file(tmp_path):
    # The Windows shortcut this replaced returned 0666 unconditionally, on the
    # premise that Windows has no umask. It does: the CRT `_umask` governs the
    # read-only attribute, so a caller masking the write bit asks for
    # read-only files and used to get writable ones, with the mode step
    # clearing the very bit the mask had set. This is the POSIX equivalent of
    # that case -- a mask that removes write -- and the written document has to
    # match what the platform would have given any other new file.

    previous = os.umask(0o222)
    try:
        target = tmp_path / "doc.html"
        atomic.atomic_write_text(target, "x")
        plain = tmp_path / "plain.txt"
        handle = os.open(str(plain), os.O_CREAT | os.O_WRONLY, 0o666)
        os.close(handle)
        assert stat.S_IMODE(target.stat().st_mode) == stat.S_IMODE(plain.stat().st_mode)
        assert stat.S_IMODE(target.stat().st_mode) == 0o444
    finally:
        os.umask(previous)


@pytest.mark.skipif(os.name == "nt", reason="POSIX file modes")
@pytest.mark.parametrize("writer_name", ["atomic_write_text", "atomic_write_bytes"])
@pytest.mark.parametrize("mask", [0o022, 0o002])
def test_the_staging_file_is_private_while_it_is_being_written(
    writer_name, mask, tmp_path
):
    # The document carries the model's source and the destination directory may
    # be shared, so the sibling is created at the umask default and tightened to
    # 0600 before anything is written into it. Asserting the final mode cannot
    # see that: dropping the tightening leaves the target correct and the
    # staging file world-readable for the length of a ~29 MB write.

    payload = "x" * 65536 if writer_name.endswith("text") else b"x" * 65536
    observed = []
    real_fdopen = os.fdopen

    def sampling_fdopen(handle, *args, **kwargs):
        # The descriptor is open and the sibling exists, and nothing has been
        # written into it yet: this is the start of the window.
        for item in tmp_path.iterdir():
            if item.name.startswith("."):
                observed.append(stat.S_IMODE(item.stat().st_mode))
        return real_fdopen(handle, *args, **kwargs)

    previous = os.umask(mask)
    try:
        with mock.patch.object(os, "fdopen", sampling_fdopen):
            getattr(atomic, writer_name)(tmp_path / "doc.out", payload)
    finally:
        os.umask(previous)

    assert observed, "the staging file was never sampled mid-write"
    assert observed[0] == 0o600, "staging mode was %04o" % observed[0]
    assert stat.S_IMODE((tmp_path / "doc.out").stat().st_mode) == 0o666 & ~mask


def test_binary_writes_round_trip_every_byte(tmp_path):
    # What a caller gets from an ordinary `save("diagram.png")`. The bytes have
    # to survive the descriptor, the `fdopen` wrapper and the replace untouched,
    # so the payload carries every byte value, CR/LF runs and a PNG signature.
    #
    # Windows translation is not the hazard it first looked like: `_io.FileIO`
    # calls `_setmode(fd, O_BINARY)` even when wrapping a descriptor it was
    # handed, so `os.fdopen(handle, "wb")` clears it regardless of the open
    # flags. This holds the outcome rather than that mechanism.

    payload = bytes(range(256)) + b"\x0d\x0a\x0a\x0d" * 64 + b"\x89PNG\r\n\x1a\n"
    target = tmp_path / "diagram.png"
    atomic.atomic_write_bytes(target, payload)
    assert target.read_bytes() == payload
    assert target.stat().st_size == len(payload)


@pytest.mark.skipif(os.name == "nt", reason="POSIX directory permissions")
def test_an_unwritable_output_directory_names_the_path_the_caller_gave(tmp_path):
    # A read-only output directory is an ordinary mistake. Without this check the
    # failure comes from the staging sibling, so the caller is told about a
    # hidden `.doc.html.<random>` they never asked for -- the class of message
    # `_validate_write_target` exists to remove.

    directory = tmp_path / "readonly"
    directory.mkdir()
    os.chmod(directory, 0o555)
    try:
        with pytest.raises(PermissionError, match="is not writable") as caught:
            atomic.atomic_write_text(directory / "doc.html", "x")
    finally:
        os.chmod(directory, 0o755)
    message = str(caught.value)
    assert str(directory / "doc.html") in message
    assert ".doc.html." not in message


@pytest.mark.skipif(os.name == "nt", reason="POSIX file modes")
@pytest.mark.parametrize("writer_name", ["atomic_write_text", "atomic_write_bytes"])
def test_rewriting_a_file_keeps_the_mode_it_already_had(writer_name, tmp_path):
    # Re-saving must not silently tighten a file someone widened. Under the
    # common umask 022 a 0664 target would come back 0644 if the mode were taken
    # from the staging file instead of the target -- the content is still correct,
    # so nothing that checks only content or only new files can see it.

    payload = "x" * 32 if writer_name.endswith("text") else b"x" * 32
    target = tmp_path / "doc.out"
    target.write_bytes(b"old")
    os.chmod(target, 0o664)
    previous = os.umask(0o022)
    try:
        getattr(atomic, writer_name)(target, payload)
    finally:
        os.umask(previous)
    assert stat.S_IMODE(target.stat().st_mode) == 0o664
    assert target.stat().st_size == 32


@pytest.mark.skipif(os.name == "nt", reason="POSIX file modes")
@pytest.mark.parametrize("writer_name", ["atomic_write_text", "atomic_write_bytes"])
def test_an_explicit_mode_wins_over_a_pre_created_file(writer_name, tmp_path):
    # The third branch of `_final_mode`, and the reason it comes first: `show()`
    # writes to a path derived from the document digest, so someone else may have
    # got there and left a permissive file behind. Preserving that file's mode
    # would hand its permissions to fresh content.
    #
    # The target has to exist and be permissive for this to mean anything --
    # against a missing target both branches return something that passes.

    payload = "x" * 32 if writer_name.endswith("text") else b"x" * 32
    target = tmp_path / "viewer.html"
    target.write_bytes(b"")
    os.chmod(target, 0o666)
    getattr(atomic, writer_name)(target, payload, mode=0o600)
    assert stat.S_IMODE(target.stat().st_mode) == 0o600
    assert target.stat().st_size == 32


@pytest.mark.skipif(os.name == "nt", reason="POSIX ownership and modes")
def test_a_read_only_file_of_our_own_can_still_be_replaced(tmp_path):
    # "Not writable" is the wrong test on its own. Under a mask that removes
    # write this library's own first save produces a 0444 file, so refusing on
    # that basis made `save()` a one-shot operation and blamed the caller's
    # permissions for it. An owner can chmod their own file back, so replacing
    # it overrides nobody.

    target = tmp_path / "out.json"
    previous = os.umask(0o222)
    try:
        atomic.atomic_write_text(target, "first")
        assert stat.S_IMODE(target.stat().st_mode) == 0o444
        atomic.atomic_write_text(target, "second")
    finally:
        os.umask(previous)
    assert target.read_text(encoding="utf-8") == "second"
    assert stat.S_IMODE(target.stat().st_mode) == 0o444


@pytest.mark.skipif(os.name == "nt", reason="POSIX ownership")
def test_a_read_only_file_of_another_user_is_left_alone(tmp_path, monkeypatch):
    # The case the check exists for: `os.replace` needs write permission on the
    # directory only, so somebody else's read-only file would be swapped out
    # silently -- and since an existing target keeps its mode, the result would
    # carry no sign of it.
    #
    # The owner is faked rather than the file. Probing a host file (`/etc/hostname`)
    # skipped on every macOS runner, where that path does not exist, so deleting
    # this rule outright stayed green on five of the platforms it has to hold on
    # -- the quiet counterpart of the `/proc` dependency that at least failed
    # loudly. Faking `os.geteuid` is faking the one thing the rule reads, and it
    # lets the same file answer both ways in one test.

    target = tmp_path / "diagram.html"
    atomic.atomic_write_text(target, "first")
    os.chmod(str(target), 0o444)
    if os.access(str(target), os.W_OK):
        pytest.skip("running as a user who can write any file, so nothing is protected")
    monkeypatch.setattr(os, "geteuid", lambda: target.stat().st_uid + 1)
    with pytest.raises(PermissionError, match="belongs to another user"):
        atomic.atomic_write_text(target, "second")
    assert target.read_text(encoding="utf-8") == "first", "the refusal must not write"
    monkeypatch.undo()
    # Ours again, and now replaceable: one rule, two answers, same file.
    atomic.atomic_write_text(target, "second")
    assert target.read_text(encoding="utf-8") == "second"
    assert stat.S_IMODE(target.stat().st_mode) == 0o444, "the protection travels"


@pytest.mark.unittest
@pytest.mark.skipif(os.name != "nt", reason="the read-only attribute is a Windows rule")
def test_a_read_only_file_on_windows_says_which_attribute_to_clear(tmp_path):
    # `MoveFileEx` refuses a read-only target whoever owns it, so Windows cannot
    # grant the exemption POSIX grants for a file of our own. It also cannot be
    # told the POSIX reason: a single message blamed file ownership, which is not
    # the question here and sends the reader somewhere they cannot fix it.

    target = tmp_path / "diagram.html"
    atomic.atomic_write_text(target, "first")
    os.chmod(str(target), stat.S_IREAD)
    try:
        with pytest.raises(PermissionError, match="read-only attribute"):
            atomic.atomic_write_text(target, "second")
    finally:
        os.chmod(str(target), stat.S_IWRITE | stat.S_IREAD)
    assert target.read_text(encoding="utf-8") == "first"


@pytest.mark.skipif(os.name == "nt", reason="POSIX NAME_MAX")
@pytest.mark.parametrize("length", [230, 238, 245])
def test_a_long_but_legal_target_name_can_still_be_written(length, tmp_path):
    # The staging name is the target's plus a prefix and a random suffix, so it
    # is what runs into NAME_MAX first. A 16-character suffix cost eight bytes
    # of headroom against the `NamedTemporaryFile` this replaced and turned
    # legal 238-to-245-character names into ENAMETOOLONG.

    target = tmp_path / ("a" * (length - 5) + ".json")
    atomic.atomic_write_text(target, "x" * 16)
    assert target.read_text(encoding="utf-8") == "x" * 16


def _next_free_descriptor():
    """Lowest unused descriptor number, as a portable leak probe."""
    handle = os.open(os.devnull, os.O_RDONLY)
    os.close(handle)
    return handle


def test_no_handler_is_entered_while_the_staging_file_is_held():
    # The rule this states in a form that can fail. The same leak came back three
    # times, the last because a nested `try` for the two-cause message sat between
    # the descriptor and the `yield`: from 3.11 the `try:` line is itself unowned,
    # so entering one while something is held reopens the window the outer `try`
    # exists to close. The line probe sees that only on 3.11 and later -- this
    # sees it on every version, which is what makes the rule a gate rather than a
    # paragraph. The two nested handlers that remain are exempt for reasons that
    # are not "nothing is held", so neither can stand in for a third.
    #
    # `ast.Try` only, deliberately. A handler written as a `with` -- a
    # `contextlib.suppress`, say -- does not have the defect: `BEFORE_WITH` is a
    # real instruction, so its line event lands inside the enclosing range.
    # Measured on 3.10, 3.11 and 3.14, where only the cleanup's own body line
    # escapes and that is true of every version.

    function = next(
        node
        for node in ast.walk(
            ast.parse(Path(atomic.__file__).read_text(encoding="utf-8"))
        )
        if isinstance(node, ast.FunctionDef) and node.name == "_staging_file"
    )
    outer = next(node for node in function.body if isinstance(node, ast.Try))
    yield_line = min(
        node.lineno for node in ast.walk(function) if isinstance(node, ast.Yield)
    )
    creation = min(
        node.lineno
        for node in ast.walk(outer)
        if isinstance(node, ast.Call) and getattr(node.func, "attr", None) == "open"
    )
    assert creation < yield_line, "the staging file is not created before the yield"
    held = [
        node.lineno
        for node in ast.walk(outer)
        if isinstance(node, ast.Try)
        and node is not outer
        and creation < node.lineno < yield_line
    ]
    assert held == [], "a handler is entered while the file is held, at lines %r" % (
        held,
    )


def _statement_lines(function, through=None):
    """
    Line numbers that report a ``line`` trace event, optionally up to ``through``.

    Read from the code object rather than the source text, because a text filter
    counted docstring prose as statements: `_staging_file` has enough of it to
    satisfy on its own the assertion meant to prove the body had been found, and
    every one of those lines was an injection that could never fire.
    """
    inner = getattr(function, "__wrapped__", function)
    # `None` for the artificial instructions 3.11 and later emit, which belong to
    # no source line and can never carry a line event.
    found = {line for _, line in dis.findlinestarts(inner.__code__) if line is not None}
    if through is not None:
        found = {line for line in found if line <= through}
    assert len(found) > 5, "the body of %s was not located" % inner.__name__
    return sorted(found)


def _yield_line(function):
    """Source line of the single ``yield`` in a generator function."""
    inner = getattr(function, "__wrapped__", function)
    lines, start = inspect.getsourcelines(inner)
    offsets = [i for i, line in enumerate(lines) if line.strip().startswith("yield ")]
    assert len(offsets) == 1, "expected one yield in %s" % inner.__name__
    return start + offsets[0]


@pytest.mark.skipif(os.name == "nt", reason="POSIX modes")
@pytest.mark.parametrize("writer_name", ["atomic_write_text", "atomic_write_bytes"])
def test_an_interrupted_overwrite_leaves_the_earlier_file_whole(writer_name, tmp_path):
    # The property a caller actually depends on, which the leak probe cannot see:
    # it watches descriptors, streams and staging files, so moving `os.replace`
    # ahead of the write kept every test green while a Ctrl-C truncated the
    # document that was already there. Real SIGINT runs measured this by hand;
    # here it is a gate. At every line the file is either what it was -- content
    # and mode -- or the new content in full, and never anything between.

    writer = getattr(atomic, writer_name)
    earlier = b"EARLIER-CONTENT-MUST-SURVIVE"
    fresh = b"N" * 64
    payload = fresh.decode("ascii") if writer_name.endswith("text") else fresh
    source = Path(atomic.__file__)
    executable = _statement_lines(writer) + _statement_lines(
        atomic._staging_file, through=_yield_line(atomic._staging_file)
    )

    damaged = []
    for line_number in executable:
        directory = tmp_path / ("line%d" % line_number)
        directory.mkdir()
        target = directory / "diagram.out"
        target.write_bytes(earlier)
        os.chmod(str(target), 0o604)
        fired = []

        def tracer(frame, event, _arg, wanted=line_number, seen=fired):
            if (
                event == "line"
                and frame.f_code.co_filename == str(source)
                and frame.f_lineno == wanted
                and not seen
            ):
                seen.append(True)
                raise KeyboardInterrupt
            return tracer

        # Restore whatever was tracing before rather than clearing the slot:
        # ``sys.settrace(None)`` removes coverage's own tracer too, and
        # everything that runs after this test in the same process then goes
        # unmeasured. The symptom is a coverage report that shrinks when this
        # file happens to run first.
        previous_tracer = sys.gettrace()
        sys.settrace(tracer)
        try:
            writer(target, payload)
        except BaseException:  # noqa: BLE001 - the file's state is what matters
            pass
        finally:
            sys.settrace(previous_tracer)
        if not fired:
            continue
        found = target.read_bytes() if target.exists() else None
        mode = stat.S_IMODE(target.stat().st_mode) if target.exists() else None
        if found == earlier and mode != 0o604:
            damaged.append((line_number, "mode became %r" % (mode,)))
        elif found not in (earlier, fresh):
            damaged.append((line_number, "content became %r" % (found,)))
    assert damaged == [], "interrupting these lines damaged the earlier file: %r" % (
        damaged,
    )


@pytest.mark.parametrize("writer_name", ["atomic_write_text", "atomic_write_bytes"])
def test_no_line_of_the_write_leaks_on_an_interrupt(writer_name, tmp_path, monkeypatch):
    # Ctrl-C is an ordinary way for a ~29 MB save to end, and the leak it caused
    # moved rather than closed three times: guarding the point that was measured
    # left the next line exposed. Enumerating the writer alone is what let that
    # happen twice over -- the staging file is created in a helper, whose lines
    # the probe could not see, so a leak that moved in there read as fixed. Both
    # are covered now, and no line of either may leave a descriptor or a staging
    # file behind.

    writer = getattr(atomic, writer_name)
    payload = "x" * 64 if writer_name.endswith("text") else b"x" * 64
    source = Path(atomic.__file__)
    # Lines after the yield are the cleanup path, where an interrupt is the one
    # case no Python program survives -- the boundary is computed, so it cannot
    # drift away from where the yield actually is.
    executable = _statement_lines(writer) + _statement_lines(
        atomic._staging_file, through=_yield_line(atomic._staging_file)
    )

    opened = []
    real_fdopen = os.fdopen

    def recording_fdopen(*args, **kwargs):
        # Keeping the stream is the point. The earlier probe held no reference to
        # it, so CPython's refcounting closed the descriptor the moment the
        # generator frame died and the lowest-free-descriptor number could not
        # tell whether the cleanup had run at all: deleting the branch that
        # closes the stream left this test green. `closed` asks the object
        # instead of the process, and holding it also keeps the descriptor open
        # for the number to notice.
        stream = real_fdopen(*args, **kwargs)
        opened.append(stream)
        return stream

    monkeypatch.setattr(os, "fdopen", recording_fdopen)

    leaks = []
    for line_number in executable:
        directory = tmp_path / ("line%d" % line_number)
        directory.mkdir()
        before = _next_free_descriptor()
        del opened[:]
        fired = []

        def tracer(frame, event, _arg, wanted=line_number, seen=fired):
            if (
                event == "line"
                and frame.f_code.co_filename == str(source)
                and frame.f_lineno == wanted
                and not seen
            ):
                seen.append(True)
                raise KeyboardInterrupt
            return tracer

        # Restore whatever was tracing before rather than clearing the slot:
        # ``sys.settrace(None)`` removes coverage's own tracer too, and
        # everything that runs after this test in the same process then goes
        # unmeasured. The symptom is a coverage report that shrinks when this
        # file happens to run first.
        previous_tracer = sys.gettrace()
        sys.settrace(tracer)
        try:
            writer(directory / "diagram.out", payload)
        except BaseException:  # noqa: BLE001 - any outcome is fine, the state is what matters
            pass
        finally:
            sys.settrace(previous_tracer)
        left = [item.name for item in directory.iterdir() if item.name.startswith(".")]
        unclosed = [stream for stream in opened if not stream.closed]
        if fired and (_next_free_descriptor() != before or left or unclosed):
            leaks.append((line_number, left, len(unclosed)))
        for stream in opened:
            try:
                stream.close()
            except OSError:
                # EBADF, where the code under test closed the descriptor from
                # under the object it had wrapped -- which `unclosed` above has
                # already counted. Letting it out of the tidy-up would replace the
                # report of which lines leaked with one bare `Bad file
                # descriptor`, which is the opposite of what this probe is for.
                pass
    assert leaks == [], "interrupting these lines leaked: %r" % (leaks,)


@pytest.mark.parametrize("writer_name", ["atomic_write_text", "atomic_write_bytes"])
def test_a_directory_where_a_file_was_asked_for_is_named_by_its_path(
    writer_name, tmp_path
):
    directory = tmp_path / "report.txt"
    directory.mkdir()
    payload = "x" if writer_name == "atomic_write_text" else b"x"

    with pytest.raises(IsADirectoryError) as caught:
        getattr(atomic, writer_name)(directory, payload)

    assert str(caught.value) == "cannot write %s: it is a directory" % directory
    assert sorted(item.name for item in tmp_path.iterdir()) == ["report.txt"]


def test_text_is_written_with_unix_newlines_whatever_the_platform(tmp_path):
    target = tmp_path / "report.txt"

    atomic.atomic_write_text(target, "a\nb\n")

    assert target.read_bytes() == b"a\nb\n"


def _names(directory):
    return sorted(item.name for item in directory.iterdir())


@pytest.mark.parametrize(
    "writer, payload",
    [(atomic.atomic_write_text, "text"), (atomic.atomic_write_bytes, b"bytes")],
)
def test_a_staging_name_that_is_already_taken_is_retried(
    tmp_path, monkeypatch, writer, payload
):
    # `O_EXCL` makes a collision harmless only if the writer then tries another
    # name. The taken names belong to somebody else and must be left alone.
    real_open = os.open
    attempts = []

    def collide_twice(path, *args, **kwargs):
        attempts.append(path)
        if len(attempts) <= 2:
            raise FileExistsError(errno.EEXIST, "File exists", path)
        return real_open(path, *args, **kwargs)

    target = tmp_path / "out.dat"
    with monkeypatch.context() as patch:
        patch.setattr(os, "open", collide_twice)
        writer(target, payload)

    assert len(attempts) == 3
    assert len(set(attempts)) == 3, "every attempt must use a fresh name"
    assert _names(tmp_path) == ["out.dat"]


def test_no_free_staging_name_is_reported_as_the_target_not_an_errno(
    tmp_path, monkeypatch
):
    # Nothing here comes from the operating system, so there is no errno to show;
    # printing the three-part form would read `[Errno None] None: '<path>'` over
    # the sentence that names the target.
    target = tmp_path / "out.txt"
    target.write_text("old", encoding="utf-8")
    attempts = []

    def always_taken(path, *_args, **_kwargs):
        attempts.append(path)
        raise FileExistsError(errno.EEXIST, "File exists", path)

    with monkeypatch.context() as patch:
        patch.setattr(os, "open", always_taken)
        with pytest.raises(OSError) as caught:
            atomic.atomic_write_text(target, "new")

    assert caught.value.errno is None
    assert str(caught.value).startswith("could not create a staging file beside")
    assert str(target) in str(caught.value)
    assert "[Errno" not in str(caught.value)
    assert len(attempts) == atomic._TEMPORARY_NAME_ATTEMPTS
    assert target.read_text(encoding="utf-8") == "old"
    assert _names(tmp_path) == ["out.txt"]


def test_a_full_disk_on_creating_the_staging_file_names_the_target(
    tmp_path, monkeypatch
):
    # ENOSPC, EROFS or EACCES at creation: the operation names a hidden file the
    # caller never asked about, so the error is re-pointed at the target.
    target = tmp_path / "out.txt"
    target.write_text("old", encoding="utf-8")

    def disk_full(path, *_args, **_kwargs):
        raise OSError(errno.ENOSPC, "No space left on device", path)

    with monkeypatch.context() as patch:
        patch.setattr(os, "open", disk_full)
        with pytest.raises(OSError) as caught:
            atomic.atomic_write_text(target, "new")

    assert caught.value.errno == errno.ENOSPC
    assert caught.value.filename == str(target)
    assert target.read_text(encoding="utf-8") == "old"
    assert _names(tmp_path) == ["out.txt"]


def test_a_failed_replace_names_only_the_target_and_cleans_up(tmp_path, monkeypatch):
    # `os.replace` names both of its paths and the first is the staging file. The
    # message must read as a failure to write the target, in its one-path form.
    target = tmp_path / "out.txt"

    def refuse(source, destination):
        raise OSError(
            errno.EXDEV, "Invalid cross-device link", source, None, destination
        )

    with monkeypatch.context() as patch:
        patch.setattr(os, "replace", refuse)
        with pytest.raises(OSError) as caught:
            atomic.atomic_write_text(target, "new")

    assert caught.value.errno == errno.EXDEV
    assert caught.value.filename == str(target)
    assert caught.value.filename2 is None
    assert "->" not in str(caught.value)
    assert _names(tmp_path) == [], "neither a target nor a staging file"


def test_a_descriptor_the_wrapper_already_closed_is_not_closed_twice(
    tmp_path, monkeypatch, caplog
):
    # `os.fdopen` can fail after closing the descriptor it was handed. Closing it
    # again would hit EBADF -- or, worse, a descriptor number already reused --
    # so the failure is recorded and the original error is what the caller sees.
    real_fdopen = os.fdopen

    def close_then_fail(handle, *_args, **_kwargs):
        os.close(handle)
        raise OSError(errno.EMFILE, "Too many open files")

    target = tmp_path / "out.txt"
    with monkeypatch.context() as patch:
        patch.setattr(os, "fdopen", close_then_fail)
        with caplog.at_level(logging.WARNING):
            with pytest.raises(OSError) as caught:
                atomic.atomic_write_text(target, "new")

    assert real_fdopen is os.fdopen
    assert caught.value.errno == errno.EMFILE
    assert caught.value.filename == str(target)
    assert "could not close the staging descriptor" in caplog.text
    assert _names(tmp_path) == []


def test_a_failed_close_after_a_failed_write_is_recorded_not_raised(
    tmp_path, monkeypatch, caplog
):
    # The disk fills while writing; closing then tries to flush what is left and
    # fails too. The caller needs the write failure, so the close failure is only
    # recorded.
    real_fdopen = os.fdopen

    class FullDisk:
        def __init__(self, stream):
            self._stream = stream

        def write(self, _content):
            raise OSError(errno.ENOSPC, "No space left on device")

        def close(self):
            self._stream.close()
            raise OSError(errno.EIO, "Input/output error")

    def wrap(*args, **kwargs):
        return FullDisk(real_fdopen(*args, **kwargs))

    target = tmp_path / "out.txt"
    with monkeypatch.context() as patch:
        patch.setattr(os, "fdopen", wrap)
        with caplog.at_level(logging.WARNING):
            with pytest.raises(OSError) as caught:
                atomic.atomic_write_text(target, "new")

    assert caught.value.errno == errno.ENOSPC
    assert caught.value.filename == str(target)
    assert "could not close the staging file" in caplog.text
    assert _names(tmp_path) == []


def test_a_missing_parent_directory_is_named_before_any_file_is_created(tmp_path):
    target = tmp_path / "missing" / "out.txt"
    with pytest.raises(FileNotFoundError, match="the directory .* does not exist"):
        atomic.atomic_write_text(target, "x")
    assert _names(tmp_path) == []


def test_a_parent_that_is_a_file_is_named_before_any_file_is_created(tmp_path):
    parent = tmp_path / "not-a-directory"
    parent.write_text("occupied", encoding="utf-8")
    with pytest.raises(NotADirectoryError, match="is not a directory"):
        atomic.atomic_write_text(parent / "out.txt", "x")
    assert _names(tmp_path) == ["not-a-directory"]
