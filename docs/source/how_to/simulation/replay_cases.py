"""Compare a live feedback loop with independent concrete simulation cases."""

import json

from pyfcstm.model import load_state_machine_from_text
from pyfcstm.simulate import (
    CompiledSimulationFactory,
    SimulationCase,
    SimulationRuntime,
    SimulationRuntimeBase,
    SimulationStep,
)

model = load_state_machine_from_text("""
    input int divisor;
    param float gain = 12.0;
    output float reading = 0.0;
    state Meter {
        [*] -> Running;
        state Running { during { reading = gain / divisor; } }
    }
""")
source = {"divisor": 3}


def read_once(runtime: SimulationRuntimeBase):
    runtime.cycle()
    return runtime.outputs["reading"]


def feedback(factory):
    reference = SimulationRuntime(model, input_source=source, history_size=0)
    with factory.create(input_source=source, history_size=0) as runtime:
        expected = read_once(reference)
        last = read_once(runtime)
        assert expected == last == 4.0
        step = runtime.bind_step("reading")
        for _ in range(1000):
            divisor = 2 if last <= 4 else 3
            last = step((divisor,))
        assert last == 4.0 and runtime.cycle_count == 1001

        rows = factory.pack_steps([{"divisor": 4}, {"divisor": 6}])
        run = runtime.run_many(rows, observe=("reading",), record="steps")
        assert list(run.columns["reading"]) == [3.0, 2.0]
        assert runtime.cycle_count == 1003


def replay(factory):
    prefix = [SimulationStep(source)]
    cases = [
        SimulationCase([{"divisor": 2}, {"divisor": 0}], prefix=prefix),
        SimulationCase([{"divisor": 5}], parameters={"gain": 20.0}),
    ]
    packed = factory.pack_cases(cases)
    batch = factory.run_cases(packed, observe=("reading",))
    failure = batch.first_error
    assert (failure.case_index, failure.phase, failure.step_index) == (0, "steps", 1)
    assert failure.kind == "division_by_zero"
    assert batch[0].prefix_committed == batch[0].committed == 1
    assert batch[0].last["reading"] == 6.0
    assert batch[1].last["reading"] == 4.0

    saved = json.dumps(packed.case(failure.case_index).to_dict())
    case = SimulationCase.from_dict(json.loads(saved))
    trace = factory.run_cases(
        [case], observe=("reading",), record="steps", transitions=True,
    )[0]
    assert trace.error == failure
    assert list(trace.columns["reading"]) == [6.0]
    print(failure.kind, failure.phase, failure.step_index)


if __name__ == "__main__":
    with CompiledSimulationFactory(model) as factory:
        feedback(factory)
        replay(factory)
