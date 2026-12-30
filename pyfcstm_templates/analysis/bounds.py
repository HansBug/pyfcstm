"""Prove order and key bounds before selecting an input index."""

from bisect import bisect_left

from pyfcstm.model.expr import BinaryOp, Integer, Variable
from pyfcstm.render.c_runtime import readonly_value_identifier

from .classify import guard_body
from .layout import require


def conjunction(expr):
    if isinstance(expr, BinaryOp) and expr.op == "&&":
        yield from conjunction(expr.x)
        yield from conjunction(expr.y)
    else:
        yield expr


def bounds(machine_layout, p):
    guard_body(machine_layout, p.guard)
    keys = {}
    count = 0
    for expr in conjunction(p.guard):
        count += 1
        if (
            not isinstance(expr, BinaryOp)
            or not isinstance(expr.x, Variable)
            or not isinstance(expr.y, Integer)
        ):
            continue
        key = expr.x.name
        value = expr.y.value
        if (
            key not in machine_layout.model.inputs
            or machine_layout.model.inputs[key].type != "int"
            or not 0 <= value < 2147483000
        ):
            continue
        op = expr.op
        if op not in ("==", ">", ">=", "<", "<="):
            continue
        x = keys.setdefault(key, [None, None, 0])
        x[2] += 1
        if op in ("==", ">", ">="):
            lo = value + int(op == ">")
            x[0] = lo if x[0] is None else max(lo, x[0])
        if op in ("==", "<", "<="):
            hi = value + int(op != "<")
            x[1] = hi if x[1] is None else min(hi, x[1])
    return {k: (a, b, n == count) for k, (a, b, n) in keys.items()}


def column(rows, name):
    limits = [row.get(name, (None, None, False)) for row in rows]
    cuts = sorted({p for a, b, _ in limits for p in (a, b) if p is not None})
    if len(cuts) < 2:
        return None
    # Intervals cover cells, not integers. Unrelated guards remain in every
    # cell. A complete, statically true guard masks all subsequent candidates.
    cells = [[] for _ in range(len(cuts) + 1)]
    assigned = [False] * len(cells)
    size = 0
    filled = 0
    universal = 0
    for k, (a, b, exact) in enumerate(limits):
        start = 0 if a is None else bisect_left(cuts, a) + 1
        end = len(cells) if b is None else bisect_left(cuts, b) + 1
        if start == 0 and end == len(cells) and not exact:
            universal += 1
            if universal > 128:
                return None
        for i in range(start, end):
            if not assigned[i]:
                cells[i].append(k)
                size += 1
                if exact:
                    assigned[i] = True
                    filled += 1
        if size - universal * (len(cells) - filled) > min(48000, len(rows) * 40):
            return None
        if filled == len(cells):
            break
    peak = max(map(len, cells))
    if peak > max(6, min(128, len(rows) // 2)):
        return None
    return (peak, size, len(cuts)), cuts, cells


def symbol(machine_layout, x):
    require(
        isinstance(x, Variable)
        and x.name in machine_layout.model.defines
        and machine_layout.model.defines[x.name].type == "int",
        "non-integer threshold",
    )
    if x.name in machine_layout.model.inputs:
        return "@M@_get_input_" + readonly_value_identifier(x.name) + "(machine)"
    require(x.name in machine_layout.model.parameters, "mutable threshold")
    return "@M@_get_param_" + readonly_value_identifier(x.name) + "(machine)"


def _parse_limit(machine_layout, g, primary):
    require(
        isinstance(g, BinaryOp)
        and (g.op in ("<", "<=") if primary else g.op in (">", ">=")),
        "unrecognized limit",
    )
    x = g.x
    offset = None
    value = g.y
    if isinstance(x, BinaryOp):
        require(x.op == "-" and isinstance(value, Integer), "nonlinear threshold")
        # Treat x - base < limit as x < base + limit. The selection code
        # tests the sign first and subtracts in the unsigned domain, so it
        # never has to evaluate either potentially overflowing signed form.
        measured = symbol(machine_layout, x.x)
        offset = symbol(machine_layout, x.y)
    else:
        measured = symbol(machine_layout, x)
    if isinstance(value, BinaryOp):
        require(value.op == "+" and not isinstance(x, BinaryOp), "unrecognized offset")
        a, b = value.x, value.y
        if isinstance(a, Integer):
            a, b = b, a
        offset = symbol(machine_layout, a)
        value = b
    require(
        isinstance(value, Integer) and 0 <= value.value < 2_000_000_000, "limit literal"
    )
    return (measured, offset, g.op), value.value


def limits(machine_layout, paths):
    parsed = []
    for p in paths:
        require(p.trigger < 0 and p.intermediate < 0, "event polling order")
        guard_body(machine_layout, p.guard)
        terms = list(conjunction(p.guard))
        require(1 <= len(terms) <= 2, "guard arity")
        parsed.append(
            [_parse_limit(machine_layout, g, i == 0) for i, g in enumerate(terms)]
        )
    pattern = {tuple(row[0] for row in seq) for seq in parsed}
    require(len(pattern) == 1, "different samples")
    kinds = pattern.pop()
    cuts = [seq[0][1] for seq in parsed]
    require(
        len(cuts) >= 12 and all(a < b for a, b in zip(cuts, cuts[1:])),
        "unordered thresholds",
    )
    return kinds, cuts, ([seq[1][1] for seq in parsed] if len(kinds) > 1 else None)


def jumps(values):
    # A failed lower bound excludes all later bounds at least as restrictive.
    # Retain the nearest strictly smaller value in the original declaration order.
    stack = []
    n = len(values)
    links = [n] * n
    depth = [0] * (n + 1)
    for i in reversed(range(n)):
        while stack and values[stack[-1]] >= values[i]:
            stack.pop()
        if stack:
            links[i] = stack[-1]
        depth[i] = 1 + depth[links[i]]
        stack.append(i)
    return links, max(depth)
