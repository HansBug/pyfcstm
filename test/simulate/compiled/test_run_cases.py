"""Independent concrete cases and prefix-aware replay."""

import pytest

from pyfcstm.model import load_state_machine_from_text
from pyfcstm.simulate import (
    BatchInputError, CompiledSimulationFactory, PackedCases, SimulationCase, SimulationStep,
)

pytestmark = [pytest.mark.unittest, pytest.mark.native_toolchain]


@pytest.fixture
def factory(controller, tmp_path):
    with CompiledSimulationFactory(controller, cache_dir=tmp_path) as target:
        yield target


@pytest.fixture
def dividing(tmp_path):
    model = load_state_machine_from_text("""
        input int divisor;
        output float value = 0.0;
        state Root {
            [*] -> A;
            state A { during { value = 12.0 / divisor; } }
        }
    """)
    with CompiledSimulationFactory(model, cache_dir=tmp_path) as factory:
        yield factory


def test_independent_cases_preserve_empty_rows(factory, off):
    start = (SimulationStep(off), SimulationStep(off, "Controller.Start"))
    on = {"fault": 0, "requested": 1}
    fault = {"fault": 1, "requested": 1}
    case = SimulationCase([on, fault], prefix=start)
    cases = [case, SimulationCase([], prefix=start), SimulationCase([on], prefix=start)]
    packed = factory.pack_cases(cases)
    assert isinstance(packed, PackedCases) and len(packed) == 3
    on["fault"] = 1
    with pytest.raises(TypeError):
        case.steps[0].inputs["requested"] = 0
    batch = factory.run_cases(packed, observe=("motor",), record="steps", transitions=True)
    assert [r.committed for r in batch] == [2, 0, 1]
    assert batch.first_error is None and len(batch) == 3
    assert list(batch[0].columns["motor"]) == [1, 0]
    assert list(batch[-1].columns["motor"]) == [1]
    assert list(batch[0].delta_flags) == [False, False]
    assert batch[1].prefix_committed == 2 and batch[1].last["motor"] == 0
    assert batch[2].status == "completed"
    assert batch[0].prefix_transitions[1][0].event == "Controller.Start"
    assert len(batch[0].transitions) == 2
    with pytest.raises(TypeError):
        batch[0].columns["motor"][0] = 0
    with pytest.raises(TypeError):
        batch[0].last["motor"] = -2
    assert factory.run_cases([packed.case(-1)], observe=("motor",))[0].last == batch[-1].last
    assert len(batch[1:]) == 2
    with pytest.raises(IndexError):
        _ = batch[3]


def test_prefix_end_and_failure_have_distinct_positions(tmp_path, load_case):
    end = SimulationStep({}, "Root.A.End")
    cases = [
        SimulationCase([{}], prefix=[{}, end, {}]),
        [{}, end, {}],
        [],
    ]
    with CompiledSimulationFactory(load_case("ended_runtime_ignores_event_inputs"),
                                   cache_dir=tmp_path) as factory:
        result = factory.run_cases(cases, observe=["x"], record="steps", transitions=True)
    assert [(r.status, r.prefix_committed, r.committed) for r in result] == [
        ("ended", 2, 0), ("ended", 0, 2), ("completed", 0, 0)
    ]
    assert not result[0].columns["x"] and result[0].last["x"] == 0
    assert result[0].prefix_transitions[1][0].event == "Root.A.End"
    assert len(result[1].columns["x"]) == 2 and len(result[1].transitions) == 2
    assert not result[2].transitions and not result[2].prefix_transitions


def test_continue_reinitializes_after_error(dividing):
    ok, bad = {"divisor": 3}, {"divisor": 0}
    batch = dividing.run_cases(
        [SimulationCase([ok], prefix=[ok, bad]), [ok, bad, ok], [{"divisor": 2}]],
        observe=("value",), record="steps", transitions=True,
    )
    assert [r.status for r in batch] == ["error", "error", "completed"]
    assert batch.first_error == batch[0].error
    assert (batch.first_error.case_index, batch.first_error.phase, batch.first_error.step_index) == (
        0, "prefix", 1
    )
    assert batch.first_error.kind == "division_by_zero"
    assert batch[0].last["value"] == 4.0 and not batch[0].columns["value"]
    assert batch[1].committed == 1 and batch[1].error.phase == "steps"
    assert batch[1].error.step_index == 1 and list(batch[1].columns["value"]) == [4.0]
    assert list(batch[2].columns["value"]) == [6.0]


def test_stop_marks_remaining_cases_not_run(dividing):
    inputs = [[{"divisor": 0}], [{"divisor": 3}]]
    batch = dividing.run_cases(inputs, on_error="stop", observe=("value",))
    assert batch[0].last == {"value": 0.0} and batch[0].error.step_index == 0
    assert batch[1].status == "not_run"
    assert batch[1].last is None and batch[1].error is None
    assert batch[1].committed == batch[1].prefix_committed == 0


def test_invalid_initializer_is_a_case_result(tmp_path):
    model = load_state_machine_from_text("""
        output float x = 1.0 / 0.0;
        state Root { [*] -> A; state A; }
    """)
    with CompiledSimulationFactory(model, cache_dir=tmp_path) as factory:
        batch = factory.run_cases([[], SimulationCase([{}], initial_vars={"x": 0})], observe=["x"])
    assert batch[0].last is None and batch.first_error.phase == "init"
    assert batch.first_error.step_index is None
    assert batch[1].last["x"] == 0.0 and batch[1].committed == 1


def test_hot_start_and_repeated_execution(tmp_path, load_case):
    model = load_case("input_calculation")
    case = SimulationCase([{"pressure": 2.5}], initial_state="Root.Running",
                          initial_vars={"samples": 44, "reading": 0.0}, parameters={"gain": 3})
    with CompiledSimulationFactory(model, cache_dir=tmp_path) as factory:
        packed = factory.pack_cases([case, case])
        for _ in range(2):
            batch = factory.run_cases(packed, observe=("samples", "reading"))
            assert [r.last for r in batch] == [{"samples": 45, "reading": 7.5}] * 2
            assert batch[1].columns == {} and batch[1].delta_flags == ()


def test_empty_batch_and_invalid_modes(factory):
    batch = factory.run_cases([])
    assert len(batch) == 0 and batch.first_error is None
    for kw in ({"observe": ("missing",)}, {"observe": ["motor", "motor"]},
               {"record": "all"}, {"transitions": 2}, {"on_error": "ignore"}):
        with pytest.raises(ValueError):
            factory.run_cases([], **kw)


def test_structural_failure_is_located_before_any_case_runs(factory, off):
    with pytest.raises(BatchInputError) as err:
        factory.pack_cases([[off], SimulationCase([off], prefix=[off, {"fault": 1}])])
    failure = err.value
    assert (failure.case_index, failure.phase, failure.step_index) == (1, "prefix", 1)
    for value in (True, 2**80, float("inf"), None):
        with pytest.raises(BatchInputError) as err:
            factory.pack_cases([[dict(off, fault=value)]])
        assert err.value.phase == "steps" and err.value.step_index == 0
    with pytest.raises(BatchInputError, match="canonical"):
        factory.pack_cases([[SimulationStep(off, "Start")]])
    with pytest.raises(BatchInputError) as err:
        factory.pack_cases([SimulationCase([], initial_vars={"bad": 42})])
    assert err.value.phase == "init" and err.value.step_index is None


def test_reuse_frozen_rows_within_one_packet_only(factory, off, monkeypatch):
    from pyfcstm.simulate.compiled import _packing

    step = SimulationStep(off)
    start = SimulationStep(off, "Controller.Start")
    calls = []
    number = _packing._number

    def checked(value, kind):
        calls.append(kind)
        return number(value, kind)

    monkeypatch.setattr(_packing, "_number", checked)
    case = SimulationCase([step] * 128, prefix=[step, start])
    packed = factory.pack_cases([case] * 16)
    assert calls == ["int"] * 4
    assert [out.committed for out in factory.run_cases(packed)] == [128] * 16
    factory.pack_steps([step] * 20)
    assert calls == ["int"] * 6


def test_row_reuse_does_not_alias_a_changing_mapping_or_equal_values(dividing):
    def source():
        row = {"divisor": 2}
        yield row
        row["divisor"] = 3
        yield row

    with dividing.create(history_size=0, input_source={"divisor": 1}) as rt:
        result = rt.run_many(source(), observe=["value"], record="steps")
        assert list(result.columns["value"]) == [6, 4]
    rows = [SimulationStep({"divisor": v}) for v in range(1, 600)]
    rows.append(SimulationStep({"divisor": True}))
    with pytest.raises(BatchInputError) as failure:
        dividing.pack_steps(rows)
    assert failure.value.step_index == 599


def test_default_start_is_prepared_once_without_sharing_case_state(dividing, monkeypatch):
    from pyfcstm.simulate.compiled import _packing

    calls = []
    prepare = _packing.start_options

    def tracked(model, layout, position, variables, parameters):
        calls.append((position, variables, parameters))
        return prepare(model, layout, position, variables, parameters)

    monkeypatch.setattr(_packing, "start_options", tracked)
    step = SimulationStep({"divisor": 3})
    custom = SimulationCase([], initial_vars={"value": 7.5})
    hot = SimulationCase([], initial_state="Root.A", initial_vars={"value": 19.5})
    rows = [[step, step], [], custom, [], hot, []]
    for _ in range(2):
        outcomes = dividing.run_cases(rows, observe=["value"])
        assert [r.last["value"] for r in outcomes] == [4, 0, 7.5, 0, 19.5, 0]
    # Only the two explicit snapshots require per-case validation.
    assert calls == [(None, {"value": 7.5}, None), ("Root.A", {"value": 19.5}, None)] * 2
    with pytest.raises(BatchInputError) as failure:
        dividing.pack_cases([[], SimulationCase([], parameters={"unknown": 0})])
    assert failure.value.case_index == 1


def test_independent_initialization_errors_do_not_share_a_kind(tmp_path):
    model = load_state_machine_from_text("""
        output float x = 1.0 / 0.0;
        state Root {
            region First { [*] -> A; state A; A -> [*]; }
            region Second { [*] -> B; state B; B -> [*]; }
        }
    """)
    invalid = SimulationCase([], initial_state="Root{First: [done], Second: [done]}", initial_vars={"x": 0})
    with CompiledSimulationFactory(model, cache_dir=tmp_path) as factory:
        alone = factory.run_cases([invalid])[0]
        mixed = factory.run_cases([[], invalid])
    assert alone.error.phase == "init" and alone.error.kind == "initialization"
    assert mixed[0].error.kind == "division_by_zero"
    assert mixed[1].error.kind == alone.error.kind
    assert mixed[1].error.message == alone.error.message


def test_private_adapter_names_are_legal_model_fields(tmp_path):
    names = (
        "FC_OVERFLOW", "FC_NOMEM", "FC_MODEL_ABI", "FC_OBSERVE",
        "FC_MODEL_KEY", "FC_LAYOUT", "FC_BUILD_MODEL", "FC_MODEL_PUBLIC", "PYFCSTM_MODEL_API_H",
    )
    values = {name: i for i, name in enumerate(names)}
    declarations = [f"output int {name} = {value};" for name, value in values.items()]
    model = load_state_machine_from_text("\n".join(declarations + ["state Root { [*] -> A; state A; }"]))
    with CompiledSimulationFactory(model, cache_dir=tmp_path) as factory:
        with factory.create() as rt:
            rt.cycle()
            assert rt.outputs == values
        assert factory.run_cases([[{}]], observe=names)[0].last == values


def test_one_pass_mutable_case_rows_keep_a_replayable_snapshot(dividing):
    def rows():
        row = {"divisor": 3}
        yield row
        row["divisor"] = 4
        yield row
        row.clear()

    packet = dividing.pack_cases(rows() for _ in range(2))
    for index in range(2):
        assert [step.inputs["divisor"] for step in packet.case(index).steps] == [3, 4]
        assert list(dividing.run_cases(packet, observe=["value"], record="steps")[index].columns["value"]) == [4, 3]
    with pytest.raises(BatchInputError) as caught:
        dividing.pack_cases([rows(), iter([{"divisor": 3}, None])])
    error = caught.value
    assert (error.case_index, error.phase, error.step_index) == (1, "steps", 1)
