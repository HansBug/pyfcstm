"""Replay concrete inputs in a fresh process and recover after interruption."""

import json
import signal
import subprocess
import sys

import pytest

from pyfcstm.model import load_state_machine_from_text
from pyfcstm.simulate import (
    BatchInputError, CompiledSimulationFactory, SimulationCase, SimulationStep,
)

pytestmark = [pytest.mark.unittest, pytest.mark.native_toolchain]


def test_replay_in_fresh_process(tmp_path):
    text = """
        input int divisor;
        output float value = 0.0;
        state Root {
            [*] -> A;
            state A { during { value = 12.0 / divisor; } }
            A -> A :: Tick;
        }
    """
    model = load_state_machine_from_text(text)
    step = SimulationStep({"divisor": 3}, model.resolve_event("Root.A.Tick"))
    case = SimulationCase([step, {"divisor": 0}], prefix=[{"divisor": 2}],
                          initial_state=model.root_state.substates["A"], initial_vars={"value": 8})
    with CompiledSimulationFactory(model, cache_dir=tmp_path) as factory:
        packed = factory.pack_cases([case])
        result = factory.run_cases(packed, observe=["value"], record="steps")[0]
    data = json.dumps([text, packed.case(0).to_dict(), str(tmp_path)])
    run = subprocess.run(
        [sys.executable, "-c", """
import sys, json
from pyfcstm.model import load_state_machine_from_text
from pyfcstm.simulate import CompiledSimulationFactory, SimulationCase

text, concrete, root = json.load(sys.stdin)
with CompiledSimulationFactory(load_state_machine_from_text(text), cache_dir=root) as factory:
    batch = factory.run_cases([SimulationCase.from_dict(concrete)], observe=["value"], record="steps")
    print(json.dumps([batch.first_error, dict(batch[0].last), list(batch[0].columns["value"])]))
"""],
        input=data, check=True, stdout=subprocess.PIPE, text=True,
    )
    assert json.loads(run.stdout) == [list(result.error), dict(result.last), list(result.columns["value"])]


def test_no_unordered_events_or_invalid_batch_entries(controller, off, tmp_path):
    with pytest.raises(TypeError):
        SimulationStep(off, {"Controller.Start"})
    with CompiledSimulationFactory(controller, cache_dir=tmp_path) as factory:
        with pytest.raises(BatchInputError):
            factory.pack_cases([None])
        normal = SimulationCase([off], initial_state=("Controller", "Idle"),
                                initial_vars={"permit": 0, "motor": 0, "__forced_0": 0},
                                parameters={})
        data = normal.to_dict()
        assert SimulationCase.from_dict(data).to_dict() == data
        with factory.create(input_source=off) as cold:
            case = SimulationCase([], initial_state=cold.configuration, initial_vars=cold.vars)
            assert case.to_dict()["initial_state"] == "Controller"
        assert SimulationCase([off]).to_dict()["initial_state"] is None


@pytest.mark.skipif(not hasattr(signal, "setitimer"), reason="requires POSIX interval timers")
def test_interrupt_keeps_committed_prefix_and_releases_workspace(tmp_path, interruptible_meter):
    inputs = {"denominator": 2, "numerator": 3.0}
    with CompiledSimulationFactory(interruptible_meter, cache_dir=tmp_path) as factory:
        rows = [SimulationStep(inputs)] * 131072
        packed = factory.pack_steps(rows)
        cases = factory.pack_cases([rows])
        with factory.create(input_source=inputs, history_size=0) as rt:
            def interrupt(*args):
                raise KeyboardInterrupt

            old = signal.getsignal(signal.SIGALRM)
            try:
                signal.signal(signal.SIGALRM, interrupt)
                with pytest.raises(KeyboardInterrupt):
                    signal.setitimer(signal.ITIMER_REAL, 0.01)
                    rt.run_many(packed)
                assert 0 < rt.cycle_count < len(rows)
                previous = rt.cycle_count
                assert rt.vars["samples"] == previous
                with pytest.raises(KeyboardInterrupt):
                    signal.setitimer(signal.ITIMER_REAL, 0.01)
                    factory.run_cases(cases)
                assert rt.cycle_count == previous
            finally:
                signal.setitimer(signal.ITIMER_REAL, 0)
                signal.signal(signal.SIGALRM, old)
            rt.cycle()
            assert rt.cycle_count == previous + 1
            assert factory.run_cases(cases)[0].committed == len(rows)
