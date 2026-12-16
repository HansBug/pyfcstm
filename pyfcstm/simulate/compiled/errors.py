"""Public exceptions raised while preparing or running native simulations."""


class CompiledSimulationBuildError(RuntimeError):
    """A discovery, configure, build or load error with bounded diagnostics."""

    def __init__(self, stage: str, log: str, compiler=None):
        self.stage = stage
        self.log = log[-8192:]
        self.compiler = compiler
        super().__init__(f"Compiled simulation {stage} failed ({compiler}): {self.log}")
