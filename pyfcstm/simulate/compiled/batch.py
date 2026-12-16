"""Explicit inputs and read-only native replay results."""

from dataclasses import dataclass, field
from operator import index as integer_index
from types import MappingProxyType
from typing import Mapping, NamedTuple, Optional, Sequence, Tuple

from ...model import Configuration, Event, State
from .._events import _EventInputs
from ..inputs import _number
from ._start import start_options
from .errors import BatchInputError, _EXPRESSIONS


def _freeze(values):
    return None if values is None else MappingProxyType(dict(values))


@dataclass(frozen=True)
class SimulationStep:
    """One complete input frame and its ordered, possibly repeated events."""

    inputs: Mapping
    events: tuple = ()

    def __post_init__(self):
        if not isinstance(self.inputs, Mapping):
            raise TypeError("A step requires an input mapping")
        events = self.events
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
    """A concrete startup request, optional warm-up prefix and test segment."""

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
        """Export the concrete inputs and positions as JSON-compatible data."""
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
        """Reconstruct a case for replay on another instance of the same model."""
        return cls(
            [SimulationStep(**step) for step in data["steps"]],
            prefix=[SimulationStep(**step) for step in data["prefix"]],
            initial_state=data["initial_state"], initial_vars=data["initial_vars"],
            parameters=data["parameters"],
        )


@dataclass(frozen=True)
class PackedSteps:
    """Immutable native input buffer for a continuous run."""

    model_key: str
    _length: int
    _packet: object = field(repr=False)

    def __len__(self):
        return self._length


@dataclass(frozen=True)
class PackedCases:
    """Concrete, replayable case boundaries and model-specific typed buffers."""

    model_key: str
    _cases: tuple = field(repr=False)
    _packet: object = field(repr=False)

    def __len__(self):
        return len(self._cases)

    def case(self, index):
        """Recover the concrete case without contacting an input source."""
        return self._cases[integer_index(index)]


class RunError(NamedTuple):
    """Zero-based position of a rejected initialization, prefix or test step."""

    case_index: Optional[int]
    phase: str
    step_index: Optional[int]
    kind: str
    message: str


class CommittedTransition(NamedTuple):
    """A transition ID in this model, plus its triggering event when present."""

    transition_id: int
    event_id: Optional[int]
    event: Optional[str]


@dataclass(frozen=True)
class RunResult:
    """Committed prefix and segment lengths, observations and any first failure."""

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
    """Input-order result sequence. Indexing materializes just one result."""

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


def _check_width(values):
    for value in values:
        if isinstance(value, int) and not -(1 << 63) <= value < (1 << 63):
            raise OverflowError("Integer input outside signed 64-bit range")


def _items(values, case_index, phase):
    try:
        return enumerate(values)
    except TypeError as error:
        # TypeError: enumerate cannot iterate a scalar or None.
        raise BatchInputError(case_index, phase, None, str(error)) from error


def _case(index, value):
    if isinstance(value, SimulationCase):
        return value
    steps = []
    for i, row in _items(value, index, "steps"):
        try:
            steps.append(row if isinstance(row, SimulationStep) else SimulationStep(row))
        except (TypeError, ValueError) as error:
            # TypeError or ValueError: an input mapping cannot be copied into a step.
            raise BatchInputError(index, "steps", i, str(error)) from error
    return SimulationCase(steps)


class _Packer(_EventInputs):
    """Resolve canonical names and validate every row before executing a batch."""

    def __init__(self, model, layout):
        self.state_machine = model
        self.layout = layout
        self.events = {name: index for index, name in enumerate(layout.events)}

    def event_index(self, event):
        if isinstance(event, Event):
            event = self._resolve_model_event(event).path_name
        if not isinstance(event, str) or event not in self.events:
            raise ValueError("Use canonical event paths or model events, or use cycle for short names")
        return self.events[event]

    def _rows(self, rows, case_index, phase, frames):
        names, types = self.layout.input_names, self.layout.input_types
        expected = set(names)
        for i, row in _items(rows, case_index, phase):
            cached = frames.get(id(row))
            if cached is not None:
                yield cached[1]
                continue
            try:
                step = row if isinstance(row, SimulationStep) else SimulationStep(row)
                if step.inputs.keys() != expected:
                    raise ValueError(f"Expected exactly the input columns {names!r}")
                values = tuple(_number(step.inputs[k], kind) for k, kind in zip(names, types))
                _check_width(values)
                events = tuple(self.event_index(event) for event in step.events)
                record = (values, events)
                # Repeated immutable steps are common in long prefixes and
                # discrete controls. Keep the row alive to prevent id reuse.
                # Bound retention for generators and never memoize a mapping
                # that may be changed and yielded again by its producer.
                if (len(frames) < 256 and type(row) is SimulationStep
                        and all(type(v) in (int, float) for v in step.inputs.values())
                        and all(type(event) is str for event in step.events)):
                    frames[id(row)] = (row, record)
                yield record
            except (TypeError, ValueError, OverflowError) as error:
                # Invalid row structure or value (TypeError, ValueError), or int64 overflow.
                raise BatchInputError(case_index, phase, i, str(error)) from error

    def steps(self, library, steps):
        if isinstance(steps, PackedSteps):
            self._check_key(steps)
            return steps
        rows = tuple(self._rows(steps, None, "steps", {}))
        return PackedSteps(self.layout.key, len(rows), library.pack(((None, 0, rows),), False))

    def _check_key(self, packed):
        if packed.model_key != self.layout.key:
            raise BatchInputError(None, "init", None, "Input packet belongs to another model")

    def cases(self, library, cases):
        if isinstance(cases, PackedCases):
            self._check_key(cases)
            return cases
        frames = {}
        records = []
        concrete = []
        for i, item in _items(cases, None, "init"):
            case = _case(i, item)
            try:
                start = start_options(self.state_machine, self.layout, case.initial_state,
                                      case.initial_vars, case.parameters)
                _check_width(start.variables + start.parameters)
            except (TypeError, ValueError, OverflowError) as error:
                # Case shape, invalid start or declared type, or a value outside int64.
                raise BatchInputError(i, "init", None, str(error)) from error
            prefix = tuple(self._rows(case.prefix, i, "prefix", frames))
            steps = tuple(self._rows(case.steps, i, "steps", frames))
            records.append((start, len(prefix), prefix + steps))
            concrete.append(case)
        return PackedCases(self.layout.key, tuple(concrete), library.pack(tuple(records), True))


_STATUSES = ("not_run", "completed", "ended", "error")
_PHASES = ("init", "prefix", "steps")
_KERNEL_FAILURES = {0: "initialization", 1: "loop", 2: "step_limit", 3: "depth_limit",
                    4: "capacity", 5: "execution"}


class _Observations:
    """Store resolved observation columns independently of the factory or DLL."""

    def __init__(self, layout, observe, record, transitions, on_error="continue"):
        try:
            self.names = tuple(observe)
            indices = tuple(layout.variable_names.index(name) for name in self.names)
        except (TypeError, ValueError) as error:
            # TypeError: non-iterable selection. ValueError: unknown observation name.
            raise BatchInputError(None, "init", None, str(error)) from error
        if len(set(indices)) != len(indices):
            raise BatchInputError(None, "init", None, "Duplicate observation columns")
        if record not in ("last", "steps") or type(transitions) is not bool:
            raise ValueError("Expected record='last' or 'steps' and boolean transitions")
        if on_error not in ("continue", "stop"):
            raise ValueError("on_error must be 'continue' or 'stop'")
        self.args = (indices, record == "steps", transitions, on_error == "stop")
        self.formats = tuple("q" if layout.variable_types[i] == "int" else "d" for i in indices)
        self.events = layout.events

    def _taken(self, tid, eid):
        if eid < 0:
            return CommittedTransition(tid, None, None)
        return CommittedTransition(tid, eid, self.events[eid])

    def describe(self, item, index=None):
        status, prefix, count, last, data, deltas, trace, phase, code, message = item
        failure = None
        if message is not None:
            kind = _EXPRESSIONS[code][0] if code in _EXPRESSIONS else _KERNEL_FAILURES[code]
            failure = RunError(index, _PHASES[phase], (None, prefix, count)[phase], kind, message)
        columns = {}
        if data is not None:
            columns = {name: memoryview(values).cast(kind) for name, values, kind
                       in zip(self.names, data, self.formats)}
        rows = tuple(tuple(self._taken(*pair) for pair in row) for row in trace or ())
        return RunResult(
            _STATUSES[status], prefix, count,
            None if last is None else MappingProxyType(dict(zip(self.names, last))),
            MappingProxyType(columns), memoryview(deltas).cast("?") if data is not None else (),
            rows[:prefix], rows[prefix:], failure
        )
