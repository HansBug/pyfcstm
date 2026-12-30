"""Generate bounded dispatch for a flat machine whose wide edges have simple keys.

Indexing only narrows the candidates. Guard and effect evaluation still
follow the original order and preserve the outcome of an unsuccessful trial.
"""

from pyfcstm.render.c_runtime import (
    readonly_value_identifier,
)

from ...analysis.classify import action_body, guard_body
from ...analysis.event_plan import Packet, dispatch_body, unique
from ...analysis.layout import Unsupported, require
from ...analysis.paths import code_test, skeleton
from ..columns.arrays import data_column
from ..lookup.row_pack import group_access, key_range
from ..requirements import Requirements


def integer_case(machine_layout, paths):
    try:
        tests = [code_test(machine_layout, p) for p in paths]
        name = tests[0][0]
        require(all(k == name for k, v, g in tests), "different inputs")
        key = f"@M@_get_input_{readonly_value_identifier(name)}(machine)"
    except Unsupported:
        # An opaque or compound key may have a necessary field equality.
        from ...analysis.dispatch_keys import select

        key, values = select(machine_layout, paths, "c")
        tests = [(key, v, p.guard) for v, p in zip(values, paths)]
    lines, slots, width = key_range([v for k, v, g in tests])
    order = sorted(range(len(paths)), key=slots.__getitem__)
    start = [0] * (width + 1)
    for s in slots:
        start[s + 1] += 1
    for index in range(width):
        start[index + 1] += start[index]
    table, execution = group_access(
        machine_layout, [paths[i] for i in order], [tests[i][2] for i in order]
    )
    contiguous = len(paths) == width and all(j == i for i, j in enumerate(start))
    body = ["int k, slot;", f"@M@Int key = {key};", table]
    if not contiguous:
        body += [
            "static const unsigned short offsets[] = {"
            + ", ".join(map(str, start))
            + "};"
        ]
    body += lines
    if contiguous:
        body += ["k = slot; (void)k;", execution]
    else:
        body += ["for (k = offsets[slot]; k < offsets[slot+1]; ++k) {", execution, "}"]
    return body + ["@STAY@"]


def priority_plan(stable, n):
    plans = {}
    for sid, paths in stable.items():
        positions = [-1] * n
        for index, path in enumerate(paths):
            if path.trigger >= 0:
                require(
                    positions[path.trigger] < 0, "multiple guards for the same event"
                )
                positions[path.trigger] = index
        if any(v >= 0 for v in positions):
            plans[sid] = positions
    return plans


def activate(machine_layout, stable, plans):
    n = len(machine_layout.plan.events)
    if not plans:
        if not n:
            return None, "no-events", False
        # Declared events are valid even if every transition uses only a
        # guard. Validate each id without writing to the compact one-id slot.
        return Packet("validate-only"), "validate-only", False
    pure = all(
        all(p.trigger >= 0 and p.guard is None for p in stable[sid]) for sid in plans
    )
    words = (max((len(stable[sid]) for sid in plans), default=0) + 31) // 32
    if not pure and words > (n + 31) // 32:
        require(words * 8 + 4 <= (n + 31) // 32 * 8 + 4 * n, "event storage budget")
    codes = {}
    for indices in plans.values():
        if tuple(indices) not in codes:
            codes[tuple(indices)] = len(codes)
    one = len(codes) == 1
    linear = one and next(iter(codes)) == tuple(range(n))
    mode = "rank-index" if pure else "priority-mask"
    packet = Packet(
        mode,
        ranks=tuple(codes),
        sources=()
        if one
        else tuple((sid, codes[tuple(row)]) for sid, row in plans.items()),
        linear=linear,
        first_only=linear and pure and n >= 8,
        power_of_two=(n & (n - 1)) == 0,
    )
    return packet, mode, pure


def event_case(machine_layout, paths, poll, pure, poll_once):
    n = len(paths)
    table, choice = group_access(machine_layout, paths, [p.guard for p in paths])
    lines = ["int k;", table]
    if poll:
        query = "poll_once" if poll_once else "event_active"
        ids = [p.trigger for p in paths]
        if len(ids) > 1:
            decl, eid = data_column(ids, "event_order", "k")
            if min(ids) < 0 and decl:
                decl = (
                    "static const short event_order[] = {"
                    + ", ".join(map(str, ids))
                    + "};"
                )
                eid = "event_order[k]"
        else:
            decl, eid = "", str(ids[0])
        lines += [
            decl,
            f"for (k = 0; k < {n}; ++k) {{",
            f"    if (!@P@{query}(m, &m->ctx, {eid})) continue;",
            choice,
            "}",
        ]
    elif pure:
        lines += ["k = m->events.ids[0];", f"if (k < 0 || k >= {n}) @STAY@", choice]
    else:
        words = (n + 31) // 32
        masks = [0] * words
        for i, path in enumerate(paths):
            if path.trigger < 0:
                masks[i // 32] |= 1 << (i % 32)
        if any(masks):
            lines += [
                "static const unsigned long implicit[] = {"
                + ", ".join(str(mask) + "ul" for mask in masks)
                + "};"
            ]
        implicit = "implicit[w] | " if any(masks) else ""
        if not any(masks):
            lines += [
                "if (m->events.ids[0] < 0) @STAY@",
                "if (m->events.count <= 1u) {",
                "    k = m->events.ids[0];",
                choice,
                "    @STAY@",
                "}",
            ]
        initial = "0" if any(masks) else "m->events.ids[0]/32"
        bits = "m->events.bitset[w]"
        if any(masks):
            bits = "(m->events.count > 1u ? m->events.bitset[w] : (m->events.ids[0] >= 0 && w == m->events.ids[0]/32 ? 1ul << (m->events.ids[0]%32) : 0ul))"
        lines += [
            "{",
            "int w;",
            f"for (w = {initial}; w < {words}; ++w) {{",
            f"    unsigned long bits = {implicit}{bits};",
            "    while (bits) {",
            "        k = w*32 + @P@first_priority(bits);",
            "        bits &= bits-1ul;",
            choice,
            "    }",
            "}",
            "}",
        ]
    return lines + ["@STAY@"]


def lower(machine_layout, poll):
    from ..search.bounded import helpers

    events_block = None
    first, stable, pseudo = skeleton(machine_layout)
    from .event_dispatch import sparse_lower

    try:
        return sparse_lower(machine_layout, first, stable, poll)
    except Unsupported:
        # A non-sparse event shape may still be a fixed input/event grid.
        if len(stable) * len(machine_layout.plan.events) > 2_000_000:
            raise
    grid = None
    prefix = {}
    for sid, paths in stable.items():
        first_event = next((i for i, p in enumerate(paths) if p.trigger >= 0), None)
        cut = (
            (len(paths) if len(paths) < 12 else 0)
            if first_event is None
            else first_event
        )
        prefix[sid] = paths[:cut]
        stable[sid] = paths[cut:]
    from .event_dispatch import grid_lower

    try:
        events_block, events, grid, grid_lines = grid_lower(
            machine_layout, stable, poll
        )
    except Unsupported:
        # Non-rectangular event/guard sequences use ordinary ordered candidates.
        grid = None
    if grid is None:
        from .event_dispatch import range_lower

        try:
            events_block, events, grid, grid_lines = range_lower(
                machine_layout, stable, poll
            )
        except Unsupported:
            # This index needs repeated event ids and narrow interval candidates.
            grid = None
    if grid is None:
        plans = priority_plan(stable, len(machine_layout.plan.events))
        if poll:
            events = "poll-ordered"
            pure = False
        else:
            events_block, events, pure = activate(machine_layout, stable, plans)
    else:
        plans = {grid: ()}
    # Grids and range searches query a cached event several times. Only the
    # simple ordered lists can discard the cache after the uniqueness proof.
    poll_once = bool(poll and grid is None and plans and unique(machine_layout))
    code = (
        helpers(machine_layout, False, False)
        + """
static int @P@@DISPATCH@(@T@Priv *m)
{
    @M@ *machine = @P@pub(m);
    @M@Vars *scope = &m->ctx.vars;
    @T@Frame *top = &m->ctx.main.frames[m->ctx.main.size - 1];
    (void)machine; (void)scope;
    switch (top->state) {
    case 0:
        m->started = 1;
        m->ctx.main.frames[0].mode = @MM@_K_ACTIVE;
        m->ctx.main.frames[1].mode = @MM@_K_ACTIVE;
        m->ctx.main.frames[1].plain_before_pending = 0;
        m->ctx.main.frames[1].state = %d;
        m->ctx.main.size = 2;
        @ARRIVE@
"""
        % first
    )
    for sid, paths in stable.items():
        if not paths:
            lines = ["@STAY@"]
        elif sid == grid:
            lines = grid_lines
        elif sid in plans:
            lines = event_case(machine_layout, paths, poll, pure, poll_once)
        else:
            try:
                lines = integer_case(machine_layout, paths)
            except Unsupported:
                # The equality fast path excludes intersections and overlapping intervals.
                from ..lookup.intervals import range_case

                try:
                    lines = range_case(machine_layout, paths)
                except Unsupported:
                    # Wider ranges or wildcard rules use compressed interval boundaries.
                    from ..lookup.ordered_limits import boundaries

                    lines = boundaries(machine_layout, paths)
        early = []
        for p in prefix[sid]:
            require(p.trigger < 0, "unresolved event")
            early += [
                "{",
                "    if (" + guard_body(machine_layout, p.guard) + ") {",
                action_body(machine_layout, p),
                f"    top->state = {p.dst}; @ARRIVE@",
                "    }",
                "}",
            ]
        lines = early + lines
        code += f"    case {sid}: {{\n        " + "\n        ".join(lines) + "\n    }\n"
    if pseudo:
        # A hot start can target the transient state itself. Its event prefix has already run.
        group = sorted(
            (p for rows in stable.values() for p in rows if p.intermediate >= 0),
            key=lambda p: p.intermediate,
        )
        order = [p.intermediate for p in group]
        table, choice = group_access(machine_layout, group, [p.guard for p in group])
        code += "    default: {\n        int k;\n        " + table + "\n"
        if order == list(range(order[0], order[-1] + 1)):
            code += f"        if (top->state < {order[0]} || top->state > {order[-1]}) return 0;\n        k = top->state - {order[0]};\n"
        else:
            code += "        switch (top->state) {\n"
            for i, sid in enumerate(order):
                code += f"        case {sid}: k = {i}; break;\n"
            code += "        default: return 0;\n        }\n"
        code += "        (void)k;\n        " + choice + "\n        @WAIT@\n    }\n"
    else:
        code += "    default: return 0;\n"
    code += "    }\n}\n@WRAPPER@"
    code = dispatch_body(machine_layout, code)
    return (
        events_block,
        machine_layout.fill(code),
        Requirements(
            event_mode="poll-once" if poll_once else events,
            unique_polls=poll_once,
            event_words=(max((len(stable[s]) for s in plans), default=0) + 31) // 32,
        ),
    )
