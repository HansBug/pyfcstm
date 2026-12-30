"""Find the earliest satisfied ordered threshold, skipping dominated suffixes."""

from ...analysis.bounds import jumps, limits
from ...analysis.layout import Unsupported
from ..columns.arrays import table_integer
from .intervals import locate
from .row_pack import column, group_access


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
            f"    if (distance >= {cuts[-1]}u) @STAY@",
            "    @M@Int key = (@M@Int)distance;",
            *locate(cuts),
            "    k=segment;",
            "}",
        ]
    lines += [f"if (k >= {n}) @STAY@"]
    if secondary is not None:
        measured, origin, comparison = kinds[1]
        real = [v + int(comparison == ">") for v in secondary]
        links, depth = jumps(real)
        lines += [
            "@M@Int sample = " + measured + ", base_limit = " + (origin or "0") + ";",
            "PYFCSTM_GENERATED_UINT64 delta;",
            "if (sample < base_limit) @STAY@",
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
                f"    if (k>={n}) @STAY@",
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
                "    if (node==1u) @STAY@",
                "    ++node;",
                f"    while (node < {size}u) {{ node *= 2u; if (delta < (unsigned PYFCSTM_GENERATED_TABLE_INT)lower[node]) ++node; }}",
                f"    k=(int)node-{size};",
                f"    if (k>={n}) @STAY@",
                "}",
            ]
    table, body = group_access(machine_layout, paths, [None] * n)
    return lines + [table, body, "@STAY@"]


def boundaries(machine_layout, paths):
    try:
        return decide(machine_layout, paths)
    except Unsupported:
        # Other guards keep the priority-preserving interval index.
        from .intervals import decision

        return decision(machine_layout, paths)
