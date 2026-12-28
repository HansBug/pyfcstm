"""Extract one common equality key, including packed and latched protocol fields."""

from pyfcstm.model.expr import BinaryOp, Integer, UnaryOp, Variable
from pyfcstm.render.c_runtime import readonly_value_identifier
from pyfcstm.utils import to_c_identifier

from .indexed import guard_body
from .intervals import conjunction
from .layout import Unsupported, require


def literal(x):
    if isinstance(x, Integer):
        return x.value
    if isinstance(x, UnaryOp) and x.op in ("-", "+") and isinstance(x.x, Integer):
        return -x.x.value if x.op == "-" else x.x.value
    return None


def key(machine_layout, x):
    op = None
    operand = None
    if (
        isinstance(x, BinaryOp)
        and x.op in ("&", "%")
        and isinstance(x.y, Integer)
        and 0 < x.y.value <= 2147483647
    ):
        op = x.op
        operand = x.y.value
        x = x.x
    if (
        not isinstance(x, Variable)
        or x.name not in machine_layout.model.defines
        or machine_layout.model.defines[x.name].type != "int"
    ):
        return None
    if x.name in machine_layout.model.inputs:
        source = "input"
    elif x.name in machine_layout.model.parameters:
        source = "param"
    elif x.name in machine_layout.model.persistent_variables:
        source = "value"
    else:
        return None
    return source, x.name, op, operand


def expression(spec, language):
    source, name, op, operand = spec
    if language == "c":
        text = (
            "scope->" + to_c_identifier(name)
            if source == "value"
            else f"@M@_get_{source}_{readonly_value_identifier(name)}(machine)"
        )
        if op == "%":
            return f"@P@floormod_i64({text}, {operand})"
    else:
        require(name.isidentifier(), "irregular Python field")
        text = (
            f"values[{name!r}]" if source == "value" else f"self.get_{source}_{name}()"
        )
    return f"({text} {op} {operand})" if op else text


def select(machine_layout, paths, language):
    require(12 <= len(paths) <= 4096, "key cardinality")
    rows = []
    for p in paths:
        require(p.trigger < 0 and p.intermediate < 0, "not a key-only row")
        if language == "c":
            guard_body(machine_layout, p.guard)
        items = {}
        for part in conjunction(p.guard):
            if not isinstance(part, BinaryOp) or part.op != "==":
                continue
            test = key(machine_layout, part.x)
            value = literal(part.y)
            if test is None:
                test = key(machine_layout, part.y)
                value = literal(part.x)
            if (
                test is not None
                and value is not None
                and -1000000000 <= value <= 1000000000
            ):
                items[test] = value
        require(items, "no simple equality predicate")
        rows.append(items)
    common = set.intersection(*(set(row) for row in rows))
    require(common, "inconsistent equality keys")
    selected = max(
        sorted(common, key=repr), key=lambda name: len({r[name] for r in rows})
    )
    values = [r[selected] for r in rows]
    require(len(set(values)) >= 4, "indistinguishable equality keys")
    # Preserve the full predicate at the reduced set of eligible rows. In
    # particular a duplicate code can have a distinct quality or availability test.
    return expression(selected, language), values


def python_rows(machine_layout, state):
    from .indexed import Path

    paths = [Path(0, -1, t.guard, (), 0) for t in state.transitions_from]
    try:
        expr, values = select(machine_layout, paths, "python")
    except Unsupported:
        # A key is optional for a generic ordered threshold or interval scan.
        return None
    cells = {}
    for i, value in enumerate(values):
        cells.setdefault(value, []).append(i)
    return ("computed-map", {x: tuple(y) for x, y in cells.items()}, expr, None)
