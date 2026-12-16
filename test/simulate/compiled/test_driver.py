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


def test_driver_rejects_another_model_packet(library, tmp_path, load_case):
    packed = library.pack(((_START, 0, (_ROW,)),), True)
    with CompiledSimulationFactory(load_case("input_calculation"), cache_dir=tmp_path) as different:
        with pytest.raises(ValueError, match="model"):
            different._get().library.run_cases(packed, (), False, False, False)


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
