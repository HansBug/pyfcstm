"""Transactional single-cycle API over a generated simulation library."""

from types import MappingProxyType
from typing import Mapping, NamedTuple, Optional

from ...model import Configuration
from ...model.configuration import _lookup
from ..base import SimulationRuntimeBase
from ..inputs import _InputSources
from ..runtime import CycleResult, SimulationRuntimeTerminalStateError
from ._start import start_options
from .batch import _Observations
from .errors import UnsupportedSimulationFeature


class _Snapshot(NamedTuple):
    count: int
    delta: bool
    position: Optional[Configuration]
    variables: MappingProxyType
    parameters: MappingProxyType
    inputs: Optional[MappingProxyType]
    consumed: tuple


def _mapping(names, values):
    return MappingProxyType(dict(zip(names, values)))


def _configuration(model, text, cold):
    if text is None:
        return None
    if cold:
        return Configuration.parse(model, text, mode="initialization")
    try:
        return Configuration.parse(model, text)
    except ValueError:
        # ValueError: the stable parser rejects a legal, partially entered hot start.
        return Configuration.parse(model, text, mode="transient")


class CompiledSimulationRuntime(SimulationRuntimeBase):
    """One independent simulation of a prepared model.

    Use :meth:`~pyfcstm.simulate.compiled.factory.CompiledSimulationFactory.create` to
    construct it. The ordinary :meth:`cycle` and the fast paths share the
    same position, counter and values. Read :attr:`capabilities` before
    requesting an optional operation. Use a separate session per worker.

    A context manager closes the session on exit. Previously returned
    snapshots remain readable after closing it.
    """

    _common = frozenset({"history", "input_sources", "multi_event", "short_events"})

    def __init__(self, model, prepared, abstract_error_mode, history_size, initial_state,
                 initial_vars, parameters, input_source):
        if abstract_error_mode not in ("raise", "log"):
            raise ValueError("abstract_error_mode must be 'raise' or 'log'")
        self.abstract_error_mode = abstract_error_mode
        self.state_machine = model
        self._layout = prepared.layout
        self._packer = prepared.packer
        self._library = prepared.library
        self._events = self._packer.events
        # Bind from a single snapshot of a mapping. Even an integrated
        # provider with zero input slots still has get/cycle callbacks.
        source = dict(input_source) if isinstance(input_source, Mapping) else input_source
        self._sources = _InputSources(model.inputs, source)
        self._constants = self._sources.integrated is None and all(
            type(source[key]) in (int, float) for key in self._layout.input_names
        )
        self._closed = self._advancing = self._packing = False
        self.history = []
        self.history_size = history_size
        start = start_options(model, self._layout, initial_state, initial_vars, parameters)
        self._session = prepared.library.create(start)
        self._session.enable_fast(self._fast)
        self._snapshot = self._read()

    def _read(self):
        count, delta, started, text, values, params, inputs, taken = self._session.snapshot()
        layout = self._layout
        return _Snapshot(
            count, bool(delta), _configuration(self.state_machine, text, not started),
            _mapping(layout.variable_names, values),
            _mapping(layout.parameter_names, params),
            None if inputs is None else _mapping(layout.input_names, inputs),
            tuple(layout.events[event] for _, event in taken if event >= 0),
        )

    def _check(self):
        if self._closed or self._advancing:
            raise RuntimeError("Simulation is closed" if self._closed else "Simulation is already running")

    @property
    def _current(self):
        if not self._advancing:
            self._check()
        # Fast paths defer materialization. A generator packing the next
        # segment may read the last commit, but may not advance the session.
        if (not self._advancing or self._packing) and self._session.count != self._snapshot.count:
            self._snapshot = self._read()
        return self._snapshot

    def _get_history_size(self):
        """Maximum retained cycles. None is unlimited and zero releases existing entries."""
        return self._history_size

    def _set_history_size(self, value):
        self._check()
        if value is not None and (type(value) is not int or value < 0):
            raise ValueError("history_size must be None or a nonnegative integer")
        self._history_size = value
        if value == 0:
            self.history = []
        if hasattr(self, "_session"):
            self._session.enable_fast(self._fast)

    history_size = property(_get_history_size, _set_history_size)

    @property
    def cycle_count(self):
        """Number of committed steps, including Delta and termination."""
        return self._current.count

    @property
    def last_cycle_was_delta(self):
        """Whether the last committed cycle kept its previous configuration."""
        return self._current.delta

    @property
    def vars(self):
        """Read-only snapshot of all persistent values."""
        return self._current.variables

    @property
    def control_variables(self):
        """Read-only snapshot of the controller's internal state variables."""
        values = self.vars
        return MappingProxyType({k: v for k, v in values.items() if k not in self._layout.output_names})

    @property
    def outputs(self):
        """Read-only snapshot of the declared outputs."""
        values = self.vars
        return MappingProxyType({k: values[k] for k in self._layout.output_names})

    @property
    def parameters(self):
        """Read-only parameter values."""
        return self._current.parameters

    @property
    def last_inputs(self):
        """Snapshot sampled in the last committed step, or None before stepping."""
        return self._current.inputs

    @property
    def is_ended(self):
        """True after the root machine terminates."""
        return self._current.position is None

    @property
    def configuration(self):
        """Current position including parallel regions."""
        position = self._current.position
        if position is None:
            raise SimulationRuntimeTerminalStateError("Cannot access configuration: runtime has ended")
        return position

    @property
    def current_state(self):
        """Active state, or a Configuration for models with parallel regions."""
        config = self.configuration
        if self.state_machine.has_regions:
            return config
        return _lookup(self.state_machine, config._position.path)

    @property
    def is_error_state(self):
        """A failed input source advancement requires a fresh session."""
        return self.input_source_error is not None

    @property
    def input_source_error(self):
        """The sticky input advancement failure, if any."""
        return self._sources.error

    @property
    def error_info(self):
        """Python abstract handlers are unavailable. There is no handler error."""
        return None

    def register_abstract_handler(self, *args, **kwargs):
        """Reject Python handlers before the model is advanced."""
        raise UnsupportedSimulationFeature("Use SimulationRuntime for Python abstract handlers")

    register_handlers_from_object = register_abstract_handler

    @property
    def _fast(self):
        return self.history_size == 0 and self._constants and not self._closed and not self.is_error_state

    @property
    def capabilities(self):
        """The observations and execution modes currently available."""
        if self._fast:
            return self._common | ({"run_many", "bind_step"} if self._layout.variable_names else {"run_many"})
        return self._common

    def bind_step(self, observe, *, inputs=None, event_choices=()):
        """Resolve one scalar observation and all input positions once.

        The returned function accepts one exact tuple per tick. Supply
        built-in integers for integer inputs and finite numbers for real
        inputs. With event choices, append a zero-based slot or ``-1``
        for no event. For example, ``step((7, 0))`` supplies one numeric
        input and selects the first event. An ended machine returns the
        final scalar without advancing.

        :param observe: Persistent variable or output to read after each tick.
        :type observe: str
        :param inputs: Every input name exactly once. Defaults to declaration order.
        :type inputs: iterable of str, optional
        :param event_choices: Distinct canonical event paths or model events.
        :type event_choices: iterable
        :return: A callable bound to this session. Closing the session or
            enabling history prevents further calls.
        :rtype: callable
        :raises UnsupportedSimulationFeature: The model
            has no persistent variable, history is enabled, or an input
            needs a stateful provider.
        :raises ValueError: An input, observation or event selection is invalid.
        """
        self._check()
        if "bind_step" not in self.capabilities:
            raise UnsupportedSimulationFeature(
                "bind_step requires history_size=0, numeric constant sources and a persistent variable"
            )
        layout = self._layout
        names = layout.input_names if inputs is None else tuple(inputs)
        if len(names) != len(layout.input_names) or set(names) != set(layout.input_names):
            raise ValueError("inputs must be a permutation of all declared inputs")
        choices = tuple(self._packer.event_index(event) for event in event_choices)
        if len(choices) != len(set(choices)):
            raise ValueError("event_choices must not repeat events")
        return self._session.bind(
            layout.variable_names.index(observe),
            tuple(layout.input_names.index(name) for name in names), choices
        )

    def run_many(self, steps, *, observe=(), record="last", transitions=False):
        """Continue from this session's current position using complete input rows.

        The first failed step stops the segment and leaves the last commit
        available. An interrupt also preserves every completed step.
        Prepack repeated segments with
        :meth:`~pyfcstm.simulate.compiled.factory.CompiledSimulationFactory.pack_steps`.

        :param steps: Complete mappings, simulation steps or a matching packet.
        :type steps: iterable or PackedSteps
        :param observe: Distinct persistent variable names in result order.
        :type observe: iterable of str
        :param record: ``"last"`` for the final values, or ``"steps"`` to
            include per-step columns and Delta flags.
        :type record: str
        :param transitions: Collect ordered committed transitions for each tick.
        :type transitions: bool
        :return: Counts and observations for this segment. A model failure
            is available as ``result.error``.
        :rtype: ~pyfcstm.simulate.compiled.batch.RunResult
        :raises UnsupportedSimulationFeature: History is
            enabled or input providers are not numeric constants.
        :raises BatchInputError: Invalid inputs or observations.
        :raises ValueError: Invalid recording options.
        """
        self._check()
        if not self._fast:
            raise UnsupportedSimulationFeature(
                "run_many requires history_size=0 and numeric constant sources"
            )
        # An iterable may call back into this session during validation. Reserve
        # it before entering user code and revoke any previously bound function.
        try:
            self._advancing = True
            self._session.enable_fast(False)
            self._packing = True
            view = _Observations(self._layout, observe, record, transitions)
            packed = self._packer.steps(self._library, steps)
            self._packing = False
            result = self._session.run_many(packed._packet, *view.args)
            return view.describe(result.item(0))
        finally:
            self._packing = self._advancing = False
            self._session.enable_fast(self._fast)

    def _history(self, snapshot, events):
        if self.history_size == 0:
            return []
        entry = {
            "cycle": snapshot.count,
            "state": "(terminated)" if snapshot.position is None else str(snapshot.position),
            "vars": dict(snapshot.variables), "events": list(events), "delta": snapshot.delta,
        }
        if self._layout.input_names:
            entry["inputs"] = dict(snapshot.inputs)
        history = self.history + [entry]
        return history if self.history_size is None else history[-self.history_size:]

    def cycle(self, events=None, *, trace=False, inputs=None, diagnostics=False) -> CycleResult:
        """Sample input sources and commit one ordinary simulation cycle.

        The first cycle performs cold initialization unless the session
        was created with a hot snapshot. Use short event names here when
        the active state supplies the scope. An input advancement failure
        rolls the model back and requires a new session with fresh sources.

        :param events: One event name or model event, a collection of events,
            or ``None``. Use a sequence to preserve ordering and duplicates.
        :type events: str or ~pyfcstm.model.model.Event or iterable, optional
        :param trace: Request an execution trace when supported.
        :type trace: bool
        :param inputs: Per-cycle overrides for declared input sources.
        :type inputs: mapping, optional
        :param diagnostics: Request transition diagnostics when supported.
        :type diagnostics: bool
        :return: Input, consumed and remaining events, sampled values and Delta
            status. An ended machine returns an empty result.
        :rtype: ~pyfcstm.simulate.runtime.CycleResult
        :raises UnsupportedSimulationFeature: Trace or
            diagnostics were requested. Both require the Python runtime.
        :raises SimulationRuntimeEventError: The model
            cannot resolve an event.
        :raises SimulationRuntimeInputSourceError: An
            input source or override failed.
        :raises SimulationRuntimeExpressionError: A model
            expression failed before commit.
        :raises RuntimeError: This session is closed or already running.
        """
        self._check()
        if trace or diagnostics:
            raise UnsupportedSimulationFeature("Use SimulationRuntime for trace and diagnostics")
        if self.is_error_state or self.is_ended:
            return CycleResult()
        committed = False
        try:
            self._advancing = True
            self._session.enable_fast(False)
            objects, _ = self._normalize_events(events)
            names = tuple(event.path_name for event in objects)
            ids = tuple(self._events[name] for name in names)
            sampled = self._sources.read(self._sources.overrides(inputs))
            row = tuple(sampled[name] for name in self._layout.input_names)
            self._session.begin(row, ids)
            snapshot = self._read()
            if snapshot.delta:
                snapshot = snapshot._replace(position=self._snapshot.position)
            history = self._history(snapshot, names)
            result = CycleResult(
                input_events=names,
                consumed_events=snapshot.consumed,
                unconsumed_events=self._unconsumed_event_names(names, snapshot.consumed),
                delta=snapshot.delta, inputs=sampled,
            )
            self._sources.advance()
            self._snapshot, self.history = snapshot, history
            committed = True
            return result
        finally:
            self._session.finish(committed)
            self._advancing = False
            self._session.enable_fast(self._fast)

    def close(self):
        """Release this session and invalidate its bound callables.

        :return: ``None``. Calling close again has no effect.
        :rtype: None
        :raises RuntimeError: A call is still in progress.
        """
        if not self._closed:
            self._check()
            self._session.close()
            self._library = None
            self._closed = True

    def __enter__(self):
        self._check()
        return self

    def __exit__(self, exc_type, exc, tb):
        self.close()
