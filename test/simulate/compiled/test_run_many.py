"""Replay on a live compiled simulation, without losing the current state."""

import pytest

from pyfcstm.simulate import (
    BatchInputError, CompiledSimulationFactory, PackedSteps, SimulationStep, UnsupportedSimulationFeature,
)

pytestmark = [pytest.mark.unittest, pytest.mark.native_toolchain]


def test_cycle_bound_and_many_share_state(controller, off, tmp_path):
    on = dict(off, requested=1)
    with CompiledSimulationFactory(controller, cache_dir=tmp_path) as factory:
        with factory.create(input_source=off, history_size=0) as rt:
            step = rt.bind_step("motor")
            rt.cycle()
            start = controller.resolve_event("Controller.Start")
            packed = factory.pack_steps([SimulationStep(off, [start, start]), on, dict(on, fault=1)])
            assert isinstance(packed, PackedSteps) and len(packed) == 3
            result = rt.run_many(packed, observe=("motor", "permit"), record="steps", transitions=True)
            assert result.status == "completed" and result.committed == 3
            assert list(result.columns["motor"]) == [0, 1, 0]
            assert result.transitions[0][0].event == "Controller.Start"
            assert result.last == {"permit": 0, "motor": 0}
            assert rt.cycle_count == 4 and rt.last_inputs == dict(on, fault=1)
            assert step((0, 1)) == 1
            assert rt.run_many([], observe=("motor",)).last["motor"] == 1
            rt.cycle(inputs=off)
            assert rt.cycle_count == 6
        assert list(result.columns["motor"]) == [0, 1, 0]


def test_preflight_does_not_advance(controller, off, load_case, tmp_path):
    with CompiledSimulationFactory(controller, cache_dir=tmp_path) as first:
        packed = first.pack_steps([off])
        cases = first.pack_cases([[off]])
        with first.create(input_source=off) as rt:
            with pytest.raises(UnsupportedSimulationFeature):
                rt.run_many(packed)
            rt.history_size = 0
            with pytest.raises(BatchInputError) as error:
                rt.run_many([off, {"oops": 0}])
            assert error.value.case_index is None and error.value.step_index == 1
            with pytest.raises(ValueError):
                rt.run_many(packed, observe=["unknown"])
            assert rt.cycle_count == 0
    swapped = load_case("region_controller_interlock_swapped_order_stops_one_cycle_later")
    with CompiledSimulationFactory(swapped, cache_dir=tmp_path) as second:
        with second.create(input_source=off, history_size=0) as rt:
            with pytest.raises(BatchInputError):
                rt.run_many(packed)
            with pytest.raises(BatchInputError):
                second.run_cases(cases)


def test_error_terminated_and_delta_results(load_case, tmp_path):
    model = load_case("expression_failure_raises_expression_error")
    with CompiledSimulationFactory(model, cache_dir=tmp_path) as factory:
        with factory.create(history_size=0) as rt:
            result = rt.run_many([{}, {}], observe=["counter"])
            assert result.status == "error" and result.error.case_index is None
            assert result.error.phase == "steps" and result.error.step_index == 0
            assert rt.cycle_count == 0 and result.last == {"counter": 1}
    model = load_case("ended_runtime_ignores_event_inputs")
    with CompiledSimulationFactory(model, cache_dir=tmp_path) as factory:
        with factory.create(history_size=0) as rt:
            end = SimulationStep({}, "Root.A.End")
            assert rt.run_many([{}, end, {}]).status == "ended"
            assert rt.run_many([{}]).committed == 0 and rt.cycle_count == 2
    model = load_case(
        "region_cold_start_delta_calls_no_handlers_even_for_regions_entered_before_the_failure"
    )
    with CompiledSimulationFactory(model, cache_dir=tmp_path) as factory:
        with factory.create(history_size=0, input_source={"g": 1}) as rt:
            result = rt.run_many([{"g": 0}, {"g": 1}], record="steps", transitions=True)
            assert list(result.delta_flags) == [True, False]
            assert result.transitions[0] == () and len(result.transitions[1]) == 2
            assert result.committed == 2 and not rt.last_cycle_was_delta


def test_large_segments_cross_signal_checks(tmp_path, load_case):
    with CompiledSimulationFactory(load_case("input_calculation"), cache_dir=tmp_path) as factory:
        rows = [{"pressure": 1.5}] * 33011
        with factory.create(history_size=0, input_source={"pressure": 0.0}) as rt:
            result = rt.run_many(rows, observe=["reading", "samples"])
            assert result.last == {"samples": len(rows), "reading": 3.0}
            assert rt.last_inputs == rows[-1] and rt.cycle_count == len(rows)


def test_generator_cannot_reenter_session(controller, tmp_path, off):
    with CompiledSimulationFactory(controller, cache_dir=tmp_path) as factory:
        with factory.create(input_source=off, history_size=0) as runtime:
            step = runtime.bind_step("motor")

            def rows():
                with pytest.raises(RuntimeError):
                    runtime.cycle()
                with pytest.raises(RuntimeError):
                    runtime.history_size = 1
                with pytest.raises(RuntimeError):
                    step((0, 0))
                with pytest.raises(RuntimeError):
                    runtime.close()
                yield off
            assert runtime.run_many(rows()).committed == 1
            assert runtime.cycle_count == 1
            step((0, 0))
            assert runtime.cycle_count == 2


def test_row_validation_reports_structural_position(controller, tmp_path, off):
    with CompiledSimulationFactory(controller, cache_dir=tmp_path) as factory:
        with pytest.raises(BatchInputError) as error:
            factory.pack_cases([[off], [off, None]])
        assert (error.value.case_index, error.value.phase, error.value.step_index) == (1, "steps", 1)
        with pytest.raises(BatchInputError):
            factory.pack_cases(None)
        with pytest.raises(BatchInputError):
            factory.pack_steps(None)
        with pytest.raises(BatchInputError):
            factory.pack_steps([off, (("fault", 0), ("requested", 0))])
        with factory.create(input_source=off, history_size=0) as runtime:
            with pytest.raises(BatchInputError):
                runtime.run_many([off], observe=["unknown"])
            with pytest.raises(BatchInputError):
                runtime.run_many([off], observe=None)
            assert runtime.cycle_count == 0


@pytest.mark.parametrize("previous", ["bound", "packed"])
def test_generator_reads_the_last_fast_commit(tmp_path, load_case, previous):
    with CompiledSimulationFactory(load_case("input_calculation"), cache_dir=tmp_path) as factory:
        with factory.create(input_source={"pressure": 0.0}, history_size=0) as rt:
            step = rt.bind_step("reading")
            if previous == "bound":
                step((2.5,))
            else:
                rt.run_many(factory.pack_steps([{"pressure": 2.5}]))

            def rows():
                # Reading state is allowed, advancing it while packing is not.
                assert rt.cycle_count == 1
                assert rt.last_inputs == {"pressure": 2.5}
                with pytest.raises(RuntimeError):
                    step((3.0,))
                yield {"pressure": rt.outputs["reading"]}

            result = rt.run_many(rows(), observe=("reading",))
            assert result.last == {"reading": 10.0}
            assert rt.cycle_count == 2
