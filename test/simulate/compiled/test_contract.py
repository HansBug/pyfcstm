"""Public behavior of the ordinary runtime in a base installation."""

import subprocess
import sys

import pytest

import pyfcstm.simulate as sim

pytestmark = pytest.mark.unittest


def test_python_contract_keeps_existing_defaults(controller, off):
    rt = sim.SimulationRuntime(controller, input_source=off)
    assert isinstance(rt, sim.SimulationRuntimeBase)
    assert rt.history_size is None and rt.last_inputs is None
    assert rt.cycle() == sim.CycleResult(inputs=off)
    assert rt.cycle_count == len(rt.history) == 1
    assert str(rt.configuration) == "Controller.Idle"
    assert {"trace", "handlers", "diagnostics", "input_sources"} <= rt.capabilities
    assert "bind_step" not in rt.capabilities
    with pytest.raises(TypeError):
        sim.SimulationRuntimeBase()


def test_import_without_native_tools():
    subprocess.run(
        [
            sys.executable,
            "-c",
            """
import sys
import pyfcstm.simulate as sim
assert issubclass(sim.SimulationRuntime, sim.SimulationRuntimeBase)
assert not set(sys.modules).intersection({"pyfcstm_native", "cmake", "ninja", "ziglang",
    "pyfcstm.render", "pyfcstm.template", "pyfcstm.simulate.compiled._cache",
    "pyfcstm.simulate.compiled._toolchain", "pyfcstm.simulate.compiled._render"})
""",
        ],
        check=True,
    )


def test_event_order_and_duplicates(load_case):
    rt = sim.SimulationRuntime(
        load_case("event_duplicate_inputs_preserve_public_state")
    )
    rt.cycle()
    events = ("Root.A.Tick", "Root.A.Noise", "Root.A.Tick")
    result = rt.cycle(events)
    assert result.input_events == events
    assert result.consumed_events == events[:1]
    assert result.unconsumed_events == events[1:]


def test_terminal_noop_precedes_event_parsing(load_case):
    rt = sim.SimulationRuntime(load_case("ended_runtime_ignores_event_inputs"))
    rt.cycle()
    rt.cycle("Root.A.End")
    assert rt.is_ended
    assert rt.cycle("Missing") == sim.CycleResult()
    assert rt.cycle_count == 2


def test_foreign_event_and_instance_attribute_rejected_before_advancing(controller, off):
    from types import SimpleNamespace

    from pyfcstm.model import Event

    rt = sim.SimulationRuntime(controller, input_source=off)
    for event in (
        "/Missing",
        Event(name="Go", state_path=("Unknown",)),
        SimpleNamespace(path_name="Controller.Start"),
    ):
        with pytest.raises(sim.SimulationRuntimeEventError):
            rt.cycle(event)
        assert rt.cycle_count == 0


@pytest.mark.parametrize(("source", "expected"), [
    (r"D:\deep folder\case\..\state.dll", r"\\?\D:\deep folder\state.dll"),
    (r"\\server\share\model.dll", r"\\?\UNC\server\share\model.dll"),
    (r"\\?\D:\cache\module.dll", r"\\?\D:\cache\module.dll"),
    (r"\\.\C:\model.dll", r"\\.\C:\model.dll"),
])
def test_windows_loader_uses_an_absolute_extended_path(source, expected):
    from pathlib import PureWindowsPath

    from pyfcstm.simulate.compiled.factory import _windows_image_path

    assert _windows_image_path(PureWindowsPath(source)) == expected


def test_shared_contract_preserves_runtime_imports():
    from typing import get_type_hints

    from pyfcstm.simulate import base, runtime

    for name in ("CycleResult", "SimulationRuntimeDfsError", "SimulationRuntimeEventError",
                 "SimulationRuntimeTerminalStateError", "SimulationRuntimeExpressionError"):
        assert getattr(runtime, name) is getattr(sim, name) is getattr(base, name)
    assert get_type_hints(sim.SimulationRuntimeBase.cycle)["return"] is sim.CycleResult
    assert get_type_hints(sim.CycleResult)["trace"].__args__[0] is sim.ExecutionTraceEntry
