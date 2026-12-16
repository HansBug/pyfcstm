"""Transactional cycles through the public compiled simulator."""

import pytest

from pyfcstm.model import Configuration
from pyfcstm.simulate import (
    CompiledSimulationFactory,
    CompiledSimulationRuntime,
    CycleResult,
    SimulationRuntime,
    SimulationRuntimeBase,
    SimulationRuntimeEventError,
    SimulationRuntimeInputSourceError,
    SimulationRuntimeTerminalStateError,
    UnsupportedSimulationFeature,
)

pytestmark = [pytest.mark.native_toolchain, pytest.mark.unittest]


@pytest.fixture
def factory(controller, tmp_path):
    with CompiledSimulationFactory(controller, cache_dir=tmp_path).prepare() as prepared:
        yield prepared


class Counter:
    def __init__(self):
        self.reads = self.cycles = 0
        self.fail = None

    def get(self):
        self.reads += 1
        if self.fail == "read":
            raise ArithmeticError("broken sensor")
        return 1

    def cycle(self):
        self.cycles += 1
        if self.fail == "advance":
            raise RuntimeError("disconnected")


def test_interleaved_instances(factory, off):
    with factory.create(input_source=off) as a, factory.create(input_source=off) as b:
        assert isinstance(a, (CompiledSimulationRuntime, SimulationRuntimeBase))
        assert str(a.configuration) == "Controller"
        assert a.configuration.mode == "initialization"
        assert a.last_inputs is None
        a.cycle()
        with pytest.raises(SimulationRuntimeEventError):
            a.cycle("Start")
        result = a.cycle("/Start")
        assert result.consumed_events == ("Controller.Start",)
        assert b.cycle_count == 0 and b.last_inputs is None
        assert a.cycle_count == 2 and a.outputs["motor"] == 0
        assert len(a.history) == 2 and b.history == []
        snapshot = a.vars
        with pytest.raises(TypeError):
            a.vars["motor"] = 23
        a.cycle(inputs={"requested": 1})
        assert a.outputs["motor"] == 1 and snapshot["motor"] == 0
        assert a.control_variables["permit"] == 1


def test_cycle_and_bounded_history_match_python(factory, controller, off):
    reference = SimulationRuntime(controller, input_source=off, history_size=2)
    with factory.create(input_source=off, history_size=2) as actual:
        for events, inputs in (
            ((), off),
            (["/Start", "Controller.Start"], off),
            ((), {"requested": 1}),
            ("Controller.Stop", off),
        ):
            assert actual.cycle(events, inputs=inputs) == reference.cycle(events, inputs=inputs)
            assert actual.history == reference.history
            assert actual.configuration == reference.configuration
            assert actual.current_state == reference.current_state
            assert actual.vars == reference.vars
            assert actual.last_inputs == reference.last_inputs
        actual.history_size = 0
        actual.cycle()
        assert actual.history == []


def test_source_failure_preserves_last_commit(factory, off):
    source = Counter()
    with factory.create(input_source={"fault": 0, "requested": source}) as rt:
        rt.cycle(inputs=off)
        snapshot = rt.configuration, rt.vars, rt.last_inputs, list(rt.history)
        source.fail = "read"
        with pytest.raises(SimulationRuntimeInputSourceError):
            rt.cycle()
        assert not rt.is_error_state
        source.fail = "advance"
        with pytest.raises(SimulationRuntimeInputSourceError) as failure:
            rt.cycle("Controller.Start", inputs=off)
        assert rt.input_source_error is failure.value and rt.is_error_state
        assert rt.error_info is None
        assert rt.cycle("missing") == CycleResult()
        assert (rt.configuration, rt.vars, rt.last_inputs, rt.history) == snapshot
        assert (source.reads, source.cycles, rt.cycle_count) == (3, 2, 1)


def test_unsupported_request_reads_nothing(factory):
    source = Counter()
    with factory.create(input_source={"fault": 0, "requested": source}) as rt:
        assert {"trace", "diagnostics", "handlers"}.isdisjoint(rt.capabilities)
        with pytest.raises(UnsupportedSimulationFeature):
            rt.cycle(trace=True)
        with pytest.raises(UnsupportedSimulationFeature):
            rt.cycle(diagnostics=True)
        with pytest.raises(UnsupportedSimulationFeature):
            rt.register_abstract_handler("Controller.Hook", print)
        with pytest.raises(SimulationRuntimeEventError):
            rt.cycle("missing")
        with pytest.raises(SimulationRuntimeInputSourceError):
            rt.cycle(inputs={"fault": True})
        assert source.reads == source.cycles == rt.cycle_count == 0


def test_hot_start_requires_complete_values(factory, off):
    with pytest.raises(ValueError, match="initial_vars"):
        factory.create(input_source=off, initial_state="Controller.Idle")
    with pytest.raises(ValueError, match="initial_vars"):
        factory.create(input_source=off, initial_state="Controller.Idle", initial_vars={})
    with factory.create(input_source=off) as cold:
        values = cold.vars
    position = "Controller.Running{Motion: On}"
    with factory.create(input_source=off, initial_state=position, initial_vars=values) as hot:
        assert str(hot.configuration) == "Controller.Running{Safety: [init], Motion: On}"
        assert hot.configuration.mode == "transient"
        hot.cycle()
        assert hot.configuration.mode == "stable"
        assert isinstance(hot.current_state, Configuration)
        with factory.create(input_source=off, initial_state=hot.configuration,
                            initial_vars=hot.vars) as clone:
            assert clone.current_state == hot.current_state


def test_terminal_noop_and_independent_factory_lifetime(tmp_path, load_case):
    model = load_case("ended_runtime_ignores_event_inputs")
    with CompiledSimulationFactory(model, cache_dir=tmp_path) as factory:
        rt = factory.create()
    with rt:
        assert rt.current_state is model.root_state
        rt.cycle()
        assert rt.current_state is model.root_state.substates["A"]
        rt.cycle("End")
        assert rt.is_ended and rt.cycle("Missing") == CycleResult()
        assert rt.cycle_count == 2 and rt.history[-1]["state"] == "(terminated)"
        with pytest.raises(SimulationRuntimeTerminalStateError):
            _ = rt.configuration
        with pytest.raises(SimulationRuntimeTerminalStateError):
            _ = rt.current_state
    rt.close()
    factory.close()
    with pytest.raises(RuntimeError, match="closed"):
        rt.cycle()
    with pytest.raises(RuntimeError, match="closed"):
        factory.create()


def test_empty_integrated_source_still_requires_ordinary_cycles(tmp_path, load_case):
    class EmptySource:
        input_names = ()
        reads = 0
        advances = 0

        def get(self):
            self.reads += 1
            return {}

        def cycle(self):
            self.advances += 1
            raise ValueError("source advance failed")

    source = EmptySource()
    model = load_case("ended_runtime_ignores_event_inputs")
    with CompiledSimulationFactory(model, cache_dir=tmp_path) as factory:
        with factory.create(history_size=0, input_source=source) as rt:
            assert not {"run_many", "bind_step"} & rt.capabilities
            with pytest.raises(UnsupportedSimulationFeature):
                rt.bind_step("x")
            with pytest.raises(UnsupportedSimulationFeature):
                rt.run_many([{}])
            assert (source.reads, source.advances) == (0, 0)
            with pytest.raises(SimulationRuntimeInputSourceError) as error:
                rt.cycle()
            assert rt.input_source_error is error.value
            assert rt.is_error_state and rt.cycle_count == 0
            with pytest.raises(UnsupportedSimulationFeature):
                rt.run_many([{}])
            rt.cycle()
            assert (source.reads, source.advances) == (1, 1)


@pytest.mark.parametrize("mode", ["bound", "many"])
def test_disabling_history_releases_previous_entries(factory, off, mode):
    with factory.create(input_source=off, history_size=3) as rt:
        rt.cycle()
        assert len(rt.history) == 1
        rt.history_size = 0
        if mode == "bound":
            rt.bind_step("motor")((0, 0))
        else:
            rt.run_many([off])
        assert rt.cycle_count == 2 and rt.history == []
