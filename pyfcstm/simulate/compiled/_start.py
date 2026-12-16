"""Common preparation of cold and hot start requests for a generated model."""

from typing import NamedTuple

from ...model import Configuration, State
from ...model.configuration import _lookup
from ...semantics.concrete import normalize_persistent
from ...semantics.errors import WritebackError
from ..inputs import _number
from ..runtime import SimulationRuntime, _expression_error


class Start(NamedTuple):
    """The optional position and declaration-ordered values, None for omitted defaults."""

    position: object
    variables: tuple
    parameters: tuple


def _position(model, start):
    if isinstance(start, Configuration):
        if start._model is not model:
            raise ValueError("Provided Configuration does not belong to this state machine")
        return str(start)
    if isinstance(start, str) and "{" in start:
        return str(Configuration.parse(model, start, mode="transient"))
    if isinstance(start, State):
        if _lookup(model, start.path) is not start:
            raise ValueError("Provided State does not belong to this state machine")
        state = start
    elif isinstance(start, (str, tuple)):
        state = _lookup(model, start)
        if not isinstance(state, State):
            raise ValueError("The supplied path names a region")
    else:
        raise TypeError("initial_state must be a path, State or Configuration")
    position = SimulationRuntime._position_of_state(state)
    return str(Configuration(model, position, "transient"))


def _overrides(name, values, names, types, hot):
    supplied = {} if values is None else dict(values)
    unknown = supplied.keys() - set(names)
    if unknown:
        raise ValueError(f"Unknown {name} entries: {list(unknown)!r}")
    if hot and supplied.keys() != set(names):
        if name == "initial_vars":
            raise ValueError(f"initial_vars must provide all variables. Missing: {sorted(set(names) - supplied.keys())}")
        raise ValueError("Hot start requires all parameters")
    result = []
    for key, kind in zip(names, types):
        if key not in supplied:
            result.append(None)
        elif name == "parameters":
            result.append(_number(supplied[key], kind))
        else:
            try:
                result.append(normalize_persistent(key, kind, supplied[key], f"initial_vars[{key!r}]"))
            except WritebackError as error:
                # WritebackError: normalize_persistent rejected a supplied value or type.
                raise _expression_error(str(error), error.kind) from None
    return tuple(result)


def start_options(model, layout, initial_state, initial_vars, parameters) -> Start:
    """Validate the whole hot snapshot before a session can be allocated."""
    hot = initial_state is not None
    params = _overrides("parameters", parameters, layout.parameter_names, layout.parameter_types, hot)
    if hot and initial_vars is None:
        raise ValueError("initial_vars must be provided when initial_state is specified")
    values = _overrides("initial_vars", initial_vars, layout.variable_names, layout.variable_types, hot)
    return Start(_position(model, initial_state) if hot else None, values, params)
