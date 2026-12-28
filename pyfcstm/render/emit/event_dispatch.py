"""Dispatch sparse, rectangular and range-indexed event rows in declaration order."""

from collections import Counter

from pyfcstm.render.c_kernel import iter_action_items
from pyfcstm.render.c_runtime import readonly_value_identifier

from .arrays import data_column
from .bounded import helpers
from .event_plan import dispatch_body, normalize, tune_events
from .indexed import code_test, group_access, key_range
from .intervals import bounds, column, locate
from .layout import require
from .row_pack import column as data


def sparse_lower(machine_layout, first, stable, poll):
    events_block = ""
    n = len(machine_layout.plan.events)
    size = sum(map(len, stable.values()))
    require(
        not any(iter_action_items(machine_layout.model))
        and n * len(stable) > max(1024, size * 3),
        "dense priorities",
    )
    require(
        all(
            p.trigger >= 0 and p.guard is None and p.intermediate < 0
            for row in stable.values()
            for p in row
        ),
        "non-event suffix",
    )
    starts = [0]
    keys = []
    runs = []
    paths = []
    for sid in range(len(machine_layout.states)):
        row = stable.get(sid, [])
        ordered = sorted((p.trigger, len(paths) + i) for i, p in enumerate(row))
        require(
            len({a for a, b in ordered}) == len(ordered), "multiple branches per event"
        )
        first_run = len(runs)
        for event, rank in ordered:
            if (
                len(runs) > first_run
                and event == runs[-1][1] + 1
                and rank == runs[-1][2] + event - runs[-1][0]
            ):
                runs[-1][1] = event
            else:
                runs.append([event, event, rank])
        paths.extend(row)
        keys.append(len(paths))
        starts.append(len(runs))
    table, dispatch = group_access(machine_layout, paths, [None] * len(paths))
    if not poll:
        require(n < 65536, "range id overflow")
        setup = """int best = -1;
    const @T@Priv *p = @P@priv(machine);
    int source = p->ctx.main.frames[p->ctx.main.size-1].state;"""
        definitions = (
            """static const unsigned short @P@bounds[] = {"""
            + ", ".join(map(str, starts))
            + """};
static const unsigned short @P@range[][3] = {
"""
            + ",\n".join("    {%d,%d,%d}" % tuple(j) for j in runs)
            + """
};
"""
        )
        add = """{
            int lo = @P@bounds[source], hi = @P@bounds[source+1];
            while (lo < hi) {
                int mid = lo+(hi-lo)/2;
                const unsigned short *r = @P@range[mid];
                if (id < r[0]) hi=mid;
                else if (id > r[1]) lo=mid+1;
                else {
                    int k = r[2] + id - r[0];
                    if (best<0 || k<best) best=k;
                    break;
                }
            }
        }"""
        normal = definitions + normalize(setup, add, "out->ids[0] = best;")
        events_block = machine_layout.fill(normal)
        read = "k = m->events.ids[0];\n    if (k<0) return 1;"
    else:
        decl, trigger = data_column([p.trigger for p in paths], "triggers", "k")
        # Each row has distinct events and a poll scans the selected row once.
        read = (
            """static const unsigned short ends[] = {"""
            + ", ".join(map(str, keys))
            + """};
    """
            + decl
            + """
    for (k=ends[top->state-1]; k<ends[top->state]; ++k) {
        if (@P@poll_once(m, &m->ctx, """
            + trigger
            + """)) break;
    }
    if (k==ends[top->state]) return 1;"""
        )
    code = (
        helpers(machine_layout, False, False)
        + """
static int @P@run_cycle(@T@Priv *m)
{
    @M@ *machine = @P@pub(m);
    @M@Vars *scope = &m->ctx.vars;
    @T@Frame *top = &m->ctx.main.frames[m->ctx.main.size-1];
    int k;
    (void)machine; (void)scope;
    if (top->state == @ROOT_ID@) {
        m->started=1;
        m->ctx.main.frames[0].mode = @MM@_K_ACTIVE;
        m->ctx.main.frames[1].mode = @MM@_K_ACTIVE;
        m->ctx.main.frames[1].plain_before_pending=0;
        m->ctx.main.frames[1].state="""
        + str(first)
        + """;
        m->ctx.main.size=2;
        return 1;
    }
    """
        + read
        + "\n    "
        + table
        + "\n    "
        + dispatch
        + """
    return 1;
}
"""
    )
    code = dispatch_body(machine_layout, code)
    return (
        events_block,
        machine_layout.fill(code),
        dict(
            slots=0,
            snapshot=False,
            events="poll-once" if poll else "rank-ranges",
            unique_polls=poll,
            features=["sparse_event_rows"],
            ranges=len(runs),
            paths=size + len(stable),
            direct_chars=len(code),
        ),
    )


def rectangular(machine_layout, stable):
    require(len(stable) == 1, "multiple incoming sources")
    sid, paths = next(iter(stable.items()))
    require(
        len(paths) >= 12
        and all(
            p.trigger >= 0 and p.guard is not None and p.intermediate >= 0
            for p in paths
        ),
        "not a combo grid",
    )
    keys = [code_test(machine_layout, p) for p in paths]
    name = keys[0][0]
    require(
        all(k == name and tail is None for k, v, tail in keys), "nonlinear input test"
    )
    width = next((i for i, row in enumerate(keys) if row[1] != keys[0][1]), len(paths))
    require(width and len(paths) % width == 0 and len(paths) > width, "uneven grid")
    ids = [p.trigger for p in paths[:width]]
    values = [k[1] for k in keys[::width]]
    require(
        len(set(ids)) == len(ids) and len(set(values)) == len(values), "duplicate cell"
    )
    require(
        all(
            p.trigger == ids[i % width] and keys[i][1] == values[i // width]
            for i, p in enumerate(paths)
        ),
        "permuted event sequence",
    )
    return sid, paths, name, ids, values


def grid_lower(machine_layout, stable, poll):
    sid, paths, name, ids, values = rectangular(machine_layout, stable)
    rank = [-1] * len(machine_layout.plan.events)
    for j, e in enumerate(ids):
        rank[e] = j
    if not poll:
        events_block, kind = tune_events(machine_layout, False, (sid, rank))
    else:
        events_block, kind = "", "poll-grid"
    table, decision = group_access(machine_layout, paths, [p.guard for p in paths])
    width = len(ids)
    lines = [
        "int k, slot, first = -1;",
        f"@M@Int key = @M@_get_input_{readonly_value_identifier(name)}(machine);",
        table,
    ]
    if poll:
        # If the first key is false the reference reaches every event. Cache only
        # the first true result, since every row repeats precisely that order.
        declaration, event = (
            data_column(ids, "sources", "i") if width > 1 else ("", str(ids[0]))
        )
        lines += [
            "int i;",
            declaration,
            f"for (i=0; i<{width}; ++i) {{",
            f"    if (@P@event_active(m,&m->ctx,{event}) && first<0) {{",
            "        first=i;",
            f"        if (key == {values[0]}) break;",
            "    }",
            "}",
        ]
    else:
        lines += ["first = m->events.ids[0];"]
    lines += ["if (first<0) @STAY@"]
    search, slots, size = key_range(values)
    lines += search
    if slots != list(range(size)):
        mapping = [-1] * size
        for i, v in enumerate(slots):
            mapping[v] = i
        declaration, index = data_column(mapping, "row_map", "slot")
        lines.extend([declaration, f"slot={index};", "if (slot<0) @STAY@"])
    lines.extend([f"k = slot*{width}+first;", decision, "@STAY@"])
    return events_block, kind, sid, lines


def select(machine_layout, paths, poll):
    require(
        24 <= len(paths) < 4096
        and all(p.trigger >= 0 and p.guard is not None for p in paths),
        "unkeyed event",
    )
    require(len(set(p.trigger for p in paths)) < len(paths), "no repeated events")
    rows = [
        {k: (a, b, False) for k, (a, b, exact) in bounds(machine_layout, p).items()}
        for p in paths
    ]
    counts = Counter(k for row in rows for k in row)
    options = []
    for key in sorted(counts):
        if counts[key] * 2 < len(rows):
            continue
        r = column(rows, key)
        if r:
            options.append((r[0], key, r[1], r[2]))
    require(options, "unbounded rule distribution")
    cost, name, cuts, cells = min(options)
    offsets = [0]
    flat = []
    for group in cells:
        flat.extend(group)
        offsets.append(len(flat))
    require(flat and len(flat) < 45000, "oversized event segments")
    decl, first = data(offsets, "range_start", "segment")
    values, rank = data(flat, "range_items", "pos")
    decl_event, trigger = data([p.trigger for p in paths], "channel", "k")
    table, choice = group_access(machine_layout, paths, [p.guard for p in paths])
    lines = [
        "@M@Int key = @M@_get_input_" + readonly_value_identifier(name) + "(machine);",
        *locate(cuts),
        decl,
        values,
        decl_event,
        table,
        "int pos = "
        + first
        + ", end = "
        + first.replace("segment", "(segment+1)")
        + ";",
    ]
    if poll:
        # A pull is observable even if its guard cannot match. Replay all
        # earlier distinct checks, and the remainder only after total failure.
        seen = set()
        ids = []
        indices = []
        for i, p in enumerate(paths):
            if p.trigger in seen:
                continue
            seen.add(p.trigger)
            indices.append(i)
            ids.append(p.trigger)
        idxdef, edge = data(indices, "first_use", "next")
        evdef, ev = data(ids, "poll_order", "next")
        lines += [idxdef, evdef, "int next=0;"]
        rest = f"while (next<{len(ids)}) {{ (void)@P@event_active(m,&m->ctx, {ev}); ++next; }}"
    lines += ["for (;pos<end;++pos) {", "    int k = " + rank + ";"]
    if poll:
        lines += [
            f"    while (next<{len(ids)} && {edge} <= k) {{ (void)@P@event_active(m,&m->ctx, {ev}); ++next; }}"
        ]
    lines += [
        "    if (!@P@event_active(m,&m->ctx, " + trigger + ")) continue;",
        choice,
        "}",
    ]
    if poll:
        lines.append(rest)
    return lines + ["@STAY@"]


def range_lower(machine_layout, stable, poll):
    require(len(stable) == 1, "multiple sources")
    sid, paths = next(iter(stable.items()))
    result = select(machine_layout, paths, poll)
    events_block, events = tune_events(machine_layout, poll, None)
    return events_block, events, sid, result
