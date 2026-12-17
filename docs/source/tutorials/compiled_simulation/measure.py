"""Check a meter one tick at a time, then isolate a failing sequence."""

import json
from pathlib import Path

from pyfcstm.model import load_state_machine_from_file
from pyfcstm.simulate import (
    CompiledSimulationFactory, SimulationCase, SimulationRuntime,
    SimulationRuntimeBase, SimulationStep,
)

model = load_state_machine_from_file(str(Path(__file__).with_name("meter.fcstm")))
initial = {"seconds": 2}


def start(runtime: SimulationRuntimeBase):
    runtime.cycle()
    assert str(runtime.configuration) == "Meter.Idle"
    result = runtime.cycle("Meter.Start")
    assert result.consumed_events == ("Meter.Start",)
    return runtime.outputs["rate"]


def compare(factory):
    baseline = SimulationRuntime(model, input_source=initial)
    with factory.create(input_source=initial, history_size=0) as live:
        expected, observed = start(baseline), start(live)
        assert expected == observed == 6.0
        step = live.bind_step("rate")
        rate = step((3,))
        assert rate == 4.0
        rate = step((4 if rate > 3 else 2,))
        assert rate == 3.0
        rows = factory.pack_steps([{"seconds": 6}, {"seconds": 1}])
        run = live.run_many(rows, observe=("rate",), record="steps")
        assert live.cycle_count == 6
        print("live", live.cycle_count, list(run.columns["rate"]))


def isolate(factory):
    prefix = [initial, SimulationStep(initial, "Meter.Start")]
    packet = factory.pack_cases(
        SimulationCase(({"seconds": n} for n in sequence), prefix=prefix)
        for sequence in ((2, 4), (3, 0), (6, 1))
    )
    batch = factory.run_cases(packet, observe=("rate",))
    print("cases", [row.status for row in batch])
    error = batch.first_error
    assert (error.case_index, error.phase, error.step_index) == (1, "steps", 1)
    assert batch[1].prefix_committed == 2 and batch[1].committed == 1
    assert batch[1].last["rate"] == 4.0
    print(error.kind, error.case_index, error.phase, error.step_index)
    return json.dumps(packet.case(error.case_index).to_dict())


def replay(factory, saved):
    case = SimulationCase.from_dict(json.loads(saved))
    result = factory.run_cases(
        [case], observe=("rate",), record="steps", transitions=True,
    )[0]
    assert result.error.case_index == 0
    assert result.error.kind == "division_by_zero"
    assert result.error.phase == "steps" and result.error.step_index == 1
    assert len(result.prefix_transitions) == 2
    print("replay", list(result.columns["rate"]))


if __name__ == "__main__":
    with CompiledSimulationFactory(model) as factory:
        compare(factory)
        replay(factory, isolate(factory))
