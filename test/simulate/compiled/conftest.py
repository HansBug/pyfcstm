"""Models are loaded from the same corpus as the native template suite."""

from pathlib import Path

import pytest

from pyfcstm.model import load_state_machine_from_file
from test.testings.compiled_native.meter import load_meter


@pytest.fixture
def load_case():
    def load(name):
        cases = (
            Path(__file__).resolve().parents[2]
            / "fixtures"
            / "simulate_semantics"
            / "cases"
        )
        return load_state_machine_from_file(str(cases / (name + ".fcstm")))

    return load


@pytest.fixture
def controller(load_case):
    return load_case("region_controller_interlock_prototype_trace")


@pytest.fixture
def off():
    return {"fault": 0, "requested": 0}


@pytest.fixture(scope="module")
def interruptible_meter():
    """Keep a replay busy across coarse POSIX timer ticks with bounded packet memory."""
    # A simple assignment can finish the entire segment before macOS
    # delivers the alarm. Chain real, input-dependent calculations so the
    # optimizer cannot collapse the work within each tick.
    return load_meter(calculations=64)
