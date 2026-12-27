"""Generate bounded dispatch for a flat machine whose wide edges have simple keys.

Indexing only narrows the candidates. Guard and effect evaluation still
follow the original order and preserve the outcome of an unsuccessful trial.
"""

import math
import re
from collections import defaultdict
from dataclasses import dataclass

from pyfcstm.dsl import EXIT_STATE
from pyfcstm.model.expr import BinaryOp, Integer, Variable
from pyfcstm.render.c_kernel import iter_action_items
from pyfcstm.render.c_runtime import (
    readonly_value_identifier,
    render_c_action_body,
    render_c_condition_body,
)

from .bounded import helpers
from .dense import data_column, table_integer
from .event_plan import normalize
from .layout import Unsupported
from .poll import unique


@dataclass
class Path:
    tid: int
    trigger: int
    guard: object
    effects: object
    dst: int
    intermediate: int = -1


def require(test, explanation):
    if not test:
        raise Unsupported(explanation)


def skeleton(machine_layout):
    require(
        machine_layout.within_limits
        and not machine_layout.plan.regions
        and (not machine_layout.plan.hooks or machine_layout.native_proof)
        and not machine_layout.aspects,
        "not flat",
    )
    require(
        16 <= max(len(s.transitions_from) for s in machine_layout.states) <= 4096
        and len(machine_layout.ordered) < 30000,
        "width",
    )
    from .classify import can_raise

    if any(iter_action_items(machine_layout.model)):
        require(
            all(
                (g == "during" or (machine_layout.native_proof and g == "enter"))
                and s.is_stoppable
                for s, g, a in iter_action_items(machine_layout.model)
            )
            and not can_raise(machine_layout),
            "lifecycle",
        )
    require(
        all(
            s.parent is machine_layout.root and s.is_leaf_state
            for s in machine_layout.states[1:]
        ),
        "hierarchy",
    )
    its = machine_layout.root.init_transitions
    require(
        len(its) == 1
        and its[0].guard is None
        and its[0].event is None
        and not its[0].effects
        and its[0].to_state is not EXIT_STATE,
        "entry",
    )
    first = machine_layout.root.substates[its[0].to_state]
    require(first.is_stoppable, "entry suffix")
    stable = {
        machine_layout.ids[s.path]: []
        for s in machine_layout.states[1:]
        if s.is_stoppable
    }
    edges = defaultdict(list)
    for tid, (events_block, init, t) in enumerate(machine_layout.ordered):
        if init or events_block is machine_layout.root:
            continue
        require(t.to_state is not EXIT_STATE, "termination")
        edges[machine_layout.ids[events_block.path]].append(
            (tid, t, machine_layout.root.substates[t.to_state])
        )
    pseudo = {}
    for sid, group in stable.items():
        for tid, t, target in edges[sid]:
            eid = -1 if t.event is None else machine_layout.plan.event_id(t.event)
            via = -1
            if not target.is_stoppable:
                via = machine_layout.ids[target.path]
                require(
                    eid >= 0
                    and not t.effects
                    and t.guard is None
                    and len(edges[via]) == 1,
                    "compound prefix",
                )
                tid, t, target = edges[via][0]
                require(t.event is None and target.is_stoppable, "suffix")
                require(via not in pseudo, "shared continuation")
                pseudo[via] = tid
            group.append(
                Path(tid, eid, t.guard, t.effects, machine_layout.ids[target.path], via)
            )
    require(
        len(stable) + len(pseudo) == len(machine_layout.states) - 1,
        "external pseudo entry",
    )
    return machine_layout.ids[first.path], stable, pseudo


def code_test(machine_layout, path):
    expr = path.guard
    trailing = None
    if isinstance(expr, BinaryOp) and expr.op == "&&":
        expr, trailing = expr.x, expr.y
    require(
        isinstance(expr, BinaryOp)
        and expr.op == "=="
        and isinstance(expr.x, Variable)
        and isinstance(expr.y, Integer),
        "not an integer equality key",
    )
    name = expr.x.name
    require(
        name in machine_layout.model.inputs
        and machine_layout.model.inputs[name].type == "int"
        and 0 <= expr.y.value <= 2147483647,
        "input type",
    )
    return name, int(expr.y.value), trailing


def guard_body(machine_layout, expr):
    if expr is None:
        return "1"
    body = render_c_condition_body(
        expr,
        machine_layout.model.defines,
        machine_layout.cls,
        machine_layout.macro,
        "transition guard",
    )
    # Allow the renderer's redundant check for a positive literal divisor only.
    stripped = re.sub(
        r"(?m)^([ ]+)if \(\([1-9][0-9]{0,7}\) == 0\) \{\n(?:\1    [^\n]*\n)+\1\}$",
        "",
        body,
    )
    require("_FAILURE;" not in stripped, "fallible test")
    # The renderer emits an empty if/else scaffold for short-circuit checks.
    # Only discard it for pure expressions with no operations inside the braces.
    prefix = stripped.splitlines()[2:-2]
    require(
        all(
            not x.strip()
            or re.fullmatch(r"(?:if \([^;{}]*\) \{|\}|\} else \{)", x.strip())
            for x in prefix
        ),
        "guard needs temporaries",
    )
    lines = body.splitlines()
    require(lines[-2].strip().startswith("*result = !!("), "guard shape")
    return lines[-2].strip()[len("*result = !!(") : -2]


def action_body(machine_layout, p):
    if not p.effects:
        return ""
    body = render_c_action_body(
        p.effects,
        machine_layout.model.defines,
        machine_layout.cls,
        machine_layout.macro,
    )
    require("_FAILURE;" not in body, "fallible write")
    return "\n".join(body.splitlines()[2:-1])


LITERAL = re.compile(r"(?<![.A-Za-z0-9_])(?<![eEpP][+-])([0-9]{1,7})(?![.A-Za-z0-9_])")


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
    from .columns import grouped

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
        + ");\n            return 1;"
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
    lines = [f"if (key < {lo} || key > {hi}) return 1;"]
    if step > 1:
        lines.append(f"if ((({word})key - {lo}) % {step} != 0) return 1;")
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
        f"    if (first >= {len(ordered)} || values[first] != key) return 1;",
        "    slot = first;",
        "}",
    ]
    return lines, [rank[k] for k in keys], len(ordered)


def integer_case(machine_layout, paths):
    try:
        tests = [code_test(machine_layout, p) for p in paths]
        name = tests[0][0]
        require(all(k == name for k, v, g in tests), "different inputs")
        key = f"@M@_get_input_{readonly_value_identifier(name)}(machine)"
    except Unsupported:
        # An opaque or compound key may have a necessary field equality.
        from .dispatch_keys import select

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
    return body + ["return 1;"]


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


LOWBIT = """static int @P@first_priority(unsigned long bits)
{
#if (defined(__GNUC__) || defined(__clang__)) && !defined(PYFCSTM_PORTABLE_SCAN)
    return __builtin_ctzl(bits);
#else
    int bit = 0;
    while (!(bits & 1ul)) { bits >>= 1; ++bit; }
    return bit;
#endif
}
"""


def activate(machine_layout, stable, plans):
    n = len(machine_layout.plan.events)
    if not plans:
        if not n:
            return "", "no-events", False
        # Declared events are valid even if every transition uses only a
        # guard. Validate each id without writing to the compact one-id slot.
        validator = normalize("(void)out;", "", "")
        return machine_layout.fill(validator), "validate-only", False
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
    preamble = ""
    if not linear:
        for row, index in codes.items():
            preamble += (
                "static const short @P@priority_%d[] = {" % index
                + ", ".join(map(str, row))
                + "};\n"
            )
    setup = "int best = -1;\n    "
    if not one:
        setup += """@T@Priv *m = @P@priv(machine);
    const short *rank;
    switch (m->ctx.main.frames[m->ctx.main.size - 1].state) {
"""
        for sid, indices in plans.items():
            setup += (
                f"    case {sid}: rank = @P@priority_{codes[tuple(indices)]}; break;\n"
            )
        setup += "    default: rank = @P@priority_0; break;\n    }\n"
    if not pure:
        setup += (
            "    if (event_count > 1u) memset(out->bitset, 0, sizeof(out->bitset));"
        )
    read = "id" if linear else "@P@priority_0[id]" if one else "rank[id]"
    add = (
        """{
            int k = """
        + read
        + """;
            if (k < 0) continue;
            if (best < 0 || k < best) best = k;
"""
    )
    if not pure:
        add += """            if (event_count > 1u) out->bitset[(unsigned)k / 32u] |= 1ul << ((unsigned)k % 32u);
"""
    add += "        }"
    normal = preamble + normalize(
        setup, add, "out->count = event_count; out->ids[0] = best;"
    )
    if linear and pure and n >= 8:
        from .priority import first_event

        normal = first_event(n)
    if not pure:
        normal += LOWBIT
    return (
        machine_layout.fill(normal),
        ("rank-index" if pure else "priority-mask"),
        pure,
    )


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
        lines += ["k = m->events.ids[0];", f"if (k < 0 || k >= {n}) return 1;", choice]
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
                "if (m->events.ids[0] < 0) return 1;",
                "if (m->events.count <= 1u) {",
                "    k = m->events.ids[0];",
                choice,
                "    return 1;",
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
    return lines + ["return 1;"]


def lower(machine_layout, poll):
    events_block = ""
    first, stable, pseudo = skeleton(machine_layout)
    from .sparse_rows import lower as sparse_lower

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
    from .grid import lower as grid_lower

    try:
        events_block, events, grid, grid_lines = grid_lower(
            machine_layout, stable, poll
        )
    except Unsupported:
        # Non-rectangular event/guard sequences use ordinary ordered candidates.
        grid = None
    shortlist = False
    if grid is None:
        from .range_events import lower as range_lower

        try:
            events_block, events, grid, grid_lines = range_lower(
                machine_layout, stable, poll
            )
            shortlist = True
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
static int @P@run_cycle(@T@Priv *m)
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
        return 1;
"""
        % first
    )
    for sid, paths in stable.items():
        if not paths:
            lines = ["return 1;"]
        elif sid == grid:
            lines = grid_lines
        elif sid in plans:
            lines = event_case(machine_layout, paths, poll, pure, poll_once)
        else:
            try:
                lines = integer_case(machine_layout, paths)
            except Unsupported:
                # The equality fast path excludes intersections and overlapping intervals.
                from .ranges import range_case

                try:
                    lines = range_case(machine_layout, paths)
                except Unsupported:
                    # Wider ranges or wildcard rules use compressed interval boundaries.
                    from .ordered_limits import boundaries

                    lines = boundaries(machine_layout, paths)
        early = []
        for p in prefix[sid]:
            require(p.trigger < 0, "unresolved event")
            early += [
                "{",
                "    if (" + guard_body(machine_layout, p.guard) + ") {",
                action_body(machine_layout, p),
                f"    top->state = {p.dst}; return 1;",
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
        code += (
            "        (void)k;\n        "
            + choice
            + "\n        m->delta = 1; return 1;\n    }\n"
        )
    else:
        code += "    default: return 0;\n"
    code += "    }\n}\n"
    if machine_layout.native_proof and any(iter_action_items(machine_layout.model)):
        from .bus_callbacks import attach

        code = attach(code, machine_layout)
    elif any(iter_action_items(machine_layout.model)):
        active = "(@P@run_action(m, &m->ctx, @P@states[m->ctx.main.frames[m->ctx.main.size-1].state].during) == 0)"
        point = code.index("    switch (top->state) {")
        code = code[:point] + code[point:].replace(
            "return 1;", "return " + active + ";"
        ).replace("m->delta = 1; return " + active + ";", "m->delta = 1; return 1;")
    return (
        events_block,
        machine_layout.fill(code),
        dict(
            slots=0,
            snapshot=False,
            events="poll-once" if poll_once else events,
            unique_polls=poll_once,
            features=[
                "integer_key" if not plans else "event_priority",
                "table_candidates",
            ],
            event_intervals=shortlist,
            paths=sum(len(v) + 1 + len(prefix[k]) for k, v in stable.items()),
            indexed_sources=len(stable),
            compound=len(pseudo),
            event_words=(max((len(stable[s]) for s in plans), default=0) + 31) // 32,
            direct_chars=len(code),
        ),
    )
