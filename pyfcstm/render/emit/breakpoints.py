"""Bounded predicate indexes for ordered thresholds, wide intervals and exceptions."""

from bisect import bisect_left
from collections import defaultdict

from pyfcstm.model.expr import BinaryOp, Integer, Variable
from pyfcstm.render.c_runtime import readonly_value_identifier

from .dense import data_column, table_integer
from .indexed import group_access, guard_body, require
from .ranges import conjunction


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


def locate(cuts):
    word = table_integer(cuts)
    start = cuts[0]
    step = cuts[1] - start
    if all(v == start + i * step for i, v in enumerate(cuts)):
        return [
            f"int segment = key < {start} ? 0 : key >= {cuts[-1]} ? {len(cuts)} : 1+(({word})key-{start})/{step};"
        ]
    return [
        f"static const {word} cuts[] = {{" + ", ".join(map(str, cuts)) + "};",
        f"int segment=0, last={len(cuts)};",
        "while (segment<last) { int m = segment+(last-segment)/2;",
        "    if (key < cuts[m]) last=m; else segment=m+1; }",
    ]


def decision(machine_layout, paths):
    rows = [bounds(machine_layout, p) for p in paths]
    coverage = defaultdict(int)
    for row in rows:
        for key in row:
            coverage[key] += 1
    candidates = []
    for key, uses in sorted(coverage.items()):
        if uses >= len(paths) // 2:
            meta = column(rows, key)
            if meta is not None:
                candidates.append((meta, key))
    require(candidates, "no bounded interval index")
    (cost, cuts, cells), key = min(candidates, key=lambda x: x[0][0])
    pre = [
        "int k;",
        f"@M@Int key = @M@_get_input_{readonly_value_identifier(key)}(machine);",
        *locate(cuts),
    ]
    table, body = group_access(machine_layout, paths, [p.guard for p in paths])
    if cost[0] == 1:
        values = [row[0] if row else -1 for row in cells]
        if values[-1] == -1 and values[:-1] == list(range(len(values) - 1)):
            pre += ["if (segment >= " + str(len(cuts)) + ") return 1;", "k = segment;"]
        else:
            definition, value = data_column(values, "answers", "segment")
            pre += [definition, "k = " + value + ";", "if (k < 0) return 1;"]
        return pre + [table, body, "return 1;"]
    common = set.intersection(*(set(row) for row in cells))
    starts = [0]
    numbers = []
    for row in cells:
        numbers.extend(i for i in row if i not in common)
        starts.append(len(numbers))
    require(numbers, "constant candidate list")
    definition, start = data_column(starts, "offsets", "segment")
    decl, entry = (
        data_column(numbers, "ids", "pos")
        if len(numbers) > 1
        else ("", str(numbers[0]))
    )
    pre += [
        definition,
        decl,
        f"int pos = {start}, limit = {start.replace('segment', '(segment+1)')};",
        table,
    ]
    if common:
        catalog, val = (
            data_column(sorted(common), "other", "cursor")
            if len(common) > 1
            else ("", str(min(common)))
        )
        pre += [
            catalog,
            "int cursor=0;",
            f"while (pos<limit || cursor<{len(common)}) {{",
            f"    if (pos<limit && (cursor=={len(common)} || {entry} < {val})) {{ k={entry}; ++pos; }}",
            f"    else {{ k={val}; ++cursor; }}",
        ]
    else:
        pre += ["for (;pos<limit;++pos) {", f"    k = {entry};"]
    return pre + [body, "}", "return 1;"]
