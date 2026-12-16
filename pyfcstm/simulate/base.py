"""Public contract for executing a state machine without depending on its engine."""

from abc import ABC, abstractmethod
from typing import Any, FrozenSet, Mapping, Optional, Tuple, Union

import pyfcstm.simulate as _simulate

from ..model import Configuration, State, StateMachine
from ._events import _EventInputs
from .inputs import SimulationRuntimeInputSourceError

_Number = Union[int, float]
_Values = Mapping[str, _Number]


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
    ) -> "_simulate.CycleResult":
        """Return a :class:`~pyfcstm.simulate.runtime.CycleResult` for one logical cycle.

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
        :rtype: ~pyfcstm.simulate.runtime.CycleResult
        :raises SimulationRuntimeEventError: An event does
            not resolve against this model and its active configuration.
        :raises UnsupportedSimulationFeature: The runtime
            cannot provide a requested observation.
        """
