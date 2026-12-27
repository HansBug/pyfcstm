"""Index bounded intersections of pure integer constraints, preserving source order."""

from collections import defaultdict

from pyfcstm.model.expr import BinaryOp, Integer, Variable
from pyfcstm.render.c_runtime import readonly_value_identifier

from .dense import table_integer
from .indexed import group_access, guard_body, require


def conjunction(expr):
    if isinstance(expr, BinaryOp) and expr.op == "&&":
        yield from conjunction(expr.x)
        yield from conjunction(expr.y)
    else:
        yield expr


def bounds(machine_layout, path):
    # Only compare an already sampled integer to small literals. Out-of-range
    # keys never enter the generated table. Every shortlisted guard is rechecked.
    guard_body(machine_layout, path.guard)
    options = defaultdict(lambda: [None, None])
    for expr in conjunction(path.guard):
        if (
            not isinstance(expr, BinaryOp)
            or not isinstance(expr.x, Variable)
            or not isinstance(expr.y, Integer)
        ):
            continue
        if (
            expr.x.name not in machine_layout.model.inputs
            or machine_layout.model.inputs[expr.x.name].type != "int"
        ):
            continue
        value = expr.y.value
        if not 0 <= value <= 2147483000:
            continue
        pair = options[expr.x.name]
        if expr.op in ("==", ">", ">="):
            start = value + int(expr.op == ">")
            if pair[0] is None or start > pair[0]:
                pair[0] = start
        if expr.op in ("==", "<", "<="):
            end = value + int(expr.op != "<")
            if pair[1] is None or end < pair[1]:
                pair[1] = end
    return {k: tuple(v) for k, v in options.items() if None not in v and v[0] < v[1]}


def range_case(machine_layout, paths):
    options = [bounds(machine_layout, p) for p in paths]
    shared = set.intersection(*(set(row) for row in options))
    require(shared, "no common finite range")
    name = min(
        sorted(shared), key=lambda v: sum(row[v][1] - row[v][0] for row in options)
    )
    pairs = [row[name] for row in options]
    lo = min(p[0] for p in pairs)
    hi = max(p[1] for p in pairs)
    require(
        hi - lo <= 4096 and sum(b - a for a, b in pairs) <= min(24000, len(paths) * 16),
        "excessive interval table",
    )
    word = table_integer((lo, hi - 1))
    slots = [[] for _ in range(hi - lo)]
    for k, (a, b) in enumerate(pairs):
        for i in range(a, b):
            slots[i - lo].append(k)
    max_run = max(map(len, slots))
    require(max_run <= min(96, len(paths) // 2), "poor range selectivity")
    table, code = group_access(machine_layout, paths, [p.guard for p in paths])
    result = [
        "int k;",
        f"@M@Int key = @M@_get_input_{readonly_value_identifier(name)}(machine);",
        table,
        f"if (key < {lo} || key >= {hi}) return 1;",
    ]
    if all(group == [i] for i, group in enumerate(slots)):
        return result + [f"k = ({word})key - {lo};", code, "return 1;"]
    ids = []
    starts = [0]
    for group in slots:
        ids.extend(group)
        starts.append(len(ids))
    result += [
        "{",
        "    static const unsigned short candidates[] = {"
        + ", ".join(map(str, ids))
        + "};",
        "    static const unsigned short offsets[] = {"
        + ", ".join(map(str, starts))
        + "};",
        f"    int slot = ({word})key - {lo}, pos;",
        "    for (pos = offsets[slot]; pos < offsets[slot+1]; ++pos) {",
        "        k = candidates[pos];",
        code,
        "    }",
        "}",
        "return 1;",
    ]
    return result
