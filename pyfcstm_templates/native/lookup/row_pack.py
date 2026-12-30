"""Share candidate bodies and pack repeated fields into indexed columns."""

import math
import re
from collections import defaultdict

from ...analysis.classify import action_body, guard_body
from ..columns.arrays import LITERAL, data_column, table_integer
from ..columns.uniform import MEMBER, VALID, column_loop


def column(values, label, index):
    if len(values) < 2:
        return "", str(values[0])
    # Common for message groups of equal width, e.g. 8 consecutive lanes per source.
    first = values[0]
    width = next((k for k, v in enumerate(values) if v != first), None)
    if (
        width
        and width > 1
        and len(values) % width == 0
        and all(values[i] == values[i // width * width] for i in range(len(values)))
    ):
        return data_column(values[::width], label, f"(({index})/{width})")
    # Detect a short repeated vector. The modulo uses a nonnegative index.
    for period in (2, 3, 4, 5, 6, 7, 8, 10, 12, 16, 20, 24, 32, 48, 64, 96, 128, 256):
        if 3 * period <= len(values) and all(
            v == values[i % period] for i, v in enumerate(values)
        ):
            return data_column(values[:period], label, f"(({index})%{period})")
    return data_column(values, label, index)


def grouped(tests, bodies, targets):
    families = defaultdict(list)
    for k, (test, body) in enumerate(zip(tests, bodies)):
        if any(c in test + body for c in ['"', "#"]):
            return None
        families[(LITERAL.sub("@VALUE@", test), LITERAL.sub("@VALUE@", body))].append(k)
    if len(families) > 12 or len(tests) < 8:
        return None
    kinds = [0] * len(tests)
    positions = [0] * len(tests)
    groups = []
    for kind, rows in enumerate(families.values()):
        for i, k in enumerate(rows):
            kinds[k] = kind
            positions[k] = i
        step = rows[1] - rows[0] if len(rows) > 1 else 1
        regular = all(k == rows[0] + step * i for i, k in enumerate(rows))
        groups.append((kind, rows, step, regular))
    declarations = []
    branches = []
    rank = None
    if len(groups) > 1:
        decl, family = column(kinds, "action_type", "k")
        declarations.append(decl)
        branches.append(f"switch ({family}) {{")
    for kind, rows, step, regular in groups:
        if len(groups) > 1:
            branches.append(f"case {kind}: {{")
        else:
            branches.append("{")
        columns = []
        needs_row = False

        def argument(values, label):
            # A constant column is independent of the index. A user's field
            # name may contain 'local_row', so inspecting the C text is unsafe.
            nonlocal needs_row
            if all(v == values[0] for v in values):
                return str(values[0])
            needs_row = True
            decl, access = column(values, label, "local_row")
            if decl:
                columns.append(decl)
            return access

        def codes(items, label):
            strings = [items[i] for i in rows]
            shape = LITERAL.sub("@VALUE@", strings[0])
            for j, values in enumerate(
                zip(*(list(map(int, LITERAL.findall(s))) for s in strings))
            ):
                shape = shape.replace("@VALUE@", argument(values, label + str(j)), 1)
            return shape

        test = codes(tests, "condition")
        effect = codes(bodies, "effect")
        dst = argument([targets[k] for k in rows], "destination")
        branches.extend(columns)
        if needs_row:
            if len(groups) == 1:
                subscript = "k"
            elif regular:
                subscript = f"((k-{rows[0]})/{step})"
            else:
                # Only irregular groups with varying columns read this table.
                # Share it across those groups and omit it for constant effects.
                if rank is None:
                    decl, rank = column(positions, "action_rank", "k")
                    declarations.append(decl)
                subscript = rank
            branches.append(f"int local_row={subscript};")
        branches.append("int match = !!(" + test + ");\nif (match) {")
        branches.append(
            effect + f"\n    top->state = (short)({dst});\n    @ARRIVE@\n}}"
        )
        if len(groups) > 1:
            branches.append("break;")
        branches.append("}")
    if len(groups) > 1:
        branches.append("}")
    return "\n".join(declarations), "\n".join(branches)


LOCAL = re.compile(r"(?<!\.)\bfcx_v\d+\b")


def normalize(raw):
    cleaned = VALID.sub("", raw)
    if any(z in cleaned for z in ('"', "#", "goto ", "case ", "/*", "//", "fcx_vars")):
        return None, None
    symbols = {}
    cleaned = LOCAL.sub(
        lambda m: "fcx_work_" + str(symbols.setdefault(m[0], len(symbols))), cleaned
    )
    return cleaned, LITERAL.sub("@NUM@", MEMBER.sub("@FIELD@", cleaned))


def packed_body(rows, machine_layout, expr):
    packed = column_loop(rows, machine_layout)
    if not packed:
        return None
    return "\n".join(
        [
            "    {",
            "        int unit = (int)(" + expr + ");",
            "        (void)unit;",
            *packed.declarations,
            *packed.body,
            "    }",
        ]
    )


def emit_partition(chunks, machine_layout):
    keys = {}
    indices = []
    kinds = []
    buckets = defaultdict(list)
    for i, raw in enumerate(chunks):
        body, key = normalize(raw)
        if key is None:
            key = ("single", i)
        kinds.append(keys.setdefault(key, len(keys)))
        indices.append(len(buckets[key]))
        buckets[key].append((i, body, raw))
    if len(keys) > min(96, len(chunks) // 3):
        return None
    output = []
    folded = 0
    if len(set(kinds)) == 1:
        body = packed_body(
            [r[1] for r in list(buckets.values())[0]], machine_layout, "source"
        )
        return (body, len(chunks)) if body else None
    # Regular grids use arithmetic, mixed grids use compact readonly tables.
    period = next(
        (
            k
            for k in range(2, 33)
            if k < len(chunks) // 3
            and all(kind == i % k for i, kind in enumerate(kinds))
        ),
        None,
    )
    if period:
        kind = f"(source % {period})"
        index = f"(source / {period})"
    elif not machine_layout.plain_columns:
        from ..columns.arrays import periodic

        prefix, kind = periodic(kinds, "row_kind", "source", True)
        other, index = periodic(indices, "row_index", "source", True)
        output.extend([prefix, other])
    else:
        prefix, kind = data_column(kinds, "row_kind", "source")
        other, index = data_column(indices, "row_index", "source")
        output.extend([prefix, other])
    output += ["        switch (" + kind + ") {"]
    for rank, bucket in enumerate(buckets.values()):
        output.append("        case %d:" % rank)
        if len(bucket) == 1:
            output.append(bucket[0][2])
            continue
        packed = packed_body([row[1] for row in bucket], machine_layout, index)
        if not packed:
            return None
        output.append(packed)
        folded += len(bucket)
    output.extend(["        default: return 0;", "        }"])
    if all(len(bucket) == 1 for bucket in buckets.values()):
        return None
    if "row_index[" in index and not any("row_index[" in x for x in output[2:]):
        output[1] = ""
    return "\n".join(output), folded


def partition(chunks, machine_layout):
    from copy import copy

    compact = emit_partition(chunks, machine_layout)
    if not compact or machine_layout.plain_columns or len(chunks) < 96:
        return compact
    menu = copy(machine_layout)
    menu.plain_columns = True
    fast = emit_partition(chunks, menu)
    if not fast or fast[0] == compact[0] or len(compact[0]) * 1.12 >= len(fast[0]):
        return compact
    body = (
        "#if defined(__OPTIMIZE_SIZE__)\n"
        + compact[0]
        + "\n#else\n"
        + fast[0]
        + "\n#endif\n"
    )
    if len(body) > 115000:
        return compact
    return body, compact[1]


def group_access(machine_layout, paths, guards):
    n = len(paths)
    tid_table, tid = (
        data_column([p.tid for p in paths], "transition_ids", "k")
        if n > 1
        else ("", str(paths[0].tid))
    )
    tests = [guard_body(machine_layout, g) for g in guards]
    stores = [action_body(machine_layout, p) for p in paths]
    targets = [p.dst for p in paths]

    group = grouped(tests, stores, targets)
    if group is not None:
        return group
    table = tid_table
    if all(test == "1" for test in tests):
        guard = "if (1) {"
    else:
        guard = (
            """int match = 1;
        const @T@Transition *candidate = &@P@transitions[%s];
        if (candidate->guard && candidate->guard(machine, scope, &match) != @MM@_SUCCESS) return 0;
        if (match) {"""
            % tid
        )
    effect = (
        """const @T@Transition *selected = &@P@transitions[%s];
            if (selected->effect && selected->effect(machine, scope) != @MM@_SUCCESS) return 0;"""
        % tid
    )
    dst = "selected->to"
    commit = (
        effect
        + "\n            top->state = (short)("
        + dst
        + ");\n            @ARRIVE@"
    )
    return table, guard + "\n            " + commit + "\n        }"


def key_range(keys):
    lo, hi = min(keys), max(keys)
    word = table_integer(keys)
    step = 0
    for k in keys:
        step = math.gcd(step, k - lo)
    step = max(step, 1)
    width = (hi - lo) // step + 1
    lines = [f"if (key < {lo} || key > {hi}) @STAY@"]
    if step > 1:
        lines.append(f"if ((({word})key - {lo}) % {step} != 0) @STAY@")
    if width <= 4 * len(keys) + 32:
        lines.append(f"slot = (({word})key - {lo}) / {step};")
        return lines, [(k - lo) // step for k in keys], width
    # Highly sparse identifiers: a sorted lookup, no table proportional to key range.
    ordered = sorted(set(keys))
    rank = {v: i for i, v in enumerate(ordered)}
    lines += [
        "{",
        f"    static const {word} values[] = {{" + ", ".join(map(str, ordered)) + "};",
        f"    int first = 0, end = {len(ordered)};",
        "    while (first < end) { int mid = first + (end-first)/2;",
        "        if (values[mid] < key) first = mid + 1; else end = mid; }",
        f"    if (first >= {len(ordered)} || values[first] != key) @STAY@",
        "    slot = first;",
        "}",
    ]
    return lines, [rank[k] for k in keys], len(ordered)
