"""Resolve observation options and decode driver results on demand."""

from types import MappingProxyType

from .batch import CommittedTransition, RunError, RunResult
from .errors import BatchInputError, _FAILURES

_STATUSES = ("not_run", "completed", "ended", "error")
_PHASES = ("init", "prefix", "steps")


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
            kind = _FAILURES[code][0]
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
