"""Models are loaded from the same corpus as the native template suite."""

from pathlib import Path

import pytest

from pyfcstm.model import load_state_machine_from_file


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
