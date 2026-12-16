"""Validate the private driver boundary used by every public execution path."""

import os
import signal

import pytest

from pyfcstm.model import load_state_machine_from_text
from pyfcstm.simulate import CompiledSimulationFactory

pytestmark = [pytest.mark.native_toolchain, pytest.mark.unittest]

_MODEL = """
    input int denominator;
    input float numerator;
    param int gain = 2;
    output float reading = 0.0;
    control int n = 0;
    state Meter {
        [*] -> A;
        state A {
            during { reading = gain * numerator / denominator; n = n + 1; }
        }
        A -> A :: Pulse;
    }
"""
_START = (None, (None, None), (None,))
_ROW = ((2, 3.0), ())
_CONTINUOUS = ((None, 0, (_ROW,)),)


@pytest.fixture(scope="module")
def driver_factory(tmp_path_factory):
    with CompiledSimulationFactory(load_state_machine_from_text(_MODEL),
                                   cache_dir=tmp_path_factory.mktemp("driver")) as factory:
        yield factory


@pytest.fixture
def library(driver_factory):
    return driver_factory._get().library


def test_loader_rejects_missing_symbols_and_wrong_identity(driver_factory, tmp_path):
    import pyfcstm_native._driver as driver
    layout = driver_factory._get().layout
    path = str(driver_factory.build_info.library.path)
    with pytest.raises(TypeError):
        driver.open_model(path)
    with pytest.raises(OSError):
        driver.open_model(str(tmp_path / "missing"), layout.key, layout.digest)
    with pytest.raises(ImportError, match="Missing"):
        driver.open_model(driver.__file__, layout.key, layout.digest)
    with pytest.raises(ImportError, match="Incompatible"):
        driver.open_model(path, layout.key, "incorrect")
    if os.name != "nt":
        with pytest.raises(UnicodeEncodeError):
            driver.open_model("\ud800", layout.key, layout.digest)


def test_driver_rejects_invalid_column_shapes(library):
    for row in (None, (1,), (1.5, 2.0), (1, True), (1, float("nan")), (2 ** 80, 1.0), (1, 10 ** 500)):
        with pytest.raises((TypeError, ValueError, OverflowError)):
            library.create(_START).begin(row, ())
    session = library.create(_START)
    session.enable_fast(True)
    step = session.bind(0, (0, 1), ())
    step((-1, -1.0))
    session.begin((-1, -1), ())
    session.finish(True)
    assert session.count == 2
    with pytest.raises(TypeError):
        session.begin(None)
    for event_id in (-1, 1, "Pulse"):
        with pytest.raises(ValueError):
            session.begin(_ROW[0], (event_id,))
    assert session.count == 2
    for bad in ((None,), (None, (), (None,)), (None, (None, None), ("bad",))):
        with pytest.raises((TypeError, ValueError)):
            library.create(bad)


def test_driver_rejects_invalid_bindings_and_nonidle_calls(library):
    session = library.create(_START)
    with pytest.raises(TypeError):
        session.bind(1)
    for selection in ((-1, (0, 1), ()), (2, (0, 1), ()), (0, (0,), ()),
                      (0, (2, 0), ()), (0, (0, 1), (1,))):
        with pytest.raises(ValueError):
            session.bind(*selection)
    session.enable_fast(True)
    step = session.bind(0, (0, 1), ())
    session.begin(*_ROW)
    with pytest.raises(RuntimeError):
        step(_ROW[0])
    with pytest.raises(RuntimeError):
        session.close()
    session.finish(False)
    assert session.count == 0
    session.close()
    session.close()
    for operation in (
            lambda: session.bind(0, (0, 1), ()), lambda: session.enable_fast(True),
            lambda: session.begin(*_ROW), session.snapshot, lambda: session.count,
            lambda: session.run_many(library.pack(_CONTINUOUS, False), (), False, False, False),
    ):
        with pytest.raises(RuntimeError, match="closed"):
            operation()


def test_driver_checks_packet_dimensions_and_ownership(library, tmp_path, load_case):
    with pytest.raises(TypeError):
        library.pack(())
    for records, independent in (
            ((), False), (((),), True), (((None, -1, ()),), False),
            (((None, 1, ()),), False), (((None, 1, (_ROW,)),), False),
            (((_START, 0, ()),), False), (((None, 0, ()),), True),
            ((((), 0, ()),), True), (((None, 0, (None,)),), False),
            (((None, 0, ((),)),), False), (((None, 0, (((), None),)),), False),
            (((None, 0, (((), ()),)),), False),
            (((None, 0, ((_ROW[0], (1,)),)),), False),
    ):
        with pytest.raises((TypeError, ValueError)):
            library.pack(records, independent)
    packed = library.pack(((_START, 0, (_ROW,)),), True)
    session = library.create(_START)
    with pytest.raises(TypeError):
        session.run_many(packed)
    with pytest.raises(ValueError, match="operation"):
        session.run_many(packed, (), False, False, False)
    with CompiledSimulationFactory(load_case("input_calculation"), cache_dir=tmp_path) as different:
        with pytest.raises(ValueError, match="model"):
            different._get().library.run_cases(packed, (), False, False, False)
    with pytest.raises(ValueError, match="observation"):
        library.run_cases(packed, (999,), True, True, True)
    result = library.run_cases(packed, (), False, False, True)
    for index in (-1, 1, 10 ** 100):
        with pytest.raises(IndexError):
            result.item(index)
    with pytest.raises(TypeError):
        result.item("invalid")


def test_signal_handoff_and_observation_growth(library):
    empty = library.pack(((_START, 0, ()),) * 8193, True)
    assert library.run_cases(empty, (), False, False, True).item(8192)[2] == 0
    pulse = (_ROW[0], (0,))
    cases = library.pack(((_START, 1, (_ROW,) + (pulse,) * 96),) * 100, True)
    trace = library.run_cases(cases, (0,), False, True, True)
    assert len(trace.item(99)[6]) == 97
    assert all(len(entries) == 1 for entries in trace.item(99)[6])
    observed = library.run_cases(cases, (0,), True, False, False)
    assert observed.item(99)[1:3] == (1, 96)
    assert len(observed.item(99)[5]) == 96


@pytest.mark.skipif(not hasattr(signal, "setitimer"), reason="requires POSIX interval timers")
def test_native_busy_while_other_code_runs(library):
    session = library.create(_START)
    session.enable_fast(True)
    bound = session.bind(0, (0, 1), ())
    packed = library.pack(((None, 0, (_ROW,) * 262144),), False)

    def signal_handler(*args):
        with pytest.raises(RuntimeError, match="running"):
            _ = session.count
        with pytest.raises(RuntimeError):
            bound(_ROW[0])
        raise KeyboardInterrupt

    previous = signal.getsignal(signal.SIGALRM)
    try:
        signal.signal(signal.SIGALRM, signal_handler)
        with pytest.raises(KeyboardInterrupt):
            signal.setitimer(signal.ITIMER_REAL, 0.002)
            session.run_many(packed, (), False, False, False)
    finally:
        signal.setitimer(signal.ITIMER_REAL, 0)
        signal.signal(signal.SIGALRM, previous)
    assert 0 < session.count < 262144
    session.close()
