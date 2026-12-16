"""Public exceptions raised while preparing or running native simulations."""


class CompiledSimulationBuildError(RuntimeError):
    """A discovery, configure, build or load error with bounded diagnostics."""

    def __init__(self, stage: str, log: str, compiler=None):
        self.stage = stage
        self.log = log[-8192:]
        self.compiler = compiler
        super().__init__(f"Compiled simulation {stage} failed ({compiler}): {self.log}")


class UnsupportedSimulationFeature(NotImplementedError):
    """The requested observation or fast path is unavailable for this runtime."""


# Keep the private numerical tags in sync with model_api.h and the C kernel.
_EXPRESSIONS = {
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
    from ..runtime import SimulationRuntimeDfsError, _expression_error

    if code in _EXPRESSIONS:
        kind, cause = _EXPRESSIONS[code]
        error = _expression_error(text, kind)
        error.__cause__ = cause(text)
        return error
    if 1 <= code <= 5:
        return SimulationRuntimeDfsError(text)
    return ValueError(text or "Invalid simulation start configuration")


class BatchInputError(ValueError):
    """Invalid input detected before starting a continuous segment or batch."""

    def __init__(self, case_index, phase, step_index, message):
        self.case_index = case_index
        self.phase = phase
        self.step_index = step_index
        self.message = message
        super().__init__(f"case={case_index}, phase={phase}, step={step_index}: {message}")
