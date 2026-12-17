"""Public exceptions raised while preparing or running native simulations."""

from ..base import SimulationRuntimeDfsError, _expression_error


class CompiledSimulationBuildError(RuntimeError):
    """Failure to prepare a compiled simulation, with bounded diagnostics.

    :param stage: Preparation operation that failed.
    :type stage: str
    :param log: Diagnostic output. Only the last 8,192 characters are kept.
    :type log: str
    :param compiler: Compiler request or executable when known.
    :type compiler: str or os.PathLike or sequence, optional
    """

    def __init__(self, stage: str, log: str, compiler=None):
        self.stage = stage
        self.log = log[-8192:]
        self.compiler = compiler
        super().__init__(f"Compiled simulation {stage} failed ({compiler}): {self.log}")


class UnsupportedSimulationFeature(NotImplementedError):
    """The requested observation or fast path is unavailable for this runtime."""


# Keep the private numerical tags in sync with model_api.h and the C kernel.
_FAILURES = {
    0: ("initialization", None),
    1: ("loop", None),
    2: ("step_limit", None),
    3: ("depth_limit", None),
    4: ("capacity", None),
    5: ("execution", None),
    16: ("division_by_zero", ZeroDivisionError),
    17: ("modulo_by_zero", ZeroDivisionError),
    18: ("zero_negative_power", ZeroDivisionError),
    19: ("complex_result", ValueError),
    20: ("invalid_operand", TypeError),
    21: ("negative_shift_count", ValueError),
    22: ("math_domain", ValueError),
    23: ("overflow", OverflowError),
    24: ("writeback_non_finite", ValueError),
    25: ("writeback_non_integral", ValueError),
}


def _execution_error(code, text):
    """Translate a typed kernel failure, preserving the template's message."""
    if not code or code not in _FAILURES:
        return ValueError(text or "Invalid simulation start configuration")
    kind, cause = _FAILURES[code]
    if cause is None:
        return SimulationRuntimeDfsError(text)
    error = _expression_error(text, kind)
    error.__cause__ = cause(text)
    return error


class BatchInputError(ValueError):
    """Invalid input detected before starting a continuous segment or batch.

    :param case_index: Zero-based case index, or ``None`` outside one case.
    :type case_index: int, optional
    :param phase: ``"init"``, ``"prefix"`` or ``"steps"``.
    :type phase: str
    :param step_index: Zero-based row in the phase, or ``None`` outside a row.
    :type step_index: int, optional
    :param message: Validation diagnostic.
    :type message: str
    """

    def __init__(self, case_index, phase, step_index, message):
        self.case_index = case_index
        self.phase = phase
        self.step_index = step_index
        self.message = message
        super().__init__(f"case={case_index}, phase={phase}, step={step_index}: {message}")
