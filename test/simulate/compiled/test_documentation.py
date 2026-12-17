"""The compiled simulation API must remain usable through Python help alone."""

import inspect
from dataclasses import fields, is_dataclass

import pytest

from pyfcstm.simulate import (
    BatchInputError, BuildInfo, CommittedTransition, CompiledSimulationBuildError,
    CompiledSimulationFactory, CompiledSimulationRuntime, CompilerSpec, PackedCases,
    RunError, RunResult, SimulationCase, SimulationRuntimeBase, SimulationStep,
)

pytestmark = pytest.mark.unittest


@pytest.mark.parametrize("entry", [
    SimulationRuntimeBase.cycle,
    CompilerSpec, CompiledSimulationFactory, CompiledSimulationFactory.prepare,
    CompiledSimulationFactory.create, CompiledSimulationFactory.pack_steps,
    CompiledSimulationFactory.pack_cases, CompiledSimulationFactory.run_cases,
    CompiledSimulationFactory.close,
    CompiledSimulationRuntime.cycle, CompiledSimulationRuntime.bind_step,
    CompiledSimulationRuntime.run_many, CompiledSimulationRuntime.close,
    SimulationCase, SimulationCase.to_dict, SimulationCase.from_dict, SimulationStep,
    PackedCases.case, CompiledSimulationBuildError, BatchInputError,
])
def test_public_call_describes_its_inputs_and_result(entry):
    doc = inspect.getdoc(entry)
    for name in inspect.signature(entry).parameters:
        if name != "self":
            assert f":param {name}:" in doc, entry
            assert f":type {name}:" in doc, entry
    if not inspect.isclass(entry):
        assert ":return:" in doc and ":rtype:" in doc, entry


@pytest.mark.parametrize("result", [BuildInfo, CommittedTransition, RunError, RunResult])
def test_replay_and_build_results_describe_every_field(result):
    names = [item.name for item in fields(result)] if is_dataclass(result) else result._fields
    for name in names:
        assert f":ivar {name}:" in inspect.getdoc(result)
