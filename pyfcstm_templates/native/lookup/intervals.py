"""Compute interval tests and lookup columns for sampled integer inputs."""

from collections import defaultdict

from pyfcstm.model.expr import BinaryOp, Integer, Variable
from pyfcstm.render.c_runtime import readonly_value_identifier

from ...analysis.bounds import bounds, column, conjunction
from ...analysis.classify import guard_body
from ...analysis.layout import require
from ..columns.arrays import data_column, table_integer
from .row_pack import group_access


def _literal_bounds(machine_layout, path):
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
    options = [_literal_bounds(machine_layout, p) for p in paths]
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
        f"if (key < {lo} || key >= {hi}) @STAY@",
    ]
    if all(group == [i] for i, group in enumerate(slots)):
        return result + [f"k = ({word})key - {lo};", code, "@STAY@"]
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
        "@STAY@",
    ]
    return result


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
            pre += ["if (segment >= " + str(len(cuts)) + ") @STAY@", "k = segment;"]
        else:
            definition, value = data_column(values, "answers", "segment")
            pre += [definition, "k = " + value + ";", "if (k < 0) @STAY@"]
        return pre + [table, body, "@STAY@"]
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
    return pre + [body, "}", "@STAY@"]


def iterator(plan, receiver="machine"):
    """Open a C loop over a bucket, assigning the outer transition index to i."""
    starts = [0]
    sequence = []
    for members in plan.buckets:
        sequence.extend(members)
        starts.append(len(sequence))
    require(sequence, "no reachable entry")

    from .row_pack import column as packed_column

    decl, first = packed_column(starts, "range_start", "segment")
    _, end = packed_column(starts, "range_start", "(segment+1)")
    data, value = packed_column(sequence, "range_items", "pos")
    lines = [
        "@M@Int key = " + plan.key.c_expression(receiver) + ";",
        *locate(plan.cuts),
        decl,
        data,
        f"int pos = {first}, end = {end};",
        "for (; pos<end; ++pos) {",
        f"i = {value};",
    ]
    return "\n".join(x for x in lines if x)
