"""Validate the private driver boundary used by every public execution path."""

import signal

import pytest

from pyfcstm.simulate import CompiledSimulationFactory
from test.testings.compiled_native.meter import METER_ROW, METER_START

pytestmark = [pytest.mark.native_toolchain, pytest.mark.unittest]


@pytest.fixture(scope="module")
def driver_factory(tmp_path_factory, interruptible_meter):
    with CompiledSimulationFactory(interruptible_meter, cache_dir=tmp_path_factory.mktemp("driver")) as factory:
        yield factory


@pytest.fixture
def library(driver_factory):
    return driver_factory._get().library


def test_driver_rejects_another_model_packet(library, tmp_path, load_case):
    packed = library.pack(((METER_START, 0, (METER_ROW,)),), True)
    with CompiledSimulationFactory(load_case("input_calculation"), cache_dir=tmp_path) as different:
        with pytest.raises(ValueError, match="model"):
            different._get().library.run_cases(packed, (), False, False, False)


@pytest.mark.skipif(not hasattr(signal, "setitimer"), reason="requires POSIX interval timers")
def test_native_busy_while_other_code_runs(library):
    session = library.create(METER_START)
    session.enable_fast(True)
    bound = session.bind(0, (0, 1), ())
    packed = library.pack(((None, 0, (METER_ROW,) * 262144),), False)

    def signal_handler(*args):
        with pytest.raises(RuntimeError, match="running"):
            _ = session.count
        with pytest.raises(RuntimeError):
            bound(METER_ROW[0])
        raise KeyboardInterrupt

    previous = signal.getsignal(signal.SIGALRM)
    try:
        signal.signal(signal.SIGALRM, signal_handler)
        with pytest.raises(KeyboardInterrupt):
            signal.setitimer(signal.ITIMER_REAL, 0.01)
            session.run_many(packed, (), False, False, False)
    finally:
        signal.setitimer(signal.ITIMER_REAL, 0)
        signal.signal(signal.SIGALRM, previous)
    assert 0 < session.count < 262144
    session.close()
