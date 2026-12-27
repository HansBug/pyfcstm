"""Shortlist shared events by pure input bounds, preserving first-poll order."""

from collections import Counter

from pyfcstm.render.c_runtime import readonly_value_identifier

from .breakpoints import bounds, column, locate
from .columns import column as data
from .event_plan import tune_events
from .indexed import group_access, require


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
    return lines + ["return 1;"]


def lower(machine_layout, stable, poll, small):
    require(len(stable) == 1, "multiple sources")
    sid, paths = next(iter(stable.items()))
    result = select(machine_layout, paths, poll)
    events_block, events = tune_events(machine_layout, poll, None)
    return events_block, events, sid, result
