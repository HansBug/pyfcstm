"""Public contract for executing a state machine without depending on its engine."""

import types
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Any, FrozenSet, Mapping, Optional, Tuple, Union

import pyfcstm.simulate as _simulate

from ..model import Configuration, State, StateMachine
from ..model.configuration import _Position, _RegionInit
from ..model.region import Region
from .diagnostics import CycleDiagnostics
from ._events import _EventInputs
from .inputs import SimulationRuntimeInputSourceError

_Number = Union[int, float]
_Values = Mapping[str, _Number]


class SimulationRuntimeDfsError(RuntimeError):
    """
    Raised when validation finds a closed loop or exceeds safety limits.

    This exception indicates that the state machine contains an invalid
    unbounded execution chain that prevents the runtime from reaching a
    stable stoppable state. The runtime enforces two safety limits during
    speculative validation:

    1. **Step Limit**: Maximum 1000 speculative steps per validation attempt
    2. **Depth Limit**: Maximum 64 structural stack frames

    When either limit is exceeded, validation aborts and raises this exception
    to prevent infinite loops or stack overflow. A repeated execution signature
    on one search path is pruned; if no candidate can reach a stoppable state or
    termination and a cyclic path was found, this exception also reports that
    path. Candidates with a valid alternative remain executable.

    **Why This Happens**:

    This error typically occurs when a state machine has:

    * Composite states with no valid initial transitions
    * Chains of pseudo states that never reach a stoppable state
    * Circular dependencies between exit transitions and parent continuations
    * Guard conditions that create infinite validation loops

    **Error Prevention**:

    To avoid this error, ensure your state machine:

    * Every composite state has at least one unconditional initial transition
    * Pseudo state chains eventually reach a stoppable leaf state
    * Exit transitions lead to valid parent continuations
    * Guard conditions don't create circular validation dependencies

    Example of problematic state machine::

        >>> from pyfcstm.dsl import parse_with_grammar_entry
        >>> from pyfcstm.model import parse_dsl_node_to_state_machine
        >>> from pyfcstm.simulate import SimulationRuntime
        >>> dsl_code = '''
        ... state Root {
        ...     state A {
        ...         [*] -> B : if [false];  # Always blocked
        ...         pseudo state B;
        ...     }
        ...     [*] -> A;
        ... }
        ... '''
        >>> ast = parse_with_grammar_entry(dsl_code, 'state_machine_dsl')
        >>> sm = parse_dsl_node_to_state_machine(ast)
        >>> runtime = SimulationRuntime(sm)
        >>> result = runtime.cycle()
        >>> result.delta  # no stoppable successor was committed
        True

    .. note::
       This exception is raised during validation, not during normal execution.
       If you encounter this error, review your state machine definition for
       unbounded execution chains or missing stoppable states.
    """

    pass


class SimulationRuntimeTerminalStateError(IndexError):
    """
    Raised when an active-state query is unavailable after termination.

    The exception is emitted by active-stack queries such as
    :attr:`SimulationRuntime.current_state` when the runtime has naturally
    ended and no active state remains. It subclasses :class:`IndexError` for
    compatibility with callers that previously caught the generic exception,
    while giving new callers a simulator-owned terminal-state diagnostic to
    catch directly.

    Example::

        >>> err = SimulationRuntimeTerminalStateError("runtime has ended")
        >>> isinstance(err, IndexError)
        True
    """


class SimulationRuntimeEventError(ValueError):
    """
    Raised when a user-supplied cycle event input is invalid.

    This exception is intentionally narrower than ``LookupError`` so CLI
    callers can report invalid event input without also swallowing internal
    ``KeyError`` / ``IndexError`` defects from runtime or model state. It is
    used both for event paths that cannot be resolved and for unsupported
    public ``cycle(events=...)`` input shapes.

    Example::

        >>> from pyfcstm.simulate import SimulationRuntimeEventError
        >>> err = SimulationRuntimeEventError("Unsupported event input")
        >>> "event" in str(err)
        True
    """


@dataclass(frozen=True)
class CycleResult:
    """
    Immutable result returned by one :meth:`SimulationRuntime.cycle` call.

    The result keeps the historical ``None`` return semantics in
    :attr:`value` while exposing event-accounting metadata for the same cycle.
    Event fields use resolved :attr:`pyfcstm.model.Event.path_name` strings so
    callers can compare canonical event identities instead of user-supplied
    relative paths.

    :param value: Legacy cycle return value, currently always ``None``.
    :type value: typing.Any
    :param input_events: Canonical event paths supplied for this cycle, in
        normalized input order.
    :type input_events: Tuple[str, ...]
    :param consumed_events: Canonical event paths for evented transitions that
        executed during this cycle, in execution order. A path appears once per
        executed transition, so one event that moves several regions of a model
        is listed once for each of them.
    :type consumed_events: Tuple[str, ...]
    :param unconsumed_events: Canonical input event paths that did not
        correspond to an executed evented transition.
    :type unconsumed_events: Tuple[str, ...]
    :param delta: Whether this cycle was a successful no-progress Delta step.
    :type delta: bool
    :param trace: Committed execution observations when ``cycle(trace=True)``
        was requested. Empty when disabled, on Delta, or on an ignored call.
        Failed cycles raise without returning a partial trace.
    :type trace: Tuple[ExecutionTraceEntry, ...]
    :param diagnostics: Detached candidate evidence, or ``None`` when disabled.
    :type diagnostics: Optional[CycleDiagnostics]

    Example::

        >>> result = CycleResult(
        ...     input_events=("Root.A.Go", "Root.A.Noise"),
        ...     consumed_events=("Root.A.Go",),
        ...     unconsumed_events=("Root.A.Noise",),
        ... )
        >>> result.value is None
        True
        >>> result.consumed_events
        ('Root.A.Go',)
        >>> result.delta
        False
    """

    value: Any = None
    input_events: Tuple[str, ...] = ()
    consumed_events: Tuple[str, ...] = ()
    unconsumed_events: Tuple[str, ...] = ()
    delta: bool = False
    #: Ordered committed observations from a call with trace=True.
    trace: Tuple["_simulate.ExecutionTraceEntry", ...] = field(default=(), repr=False)
    inputs: Mapping[str, Union[int, float]] = field(default_factory=dict, repr=False)

    #: Candidate evidence when cycle(diagnostics=True) was requested.
    diagnostics: Optional[CycleDiagnostics] = field(default=None, repr=False)

    def __post_init__(self) -> None:
        """Detach the per-cycle input vector from caller-owned mappings."""
        object.__setattr__(self, "inputs", types.MappingProxyType(dict(self.inputs)))


class SimulationRuntimeExpressionError(ValueError, ArithmeticError):
    """
    Raised when a DSL guard, action expression or writeback fails during execution.

    The class keeps legacy ``ValueError`` / ``ArithmeticError`` catch
    compatibility while giving command-line callers a precise exception to
    handle without swallowing abstract-handler or internal runtime defects.

    :ivar kind: Runtime error kind from the operator catalog, such as
        ``"division_by_zero"`` or ``"writeback_non_integral"``, or ``None``
        when unknown.
    :vartype kind: Optional[str]
    """

    kind: Optional[str] = None


def _expression_error(message: str, kind: Optional[str]) -> SimulationRuntimeExpressionError:
    error = SimulationRuntimeExpressionError(message)
    error.kind = kind
    return error


def _position_of_state(state: State) -> _Position:
    """
    Position tree that holds one state and lets everything else wait.

    :param state: State to hold; it may sit inside any number of regions.
    :type state: pyfcstm.model.model.State
    :return: Tree whose root is the outermost owner on the way to ``state``
        (or ``state`` itself when it sits in no region), with the regions on
        the way holding their branch and every other region waiting.
    :rtype: pyfcstm.model.configuration._Position
    """
    waiting = lambda owner: tuple(  # noqa: E731
        (name, _RegionInit.PENDING) for name in owner.regions
    )
    node = _Position(state.path, waiting(state))
    scope = state
    while scope is not None:
        if isinstance(scope, Region):
            owner = scope.parent
            node = _Position(
                owner.path,
                tuple(
                    (name, node if name == scope.name else _RegionInit.PENDING)
                    for name in owner.regions
                ),
            )
        scope = scope.parent
    return node

class SimulationRuntimeBase(_EventInputs, ABC):
    """Advance one model and expose its most recently committed state.

    State attributes are read-only from a consumer's point of view. Implementations
    may store them as instance variables or compute them on demand. In particular,
    :attr:`current_state` is a configuration for models with parallel regions.
    Check :attr:`capabilities` before requesting optional observations or bindings.
    """

    state_machine: StateMachine
    vars: _Values
    parameters: _Values
    control_variables: _Values
    outputs: _Values
    last_inputs: Optional[_Values]
    configuration: Configuration
    current_state: Union[State, Configuration]
    cycle_count: int
    is_ended: bool
    is_error_state: bool
    error_info: Optional[Tuple[str, Exception]]
    input_source_error: Optional[SimulationRuntimeInputSourceError]
    capabilities: FrozenSet[str]

    @abstractmethod
    def cycle(
        self,
        events: Any = None,
        *,
        trace: bool = False,
        inputs: Optional[_Values] = None,
        diagnostics: bool = False,
    ) -> CycleResult:
        """Return a :class:`~pyfcstm.simulate.base.CycleResult` for one logical cycle.

        Implementations validate supported options before reading input sources.
        A successful cycle includes a Delta or the step that terminates the machine.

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
        :rtype: ~pyfcstm.simulate.base.CycleResult
        :raises SimulationRuntimeEventError: An event does
            not resolve against this model and its active configuration.
        :raises UnsupportedSimulationFeature: The runtime
            cannot provide a requested observation.
        """
