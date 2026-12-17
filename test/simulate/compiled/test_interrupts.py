"""Real process containment and injection at resource acquisition boundaries."""

import signal
import sys
import time
from pathlib import Path

import pytest

from pyfcstm.simulate import CompiledSimulationBuildError, CompiledSimulationFactory
from pyfcstm.simulate.compiled import _toolchain
from test.testings.interrupt_injection import inject_per_line

pytestmark = [pytest.mark.unittest, pytest.mark.native_toolchain]


def test_timeout_terminates_compiler_children(tmp_path):
    marker = tmp_path / "unexpected"
    started = tmp_path / "started"
    child = "import pathlib,sys,time; time.sleep(2); pathlib.Path(sys.argv[1]).touch()"
    script = (
        "import pathlib,subprocess,sys,time\n"
        "subprocess.Popen([sys.executable, '-c', sys.argv[1], sys.argv[2]])\n"
        "pathlib.Path(sys.argv[3]).touch()\n"
        "time.sleep(10)\n"
    )
    with pytest.raises(CompiledSimulationBuildError, match="timed out"):
        _toolchain._execute(
            "build", [sys.executable, "-c", script, child, marker, started],
            _toolchain.resolve("auto"), "tool", timeout=1.5,
        )
    assert started.exists()
    time.sleep(1.2)
    assert not marker.exists()


@pytest.mark.skipif(not Path("/proc/self/fd").is_dir(), reason="tracks all descriptors via procfs")
def test_interrupt_injection_releases_files_and_locks(tmp_path):
    from pyfcstm.simulate.compiled import _cache, _locks

    def locked():
        with _locks.exclusive(tmp_path):
            return 12

    assert locked() == 12
    report = inject_per_line(_locks.exclusive.__wrapped__, locked)
    assert not report.body_windows, report.describe()
    assert locked() == 12
    index = tmp_path / "index.json"
    report = inject_per_line(
        _cache._publish, lambda: _cache._publish(index, {"complete": True}),
        residues=lambda: set(tmp_path.glob("*.part")),
    )
    assert not report.body_windows, report.describe()

    request = _toolchain.resolve("auto")
    report = inject_per_line(
        _toolchain._execute, lambda: _toolchain._execute(
            "configure", [sys.executable, "-c", "print(123)"], request, "python"
        ),
    )
    assert not report.body_windows, report.describe()


@pytest.mark.skipif(not hasattr(signal, "setitimer"), reason="requires POSIX interval timers")
def test_interrupted_build_allows_clean_retry(controller, tmp_path, monkeypatch):
    original = _toolchain._execute
    factory = CompiledSimulationFactory(controller, cache_dir=tmp_path)

    def interrupt(*_):
        raise KeyboardInterrupt

    def slow(stage, command, request, compiler):
        if stage == "build":
            signal.setitimer(signal.ITIMER_REAL, 0.2)
            return original(stage, [sys.executable, "-c", "import time; time.sleep(10)"], request, compiler)
        return original(stage, command, request, compiler)

    old = signal.getsignal(signal.SIGALRM)
    try:
        signal.signal(signal.SIGALRM, interrupt)
        with monkeypatch.context() as patch:
            patch.setattr(_toolchain, "_execute", slow)
            with pytest.raises(KeyboardInterrupt):
                factory.prepare()
    finally:
        signal.setitimer(signal.ITIMER_REAL, 0)
        signal.signal(signal.SIGALRM, old)
    assert factory.build_info is None
    assert not list(tmp_path.rglob("*.part"))
    with factory:
        assert factory.build_info.cache == "miss"
        assert factory.create(input_source={"requested": 0, "fault": 0}).cycle_count == 0


def test_log_is_bounded_and_does_not_contain_private_env(tmp_path):
    from pyfcstm.simulate import CompilerSpec
    request = _toolchain.resolve(CompilerSpec(env={"FC_PRIVATE_TOKEN": "env-not-for-diagnostics"}))
    command = [sys.executable, "-c", "import sys;print('x'*30000);sys.exit(3)"]
    with pytest.raises(CompiledSimulationBuildError) as failure:
        _toolchain._execute("build", command, request, "tool")
    assert 8000 <= len(failure.value.log) <= 8192
    assert "env-not-for-diagnostics" not in str(failure.value)
    assert "env-not-for-diagnostics" not in repr(request)


def test_wait_failure_terminates_the_tool(monkeypatch):
    def broken(*args):
        raise OSError("communication failure")

    monkeypatch.setattr(_toolchain, "_wait", broken)
    with pytest.raises(CompiledSimulationBuildError, match="communication failure"):
        _toolchain._execute(
            "build", [sys.executable, "-c", "import time; time.sleep(5)"], _toolchain.resolve("auto"), "tool"
        )


@pytest.mark.skipif(sys.platform != "win32", reason="Windows byte range locking")
def test_windows_lock_failure_is_visible(monkeypatch, tmp_path):
    import errno
    import msvcrt
    from pyfcstm.simulate.compiled import _locks

    real = msvcrt.locking
    failures = iter((errno.EACCES, errno.EBADF))

    def busy_then_error(fd, mode, size):
        if mode == msvcrt.LK_NBLCK:
            raise OSError(next(failures), "lock unavailable")
        return real(fd, mode, size)

    monkeypatch.setattr(msvcrt, "locking", busy_then_error)
    with pytest.raises(OSError) as error:
        with _locks.exclusive(tmp_path):
            pytest.fail("An invalid lock must not grant write access")
    assert error.value.errno == errno.EBADF
