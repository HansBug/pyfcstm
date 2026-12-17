"""Concrete inputs and read-only results for deterministic replay.

:class:`SimulationStep` describes one input frame. :class:`SimulationCase`
groups a startup snapshot, a warm-up prefix and measured steps. Use
:class:`PackedSteps` to continue a live session, or :class:`PackedCases`
to repeat independent experiments. Only the inputs need to be serialized
to reproduce a failure on the same model.
"""

from dataclasses import dataclass, field
from operator import index as integer_index
from types import MappingProxyType
from typing import Mapping, NamedTuple, Optional, Sequence, Tuple

from ...model import Configuration, Event, State


def _freeze(values):
    return None if values is None else MappingProxyType(dict(values))


@dataclass(frozen=True)
class SimulationStep:
    """One complete input frame and its ordered, possibly repeated events.

    :param inputs: Numeric value for every declared input, copied on construction.
        Use an empty mapping for a model without inputs.
    :type inputs: mapping
    :param events: One canonical name or model event, or an ordered sequence.
        Names are resolved against the model when packing the input.
    :type events: str or ~pyfcstm.model.model.Event or iterable
    :raises TypeError: Inputs are not a mapping or events are unordered.

    Reusing an input dictionary does not mutate an earlier frame::

        >>> from pyfcstm.simulate import SimulationStep
        >>> values = {"request": 0}
        >>> row = SimulationStep(values, "Root.Start")
        >>> values["request"] = 1
        >>> row.inputs["request"], row.events
        (0, ('Root.Start',))
    """

    inputs: Mapping
    events: tuple = ()

    def __post_init__(self):
        if type(self.inputs) is not dict and not isinstance(self.inputs, Mapping):
            raise TypeError("A step requires an input mapping")
        events = self.events
        if type(events) is not tuple:
            if isinstance(events, (str, Event)):
                events = (events,)
            if isinstance(events, (dict, set, frozenset)):
                raise TypeError("Events must be ordered")
            object.__setattr__(self, "events", tuple(events))
        object.__setattr__(self, "inputs", MappingProxyType(dict(self.inputs)))


def _steps(rows):
    return tuple(row if isinstance(row, SimulationStep) else SimulationStep(row) for row in rows)


@dataclass(frozen=True, init=False)
class SimulationCase:
    """A concrete startup request, optional warm-up prefix and test segment.

    :param steps: Complete input mappings or :class:`SimulationStep` objects.
    :type steps: iterable
    :param prefix: Warm-up rows run before the measured segment. They
        contribute to the state and have their own committed count.
    :type prefix: iterable
    :param initial_state: Hot start path, state or parallel configuration.
        Omit it to start before the root initialization transition.
    :type initial_state: str or tuple or State or Configuration, optional
    :param initial_vars: Persistent variable overrides. A hot start
        requires a complete mapping, even when it is empty.
    :type initial_vars: mapping, optional
    :param parameters: Parameter overrides. Supply every declared
        parameter for a hot start.
    :type parameters: mapping, optional

    Round-trip the concrete case without loading a driver::

        >>> import json
        >>> from pyfcstm.simulate import SimulationCase
        >>> case = SimulationCase([{"request": 1}], prefix=[{"request": 0}])
        >>> SimulationCase.from_dict(json.loads(json.dumps(case.to_dict()))) == case
        True
    """

    steps: Tuple[SimulationStep, ...]
    prefix: Tuple[SimulationStep, ...]
    initial_state: object
    initial_vars: Optional[Mapping]
    parameters: Optional[Mapping]

    def __init__(self, steps, *, prefix=(), initial_state=None, initial_vars=None, parameters=None):
        object.__setattr__(self, "steps", _steps(steps))
        object.__setattr__(self, "prefix", _steps(prefix))
        object.__setattr__(self, "initial_state", initial_state)
        object.__setattr__(self, "initial_vars", _freeze(initial_vars))
        object.__setattr__(self, "parameters", _freeze(parameters))

    def to_dict(self):
        """Export the concrete inputs and positions for JSON serialization.

        :return: Copied input mappings and startup values with model events
            and positions expressed as paths.
        :rtype: dict
        """
        def rows(items):
            return [
                {"inputs": dict(row.inputs),
                 "events": [e.path_name if isinstance(e, Event) else e for e in row.events]}
                for row in items
            ]

        position = self.initial_state
        if isinstance(position, State):
            position = position.path
        if isinstance(position, tuple):
            position = ".".join(position)
        if isinstance(position, Configuration):
            position = str(position)
        return {
            "steps": rows(self.steps), "prefix": rows(self.prefix), "initial_state": position,
            "initial_vars": None if self.initial_vars is None else dict(self.initial_vars),
            "parameters": None if self.parameters is None else dict(self.parameters),
        }

    @classmethod
    def from_dict(cls, data):
        """Reconstruct a case for replay on the same model.

        :param data: A mapping with the fields produced by :meth:`to_dict`.
        :type data: mapping
        :return: Concrete case. Packing validates it against the selected model.
        :rtype: SimulationCase
        :raises KeyError: A required case field is missing.
        """
        return cls(
            [SimulationStep(**step) for step in data["steps"]],
            prefix=[SimulationStep(**step) for step in data["prefix"]],
            initial_state=data["initial_state"], initial_vars=data["initial_vars"],
            parameters=data["parameters"],
        )


@dataclass(frozen=True)
class PackedSteps:
    """Read-only input for continuous replay on a matching model.

    Use :meth:`~pyfcstm.simulate.compiled.factory.CompiledSimulationFactory.pack_steps`.
    Applying the packet again continues from the session's new position.
    ``len(packet)`` counts input rows.
    """

    model_key: str
    _length: int
    _packet: object = field(repr=False)

    def __len__(self):
        return self._length


@dataclass(frozen=True)
class PackedCases:
    """Independent cases and model-specific typed input buffers.

    Use :meth:`~pyfcstm.simulate.compiled.factory.CompiledSimulationFactory.pack_cases`.
    ``len(packet)`` counts cases. Retrieve a single failing input with
    :meth:`case`, even after closing the factory.
    """

    model_key: str
    _cases: tuple = field(repr=False)
    _packet: object = field(repr=False)

    def __len__(self):
        return len(self._cases)

    def case(self, index):
        """Recover one concrete case for saving or individual replay.

        :param index: Position in the original batch. Negative indices count
            from the end.
        :type index: int
        :return: The selected case, including its prefix and initialization.
        :rtype: SimulationCase
        :raises IndexError: The position is outside the batch.
        """
        return self._cases[integer_index(index)]


class RunError(NamedTuple):
    """Location and cause of the first model failure in a run.

    :ivar case_index: Zero-based input index, or ``None`` for a continuous run.
    :ivar phase: ``"init"``, ``"prefix"`` or ``"steps"``.
    :ivar step_index: Zero-based index within the phase, or ``None`` at startup.
    :ivar kind: Failure category, such as ``"division_by_zero"``.
    :ivar message: Diagnostic copied from the model before its next reset.
    """

    case_index: Optional[int]
    phase: str
    step_index: Optional[int]
    kind: str
    message: str


class CommittedTransition(NamedTuple):
    """A committed transition within one model.

    :ivar transition_id: Model-specific transition index.
    :ivar event_id: Triggering event index, or ``None`` for an automatic transition.
    :ivar event: Canonical triggering event path, or ``None``.
    """

    transition_id: int
    event_id: Optional[int]
    event: Optional[str]


@dataclass(frozen=True)
class RunResult:
    """Committed work and observations for one case or continuous segment.

    :ivar status: ``"completed"``, ``"ended"``, ``"error"`` or ``"not_run"``.
    :ivar prefix_committed: Number of committed warm-up ticks.
    :ivar committed: Number of committed test ticks, excluding the prefix.
    :ivar last: Selected values at the last commit or initial position.
        ``None`` when the case did not start or initialization failed.
    :ivar columns: Read-only observations per test tick for ``record="steps"``.
    :ivar delta_flags: Delta indicators aligned with recorded test ticks.
    :ivar prefix_transitions: Ordered transitions per prefix tick if requested.
    :ivar transitions: Ordered transitions per test tick if requested.
    :ivar error: First :class:`RunError`, or ``None``.
    """

    status: str
    prefix_committed: int
    committed: int
    last: Optional[Mapping]
    columns: Mapping
    delta_flags: Sequence[bool]
    prefix_transitions: tuple
    transitions: tuple
    error: Optional[RunError]


@dataclass(frozen=True)
class BatchResult(Sequence):
    """Input-order sequence of :class:`RunResult` objects.

    Indexing materializes just one result. Slicing returns a tuple. To
    locate a failure without materializing each row, inspect
    :attr:`first_error` and pass its case index to :meth:`PackedCases.case`.
    """

    _size: int
    _view: object
    _raw: object = field(repr=False)

    def __len__(self):
        return self._size

    def __getitem__(self, index):
        if isinstance(index, slice):
            return tuple(self[i] for i in range(*index.indices(self._size)))
        i = integer_index(index)
        if i < 0:
            i += self._size
        return self._view.describe(self._raw.item(i), i)

    @property
    def first_error(self):
        """The earliest execution error, or None when all inputs succeeded."""
        index = self._raw.first_error
        return None if index < 0 else self[index].error
