"""Find the earliest satisfied ordered threshold, skipping dominated suffixes."""

from pyfcstm.model.expr import BinaryOp, Integer, Variable
from pyfcstm.render.c_runtime import readonly_value_identifier

from .breakpoints import locate
from .columns import column
from .dense import table_integer
from .indexed import group_access, guard_body, require
from .layout import Unsupported
from .ranges import conjunction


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
        measured = (
            "("
            + symbol(machine_layout, x.x)
            + " - "
            + symbol(machine_layout, x.y)
            + ")"
        )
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


def decide(machine_layout, paths):
    kinds, cuts, secondary = limits(machine_layout, paths)
    main, offset, op = kinds[0]
    n = len(paths)
    cuts = [x + int(op == "<=") for x in cuts]
    lines = ["int k=0;"]
    if offset is None:
        lines += ["@M@Int key = " + main + ";", *locate(cuts), "k=segment;"]
    else:
        # Compare an unsigned difference only on the nonnegative side. Never
        # speculate a signed origin + limit, especially near the word boundary.
        lines += [
            "@M@Int left = " + main + ", origin = " + offset + ";",
            "if (left >= origin) {",
            "    PYFCSTM_GENERATED_UINT64 distance = (PYFCSTM_GENERATED_UINT64)left - (PYFCSTM_GENERATED_UINT64)origin;",
            f"    if (distance >= {cuts[-1]}u) return 1;",
            "    @M@Int key = (@M@Int)distance;",
            *locate(cuts),
            "    k=segment;",
            "}",
        ]
    lines += [f"if (k >= {n}) return 1;"]
    if secondary is not None:
        measured, origin, comparison = kinds[1]
        require(not measured.startswith("("), "dependent secondary value")
        real = [v + int(comparison == ">") for v in secondary]
        links, depth = jumps(real)
        lines += [
            "@M@Int sample = " + measured + ", base_limit = " + (origin or "0") + ";",
            "PYFCSTM_GENERATED_UINT64 delta;",
            "if (sample < base_limit) return 1;",
            "delta=(PYFCSTM_GENERATED_UINT64)sample - (PYFCSTM_GENERATED_UINT64)base_limit;",
        ]
        # Keep both the first comparison and tree descent wide on 16-bit targets.
        unsigned = (
            "unsigned"
            if table_integer(real) == "int"
            else "unsigned PYFCSTM_GENERATED_TABLE_INT"
        )
        decl, bound = column(real, "minimum", "k")
        lines += [decl]
        if depth <= 12:
            jump, index = column(links, "next_lower", "k")
            lines += [
                jump,
                "while (delta < (" + unsigned + ")(" + bound + ")) {",
                "    k = " + index + ";",
                f"    if (k>={n}) return 1;",
                "}",
            ]
        else:
            # A monotone decreasing chain can otherwise degenerate to a linear scan.
            size = 1 << (n - 1).bit_length()
            tree = [2147483647] * (size * 2)
            tree[size : size + n] = real
            for i in range(size - 1, 0, -1):
                tree[i] = min(tree[2 * i], tree[2 * i + 1])
            lines += [
                "static const PYFCSTM_GENERATED_TABLE_INT lower[] = {"
                + ", ".join(map(str, tree))
                + "};",
                "if (delta < (" + unsigned + ")(" + bound + ")) {",
                f"    unsigned node={size}u+(unsigned)k;",
                "    while (node>1u && ((node&1u) || delta < (unsigned PYFCSTM_GENERATED_TABLE_INT)lower[node+1u])) node >>= 1u;",
                "    if (node==1u) return 1;",
                "    ++node;",
                f"    while (node < {size}u) {{ node *= 2u; if (delta < (unsigned PYFCSTM_GENERATED_TABLE_INT)lower[node]) ++node; }}",
                f"    k=(int)node-{size};",
                f"    if (k>={n}) return 1;",
                "}",
            ]
    table, body = group_access(machine_layout, paths, [None] * n)
    return lines + [table, body, "return 1;"]


def boundaries(machine_layout, paths):
    try:
        return decide(machine_layout, paths)
    except Unsupported:
        # Other guards keep the priority-preserving interval index.
        from .breakpoints import decision

        return decision(machine_layout, paths)
    from .breakpoints import decision

    return decision(machine_layout, paths)
