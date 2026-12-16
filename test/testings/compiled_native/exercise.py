"""Exercise a test-only instrumented CPython driver, including cleanup paths."""

import ctypes
import sys
import tempfile
from pathlib import Path
from unittest.mock import patch

import pytest

from pyfcstm.model import load_state_machine_from_text
from pyfcstm.simulate import CompiledSimulationFactory
from pyfcstm_native import _driver
from test.simulate.compiled.test_driver import _CONTINUOUS, _MODEL, _ROW, _START

_hooks = ctypes.PyDLL(_driver.__file__)
_hooks.fail_after.argtypes = [ctypes.c_int]
_hooks.fail_after.restype = None
_hooks.set_limit.argtypes = [ctypes.c_ssize_t]
_hooks.set_limit.restype = None
_hooks.oversized_table.restype = None
_hooks.PyInit__driver.restype = ctypes.py_object


def sweep(name, operation):
    """Fail each allocation once, requiring propagation and a successful retry."""
    for i in range(1, 256):
        try:
            _hooks.fail_after(i)
            value = operation()
        except MemoryError:
            # MemoryError is the expected observable outcome of an injected allocation failure.
            continue
        finally:
            _hooks.fail_after(0)
        if i == 1:
            raise AssertionError(f"No allocation probed for {name}")
        print(f"{name}: {i - 1} failure positions and successful retry")
        return value
    raise AssertionError(f"Allocation sweep did not converge for {name}")


def exercise_factory(factory):
    layout = factory._get().layout
    filename = str(factory.build_info.library.path)
    library = sweep("load", lambda: _driver.open_model(filename, layout.key, layout.digest))
    session = sweep("create", lambda: library.create(_START))
    sweep("bind", lambda: session.bind(0, (0, 1), (0,)))
    sweep("begin", lambda: session.begin(*_ROW))
    assert session.snapshot()[0] == 1
    snapshot = sweep("snapshot", session.snapshot)
    assert snapshot[0] == 1 and len(snapshot[-1]) == 1
    session.finish(False)
    assert session.count == 0
    data = ((_START, 0, (_ROW,)),)
    packet = sweep("pack", lambda: library.pack(data, True))
    batch = sweep("run_cases", lambda: library.run_cases(packet, (0, 1), True, True, False))
    result = sweep("read_result", lambda: batch.item(0))
    assert result[2] == 1 and len(result[6]) == 1
    continuous = library.pack(_CONTINUOUS, False)
    sweep("run_many", lambda: session.run_many(continuous, (0,), True, True, False))
    assert session.count == 1
    session.close()


def exercise_size_guards(library):
    with pytest.raises(OverflowError):
        _hooks.oversized_table()
    try:
        _hooks.set_limit(1024)
        with pytest.raises(OverflowError, match="rows or events"):
            library.pack(((None, 0, (_ROW,) * 1025),), False)
        with pytest.raises(OverflowError, match="rows or events"):
            library.pack(((None, 0, ((_ROW[0], (0,) * 1025),)),), False)
        with pytest.raises(OverflowError, match="addressable"):
            library.pack(((None, 0, (_ROW,) * 128),), False)
    finally:
        _hooks.set_limit(0)


def exercise_abi(filename):
    stub = ctypes.CDLL(filename)
    mode = stub.set_mode
    mode.argtypes = [ctypes.c_int]
    mode.restype = None
    for invalid in (1, 2, 3):
        mode(invalid)
        with pytest.raises(ImportError, match="Incompatible"):
            _driver.open_model(filename, "stub", "field")
    mode(0)
    library = _driver.open_model(filename, "stub", "field")
    start = (None, (None,), ())
    row = ((), ())
    packet = library.pack(((start, 0, (row,)),), True)
    current = library.pack(((None, 0, (row,)),), False)

    def run():
        return library.run_cases(packet, (0,), False, False, False)

    mode(4)
    with pytest.raises(MemoryError):
        library.create(start)
    with pytest.raises(MemoryError):
        run()
    mode(5)
    failed = sweep("init diagnostic", run)
    assert failed.item(0)[7] == 0 and failed.first_error == 0
    mode(0)
    session = library.create(start)
    for invalid in (6, 7):
        mode(invalid)
        with pytest.raises(ValueError, match="format"):
            session.snapshot()
    mode(8)
    failed = sweep("step diagnostic", run)
    assert failed.item(0)[7] == 2 and failed.first_error == 0
    with pytest.raises(ValueError):
        session.begin(*row)
    with patch.dict(sys.modules, {"pyfcstm.simulate.compiled.errors": None}):
        with pytest.raises(ImportError):
            session.begin(*row)
    with patch("pyfcstm.simulate.compiled.errors._execution_error", side_effect=MemoryError):
        with pytest.raises(MemoryError):
            session.begin(*row)
    mode(9)
    with pytest.raises(OverflowError):
        session.begin(*row)
    mode(10)
    with pytest.raises(MemoryError):
        session.run_many(current, (), False, True, False)
    assert session.count == 0
    mode(11)
    try:
        _hooks.set_limit(960)
        record = session.run_many(current, (), False, True, False)
    finally:
        _hooks.set_limit(0)
    assert len(record.item(0)[6][0]) == 100
    assert session.count == 1
    session.close()


def main():
    if len(sys.argv) != 2:
        raise SystemExit("Pass the test model library path")
    with tempfile.TemporaryDirectory() as folder:
        with CompiledSimulationFactory(load_state_machine_from_text(_MODEL), cache_dir=folder) as factory:
            exercise_factory(factory)
            exercise_size_guards(factory._get().library)
    exercise_abi(str(Path(sys.argv[1]).resolve()))
    for i in range(1, 6):
        try:
            _hooks.fail_after(i)
            with pytest.raises(MemoryError):
                _hooks.PyInit__driver()
        finally:
            _hooks.fail_after(0)
    print("ABI responses, allocation limits and type initialization checked")


if __name__ == "__main__":
    main()
