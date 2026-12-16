"""Prepare a trusted FCSTM model once and create independent simulators."""

import os
import shutil
from dataclasses import dataclass
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import RLock

from . import _cache
from ._render import ModelLayout
from ._toolchain import BuiltLibrary, CompilerSpec
from .batch import BatchResult, _Observations, _Packer
from .errors import CompiledSimulationBuildError
from .runtime import CompiledSimulationRuntime


@dataclass(frozen=True)
class BuildInfo:
    """Toolchain selection and wall-clock times, in seconds."""

    library: BuiltLibrary
    cache: str
    render_seconds: float
    load_seconds: float


@dataclass(frozen=True)
class _Prepared:
    layout: ModelLayout
    library: object
    info: BuildInfo
    packer: _Packer


def _require_driver():
    try:
        from pyfcstm_native import _driver
        return _driver
    except ImportError as error:
        # ImportError: the optional Python extension or one of its dependencies is absent.
        raise CompiledSimulationBuildError(
            "load", "Install the matching pyfcstm[native] or pyfcstm[compiled] package"
        ) from error


def _load(built: BuiltLibrary, layout: ModelLayout):
    _driver = _require_driver()
    try:
        if os.name == "nt":
            # Windows locks the image until the final session releases it.
            return _driver.open_model(str(built.path), layout.key, layout.digest)
        # A truncated file still mapped on POSIX can cause SIGBUS. Map a
        # verified private copy, immediately unlinking it after dlopen.
        with TemporaryDirectory(dir=str(built.path.parent)) as temp:
            image = Path(temp) / built.path.name
            shutil.copyfile(str(built.path), str(image))
            return _driver.open_model(str(image), layout.key, layout.digest)
    except (OSError, ImportError) as error:
        # OSError: host loader rejected the image. ImportError: bad model symbol or identity.
        raise CompiledSimulationBuildError("load", str(error), built.compiler) from error


class CompiledSimulationFactory:
    """Compile a trusted model on first use.

    :param model: Parsed state machine. Keep the model unchanged after preparing it.
    :param compiler: A compiler request or a CompilerSpec.
    :param cache_dir: Private directory used for model libraries.
    """

    def __init__(self, model, *, compiler="auto", cache_dir=None):
        self.state_machine = model
        self.compiler = compiler if isinstance(compiler, CompilerSpec) else CompilerSpec(compiler)
        self.cache_dir = (Path(cache_dir).absolute() if cache_dir is not None
                          else Path.home() / ".cache" / "pyfcstm" / "simulation")
        self._lock = RLock()
        self._prepared = None
        self._closed = False

    def _build(self):
        _require_driver()
        layout, rendered, result = _cache.prepare(
            self.state_machine, self.compiler, self.cache_dir, _load
        )
        built, library, status, load_seconds = result
        info = BuildInfo(built, status, rendered, load_seconds)
        return _Prepared(layout, library, info, _Packer(self.state_machine, layout))

    def _get(self):
        with self._lock:
            if self._closed:
                raise RuntimeError("Simulation factory is closed")
            if self._prepared is None:
                self._prepared = self._build()
            return self._prepared

    def prepare(self):
        """Compile and load the model, returning this factory."""
        self._get()
        return self

    @property
    def build_info(self):
        """The selected toolchain and timings, or None before preparation."""
        return self._prepared.info if self._prepared is not None else None

    def create(self, abstract_error_mode="raise", history_size=None, initial_state=None,
               initial_vars=None, parameters=None, input_source=None) -> CompiledSimulationRuntime:
        """Create a new instance with the ordinary simulation startup arguments."""
        prepared = self._get()
        return CompiledSimulationRuntime(
            self.state_machine, prepared, abstract_error_mode, history_size,
            initial_state, initial_vars, parameters, input_source
        )

    def pack_steps(self, steps):
        """Validate and copy a continuous sequence for repeated execution."""
        prepared = self._get()
        return prepared.packer.steps(prepared.library, steps)

    def pack_cases(self, cases):
        """Prepare independent concrete cases without executing them."""
        prepared = self._get()
        return prepared.packer.cases(prepared.library, cases)

    def run_cases(self, cases, *, observe=(), record="last", transitions=False, on_error="continue"):
        """Run independent cases in order with one native workspace.

        Each case starts from its own initialization options. Use record="steps"
        for per-step columns, and on_error="stop" to leave later cases unstarted.
        """
        prepared = self._get()
        view = _Observations(prepared.layout, observe, record, transitions, on_error)
        packed = prepared.packer.cases(prepared.library, cases)
        results = prepared.library.run_cases(packed._packet, *view.args)
        return BatchResult(len(packed), view, results)

    def close(self):
        """Prevent new work. Existing sessions retain the library independently."""
        with self._lock:
            self._closed = True
            self._prepared = None

    def __enter__(self):
        return self.prepare()

    def __exit__(self, exc_type, exc, tb):
        self.close()
