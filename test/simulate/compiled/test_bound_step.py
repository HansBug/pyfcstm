"""Feedback loops using a pre-bound CPython callable."""

import pytest

from pyfcstm.simulate import (
    CompiledSimulationFactory, ConstantIntInput, SimulationRuntimeEventError,
    SimulationRuntimeExpressionError, UnsupportedSimulationFeature,
)

pytestmark = [pytest.mark.unittest, pytest.mark.native_toolchain]


@pytest.fixture
def factory(controller, tmp_path):
    with CompiledSimulationFactory(controller, cache_dir=tmp_path) as target:
        yield target


def test_bound_step_shares_committed_state(factory, off):
    with factory.create(input_source=off, history_size=0) as rt:
        rt.cycle()
        rt.cycle("Controller.Start")
        step = rt.bind_step("motor", inputs=("fault", "requested"))
        assert step((0, 1)) == 1 and rt.cycle_count == 3
        assert rt.last_inputs == {"requested": 1, "fault": 0}
        assert rt.history == [] and rt.outputs == {"motor": 1}
        rt.cycle(inputs={"fault": 1, "requested": 1})
        assert rt.outputs["motor"] == 0 and rt.cycle_count == 4
        other = rt.bind_step("permit", inputs=["requested", "fault"])
        assert other((1, 0)) == 1
        assert step((1, 0)) == 0
        rt.history_size = 1
        assert "bind_step" not in rt.capabilities
        with pytest.raises(RuntimeError):
            step((0, 1))
        rt.history_size = 0
        assert step((0, 1)) == 1
    with pytest.raises(RuntimeError, match="closed"):
        step((0, 1))


def test_events_are_indexed_once(factory, controller, off):
    with factory.create(input_source=off, history_size=0) as rt:
        start = controller.resolve_event("Controller.Start")
        step = rt.bind_step("motor", event_choices=("Controller.Stop", start))
        assert step((0, 0, -1)) == 0
        assert step((0, 1, 1)) == 0
        assert step((0, 1, -1)) == 1
        assert step((0, 1, 0)) == 0
        assert str(rt.current_state) == "Controller.Idle"
        for event in (-2, 2, 2**80, "Start", True):
            with pytest.raises((TypeError, ValueError, OverflowError)):
                step((0, 1, event))
        assert rt.cycle_count == 4


def test_invalid_bindings_and_rows_never_advance(factory, off):
    with factory.create(input_source=off, history_size=0) as rt:
        for names in (("fault", "fault"), ("nothing", "fault"), ("fault",)):
            with pytest.raises(ValueError):
                rt.bind_step("motor", inputs=names)
        with pytest.raises(ValueError):
            rt.bind_step("missing")
        for choices in (("Controller.Start", "Controller.Start"), ("unknown",), ("Start",)):
            with pytest.raises(ValueError):
                rt.bind_step("motor", event_choices=choices)
        step = rt.bind_step("motor")
        for row in ([1, 2], (1,), (True, 1), (1.0, 2), (2**63, 0)):
            with pytest.raises((ValueError, TypeError, OverflowError)):
                step(row)
        assert rt.cycle_count == 0


def test_no_implicit_source_or_history_bypass(factory, off):
    with factory.create(input_source=off) as history, factory.create(
        input_source=dict(off, fault=ConstantIntInput(0)), history_size=0
    ) as dynamic:
        for rt in (history, dynamic):
            with pytest.raises(UnsupportedSimulationFeature):
                rt.bind_step("motor")


def test_no_state_to_observe_and_foreign_events(tmp_path, load_case):
    name = "region_same_external_event_reaches_every_region_once"
    with CompiledSimulationFactory(load_case(name), cache_dir=tmp_path) as factory:
        with factory.create(history_size=0) as rt:
            assert "bind_step" not in rt.capabilities
            with pytest.raises(UnsupportedSimulationFeature):
                rt.bind_step("missing")
    name = "ended_runtime_ignores_event_inputs"
    with CompiledSimulationFactory(load_case(name), cache_dir=tmp_path) as factory:
        with factory.create(history_size=0) as rt:
            with pytest.raises(SimulationRuntimeEventError):
                rt.bind_step("x", event_choices=(load_case(name).resolve_event("Root.A.End"),))
            step = rt.bind_step("x", event_choices=("Root.A.End",))
            assert rt.bind_step("x")(()) == step((0,)) == 0
            assert rt.is_ended and step((-1,)) == 0 and rt.cycle_count == 2


def test_float_and_integer_conversion(tmp_path, load_case):
    model = load_case("input_calculation")
    with CompiledSimulationFactory(model, cache_dir=tmp_path) as factory:
        with factory.create(input_source={"pressure": 0.0}, history_size=0) as rt:
            step = rt.bind_step("reading")
            assert step((0.25,)) == 0.5
            assert step((3,)) == 6.0
            for value in (None, float("inf"), float("nan"), True, 2**4096):
                with pytest.raises((TypeError, ValueError, OverflowError)):
                    step((value,))
            assert rt.cycle_count == 2


def test_failure_and_delta_keep_the_previous_state(tmp_path, load_case):
    with CompiledSimulationFactory(
        load_case("expression_failure_raises_expression_error"), cache_dir=tmp_path
    ) as factory:
        with factory.create(history_size=0) as rt:
            with pytest.raises(SimulationRuntimeExpressionError):
                rt.bind_step("counter")(())
            assert rt.cycle_count == 0 and rt.vars["counter"] == 1
    model = load_case(
        "region_cold_start_delta_calls_no_handlers_even_for_regions_entered_before_the_failure"
    )
    with CompiledSimulationFactory(model, cache_dir=tmp_path) as factory:
        with factory.create(input_source={"g": 0}, history_size=0) as rt:
            initial = rt.configuration
            step = rt.bind_step("n")
            assert step((0,)) == 0 and rt.last_cycle_was_delta
            assert rt.configuration == initial and rt.cycle_count == 1
            assert step((1,)) == 0 and not rt.last_cycle_was_delta


def test_repeated_choices_survive_invalid_rows_and_binding_switches(factory, off):
    with factory.create(input_source=off, history_size=0) as rt:
        first = rt.bind_step("motor", event_choices=("Controller.Start", "Controller.Stop"))
        reversed_slots = rt.bind_step("motor", event_choices=("Controller.Stop", "Controller.Start"))
        assert first((0, 0, -1)) == first((0, 0, -1)) == 0
        assert first((0, 1, 0)) == 0
        assert first((0, 1, 0)) == 1
        assert reversed_slots((0, 1, 0)) == 0
        with pytest.raises(TypeError):
            first((0, 1, False))
        assert first((0, 1, 0)) == 0
        assert first((0, 1, -1)) == 1
        assert first((0, 1, -1)) == 1
        assert reversed_slots((0, 1, 0)) == 0
        assert rt.cycle_count == 9
