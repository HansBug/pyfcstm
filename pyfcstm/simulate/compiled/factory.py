"""Prepare a trusted FCSTM model once and create independent simulators.

Use :class:`CompiledSimulationFactory` to build a model lazily. Reuse the
factory across sessions to share the loaded code while keeping each
simulation's variables and position independent.
"""

import ntpath
import os
import shutil
from dataclasses import dataclass
from functools import partial
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import RLock

from ...config.meta import __VERSION__
from .compiler import BuiltLibrary, CompilerSpec, _ModelLayout
from ._observations import _Observations
from ._packing import _Packer
from .batch import BatchResult
from .errors import CompiledSimulationBuildError
from .runtime import CompiledSimulationRuntime


@dataclass(frozen=True)
class BuildInfo:
    """Toolchain selection and wall-clock times for one preparation.

    :ivar library: Library path, compiler identity, origin, configure and
        build durations. Both durations are zero on a validated cache hit.
    :ivar cache: ``"miss"`` for a build, ``"disk"`` for a validated file, or
        ``"memory"`` for an already loaded library.
    :ivar render_seconds: Time spent rendering the model and its layout.
    :ivar load_seconds: Time spent looking up or loading the validated image.
    """

    library: BuiltLibrary
    cache: str
    render_seconds: float
    load_seconds: float


@dataclass(frozen=True)
class _Prepared:
    layout: _ModelLayout
    library: object
    info: BuildInfo
    packer: _Packer


def _require_driver():
    try:
        from pyfcstm_native import _driver
    except ImportError as error:
        # ImportError: the optional Python extension or one of its dependencies is absent.
        raise CompiledSimulationBuildError(
            "load", f"Install the matching pyfcstm[native]=={__VERSION__} or pyfcstm[compiled]=={__VERSION__}. "
            f"Cannot import pyfcstm-native: {error}"
        ) from error
    release = getattr(_driver, "release_version", None)
    actual = release() if release else "unknown"
    if actual != __VERSION__:
        raise CompiledSimulationBuildError(
            "load", f"Loaded pyfcstm-native=={actual} with pyfcstm=={__VERSION__}. "
            f'Run python -m pip install --force-reinstall "pyfcstm[native]=={__VERSION__}" '
            "and restart the interpreter."
        )
    return _driver


def _windows_image_path(path):
    """Pass the absolute cache path to LoadLibraryExW in extended form.

    Normalize separators and parent components before adding the prefix.
    An extended path skips that Win32 normalization and has its own UNC
    spelling. Leave an existing device namespace intact.
    """
    name = ntpath.normpath(str(path))
    if name.startswith(("\\\\?\\", "\\\\.\\")):
        return name
    if name.startswith("\\\\"):
        return "\\\\?\\UNC\\" + name[2:]
    return "\\\\?\\" + name


def _load(driver, built: BuiltLibrary, layout: _ModelLayout):
    try:
        if os.name == "nt":
            # Windows locks the image until the final session releases it.
            return driver.open_model(_windows_image_path(built.path), layout.key, layout.digest)
        # A truncated file still mapped on POSIX can cause SIGBUS. Map a
        # verified private copy, immediately unlinking it after dlopen.
        with TemporaryDirectory(dir=str(built.path.parent)) as temp:
            image = Path(temp) / built.path.name
            shutil.copyfile(str(built.path), str(image))
            return driver.open_model(str(image), layout.key, layout.digest)
    except (OSError, ImportError) as error:
        # OSError: host loader rejected the image. ImportError: bad model symbol or identity.
        raise CompiledSimulationBuildError("load", str(error), built.compiler) from error


class CompiledSimulationFactory:
    """Compile a trusted model on first use.

    Entering the context manager prepares the model. Calling
    :meth:`create` or packing inputs also triggers preparation. Generated
    code runs in this process, so use trusted models, tools and cache paths.

    :param model: Parsed state machine. Keep it unchanged during use.
    :type model: ~pyfcstm.model.model.StateMachine
    :param compiler: Compiler request accepted by
        :class:`~pyfcstm.simulate.compiled.compiler.CompilerSpec`, or a prepared specification.
    :type compiler: str or os.PathLike or sequence or CompilerSpec
    :param cache_dir: Private model cache. Defaults to
        ``~/.cache/pyfcstm/simulation``.
    :type cache_dir: str or os.PathLike, optional

    Creating the factory does not load the optional driver::

        >>> from pyfcstm.model import load_state_machine_from_text
        >>> from pyfcstm.simulate import CompiledSimulationFactory
        >>> model = load_state_machine_from_text("state Root { state A; [*] -> A; }")
        >>> factory = CompiledSimulationFactory(model)
        >>> factory.build_info is None
        True
        >>> factory.close()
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
        driver = _require_driver()
        from . import _cache

        layout, rendered, result = _cache.prepare(
            self.state_machine, self.compiler, self.cache_dir, partial(_load, driver)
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
        """Render, compile if needed and load the model once.

        :return: This factory, ready to create sessions or replay cases.
        :rtype: CompiledSimulationFactory
        :raises CompiledSimulationBuildError: The driver,
            toolchain, cache or model image could not be prepared.
        :raises RuntimeError: The factory is closed.
        """
        self._get()
        return self

    @property
    def build_info(self):
        """The current :class:`BuildInfo`, or ``None`` before preparation or after close."""
        return self._prepared.info if self._prepared is not None else None

    def create(self, abstract_error_mode="raise", history_size=None, initial_state=None,
               initial_vars=None, parameters=None, input_source=None) -> CompiledSimulationRuntime:
        """Create an independent instance with the ordinary startup options.

        :param abstract_error_mode: Accept ``"raise"`` or ``"log"`` for
            compatibility. Python action handlers are unavailable.
        :type abstract_error_mode: str
        :param history_size: Retain this many cycles. ``None`` keeps all
            entries. Zero disables history and allows fast execution.
        :type history_size: int, optional
        :param initial_state: Hot start path, state or parallel configuration.
            Omit it to start before the root initialization transition.
        :type initial_state: str or tuple or State or Configuration, optional
        :param initial_vars: Persistent variable overrides. A hot start
            requires a complete mapping, even when it is empty.
        :type initial_vars: mapping, optional
        :param parameters: Parameter overrides. Supply every declared
            parameter for a hot start.
        :type parameters: mapping, optional
        :param input_source: Scalar values or sources keyed by every input
            name, or an integrated source. Required for models with inputs.
        :type input_source: mapping or integrated input source, optional
        :return: A live simulation that can outlast this factory.
        :rtype: ~pyfcstm.simulate.compiled.runtime.CompiledSimulationRuntime
        :raises ValueError: Invalid startup options or incomplete hot snapshot.
        :raises SimulationRuntimeInputSourceError: Input
            providers do not match the model.
        """
        prepared = self._get()
        return CompiledSimulationRuntime(
            self.state_machine, prepared, abstract_error_mode, history_size,
            initial_state, initial_vars, parameters, input_source
        )

    def pack_steps(self, steps):
        """Validate and copy a continuous input sequence for repeated execution.

        :param steps: Complete input mappings,
            :class:`~pyfcstm.simulate.compiled.batch.SimulationStep`
            objects, or a matching packet.
        :type steps: iterable or PackedSteps
        :return: Reusable input for
            :meth:`~pyfcstm.simulate.compiled.runtime.CompiledSimulationRuntime.run_many`.
        :rtype: ~pyfcstm.simulate.compiled.batch.PackedSteps
        :raises BatchInputError: Invalid row or model mismatch.
        """
        prepared = self._get()
        return prepared.packer.steps(prepared.library, steps)

    def pack_cases(self, cases):
        """Validate independent cases without executing them.

        :param cases: Concrete
            :class:`~pyfcstm.simulate.compiled.batch.SimulationCase` objects,
            sequences of complete rows, or a matching packet.
        :type cases: iterable or PackedCases
        :return: Reusable packet retaining the concrete inputs for replay.
        :rtype: ~pyfcstm.simulate.compiled.batch.PackedCases
        :raises BatchInputError: Invalid case or model mismatch.
        """
        prepared = self._get()
        return prepared.packer.cases(prepared.library, cases)

    def run_cases(self, cases, *, observe=(), record="last", transitions=False, on_error="continue"):
        """Run independent cases in order with one native workspace.

        Each case starts from its own initialization options and prefix.
        Input validation precedes execution. Model failures are recorded
        on the affected result. Prefix steps have separate counts and
        transitions and never appear in the test segment's columns.

        :param cases: Inputs accepted by :meth:`pack_cases`.
        :type cases: iterable or PackedCases
        :param observe: Distinct persistent variable names in result order.
        :type observe: iterable of str
        :param record: ``"last"`` for the final values, or ``"steps"`` to
            include per-step columns and Delta flags.
        :type record: str
        :param transitions: Collect ordered committed transitions for each tick.
        :type transitions: bool
        :param on_error: ``"continue"`` to execute subsequent cases or
            ``"stop"`` to leave them marked ``"not_run"``.
        :type on_error: str
        :return: Indexable results in input order, including unstarted cases.
        :rtype: ~pyfcstm.simulate.compiled.batch.BatchResult
        :raises BatchInputError: Invalid inputs or observations.
        :raises ValueError: Invalid recording or failure policy.
        """
        prepared = self._get()
        view = _Observations(prepared.layout, observe, record, transitions, on_error)
        packed = prepared.packer.cases(prepared.library, cases)
        results = prepared.library.run_cases(packed._packet, *view.args)
        return BatchResult(len(packed), view, results)

    def close(self):
        """Prevent new work and release this factory's model reference.

        :return: ``None``. Existing sessions remain usable. Repeated calls are safe.
        :rtype: None
        """
        with self._lock:
            self._closed = True
            self._prepared = None

    def __enter__(self):
        return self.prepare()

    def __exit__(self, exc_type, exc, tb):
        self.close()
