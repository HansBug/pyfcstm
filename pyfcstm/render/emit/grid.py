"""One-shot dispatch of rectangular event / sampled-input combinations."""

from pyfcstm.render.c_runtime import readonly_value_identifier

from .dense import data_column
from .event_plan import tune_events
from .indexed import code_test, group_access, key_range, require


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


def lower(machine_layout, stable, poll, small):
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
    lines += ["if (first<0) return 1;"]
    search, slots, size = key_range(values)
    lines += search
    if slots != list(range(size)):
        mapping = [-1] * size
        for i, v in enumerate(slots):
            mapping[v] = i
        declaration, index = data_column(mapping, "row_map", "slot")
        lines.extend([declaration, f"slot={index};", "if (slot<0) return 1;"])
    lines.extend([f"k = slot*{width}+first;", decision, "return 1;"])
    return events_block, kind, sid, lines
