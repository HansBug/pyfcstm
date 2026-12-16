"""Optional execution through the packaged C template."""

from ._toolchain import CompilerSpec
from .batch import (
    BatchResult, CommittedTransition, PackedCases, PackedSteps, RunError,
    RunResult, SimulationCase, SimulationStep,
)
from .errors import BatchInputError, CompiledSimulationBuildError, UnsupportedSimulationFeature
from .factory import BuildInfo, CompiledSimulationFactory
from .runtime import CompiledSimulationRuntime

__all__ = [
    "BatchInputError",
    "BatchResult",
    "CommittedTransition",
    "PackedCases",
    "PackedSteps",
    "RunError",
    "RunResult",
    "SimulationCase",
    "SimulationStep",
    "BuildInfo", "CompiledSimulationBuildError", "CompiledSimulationFactory",
    "CompiledSimulationRuntime", "CompilerSpec", "UnsupportedSimulationFeature",
]
