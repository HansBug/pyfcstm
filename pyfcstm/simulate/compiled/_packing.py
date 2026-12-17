"""Snapshot input cases and resolve typed frames before entering the driver."""

from ...model import Event
from .._events import _EventInputs
from ..inputs import _number
from ._start import start_options
from .batch import PackedCases, PackedSteps, SimulationCase, SimulationStep
from .errors import BatchInputError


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

    def snapshot():
        for i, row in _items(value, index, "steps"):
            try:
                yield row if isinstance(row, SimulationStep) else SimulationStep(row)
            except (TypeError, ValueError) as error:
                # TypeError or ValueError: an input mapping cannot be copied into a step.
                raise BatchInputError(index, "steps", i, str(error)) from error

    return SimulationCase(snapshot())


class _Packer(_EventInputs):
    """Resolve canonical names and validate every row before executing a batch."""

    def __init__(self, model, layout):
        self.state_machine = model
        self.layout = layout
        self._columns = tuple(zip(layout.input_names, layout.input_types))
        self._expected = frozenset(layout.input_names)
        # Reuse only the immutable description of omitted overrides.
        # The driver still initializes the model anew for each case.
        self._default_start = start_options(model, layout, None, None, None)
        self.events = {name: index for index, name in enumerate(layout.events)}

    def event_index(self, event):
        if isinstance(event, Event):
            event = self._resolve_model_event(event).path_name
        if not isinstance(event, str) or event not in self.events:
            raise ValueError("Use canonical event paths or model events, or use cycle for short names")
        return self.events[event]

    def _rows(self, rows, case_index, phase, frames):
        columns = self._columns
        for i, row in _items(rows, case_index, phase):
            cached = frames.get(id(row))
            if cached is not None:
                yield cached[1]
                continue
            try:
                # Continuous packets need no replay object for a plain mapping.
                if type(row) is dict:
                    inputs, events = row.copy(), ()
                else:
                    step = row if isinstance(row, SimulationStep) else SimulationStep(row)
                    inputs, events = step.inputs, step.events
                if inputs.keys() != self._expected:
                    raise ValueError(f"Expected exactly the input columns {self.layout.input_names!r}")
                values = tuple(_number(inputs[k], kind) for k, kind in columns)
                _check_width(values)
                indices = tuple(self.event_index(event) for event in events) if events else ()
                record = (values, indices)
                # Repeated immutable steps are common in long prefixes and
                # discrete controls. Keep the row alive to prevent id reuse.
                # Bound retention for generators and never memoize a mapping
                # that may be changed and yielded again by its producer.
                if (len(frames) < 256 and type(row) is SimulationStep
                        and all(type(v) in (int, float) for v in inputs.values())
                        and all(type(event) is str for event in events)):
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
                if case.initial_state is None and case.initial_vars is None and case.parameters is None:
                    start = self._default_start
                else:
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
